import json
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import typec, uart


class TypeCTest(TestCase):
    def setUp(self):
        node = typec.CONTROLLER
        connector = node + "/connector"
        self.props = {
            (node, "compatible"): "max77759tcpc", (node, "reg"): 0x25,
            (node, "status"): "okay", (node, "conn"): connector,
            (connector, "compatible"): "usb-c-connector", (connector, "data-role"): "dual",
            (connector, "power-role"): "dual", (node, "svid"): 0xff01,
            (connector + "/altmodes/displayport", "svid"): 0xff01,
            (node, "mode-switch"): b"", (node, "orientation-switch"): b"",
            (connector, "usb-role-switch"): b"",
        }
        for i in range(2):
            suffix = f"/ports/port@{i}"
            for src, dst in ((node, connector), (connector, node)):
                self.props[src + suffix, "reg"] = i
                self.props[src + suffix + "/endpoint", "remote-endpoint"] = dst + suffix + "/endpoint"
        self.tree = Mock()
        self.tree.resolve.side_effect = lambda handle: handle
        for fn in (self.tree.cell, self.tree.text, self.tree.prop):
            fn.side_effect = lambda *key: self.props[key]
        path = "/sys/bus/i2c/devices/12-0025"
        self.reads = {
            ("ls", "-1", typec.DRIVER): "module\n12-0025\nunbind",
            ("readlink", "-f", path + "/driver"): typec.DRIVER,
            ("readlink", "-f", path + "/driver/module"): typec.MODULE,
            ("readlink", "-f", path + "/of_node"): "/sys/firmware/devicetree/base" + node,
            (typec.MODE,): "current_mode=ufp",
            ("cat", typec.PARAMETER): "N",
        }

    def test_graph(self):
        result = typec.profile(self.tree)
        self.assertEqual(result["reciprocal_port_pairs"], 2)
        self.assertFalse(result["uart_routing_verified"])
        for key in self.props:
            with self.subTest(key=key), patch.dict(self.props, {key: "wrong"}), self.assertRaises(ValueError):
                typec.profile(self.tree)

    def collect(self):
        def read(*args):
            value = self.reads[args]
            if isinstance(value, Exception):
                raise value
            return value
        return typec.android(read)

    def test_parameter_access(self):
        self.assertEqual(self.collect()["android_mode"], "ufp")
        self.reads["cat", typec.PARAMETER] = PermissionError("private")
        self.assertEqual(self.collect()["driver_conf_sbu"], "unreadable")
        self.reads["cat", typec.PARAMETER] = ValueError("USB disconnected")
        with self.assertRaises(ValueError):
            self.collect()

    def test_no_mode_authorizes_capture(self):
        self.reads["cat", typec.PARAMETER] = "Y"
        self.reads[typec.MODE,] = "current_mode=debug_acc"
        result = self.collect()
        self.assertEqual(result["android_mode"], "debug_acc")
        self.assertFalse(result["uart_routing_verified"])
        self.assertFalse(result["signalling_voltage_verified"])
        self.assertFalse(result["external_capture_verified"])
        self.reads[typec.MODE,] = "current_mode=ufp\ncurrent_mode=debug_acc"
        self.assertEqual(self.collect()["android_mode"], "unknown")

    def test_wrong_device_or_links(self):
        for key in self.reads:
            if key[0] == "readlink":
                with self.subTest(key=key), patch.dict(self.reads, {key: "wrong"}), self.assertRaises(ValueError):
                    self.collect()
        for invalid in ("", "1-0025\n12-0025", "12-0025;private", "../12-0025"):
            self.reads["ls", "-1", typec.DRIVER] = invalid
            with self.assertRaises(ValueError):
                self.collect()

    def test_command_line_is_separate_from_driver(self):
        key = "tcpci_max77759.conf_sbu"
        args = uart.arguments(f"{key}=0 {key}=1 {key}=private -- {key}=Y")
        self.assertEqual(args[key], ["0", "1", "other"])
        self.assertEqual(uart.arguments("console=null")[key], [])
        self.reads[typec.MODE,] = "current_mode=private"
        self.reads["cat", typec.PARAMETER] = "private"
        self.assertNotIn("private", json.dumps([args, self.collect()]))
