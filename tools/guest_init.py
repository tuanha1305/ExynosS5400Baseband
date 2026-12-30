"""An isolated QEMU root with a single pinned, locally built ARM64 test process."""
import hashlib
import plistlib
import re
import struct
import uuid
from xml.parsers.expat import ExpatError

if __package__:
    from . import handoff, prelink_inputs, system_root
else:
    import handoff
    import prelink_inputs
    import system_root

# ld64-956.6 -no_uuid -adhoc_codesign from unixnu/linux/guest-init.sh.
INIT_SHA = "8be453b629c5eeb33667edf2623de7f1d290b6a36a6b8a106cbd288da62e6ab7"
CDHASH = bytes.fromhex("2b25742f0c6263db5d266ead65a0289f63b38a6a")
USER = {"_start": 0x100003f94, "_done": 0x100003fec, "_failed": 0x100003ff0}
APFS_SHA = "9b6e51ef7ac823f23e1ec50eb40448b0763c23935cdf68598c3b683eaf392738"
APFS_CDHASH = bytes.fromhex("cfeea0a923263d2f9c9ea81cbb5c7d71fc9f5d3b")
APFS_USER = {"_start": 0x100003e5c, "_discovered": 0x100003f08, "_done": 0x100003fc8, "_failed": 0x100003fcc}
VOLUME_SHA = "2a978e9308b8f6eb6fc9573821e9cd894d39d472c89bde305042cf24c8519db3"
VOLUME_CDHASH = bytes.fromhex("28b528a42ab2eb04b029aee84ff762c5ba213c62")
VOLUME_USER = {"_start": 0x100003ecc, "_discovered": 0x100003f78, "_done": 0x100003fd8, "_failed": 0x100003fdc}
FILE_SHA = "733cf4dff11819d414279e8c105243b3a5b0b4e27d7fbd2ff352a2aa2c952fa8"
FILE_CDHASH = bytes.fromhex("6c066ded19d0e4bca3d833c19ada3e90a19304ff")
FILE_USER = {"_start": 0x100003e44, "_discovered": 0x100003ef0, "_done": 0x100003fbc, "_failed": 0x100003fc0}
SYSTEM_SHA = "5ad1b857090ae753e7b90dac57067d458ca26ebd10acef3cb389099a31998025"
SYSTEM_CDHASH = bytes.fromhex("2239d0698ea2eef3a41d5a0bc8f896152ba9c613")
SYSTEM_USER = {"_start": 0x100003e24, "_discovered": 0x100003ed0, "_done": 0x100003f9c, "_failed": 0x100003fa0}
FILE_SIZE = 2 * handoff.PAGE + 1
PROBE_SIZE = 32


def fixtures(trust, program, probe, storage=False, boot_data=False, file_test=False, system_data=False):
    """Keep both original modules intact. Only the VM gets a third test module."""
    if hashlib.sha256(trust).hexdigest() != prelink_inputs.TRUST_SHA:
        raise ValueError("wrong 21H461 trust bundle")
    if boot_data and not storage:
        raise ValueError("volume-init requires storage")
    if file_test and not boot_data:
        raise ValueError("file-init requires the APFS boot mount")
    if system_data and (not boot_data or file_test):
        raise ValueError("system-init requires a dedicated APFS boot mount")
    if system_data:
        expected, cdhash = SYSTEM_SHA, SYSTEM_CDHASH
    elif file_test:
        expected, cdhash = FILE_SHA, FILE_CDHASH
    elif boot_data:
        expected, cdhash = VOLUME_SHA, VOLUME_CDHASH
    elif storage:
        expected, cdhash = APFS_SHA, APFS_CDHASH
    else:
        expected, cdhash = INIT_SHA, CDHASH
    if hashlib.sha256(program).hexdigest() != expected:
        raise ValueError("expected the pinned guest-init build")
    if probe is None or len(probe) != PROBE_SIZE:
        raise ValueError("wrong readback length")

    # Version 2 module for this exact test binary, following UniXNU's native-user fixture.
    ident = uuid.uuid5(uuid.NAMESPACE_URL, "stallion-qemu:" + cdhash.hex())
    module = struct.pack("<I16sI20s4B", 2, ident.bytes, 1, cdhash, 2, 0, 0, 0)
    _, first, second = struct.unpack_from("<3I", trust)
    bundle = struct.pack("<4I", 3, first + 4, second + 4, len(trust) + 4) + trust[first:] + module
    if len(bundle) != handoff.GUEST_TRUST_SIZE:
        raise ValueError("unexpected guest trust layout")

    # UniXNU mockfs-test-file.patch. One header, five program pages and one probe page.
    image = bytearray(handoff.RAMDISK_SIZE)
    page = handoff.PAGE
    offset = len(image) - page
    if page + len(program) > offset:
        raise ValueError("guest-init overlaps probe")
    struct.pack_into("<8sII4Q", image, 0, b"N4KROOT", 1, 2, page, len(program), offset, len(probe))
    image[page:page + len(program)] = program
    image[offset:offset + len(probe)] = probe
    return bundle, image


def inspect_disk(path):
    if not path.is_file() or path.stat().st_size != 128 << 20:
        raise ValueError("expected a 128 MiB raw APFS fixture")
    with path.open("rb") as f:
        sector = f.read(512)
    if struct.unpack_from("<4sIQ", sector, 32) != (b"NXSB", 4096, 32768):
        raise ValueError("unexpected APFS geometry")
    return hashlib.sha256(sector).hexdigest()


def entries(page):
    """Parse bounded getdirentries64 records from Darwin 23 sys/dirent.h."""
    names = []
    pos = 0
    while pos < len(page):
        if pos + 22 > len(page):
            raise ValueError("truncated dirent64")
        size, length = struct.unpack_from("<HH", page, pos + 16)
        if size < 22 + length or pos + size > len(page) or page[pos + 21 + length]:
            raise ValueError("invalid dirent64")
        names.append(page[pos + 21:pos + 21 + length].decode())
        pos += size
    return names


def volume(page, count):
    # Darwin 23 sys/mount.h statfs64, followed by a separate directory buffer.
    def string(start, width):
        return page[start:start + width].split(b"\0", 1)[0].decode()

    if len(page) != 4096 or not 0 <= count <= 1024:
        raise ValueError("invalid directory byte count")
    names = entries(page[3072:3072 + count])
    return {"type": string(72, 16), "path": string(88, 1024), "source": string(1112, 1024),
            "readonly": bool(page[64] & 1), "flags": struct.unpack_from("<I", page, 64)[0],
            "block_size": struct.unpack_from("<I", page)[0],
            "blocks": struct.unpack_from("<Q", page, 8)[0], "entries": names}


def file_evidence(reference, actual, count, eof, close, names):
    """Compare the EL0 buffer with the independent source, never the md0 probe."""
    if len(reference) != FILE_SIZE:
        raise ValueError("wrong APFS reference length")
    return {
        "name": "stallion.bin",
        "bytes": count,
        "eof_read": eof,
        "close": close,
        "expected_sha256": hashlib.sha256(reference).hexdigest(),
        "actual_sha256": hashlib.sha256(actual).hexdigest(),
        "verified": (names.count("stallion.bin") == 1 and count == FILE_SIZE
                     and eof == 0 and close == 0 and actual == reference),
    }


def version_evidence(data, eof, close):
    """Parse the bounded SystemVersion.plist bytes read by the local PID 1."""
    if not 0 < len(data) <= FILE_SIZE:
        raise ValueError("invalid SystemVersion.plist length")
    try:
        info = plistlib.loads(data)
    except (plistlib.InvalidFileException, ValueError, ExpatError) as exc:
        raise ValueError("invalid SystemVersion.plist") from exc
    if not isinstance(info, dict):
        raise ValueError("expected SystemVersion.plist dictionary")
    version, build = info.get("ProductVersion"), info.get("ProductBuildVersion")
    if not isinstance(version, str) or not isinstance(build, str):
        raise ValueError("missing system version or build")
    return dict(version=version, build=build, bytes=len(data), eof_read=eof, close=close,
                sha256=hashlib.sha256(data).hexdigest(),
                verified=version == "17.7.11" and build == "21H461" and eof == 0 and close == 0)


def transport_evidence(log, report, *, original=False):
    sectors = system_root.RAW_BYTES // 512 if original else 262144
    container = "disk0s1" if original else "disk0"
    if report.get("system_profile") == "installed-root":
        sectors = report["system_volume"]["sectors"]
        container = report["system_volume"]["container"]
    state = report.get("storage", {})
    return {
        "storage_abi": state.get("class_layout") is True,
        "virtio": (state.get("_native_virtio_ready") == 1
                   and state.get("_native_virtio_mmio_physical") == 0x0a000000
                   and state.get("_native_virtio_sectors") == sectors
                   and state.get("_native_virtio_read_failures") == 0
                   and state.get("_native_virtio_read_requests", 0) > 1
                   and bool(report.get("sector_sha256"))
                   and state.get("sector_sha256") == report["sector_sha256"]),
        "apfs_container": (f"{container} stable checkpoint indices:" in log
                           and "Container corruption detected" not in log),
    }


def original_volume_matches(log, report, device):
    return (report.get("disk_sha256") == system_root.RAW_SHA
            and f"{device} vol-uuid: {system_root.VOLUME_UUID} " in log
            and f"best xid {system_root.XID} @" in log)


def disk_root_evidence(log, report):
    original = "system_profile" in report
    volume = system_root.VOLUME if original else "Stallion"
    checks = transport_evidence(log, report, original=original)
    device = report.get("root_device", "")
    installed = report.get("system_profile") == "installed-root"
    by_uuid = installed or report.get("system_profile") == "system-uuid"
    expected_uuid = system_root.VOLUME_UUID
    selected = bool(re.fullmatch(r"disk[0-9]+s[0-9]+", device)) if by_uuid else device == "disk1s1"
    if installed:
        info = report["system_volume"]
        volume, expected_uuid = info["name"], info["uuid"]
        checks["system_volume"] = (f"{device} vol-uuid: {expected_uuid} " in log
                                   and f"best xid {info['xid']} @" in log)
        tx = info["snapshot_xid"]
        checks["snapshot"] = (info["sealed_snapshots"].get(info["selected_snapshot"]) == tx
                              and re.search(rf"booting xid: {tx}\b", log) is not None
                              and "failed to find named root snapshot" not in log
                              and "failed to get root-snapshot-name" not in log)
    elif original:
        checks["system_volume"] = original_volume_matches(log, report, device)
    if by_uuid:
        selected = (selected and checks["system_volume"] and report.get("root_uuid") == expected_uuid
                    and any("Waiting on " in line and "IOPropertyMatch" in line and expected_uuid in line
                            for line in log.splitlines()))
    checks["root_selected"] = selected and f"BSD root: {device}," in log
    checks["apfs_root_mount"] = (checks["root_selected"] and report.get("mount_errno") == 0
                                 and f"{device} mount-complete volume {volume}" in log)
    checks["root_authenticated"] = report.get("rootauth_errno") == 0
    checks["root_ready"] = (checks["apfs_root_mount"] and checks["root_authenticated"] and checks.get("snapshot", True)
                            and not report.get("panic")
                            and int(report.get("root_vnode", "0"), 16) != 0)
    return checks


def disk_evidence(log, report, require_mount, *, boot_data=False):
    original = report.get("system_profile") == "system-data"
    checks = transport_evidence(log, report, original=original)
    devices = {"disk0", "disk1", "disk1s1"}
    blocks, label = 32768, "Stallion"
    if original:
        devices.add("disk0s1")
        blocks, label = 1483776, system_root.VOLUME
        checks["system_volume"] = original_volume_matches(log, report, "disk1s1")
        checks["system_version"] = report.get("system_version", {}).get("verified") is True
    checks["devfs"] = devices <= set(report.get("devices", []))
    if require_mount or boot_data:
        fs = report.get("volume", {})
        checks["apfs_mount"] = (report.get("mount_errno") == 0 and fs.get("type") == "apfs"
                                and fs.get("readonly") is True and fs.get("flags", 0) & 1 == 1
                                and fs.get("path") == "/dev/stallion"
                                and fs.get("source") == "/dev/disk1s1" and fs.get("block_size") == 4096
                                and fs.get("blocks") == blocks and {".", ".."} <= set(fs.get("entries", [])))
        if boot_data:
            # sys/mount.h: RDONLY | NOEXEC | NOSUID | NODEV
            checks["boot_data"] = (fs.get("flags", 0) & 0x1d == 0x1d
                                   and "Stallion QEMU data mount errno 0" in log
                                   and f"disk1s1 mount-complete volume {label}" in log)
    return checks


def evidence(log, report):
    user = report.get("user", {})
    return {
        "fixture_module": "loaded external trust cache module: 2" in log,
        "md0_root": ("Added memory device md0/rmd0" in log and "BSD root: md0," in log
                     and report.get("root_device") == "md0" and int(report.get("root_vnode", "0"), 16) != 0),
        "pid_one": ("load_init_program: attempting to load /sbin/launchd" in log and user.get("pid") == 1),
        "probe_read": (user.get("fd", -1) >= 0 and user.get("size") == PROBE_SIZE
                       and user.get("close") == 0 and bool(report.get("probe_sha256"))
                       and user.get("sha256") == report["probe_sha256"]),
    }
