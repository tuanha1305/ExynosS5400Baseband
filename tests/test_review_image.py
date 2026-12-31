"""Offline format tests. No factory files or connected device required."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tools import boot_layout, bootloader, review_image

try:
    import lz4.block
except ImportError:
    lz4 = None


class StockControlTest(unittest.TestCase):
    def test_wrong_extent_and_same_size_substitution(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "boot.img"
            with patch.object(boot_layout, "inspect") as inspect:
                for size in (0, 16384, (64 << 20) - 1, (64 << 20) + 1, 64 << 20):
                    with path.open("wb") as handle:
                        handle.truncate(size)
                    error = "SHA-256" if size == 64 << 20 else "64 MiB"
                    with self.subTest(size=size), self.assertRaisesRegex(ValueError, error):
                        review_image.check_stock(path)
                inspect.assert_not_called()


@unittest.skipIf(lz4 is None, "optional python-lz4 is required for legacy framing")
class ReviewImageTest(unittest.TestCase):
    def setUp(self):
        self.raw = bytearray(0x7000)
        struct.pack_into("<QQQ24x4s", self.raw, 8, 0, len(self.raw), 10, b"ARM\x64")
        self.image = review_image.pack(self.raw)

    def test_round_trip(self):
        fields = review_image.check(self.image, self.raw)
        self.assertEqual(fields["header"], 1584)
        self.assertEqual(fields["ramdisk"], 0)
        self.assertEqual(fields["signature"], 0)
        self.assertEqual(len(self.image), 4096 + boot_layout.align(fields["kernel"]))
        self.assertNotEqual(self.image[-64:-60], b"AVBf")

    def test_corrupt_container(self):
        for index in (0, 8, 12, 16, 20, 40, 44, 1580, 4095, 4096, 4102, -1):
            bad = bytearray(self.image)
            bad[index] ^= 0x80
            with self.subTest(index=index), self.assertRaises(ValueError):
                review_image.check(bad, self.raw)
        for bad in (self.image[:-1], self.image + bytes(4096)):
            with self.assertRaises(ValueError):
                review_image.check(bad, self.raw)
        self.raw[256] ^= 1
        with self.assertRaises(ValueError):
            review_image.check(self.image, self.raw)

    def test_wrong_entry_image(self):
        for index in (8, 17, 24, 56, -1):
            raw = self.raw.copy()
            raw[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ValueError):
                review_image.pack(raw)

    def test_package_requires_current_placement_results(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(review_image, "OUT", Path(folder)):
            out = Path(folder)
            (out / "entry.Image").write_bytes(self.raw)
            (out / "inputs").mkdir()
            inputs = []
            for i in range(4):
                data = bytes([i])
                (out / "inputs" / f"mp-{i}.dtb").write_bytes(data)
                inputs.append(review_image.sha(data))
            report = out / "stock.json"
            stock = {
                "factory_sha256": review_image.FACTORY, "bootloader": boot_layout.BOOTLOADER,
                "boot_layout": {"boot.img": {"sha256": review_image.BOOT, "bytes": 1 << 20,
                                             "memory_bytes": 0x22a0000},
                                "vendor_boot.img": {"vendor_fields": boot_layout.DEFAULT_VENDOR_FIELDS},
                                "vendor_kernel_boot.img": {"vendor_fields": boot_layout.DEFAULT_VENDOR_FIELDS}},
                "overlay_index": 8, "stock_tree": {"matched_bases": 4},
            }
            stock["vendor_placement"] = boot_layout.vendor_placement(stock["boot_layout"])
            entry = dict(sha256=review_image.sha(self.raw), stock_inputs=inputs, qemu_cases=28)
            record = out / "entry.json"
            complete = entry | {"placement_cases": 46, "uart_cases": 8, "display_cases": 50, "qemu_cases": 132}
            record.write_text(json.dumps(complete))
            package = dict(image_sha256=bootloader.IMAGE_SHA, version=boot_layout.BOOTLOADER,
                           gcf=bootloader.expected_profile())
            for bad in (None, stock["vendor_placement"] | {"usable_as_load_map": True}):
                report.write_text(json.dumps(stock | {"bootloader_package": package, "vendor_placement": bad}))
                with self.assertRaisesRegex(ValueError, "test evidence"):
                    review_image.package(report)
            for bad in (None, package | {"gcf": {}}, package | {"image_sha256": "old"}):
                report.write_text(json.dumps(stock | {"bootloader_package": bad}))
                with self.assertRaisesRegex(ValueError, "test evidence"):
                    review_image.package(report)
            report.write_text(json.dumps(stock | {"bootloader_package": package}))
            for evidence in (entry, entry | {"placement_cases": 34, "uart_cases": 8, "qemu_cases": 70},
                             complete | {"placement_cases": 32}, complete | {"uart_cases": 6},
                             complete | {"display_cases": 28}, complete | {"qemu_cases": 110}):
                record.write_text(json.dumps(evidence))
                with self.assertRaisesRegex(ValueError, "test evidence"):
                    review_image.package(report)
                self.assertFalse((out / "offline.json").exists())
            record.write_text(json.dumps(complete))
            with patch("builtins.print"):
                review_image.package(report)
            self.assertFalse(json.loads((out / "offline.json").read_text())["physical_boot_ready"])

    def test_unbounded_or_invalid_frame(self):
        for tail in (b"", bytes(2), bytes(4), b"\xff" * 4, struct.pack("<I", 2) + b"\xff\xff"):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                boot_layout.unpack_legacy(boot_layout.LZ4_LEGACY + tail)
