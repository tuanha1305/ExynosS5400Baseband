"""Host controls for QEMU-only surfaces and packaging isolation."""
import hashlib
import struct
import unittest
from unittest.mock import patch

from tools import entry_screen as screen, first_entry, review_image


class EntryScreenTest(unittest.TestCase):
    def test_fixture_cannot_enter_packer(self):
        raw = bytearray(0x7000)
        struct.pack_into("<QQQ24x4s", raw, 8, 0, len(raw), 10, b"QEMU")
        with self.assertRaisesRegex(ValueError, "AArch64 Image header"):
            review_image.pack(raw)

    @patch("tools.first_entry.subprocess.check_output", return_value=first_entry.dxe.BASECORE)
    def test_reject_shared_output(self, revision):
        with self.assertRaisesRegex(ValueError, "packer input"):
            first_entry.build(first_entry.ROOT, screen=True)

    def test_guard_pitch_format_and_pixel_mismatch(self):
        # Two pixels and a padded row with a guard at each end.
        expected = hashlib.sha256(bytes.fromhex("00 010203 040506")).hexdigest()
        raw = bytes.fromhex("a5 03020100 06050400 a5a5a5a5 a5a5 a5")
        with patch.multiple(screen, WIDTH=2, HEIGHT=1, PITCH=12, SIZE=14, GUARD=1,
                            EXPECTED={1: expected, 2: "different"}):
            digest, png = screen.capture(raw, 1)
            self.assertEqual(digest, expected)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            for i in range(len(raw)):
                bad = bytearray(raw)
                bad[i] ^= 1
                with self.subTest(byte=i), self.assertRaises(ValueError):
                    screen.capture(bad, 1)
            with self.assertRaises(ValueError):
                screen.capture(raw, 2)
            with self.assertRaises(ValueError):
                screen.capture(raw[:-1], 1)
