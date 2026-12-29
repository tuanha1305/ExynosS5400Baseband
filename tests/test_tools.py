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
