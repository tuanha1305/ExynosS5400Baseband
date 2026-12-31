"""Synthetic vendor v4 tables and diskless QEMU ramdisk tests."""
import struct
import unittest
from unittest.mock import patch

from tools import boot_layout, entry_signal, first_entry, ramdisk_vm, ramoops_vm

try:
    import lz4.block
except ImportError:
    lz4 = None


class RamdiskTest(unittest.TestCase):
    def test_require_ordered_complete_fragment_coverage(self):
        info = dict(page=2048, header=2128, ramdisk=36, dtb_bytes=7, fragments=2)
        table = 8192
        image = bytearray(table + 216)
        struct.pack_into("<I", image, 2124, 38)
        for i, offset in enumerate((0, 18)):
            image[4096 + offset:4100 + offset] = boot_layout.LZ4_LEGACY
            struct.pack_into("<III", image, table + i * 108, 18, offset, 1 - i)

        def sizes(raw):
            return ramdisk_vm.fragments(raw, info, (1, 0), 38)

        self.assertEqual(sizes(image), [18, 18])
        for byte in (2124, 4096, 4114, table, table+4, table+8, table+44, table+108, table+112):
            bad = image.copy()
            bad[byte] ^= 1
            with self.subTest(byte=byte), self.assertRaises(ValueError):
                sizes(bad)
        with self.assertRaises(ValueError):
            sizes(image[:-1])
        struct.pack_into("<I", image, table + 108, 17)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            sizes(image)

    @unittest.skipIf(lz4 is None, "optional python-lz4 required for independent decode")
    def test_exact_sizes_and_independent_lz4_decode(self):
        generic = ramoops_vm.initrd(b"test", proc=True)
        raw = ramdisk_vm.assemble(generic)
        self.assertEqual(len(raw), 50164938)
        pos = 0
        for index, length in enumerate(ramdisk_vm.SIZES):
            result = boot_layout.unpack_legacy(raw[pos:pos + length])
            self.assertEqual(len(result) % 4, 0)
            self.assertTrue(result.startswith(b"070701"))
            if index == 3:
                self.assertEqual(result[:len(generic)], generic)
            else:
                self.assertEqual(result.count(f"vm-part-{index}".encode()), 2)
            trailer = result.index(b"TRAILER!!!") + 10
            self.assertFalse(result[trailer:].strip(b"\0"))
            pos += length
        packed = entry_signal.add_bootconfig(raw)
        self.assertEqual(len(packed), 50164992)
        self.assertEqual(struct.unpack_from("<I", packed, -20)[0], 34)

    def test_synthetic_fragments_are_bounded(self):
        for length, payload in ((1, b""), (1 << 31, b""), (ramdisk_vm.SIZES[0], bytes(8193))):
            with self.assertRaises(ValueError):
                ramdisk_vm.literal_stream(payload, length)

    def test_large_ramdisk_only_in_isolated_vm(self):
        with patch("tools.first_entry.subprocess.check_output") as revision:
            for size, token in ((None, None), (50164992, None), (None, "abcdefabcdef"),
                                ((64 << 20) + 1, "abcdefabcdef")):
                with self.assertRaises(ValueError):
                    first_entry.build(first_entry.ROOT, vm_lz4=True, signal_token=token,
                                      vm_initrd_bytes=size)
            revision.assert_not_called()
