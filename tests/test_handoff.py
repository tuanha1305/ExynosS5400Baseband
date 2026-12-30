from dataclasses import replace
import json
import struct
import unittest
import zlib

from tools import adt, handoff, stallion
from tools.handoff import VIRT


class HandoffTest(unittest.TestCase):
    def test_arguments_and_memory_map(self):
        args, tree = handoff.prepare(VIRT)
        self.assertEqual(len(args), 1152)
        self.assertEqual(struct.unpack_from("<HH4x4Q", args),
                         (2, 2, VIRT.virtual, VIRT.physical, VIRT.size, VIRT.top))
        self.assertEqual(struct.unpack_from("<QI", args, 96), (VIRT.virtual + 0x20000, len(tree)))
        self.assertEqual(args[108:1144], bytes(1036))
        self.assertEqual(struct.unpack_from("<Q", args, 1144), (VIRT.size,))
        root = adt.parse(tree)
        chosen = root.children[b"chosen"]
        regions = chosen.children[b"memory-map"].props
        self.assertEqual(struct.unpack("<QQ", regions[b"BootArgs"]), (VIRT.args, len(args)))
        self.assertEqual(struct.unpack("<QQ", regions[b"DeviceTree"]), (VIRT.tree, len(tree)))
        self.assertEqual(chosen.props[b"dram-size"], struct.pack("<Q", VIRT.size))
        modem = root.children[b"arm-io"].children[b"s5400"]
        self.assertEqual(modem.props[b"status"], b"disabled\0")
        self.assertEqual(handoff.prepare(VIRT), (args, tree))

    def test_guest_platform_nodes(self):
        _, plain = handoff.prepare(VIRT)
        self.assertNotIn(b"loader-dtbo-id", adt.parse(plain).children[b"chosen"].props)
        with self.assertRaisesRegex(ValueError, "limited to QEMU"):
            handoff.prepare(replace(VIRT, top=VIRT.top + 4096), guest=True)
        _, raw = handoff.prepare(VIRT, guest=True)
        root = adt.parse(raw)
        self.assertTrue({b"cpus", b"arm-io", b"defaults", b"options"} <= root.children.keys())
        props = root.children[b"chosen"].props
        self.assertEqual(struct.unpack("<I", props[b"loader-dtbo-id"]), (0x61306,))
        self.assertEqual(struct.unpack("<I", props[b"loader-dtbo-rev"]), (0x10000,))
        bank = props[b"nvram-proxy-data"]
        self.assertEqual(len(bank), 8192)
        self.assertEqual(struct.unpack("<I", props[b"nvram-bank-size"]), (len(bank),))
        pos = 0
        for expected in (b"nvram", b"common", b"free"):
            tag, check, blocks, name = struct.unpack_from("<BBH12s", bank, pos)
            self.assertEqual(name.rstrip(b"\0"), expected)
            total = tag + sum(bank[pos + 2:pos + 16])
            while total > 255:
                total = (total & 255) + (total >> 8)
            self.assertEqual(check, total)
            if pos == 0:
                self.assertEqual(struct.unpack_from("<I", bank, 16)[0], zlib.adler32(bank[20:]))
            self.assertFalse(any(bank[pos + (20 if pos == 0 else 16):pos + 16 * blocks]))
            pos += 16 * blocks
        self.assertEqual(pos, len(bank))

    def test_fixed_reservations(self):
        profile = json.loads(stallion.MEMORY.read_text())
        self.assertEqual(len(profile["fixed"]), 33)
        self.assertEqual(len(profile["dynamic_sizes"]), 14)
        handoff.validate(VIRT, profile)
        with self.assertRaisesRegex(ValueError, "reserved"):
            handoff.prepare(replace(VIRT, size=VIRT.size + handoff.BLOCK))
        for start in ("0x80000000", "0x88000000", "0x8ffff000"):
            with self.assertRaisesRegex(ValueError, "reserved"):
                handoff.validate(VIRT, dict(profile, fixed={"test": [start, "0x1000"]}))

    def test_invalid_placement(self):
        for change in (dict(physical=0x70000000), dict(physical=VIRT.physical + 4096),
                       dict(size=0x8000000), dict(size=1 << 64), dict(virtual=0),
                       dict(virtual=(1 << 64) - handoff.BLOCK), dict(args=VIRT.tree),
                       dict(tree=VIRT.args), dict(tree=VIRT.tree + 1), dict(image=VIRT.tree + 4096),
                       dict(top=VIRT.image), dict(top=VIRT.physical + VIRT.size)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                handoff.prepare(replace(VIRT, **change))
