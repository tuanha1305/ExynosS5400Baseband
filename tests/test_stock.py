import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from tools import firmware, stock

BUILD = "CP3A.261005.005"
RADIO = "g5400i-260604-260807-B-16035863"


def vendor(trees):
    header = bytearray(4096)
    struct.pack_into("<8sII", header, 0, b"VNDRBOOT", 4, 2048)
    struct.pack_into("<I", header, 24, 9)
    struct.pack_into("<II", header, 2096, 2128, len(trees))
    return header + bytes(2048) + trees


def phone(key, name):
    assert key == "getprop"
    return {"ro.product.device": "stallion", "ro.build.id": BUILD,
            "ro.boot.hardware.revision": "MP1.0", "ro.board.platform": "zumapro",
            "gsm.version.baseband": RADIO + "," + RADIO,
            "ro.boot.dtbo_idx": "8"}[name]


class StockTest(unittest.TestCase):
    def test_phone(self):
        self.assertEqual(firmware.phone_index(phone, BUILD, RADIO), 8)
        for name, bad in (("ro.product.device", "komodo"), ("ro.build.id", BUILD + ".A1"),
                          ("gsm.version.baseband", RADIO + ",other"),
                          ("ro.boot.dtbo_idx", ""), ("ro.boot.dtbo_idx", "8,1")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                firmware.phone_index(lambda k, n: bad if n == name else phone(k, n), BUILD, RADIO)

    def test_archive_selects_phone_profile(self):
        sha = "d1d2550268de9fd4bfdd4ff0910cc4471fec6ba361506278c25f34f312106675"
        self.assertEqual(firmware.FACTORIES[sha], (BUILD, RADIO))
        for build, radio in firmware.FACTORIES.values():
            if build != BUILD:
                with self.assertRaisesRegex(ValueError, "ro.build.id"):
                    firmware.phone_index(phone, build, radio)
                with self.assertRaisesRegex(ValueError, "baseband"):
                    firmware.phone_index(phone, BUILD, radio)

    def test_vendor_bounds(self):
        base = struct.pack(">II", 0xd00dfeed, 40) + bytes(32)
        self.assertEqual(list(stock.dtbs(vendor(base * 4) + b"padding")), [base] * 4)
        for invalid in (vendor(b""), vendor(base)[:-1], vendor(bytes(40)),
                        vendor(base + bytes(2)), vendor(base)[:2100], bytes(2128)):
            with self.assertRaises(ValueError):
                list(stock.dtbs(invalid))

    def test_factory_device_match(self):
        base = struct.pack(">II", 0xd00dfeed, 40) + bytes(32)
        table = struct.pack(">8I", 0xd7b7ab1e, 320 + len(base), 32, 32, 9, 32, 4096, 0)
        table += bytes(8 * 32) + struct.pack(">8I", len(base), 320, 0x61306, 0x10000, 0, 0, 0, 0)
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("android-info.txt", "require board=stallion\nrequire version-baseband=" + RADIO)
            z.writestr("dtbo.img", table + base + bytes(256))
            z.writestr("vendor_kernel_boot.img", vendor(base * 4))
            z.writestr("modem.img", b"synthetic modem")
        prefix = "stallion-" + BUILD.lower()
        expected = json.loads((stock.ROOT / "boards/mp.json").read_text())["stallion"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"{prefix}/radio-stallion-{RADIO.lower()}.img", b"synthetic radio")
                z.writestr(f"{prefix}/image-{prefix}.zip", inner.getvalue())
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            with patch.dict(firmware.FACTORIES, {sha: (BUILD, RADIO)}), patch.object(stock, "Tree"), \
                    patch.object(stock.stallion, "validate") as validate, \
                    patch.object(stock, "inventory", return_value=expected) as inventory:
                report = firmware.inspect(path, "fixture", phone)
                self.assertEqual(report["device_dtbo_index"], 8)
                self.assertEqual(report["stock_tree"]["matched_bases"], 4)
                self.assertEqual(inventory.call_count, 4)
                self.assertEqual(validate.call_count, 4)
                self.assertFalse(report["signature_verified"])
                self.assertNotEqual(report["radio_sha256"], report["modem_image"]["sha256"])
                with self.assertRaisesRegex(ValueError, "index"):
                    firmware.inspect(path, "fixture", lambda k, n: "7" if n == "ro.boot.dtbo_idx" else phone(k, n))
                inventory.side_effect = [expected] * 3 + [dict(expected, pcie_channel=1)]
                with self.assertRaisesRegex(ValueError, "DTB 3.*pcie_channel"):
                    firmware.inspect(path, "fixture", phone)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
