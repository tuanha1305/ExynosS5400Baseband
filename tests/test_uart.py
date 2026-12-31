import json
import unittest
from unittest.mock import Mock, patch

from tools import uart


class UartTest(unittest.TestCase):
    def setUp(self):
        self.reads = {
            ("readlink", "-f", uart.PLATFORM + "/of_node"): "/sys/firmware/devicetree/base/uart@10870000",
            ("readlink", "-f", uart.PLATFORM + "/driver"): "/sys/bus/platform/drivers/exynos-uart",
            ("readlink", "-f", uart.PLATFORM + "/driver/module"): "/sys/module/exynos_tty",
            ("readlink", "-f", "/sys/class/tty/ttySAC0/device"): "/sys/devices/platform/10870000.uart",
            ("ls", "-1", uart.PLATFORM + "/tty"): "ttySAC0",
            ("getprop", "ro.boot.serialconsole"): "0",
            ("cat", "/proc/cmdline"): "console=ttynull androidboot.serialno=private console=null",
            ("cat", "/proc/consoles"): "ttynull0 --- (EC    ) 235:0\nprivate -W- (E  p a)",
        }

    def collect(self):
        return uart.android(lambda *args: self.reads[args])

    def test_runtime_console_and_privacy(self):
        report = self.collect()
        self.assertFalse(report["tty_enabled"])
        self.assertEqual(report["bootargs"]["console"], ["ttynull", "null"])
        self.assertEqual(report["enabled_consoles"], ["ttynull0", "other"])
        self.assertNotIn("private", json.dumps(report))
        self.assertFalse(report["external_capture_verified"])

    def test_flags_and_console_registration_are_independent(self):
        self.reads["getprop", "ro.boot.serialconsole"] = "1"
        self.assertFalse(self.collect()["tty_enabled"])
        self.reads["cat", "/proc/consoles"] = "ttySAC0 -W- (E     ) 204:64"
        self.assertTrue(self.collect()["tty_enabled"])
        self.assertFalse(self.collect()["external_capture_verified"])
        self.reads["cat", "/proc/consoles"] = ""
        self.reads["getprop", "ro.boot.serialconsole"] = ""
        self.assertIsNone(self.collect()["tty_enabled"])
        self.assertEqual(self.collect()["serialconsole"], "unknown")

    def test_mismatches_and_malformed_input(self):
        for key, value in (
            (("cat", "/proc/consoles"), "ttySAC0 -W-"),
            (("ls", "-1", uart.PLATFORM + "/tty"), "ttySAC0\nttySAC18"),
            (("readlink", "-f", "/sys/class/tty/ttySAC0/device"), "/sys/devices/platform/155d0000.serial"),
        ):
            with self.subTest(key=key), patch.dict(self.reads, {key: value}), self.assertRaises(ValueError):
                self.collect()

    def test_arguments_are_allowlisted_and_ordered(self):
        values = uart.arguments("console=ttySAC0,115200 androidboot.console=ttySAC0 "
                                "console=private earlycon=private log=private -- console=null")
        self.assertEqual(values["console"], ["ttySAC0,115200", "other"])
        self.assertEqual(values["androidboot.console"], ["ttySAC0"])
        self.assertNotIn("private", json.dumps(values))

    def test_tree_selection_and_line_settings(self):
        tree = Mock()
        fields = {"uart0": uart.NODE, "samsung,dbg-uart-ch": b"", "samsung,dbg-uart-baud": 115200,
                  "samsung,dbg-word-len": 8, "samsung,fifo-size": 256,
                  "bootargs": "earlycon=" + uart.EARLY + " console=ttySAC0,115200n8"}
        for fn in (tree.prop, tree.cell, tree.text):
            fn.side_effect = lambda node, key: fields[key]
        self.assertEqual(uart.stock_tree(tree)["baud"], 115200)
        for key, bad in (("uart0", "/serial@155D0000"), ("samsung,dbg-uart-ch", b"\0"),
                         ("samsung,dbg-uart-baud", 9600), ("samsung,dbg-word-len", 7),
                         ("samsung,fifo-size", 64), ("bootargs", fields["bootargs"] + " console=null")):
            with self.subTest(key=key), patch.dict(fields, {key: bad}), self.assertRaises(ValueError):
                uart.stock_tree(tree)
