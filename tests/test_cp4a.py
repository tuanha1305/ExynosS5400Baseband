"""Offline CP4A profile checks with synthetic inputs only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import bootloader, cp4a, ram, review_image


def record():
    start = 0x81000000
    total = 51182691
    return dict(dtbo_matched=True, compressed_kernel_length_match=True, copy_lengths_match=True,
                copy_order=["vendor kernel ramdisk", "vendor ramdisk", "ramdisk"],
                soc_dtb_index=2, secure=[list(r) for r in ram.cp4a_secure()],
                padding=[0, 19, 9], copy_total=total, remaining=32,
                initrd=[start, start + total + 32])


class DecemberReview(unittest.TestCase):
    def test_exclusion_policy_is_separate_from_factory_records(self):
        old = ram.header()
        widened = ram.header(cp4a=True)
        self.assertNotIn("STALLION_SEC_PT_BYTES", old)
        self.assertIn("{0xe0000000ULL, 0xe0080000ULL}", old)
        self.assertIn("{0xe0000000ULL, 0xe3800000ULL}", widened)
        self.assertIn("#define STALLION_SEC_PT_BYTES 0x3800000ULL", widened)
        self.assertEqual(old, ram.header())
        self.assertEqual(bootloader.expected_profile()["excluded_bytes"], 172494848)

    def test_no_address_authorizes_allocations(self):
        profile = cp4a.memory_map(record())
        self.assertFalse(profile["usable_ranges"])
        self.assertFalse(profile["placement_verified"])
        self.assertFalse(profile["framebuffer_verified"])
        self.assertEqual(profile["selected_sha256"], cp4a.TREES[2])
        a, b = profile["secure_page_tables"]
        self.assertEqual(b - a, 56 << 20)

    def test_both_secure_ranges_must_match(self):
        for i in (0, 1):
            for j in (0, 1):
                for delta in (-4096, 4096):
                    r = record()
                    r["secure"][i][j] += delta
                    with self.assertRaisesRegex(ValueError, "secure"):
                        cp4a.memory_map(r)
        r = record()
        r["secure"][1] = list(bootloader.EXCLUSIONS[2])
        with self.assertRaisesRegex(ValueError, "secure"):
            cp4a.memory_map(r)

    def test_reject_overlap_outside_old_pt_prefix(self):
        r = record()
        size = r["initrd"][1] - r["initrd"][0]
        for start in (0xe0080000, 0xe37fffff, 0xb6200000, 0xf8800000, 0x7fffffff):
            with self.subTest(start=start), self.assertRaisesRegex(ValueError, "initrd"):
                cp4a.memory_map({**r, "initrd": [start, start + size]})

    def test_missing_or_stale_observation(self):
        for field, bad in (("soc_dtb_index", True), ("soc_dtb_index", 4), ("dtbo_matched", False),
                           ("compressed_kernel_length_match", False), ("padding", [0, 0, 0]),
                           ("copy_order", []), ("copy_lengths_match", False), ("remaining", -1),
                           ("initrd", [1]), ("secure", []), ("copy_total", 50164992)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                cp4a.memory_map({**record(), field: bad})

    def test_only_complete_new_evidence_can_be_packaged(self):
        entry = dict(stock_inputs=list(cp4a.TREES), sha256=review_image.sha(b"x"),
                     placement_cases=56, display_cases=108, uart_cases=8, qemu_cases=200)
        screen = dict(qemu_runs=80, unchanged_buffers=76, physical_boot_ready=False,
                      hardware_scanout_verified=False)
        cp4a.verify_runs(entry, screen, b"x")
        for bad in (dict(qemu_cases=132), dict(qemu_cases=150), dict(display_cases=58),
                    dict(qemu_cases=170), dict(display_cases=78),
                    dict(stock_inputs=list(reversed(cp4a.TREES))),
                    dict(sha256=""), dict(placement_cases=46)):
            with self.assertRaises(ValueError):
                cp4a.verify_runs({**entry, **bad}, screen, b"x")
        for bad in (dict(unchanged_buffers=20), dict(unchanged_buffers=26), dict(qemu_runs=28),
                    dict(unchanged_buffers=46), dict(qemu_runs=48),
                    dict(physical_boot_ready=True),
                    dict(hardware_scanout_verified=True)):
            with self.assertRaises(ValueError):
                cp4a.verify_runs(entry, {**screen, **bad}, b"x")

    def test_wrong_factory_fails_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cp4a, "OUT", Path(tmp)):
            fake = Path(tmp) / "factory.zip"
            fake.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "factory ZIP"):
                cp4a.prepare(fake, "unavailable")
            dest = Path(tmp) / "inputs/factory.json"
            dest.write_text(json.dumps(dict(factory_sha256=review_image.FACTORY)))
            with self.assertRaisesRegex(ValueError, "factory record"):
                cp4a.validate_inputs(dest.parent)
