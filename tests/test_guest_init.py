import hashlib
import struct
import unittest
from unittest.mock import patch

from tools import adt, guest_init, handoff, prelink_inputs, xnu_virt


class RamdiskTest(unittest.TestCase):
    def test_qemu_only(self):
        for layout, guest in ((handoff.NATIVE, True), (handoff.VIRT, True), (handoff.PRELINK, False)):
            with self.assertRaisesRegex(ValueError, "prelinked QEMU"):
                handoff.prepare(layout, guest=guest, ramdisk=True)
        for enabled in (False, True):
            args, tree = handoff.prepare(handoff.PRELINK, guest=True, ramdisk=enabled)
            chosen = adt.parse(tree).children[b"chosen"]
            regions = chosen.children[b"memory-map"].props
            self.assertEqual(b"rd=md0" in args[108:].split(b"\0")[0].split(), enabled)
            self.assertEqual(b"RAMDisk" in regions, enabled)
            self.assertEqual(chosen.props[b"amfi-only-platform-code"], struct.pack("<I", 1))
            addr, size = struct.unpack("<QQ", regions[b"TrustCache"])
            self.assertEqual(size, handoff.GUEST_TRUST_SIZE if enabled else handoff.TRUST_SIZE)
            if enabled:
                base, length = struct.unpack("<QQ", regions[b"RAMDisk"])
                self.assertEqual((base, length), (handoff.RAMDISK_ADDR, handoff.RAMDISK_SIZE))
                self.assertLessEqual(addr + size, base)
                self.assertEqual((base | length) % handoff.PAGE, 0)
                self.assertLessEqual(base + length, struct.unpack_from("<Q", args, 32)[0])

    def test_overlap(self):
        for addr in (handoff.TRUST_ADDR + handoff.TRUST_SIZE, handoff.PRELINK.top):
            with patch.object(handoff, "RAMDISK_ADDR", addr), self.assertRaisesRegex(ValueError, "outside"):
                handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True)

    def test_synthetic_bundle_and_disk(self):
        # Exercise the format without an Apple restore archive or a cross compiler.
        trust = struct.pack("<3I", 2, 12, 64) + bytes(handoff.TRUST_SIZE - 12)
        program = b"p" * 16776
        probe = bytes(range(32))
        with patch.object(prelink_inputs, "TRUST_SHA", hashlib.sha256(trust).hexdigest()), \
                patch.object(guest_init, "INIT_SHA", hashlib.sha256(program).hexdigest()):
            bundle, disk = guest_init.fixtures(trust, program, probe)
            for inputs in ((trust[:-1], program, probe), (trust, program + b"!", probe),
                           (trust, program, probe[:-1])):
                with self.assertRaises(ValueError):
                    guest_init.fixtures(*inputs)
        self.assertEqual(len(bundle), handoff.GUEST_TRUST_SIZE)
        self.assertEqual(struct.unpack_from("<4I", bundle), (3, 16, 68, len(trust) + 4))
        self.assertEqual(bundle[16:-48], trust[12:])
        self.assertEqual(struct.unpack_from("<I16xI20s4B", bundle, len(bundle) - 48),
                         (2, 1, guest_init.CDHASH, 2, 0, 0, 0))
        self.assertEqual(len(disk), handoff.RAMDISK_SIZE)
        self.assertEqual(struct.unpack_from("<8sII4Q", disk), (b"N4KROOT\0", 1, 2, 4096, len(program), 24576, 32))
        self.assertEqual(disk[4096:4096 + len(program)], program)
        self.assertEqual(disk[24576:24576 + 32], probe)

    def test_requires_mount_and_readback(self):
        lines = (*xnu_virt.POLICY_LOG, "loaded external trust cache module: 2",
                 "Added memory device md0/rmd0", "BSD root: md0, major 3, minor 0",
                 "load_init_program: attempting to load /sbin/launchd")
        log = "\n".join(lines)
        driver = dict.fromkeys(xnu_virt.DRIVER_STATE, 1)
        user = dict(pid=1, fd=0, size=32, close=0, sha256="abc")
        report = dict(root_device="md0", root_vnode="0xff00", probe_sha256="abc", user=user)
        self.assertTrue(all(xnu_virt.prelink_state(log, driver, report).values()))
        for line in lines:
            self.assertFalse(all(xnu_virt.prelink_state(log.replace(line, ""), driver, report).values()))
        for key in report:
            partial = report.copy()
            del partial[key]
            self.assertFalse(all(guest_init.evidence(log, partial).values()))
        for key, bad in dict(pid=2, fd=-1, size=31, close=1, sha256="def").items():
            partial = dict(report, user={**user, key: bad})
            self.assertFalse(all(guest_init.evidence(log, partial).values()))
