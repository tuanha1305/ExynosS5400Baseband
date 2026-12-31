"""No VM or phone required for the entry marker validation tests."""
import unittest
from unittest.mock import Mock, patch

from tools import entry_signal as signal


class EntrySignalTest(unittest.TestCase):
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
