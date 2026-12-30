import struct
import unittest

from tools import boot_layout as boot


class LayoutTest(unittest.TestCase):
    def test_v4(self):
        image = bytearray(8192)
        struct.pack_into("<8s4I16xI", image, 0, b"ANDROID!", 123, 0, 0, 1584, 4)
        self.assertEqual(boot.header(image)["end"], 8192)
        for offset in (0, 20, 24, 40, 1580, 4095):
            bad = image.copy()
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                boot.header(bad)
        with self.assertRaises(ValueError):
            boot.header(image[:-1])

    def test_vbmeta_extent(self):
        image = bytearray(8192)
        struct.pack_into(">4sIIQQQ", image, len(image) - 64, b"AVBf", 1, 0, 4096, 4096, 256)
        image[4096:4100] = b"AVB0"
        self.assertEqual(boot.footer(image), 4096)
        for offset in (-64, -57, -45, -37, -29, 4096, 4115):
            bad = image.copy()
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                boot.footer(bad)

    def test_arm64(self):
        image = bytearray(4096)
        struct.pack_into("<QQQ24x4s", image, 8, 0, 4096, 10, b"ARM\x64")
        self.assertEqual(boot.arm64(image)["memory_bytes"], 4096)
        for offset in (8, 17, 24, 56):
            bad = image.copy()
            bad[offset] ^= 0x10
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                boot.arm64(bad)
