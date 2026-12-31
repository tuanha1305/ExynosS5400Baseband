"""Output and freshness checks with synthetic data only."""
import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch

from tools import cp4a_console as console, cp4a_output as output, entry_signal as signal
from tests.test_cp4a import record

NODE = signal.marker("0123456789ab", 1, 0xe0, 3, 0x123456)
MESSAGE = "[   1.234567][    T1] UXNU-VM1 " + NODE + "\n"
ROOT = ["chosen", "reserved-memory", "timer", "memory@80000000"]
LINUX = "Linux version test\n"
BACKEND = "[ 0.001] pstore: Registered ramoops as persistent store backend\n"
TRACE = LINUX + BACKEND + MESSAGE + "VM NODE " + NODE + "\n" + LINUX + BACKEND + "VM RECOVERED " + NODE + "\n"


class OutputTest(unittest.TestCase):
    def test_two_separate_kernel_boots(self):
        self.assertEqual(output.verify_log(TRACE, "reference", NODE),
                         dict(boots=2, marker_seen=True, recovered=True))
        direct = LINUX + BACKEND + "VM FAIL unmarked\n"
        self.assertFalse(output.verify_log(direct, "direct", signal.PLACEHOLDER)["marker_seen"])
        absent = TRACE.replace(BACKEND, "").replace("RECOVERED " + NODE, "NO RECORD")
        self.assertFalse(output.verify_log(absent, "no-backend", NODE)["recovered"])
        for bad in (direct + MESSAGE, direct + "VM RECOVERED " + NODE + "\n"):
            with self.assertRaises(ValueError):
                output.verify_log(bad, "direct", signal.PLACEHOLDER)

    def test_stale_ambiguous_or_misordered_recovery_is_not_evidence(self):
        for bad in (TRACE.replace("RECOVERED uvm-0", "RECOVERED uvm-1"),
                    TRACE.replace(MESSAGE, ""), TRACE.replace(MESSAGE, MESSAGE*2),
                    TRACE.replace(BACKEND, "", 1), TRACE.replace(LINUX, "", 1),
                    TRACE.rstrip(), TRACE.replace(BACKEND, "").replace(LINUX, LINUX+BACKEND*2, 1),
                    TRACE.replace(BACKEND + MESSAGE, MESSAGE + BACKEND),
                    TRACE + "Kernel panic\n", TRACE + LINUX,
                    TRACE.replace("NODE", "RECOVERED"), MESSAGE + TRACE.replace(MESSAGE, "")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                output.verify_log(bad, "reference", NODE)
        with self.assertRaises(ValueError):
            output.verify_log(TRACE, "reference", NODE[:-1] + "0")

    def test_marker_must_be_complete_and_unambiguous(self):
        self.assertEqual(console.console_marker(MESSAGE), NODE)
        self.assertIsNone(console.console_marker("stock log\n"))
        for bad in (MESSAGE[:-1], "unrelated " + MESSAGE, MESSAGE + MESSAGE,
                    MESSAGE.replace("-1-", "-9-"), MESSAGE.replace(NODE, signal.PLACEHOLDER),
                    MESSAGE.rstrip() + "x\n", "UXNU-VM1 \n"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                console.console_marker(bad)

    def test_usb_output_does_not_disclose_record_or_node(self):
        raw = b"[  7.000] [I] [AND] kernel: addr:0xabcdef, size:fe5b2b\r\nNo kernel logs\n"
        previous = {**record(), "source_sha256": hashlib.sha256(raw).hexdigest()}
        report = console.summarize(raw, ROOT, previous)
        self.assertTrue(report["stock_length_matches"])
        self.assertTrue(report["kernel_log_absent_notice"])
        self.assertTrue(report["same_console_as_baseline"])
        self.assertFalse(report["vm_node_present"])
        report = console.summarize(raw + MESSAGE.encode(), ROOT + [NODE], previous)
        self.assertFalse(report["same_console_as_baseline"])
        self.assertTrue(report["vm_values_agree"])
        self.assertFalse(report["physical_boot_ready"])
        self.assertFalse(report["physical_marker_verified"])
        self.assertFalse(report["physical_retention_verified"])
        for fragment in ("abcdef", "fe5b2b", NODE, previous["source_sha256"]):
            self.assertNotIn(fragment, json.dumps(report))
        self.assertFalse(console.summarize(MESSAGE.encode(), ROOT + [NODE[:-1] + "0"])["vm_values_agree"])
        for data, names in ((b"", ROOT), (b"x"*(console.LIMIT+1), ROOT), (raw*2, ROOT),
                            (raw, []), (raw, ROOT+[NODE]*2), (raw, ROOT+["uvm-garbage"])):
            with self.assertRaises(ValueError):
                console.summarize(data, names)

    def test_wireless_requires_exact_online_stallion(self):
        endpoint = "192.0.2.1:34567"
        row = endpoint + " device product:stallion device:stallion transport_id:17\n"
        other = row.replace(endpoint, "usb-fixture").replace(":17", ":20")
        with patch.object(console.subprocess, "run") as run:
            for bad in ("", "host:1234", "192.0.2.1:65536", "192.0.2.1:0", endpoint + " "):
                with self.assertRaises(ValueError):
                    console.wireless_target(bad)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0, (other + row).encode())
            self.assertEqual(console.wireless_target(endpoint), ("-t", "17"))
            self.assertEqual(run.call_args.args[0], ["adb", "devices", "-l"])
            for invalid in ("", row * 2, row.replace(" device ", " offline "),
                            row.replace("product:stallion", "product:komodo"),
                            row.replace("device:stallion", "device:komodo"),
                            row.replace(":17", ":0"), row.replace(":17", ":17 transport_id:18")):
                run.return_value = subprocess.CompletedProcess([], 0, (other + invalid).encode())
                with self.assertRaises(ValueError):
                    console.wireless_target(endpoint)

    def test_wireless_never_falls_back_to_usb(self):
        endpoint = "192.0.2.1:34567"
        pinned = ("-t", "17")
        for last in (pinned, ("-t", "18")):
            with patch.object(console, "wireless_target", side_effect=[pinned, last]), \
                    patch.object(console.phone_review, "usb_target") as usb, \
                    patch.object(console.phone_review, "usb_reader", return_value=lambda *_: "\n".join(ROOT)), \
                    patch.object(console, "identity", return_value="_a"), \
                    patch.object(console, "read_console", return_value=b"No kernel logs\n") as read:
                if last == pinned:
                    report = console.observe(wireless=endpoint)
                    self.assertTrue(report["kernel_log_absent_notice"])
                    self.assertNotIn(endpoint, json.dumps(report))
                else:
                    with self.assertRaises(ValueError):
                        console.observe(wireless=endpoint)
                read.assert_called_once_with(pinned)
                usb.assert_not_called()

    def test_usb_stops_on_transport_or_slot_change_and_read_denial(self):
        target = ("-t", "123")
        for changed, slot, status in ((True, "_a", 0), (False, "_b", 0), (False, "_a", 1)):
            with patch.object(console.phone_review, "usb_target", side_effect=[target, None if changed else target]), \
                    patch.object(console.phone_review, "usb_reader", return_value=lambda *_: "\n".join(ROOT)), \
                    patch.object(console, "identity", side_effect=["_a", slot]), \
                    patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess([], status, b"log")) as run:
                with self.assertRaises(ValueError):
                    console.usb()
                self.assertEqual(run.call_args.args[0], ["adb", *target, "shell", "-T", "head", "-c",
                                                        str(console.LIMIT+1), console.CONSOLE])
