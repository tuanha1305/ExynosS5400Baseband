import struct
import unittest
from pathlib import Path

from tools import cp4a_relay as relay, first_entry

TOKEN = "123456abcdef"
PC = 0x40400000
LOG = """Linux version test
Run /init as init process
ACCESS raw-fdt
ACCESS initrd
ACCESS code 40410000-41ffffff
ACCESS uid0
VM NODE uxr-123456abcdef-1-02-ff-000003
"""


class RelayTests(unittest.TestCase):
    def test_privileged_observation(self):
        result = relay.check_log(LOG, TOKEN, 1, PC)
        self.assertEqual(result["code_offset"], 65536)
        self.assertTrue(result["marker"])
        direct = LOG.split("VM NODE")[0] + "VM NO NODE\n"
        self.assertFalse(relay.check_log(direct, None, 1, PC)["marker"])
        with self.assertRaises(ValueError):
            relay.check_log(LOG, None, 1, PC)

    def test_ambiguous_or_unrelated(self):
        for old, new in (("uid0", "uid1"), ("raw-fdt", "raw-fdt\nACCESS raw-fdt"),
                         ("ACCESS initrd\n", ""), (TOKEN, "000000000000"), ("-1-", "-2-"),
                         ("000003", "000007"), ("Run /init", "Skipped /init"),
                         ("40410000-41ffffff", "00000000-00000000"),
                         ("40410000", "403fffff"), ("41ffffff", "40400000"),
                         ("41ffffff", "43000000"), ("VM NODE", "Kernel panic\nVM NODE")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                relay.check_log(LOG.replace(old, new), TOKEN, 1, PC)
        with self.assertRaises(ValueError):
            relay.check_log(LOG.rstrip(), TOKEN, 1, PC)

    def test_assembly_refuses_unpinned_or_truncated(self):
        prefix = bytearray(relay.CAPACITY + 16384)
        prefix[56:60] = b"ARM\x64"
        for size in (len(prefix), 0x24c0000):
            struct.pack_into("<QQQ", prefix, 8, 0, size, 10)
            with self.assertRaises(ValueError):
                relay.assemble(prefix, b"other kernel")

    def test_fixture_separation(self):
        for kwargs in ({}, {"cp4a": True, "signal_token": TOKEN},
                       {"cp4a": True, "screen": True}, {"cp4a": True, "vm_contiguous": True}):
            with self.assertRaises(ValueError):
                first_entry.build(Path("."), relay_token=TOKEN, **kwargs)
        with self.assertRaises(ValueError):
            first_entry.build(Path("."), relay_token="bad", cp4a=True)

    def test_vm_preflight_cannot_select_capture_or_packer(self):
        for extra in (dict(runtime_abl_end=1), dict(preflight=True), dict(screen=True),
                      dict(vm_early_token=TOKEN), dict(out=first_entry.OUT),
                      dict(out=first_entry.ROOT / "build/cp4a")):
            with self.assertRaisesRegex(ValueError, "isolated VM relay"):
                first_entry.build(Path("."), cp4a=True, relay_token=TOKEN, virt_preflight=True, **extra)
        with self.assertRaisesRegex(ValueError, "isolated VM relay"):
            first_entry.build(Path("."), cp4a=True, virt_preflight=True)

    def test_vm_header_separation(self):
        prefix = bytearray(relay.CAPACITY + 16384)
        struct.pack_into("<QQQ", prefix, 8, 0, 0x24c0000, 10)
        prefix[56:60] = b"ARM\x64"
        with self.assertRaisesRegex(ValueError, "guarded QEMU"):
            relay.assemble(prefix, b"invalid", guarded_vm=True)
        prefix[56:60] = b"QEMU"
        with self.assertRaisesRegex(ValueError, "Image header"):
            relay.assemble(prefix, b"invalid")
        with self.assertRaisesRegex(ValueError, "unpinned"):
            relay.assemble(prefix, b"invalid", guarded_vm=True)
        prefix[8] = 1
        with self.assertRaisesRegex(ValueError, "guarded QEMU"):
            relay.assemble(prefix, b"invalid", guarded_vm=True)
