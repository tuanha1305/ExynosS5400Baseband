from dataclasses import replace
import json
import struct
import unittest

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
