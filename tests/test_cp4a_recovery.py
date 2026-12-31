from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import cp4a_recovery as recovery


class StockRecovery(unittest.TestCase):
    def test_wrong_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.zip"
            path.write_bytes(b"other release")
            with self.assertRaises(ValueError):
                recovery.prepare(path, path.parent / "output")
            self.assertFalse((path.parent / "output").exists())

    def test_reject_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "init_boot.img"
            path.write_bytes(b"replacement")
            with self.assertRaises(ValueError):
                recovery.verify(path.parent)
            self.assertEqual(path.read_bytes(), b"replacement")

    def test_reject_drift(self):
        values = {
            "ro.build.version.incremental": "16951543", "ro.boot.flash.locked": "0",
            "ro.boot.vbmeta.device_state": "unlocked", "ro.boot.verifiedbootstate": "orange",
            "ro.boot.vbmeta.hash_alg": "sha256", "ro.boot.vbmeta.digest": recovery.FACTORY_VBMETA,
            "ro.boot.vbmeta.size": "22016", "ro.build.type": "user",
        }

        def read(cmd, name):
            self.assertEqual(cmd, "getprop")
            return values[name]

        with patch.object(recovery.cp4a_console, "identity", return_value="_b"):
            self.assertEqual(recovery.snapshot(read), "_b")
            for field in values:
                with self.subTest(field=field), patch.dict(values, {field: "changed"}):
                    with self.assertRaises(ValueError):
                        recovery.snapshot(read)

    def test_session_change(self):
        for transports, slots in [(("one", "two"), ("_b", "_b")), (("one", "one"), ("_b", "_a"))]:
            with patch.object(recovery.phone_review, "usb_target", side_effect=transports), \
                    patch.object(recovery, "snapshot", side_effect=slots), self.assertRaises(ValueError):
                recovery.check_usb()
