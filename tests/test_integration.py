import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from tools import adt, firmware, stallion


def node(name, props, children=()):
    raw = bytearray(adt.encode({b"name": name + b"\0", **props}))
    struct.pack_into("<I", raw, 4, len(children))
    return bytes(raw) + b"".join(children)


def tree(board="stallion", ranges=adt.RANGES, address=0x400000):
    dev = node(b"intc", {b"reg": struct.pack("<2Q", address, 4096)})
    bus = node(b"arm-io", {b"ranges": ranges, b"#address-cells": struct.pack("<I", 2),
                            b"#size-cells": struct.pack("<I", 2)}, [dev])
    compat = f"google,{board}\0google,zumapro\0".encode("ascii")
    return node(b"device-tree", {b"compatible": compat}, [bus, node(b"options", {b"x": b"123"})])


class IntegrationTest(unittest.TestCase):
    def test_stallion_tree(self):
        for managed in (False, True):
            raw = stallion.build(managed=managed)
            root = adt.parse(raw)
            self.assertEqual(root.props[b"compatible"], b"google,stallion\0google,zumapro\0")
            self.assertEqual(root.children[b"psci"].props[b"method"], b"smc\0")
            cpus = root.children[b"cpus"].children
            self.assertEqual(len(cpus), 8)
            for i in range(8):
                props = cpus[f"cpu{i}".encode()].props
                self.assertEqual(props[b"reg"], struct.pack("<I", i * 256))
                self.assertEqual(props[b"timebase-frequency"], struct.pack("<I", 24576000))
            devices = root.children[b"arm-io"].children
            self.assertEqual(struct.unpack("<4Q", devices[b"intc"].props[b"reg"]),
                             (0x400000, 0x10000, 0x440000, 0x200000))
            timer = root.children[b"timer"].props
            self.assertEqual(timer[b"virtual-ppi"], struct.pack("<I", 11))
            self.assertEqual(timer[b"clock-frequency"], struct.pack("<I", 24576000))
            uart = devices[b"uart0"].props
            self.assertEqual(struct.unpack("<QQ", uart[b"reg"]), (0x870000, 0x100))
            self.assertEqual(uart[b"reg-io-width"], struct.pack("<I", 4))
            self.assertEqual(uart[b"uart-spi"], struct.pack("<I", 641))
            mmu = devices[b"pcie-sysmmu"].props
            self.assertEqual(struct.unpack("<QQ", mmu[b"reg"]), (0x2060000, 0x10000))
            self.assertEqual(mmu[b"fault-spi"], struct.pack("<I", 424))
            self.assertEqual(mmu[b"hsi-block"], struct.pack("<I", 1))
            self.assertEqual(devices[b"s5400"].props[b"status"], b"okay\0" if managed else b"disabled\0")
            with self.assertRaisesRegex(ValueError, "disagree"):
                adt.augment(raw, "komodo")

    def test_stallion_conflicting_resource(self):
        with patch.object(stallion, "GIC", [(0x12100000, 4096)]):
            with self.assertRaisesRegex(ValueError, "owns"):
                stallion.build(managed=True)

    def test_adt(self):
        for board in ("stallion", "komodo"):
            original = tree(board)
            augmented = adt.augment(original, board)
            root = adt.parse(augmented)
            self.assertEqual(root.children[b"options"].props[b"x"], b"123")
            props = root.children[b"arm-io"].children[b"s5400"].props
            self.assertEqual(props[b"status"], b"disabled\0")
            self.assertEqual(struct.unpack("<4Q", props[b"reg"]),
                             (0x2100000, 0x2000, 0x2400000, 0x381000))
            self.assertEqual(struct.unpack("<2Q", props[b"cfg0-physical"]), (0x40ffe000, 0x2000))
            with self.assertRaises(ValueError):
                adt.augment(augmented, board)

    def test_managed_adt(self):
        raw = adt.augment(tree(), "stallion", managed=True)
        props = adt.parse(raw).children[b"arm-io"].children[b"s5400"].props
        self.assertEqual(props[b"status"], b"okay\0")
        self.assertEqual(struct.unpack("<QQ", props[b"pcie-memory-physical"]), (0x40000000, 0xff0000))
        self.assertEqual(struct.unpack("<4Q", props[b"gpio-pages"]),
                         (0x10840000, 0x10c40000, 0x154e0000, 0x12040000))
        self.assertEqual(struct.unpack("<I", props[b"msi-spi"]), (416,))
        self.assertEqual(struct.unpack("<I", props[b"pmu-offset"]), (0x3ec4,))
        self.assertEqual(struct.unpack("<QQ", props[b"dl-control-physical"]), (0xe8000000, 0x100000))

    def test_adt_mismatch(self):
        for data in (tree("komodo"), tree(ranges=bytes(24)), tree(address=0x2400000),
                     tree() + b"x", tree()[:-1], tree()[:32], bytes(8)):
            with self.assertRaises(ValueError):
                adt.augment(data, "stallion")

    def test_factory_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.zip"
            profile = ("CP1A.260505.005", "g5400i-251201-260127-B-14784805")
            self.assertIn(profile, firmware.FACTORIES.values())
            name = "stallion-cp1a.260505.005/radio-stallion-" + profile[1] + ".img"
            for filenames in ((name,), (name, name.lower()), ("wrong.img",),
                              (name.replace("g5400i", "other"),)):
                with zipfile.ZipFile(path, "w") as archive:
                    for filename in filenames:
                        archive.writestr(filename, b"fixture")
                with self.assertRaises(ValueError):
                    firmware.inspect(path)
                checksum = hashlib.sha256(path.read_bytes()).hexdigest()
                with patch.dict(firmware.FACTORIES, {checksum: profile}):
                    if filenames == (name,):
                        info = firmware.inspect(path)
                        self.assertEqual(info["radio_sha256"], hashlib.sha256(b"fixture").hexdigest())
                        self.assertFalse(info["signature_verified"])
                    else:
                        with self.assertRaises(ValueError):
                            firmware.inspect(path)
                self.assertEqual(list(Path(tmp).iterdir()), [path])
