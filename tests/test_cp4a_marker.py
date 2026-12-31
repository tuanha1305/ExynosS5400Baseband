import json
from pathlib import Path
import struct
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, Mock

from tools import cp4a_console as console, cp4a_marker as marker, cp4a_placement as placement


class MarkerTests(unittest.TestCase):
    layout = placement.Layout((0x84000000, 0x84800000), (0x89000000, 0x89002000),
                              (0x88000000, 0x88002703), 0x1ff0)

    def test_virt_cells_preserve_addresses(self):
        source = struct.pack(">4Q", 0x100000001, 0xffffffff, 0xff00, 0x100)
        self.assertEqual(marker.narrow_reg(source), [1, 1, 0xffffffff, 0, 0xff00, 0x100])
        for bad in (b"", source[1:], struct.pack(">QQ", 0, 1 << 32),
                    struct.pack(">QQ", (1 << 64)-1, 1), bytes(16)):
            with self.assertRaises(ValueError):
                marker.narrow_reg(bad)

    def test_guarded_marker_requires_paired_inputs(self):
        for options in (dict(kernel="gki"), dict(header="plugin")):
            with self.assertRaisesRegex(ValueError, "plugin header"):
                marker.run(None, None, None, **options)

    def test_interrupted_handoff_does_not_report_linux_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.json"
            marker.publish(path, {"passed": True})
            log = marker.BootLog(path, 2, 1)
            log.record("prepared")
            with self.assertRaises(ValueError):
                log.record("pid1")
            log.record("preflight")
            log.record("gki_entry")
            interrupted = json.loads(path.read_text())
            self.assertFalse(interrupted["passed"] or interrupted["physical_boot_ready"])
            self.assertEqual(interrupted["last_marked_boot"]["checkpoints"],
                             ["prepared", "preflight", "gki_entry"])
            log.record("pid1")
            with self.assertRaises(ValueError):
                log.record("pid1")
            self.assertFalse(json.loads(path.read_text())["passed"])
            self.assertFalse(path.with_suffix(".tmp").exists())

    def test_guarded_checkpoint_order(self):
        control = bytes(80)
        for case, path, reads, stores, depth in (("preflight_stop", 1, 0, 0, 0),
                                                ("nonvirt", 0x123, 0, 70, 16),
                                                ("stale", 0x1234, 4, 70, 16)):
            trace = [path, 21, reads, stores, 0, depth, 0, 0, 0, 0]
            def check():
                marker.cp4a_access.validate(control + struct.pack("<10Q", *trace), control, case)
            check()
            for index in (0, 2, 4, 7):
                trace[index] += 1 if index != 2 or not reads else -reads
                with self.subTest(case=case, word=index), self.assertRaises(ValueError):
                    check()
                trace[index] = {0: path, 2: reads, 4: 0, 7: 0}[index]

    def test_shift_and_growth_across_page(self):
        shifted = marker.shifted_layout(self.layout, 0x84002000)
        self.assertEqual(shifted, placement.Layout((0x84200000, 0x84a00000),
                         (0x84002000, 0x84005000), self.layout.initrd, 0x2018))

    def test_invalid_windows(self):
        for target in (0x84000000, 0x84002001, 0x841fe000, 0x84200000):
            with self.subTest(target=target), self.assertRaises(ValueError):
                marker.shifted_layout(self.layout, target)
        for layout in (replace(self.layout, tree_size=39),
                       replace(self.layout, tree_size=marker.relay.CAPACITY - 39),
                       replace(self.layout, initrd=(0x849fffff, 0x85000000)),
                       replace(self.layout, initrd=(0x88000000, 0x89000001))):
            with self.subTest(layout=layout), self.assertRaises(ValueError):
                marker.shifted_layout(layout, 0x84002000)

    def test_never_run_phone_tree_or_collision(self):
        for options in (dict(review=(), transition=True), dict(collision=True, transition=True), {}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                placement.exercise(None, [], "virt", self.layout, 0, 1, relay=object(), **options)

    def test_debugger_read(self):
        ask = Mock(side_effect=["00"*1024, "ab"])
        self.assertEqual(marker.read_guest(ask, 4096, 1025), bytes(1024) + b"\xab")
        ask.assert_called_with("m1400,1")
        for response in ("", "0000", "E01"):
            with self.subTest(response=response), self.assertRaises(ValueError):
                marker.read_guest(lambda _: response, 0, 1)

    def test_rejection_guards_and_workspace(self):
        base = self.layout.image[0]
        output = base + 0x2000
        pointer = self.layout.tree_window[0]
        guard = marker.entry_signal.GUARD
        symbols = dict(vm_tree=0x2000, parked=0x100, image_end=0x120000)
        folder = MagicMock()
        (folder / "virt.dtb").read_bytes.return_value = bytes(self.layout.tree_size)
        probe = marker.Probe(folder, symbols, "123456789abc", reject=True)
        regs = [0]*34
        regs[19:23] = pointer, 4, 2, (1 << 64)-1
        regs[31:] = base + symbols["image_end"], base + symbols["parked"], 0x3c5
        guards = (output - len(guard), output + marker.relay.CAPACITY)

        def ask(command):
            if command == "g":
                return struct.pack("<33QI", *regs).hex()
            if command.startswith("m"):
                address, size = (int(v, 16) for v in command[1:].split(","))
                data = bytearray(size)
                for start in guards:
                    if start <= address < start + len(guard):
                        data[:] = guard[address-start:address-start+size]
                if address == corrupt:
                    data[0] ^= 1
                return data.hex()
            return "T05" if command == "c" else "OK"

        corrupt = None
        probe.check(ask, self.layout, pointer, 1)
        for corrupt in (*guards, pointer, output):
            with self.subTest(address=corrupt), self.assertRaises(ValueError):
                probe.check(ask, self.layout, pointer, 1)

    def test_missing_duplicate_or_misordered_comparison(self):
        for message in ("", "FDT views agree\n"*2, "FDT views agree\nVM NO NODE\n"):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, "FDT comparison"):
                marker.verify("Linux\n" + message + "ACCESS uid0\nVM NO NODE\n", {}, None, (), 1)

    def test_clean_android_root_views(self):
        nodes = list(console.ROOT_NODES) + ["cpus"]
        tree = Mock()
        tree.children.return_value = ["/" + n for n in nodes]
        listing = [n + "/" for n in nodes]
        summary = console.marker_baseline(tree, listing + ["compatible"])
        self.assertTrue(summary["unmarked"])
        self.assertFalse(summary["physical_marker_verified"])
        for bad in (listing[:-1] + ["cpus"], listing + ["uxr-old"], listing + ["cpus"]):
            with self.assertRaises(ValueError):
                console.marker_baseline(tree, bad)
        for bad in (nodes[1:], nodes + ["timer"], nodes + ["uvm-old"],
                    nodes + ["uxr-123456789abc-1-02-ff-000003"]):
            for raw, proc in ((nodes, bad), (bad, nodes)):
                tree.children.return_value = ["/" + n for n in raw]
                with self.subTest(raw=raw, proc=proc), self.assertRaises(ValueError):
                    console.marker_baseline(tree, [n + "/" for n in proc])
