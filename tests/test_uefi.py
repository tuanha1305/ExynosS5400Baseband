import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import uefi


class UefiTest(unittest.TestCase):
    def test_profile(self):
        self.assertEqual(uefi.display_profile(), (1080, 2424, 32))

    def test_no_foreign_identity_or_addresses(self):
        src = (uefi.SOURCE / "StallionDisplay.dsc.inc").read_text()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.dsc.inc"
            for bad in (src.replace('"stallion"', '"komodo"'), src.replace("1080", "1344"),
                        src.replace("Depth|32", "Depth|24"), src + src,
                        src + "gArmTokenSpaceGuid.PcdSystemMemorySize|0x3E0000000"):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    uefi.display_profile(path)

    def test_merged_tree(self):
        tree = Mock()
        for panel, touch, resolution in (("google,gs-km4", "focaltech,ts", 0x4380978),
                                         ("google,gs-staea", "synaptics,tcm-spi", 0x4380978),
                                         ("google,gs-staea", "focaltech,ts", 0x5400bb0)):
            tree.text.side_effect = [panel, touch]
            tree.cell.return_value = resolution
            with self.assertRaises(ValueError):
                uefi.check_tree(tree, uefi.display_profile())
        tree.text.side_effect = ["google,gs-staea", "focaltech,ts"]
        tree.cell.return_value = 0x4380978
        uefi.check_tree(tree, uefi.display_profile())

    def test_device_geometry(self):
        with patch.object(uefi.peripherals, "collect", return_value={"display_pixels": [1344, 2992]}):
            with self.assertRaisesRegex(ValueError, "physical display"):
                uefi.check_device(Mock(), uefi.display_profile())
