import unittest

from tools import bds, dxe, ramfb


class BootPolicyTest(unittest.TestCase):
    def test_app_separate_from_driver_volume(self):
        self.assertNotIn("Probe/App.inf", dxe.BDS_DRIVERS)
        self.assertNotIn("Probe/Screen.inf", dxe.BDS_DRIVERS)
        self.assertIn("Probe/Bds.inf", dxe.BDS_DRIVERS)
        self.assertLessEqual(dxe.FV_BASE + dxe.BDS_FV_SIZE, dxe.BASE)

    def test_preload_only_known_disks(self):
        self.assertEqual(bds.loader("absent"), [])
        self.assertEqual(bds.loader("boot"),
                         ["-device", "loader,file=bds-boot.img,addr=0x4e000000,force-raw=on"])
        with self.assertRaises(ValueError):
            bds.loader("other")

    def test_success_requires_app_return_after_graphics(self):
        trace = bds.trace("boot", True, ramfb.READY)
        self.assertLess(trace.index("BDS FAT mounted"), trace.index("EFI application entered from FAT"))
        self.assertEqual(trace[-2:], [ramfb.READY, bds.RETURNED])

    def test_failed_boot_must_not_enter_app(self):
        for disk in ("absent", "missing", "invalid", "driver", "boot"):
            trace = bds.trace(disk, disk != "boot", ramfb.READY)
            self.assertNotIn("EFI application entered from FAT", trace)
            self.assertNotIn(bds.RETURNED, trace)
            self.assertNotIn(ramfb.READY, trace)
