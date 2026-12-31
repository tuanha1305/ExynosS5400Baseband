"""Static layout and QEMU transition controls using synthetic values only."""
import struct
import unittest
from unittest.mock import Mock

from tools import cp4a_mapping as m, cp4a_placement as p


class MappingTests(unittest.TestCase):
    @staticmethod
    def table():
        table = bytearray(240)
        for i, flag in enumerate((0, 4, 2, 2, 2)):
            offset = (i+1) * 65536
            struct.pack_into("<5Q", table, i*40, offset, m.TOP + offset, 8192, flag, 0)
        return table

    def test_translation_and_boundaries(self):
        table = self.table()
        row = m.maps(table, 0)[0]
        self.assertEqual(m.normal_offset(row, row[1] + 4096, 4096), 4096)
        for start, size in ((-1, 1), (4096, 4097), (0, 0), (8192, 1)):
            with self.assertRaises(ValueError):
                m.normal_offset(row, row[1] + start, size)
        for bad in (table[:-1], b"", table[1:]):
            with self.assertRaises(ValueError):
                m.maps(bad, 0)

    def test_conflicting_mappings(self):
        for pos, value in ((0, 1), (8, 0), (16, 0), (24, 8), (40, 65536),
                           (48, m.TOP + 65536), (48, m.U64 - 4096),
                           (56, 1 << 48), (64, 0), (200, 3)):
            table = self.table()
            struct.pack_into("<Q", table, pos, value)
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                m.maps(table, 0)
        table = self.table()
        struct.pack_into("<Q", table, 80, 2 * 65536)
        self.assertEqual(len(m.maps(table, 0)), 5)

    def test_separate_claims_for_layout_and_execution(self):
        layout = p.Layout((0, 8192), (16384, 20480), (24576, 32768), 4072)
        args = [layout, 0, 16384, 8192, 16384, (8192, 16384), [(32768, 40960)]]
        result = m.check_layout(*args)
        self.assertEqual(result["window_candidates_from_size_alone"], 4)
        self.assertFalse(result["original_x0_observed"])
        for field, value in ((1, 1), (2, 16392), (3, 4096), (4, 4096), (5, (0, 4096)),
                             (5, (8192, 16385)), (5, (24576, 24577)), (6, [(16383, 16384)])):
            changed = args.copy()
            changed[field] = value
            with self.assertRaises(ValueError):
                m.check_layout(*changed)

    def test_transition_debugger_state(self):
        for el in (1, 2):
            regs = [0]*16
            regs[10:16] = [4*el, 4*el, 5, 0xffffff8000000000 | p.TRANSITION | 16,
                           p.TRANSITION, 0x16 << 26]
            p.check_transition(tuple(regs), el)
            for i, mask in ((8, 1), (9, 4), (10, 12), (11, 12), (12, 4), (13, 4096), (14, 1), (14, 4096)):
                bad = regs.copy()
                bad[i] ^= mask
                with self.assertRaises(ValueError):
                    p.check_transition(tuple(bad), el)
            if el == 2:
                regs[15] = 0
                with self.assertRaises(ValueError):
                    p.check_transition(tuple(regs), el)

    def test_guest_kvm_and_startup_notices(self):
        low = "CPU: All CPU(s) started at EL1\nHYP mode not available\nKVM absent\n"
        high = "CPU: All CPU(s) started at EL2\nProtected nVHE mode initialized successfully\nKVM registered\n"
        p.check_guest_el(low, 1)
        p.check_guest_el(high, 2)
        for bad in (low, high + high, high + low, high.replace("registered", "absent"),
                    high.replace("EL2", "EL1"), high.replace("Protected nVHE", "VHE")):
            with self.assertRaises(ValueError):
                p.check_guest_el(bad, 2)

    def test_android_metadata_is_indirect(self):
        rows = ["10:123", "123 kvm", "kvm-arm.mode=protected", "/sys/devices/virtual/misc/kvm", "present"]
        reader = Mock(side_effect=rows)
        self.assertFalse(m.android_kvm(reader)["actual_entry_el_verified"])
        for i, wrong in enumerate(("11:123", "231 kvm", "kvm-arm.mode=none", "/dev/kvm", "absent")):
            bad = rows.copy()
            bad[i] = wrong
            with self.assertRaises(ValueError):
                m.android_kvm(Mock(side_effect=bad))
