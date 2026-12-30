import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from tools import adt, guest_init, handoff, xnu_virt


def dirent(name):
    size = (22 + len(name) + 7) & ~7
    return struct.pack("<QQHHB", 1, 0, size, len(name), 4) + name.ljust(size - 21, b"\0")


class StorageTest(unittest.TestCase):
    def test_qemu_bus(self):
        with self.assertRaisesRegex(ValueError, "md0"):
            handoff.prepare(handoff.PRELINK, guest=True, storage=True)
        for enabled in (True, False):
            _, tree = handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True, storage=enabled)
            root = adt.parse(tree)
            self.assertEqual(root.children[b"arm-io"].props[b"ranges"], adt.RANGES)
            bus = root.children[b"qemu-io"]
            self.assertEqual(b"virtio-mmio-0" in bus.children, enabled)
            if enabled:
                dev = bus.children[b"virtio-mmio-0"]
                self.assertEqual(dev.props[b"compatible"], b"virtio,mmio\0")
                self.assertEqual(struct.unpack("<QQ", dev.props[b"reg"]), (0x2000000, 512))
                self.assertEqual(dev.props[b"dma-coherent"], b"")
                for node in (root, bus):
                    for prop in (b"#address-cells", b"#size-cells"):
                        self.assertEqual(node.props[prop], struct.pack("<I", 2))

    def test_boot_data_is_explicit(self):
        with self.assertRaisesRegex(ValueError, "VirtIO"):
            handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True, boot_data=True)
        for boot in (True, False):
            args, tree = handoff.prepare(handoff.PRELINK, guest=True, ramdisk=True, storage=True, boot_data=boot)
            command = args[108:].split(b"\0", 1)[0].split()
            self.assertEqual(b"stallion-data=1" in command, boot)
            self.assertIn(b"rd=md0", command)
            props = adt.parse(tree).children[b"chosen"].props
            self.assertEqual(props[b"amfi-only-platform-code"], struct.pack("<I", 1))
        for steps, before in ((xnu_virt.APFS_STEPS, True), (xnu_virt.DIRECT_STEPS, False)):
            self.assertEqual(steps.index("mount return") < steps.index("_exec_mach_imgact"), before)
            self.assertLess(steps.index("_mount"), steps.index("mount return"))
            self.assertLess(steps.index("mount return"), steps.index("_statfs64"))

    def test_boot_volume_requires_protected_mount(self):
        log = "Stallion QEMU data mount errno 0\ndisk1s1 mount-complete volume Stallion"
        def recorded(flags, text=log):
            return guest_init.disk_evidence(text, {"volume": {"flags": flags}}, True, boot_data=True)["boot_data"]

        self.assertTrue(recorded(0x1d))
        for flag in (1, 4, 8, 16):
            self.assertFalse(recorded(0x1d ^ flag))
        for line in log.splitlines():
            self.assertFalse(recorded(0x1d, line))

    def test_apfs_file_evidence(self):
        data = bytes(range(256)) * 32 + b"!"
        args = dict(reference=data, actual=data, count=8193, eof=0, close=0, names=[".", "..", "stallion.bin"])
        result = guest_init.file_evidence(**args)
        self.assertTrue(result["verified"])
        self.assertEqual(result["actual_sha256"], hashlib.sha256(data).hexdigest())
        for change in (dict(actual=data[:-1]), dict(actual=data + b"!"), dict(actual=data[:-1] + b"?"),
                       dict(count=8192), dict(eof=1), dict(close=1), dict(names=[".", ".."]),
                       dict(names=["stallion.bin"] * 2)):
            with self.subTest(field=next(iter(change))):
                self.assertFalse(guest_init.file_evidence(**(args | change))["verified"])
        for reference in (data[:-1], data + b"!"):
            with self.assertRaisesRegex(ValueError, "reference length"):
                guest_init.file_evidence(**(args | dict(reference=reference)))

    def test_disk_root_handoff(self):
        opts = dict(guest=True, storage=True, disk_root=True)
        args, tree = handoff.prepare(handoff.PRELINK, **opts)
        command = args[108:].split(b"\0", 1)[0].split()
        self.assertIn(b"rd=disk1s1", command)
        self.assertNotIn(b"rd=md0", command)
        self.assertNotIn(b"stallion-data=1", command)
        chosen = adt.parse(tree).children[b"chosen"]
        self.assertEqual(chosen.props[b"osenvironment"], b"main\0")
        regions = chosen.children[b"memory-map"].props
        self.assertNotIn(b"RAMDisk", regions)
        self.assertEqual(struct.unpack("<QQ", regions[b"TrustCache"]), (handoff.TRUST_ADDR, handoff.TRUST_SIZE))
        for conflict in (dict(guest=False), dict(storage=False), dict(ramdisk=True), dict(boot_data=True)):
            with self.assertRaisesRegex(ValueError, "disk root"):
                handoff.prepare(handoff.PRELINK, **(opts | conflict))

    def test_disk_root_mount_is_not_boot(self):
        log = "BSD root: disk1s1, major 1, minor 2\ndisk1s1 mount-complete volume Stallion"
        report = dict(root_device="disk1s1", mount_errno=0, panic="rootvp not authenticated after mounting")
        checks = xnu_virt.prelink_state(log, {}, report, disk_root=True)
        self.assertTrue(checks["apfs_root_mount"])
        self.assertFalse(checks["root_ready"])
        for key in ("devfs", "waiting_for_media", "md0_root", "pid_one"):
            self.assertNotIn(key, checks)
        report.pop("panic")
        self.assertFalse(guest_init.disk_root_evidence(log, report)["root_ready"])
        report["root_vnode"] = "0x1234"
        self.assertFalse(guest_init.disk_root_evidence(log, report)["root_ready"])
        report["rootauth_errno"] = 80
        self.assertFalse(guest_init.disk_root_evidence(log, report)["root_ready"])
        report["rootauth_errno"] = 0
        self.assertTrue(guest_init.disk_root_evidence(log, report)["root_ready"])
        for change in (dict(mount_errno=1), dict(root_device="md0"), dict(root_vnode="0x0")):
            self.assertFalse(guest_init.disk_root_evidence(log, report | change)["root_ready"])
        self.assertFalse(guest_init.disk_root_evidence(log.splitlines()[0], report)["root_ready"])

    def test_fixture_geometry(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data.img"
            sector = bytearray(512)
            struct.pack_into("<4sIQ", sector, 32, b"NXSB", 4096, 32768)
            path.write_bytes(sector)
            with self.assertRaisesRegex(ValueError, "128 MiB"):
                guest_init.inspect_disk(path)
            with path.open("r+b") as f:
                f.truncate(128 << 20)
            self.assertEqual(guest_init.inspect_disk(path), hashlib.sha256(sector).hexdigest())
            with path.open("r+b") as f:
                f.seek(32)
                f.write(b"bad!")
            with self.assertRaisesRegex(ValueError, "geometry"):
                guest_init.inspect_disk(path)

    def test_directory_records(self):
        row = dirent(b"disk1s1")
        self.assertEqual(guest_init.entries(dirent(b"disk0") + row), ["disk0", "disk1s1"])
        for bad in (row[:2], row[:-1], bytes(24), row[:18] + b"\xff\xff" + row[20:],
                    row[:28] + b"!" + row[29:]):
            with self.assertRaises(ValueError):
                guest_init.entries(bad)

    def test_discovery_and_mount_are_distinct(self):
        log = "nx_mount: disk0 stable checkpoint indices: desc 0 data 0"
        state = dict(_native_virtio_ready=1, _native_virtio_sectors=262144,
                     _native_virtio_read_requests=30, _native_virtio_read_failures=0,
                     _native_virtio_mmio_physical=0xa000000, class_layout=True, sector_sha256="abc")
        report = dict(storage=state, devices=["disk0", "disk1", "disk1s1"], sector_sha256="abc")
        self.assertTrue(all(guest_init.disk_evidence(log, report, False).values()))
        self.assertFalse(all(guest_init.disk_evidence(log, report, True).values()))
        for key in state:
            partial = state.copy()
            del partial[key]
            self.assertFalse(all(guest_init.disk_evidence(log, dict(report, storage=partial), False).values()))
        for bad in ("", log + " Container corruption detected"):
            self.assertFalse(all(guest_init.disk_evidence(bad, report, False).values()))
        page = bytearray(4096)
        struct.pack_into("<I4xQ", page, 0, 4096, 32768)
        struct.pack_into("<I4x16s1024s1024s", page, 64, 1, b"apfs", b"/dev/stallion", b"/dev/disk1s1")
        data = dirent(b".") + dirent(b"..")
        page[3072:3072 + len(data)] = data
        report.update(mount_errno=0, volume=guest_init.volume(page, len(data)))
        self.assertTrue(all(guest_init.disk_evidence(log, report, True).values()))
        for key in report["volume"]:
            partial = report["volume"].copy()
            del partial[key]
            self.assertFalse(all(guest_init.disk_evidence(log, dict(report, volume=partial), True).values()))
        report["mount_errno"] = 1
        self.assertFalse(all(guest_init.disk_evidence(log, report, True).values()))
        self.assertNotEqual(xnu_virt.output_name(xnu_virt.DISK_STEPS, "checkpoint"),
                            xnu_virt.output_name(xnu_virt.APFS_STEPS, "checkpoint"))
