"""Offline format tests. No factory files or connected device required."""
import struct
import unittest

from tools import boot_layout, review_image

try:
    import lz4.block
except ImportError:
    lz4 = None


@unittest.skipIf(lz4 is None, "optional python-lz4 is required for legacy framing")
class ReviewImageTest(unittest.TestCase):
    def setUp(self):
        self.raw = bytearray(0x7000)
        struct.pack_into("<QQQ24x4s", self.raw, 8, 0, len(self.raw), 10, b"ARM\x64")
        self.image = review_image.pack(self.raw)

    def test_round_trip(self):
        fields = review_image.check(self.image, self.raw)
        self.assertEqual(fields["header"], 1584)
        self.assertEqual(fields["ramdisk"], 0)
        self.assertEqual(fields["signature"], 0)
        self.assertEqual(len(self.image), 4096 + boot_layout.align(fields["kernel"]))
        self.assertNotEqual(self.image[-64:-60], b"AVBf")

    def test_corrupt_container(self):
        for index in (0, 8, 12, 16, 20, 40, 44, 1580, 4095, 4096, 4102, -1):
            bad = bytearray(self.image)
            bad[index] ^= 0x80
            with self.subTest(index=index), self.assertRaises(ValueError):
                review_image.check(bad, self.raw)
        for bad in (self.image[:-1], self.image + bytes(4096)):
            with self.assertRaises(ValueError):
                review_image.check(bad, self.raw)
        self.raw[256] ^= 1
        with self.assertRaises(ValueError):
            review_image.check(self.image, self.raw)

    def test_wrong_entry_image(self):
        for index in (8, 17, 24, 56, -1):
            raw = self.raw.copy()
            raw[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ValueError):
                review_image.pack(raw)

    def test_unbounded_or_invalid_frame(self):
        for tail in (b"", bytes(2), bytes(4), b"\xff" * 4, struct.pack("<I", 2) + b"\xff\xff"):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                boot_layout.unpack_legacy(boot_layout.LZ4_LEGACY + tail)
