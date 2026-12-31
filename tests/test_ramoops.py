import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import ramoops, ramoops_vm


class RamoopsTest(unittest.TestCase):
    def test_reserved_partition(self):
        tree = Mock()
        tree.children.return_value = [ramoops.NODE]
        tree.windows.return_value = [("0xfd3ff000", "0x400000")]
        fields = {"compatible": b"ramoops\0", "console-size": struct.pack(">I", 2 << 20),
                  "pmsg-size": struct.pack(">I", 2 << 20)}
        tree.prop.side_effect = lambda node, key, **opts: fields.get(key)
        result = ramoops.profile(tree)
        self.assertEqual(result["console_bytes"] + result["pmsg_bytes"], result["reserved_bytes"])
        self.assertEqual(result["dedicated_dmesg_bytes"], 0)
        self.assertFalse(result["physical_retention_verified"])
        for key, value in (("console-size", b"\0"), ("pmsg-size", None), ("status", b"disabled\0"),
                           ("compatible", b"not-ramoops\0"), ("mem-type", struct.pack(">I", 2)),
                           ("record-size", struct.pack(">I", 4096)), ("ecc-size", struct.pack(">I", 16))):
            with self.subTest(key=key), patch.dict(fields, {key: value}), self.assertRaises(ValueError):
                ramoops.profile(tree)
        tree.children.return_value = [ramoops.NODE, "/reserved-memory/second"]
        with self.assertRaises(ValueError):
            ramoops.profile(tree)
        tree.children.return_value = [ramoops.NODE]
        tree.windows.return_value = [("0xfd3ff000", "0x200000")]
        with self.assertRaises(ValueError):
            ramoops.profile(tree)

    def test_android_access_only(self):
        mount = "pstore /sys/fs/pstore pstore rw 0 0"
        replies = {
            ("readlink", "-f", ramoops.DEVICE + "/of_node"): "/sys/firmware/devicetree/base" + ramoops.NODE,
            ("readlink", "-f", ramoops.DEVICE + "/driver"): "/sys/bus/platform/drivers/ramoops",
            ("ls", "-1", "/proc/device-tree" + ramoops.NODE): "compatible\nreg\nconsole-size\npmsg-size",
            (ramoops.MOUNT,): mount,
        }
        for suffix in ("", "/console-ramoops-0", "/pmsg-ramoops-0", "/dmesg-ramoops-0"):
            replies[(f"if test -r /sys/fs/pstore{suffix}; then echo yes; else echo no; fi",)] = "no"

        def observe():
            return ramoops.android(lambda *cmd: replies[cmd])

        self.assertFalse(observe()["directory_readable"])
        self.assertFalse(any(observe()["record_readable"].values()))
        key = (ramoops.access_query("/sys/fs/pstore/console-ramoops-0"),)
        replies[key] = "yes"
        result = observe()
        self.assertTrue(result["record_readable"]["console"])
        self.assertFalse(result["log_contents_read"])
        self.assertFalse(result["physical_retention_verified"])
        for field, bad in ((key, "unknown"), ((ramoops.MOUNT,), mount + "\n" + mount),
                           ((ramoops.MOUNT,), mount.replace(" pstore rw", " tmpfs rw")),
                           (("readlink", "-f", ramoops.DEVICE + "/driver"), "other")):
            with self.subTest(key=field), patch.dict(replies, {field: bad}), self.assertRaises(ValueError):
                observe()

    def test_reject_foreign_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "not-factory.zip"
            archive.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "factory SHA-256"):
                ramoops_vm.extract(archive)

    def test_newc_fixture(self):
        raw = ramoops_vm.initrd(b"Guest fixture")
        files = {}
        offset = 0
        while offset < len(raw):
            self.assertEqual(raw[offset:offset+6], b"070701")
            fields = [int(raw[i:i+8], 16) for i in range(offset+6, offset+110, 8)]
            offset += 110
            name = raw[offset:offset+fields[11]-1].decode()
            offset = (offset + fields[11] + 3) & ~3
            files[name] = (fields[1], fields[9:11], raw[offset:offset+fields[6]])
            offset = (offset + fields[6] + 3) & ~3
        self.assertEqual(list(files)[-1], "TRAILER!!!")
        self.assertEqual(files["init"][2], b"Guest fixture")
        self.assertEqual(files["dev/ttyAMA0"][1], [204, 64])
        self.assertNotIn("dev/mem", files)
        self.assertEqual(offset, len(raw))

    def test_recovery_requires_new_boot_and_matching_token(self):
        boot = "Linux version 6.1\npstore: Registered ramoops as persistent store backend\n"
        goals = ["VM WRITTEN test", "VM RECOVERED test"]
        first = boot + goals[0] + "\n"
        both = first + boot + goals[1] + "\n"
        self.assertEqual(ramoops_vm.validate(both, goals, 1, True), goals)
        self.assertIsNone(ramoops_vm.validate(both[:-2], goals, 1, True))
        for bad in (both.replace("RECOVERED test", "RECOVERED stale"), first + goals[1] + "\n",
                    both.replace("pstore:", "absent:"), both + "Kernel panic", both + goals[1] + "\n"):
            with self.assertRaises(RuntimeError):
                ramoops_vm.validate(bad, goals, 1, True)
