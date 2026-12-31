import unittest
from unittest.mock import patch

from tools import peripherals


class PeripheralTest(unittest.TestCase):
    def setUp(self):
        self.reads = {
            ("getprop", "ro.product.device"): "stallion",
            ("getprop", "ro.board.platform"): "zumapro",
            ("getprop", "ro.boot.hardware.revision"): "MP1.0",
            ("getprop", "ro.boot.boot_devices"): "13200000.ufs",
            ("getprop", "ro.build.id"): "CP3A.261005.005",
            ("getprop", "ro.boot.dtbo_idx"): "8",
            ("wm", "size"): "Physical size: 1080x2424\nOverride size: 720x1616",
            ("ls", "-1", "/sys/bus/spi/devices/spi20.0/input"): "input5",
        }
        for role, (bus, device, driver, module, node) in peripherals.BINDINGS.items():
            path = f"/sys/bus/{bus}/devices/{device}"
            self.reads["readlink", "-f", path + "/driver"] = f"/sys/bus/{bus}/drivers/{driver}"
            self.reads["readlink", "-f", path + "/of_node"] = "/sys/firmware/devicetree/base/" + node
            if module:
                self.reads["readlink", "-f", path + "/driver/module"] = "/sys/module/" + module
        for device, suppliers in (
                ("19440000.drmdsim", ["19470000.drmdecon", "dphy_m4s4_dsim0@19460000"]),
                ("11210000.usb", ["11100000.phy"]), ("11210000.dwc3", ["11100000.phy"])):
            self.reads["ls", "-1", "/sys/bus/platform/devices/" + device] = "\n".join(
                "supplier:platform:" + dep for dep in suppliers)

    def collect(self):
        return peripherals.collect(lambda *args: self.reads[args])

    def test_live_links_do_not_imply_firmware_match(self):
        report = self.collect()
        self.assertTrue(report["matches_reference_build_id"])
        self.assertEqual(report["display_pixels"], [1080, 2424])
        self.assertEqual(report["bindings"]["touch"]["driver"], "focal_ts")
        self.assertEqual(report["bindings"]["panel"]["driver"], "panel-gs-staea")
        self.assertEqual(report["dtbo_index"], 8)

    def test_boot_panel_and_live_decon(self):
        panel = ("getprop", "ro.boot.primary_panel_drv")
        props = ("ls", "-1", "/proc/device-tree/drmdecon@19470000")
        self.reads[panel] = "panel-google-staea.01234567"
        self.reads[props] = "reg\ncompatible\ndecon,id"

        def observe():
            return peripherals.display_handoff(lambda *key: self.reads[key])

        result = observe()
        self.assertTrue(result["display_bindings_match"])
        self.assertNotIn("01234567", str(result))
        self.assertFalse(result["decon_memory_region_present"])
        self.reads[props] += "\nmemory-region"
        self.assertTrue(observe()["decon_memory_region_present"])
        self.assertFalse(observe()["early_scanout_verified"])
        for key, value in ((panel, "panel-google-km4"), (panel, "panel-google-staeaX"),
                           (props, ""), (("readlink", "-f", "/sys/bus/mipi-dsi/devices/19440000.drmdsim.0/of_node"),
                                         "/sys/firmware/devicetree/base/gs-drm-connector/panel@1")):
            with self.subTest(key=key), patch.dict(self.reads, {key: value}), self.assertRaises(ValueError):
                observe()

    def test_unknown_build_is_reported(self):
        self.reads["getprop", "ro.build.id"] = "CP3A.261005.005.A1"
        self.assertFalse(self.collect()["matches_reference_build_id"])

    def test_mismatch_or_missing_evidence(self):
        for key, value in (
                (("getprop", "ro.product.device"), "komodo"),
                (("getprop", "ro.boot.dtbo_idx"), "8,9"),
                (("getprop", "ro.boot.boot_devices"), "other"),
                (("readlink", "-f", "/sys/bus/spi/devices/spi20.0/driver"), "/sys/bus/spi/drivers/syna"),
                (("readlink", "-f", "/sys/bus/mipi-dsi/devices/19440000.drmdsim.0/driver/module"),
                 "/sys/module/panel_gs_km4"),
                (("ls", "-1", "/sys/bus/platform/devices/19440000.drmdsim"), "supplier:platform:19470000.drmdecon"),
                (("ls", "-1", "/sys/bus/spi/devices/spi20.0/input"), ""),
                (("wm", "size"), "Override size: 720x1616")):
            with self.subTest(key=key), patch.dict(self.reads, {key: value}), self.assertRaises(ValueError):
                self.collect()
