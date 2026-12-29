import struct
import unittest
from unittest.mock import patch

from tools.android import collect, PCI, PROFILES
from tools.inventory import select_overlay
from tools.profiles import ROOT, render


class ToolsTest(unittest.TestCase):
    def test_board_table(self):
        self.assertEqual(render(), (ROOT / "src/boards.inc").read_text())

    def test_bad_memory(self):
        for bad in (["0x12400000", "0x1000"], ["0xfffffffffffff000", "0x2000"],
                    ["0x4000", "0x1"]):
            with patch.dict(PROFILES["stallion"]["pcie_windows"], config=bad), \
                 patch("tools.profiles.json.loads", return_value=PROFILES):
                with self.assertRaises(ValueError):
                    render()

    def test_boot_profile_guards(self):
        b = PROFILES["stallion"]
        for change in ({"link_attrs": "0x0"}, {"perst_delay_us": 0},
                       {"ap2cp_ctrl": [1, 2048]}, {"raw_indices": "0x10"},
                       {"ap2cp_message": 16}, {"raw_buffer_offset": "0x800000"}):
            with self.subTest(change=change), patch.dict(b, change), \
                 patch("tools.profiles.json.loads", return_value=PROFILES):
                with self.assertRaises(ValueError):
                    render()
        for bad in (["0xfffff000", "0x2000"], ["0x40ffe000", "0x1800"]):
            with patch.dict(b["pcie_windows"], config=bad), \
                 patch("tools.profiles.json.loads", return_value=PROFILES):
                with self.assertRaises(ValueError):
                    render()

    def test_pixel_resources(self):
        b = PROFILES["stallion"]
        for group, change in ((b, {"downlink_static_size": "0x1c00000"}),
                              (b, {"hsi_block": 0}),
                              (b, {"pcie_spi": [414, 417, 416, 418, 419, 420]}),
                              (b, {"pcie_pmu_offset": "0x3ecc"}),
                              (b, {"pcie_coherent": False}),
                              (b, {"pcie_separated_msi": False}),
                              (b["pinctrl"], {"/pinctrl@10840000": ["0x10841000", "0x1000"]}),
                              (b, {"pcie_ip": "0x987400"}),
                              (b, {"fixed_doorbell": "0x40000000"}),
                              (b, {"pcie_memory": ["0x40000000", "0x100000"]}),
                              (b["pcie_windows"], {"dbi": ["0x12400000", "0x300000"]}),
                              (b["gpio"], {"perst_n": b["gpio"]["ap2cp_cp_pwr_on"]}),
                              (b["spmi"]["clock"], {"usid": 0}),
                              (b["regions"], {"gnss_fw": b["regions"]["ipc"]}),
                              (b["pcie_windows"], {"udbg": ["0x12130000", "0xc000"]})):
            with self.subTest(change=change), patch.dict(group, change), \
                 patch("tools.profiles.json.loads", return_value=PROFILES), self.assertRaises(ValueError):
                render()

    def test_android_table(self):
        header = struct.pack(">8I", 0xd7b7ab1e, 68, 32, 32, 1, 32, 4096, 0)
        for offset in (63, 64, 65):
            entry = struct.pack(">8I", 4, offset, 0x61306, 0x10000, 0, 0, 0, 0)
            blob = header + entry + b"abcd"
            if offset == 64:
                self.assertEqual(select_overlay(blob, 0x61306), b"abcd")
                with self.assertRaises(ValueError):
                    select_overlay(blob, 0x60806)
            else:
                with self.assertRaises(ValueError):
                    select_overlay(blob, 0x61306)

    def test_unprivileged_bindings(self):
        endpoint = PCI + "/0000:01:00.0"
        platform = "/sys/bus/platform/devices/"
        paths = {
            ("getprop", "ro.product.device"): "stallion",
            ("getprop", "ro.board.platform"): "zumapro",
            ("getprop", "ro.boot.hardware.revision"): "MP1.0",
            ("ls", "-1", PCI): "0001:01:00.0\n0000:01:00.0",
            ("readlink", "-f", endpoint):
                "/sys/devices/platform/12100000.pcie/pci0000:00/0000:00:00.0/0000:01:00.0",
            ("readlink", "-f", PCI + "/0001:01:00.0"):
                "/sys/devices/platform/13120000.pcie/pci0001:00/0001:00:00.0/0001:01:00.0",
            ("readlink", "-f", endpoint + "/driver"): "/sys/bus/pci/drivers/s51xx",
            ("readlink", "-f", endpoint + "/driver/module"): "/sys/module/cpif",
            ("ls", "-1", "/dev/umts_boot0", "/dev/umts_ipc0", "/dev/umts_ipc1"):
                "/dev/umts_boot0\n/dev/umts_ipc0\n/dev/umts_ipc1",
            ("ls", "-1", "/sys/class/net"): "lo\nrmnet0\nrmnet1\nv4-rmnet1",
        }
        for node, driver in (("12100000.pcie", "exynos-pcie-rc"),
                             ("12060000.sysmmu", "pcie-sysmmu"),
                             ("cp_shmem", "cp_shmem"), ("cpif", "cp_interface")):
            paths["readlink", "-f", platform + node + "/driver"] = "/sys/bus/platform/drivers/" + driver
        for unit, driver, module in (("00", "cp_pmic_driver", "cp_pmic"),
                                     ("05", "s5910_spmi_driver", "s5910")):
            prefix = "/sys/bus/spmi/devices/0-" + unit + "/driver"
            paths["readlink", "-f", prefix] = "/sys/bus/spmi/drivers/" + driver
            paths["readlink", "-f", prefix + "/module"] = "/sys/module/" + module
        paths["readlink", "-f", platform + "12100000.pcie/driver/module"] = "/sys/module/pcie_exynos_gs"
        paths["readlink", "-f", platform + "12060000.sysmmu/driver/module"] = "/sys/module/exynos_pcie_iommu"
        paths["ls", "-1", platform + "12100000.pcie"] = "supplier:platform:12040000.pinctrl"
        paths["ls", "-1", platform + "cpif"] = "supplier:spmi:0-00\nsupplier:spmi:0-05\n" + "\n".join(
            f"supplier:platform:{addr}.pinctrl" for addr in ("10840000", "10c40000", "154d0000", "154e0000"))
        for queue in ("legacy", "pktproc", "pktproc_ul"):
            paths["ls", "-1", platform + "cpif/" + queue] = "region\nstatus"

        def read(*args):
            self.assertNotEqual(args[0], "cat")
            return paths[args]

        report = collect(read, bindings_only=True)
        self.assertEqual(report["endpoint"], "0000:01:00.0")
        self.assertEqual(report["rmnet_count"], 2)
        self.assertNotIn("candidate", report)
        for key, wrong in (
            (("getprop", "ro.boot.hardware.revision"), "EVT1.0"),
            (("ls", "-1", platform + "12100000.pcie"), ""),
            (("readlink", "-f", "/sys/bus/spmi/devices/0-05/driver/module"), "/sys/module/cp_pmic"),
            (("readlink", "-f", endpoint + "/driver"), "/sys/bus/pci/drivers/dhdpcie"),
            (("readlink", "-f", endpoint + "/driver/module"), "/sys/module/other"),
            (("ls", "-1", PCI), "0001:01:00.0"),
            (("ls", "-1", "/dev/umts_boot0", "/dev/umts_ipc0", "/dev/umts_ipc1"), "/dev/umts_boot0")
        ):
            with self.subTest(key=key), patch.dict(paths, {key: wrong}), self.assertRaises(ValueError):
                collect(read, bindings_only=True)

    def test_android_baseline(self):
        for board, data in PROFILES.items():
            endpoint = PCI + "/0000:01:00.0"
            paths = {
                ("getprop", "ro.product.device"): board,
                ("cat", "/sys/firmware/devicetree/base/model"): data["model"] + "\0",
                ("ls", "-1", PCI): "0000:01:00.0\n0001:01:00.0",
                ("readlink", "-f", endpoint):
                    "/sys/devices/platform/12100000.pcie/pci0000:00/0000:00:00.0/0000:01:00.0",
                ("readlink", "-f", PCI + "/0001:01:00.0"):
                    "/sys/devices/13120000.pcie/pci0001:00/0001:00:00.0/0001:01:00.0",
            }
            for key, value in dict(vendor="0x144d", device="0x1234", current_link_width="2",
                                   current_link_speed="8.0 GT/s PCIe", **{"class": "0x078000"}).items():
                paths["cat", endpoint + "/" + key] = value
            def read(*args):
                return paths[args]
            self.assertEqual(collect(read)["candidate"]["device"], "0x1234")
            paths["cat", endpoint + "/vendor"] = "0x1234"
            with self.assertRaises(ValueError):
                collect(read)
            paths["getprop", "ro.product.device"] = "unknown"
            with self.assertRaises(ValueError):
                collect(read)


if __name__ == "__main__":
    unittest.main()
