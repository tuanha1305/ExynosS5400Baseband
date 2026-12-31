"""Synthetic pmsg checks. No ADB or private trial files."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import cp4a_pmsg as check

SHELL = shutil.which("bash", path=str(Path(shutil.which("od")).parent)) if (
    os.name == "nt" and shutil.which("od")) else shutil.which("bash")


def fixture():
    probe = "probe-" + "1" * 24 + "!"
    message = b"l\x3c" + bytes(8) + b"\x01" + bytes(7) + b"\x04UXNU-CHK\0" + probe.encode() + b"\0"
    return dict(stage="normal_reboot_requested", reboot_status=0, prev_pmsg_present=False,
                build=check.cp4a.BUILD, slot="_a", stamp=1, probe=probe,
                before=check.digest("a" * 8 + "-aaaa" * 3 + "-" + "a" * 12),
                match=check.digest("fixture" + probe), sha256=hashlib.sha256(message).hexdigest())


class AndroidPmsg(unittest.TestCase):
    def test_invalid_request_never_starts_adb(self):
        for field, value in (("probe", "bad"), ("stamp", True), ("stamp", 2**32), ("sha256", "0"*64),
                             ("prev_pmsg_present", True), ("stage", "written"), ("reboot_status", False),
                             ("match", ""), ("before", "x"), ("slot", "other"), ("build", "other")):
            with patch.object(check.phone_review, "usb_target") as select, self.assertRaises(ValueError):
                try:
                    check.observe(dict(fixture(), **{field: value}))
                finally:
                    select.assert_not_called()

    def test_missing_is_distinct_from_unavailable(self):
        packet = check.packet(fixture())
        self.assertEqual(check.inspect_record(lambda _: "absent", packet), "absent")
        for responses in (["0"], ["unknown"], [str(check.LIMIT+1)], ["100", "99 0"],
                          ["120", "120 2"], ["120", "error"]):
            with self.assertRaises(ValueError):
                check.inspect_record(Mock(side_effect=responses), packet)

    @unittest.skipUnless(SHELL and all(shutil.which(x) for x in ("od", "wc", "sed", "tr")), "needs POSIX tools")
    def test_binary_filter(self):
        packet = check.packet(fixture())
        with tempfile.TemporaryDirectory() as tmp:
            def read(cmd):
                if cmd.startswith("test "):
                    return str(len(raw))
                return subprocess.check_output(
                    [SHELL, "-c", cmd.replace(check.PMSG, "sample")], text=True, cwd=tmp).strip()

            for raw, expected in ((packet, "exact"), (bytes(127) + packet + bytes(512), "exact"),
                                  (packet[1:], "different"), (packet[:-1], "different"),
                                  (packet + packet, None)):
                (Path(tmp) / "sample").write_bytes(raw)
                if expected:
                    self.assertEqual(check.inspect_record(read, packet), expected)
                else:
                    with self.assertRaises(ValueError):
                        check.inspect_record(read, packet)

    def test_same_boot_changed_device_or_inconsistent_reads_rejected(self):
        first = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        second = first.replace("a", "b")
        for key, bid, last in (("fixture", first, "exact"), ("other", second, "exact"),
                               ("fixture", second, "absent"), ("fixture", second, "exact")):
            with patch.object(check.phone_review, "usb_target", return_value=("-t", "1")), \
                    patch.object(check.phone_review, "usb_reader", return_value=lambda *_: key), \
                    patch.object(check.console, "identity", return_value="_a"), \
                    patch.object(check, "privileged", return_value=bid), \
                    patch.object(check.console, "read_console", return_value=b"No kernel logs"), \
                    patch.object(check, "inspect_record", side_effect=["exact", last]):
                if key == "fixture" and bid == second and last == "exact":
                    result = check.observe(fixture())
                    self.assertTrue(result["exact_android_marker_recovered"])
                    self.assertFalse(result["physical_boot_ready"] or result["pre_linux_retention_verified"])
                else:
                    with self.assertRaises(ValueError):
                        check.observe(fixture())
