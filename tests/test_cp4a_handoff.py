"""Synthetic CP4A bootloader transcript, VM initrd and debugger controls."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tests.test_cp4a import record
from tools import boot_layout, cp4a, cp4a_console, cp4a_handoff as vm, entry_signal, handoff_image
from tools import ramdisk_vm, ramoops_vm

try:
    import lz4.block
except ImportError:
    lz4 = None


def transcript(dst=0x91000000, delta=0):
    ref = record()
    lines = ["[AND] kernel: addr:0x80001000, size:fe5b2b"]
    sizes = (*cp4a.SIZES[:-1], cp4a.SIZES[-1] + delta)
    for name, n, pad in zip(ref["copy_order"], sizes, ref["padding"]):
        lines += [f"[AND] {name} copy", f"[AND] ramdisk dst addr: {dst:#x} src addr: 0x1234 size: {n:#x}({n})",
                  f"[AND] padding prepended: {pad}"]
        dst += n + pad
    (a, b), (c, d) = ref["secure"]
    start, end = ref["initrd"]
    lines += [f"[AND] Ramdisk load size with padding: {ref['copy_total'] + delta}", "[DTBO] SOC DTB: index:2",
              "[DTBO] DTBO match: id 0x61306, rev 0x10000",
              f"[BOOT] secure dram base {a:#x}, size {b-a:#x}",
              f"[BOOT] secure PGTBL base {c:#x}, size {d-c}",
              f"[AND] linux,initrd-start: {start:#x}, linux,initrd-end: {end + delta:#x}"]
    return "".join(f"[ 1.000] [I] {line}\r\n" for line in lines).encode()


def baseline(raw):
    return dict(record(), source_sha256=hashlib.sha256(raw).hexdigest())


class DecemberHandoff(unittest.TestCase):
    def test_runtime_console_is_separate_from_stock(self):
        prev = baseline(transcript())
        a, b = prev["initrd"]
        for delta in (-20000, 4096):
            data = transcript(delta=delta)
            current = dict(build=cp4a.BUILD, privileged=True, android_after_patch=True,
                           initrd=[a, b + delta])
            size = cp4a.SIZES[-1] + delta
            checked = cp4a_console.compare_runtime(data, prev, current, size)
            self.assertTrue(checked["final_bounds_match"])
            self.assertFalse(checked["loaded_contents_verified"] or checked["fresh_boot_proven"])
            self.assertNotIn(str(a), json.dumps(checked))
            with self.assertRaises(ValueError):
                cp4a_console.compare_handoff(data, prev)
            for bad in (data[:-2], data + data, transcript(), data.replace(b"size:fe5b2b", b"size:0")):
                with self.assertRaises(ValueError):
                    cp4a_console.compare_runtime(bad, prev, current, size)
            for change in (dict(initrd=[a, b]), dict(initrd=[a, b + delta + 1]), dict(privileged=False),
                           dict(initrd=[a, -1]), dict(build="other"), dict(android_after_patch=False)):
                with self.assertRaises(ValueError):
                    cp4a_console.compare_runtime(data, prev, dict(current, **change), size)
            for n in (True, 0, size + 1, cp4a.SIZES[-1]):
                with self.assertRaises(ValueError):
                    cp4a_console.compare_runtime(data, prev, current, n)

    def test_logged_pointers_do_not_establish_placement(self):
        for dst in (0x91000000, 0x81000000):
            raw = transcript(dst)
            result = cp4a_console.compare_handoff(raw, baseline(raw))
            self.assertEqual(result["copy_destination_equals_initrd_start"], dst == 0x81000000)
            self.assertFalse(result["kernel_placement_verified"])
            self.assertFalse(result["address_translation_verified"])
            self.assertTrue(all(type(x) is bool for x in result.values()))
            self.assertNotIn("1234", json.dumps(result))

    def test_reject_stale_mixed_or_inconsistent_log(self):
        raw = transcript()
        with self.assertRaises(ValueError):
            cp4a_console.compare_handoff(raw + b"\n", baseline(raw))
        for bad in (raw*2, raw.rstrip(), raw.replace(b"0x91000000", b"0x91000001"),
                    raw.replace(b"fe5b2b", b"fe5b2c"), raw.replace(b"0x61306", b"0x61305"),
                    raw.replace(b"0x1234", b"0xffffffffffffffff"),
                    raw.replace(b"prepended: 19", b"prepended: 0"),
                    raw.replace(b"kernel ramdisk copy", b"ramdisk copy"),
                    raw.replace(b"index:2", b"index:3"), raw.replace(b"0x81000000", b"0x81001000"),
                    raw.replace(b"(6643117)", b"(6643116)")):
            with self.assertRaises(ValueError):
                cp4a_console.compare_handoff(bad, baseline(bad))
        for key, value in (("padding", [False, 19, 9]), ("copy_total", 51182691.0), ("remaining", 32.0)):
            with self.assertRaises(ValueError):
                cp4a.validate_observation(dict(record(), **{key: value}))

    @unittest.skipIf(lz4 is None, "independent LZ4 decoder required")
    def test_partition_padding_and_synthetic_bootconfig(self):
        init = ramoops_vm.initrd(b"sample", proc=True)
        extent = record()["copy_total"] + 4097
        data = ramdisk_vm.december_initrd(init, extent)
        self.assertEqual(len(data), extent)
        pos = 0
        for i, n in enumerate(ramdisk_vm.CP4A_PARTS):
            pad = (0, 19, 0, 9)[i]
            self.assertEqual(data[pos:pos+pad], bytes(pad))
            pos += pad
            archive = boot_layout.unpack_legacy(data[pos:pos+n])
            self.assertTrue(archive.startswith(b"070701"))
            if i < 3:
                self.assertEqual(archive.count(f"vm-part-{i}".encode()), 2)
            else:
                self.assertTrue(archive.startswith(init))
            pos += n
        self.assertEqual(pos, record()["copy_total"])
        length, checksum = struct.unpack_from("<II", data, -20)
        self.assertFalse(any(data[pos:-20-length]))
        self.assertEqual(sum(data[-20-length:-20]), checksum)
        self.assertEqual(data[-12:], b"#BOOTCONFIG\n")

    def test_reject_mixed_vm_profiles_before_compilation(self):
        for length in (0, True, 1 << 31, record()["copy_total"]):
            with self.assertRaises(ValueError):
                ramdisk_vm.december_initrd(b"", length)
        with patch.object(entry_signal.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                entry_signal.prepare(None, None, "", "combined", 0x22a0000, cp4a_extent=51200000)
            run.assert_not_called()

    def test_require_all_board_stops(self):
        board = dict(passed=True, kernel_entered=False, physical_boot_ready=False,
                     stock_inputs=list(cp4a.TREES), kernel_sha256=cp4a.GKI,
                     cases=handoff_image.expected_results(), host_tree_audit=handoff_image.expected_audits(),
                     fixture_bytes=entry_signal.OFFSET + 0x22c0000)
        vm.validate_board(board)
        for key, value in (("kernel_entered", True), ("kernel_sha256", ramoops_vm.GKI),
                           ("host_tree_audit", {}), ("cases", {}), ("physical_boot_ready", True)):
            with self.assertRaises(ValueError):
                vm.validate_board({**board, key: value})

    def test_require_pid1_after_kernel_and_complete_token(self):
        key, token = "combined-el1", "abcdef123456"
        node = entry_signal.marker(token, 1, 2, (1 << 64)-1, 3)
        info = dict(result="matched entry registers", node=node)
        event = "Run /init as init process\n"
        log = "Linux version sample\n" + event + "VM NODE " + node + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / (key + ".log")
            path.write_bytes(log.encode())
            vm.check_virt(folder, key, info, token, 1)
            for text in (log.rstrip(), log.replace(event, ""), log + event, log.replace(event, "")+event,
                         log.replace(node, node[:-1])):
                path.write_bytes(text.encode())
                with self.assertRaises(ValueError):
                    vm.check_virt(folder, key, info, token, 1)
