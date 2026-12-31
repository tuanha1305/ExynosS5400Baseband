import struct
import unittest
from unittest.mock import Mock, patch

from tools import debug_logs as logs


def cells(*handles):
    return struct.pack(f">{len(handles)}I", *handles)


class DebugLogsTest(unittest.TestCase):
    def setUp(self):
        paths = [logs.RESERVED + name for name in logs.SNAPSHOT] + [logs.KINFO, logs.BLDR, logs.DSS]
        handles = dict(enumerate(paths, 100))
        self.props = props = {}
        for path in paths:
            props[path, "no-map"] = b""
        for name in logs.DISABLED:
            props[logs.RESERVED + name, "status"] = b"disabled\0"
        for name, driver in logs.DRIVERS.items():
            props["/" + name, "compatible"] = f"google,{driver}\0".encode()
            props["/" + name, "memory-region"] = cells(*range(100, 109)) if name == "dss" else cells(109)
        self.windows = {k: [v] for k, v in logs.WINDOWS.items()}
        children = {"/": ["/dss", "/dss-debug-kinfo", "/debug-kinfo", "/bus"], "/bus": ["/bus/other"]}
        self.tree = Mock()
        self.tree.children.side_effect = lambda p: children.get(p, [])
        self.tree.windows.side_effect = self.windows.__getitem__
        self.tree.resolve.side_effect = handles.__getitem__
        self.tree.prop.side_effect = lambda p, key, **opts: props.get((p, key))

    def test_links_do_not_follow_reservation_names(self):
        report = logs.profile(self.tree)
        self.assertEqual(report["snapshot_regions"], 9)
        self.assertEqual(len(report["snapshot_disabled"]), 4)
        self.assertEqual(report["bldr_memory_region_references"], 0)
        self.assertEqual(report["dss_log_memory_region_references"], 0)
        self.assertTrue(report["shared_kinfo"])
        self.assertFalse(report["physical_retention_verified"])

    def test_changed_layout_and_consumers_rejected(self):
        for path, key, value in (
                (logs.DSS, "no-map", None), (logs.BLDR, "no-map", b"\0"),
                (logs.KINFO, "reusable", b""), (logs.DSS, "compatible", b"vendor,logger\0"),
                (logs.RESERVED + "log_bcm", "status", None),
                ("/dss", "status", b"disabled\0"), ("/dss", "memory-region", cells(*range(108, 99, -1))),
                ("/debug-kinfo", "memory-region", cells(110)), ("/dss-debug-kinfo", "memory-region", None),
                ("/bus/other", "memory-region", cells(100, 111)), ("/bus/other", "memory-region", cells(110)),
                ("/bus/other", "memory-region", cells(109)), ("/bus/other", "memory-region", b"\0")):
            with self.subTest(path=path, key=key), patch.dict(self.props, {(path, key): value}):
                with self.assertRaises(ValueError):
                    logs.profile(self.tree)
        self.windows[logs.DSS] = [("0xfd3f0000", "0xf000")]
        with self.assertRaises(ValueError):
            logs.profile(self.tree)

    def test_usb_only_queries_metadata(self):
        query = (logs.access_query("/mnt/vendor/ramdump/abl.log"),)
        listing = ("ls", "-1", "/vendor/bin/dump")
        replies = {query: "no", (logs.MOUNT,): "0", listing: "unrelated\ndump_ramdump_extra"}
        for name, driver in logs.DRIVERS.items():
            base = "/sys/bus/platform/devices/" + name
            replies["readlink", "-f", base + "/of_node"] = "/sys/firmware/devicetree/base/" + name
            replies["readlink", "-f", base + "/driver"] = "/sys/bus/platform/drivers/" + driver
        for path in logs.WINDOWS:
            replies["ls", "-1", "/proc/device-tree" + path] = "reg\nno-map"

        def read(*args):
            return replies[args]

        for visible in (False, True):
            if visible:
                replies.update({query: "yes", (logs.MOUNT,): "1", listing: "unrelated\ndump_ramdump"})
            result = logs.android(read)
            for field in ("dump_ramdump_listed", "ramdump_mount_visible", "abl_log_readable"):
                self.assertEqual(result[field], visible)
            self.assertNotIn("unrelated", str(result))
            self.assertFalse(result["early_capture_verified"] or result["log_contents_read"])
        for args in (query, (logs.MOUNT,), ("ls", "-1", "/proc/device-tree" + logs.DSS),
                     ("readlink", "-f", "/sys/bus/platform/devices/dss/driver")):
            with patch.dict(replies, {args: "unknown"}), self.assertRaises(ValueError):
                logs.android(read)
