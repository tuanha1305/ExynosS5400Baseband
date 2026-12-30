"""Independent checks of the freestanding Mach-O fixture and boot oracle."""
from dataclasses import replace
import unittest

from tools import bds, handoff, payload, ramfb, xnu_virt


class PayloadTest(unittest.TestCase):
    def test_existing_kernel_reader_agrees_with_fixture(self):
        code = bytes.fromhex("5f2003d5") * 10
        image = payload.package(code)
        # The XNU reader expects metadata above the image. Give its scratch
        # buffer an upper limit there without changing the VM's actual args.
        vm = handoff.VIRT
        layout = replace(vm, args=vm.image + 3 * payload.PAGE)
        memory, entry = xnu_virt.load_kernel(image, layout)
        self.assertEqual(entry, vm.image + payload.PAGE)
        start = vm.image - vm.physical
        self.assertEqual(memory[start:start + len(image)], image)
        self.assertEqual(memory[start + payload.PAGE:start + payload.PAGE + len(code)], code)
        self.assertEqual(memory[start + len(image):start + 3 * payload.PAGE], bytes(payload.PAGE - 8))

    def test_code_slot_bounds(self):
        for code in (b"", bytes(3), bytes(payload.PAGE + 4)):
            with self.assertRaises(ValueError):
                payload.package(code)
        self.assertEqual(len(payload.package(bytes(payload.PAGE))), 2 * payload.PAGE + 8)

    def test_failed_payloads(self):
        image = payload.package(bytes(4))
        disks = dict(payload.fixtures(image))
        self.assertEqual(set(disks), {*bds.PAYLOAD_ERRORS, "bad-data"})
        for disk, data in disks.items():
            with self.subTest(disk=disk):
                self.assertNotEqual(image, data)
                self.assertIn(f"payload-{disk}.img", bds.loader(disk, "payload")[1])
                with self.assertRaises(ValueError):
                    bds.loader(disk, "loader")
                trace = bds.trace(disk, True, ramfb.READY, "payload")
                if disk == "bad-data":
                    self.assertEqual(trace[-2:], ["Entering Mach-O payload", "Payload data mismatch"])
                else:
                    self.assertNotIn("ExitBootServices complete", trace)
                    self.assertEqual(trace[-1], "Mach-O payload rejected")

    def test_retry_reaches_independent_entry(self):
        for el2 in (False, True):
            trace = bds.trace("retry", True, ramfb.READY, "payload", el2)
            self.assertLess(trace.index("Mach-O segments installed"), trace.index("Refreshing stale map key"))
            self.assertEqual(trace[-2:], ["Entering Mach-O payload", bds.verified(el2)])
            self.assertNotIn(bds.HANDOFF, trace)
