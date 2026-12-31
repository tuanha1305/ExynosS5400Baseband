import struct
import unittest
from unittest.mock import patch

from tools import display_module as display


def entry(name, body, mode=0o100644):
    fields = [1, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0]
    head = b"070701" + b"".join(b"%08x" % n for n in fields) + name + b"\0"
    return head + bytes(-len(head) % 4) + body + bytes(-len(body) % 4)


class DisplayModuleTest(unittest.TestCase):
    elf = b"\x7fELF\x02\x01" + bytes(10) + b"\x01\x00\xb7\x00"
    markers = b"\0name=exynos_drm\0_decon_handover_check\0memory-region\0of_reserved_mem_lookup\0"
    trailer = entry(b"TRAILER!!!", b"", 0)
    order = b"exynos-drm.ko\npanel-gs-staea.ko\n"
    archive = (entry(display.LOAD, order) + entry(display.DRM, elf + markers) +
               entry(display.PANEL, elf) + trailer)

    def test_require_bounded_unique_regular_members(self):
        self.assertEqual(display.members(self.archive + bytes(8))[display.LOAD], self.order)
        for raw in (self.archive[:-1], self.archive + b"x", self.archive[:-len(self.trailer)],
                    self.archive.replace(display.PANEL, b"x" * len(display.PANEL)),
                    entry(display.PANEL, b"x") + self.archive, entry(display.DRM, b"link", 0o120777),
                    self.archive.replace(b"070701", b"070702", 1),
                    self.archive.replace(display.LOAD + b"\0", display.LOAD + b"x")):
            with self.assertRaises(ValueError):
                display.members(raw)

    @patch("tools.display_module.boot_layout.unpack_legacy")
    def test_check_module_metadata_without_claiming_scanout(self, unpack):
        layout = dict(page=2048, header=2128, ramdisk=7, dtb_bytes=33, fragments=1)
        image = bytearray(8192 + 108)
        struct.pack_into("<III", image, 8192, 7, 0, 1)
        unpack.return_value = self.archive
        result = display.profile(image, layout)
        unpack.assert_called_once_with(bytes(7), 32 << 20)
        self.assertTrue(result["handover_markers_present"])
        self.assertFalse(result["early_scanout_verified"])
        for raw in (self.archive.replace(b"memory-region", b"other-region!"),
                    self.archive.replace(self.elf, bytes(len(self.elf))),
                    self.archive.replace(self.order, b"x" * len(self.order))):
            unpack.return_value = raw
            with self.assertRaises(ValueError):
                display.profile(image, layout)
        unpack.reset_mock()
        for offset in (0, 4, 8, 12):
            bad = image.copy()
            bad[8192 + offset] ^= 1
            with self.assertRaises(ValueError):
                display.profile(bad, layout)
        with self.assertRaises(ValueError):
            display.profile(image[:-1], layout)
        unpack.assert_not_called()
