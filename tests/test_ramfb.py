"""Host checks for QEMU's RGB scanout, separate from guest BGR memory."""
import unittest

from tools import ramfb


class RamfbTest(unittest.TestCase):
    def setUp(self):
        header = b"P6\n1080 2424\n255\n"
        self.ppm = bytearray(header + bytes.fromhex("09131f") * (1080 * 2424))

        def pixel(x, y, rgb):
            offset = len(header) + 3 * (y * 1080 + x)
            self.ppm[offset:offset + 3] = bytes.fromhex(rgb)

        self.pixel = pixel
        pixel(88, 120, "61efd0")
        pixel(976, 1734, "eaf5ff")
        for i, color in enumerate("61efd0 44bafa 8b93ff e385bf ff8875 ffd477".split()):
            pixel(84 + 152 * i, 2220, color)
            pixel(235 + 152 * i, 2283, color)

    def test_el_marker(self):
        ramfb.check_screen(self.ppm, False)
        with self.assertRaisesRegex(ValueError, "966,1734"):
            ramfb.check_screen(self.ppm, True)
        self.pixel(966, 1734, "eaf5ff")
        ramfb.check_screen(self.ppm, True)

    def test_application_title(self):
        self.pixel(258, 1324, "eaf5ff")
        ramfb.check_screen(self.ppm, False, application=True)
        self.pixel(180, 1324, "eaf5ff")
        with self.assertRaisesRegex(ValueError, "180,1324"):
            ramfb.check_screen(self.ppm, False, application=True)

    def test_payload_screen(self):
        with self.assertRaisesRegex(ValueError, "190,1336"):
            ramfb.check_screen(self.ppm, False, payload=True)
        self.pixel(190, 1336, "eaf5ff")
        self.pixel(540, 1368, "eaf5ff")
        self.pixel(322, 1482, "61efd0")
        ramfb.check_screen(self.ppm, False, payload=True)
        self.pixel(927, 1503, "61efd0")
        with self.assertRaisesRegex(ValueError, "927,1503"):
            ramfb.check_screen(self.ppm, False, payload=True)

    def test_post_exit_indicator(self):
        self.pixel(180, 1324, "eaf5ff")
        with self.assertRaisesRegex(ValueError, "927,1503"):
            ramfb.check_screen(self.ppm, False, exited=True)
        self.pixel(927, 1503, "61efd0")
        ramfb.check_screen(self.ppm, False, exited=True)
        self.pixel(927, 1504, "61efd0")
        with self.assertRaisesRegex(ValueError, "927,1504"):
            ramfb.check_screen(self.ppm, False, exited=True)

    def test_reject_truncation_and_wrong_resolution(self):
        with self.assertRaises(ValueError):
            ramfb.check_screen(self.ppm[:-1], False)
        self.ppm[3:7] = b"1088"
        with self.assertRaises(ValueError):
            ramfb.check_screen(self.ppm, False)

    def test_reject_swapped_channels(self):
        self.pixel(995, 2283, "77d4ff")
        with self.assertRaisesRegex(ValueError, "995,2283"):
            ramfb.check_screen(self.ppm, False)
