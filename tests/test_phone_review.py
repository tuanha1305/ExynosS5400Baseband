import struct
import unittest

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

    def test_missing_is_unknown(self):
        report = phone_review.review(self.read, lambda p: None)
        self.assertFalse(report["physical_boot_ready"])
        self.assertEqual(report["properties"]["verifiedbootstate"], "unknown")
        self.assertEqual(report["properties"]["flash.locked"], "1")
        self.assertEqual(list(report["no_map"].values()), [None] * 4)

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
