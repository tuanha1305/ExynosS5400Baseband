"""Synthetic controls only. No stock image, phone, QEMU or disassembler needed."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tools import cp4a_panel, cp4a_scanout as scan, cp4a_surface as surface, cp4a_trigger as trigger
from tools import entry_screen as screen, first_entry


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

    def test_trigger_profiles_are_not_interchangeable(self):
        modes = [(0, 1), (0, 1), (2, 0)]
        result = trigger.command_path(modes, (1, 0), (0, 1))
        self.assertTrue(result["mask_after_completion"] and result["mask_after_timeout"])
        self.assertFalse(result["trigger_at_kernel_entry_verified"] or result["panel_power_at_entry_verified"])
        for profiles in (modes[::-1], modes[:2], modes[:2] + [(2, 1)], modes[:2] + [(1, 0)]):
            with self.assertRaises(ValueError):
                trigger.command_path(profiles, (1, 0), (0, 1))
        for bits in ((0, 0), (1, 1), (1, 0)):
            with self.assertRaises(ValueError):
                trigger.command_path(modes, (1, 0), bits)
            with self.assertRaises(ValueError):
                trigger.command_path(modes, bits[::-1], (0, 1))

    def test_storage_shutdown_does_not_establish_display_shutdown(self):
        window = b"[  1.100] [I] [DECON] decon0 registered successfully\n"
        storage = b"[  2.000] [I] [UFS] shutdown complete\r\n"
        evidence = trigger.log_check(window + storage)
        self.assertTrue(evidence["late_storage_shutdown_reported"])
        self.assertFalse(evidence["display_shutdown_verified"] or evidence["final_frame_observed"])
        for raw in (window, storage, storage + window, window + storage*2, window + storage[:-1],
                    window + storage.replace(b"[UFS]", b"[DECON]"),
                    window + storage + b"decon_show_buffer_update: wait_for_update_timeout\n",
                    b"decon0 timeout of updating decon registers\n" + window + storage,
                    window + b"failed to change running status of DECON0\n" + storage,
                    window + storage + b"INFOdisplay OFF\n"):
            with self.assertRaises(ValueError):
                trigger.log_check(raw)

    def test_no_present_on_missing_stale_or_dropped_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(screen, WIDTH=1, HEIGHT=2):
            path = Path(tmp)
            ram = path / "memory"
            vm = scan.LatchedScanout(path, 1, ram, screen.RAM_BASE, 4, "dropped-present")
            with patch.object(vm, "pixels", return_value=bytes(6)), patch.object(vm, "configure") as flip:
                ram.write_bytes(bytes(scan.MAILBOX.size))
                with self.assertRaisesRegex(ValueError, "unexpected VM"):
                    vm.after()
                ram.write_bytes(scan.MAILBOX.pack(8, 0, 0, 2, 64))
                with self.assertRaisesRegex(ValueError, "stale VM"):
                    vm.before()
                vm.after()
                for state in ((8, 1, 0, 2, 64), (8, 0, 0, 1, 64), (8, 0, 0, 2, 63), (8, 0, 1, 2, 64)):
                    ram.write_bytes(scan.MAILBOX.pack(*state))
                    with self.assertRaisesRegex(ValueError, "unexpected VM"):
                        vm.after()
                ram.write_bytes(scan.MAILBOX.pack(8, 0, 0, 2, 64))
                flip.assert_not_called()
            with patch.object(vm, "pixels", return_value=b"x" * 6), self.assertRaises(ValueError):
                vm.after()

    def test_trigger_service_requires_guest_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(screen, WIDTH=1, HEIGHT=2):
            path = Path(tmp)
            ram = path / "memory"
            vm = scan.LatchedScanout(path, 1, ram, screen.RAM_BASE, 4, "synthetic")
            regs = struct.pack("<33Q", *([0]*32), 4).hex()
            with patch.object(vm, "configure") as flip:
                for state in ((8, 0, 0, 0, 0), (4, 1, 0, 0, 0), (8, 1, 1, 0, 0), (8, 1, 0, 0, 1)):
                    ram.write_bytes(scan.MAILBOX.pack(*state))
                    answers = iter(("OK", "T05", regs, "OK"))
                    with self.assertRaisesRegex(ValueError, "unexpected VM"):
                        vm.service(lambda cmd: next(answers))
                flip.assert_not_called()
