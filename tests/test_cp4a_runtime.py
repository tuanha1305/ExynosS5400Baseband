from pathlib import Path
import unittest

from tools import bootloader, cp4a_runtime, first_entry, ram


class RuntimeReview(unittest.TestCase):
    def test_synthetic_extension_is_deny_only(self):
        lo, hi = bootloader.ABL
        baseline = ram.header(cp4a=True)
        end = hi + 4096
        extended = ram.header(cp4a=True, runtime_abl_end=end)
        self.assertIn(f"{{0x{lo:x}ULL, 0x{end:x}ULL}}", extended)
        self.assertIn(f"#define STALLION_ABL_BYTES 0x{end-lo:x}ULL", extended)
        self.assertEqual(baseline, ram.header(cp4a=True, runtime_abl_end=hi))
        self.assertNotEqual(baseline, extended)

    def test_untrusted_extent(self):
        _, hi = bootloader.ABL
        for end in (False, hi - 4096, hi + 1, ram.BANKS[0] + ram.BANK_BYTES + 4096):
            with self.subTest(end=end), self.assertRaises(ValueError):
                ram.header(cp4a=True, runtime_abl_end=end)
        with self.assertRaises(ValueError):
            ram.header(runtime_abl_end=hi)

    def test_runtime_build_isolation(self):
        for kwargs in ({}, {"cp4a": True}, {"cp4a": True, "screen": True},
                       {"cp4a": True, "relay_token": "123456abcdef"}):
            with self.assertRaises(ValueError):
                first_entry.build(Path("."), runtime_abl_end=bootloader.ABL[1] + 4096, **kwargs)

    def test_iomem_correspondence(self):
        covered = cp4a_runtime.covered
        reserved = ("reserved", 10, 100)
        covered([reserved, ("System RAM", 100, 110)], 12, 100)
        for records in ([], [("reserved", 12, 99)], [("System RAM", 0, 101)],
                        [reserved, ("Kernel code", 99, 102)], [reserved, ("reserved", 2, 2)],
                        [reserved, ("reserved", False, 5)]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                covered(records, 12, 100)
