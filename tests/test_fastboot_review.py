"""Synthetic observations for the transport-free bootloader review."""
import unittest

from tools import boot_layout, bootloader, fastboot_review as review, review_image


class FastbootReviewTest(unittest.TestCase):
    def setUp(self):
        self.android = dict(board="stallion", build=boot_layout.BUILD, bootloader=boot_layout.BOOTLOADER,
                            properties={"slot_suffix": "_a", "flash.locked": "1", "verifiedbootstate": "green"})
        self.obs = {
            "product": "stallion", "version-bootloader": boot_layout.BOOTLOADER,
            "current-slot": "a", "slot-count": "2", "slot-successful:a": "yes",
            "slot-unbootable:a": "no", "has-slot:boot": "yes", "is-userspace": "no",
            "secure": "yes", "unlocked": "no", "get_unlock_ability": "0", "max-download-size": "0x2000",
        }
        layout = {}
        for i, name in enumerate(review.PARTITIONS, 3):
            self.obs[f"partition-size:{name}_a"] = hex(i << 12)
            layout[name + ".img"] = {"bytes": i << 12}
        layout["boot.img"]["sha256"] = review_image.BOOT
        self.stock = dict(factory_sha256=review_image.FACTORY, bootloader=boot_layout.BOOTLOADER,
                          bootloader_package=dict(image_sha256=bootloader.IMAGE_SHA), boot_layout=layout)

    def check(self, changes=None, size=8192):
        return review.compare(self.obs | (changes or {}), self.android, self.stock, size)

    def test_oem_setting_never_implies_permission_or_boot_support(self):
        for setting in ("0", "1"):
            result = self.check({"get_unlock_ability": setting})
            self.assertEqual(result["matching_partition_sizes"], 5)
            self.assertEqual(result["temporary_boot"], "unverified")
            self.assertFalse(result["physical_boot_ready"])

    def test_wrong_device_mode_slot_and_build(self):
        for key, value in (("product", "komodo"), ("version-bootloader", "older"), ("is-userspace", "yes"),
                           ("current-slot", "b"), ("unlocked", "yes"), ("secure", "no"),
                           ("slot-successful:a", "no"), ("slot-unbootable:a", "yes"), ("get_unlock_ability", "2")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check({key: value})
        self.stock["factory_sha256"] = "incorrect"
        with self.assertRaises(ValueError):
            self.check()

    def test_reject_unexpected_missing_or_duplicate_fields(self):
        with self.assertRaises(ValueError):
            self.check({"unexpected": "ignored"})
        with self.assertRaises(ValueError):
            review.unique_fields([("secure", "no"), ("secure", "yes")])
        for key in self.obs:
            partial = self.obs.copy()
            del partial[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                review.compare(partial, self.android, self.stock, 4096)

    def test_size_limits_and_active_partition_mismatch(self):
        for name in review.PARTITIONS:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.check({f"partition-size:{name}_a": "0x8000"})
        for value in ("0x0", "0x", "0x10000000000000000", "0x2000 trailing", 8192, "0x1fff"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.check({"max-download-size": value})
        with self.assertRaises(ValueError):
            self.check({"max-download-size": "0x8000"}, size=0x3001)
