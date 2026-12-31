import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from tools import boot_logs as logs


HEADER = b"Build fingerprint: 'google/stallion/stallion:17/CP3A.261005.005/123:user/release-keys'\r\n"
KMSG = b"------ LAST KMSG (/sys/fs/pstore/console-ramoops-0) ------\n"
LOGCAT = b"------ LAST LOGCAT (logcat -L -b all -v threadtime -d *:v) ------\n"
LINE = b"[    1.000000][    T1] private log text\n"


class BootLogTest(unittest.TestCase):
    def test_indices_and_permissions(self):
        self.assertEqual(logs.index("index\nnone")["status"], "empty")
        self.assertEqual(logs.index("denied")["status"], "denied")
        for raw in ("", "none", "index", "index\nnone\nentry text, 5 bytes", "index\nentry private"):
            self.assertEqual(logs.index(raw), {"status": "unknown"})
        raw = ("index\nentry compressed text, 38 bytes\nentry data, 5 bytes\n"
               "entry contents lost\nentry no file\nentry text, 0 bytes")
        self.assertEqual(logs.index(raw), {"status": "listed", "retained": 2, "unavailable": 3})

    def test_only_selected_metadata(self):
        replies = {("service", "check", "dropbox"): "Service dropbox: found",
                   ("service", "check", "bugreport"): "Service bugreport: found"}
        for tag, raw in zip(logs.TAGS, ("index\nentry text, 45 bytes", "index\nnone")):
            cmd = logs.query(tag)
            self.assertTrue(cmd.startswith(f"dumpsys dropbox --file {tag} | sed "))
            self.assertNotIn("--print", cmd)
            replies[cmd,] = raw
        with self.assertRaises(ValueError):
            logs.query("unrelated")
        result = logs.android(lambda *args: replies[args])
        self.assertEqual(result["tags"]["SYSTEM_BOOT"]["retained"], 1)
        self.assertEqual(result["tags"]["SYSTEM_LAST_KMSG"]["status"], "empty")
        self.assertFalse(result["report_requested"] or result["entry_contents_read"])
        replies["service", "check", "dropbox"] = "Service dropbox: not found"
        self.assertEqual(logs.android(lambda *args: replies[args])["tags"], {})

    def test_classify_without_disclosing_payload(self):
        raw = HEADER + KMSG + LINE + LOGCAT + b"01-02 12:34:56.789  123 234 I test: private\n"
        report = logs.scan(io.BytesIO(raw))
        self.assertEqual(report["last_kmsg"], "records")
        self.assertEqual(report["last_logcat"], "records")
        self.assertFalse(report["previous_boot_verified"] or report["physical_retention_verified"])
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("stallion", json.dumps(report))

    def test_boundaries_and_errors(self):
        for raw, result in (
                (LINE, "absent"), (KMSG, "empty"), (KMSG + b"unfamiliar\n", "unrecognized"),
                (KMSG + b"------ KERNEL LOG (logcat -b kernel) ------\n" + LINE, "empty"),
                (KMSG + b"\t(skipped on dry run)\n", "error"),
                (KMSG + LINE + b"*** /sys/fs/pstore/console-ramoops-0: Timed out\n", "error"),
                (b"*** Error dumping /proc/last_kmsg (LAST KMSG): Permission denied\n", "error"),
                (KMSG.replace(b"/sys/fs/pstore/console-ramoops-0", b"/unrelated") + LINE, "absent"),
                (KMSG.replace(b"/sys/fs/pstore/console-ramoops-0", b"/proc/last_kmsg") + LINE, "records")):
            with self.subTest(expected=result):
                self.assertEqual(logs.scan(io.BytesIO(HEADER + raw))["last_kmsg"], result)
        self.assertEqual(logs.scan(io.BytesIO(HEADER + LOGCAT + b"--------- beginning of main\n"))
                         ["last_logcat"], "empty")

    def test_reject_ambiguous_and_oversized(self):
        for raw in (KMSG + LINE, HEADER.replace(b"stallion", b"komodo"), HEADER.replace(b"005", b"007"),
                    HEADER * 2, HEADER + KMSG * 2, HEADER + b"x" * ((1 << 20) + 1)):
            with self.assertRaises(ValueError):
                logs.scan(io.BytesIO(raw))
        with patch.object(logs, "LIMIT", 64), self.assertRaises(ValueError):
            logs.scan(io.BytesIO(HEADER))

    def test_long_unrelated_lines_are_drained_at_newlines(self):
        prefix = HEADER + b"------ OTHER ------\n" + b"padding\n" * 8192
        oversized = b"x" * (logs.LINE_LIMIT + 1)
        # A header-like continuation must not be parsed as a second section.
        raw = prefix + oversized + KMSG + oversized + b"\r\n" + KMSG + LINE
        report = logs.scan(io.BytesIO(raw))
        self.assertEqual(report["last_kmsg"], "records")
        self.assertEqual(report["last_logcat"], "absent")
        self.assertEqual(logs.scan(io.BytesIO(prefix + oversized))["last_kmsg"], "absent")
        for beginning in (KMSG, LOGCAT, b"------ ", b"*** Error dumping ", b"Build fingerprint:"):
            with self.subTest(beginning=beginning), self.assertRaises(ValueError):
                logs.scan(io.BytesIO(prefix + beginning + oversized))
        with patch.object(logs, "LIMIT", len(prefix + oversized) + 2), self.assertRaises(ValueError):
            logs.scan(io.BytesIO(prefix + oversized + b"more\n"))

    def test_collection_failures_stay_distinct_and_private(self):
        for error, expected in ((b"No such file or directory", "source_missing"),
                                (b"Permission denied", "access_denied")):
            raw = (HEADER + LOGCAT + b"*** private command failed: exit code 1\n"
                   b"------ OTHER ------\n*** Error dumping /proc/last_kmsg (LAST KMSG): " + error + b"\n")
            result = logs.scan(io.BytesIO(raw))
            self.assertEqual(result["last_kmsg_error"], expected)
            self.assertEqual(result["last_logcat_error"], "nonzero_exit")
            self.assertEqual(result["last_kmsg"], "error")
            self.assertEqual(result["last_logcat"], "error")
            self.assertFalse(result["previous_boot_verified"])
            self.assertNotIn("private", json.dumps(result))

    def test_board_header_is_not_recovery_evidence(self):
        header = b"------ Ramdump misc file: abl.log (i:0x54 size:0x10000) ------\r\n"
        error = b"*** Ramdump misc file: abl.log: File not found\n"
        for raw, state in ((header + LINE, "header_present"), (error, "read_failed"),
                           (header.replace(b"0x54", b"private"), "unrecognized"),
                           (b"unrelated " + header, "absent")):
            self.assertEqual(logs.board_header(io.BytesIO(raw)), state)
        for raw in (header + error, header * 2, b"x" * (logs.LINE_LIMIT + 1)):
            with self.assertRaises(ValueError):
                logs.board_header(io.BytesIO(raw))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("main_entry.txt", "bugreport-ok.txt")
                z.writestr("bugreport-ok.txt", HEADER)
                z.writestr("dumpstate_board.bin", header)
            self.assertEqual(logs.inspect(path, board=True)["board_abl"], "board_report_absent")
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("dumpstate_board.txt", header + LINE)
            result = logs.inspect(path, board=True)
            self.assertEqual(result["board_abl"], "header_present")
            self.assertFalse(result["previous_boot_verified"] or result["physical_retention_verified"])
            self.assertNotIn("private", json.dumps(result))
            self.assertNotIn("0x54", json.dumps(result))
            with warnings.catch_warnings(), zipfile.ZipFile(path, "a") as z:
                warnings.simplefilter("ignore", UserWarning)
                z.writestr("dumpstate_board.txt", error)
            self.assertNotIn("board_abl", logs.inspect(path))
            with self.assertRaises(ValueError):
                logs.inspect(path, board=True)

    def test_archive_selection_and_no_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.zip"
            for target, copies, valid in (("bugreport-ok.txt", 1, True), ("../bugreport-ok.txt", 1, False),
                                          ("bugreport-ok.txt", 2, False), ("bugreport-ok.txt", 0, False)):
                with warnings.catch_warnings(), zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                    warnings.simplefilter("ignore", UserWarning)
                    z.writestr("main_entry.txt", target)
                    z.writestr("bugreport-decoy.txt", HEADER + KMSG + LINE)
                    for _ in range(copies):
                        z.writestr(target, HEADER + LOGCAT)
                if valid:
                    self.assertEqual(logs.inspect(path)["last_kmsg"], "absent")
                else:
                    with self.assertRaises(ValueError):
                        logs.inspect(path)
                self.assertEqual(list(path.parent.iterdir()), [path])
