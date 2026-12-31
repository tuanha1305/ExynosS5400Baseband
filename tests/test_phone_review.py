import struct
import unittest
from unittest.mock import Mock, patch

from tools import phone_review


class PhoneReviewTest(unittest.TestCase):
    def setUp(self):
        self.props = {"ro.product.device": "stallion", "ro.boot.hardware.revision": "MP1.0",
                      "ro.build.id": "CP3A.261005.005", "ro.board.platform": "zumapro",
                      "ro.bootloader": "stallion-17.0-15819938", "ro.boot.dtbo_idx": "8",
                      "gsm.version.baseband": "g5400i-260604-260807-B-16035863",
                      "ro.boot.flash.locked": "1", "ro.boot.slot_suffix": "_a"}

    def read(self, cmd, prop):
        self.assertEqual(cmd, "getprop")
        return self.props.get(prop, "")

    def test_setup_is_separate_from_locked_baseline(self):
        self.props.update({"sys.boot_completed": "1", "ro.boot.flash.locked": "0",
                           "ro.boot.vbmeta.device_state": "unlocked", "ro.boot.verifiedbootstate": "orange"})

        def read(*args):
            if args[0] == "getprop":
                return self.read(*args)
            self.assertEqual(args, ("settings", "get", "secure", "user_setup_complete"))
            return "1"

        result = phone_review.setup_observation(read)
        self.assertTrue(result["user_setup_complete"])
        self.assertEqual(result["slot_suffix"], "_a")
        self.assertFalse(result["ram_execution_proven"])
        self.assertFalse(result["physical_boot_ready"])
        with self.assertRaisesRegex(ValueError, "stock Android"):
            phone_review.baseline(read, lambda p: self.fail("unexpected DT read"))
        for prop in ("ro.product.device", "ro.board.platform", "ro.boot.hardware.revision",
                     "ro.build.id", "ro.bootloader", "sys.boot_completed", "ro.boot.flash.locked",
                     "ro.boot.vbmeta.device_state", "ro.boot.verifiedbootstate", "ro.boot.slot_suffix"):
            with self.subTest(prop=prop), patch.dict(self.props, {prop: ""}), self.assertRaises(ValueError):
                phone_review.setup_observation(read)

    def test_incomplete_setup_and_unstable_slot(self):
        self.props.update({"sys.boot_completed": "1", "ro.boot.flash.locked": "0",
                           "ro.boot.vbmeta.device_state": "unlocked", "ro.boot.verifiedbootstate": "orange"})

        def read(*args):
            if args[0] == "getprop":
                return self.read(*args)
            self.props["ro.boot.slot_suffix"] = "_b"
            return status

        for status, error in (("0", "incomplete"), ("null", "incomplete"), ("1", "slot changed")):
            self.props["ro.boot.slot_suffix"] = "_a"
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, error):
                phone_review.setup_observation(read)

    def test_missing_is_unknown(self):
        report = phone_review.review(self.read, lambda p: None)
        self.assertFalse(report["physical_boot_ready"])
        self.assertEqual(report["properties"]["verifiedbootstate"], "unknown")
        self.assertEqual(report["properties"]["flash.locked"], "1")
        self.assertEqual(list(report["no_map"].values()), [None] * 4)
        self.assertIsNone(report["abl_reg_matches_gcf"])

    def test_ramdisk_bounds_are_observations_only(self):
        status = phone_review.initrd_status
        self.assertEqual(status(None, None, {}), "unreadable")
        for width in (4, 8):
            lo = (0x84000000).to_bytes(width, "big")
            hi = (0x84100000).to_bytes(width, "big")
            self.assertEqual(status(lo, hi, {"adjacent": ["0x84100000", "0x1000"]}), "within_inferred_bank")
            for start, end in ((None, hi), (lo, None), (hi, lo), (lo, lo), (lo, hi[:-1])):
                with self.assertRaises(ValueError):
                    status(start, end, {})
            with self.assertRaisesRegex(ValueError, "exclusion"):
                status(lo, hi, {"test": ["0x840ff000", "0x1000"]})
        for addr in (0x90000000, 0xf8800000, 0x8fffff000, 0x500000000):
            with self.assertRaises(ValueError):
                status(addr.to_bytes(8, "big"), (addr + 8192).to_bytes(8, "big"), {})

    def test_usb_handoff_sanitizes_names_and_never_claims_marker(self):
        self.props.update({"sys.boot_completed": "1", "ro.boot.flash.locked": "0",
                           "ro.boot.vbmeta.device_state": "unlocked", "ro.boot.verifiedbootstate": "orange"})

        def read(*args):
            if args[0] == "getprop":
                return self.read(*args)
            if args == ("ls", "-1", "/proc/device-tree"):
                return "chosen\nreserved-memory\nmemory@80000000\ntimer\nuvm-private"
            self.assertEqual(args, ("settings", "get", "secure", "user_setup_complete"))
            return "1"

        previous = phone_review.setup_observation(read)
        binary = Mock(return_value=None)
        with self.assertRaisesRegex(ValueError, "baseline"):
            phone_review.handoff_observation(read, binary, {**previous, "slot_suffix": "_b"})
        binary.assert_not_called()
        result = phone_review.handoff_observation(read, binary, previous)
        self.assertEqual(result["initrd_bounds"], "unreadable")
        self.assertEqual(result["memory_banks_readable"], 0)
        self.assertEqual(result["extra_exclusions_readable"], 0)
        self.assertTrue(result["vm_prefix_present"])
        self.assertNotIn("private", str(result))
        self.assertNotIn("slot", str(result))
        self.assertFalse(result["physical_marker_verified"])
        self.assertFalse(result["physical_boot_ready"])
        self.assertEqual([call.args[0] for call in binary.call_args_list[-2:]],
                         ["/proc/device-tree/chosen/linux,initrd-" + key for key in ("start", "end")])

    @patch("tools.phone_review.setup_observation")
    def test_handoff_stops_on_session_change(self, setup):
        setup.side_effect = [{"slot_suffix": "_a"}, {"slot_suffix": "_b"}]
        self.props.update({"ro.boot.flash.locked": "0", "ro.boot.verifiedbootstate": "orange"})

        def read(*args):
            if args[0] == "getprop":
                return self.read(*args)
            return "chosen\nreserved-memory\nmemory@80000000\ntimer"

        with self.assertRaisesRegex(ValueError, "session changed"):
            phone_review.handoff_observation(read, lambda path: None, {"slot_suffix": "_a"})

    def test_abl_observation_is_independent_of_offline_exclusion(self):
        def inspect(size):
            return phone_review.review(self.read, lambda p: struct.pack(">QI", 0xf8800000, size)
                                       if "/abl@" in p else None)

        report = inspect(4 << 20)
        self.assertTrue(report["abl_reg_matches_gcf"])
        self.assertFalse(report["physical_boot_ready"])
        with self.assertRaisesRegex(ValueError, "live ABL"):
            inspect(5 << 20)

    @patch("tools.phone_review.subprocess.run")
    def test_usb_only(self, run):
        def reply(rows):
            run.side_effect = [Mock(returncode=0, stdout=b"fixture\n"), Mock(returncode=0, stdout=rows)]

        usb = b"fixture device product:stallion model:Pixel_10a transport_id:27\n"
        wifi = b"host:5555 device product:stallion transport_id:15\n"
        reply(wifi + usb)
        self.assertEqual(phone_review.usb_target(), ("-t", "27"))
        self.assertEqual(run.call_args_list[0].args[0], ["adb", "-d", "get-serialno"])
        for invalid in (wifi, usb + usb, usb.replace(b"device", b"unauthorized"),
                        usb.replace(b"stallion", b"komodo"), usb.replace(b"27", b"-1")):
            reply(invalid)
            with self.assertRaisesRegex(ValueError, "USB Stallion"):
                phone_review.usb_target()

    @patch("tools.phone_review.subprocess.run")
    def test_descriptor_errors(self, run):
        run.return_value = Mock(returncode=1, stderr=b"Permission denied")
        self.assertIsNone(phone_review.reg("reg"))
        run.return_value = Mock(returncode=1, stderr=b"device offline")
        with self.assertRaises(ValueError):
            phone_review.reg("reg")
        run.return_value = Mock(returncode=0, stdout=bytes(16))
        with self.assertRaisesRegex(ValueError, "reg format"):
            phone_review.review(self.read, phone_review.reg)

    @patch("tools.phone_review.debug_logs.android", return_value={"early_capture_verified": False})
    @patch("tools.phone_review.boot_logs.android", return_value={"entry_contents_read": False})
    @patch("tools.phone_review.ramoops.android", return_value={"physical_retention_verified": False})
    @patch("tools.phone_review.typec.android", return_value={"uart_routing_verified": False})
    @patch("tools.phone_review.uart.android", return_value={"external_capture_verified": False})
    @patch("tools.phone_review.peripherals.display_handoff", return_value={"early_scanout_verified": False})
    @patch("tools.phone_review.ram.collect")
    def test_stock_usb_baseline(self, collect, display, serial, port, logs, metadata, debug):
        collect.return_value = {"build": self.props["ro.build.id"]}
        self.props.update({"sys.boot_completed": "1", "ro.boot.verifiedbootstate": "green",
                           "ro.boot.vbmeta.device_state": "locked"})

        def read(*args):
            if args[0] == "getprop":
                return self.read(*args)
            return {("wm", "size"): "Physical size: 1080x2424\nOverride size: 900x2020",
                    ("ls", "-1", "/sys/class/drm"): "card0-DSI-1",
                    ("ls", "-1", phone_review.ram.DT): "timer\nunrelated"}[args]

        result = phone_review.baseline(read, lambda p: None)
        self.assertTrue(result["android_observations"]["physical_size_matches"])
        self.assertFalse(result["display_handoff"]["early_scanout_verified"])
        display.assert_called_once_with(read)
        serial.assert_called_once_with(read)
        port.assert_called_once_with(read)
        logs.assert_called_once_with(read)
        metadata.assert_called_once_with(read)
        debug.assert_called_once_with(read)
        self.assertFalse(result["debug_logs"]["early_capture_verified"])
        self.assertFalse(result["boot_logs"]["entry_contents_read"])
        self.assertFalse(result["ramoops"]["physical_retention_verified"])
        self.assertFalse(result["typec"]["uart_routing_verified"])
        self.assertFalse(result["uart"]["external_capture_verified"])
        self.assertFalse(result["android_observations"]["gic_node_present"])
        self.assertNotIn("unrelated", str(result))
        self.assertFalse(result["physical_boot_ready"])
        for key in ("sys.boot_completed", "ro.boot.verifiedbootstate", "ro.boot.flash.locked",
                    "ro.boot.vbmeta.device_state", "ro.boot.slot_suffix"):
            with self.subTest(key=key), patch.dict(self.props, {key: ""}), self.assertRaises(ValueError):
                phone_review.baseline(read, lambda p: None)
        collect.return_value = {"build": "different"}
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            phone_review.baseline(read, lambda p: None)

    def test_wrong_build_stops_before_dt(self):
        for key in ("ro.build.id", "ro.bootloader", "ro.product.device", "ro.boot.dtbo_idx"):
            old = self.props[key]
            self.props[key] = "0"
            with self.assertRaises(ValueError):
                phone_review.review(self.read, lambda p: self.fail("unexpected DT read"))
            self.props[key] = old

    def test_bounds_and_decoding(self):
        def one(path):
            return struct.pack(">QI", 0x880000000, 0x80000000) if "memory@880000000" in path else None
        report = phone_review.review(self.read, one)
        self.assertEqual(report["memory_nodes"]["memory@880000000"], ["0x880000000", "0x80000000"])
        for data in (bytes(8), bytes(12), struct.pack(">QI", 0x80000000, 1)):
            with self.assertRaises(ValueError):
                phone_review.review(self.read, lambda p: data)
