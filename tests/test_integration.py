import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from tools import adt, firmware


def node(name, props, children=()):
    raw = bytearray(adt.encode({b"name": name + b"\0", **props}))
    struct.pack_into("<I", raw, 4, len(children))
    return bytes(raw) + b"".join(children)


def tree(board="stallion", ranges=adt.RANGES, address=0x400000):
    dev = node(b"intc", {b"reg": struct.pack("<2Q", address, 4096)})
    bus = node(b"arm-io", {b"ranges": ranges, b"#address-cells": struct.pack("<I", 2),
                            b"#size-cells": struct.pack("<I", 2)}, [dev])
    compat = f"google,{board}\0google,zumapro\0".encode("ascii")
    return node(b"device-tree", {b"compatible": compat}, [bus, node(b"options", {b"x": b"123"})])


class IntegrationTest(unittest.TestCase):
    def test_adt(self):
        for board in ("stallion", "komodo"):
            original = tree(board)
            augmented = adt.augment(original, board)
            root = adt.parse(augmented)
            self.assertEqual(root.children[b"options"].props[b"x"], b"123")
            props = root.children[b"arm-io"].children[b"s5400"].props
            self.assertEqual(props[b"status"], b"disabled\0")
            self.assertEqual(struct.unpack("<4Q", props[b"reg"]),
                             (0x2100000, 0x2000, 0x2400000, 0x381000))
            self.assertEqual(struct.unpack("<2Q", props[b"cfg0-physical"]), (0x40ffe000, 0x2000))
            with self.assertRaises(ValueError):
                adt.augment(augmented, board)

    def test_managed_adt(self):
        raw = adt.augment(tree(), "stallion", managed=True)
        props = adt.parse(raw).children[b"arm-io"].children[b"s5400"].props
        self.assertEqual(props[b"status"], b"okay\0")
        self.assertEqual(struct.unpack("<QQ", props[b"pcie-memory-physical"]), (0x40000000, 0xff0000))
        self.assertEqual(struct.unpack("<4Q", props[b"gpio-pages"]),
                         (0x10840000, 0x10c40000, 0x154e0000, 0x12040000))
        self.assertEqual(struct.unpack("<I", props[b"msi-spi"]), (416,))
        self.assertEqual(struct.unpack("<I", props[b"pmu-offset"]), (0x3ec4,))
        self.assertEqual(struct.unpack("<QQ", props[b"dl-control-physical"]), (0xe8000000, 0x100000))

    def test_adt_mismatch(self):
        for data in (tree("komodo"), tree(ranges=bytes(24)), tree(address=0x2400000),
                     tree() + b"x", tree()[:-1], tree()[:32], bytes(8)):
            with self.assertRaises(ValueError):
                adt.augment(data, "stallion")

    def test_factory_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.zip"
            name = "stallion-cp1a.260505.005/radio-stallion-" + firmware.RADIO + ".img"
            for filenames in ((name,), (name, name.lower()), ("wrong.img",),
                              (name.replace("g5400i", "other"),)):
                with zipfile.ZipFile(path, "w") as archive:
                    for filename in filenames:
                        archive.writestr(filename, b"fixture")
                with self.assertRaises(ValueError):
                    firmware.inspect(path)
                checksum = hashlib.sha256(path.read_bytes()).hexdigest()
                with patch.object(firmware, "FACTORY_SHA256", checksum):
                    if filenames == (name,):
                        info = firmware.inspect(path)
                        self.assertEqual(info["radio_sha256"], hashlib.sha256(b"fixture").hexdigest())
                        self.assertFalse(info["signature_verified"])
                    else:
                        with self.assertRaises(ValueError):
                            firmware.inspect(path)
                self.assertEqual(list(Path(tmp).iterdir()), [path])
