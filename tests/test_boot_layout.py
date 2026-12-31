import struct
import unittest

from tools import boot_layout as boot


class LayoutTest(unittest.TestCase):
    def test_vendor_v4_address_fields(self):
        raw = bytearray(2128)
        struct.pack_into("<8sI4xII", raw, 0, b"VNDRBOOT", 4, 0x10008000, 0x11000000)
        struct.pack_into("<I", raw, 2076, 0x10000100)
        struct.pack_into("<Q", raw, 2104, 0x11f00000)
        self.assertEqual(boot.vendor_fields(raw), boot.DEFAULT_VENDOR_FIELDS)
        raw[2108] = 1
        self.assertEqual(boot.vendor_fields(raw)["dtb"], 0x111f00000)
        for bad in (raw[:-1], bytes(2128), raw.replace(b"VNDRBOOT", b"ANDROID!")):
            with self.assertRaises(ValueError):
                boot.vendor_fields(bad)

    def test_coincident_headers_are_not_placement_evidence(self):
        layout = {"vendor_boot.img": {"vendor_fields": boot.DEFAULT_VENDOR_FIELDS.copy()},
                  "vendor_kernel_boot.img": {"vendor_fields": boot.DEFAULT_VENDOR_FIELDS.copy()},
                  "boot.img": {"memory_bytes": 0x22a0000}}
        result = boot.vendor_placement(layout)
        self.assertEqual(result["outside_ram"], 4)
        self.assertEqual(result["starts_within_kernel"], ["ramdisk", "dtb"])
        self.assertFalse(result["runtime_load_verified"])
        self.assertFalse(result["usable_as_load_map"])
        for name in ("vendor_boot.img", "vendor_kernel_boot.img", "boot.img"):
            with self.assertRaises(ValueError):
                boot.vendor_placement(layout | {name: {}})
        for field in boot.DEFAULT_VENDOR_FIELDS:
            changed = dict(vendor_fields=boot.DEFAULT_VENDOR_FIELDS | {field: 0x84000000})
            for name in ("vendor_boot.img", "vendor_kernel_boot.img"):
                with self.assertRaises(ValueError):
                    boot.vendor_placement(layout | {name: changed})
            with self.assertRaises(ValueError):
                boot.vendor_placement(layout | {"vendor_boot.img": changed, "vendor_kernel_boot.img": changed})
        with self.assertRaises(ValueError):
            boot.vendor_placement(layout | {"boot.img": {"memory_bytes": 0x100000}})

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
