"""No VM or phone required for the entry marker validation tests."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import entry_signal as signal


class EntrySignalTest(unittest.TestCase):
    def test_relocated_kernel_and_inputs(self):
        default = signal.placement("copy", 0x110, 0x6000, 0x22a0000)
        moved = signal.placement("moved", 0x110, 0x6000, 0x22a0000)
        for layout in (default, moved):
            self.assertEqual(layout.gki, layout.base + (2 << 20))
            self.assertEqual(layout.gki % (2 << 20), 0)
            self.assertEqual(layout.parked, layout.base + 0x110)
            self.assertEqual(layout.output, layout.base + 0x6000)
            self.assertLess(layout.output + signal.CAPACITY, layout.gki)
            self.assertLess(layout.gki + 0x22a0000, layout.tree)
            self.assertLess(layout.tree + signal.CAPACITY, layout.initrd)
        self.assertTrue(all(a != b for a, b in zip(default, moved)))
        control = signal.placement("direct", 0x110, 0, 0x22a0000)
        self.assertEqual((control.gki, control.output), (signal.GKI, signal.VIRT))

    def test_kernel_tail_fixtures_leave_file_bytes_intact(self):
        size, span = 35637760, 36306944
        for case, field in (("tree-tail", "tree"), ("initrd-tail", "initrd")):
            layout = signal.placement(case, 0x110, 0x6000, span)
            address = getattr(layout, field)
            self.assertGreaterEqual(address, layout.gki + size)
            self.assertLess(address, layout.gki + span)
        adjacent = signal.placement("adjacent", 0x110, 0x6000, span)
        self.assertEqual(adjacent.initrd, adjacent.gki + span)

    def test_bad_kernel_invalidates_previous_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            report = root / "signal.json"
            report.write_text('{"passed":true}')
            (root / "gki.Image").write_bytes(b"unexpected")
            with patch.object(signal, "OUT", root), patch.object(signal.ramoops_vm, "OUT", root):
                with self.assertRaisesRegex(ValueError, "pinned Google GKI"):
                    signal.run(root)
            self.assertEqual(json.loads(report.read_text()), {"passed": False})

    def test_fixed_width_fields(self):
        token = "0123456789ab"
        value = signal.marker(token, 2, 0xe0, 3, 0x123456789)
        self.assertEqual(value, "uvm-0123456789ab-2-e0-03-456789")
        self.assertEqual(len(value), len(signal.PLACEHOLDER))
        self.assertEqual(signal.marker(token, 1, 2, 2**64 - 1, 0),
                         "uvm-0123456789ab-1-02-ff-000000")
        for args in (("abc", 1, 0, 0), (token, 3, 0, 0), (token, 1, 256, 0), (token, 1, 0, 32)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                signal.marker(*args, 1)

    def test_only_one_empty_slot_renamed(self):
        value = signal.marker("abcdefabcdef", 1, 0xe0, 3, 2)
        old = b"prefix" + signal.PLACEHOLDER.encode() + b"\0suffix"
        new = b"prefix" + value.encode() + b"\0suffix"
        signal.check_tree(old, new, value)
        for before, after in ((old, old), (old, new[1:]), (old + old, new + new),
                              (old + new, new + new), (new, new), (old, new + b"\0")):
            with self.assertRaises(ValueError):
                signal.check_tree(before, after, value)

    def test_reject_stale_and_ambiguous_pid1_records(self):
        value = signal.marker("abcdefabcdef", 1, 0xe0, 3, 2)
        kernel = "Linux version 6.1\n"
        event = "VM NODE " + value + "\r\n"
        signal.check_serial(kernel + event, value)
        for transcript in (event, kernel, event + kernel, kernel + event * 2, kernel * 2 + event,
                           kernel + event.replace("abcdef", "123456"), kernel + event + "Kernel panic",
                           kernel + "VM NODE " + signal.PLACEHOLDER + "\n"):
            with self.assertRaises(ValueError):
                signal.check_serial(transcript, value)

    def test_bootconfig_trailer(self):
        for size in range(8, 12):
            archive = bytes(range(size))
            for wrong in (False, True):
                packed = signal.add_bootconfig(archive, wrong)
                self.assertEqual(len(packed) % 4, 0)
                self.assertEqual(packed[:size], archive)
                self.assertEqual(packed[-12:], b"#BOOTCONFIG\n")
                data = packed[size:-20]
                self.assertEqual(struct.unpack("<II", packed[-20:-12]), (len(data), sum(data)))
                value = b"different" if wrong else b"preserved"
                key = b'vmprobe.handoff = "' + value + b'"\n'
                self.assertEqual(data.rstrip(b"\0"), key)
                self.assertIn(len(data) - len(key), range(1, 5))

    def test_only_expected_pid1_error_passes_negative_control(self):
        for error in signal.PID_ERRORS.values():
            kernel = "Linux version 6.1\n"
            event = "VM FAIL " + error + "\n"
            signal.check_serial(kernel + event, "unused", error)
            for text in (event, kernel + event * 2, kernel + "VM FAIL mount\n",
                         kernel + "VM NODE unused\n", kernel + event + "Kernel panic"):
                with self.assertRaises(ValueError):
                    signal.check_serial(text, "unused", error)

    def test_copy_matches_independent_tree(self):
        name = signal.marker("abcdefabcdef", 1, 2, 2**64 - 1, 2)
        src = b"original"
        result = src + bytes(4) + name.encode() + bytes(5)

        def add_child(cmd, check):
            self.assertEqual(cmd, ["fdtput", "-c", folder / "expected.dtb", "/" + name])
            self.assertTrue(check)
            self.assertEqual(cmd[2].read_bytes(), src)
            cmd[2].write_bytes(result)

        with tempfile.TemporaryDirectory() as temp, patch("tools.entry_signal.subprocess.run", add_child):
            folder = Path(temp)
            signal.check_copy(folder, src, result, name)
            for before, after in ((src, result + b"\0"), (src, b"X" + result[1:]),
                                  (result, result + bytes(40)), (src, src)):
                with self.assertRaises(ValueError):
                    signal.check_copy(folder, before, after, name)

    def test_copy_size_requires_isolated_signal_build(self):
        with patch("tools.first_entry.subprocess.check_output") as revision:
            for token, size in ((None, 1), ("abcdefabcdef", 0), ("abcdefabcdef", True),
                                ("abcdefabcdef", 1.5), ("abcdefabcdef", (1 << 20) + 1)):
                with self.assertRaises(ValueError):
                    signal.first_entry.build(signal.first_entry.ROOT, signal_token=token,
                                             vm_initrd_bytes=size)
            revision.assert_not_called()

    def test_embedded_workspace_bounds_and_initial_contents(self):
        guard = signal.GUARD
        offset = 2 * len(guard)
        raw = bytes(4096) + guard + bytes(signal.CAPACITY) + guard + bytes(16384)
        signal.check_workspace(raw, offset)
        for invalid in (offset - 4096, offset + 1, offset + 4096):
            with self.assertRaises(ValueError):
                signal.check_workspace(raw, invalid)
        with self.assertRaises(ValueError):
            signal.check_workspace(raw[:-1], offset)
        for index in (offset - 1, offset, offset + signal.CAPACITY):
            changed = bytearray(raw)
            changed[index] ^= 1
            with self.assertRaises(ValueError):
                signal.check_workspace(changed, offset)

    def test_fourth_factory_tree_cannot_escape_size_or_digest_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            inputs = root / "inputs"
            inputs.mkdir()
            (root / "gki.Image").write_bytes(b"fixture")
            digest = hashlib.sha256(b"fixture").hexdigest()
            for i in range(4):
                (inputs / f"mp-{i}.dtb").write_bytes(b"fixture")
            large = bytes(signal.CAPACITY - 39)
            (inputs / "mp-3.dtb").write_bytes(large)
            with (patch.object(signal, "OUT", root), patch.object(signal.first_entry, "OUT", root),
                  patch.object(signal.ramoops_vm, "OUT", root), patch.object(signal.ramoops_vm, "GKI", digest),
                  patch.object(signal, "prepare") as prepare):
                for last, reason in ((digest, "reference"), (hashlib.sha256(large).hexdigest(), "workspace")):
                    hashes = [digest] * 3 + [last]
                    (root / "entry.json").write_text(json.dumps({"stock_inputs": hashes}))
                    with self.assertRaisesRegex(ValueError, reason):
                        signal.run(root)
                    self.assertFalse(json.loads((root / "signal.json").read_text())["passed"])
                prepare.assert_not_called()

    @patch("tools.entry_signal.phone_review.setup_observation", return_value={"slot_suffix": "_a"})
    def test_usb_check_never_exports_names_or_claims_execution(self, setup):
        roots = "chosen\ntimer\nmemory@80000000\ncompatible\nreserved-memory\n"
        for extra in ("", "uvm-private-example"):
            read = Mock(return_value=roots + extra)
            result = signal.usb_visibility(read)
            read.assert_called_once_with("ls", "-1", "/proc/device-tree")
            self.assertEqual(result["vm_prefix_present"], bool(extra))
            self.assertNotIn("private", str(result))
            self.assertFalse(result["physical_marker_verified"])
            self.assertFalse(result["physical_boot_ready"])
        with self.assertRaises(ValueError):
            signal.usb_visibility(Mock(return_value="timer"))
        setup.side_effect = [{"slot_suffix": "_a"}, {"slot_suffix": "_b"}]
        with self.assertRaises(ValueError):
            signal.usb_visibility(Mock(return_value=roots))

    @patch("tools.first_entry.subprocess.check_output", return_value=signal.first_entry.dxe.BASECORE)
    def test_build_isolation(self, revision):
        for opts in (dict(signal_token="abcdefabcdef"), dict(signal_token="no"),
                     dict(screen=True, signal_token="abcdefabcdef")):
            with self.assertRaises(ValueError):
                signal.first_entry.build(signal.first_entry.ROOT, **opts)
