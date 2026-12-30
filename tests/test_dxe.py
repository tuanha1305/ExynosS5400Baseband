"""Synthetic CLANGPDB section layout. No firmware files required."""
from struct import pack_into
import unittest

from tools import dxe


class DxeLayoutTest(unittest.TestCase):
    def setUp(self):
        self.pe = bytearray(0xc00)
        self.pe[:2] = b"MZ"
        pack_into("<I", self.pe, 60, 0x80)
        pack_into("<4sHH", self.pe, 0x80, b"PE\0\0", 0xaa64, 4)
        pack_into("<H", self.pe, 0x94, 240)
        opt = self.opt = 0x98
        pack_into("<H", self.pe, opt, 0x20b)
        pack_into("<IIQI", self.pe, opt + 16, 0x1004, 0x1000, dxe.BASE, 4096)
        pack_into("<II", self.pe, opt + 56, 0x5000, 0x400)
        self.sections = opt + 240
        for i, name in enumerate((b".text", b".data", b".pdata", b".reloc")):
            raw = 0x400 + i * 512
            flags = (0x60000000, 0xc0000000, 0, 0)[i]
            pack_into("<8sIIII12xI", self.pe, self.sections + i * 40, name,
                      0x300, 4096 * (i + 1), 512, raw, flags)
            self.pe[raw:raw + 512] = bytes([i + 1]) * 512

    def test_mapping_and_zero_fill(self):
        image, data, entry = dxe.layout(self.pe)
        self.assertEqual((len(image), data, entry), (0x5000, 0x2000, 0x1004))
        self.assertEqual(image[:0x400], self.pe[:0x400])
        self.assertEqual(image[entry], 1)
        self.assertEqual(image[data:data + 0x300], b"\2" * 512 + bytes(256))

    def test_truncated(self):
        for n in (0, 63, 0x98, self.sections, len(self.pe) - 1):
            with self.subTest(n=n), self.assertRaises(ValueError):
                dxe.layout(self.pe[:n])

    def test_wrong_target_entry_overlap_and_permissions(self):
        for field, value in ((0x84, 0x48664), (self.opt + 24, 0), (self.opt + 56, dxe.LIMIT + 4096),
                             (self.opt + 16, 0x1001), (self.opt + 16, 0x2000),
                             (self.sections + 52, 0x1000), (self.sections + 60, 0x400),
                             (self.sections + 36, 0xe0000000), (self.sections + 76, 0xe0000000)):
            pe = self.pe.copy()
            pack_into("<I", pe, field, value)
            with self.subTest(offset=field, value=value), self.assertRaises(ValueError):
                dxe.layout(pe)
