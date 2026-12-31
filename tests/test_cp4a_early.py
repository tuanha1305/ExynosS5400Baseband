"""Synthetic pre-Linux VM console records. No device or private files."""
import struct
import unittest
from pathlib import Path

from tools import cp4a_early as early, first_entry

TOKEN = "0123456789ab"
START = "Linux version test\n"
REG = "pstore: Registered ramoops as persistent store backend\n"
INIT = "Run /init as init process\n"
NONE = "VM NO RECORD\n"


class EarlyLog(unittest.TestCase):
    def test_pre_stack_marker_preserves_full_finding(self):
        marker, raw = early.record(TOKEN, 2, 0x100, early.SKIP)
        self.assertEqual(marker, "uvm-0123456789ab-2-00-ff-000100")
        self.assertEqual(raw, struct.pack("<III", 0x43474244, 41, 41)
                         + b"UXNU-VME uvm-0123456789ab-2-00-ff-000100\n")
        for args in (("broken", 1, 2, early.SKIP), (TOKEN, 3, 2, early.SKIP),
                     (TOKEN, 2, 4, 3), (TOKEN, 1, 0x80, 256)):
            with self.assertRaises(ValueError):
                early.record(*args)

    def test_no_record_needs_an_independent_boot(self):
        for backend in (False, True):
            log = START + REG * backend + INIT + NONE
            self.assertFalse(early.verify(log, None, backend))
            for bad in (log + NONE, log + "uvm-stale\n", log.rstrip(), log + START):
                with self.assertRaises(ValueError):
                    early.verify(bad, None, backend)
            with self.assertRaises(ValueError):
                early.verify(log, None, not backend)

    def test_ambiguous_truncated_and_stale_console(self):
        marker, _ = early.record(TOKEN, 1, 0x80, 3)
        event = f"VM RECOVERED {marker}\n"
        log = START + REG + INIT + event
        self.assertTrue(early.verify(log, marker, True))
        for bad in (log.replace(TOKEN, TOKEN[::-1]), log[:-1], log + event, log + NONE,
                    log + "Kernel panic", log + "UXNU-VME ", log + "prefix uvm-stale",
                    log + START, log + INIT, log + REG, START + INIT + REG + event,
                    event + START + REG + INIT, log.replace(REG, "")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                early.verify(bad, marker, True)

    def test_vm_build_cannot_replace_offline_entry(self):
        for out, mode in ((first_entry.OUT, {}), (early.cp4a.OUT, {}),
                          (Path("x"), {"signal_token": TOKEN}), (Path("x"), {"screen": True}),
                          (Path("x"), {"relay_token": TOKEN}), (Path("x"), {"cp4a": False}),
                          (Path("x"), {"vm_early_token": "NOTHEX"})):
            args = dict(cp4a=True, vm_early_token=TOKEN)
            args.update(mode)
            with self.assertRaisesRegex(ValueError, "isolated CP4A"):
                first_entry.build(None, out, **args)
