"""Synthetic Android DropBox metadata and allowlisted event sequences."""
import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from tools import cp4a_history as history

ROW = ("entry\nheader\nversion-header\nmissing\ncompressed\nvendor-kernel\nvendor\nstock\n"
       "total\ndisabled\nbounds\ndummy\nfooter\n")
INDEX = "index\nentry compressed text, 1234 bytes"
PATCHED = 1234567


class BootHistory(unittest.TestCase):
    @unittest.skipUnless(shutil.which("sed"), "needs sed with extended regular expressions")
    def test_android_filter_exports_only_known_tokens(self):
        script = history.query(PATCHED).split("sed -n -E '")[1].split("' | head")[0]
        rows = ["Searching for: SYSTEM_LAST_KMSG", "2026-01-01 11:22:33 SYSTEM_LAST_KMSG (text, 100 bytes)",
                "isPrevious: true", "Kernel: Linux version private-header", "unrelated private data",
                "No kernel logs", "[AND] kernel: addr:0x7890, size:fe5b2b"]
        for n in (*history.cp4a.SIZES[:-1], PATCHED):
            rows.append(f"[AND] ramdisk dst addr: 0x1234 size: {n:#x}({n})")
        rows += ["[AND] Ramdisk load size with padding: 42", "[AND] console is disabled",
                 "[AND] linux,initrd-start: 0x5678", "create a dummy pram buffer", "Boot info:"]
        output = subprocess.run(["sed", "-n", "-E", script], input="\n".join(rows) + "\n",
                                capture_output=True, text=True, check=True).stdout
        self.assertEqual(output, "index\n" + ROW.replace("stock", "patched"))

    def test_header_is_not_a_kernel_start(self):
        text = "index\n" + ROW + ROW.replace("stock", "patched")
        summary = history.classify(text, 2)
        self.assertEqual(summary["stock_size"], 1)
        self.assertEqual(summary["patched_size"], 1)
        self.assertEqual(summary["linux_banner"], 0)
        self.assertEqual(summary["dummy_buffer"], 2)
        self.assertEqual(summary["no_kernel_logs"], 2)
        self.assertFalse(summary["physical_boot_ready"] or summary["physical_retention_verified"])
        self.assertNotIn("version-header", json.dumps(summary))

    def test_separate_banner_does_not_identify_boot(self):
        result = history.classify("index\n" + ROW.replace("missing", "linux\npanic"), 1)
        self.assertEqual(result["linux_banner"], 1)
        self.assertEqual(result["panic_notice"], 1)
        self.assertFalse(result["identity_of_previous_boot_proven"])

    def test_ambiguous_or_incomplete_history(self):
        valid = "index\n" + ROW
        for bad in (valid.replace("vendor\n", ""), valid.replace("bounds", "other-size"),
                    valid.replace("missing", "missing\nmissing"), valid + "invalid\n",
                    valid.replace("entry", "denied"), valid + ROW, valid[:-7],
                    valid.replace("stock", "private text"), valid.replace("header\n", "")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                history.classify(bad, 1)
        for count in (0, True, 2, history.MAX_ENTRIES + 1):
            with self.assertRaises(ValueError):
                history.classify(valid, count)

    def test_no_shell_interpolation_of_untrusted_values(self):
        for value in (True, None, "1; echo x", 0, 1 << 24, *history.cp4a.SIZES):
            with self.assertRaises(ValueError):
                history.query(value)

    def test_session_is_stable_and_only_summary_is_returned(self):
        stream = "index\n" + ROW
        for duplicate, last, final in ((stream, INDEX, "5"), (stream, INDEX, "6"),
                                       (stream + ROW, INDEX, "5"), (stream, "index\nnone", "5")):
            with patch.object(history.console, "wireless_target", side_effect=[("-t", "5"), ("-t", final)]), \
                    patch.object(history.console, "identity", return_value="_a"), \
                    patch.object(history.phone_review, "usb_reader") as reader:
                reader.return_value.side_effect = [INDEX, stream, duplicate, last]
                if duplicate == stream and last == INDEX and final == "5":
                    self.assertEqual(history.observe(PATCHED, "192.0.2.1:1")["entries"], 1)
                else:
                    with self.assertRaises(ValueError):
                        history.observe(PATCHED, "192.0.2.1:1")
