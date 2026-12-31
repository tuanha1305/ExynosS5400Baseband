import tempfile
import unittest
from pathlib import Path

from tools import cp4a_access as access, cp4a_placement as placement


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.layout = placement.Layout((0x84000000, 0x84800000), (0x89000000, 0x89002000),
                                       (0x88000000, 0x88002703), 0x1fed)
        self.symbols = dict(_start=0, image_end=0x9000, inspect_tree=0x180)
        self.control = bytes(access.WORDS.size)
        self.relay = [0x1234, 123, 4, 40, 50, 1000, 0, 0, 0, 0]

    def check(self, words, case="relay"):
        return access.validate(self.control + access.WORDS.pack(*words), self.control, case)

    def test_phase_and_access_checks(self):
        self.assertEqual(self.check(self.relay)["deepest_stack_store"], 1000)
        for i in range(10):
            corrupt = self.relay.copy()
            corrupt[i] = 0 if corrupt[i] else 1
            with self.subTest(i=i), self.assertRaises(ValueError):
                self.check(corrupt)
        for i, value in ((0, 0x1243), (5, access.STACK + 1)):
            corrupt = self.relay.copy()
            corrupt[i] = value
            with self.assertRaises(ValueError):
                self.check(corrupt)

    def test_early_rejection_and_interruption(self):
        header = [1, 2, 0, 0, 0, 0, 0, 0, 0, 0]
        self.check(header, "header")
        header[3], header[5] = 1, 16
        with self.assertRaises(ValueError):
            self.check(header, "header")
        header[0] = 0x12
        self.check(header, "interrupt")
        with self.assertRaises(ValueError):
            self.check(header, "relay")
        header = [1, 3200, 0, 0, 0, 0, 0, 0, 0, 0]
        self.check(header, "collision")
        header[4] = 1
        with self.assertRaises(ValueError):
            self.check(header, "collision")

    def test_no_stores_on_preflight_rejection(self):
        for case in (*access.DENIED, "collision"):
            trace = [1, 4, 0, 0, 0, 0, 0, 0, 0, 0]
            self.check(trace, case)
            trace[3], trace[5] = 1, 16
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.check(trace, case)

    def test_preflight_disassembly(self):
        valid = "0: mov x0, x20\n4: cbz x2, 0x8 <preflight+0x8>\n8: ret\n"
        access.first_entry.check_leaf(valid, 12)
        for insn in ("stp x2, x3, [x4]", "strb w0, [x5]", "mov x3, sp", "ldr x1, [sp]",
                     "sub wsp, wsp, #8", "mov x18, x0", "bl 0x8", "br x0", "ret x3",
                     "b 0xc <preflight+0xc>", "b.eq 0x7 <preflight+0x7>", "msr daifset, #15"):
            with self.subTest(insn=insn), self.assertRaises(ValueError):
                access.first_entry.check_leaf(valid.replace("mov x0, x20", insn), 12)
        for text in ("", valid[:-7], valid.replace("4:", "8:")):
            with self.assertRaises(ValueError):
                access.first_entry.check_leaf(text, 12)

    def test_preflight_build_isolation(self):
        for options in ({}, dict(cp4a=True), dict(cp4a=True, runtime_abl_end=1, screen=True),
                        dict(cp4a=True, runtime_abl_end=1, vm_early_token="123456789abc")):
            with self.assertRaises(ValueError):
                access.first_entry.build(Path("."), preflight=True, **options)

    def test_missing_or_changed_trace(self):
        for blob in (b"", bytes(159), bytes(161), b"x"*80 + access.WORDS.pack(*self.relay)):
            with self.assertRaises(ValueError):
                access.validate(blob, self.control, "relay")

    def test_partial_trace_never_inherits_pass_or_addresses(self):
        header = b"x"*80
        blob = header + access.WORDS.pack(0x12, 12, 0, 10, 0, 128, 0, 1, 0, 0)
        report = access.partial(blob, header, 1, "relay")
        self.assertFalse(report["passed"] or report["physical_boot_ready"])
        self.assertEqual(report["checkpoints"], ["_start", "inspect_tree"])
        self.assertTrue(report["outside_policy"])
        self.assertNotIn("xxxxxxxx", str(report))
        for broken in (b"", blob[:-1], self.control + blob[80:]):
            self.assertEqual(access.partial(broken, header, 1, "relay")["checkpoints"], [])

    def test_guest_limits(self):
        relay = dict(self.symbols, vm_tree=0x7000, image_end=0x11c000,
                     relay_measure=0x200, copy_marked_tree=0x400)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            control = access.configure(folder, relay, self.layout, 8)
            self.assertEqual((folder / "trace.map").read_bytes(), control + bytes(80))
            self.assertEqual(access.WORDS.unpack(control)[2], self.layout.tree_window[0] + 8)
            for bad in (dict(relay, image_end=0x11bfff), dict(relay, vm_tree=0x1000),
                        dict(relay, image_end=0x200001), dict(self.symbols, inspect_tree=0x5000)):
                with self.assertRaises(ValueError):
                    access.configure(folder, bad, self.layout, 0)
            with self.assertRaises(ValueError):
                access.configure(folder, relay, self.layout, 24)

    def test_parked_check_cannot_enter_linux(self):
        for args in (dict(review=()), dict(transition=True), dict(collision=True), dict(relay=object())):
            with self.subTest(args=args), self.assertRaises(ValueError):
                placement.exercise(None, [], "virt", self.layout, 0, 1, park_check=object(), **args)
