"""Small metadata-only fixtures. These carry no signatures or bootable content."""
import io
from pathlib import Path
import struct
import tempfile
import unittest
import uuid
import zlib

from tools import adt, apfs_snapshot as apfs, guest_init, handoff, system_root

UID = "D4DE59F9-A2ED-456B-9991-F689CE09730D"
BLOCK = 4096


def metadata(block):
    words = struct.unpack_from("<1022I", block, 8)
    mod = 0xffffffff
    a = sum(words)
    b = sum((1022 - i) * word for i, word in enumerate(words))
    low = mod - (a + b) % mod
    struct.pack_into("<II", block, 0, low, mod - (a + low) % mod)
    return block


def image(sealed=True):
    nx, omap, tree, volume, snapshots, snap = [bytearray(BLOCK) for _ in range(6)]
    struct.pack_into("<Q", nx, 16, 26)
    struct.pack_into("<4sIQ", nx, 32, b"NXSB", BLOCK, 7)
    struct.pack_into("<IIQ", nx, 104, 1, 0, 1)
    struct.pack_into("<Q", nx, 160, 2)
    struct.pack_into("<Q", nx, 184, 99)
    struct.pack_into("<I", omap, 24, 0x4000000b)
    struct.pack_into("<Q", omap, 48, 3)
    struct.pack_into("<IIHHIHH", tree, 24, 0x40000002, 11, 7, 0, 1, 0, 16)
    struct.pack_into("<HH", tree, 56, 0, 16)
    struct.pack_into("<QQ", tree, 72, 99, 25)
    struct.pack_into("<IIQ", tree, BLOCK - 56, 0, BLOCK, 4)
    struct.pack_into("<QQ", volume, 8, 99, 25)
    volume[32:36] = snap[32:36] = b"APSB"
    volume[240:256] = snap[240:256] = uuid.UUID(UID).bytes
    volume[704:710] = b"System"
    struct.pack_into("<H", volume, 0x3c4, 1)
    struct.pack_into("<I", volume, 0x7c, 0x40000002)
    struct.pack_into("<Q", volume, 0x98, 5)
    struct.pack_into("<Q", volume, 0xd8, 1)
    struct.pack_into("<IIHHIHH", snapshots, 24, 0x40000002, 16, 3, 0, 1, 0, 16)
    struct.pack_into("<4H", snapshots, 56, 0, 8, 56, 56)
    struct.pack_into("<Q", snapshots, 72, (1 << 60) | 17)
    struct.pack_into("<8xQ32xH6s", snapshots, BLOCK - 96, 6, 6, b"alpha\0")
    if sealed:
        struct.pack_into("<Q", snap, 56, 0x20)
        struct.pack_into("<Q", snap, 0x400, 7)
    return b"".join(metadata(b) for b in (nx, nx, omap, tree, volume, snapshots, snap))


class InstalledRootTest(unittest.TestCase):
    def test_disk_to_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Installed.raw"
            path.write_bytes(image())
            _, _, info, _ = system_root.inspect_installed(path)
            self.assertEqual((info["uuid"], info["snapshot_xid"]), (UID, 17))
            args, tree = handoff.prepare(handoff.PRELINK, guest=True, storage=True, disk_root=True,
                                         root_uuid=info["uuid"], system_blob=bytes(208),
                                         snapshot=info["selected_snapshot"])
            chosen = adt.parse(tree).children[b"chosen"]
            self.assertEqual(chosen.props[b"root-snapshot-name"], b"alpha\0")
            self.assertNotIn(b"rd=", args[108:].split(b"\0", 1)[0])
            self.assertNotIn(b"RAMDisk", chosen.children[b"memory-map"].props)
            with self.assertRaisesRegex(ValueError, "existing sealed"):
                system_root.inspect_installed(path, "absent")
            path.write_bytes(image(False))
            with self.assertRaisesRegex(ValueError, "no sealed"):
                system_root.inspect_installed(path)

    def test_bad_metadata(self):
        for offset in (8, BLOCK + 16, 2 * BLOCK + 48, 3 * BLOCK + 56, 4 * BLOCK + 240,
                       5 * BLOCK + 72, 6 * BLOCK + 56):
            data = bytearray(image())
            data[offset] ^= 1
            with self.assertRaises(ValueError):
                apfs.inspect(io.BytesIO(data), len(data))
        with self.assertRaises(ValueError):
            handoff.prepare(handoff.PRELINK, guest=True, storage=True, disk_root=True,
                            root_uuid=UID, system_blob=bytes(208), snapshot="a\0b")

    def test_gpt(self):
        gpt = bytearray(1536)
        gpt[1024:1040] = apfs.APFS_GUID
        struct.pack_into("<QQ", gpt, 1056, 3, 58)
        struct.pack_into("<8sII", gpt, 512, b"EFI PART", 0x10000, 92)
        struct.pack_into("<QIII", gpt, 584, 2, 1, 128, zlib.crc32(gpt[1024:1152]))
        struct.pack_into("<I", gpt, 528, zlib.crc32(gpt[512:604]))
        data = gpt + image()
        self.assertEqual(apfs.inspect(io.BytesIO(data), len(data))["container"], "disk0s1")
        data[1024] ^= 1
        with self.assertRaisesRegex(ValueError, "GPT table"):
            apfs.inspect(io.BytesIO(data), len(data))

    def test_authentication_is_required(self):
        report = dict(system_profile="installed-root", root_device="disk2s1", root_uuid=UID,
                      mount_errno=0, root_vnode="0x1234", rootauth_errno=80,
                      system_volume=dict(name="System", uuid=UID, xid=26, selected_snapshot="alpha",
                                         snapshot_xid=17, sealed_snapshots={"alpha": 17}, container="disk0", sectors=56))
        log = (f"Waiting on IOPropertyMatch {UID}\nBSD root: disk2s1, major 1\n"
               f"disk2s1 vol-uuid: {UID} block size: 4096\nbest xid 26 @ 1\n"
               "disk2s1 mount-complete volume System\nbooting xid: 17\n")
        self.assertFalse(guest_init.disk_root_evidence(log, report)["root_ready"])
        report["rootauth_errno"] = 0
        self.assertTrue(guest_init.disk_root_evidence(log, report)["root_ready"])
        self.assertFalse(guest_init.disk_root_evidence(log.replace(": 17", ": 170"), report)["root_ready"])
