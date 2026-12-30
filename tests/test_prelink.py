import hashlib
import struct
import unittest

from tools import adt, handoff, prelink_inputs as inputs, xnu_virt


class PrelinkedGuestTest(unittest.TestCase):
    def test_qemu_layout(self):
        layout = handoff.PRELINK
        with self.assertRaisesRegex(ValueError, "requires QEMU"):
            handoff.prepare(layout)
        args, tree = handoff.prepare(layout, guest=True)
        root = adt.parse(tree)
        self.assertEqual(root.props[b"model"], b"stallion-qemu\0")
        self.assertEqual(list(root.children[b"cpus"].children), [b"cpu0"])
        self.assertEqual(struct.unpack_from("<QI", args, 96),
                         (layout.virtual + layout.tree - layout.physical, len(tree)))
        chosen = root.children[b"chosen"]
        self.assertEqual(chosen.props[b"amfi-only-platform-code"], struct.pack("<I", 1))
        self.assertEqual(chosen.props[b"crypto-hash-method"], b"sha2-384\0")
        region = chosen.children[b"memory-map"].props[b"TrustCache"]
        address, size = struct.unpack("<QQ", region)
        self.assertEqual((address, size), (handoff.TRUST_ADDR, handoff.TRUST_SIZE))
        self.assertLessEqual(layout.tree + len(tree), address)
        self.assertLessEqual(address + size, layout.top)
        bus = root.children[b"qemu-io"]
        self.assertEqual(struct.unpack("<3Q", bus.props[b"ranges"]), (0, 0x8000000, 0x4000000))
        self.assertEqual(struct.unpack("<4Q", bus.children[b"intc"].props[b"reg"]),
                         (0, 0x10000, 0xa0000, 0xf60000))
        self.assertEqual(root.children[b"arm-io"].props[b"ranges"], adt.RANGES)
        self.assertEqual(root.children[b"arm-io"].children[b"s5400"].props[b"status"], b"disabled\0")
        _, other = handoff.prepare(handoff.NATIVE, guest=True)
        self.assertNotIn(b"qemu-io", adt.parse(other).children)

    def test_prelink_report(self):
        data = b"test"
        report = dict(original_sha256=inputs.ORIGINAL_SHA, page_size=4096,
                      candidate_sha256=hashlib.sha256(data).hexdigest(), candidate_bytes=len(data),
                      components=list(inputs.REQUIRED), original_executable_sha256=dict.fromkeys(inputs.REQUIRED),
                      images_modified=False, source_inputs_modified=False,
                      sparse_index={"headers": list(range(len(inputs.REQUIRED)))},
                      slide=-0x1000000, early_security_initializers={inputs.AMFI: 0xfffffff004ab4ae0})
        self.assertEqual(inputs.validate_report(report, data), len(inputs.REQUIRED))
        with self.assertRaisesRegex(ValueError, "trust bundle"):
            inputs.validate(report, data, bytes(handoff.TRUST_SIZE))
        for field, value in (("original_sha256", ""), ("candidate_sha256", ""), ("slide", 0),
                             ("page_size", 16384), ("images_modified", True), ("components", []),
                             ("sparse_index", {"headers": []}), ("early_security_initializers", {})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                inputs.validate_report({**report, field: value}, data)

    def test_root_wait_evidence(self):
        lines = (*xnu_virt.POLICY_LOG, "Waiting on IOMedia")
        log = "\n".join(lines)
        driver = dict.fromkeys(xnu_virt.DRIVER_STATE, 1)
        self.assertTrue(all(xnu_virt.prelink_state(log, driver).values()))
        for line in lines:
            self.assertFalse(all(xnu_virt.prelink_state(log.replace(line, ""), driver).values()))
        for key in driver:
            self.assertFalse(all(xnu_virt.prelink_state(log, {**driver, key: 0}).values()))
