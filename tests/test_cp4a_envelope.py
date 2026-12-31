import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace as Fields
import unittest
from unittest.mock import patch

from tools import cp4a_envelope as envelope


class Hash(Fields):
    def encode(self):
        return self.digest


class Chain(Fields):
    pass


def descriptor(name, data):
    return Hash(partition_name=name, image_size=len(data), flags=0, hash_algorithm="sha256",
                salt=b"salt", digest=hashlib.sha256(b"salt" + data).digest())


class EnvelopeTests(unittest.TestCase):
    def test_size_bounds(self):
        limit = 192 << 20
        self.assertTrue(envelope.fits(64, 64, limit))
        self.assertTrue(envelope.fits(64, limit, limit))
        for decoded, declared in ((63, 64), (65, 64), (64, limit + 1), (True, 64), (64, 64.0)):
            self.assertFalse(envelope.fits(decoded, declared, limit))

    def test_unreviewed_tool_never_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "tool.py"
            source.write_text("raise AssertionError()")
            with self.assertRaises(ValueError):
                envelope.load_avbtool(source)

    def test_salted_descriptor(self):
        d = descriptor("boot", b"input")
        envelope.payload(d, "boot", b"input")
        for key, value in (("partition_name", "dtbo"), ("flags", 1), ("image_size", 4),
                           ("digest", b""), ("hash_algorithm", "sha512"), ("salt", b"")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                envelope.payload(Hash(**{**vars(d), key: value}), "boot", b"input")
        with self.assertRaises(ValueError):
            envelope.payload(d, "boot", b"other")

    def test_signed_metadata(self):
        h = Fields(authentication_data_block_size=64, auxiliary_data_block_size=64,
                   flags=0, algorithm_type=2, descriptors_offset=8, descriptors_size=56,
                   public_key_offset=0, public_key_size=8)
        data = b"AVB0" + bytes(316) + b"test-key" + bytes(56)
        avb = Fields(AvbVBMetaHeader=lambda _: h, parse_descriptors=lambda d: [len(d)],
                     verify_vbmeta_signature=lambda header, block: header is h and block == data)
        self.assertEqual(envelope.metadata(avb, data, 0, 384), (384, b"test-key", [56]))
        for key, value in (("flags", 1), ("algorithm_type", 0), ("descriptors_offset", 9),
                           ("public_key_offset", 64), ("public_key_size", 0),
                           ("authentication_data_block_size", 65)):
            with self.subTest(key=key), patch.object(h, key, value), self.assertRaises(ValueError):
                envelope.metadata(avb, data, 0, 384)
        for block, start, end in ((data, 0, 383), (data, -1, 384), (data, 0, 385),
                                  (data[:-1] + b"x", 0, 384)):
            with self.assertRaises(ValueError):
                envelope.metadata(avb, block, start, end)

    def test_chain_and_partition_padding(self):
        data = bytearray(8192)
        struct.pack_into(">QQQ", data, len(data) - 52, 4096, 4096, 256)
        desc = descriptor("boot", bytes(4096))
        avb = Fields(AvbHashDescriptor=Hash, AvbChainPartitionDescriptor=Chain)
        link = Chain(partition_name="boot", public_key=b"key", rollback_index_location=2)
        with patch.object(envelope, "metadata", return_value=(4352, b"key", [desc])):
            envelope.partition(avb, [link], "boot", data, 4096)
            for links in ([], [link, link], [Chain(**{**vars(link), "public_key": b"other"})],
                          [Chain(**{**vars(link), "rollback_index_location": 4})]):
                with self.assertRaises(ValueError):
                    envelope.partition(avb, links, "boot", data, 4096)
            data[4352] = 1
            with self.assertRaises(ValueError):
                envelope.partition(avb, [link], "boot", data, 4096)

    def test_direct_hash_must_match_signed_root(self):
        data = bytearray(8192)
        struct.pack_into(">QQQ", data, len(data) - 52, 4096, 4096, 256)
        desc = descriptor("dtbo", bytes(4096))
        avb = Fields(AvbHashDescriptor=Hash)
        with patch.object(envelope, "metadata", return_value=(4352, b"", [desc])):
            envelope.partition(avb, [desc], "dtbo", data, 4096)
            with self.assertRaises(ValueError):
                envelope.partition(avb, [descriptor("dtbo", b"other")], "dtbo", data, 4096)

    def test_distinct_gki_scopes_and_zero_padding(self):
        data = bytearray(8192 + 16384)
        data[4096:4100] = b"test"
        fields = dict(end=8192, original_bytes=len(data), kernel=4, ramdisk=0, signature=0)
        avb = Fields(AvbHashDescriptor=Hash)
        certs = [(8704, b"a", [descriptor("boot", bytes(data[:8192]))]),
                 (9216, b"b", [descriptor("generic_kernel", b"test")])]
        with patch.object(envelope, "metadata", side_effect=certs):
            self.assertEqual(envelope.signed_parts(avb, data, fields), dict(boot=8192, generic_kernel=4))
        with patch.object(envelope, "metadata", side_effect=certs[::-1]), self.assertRaises(ValueError):
            envelope.signed_parts(avb, data, fields)
        for pos in (4100, -1):
            data[pos] = 1
            with patch.object(envelope, "metadata", side_effect=certs), self.assertRaises(ValueError):
                envelope.signed_parts(avb, data, fields)
            data[pos] = 0

    def test_offline_sample_tied_to_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            digest = hashlib.sha256(b"sample").hexdigest()
            digests = {"entry.Image": digest, "OFFLINE-ONLY-cp4a-v4.img": digest}
            for name in digests:
                (folder / name).write_bytes(b"sample")
            report = dict(build=envelope.cp4a.BUILD, sha256=digests, layout={}, entry=dict(sha256=digest),
                          signed=False, kernel_included=False, physical_boot_ready=False,
                          device_transport=False, placement_verified=False)
            record = folder / "review.json"
            with patch.object(envelope.review_image, "check", return_value={}):
                record.write_text(json.dumps(report))
                self.assertEqual(envelope.offline_sample(folder), (b"sample", b"sample"))
                for key, value in (("signed", True), ("device_transport", 0), ("build", "other"),
                                   ("entry", dict(sha256="")), ("layout", dict(end=1))):
                    record.write_text(json.dumps({**report, key: value}))
                    with self.assertRaises(ValueError):
                        envelope.offline_sample(folder)
                record.write_text(json.dumps(report))
                (folder / "entry.Image").write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    envelope.offline_sample(folder)
