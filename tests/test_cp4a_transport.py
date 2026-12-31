import json
import unittest
from unittest.mock import patch

from tools import cp4a_transport as transport


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.sizes = dict(boot=64 << 20, init_boot=8 << 20, vendor_boot=64 << 20,
                          vendor_kernel_boot=64 << 20, dtbo=16 << 20)
        self.values = {
            "product": "stallion", "version-bootloader": transport.cp4a.BOOTLOADER,
            "is-userspace": "no", "current-slot": "b", "secure": "yes", "unlocked": "yes",
            "slot-count": "2", "has-slot:boot": "yes", "slot-successful:b": "yes",
            "slot-unbootable:b": "no", "max-download-size": hex(self.sizes["boot"]),
        }
        self.values.update({f"partition-size:{part}_b": hex(size) for part, size in self.sizes.items()})

    def test_no_transport_inference(self):
        report = transport.result(self.sizes)
        self.assertFalse(report["usb_observed"])
        self.assertEqual(report["matching_partitions"], 0)
        self.assertIsNone(report["stock_file_fits"])
        self.assertIsNone(report["reported_download_bytes"])

    def test_one_byte_over_limit(self):
        for delta in (-1, 0, 1):
            self.values["max-download-size"] = hex(self.sizes["boot"] + delta)
            limit = transport.observation(self.values.get, "_b", self.sizes)
            report = transport.result(self.sizes, limit)
            self.assertEqual(report["stock_file_fits"], delta >= 0)
            for field in ("temporary_boot_verified", "custom_entry_verified", "physical_boot_ready"):
                self.assertFalse(report[field])

    def test_wrong_profile(self):
        for key in self.values:
            value = "0x1" if key.startswith("partition-size") else "wrong"
            with self.subTest(key=key), patch.dict(self.values, {key: value}), self.assertRaises(ValueError):
                transport.observation(self.values.get, "_b", self.sizes)
        for suffix in ("_a", "_c", "b"):
            with self.assertRaises(ValueError):
                transport.observation(self.values.get, suffix, self.sizes)
        for bad in ("0x0", "0x1" + "0"*16, "-1", "0x12 ", "0x12\n0x12"):
            self.values["max-download-size"] = bad
            with self.assertRaises(ValueError):
                transport.observation(self.values.get, "_b", self.sizes)

    def test_getvar_rejects_ambiguous_output(self):
        for text in ("", "product: stallion\nproduct: stallion", "other: stallion",
                     "product: stallion\nFAILED", "product: stallion\nFinished. Total time: 0.1s\ntrailing"):
            with patch.object(transport, "query", return_value=text), self.assertRaises(ValueError):
                transport.getvar("testid", "product")

    def run_session(self, *, answer="READ", slots=("_b", "_b"), serials=("testid", "testid"),
                    listing="testid fastboot", drift=False):
        ids = iter(serials)
        self.requests = []

        def fake(*args):
            self.requests.append(args)
            if args == ("adb", "-t", "4", "get-serialno"):
                return next(ids)
            if args == ("fastboot", "devices"):
                return listing
            self.assertEqual(args[:-1], ("fastboot", "-s", "testid", "getvar"))
            key = args[-1]
            value = self.values[key]
            if drift and key == "max-download-size":
                self.values[key] = "0x1"
            return f"{key}: {value}\nFinished. Total time: 0.002s"

        with patch.object(transport, "query", side_effect=fake), \
                patch.object(transport.phone_review, "usb_target", return_value=("-t", "4")), \
                patch.object(transport.phone_review, "usb_reader"), \
                patch.object(transport.cp4a_recovery, "snapshot", side_effect=slots), \
                patch("builtins.input", return_value=answer):
            return transport.usb_review(self.sizes)

    def test_two_stable_passes_without_identifiers(self):
        report = self.run_session()
        self.assertEqual(report["matching_partitions"], 5)
        self.assertFalse(report["physical_boot_ready"])
        self.assertNotIn("testid", json.dumps(report))
        self.assertNotIn("slot", json.dumps(report))
        keys = [args[-1] for args in self.requests if "getvar" in args]
        self.assertCountEqual(keys[:len(self.values)], self.values.keys())
        self.assertEqual(keys[:len(self.values)], keys[len(self.values):])

    def test_stop_before_fastboot(self):
        for changes in (dict(answer=""), dict(slots=("_a", "_b")), dict(serials=("testid", "second"))):
            with self.assertRaises(ValueError):
                self.run_session(**changes)
            self.assertTrue(all(cmd[0] == "adb" for cmd in self.requests))

    def test_stop_before_getvar(self):
        for listing in ("", "other fastboot", "testid fastboot\nsecond fastboot"):
            with self.assertRaises(ValueError):
                self.run_session(listing=listing)
            self.assertFalse(any("getvar" in args for args in self.requests))

    def test_limit_drift(self):
        with self.assertRaises(ValueError):
            self.run_session(drift=True)
