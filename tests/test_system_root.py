import hashlib
from pathlib import Path
import plistlib
from types import SimpleNamespace
import struct
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tools import adt, guest_init, handoff, system_root as root, xnu_virt


def superblock():
    data = bytearray(4096)
    struct.pack_into("<Q", data, 16, root.XID)
    data[32:36] = b"APSB"
    data[0xf0:0x100] = uuid.UUID(root.VOLUME_UUID).bytes
    data[0x2c0:0x2c0 + len(root.VOLUME)] = root.VOLUME.encode()
    return bytes(data)


class SystemRootTest(unittest.TestCase):
    def test_system_volume_member(self):
        body = bytes(range(208))
        member = bytes.fromhex("3081e21604494d34501604697379731601300481d0") + body
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / (root.OS + ".root_hash")
            path.write_bytes(member)
            with self.assertRaisesRegex(ValueError, "SystemVolume"):
                root.payload(folder)
            with patch.object(root, "ROOT_DIGEST", hashlib.sha384(member).hexdigest()):
                self.assertEqual(root.payload(folder), body)
                for bad in (member[:-1], member + b"!", member.replace(b"isys", b"cssy")):
                    path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        root.payload(folder)

    def test_handoff_is_disk_only(self):
        opts = dict(guest=True, storage=True, disk_root=True)
        key = b"system-volume-auth-blob"
        for blob in (None, bytes(range(208))):
            _, tree = handoff.prepare(handoff.PRELINK, **opts, system_blob=blob)
            chosen = adt.parse(tree).children[b"chosen"]
            self.assertEqual(chosen.props.get(key), blob)
            self.assertNotIn(b"RAMDisk", chosen.children[b"memory-map"].props)
        for blob in (bytes(207), bytes(209)):
            with self.assertRaisesRegex(ValueError, "SystemVolume"):
                handoff.prepare(handoff.PRELINK, **opts, system_blob=blob)
        with self.assertRaisesRegex(ValueError, "SystemVolume"):
            handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True, system_blob=bytes(208))

    def test_uuid_root_has_no_bsd_override(self):
        opts = dict(guest=True, storage=True, disk_root=True, system_blob=bytes(208))
        args, tree = handoff.prepare(handoff.PRELINK, root_uuid=root.VOLUME_UUID.lower(), **opts)
        self.assertNotIn(b"rd=", args[108:].split(b"\0", 1)[0])
        chosen = adt.parse(tree).children[b"chosen"]
        selector = chosen.props[b"root-matching"]
        self.assertTrue(selector.endswith(b"\0"))
        self.assertEqual(plistlib.loads(b'<plist version="1.0">' + selector[:-1] + b"</plist>"),
                         {"IOProviderClass": "IOMedia", "IOPropertyMatch": {"UUID": root.VOLUME_UUID}})
        self.assertEqual(chosen.props[b"system-volume-auth-blob"], bytes(208))
        self.assertNotIn(b"RAMDisk", chosen.children[b"memory-map"].props)
        with self.assertRaises(ValueError):
            handoff.prepare(handoff.PRELINK, root_uuid="invalid", **opts)
        with self.assertRaisesRegex(ValueError, "disk root"):
            handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True, root_uuid=root.VOLUME_UUID)

    def test_uuid_root_matching_and_authentication(self):
        report = dict(system_profile="system-uuid", root_uuid=root.VOLUME_UUID, disk_sha256=root.RAW_SHA,
                      root_device="disk3s1", mount_errno=0, rootauth_errno=80)
        log = (f"Waiting on IOPropertyMatch {root.VOLUME_UUID}\nBSD root: disk3s1, major 1\n"
               f"disk3s1 vol-uuid: {root.VOLUME_UUID} block size: 4096\nbest xid {root.XID} @ 3\n"
               f"disk3s1 mount-complete volume {root.VOLUME}")
        checks = guest_init.disk_root_evidence(log, report)
        self.assertTrue(checks["root_selected"] and checks["apfs_root_mount"])
        self.assertFalse(checks["root_authenticated"] or checks["root_ready"])
        for bad in (log.split("\n", 1)[1], log.replace("disk3s1 vol-uuid", "disk2s1 vol-uuid"),
                    log.replace(root.VOLUME_UUID, "wrong", 1)):
            self.assertFalse(guest_init.disk_root_evidence(bad, report)["root_selected"])
        for change in (dict(root_uuid="other"), dict(root_device="disk1s1"), dict(system_profile="system-root")):
            self.assertFalse(guest_init.disk_root_evidence(log, report | change)["root_selected"])

    def test_volume_snapshot_metadata(self):
        block = bytearray(superblock())
        self.assertFalse(root.volume_info(block)["sealed"])
        self.assertEqual(root.volume_info(block)["snapshots"], 0)
        struct.pack_into("<Q", block, 0x38, 0x28)
        struct.pack_into("<Q", block, 0xd8, 3)
        self.assertTrue(root.volume_info(block)["sealed"])
        self.assertEqual(root.volume_info(block)["snapshots"], 3)
        for offset in (16, 32, 0xf0, 0x2c0):
            bad = block.copy()
            bad[offset] ^= 1
            with self.assertRaises(ValueError):
                root.volume_info(bad)

    def test_disk_pin(self):
        data = bytes(512) + superblock()
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
                root, RAW_BYTES=len(data), RAW_SHA=hashlib.sha256(data).hexdigest(), VOLUME_OFFSET=512):
            folder = Path(tmp)
            path = folder / "OS.raw"
            path.write_bytes(data)
            _, sector, info = root.inspect_disk(folder)
            self.assertEqual(sector, hashlib.sha256(bytes(512)).hexdigest())
            self.assertEqual(info["uuid"], root.VOLUME_UUID)
            for bad in (data[:-1], data[:-1] + b"!"):
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    root.inspect_disk(folder)

    def test_expansion_publishes_only_verified_disk(self):
        data = bytes(512) + superblock()
        source = b"test UDIF"
        image = SimpleNamespace(size=len(data), blocks=lambda: [data])
        reader = SimpleNamespace(Image=lambda path: image)
        with tempfile.TemporaryDirectory() as tmp, patch.dict("sys.modules", {"unixnu.udif": reader}), \
                patch.object(root, "payload", return_value=bytes(208)), patch.multiple(
                    root, OS_DIGEST=hashlib.sha384(source).hexdigest(), RAW_BYTES=len(data),
                    RAW_SHA=hashlib.sha256(data).hexdigest(), VOLUME_OFFSET=512):
            folder = Path(tmp)
            path = folder / root.OS
            path.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "OS member"):
                root.prepare(folder)
            path.write_bytes(source)
            with patch.object(root, "RAW_SHA", "wrong"), self.assertRaisesRegex(ValueError, "raw disk"):
                root.prepare(folder)
            self.assertFalse((folder / "OS.raw").exists())
            result = root.prepare(folder)
            self.assertEqual(result[0].read_bytes(), data)
            self.assertEqual(result, root.prepare(folder))

    def test_restore_preflight(self):
        info = root.volume_info(superblock())
        with self.assertRaisesRegex(ValueError, "EAUTH.*system-data.*diagnose"):
            root.check_boot_root(info)
        # Screening this specific failure is separate from guest authentication.
        root.check_boot_root(info | dict(sealed=True, snapshots=1))

    def test_data_mount_stays_on_md0(self):
        opts = dict(guest=True, ramdisk=True, storage=True, boot_data=True, system_data=True)
        args, tree = handoff.prepare(handoff.PRELINK, **opts)
        command = args[108:].split(b"\0", 1)[0].split()
        self.assertIn(b"rd=md0", command)
        self.assertIn(b"stallion-data=2", command)
        self.assertNotIn(b"rd=disk1s1", command)
        chosen = adt.parse(tree).children[b"chosen"]
        self.assertIn(b"RAMDisk", chosen.children[b"memory-map"].props)
        self.assertNotIn(b"system-volume-auth-blob", chosen.props)
        self.assertNotIn(b"root-matching", chosen.props)
        for change in (dict(boot_data=False), dict(disk_root=True), dict(ramdisk=False)):
            with self.assertRaises(ValueError):
                handoff.prepare(handoff.PRELINK, **(opts | change))

    def test_read_version_at_eof(self):
        info = dict(ProductVersion="17.7.11", ProductBuildVersion="21H461")
        data = plistlib.dumps(info)
        self.assertTrue(guest_init.version_evidence(data, 0, 0)["verified"])
        for eof, close in ((1, 0), (0, 1)):
            self.assertFalse(guest_init.version_evidence(data, eof, close)["verified"])
        for key in info:
            wrong = plistlib.dumps(info | {key: "wrong"})
            self.assertFalse(guest_init.version_evidence(wrong, 0, 0)["verified"])
        for bad in (b"", data[:-20], bytes(8194), plistlib.dumps([]), plistlib.dumps({})):
            with self.assertRaises(ValueError):
                guest_init.version_evidence(bad, 0, 0)

    def test_system_data_evidence(self):
        log = (f"disk0s1 stable checkpoint indices: desc 2 data 4\nbest xid {root.XID} @ 3\n"
               f"disk1s1 vol-uuid: {root.VOLUME_UUID} block size: 4096\n"
               f"disk1s1 mount-complete volume {root.VOLUME}\nStallion QEMU data mount errno 0")
        state = dict(_native_virtio_ready=1, _native_virtio_sectors=root.RAW_BYTES // 512,
                     _native_virtio_read_requests=167, _native_virtio_read_failures=0,
                     _native_virtio_mmio_physical=0xa000000, class_layout=True, sector_sha256="abc")
        fs = dict(type="apfs", readonly=True, flags=0x1d, path="/dev/stallion", source="/dev/disk1s1",
                  block_size=4096, blocks=1483776, entries=[".", "..", "System"])
        report = dict(storage=state, system_profile="system-data", sector_sha256="abc",
                      disk_sha256=root.RAW_SHA, volume=fs, mount_errno=0, system_version=dict(verified=True),
                      devices=["disk0", "disk0s1", "disk1", "disk1s1"])
        self.assertTrue(all(guest_init.disk_evidence(log, report, False, boot_data=True).values()))
        for change in (dict(system_version={}), dict(volume=fs | dict(flags=1)), dict(disk_sha256="wrong"),
                       dict(volume=fs | dict(blocks=32768)), dict(storage=state | dict(_native_virtio_sectors=262144))):
            self.assertFalse(all(guest_init.disk_evidence(log, report | change, False, boot_data=True).values()))

    def test_root_controls(self):
        log = ("disk0s1 stable checkpoint indices: desc 2 data 4\nBSD root: disk1s1, major 1\n"
               f"disk1s1 vol-uuid: {root.VOLUME_UUID} block size: 4096\nbest xid {root.XID} @ 3\n"
               f"disk1s1 mount-complete volume {root.VOLUME}\nimporting root hash\n"
               "failed to find named root snapshot: No such file or directory (2)")
        report = dict(system_profile="system-root", disk_sha256=root.RAW_SHA, root_device="disk1s1",
                      mount_errno=0, panic="rootvp not authenticated after mounting")
        checks = guest_init.disk_root_evidence(log, report)
        for key in ("apfs_container", "system_volume", "root_selected", "apfs_root_mount"):
            self.assertTrue(checks[key])
        self.assertFalse(checks["root_ready"])
        trace = root.auth_trace(log, report)
        self.assertTrue(trace["snapshot_not_found"] and trace["authentication_rejected"])
        self.assertFalse(trace["blob_missing"])
        self.assertFalse(guest_init.disk_root_evidence(log.replace("disk0s1", "disk0"), report)["apfs_container"])
        self.assertFalse(guest_init.disk_root_evidence(log.replace(root.VOLUME_UUID, ""), report)["system_volume"])
        self.assertFalse(guest_init.disk_root_evidence(log.replace(root.VOLUME, "Stallion"), report)["apfs_root_mount"])
        names = {xnu_virt.output_name(xnu_virt.DISK_ROOT, "checkpoint", system=mode)
                 for mode in (None, "system-media", "system-root", "system-uuid", "system-data")}
        self.assertEqual(len(names), 5)
