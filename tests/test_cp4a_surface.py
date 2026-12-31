"""Synthetic controls only. No stock image, phone, QEMU or disassembler needed."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tools import cp4a_panel, cp4a_scanout as scan, cp4a_surface as surface, entry_screen as screen, first_entry


class SurfaceTest(unittest.TestCase):
    def test_resource_hierarchy_and_inclusive_end(self):
        text = "08-1f : System RAM\n  10-11 : other owner\n"
        rows = cp4a_panel.resource_rows(text)
        self.assertEqual(rows, [("System RAM", 8, 32), ("other owner", 16, 18)])
        with self.assertRaises(ValueError):
            surface.conflict(rows, 16, 16)
        for bad in ("", "0-0 : System RAM", "1-7 : reserved", text + "???", "2-1 : System RAM"):
            with self.assertRaises(ValueError):
                cp4a_panel.resource_rows(bad)

    def test_reject_unreviewed_firmware_before_disassembly(self):
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            surface.graphics(b"failed to get framebuffer\0", [], None, 0)

    def test_geometry(self):
        self.assertEqual(surface.surface_size(1080, 2424, 4, 17971200), (4320, 10471680))
        for args in ((1080, 2424, 4, 10471616), (1080, 2424, 4, 10471681),
                     (1080, 2424, 4, 1 << 32), (1080, 2424, 3, 17971200),
                     (2424, 1080, 4, 17971200)):
            with self.assertRaises(ValueError):
                surface.surface_size(*args)

    def test_overlap_is_only_a_negative_result(self):
        ram = ("System RAM", 8, 32)
        self.assertTrue(surface.conflict([ram, ("reserved", 32, 40)], 16, 16))
        for entries in ([], [ram, ram], [ram, ("reserved", 15, 17)], [("reserved", 8, 32)],
                        [("System RAM", 0, 31)], [ram, ("invalid", 48, 48)]):
            with self.assertRaises(ValueError):
                surface.conflict(entries, 16, 16)
        with self.assertRaises(ValueError):
            surface.conflict([ram], (1 << 32) - 8, 16)

    def test_driver_format_code_alone_is_ambiguous(self):
        table = bytearray(23 * 32)
        for i, (tag, code) in enumerate(((b"C8  ", 0), (b"AR24", 3), (b"AB24", 2),
                                         (b"RA24", 1), (b"BA24", 0))):
            struct.pack_into("<4sII4B", table, 32*i + 8, tag, code, 0, 32 if i else 8, 0, 8, 1)
        self.assertEqual(surface.drm_order(table, 0), "BA24")
        for pos in (20, 40, 44, 52, 53, 54, 55):
            changed = table.copy()
            changed[pos] ^= (8 ^ 32) if pos == 20 else 1
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                surface.drm_order(changed, 0)
        with self.assertRaises(ValueError):
            surface.drm_order(table[:-1], 0)

    def test_packed_requires_vm(self):
        for options in ({}, {"screen": True}, {"cp4a": True, "runtime_abl_end": 1}):
            with self.assertRaisesRegex(ValueError, "packed rows"):
                first_entry.build(first_entry.ROOT, vm_packed=True, **options)

    def test_packed_row_bounds(self):
        expected = hashlib.sha256(bytes.fromhex("00 010203 00 040506")).hexdigest()
        raw = bytes.fromhex("a5 03020100 06050400 a5a5 a5")
        with patch.multiple(screen, WIDTH=1, HEIGHT=2, PITCH=5, SIZE=10, GUARD=1, EXPECTED={1: expected}):
            self.assertEqual(screen.capture(raw, 1, pitch=4)[0], expected)
            for pitch in (3, 5, 6):
                with self.assertRaises(ValueError):
                    screen.capture(raw, 1, pitch=pitch)
            with self.assertRaises(ValueError):
                screen.capture(raw[:-3] + b"\0" + raw[-2:], 1, pitch=4)

    def test_no_present_on_missing_stale_or_dropped_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(screen, WIDTH=1, HEIGHT=2):
            path = Path(tmp)
            ram = path / "memory"
            vm = scan.LatchedScanout(path, 1, ram, 0, False)
            with patch.object(vm, "pixels", return_value=bytes(6)), patch.object(vm, "configure") as flip:
                ram.write_bytes(struct.pack("<I", 0))
                with self.assertRaisesRegex(ValueError, "unexpected VM"):
                    vm.after()
                ram.write_bytes(struct.pack("<I", 8))
                with self.assertRaisesRegex(ValueError, "stale VM"):
                    vm.before()
                vm.drop = True
                vm.after()
                vm.expected = None
                with self.assertRaisesRegex(ValueError, "unexpected VM"):
                    vm.after()
                flip.assert_not_called()
            with patch.object(vm, "pixels", return_value=b"x" * 6), self.assertRaises(ValueError):
                vm.after()
