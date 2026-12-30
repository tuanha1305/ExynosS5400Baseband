"""Read-only original OS inputs for the iPad7,1 21H461 QEMU diagnostic."""
import hashlib
from pathlib import Path
import struct
import tempfile
import uuid

if __package__:
    from . import apfs_snapshot
else:
    import apfs_snapshot

OS = "044-76040-038.dmg"
RAW_BYTES = 6077580800
RAW_SHA = "e5634d04a8ac35f024845f583394e0a35deb26a04cb0c00286a8674e25a9a4f2"
# SHA-384 of OS and SystemVolume in both j120ap restore identities.
OS_DIGEST = "d41b9ea8cbe5220f77ff0cfa24d3267aba9ee74a4487551d8c7f1dcc753fcc750e085aedac6fb0f71d875a97f87eb73f"
ROOT_DIGEST = "dae58a3cf623866c291e7618bd2df7005fdcd44f2fb5463c7e38ea6c3dc7002dd609c56c81ed9dfb9ac30b18ddc627c2"
VOLUME = "DawnUpdate21H461.J120J121J207J208OS"
VOLUME_UUID = "04769D26-2CA0-4825-B443-E2E5F88300F2"
# Only valid for RAW_SHA. XNU selected the checkpoint at transaction 418.
VOLUME_OFFSET = 0x3e1c400
XID = 418


def volume_info(block):
    """Read apfs_superblock_t from the pinned GPT disk, never another build."""
    if len(block) != 4096 or block[32:36] != b"APSB":
        raise ValueError("expected a 4 KiB APFS volume superblock")
    xid, = struct.unpack_from("<Q", block, 16)
    incompatible, = struct.unpack_from("<Q", block, 0x38)
    snapshots, = struct.unpack_from("<Q", block, 0xd8)
    identity = str(uuid.UUID(bytes=bytes(block[0xf0:0x100]))).upper()
    name = block[0x2c0:0x3c0].split(b"\0", 1)[0].decode()
    if (xid, identity, name) != (XID, VOLUME_UUID, VOLUME):
        raise ValueError("unexpected 21H461 APFS volume or transaction")
    return dict(name=name, uuid=identity, xid=xid, snapshots=snapshots, sealed=bool(incompatible & 0x20))


def check_boot_root(volume):
    """Reject the known restore layout early. Only XNU can authenticate a root."""
    if volume["snapshots"] == 0 and not volume["sealed"]:
        raise ValueError("21H461 restore volume is unsealed and has no snapshots. "
                         "XNU rejects this root with EAUTH (80). Use --system-data DIR for read-only "
                         "inspection from md0 or add --diagnose to trace the root failure.")


def auth_trace(log, report):
    """Separate the guest's lookup diagnostics from its authentication decision."""
    return {
        "import_attempted": "importing root hash" in log,
        "blob_missing": "could not retrieve system-volume-auth-blob" in log,
        "snapshot_not_found": "failed to find named root snapshot: No such file or directory (2)" in log,
        "snapshot_needs_auth": "failed to find named root snapshot: Need authenticator (81)" in log,
        "authentication_required": "Root Volume, root hash authentication is required" in log,
        "authentication_rejected": "rootvp not authenticated after mounting" in report.get("panic", ""),
    }


def payload(folder):
    """Only the pinned IM4P is accepted. No IM4M is supplied by this member."""
    with (folder / (OS + ".root_hash")).open("rb") as stream:
        data = stream.read(230)
    header = bytes.fromhex("3081e21604494d34501604697379731601300481d0")  # IM4P, isys, 0, 208 octets
    if len(data) != 229 or not data.startswith(header) or hashlib.sha384(data).hexdigest() != ROOT_DIGEST:
        raise ValueError("unexpected 21H461 SystemVolume member")
    return data[len(header):]


def digest(stream, algorithm):
    h = hashlib.new(algorithm)
    while chunk := stream.read(4 << 20):
        h.update(chunk)
    return h.hexdigest()


def inspect_disk(folder):
    disk = (folder / "OS.raw").resolve()
    if not disk.is_file() or disk.stat().st_size != RAW_BYTES:
        raise ValueError("expected the raw 21H461 GPT disk")
    with disk.open("rb") as stream:
        sector = hashlib.sha256(stream.read(512)).hexdigest()
        stream.seek(0)
        if digest(stream, "sha256") != RAW_SHA:
            raise ValueError("21H461 raw disk checksum mismatch")
        stream.seek(VOLUME_OFFSET)
        volume = volume_info(stream.read(4096))
    return disk, sector, volume


def inspect_installed(path, snapshot=None):
    """Select existing sealed metadata. The guest alone can accept a boot root."""
    disk = path.resolve()
    if not disk.is_file() or "," in str(disk):
        raise ValueError("expected a regular installed disk image without commas in its path")
    with disk.open("rb") as stream:
        volume = apfs_snapshot.inspect(stream, disk.stat().st_size)
        names = volume["sealed_snapshots"]
        if not names:
            raise ValueError("System volume contains no sealed snapshot. An installed snapshot is required.")
        if snapshot is None and len(names) == 1:
            snapshot = next(iter(names))
        if not snapshot or snapshot not in names:
            raise ValueError("select one existing sealed snapshot with --snapshot NAME")
        volume["selected_snapshot"] = snapshot
        volume["snapshot_xid"] = names[snapshot]
        stream.seek(0)
        sector = hashlib.sha256(stream.read(512)).hexdigest()
        stream.seek(0)
        disk_sha = digest(stream, "sha256")
    return disk, sector, volume, disk_sha


def prepare(folder, *, source=None):
    """Expand the verified UDIF with the existing pinned UniXNU Linux tools."""
    payload(folder)
    dest = folder / "OS.raw"
    if not dest.exists():
        from unixnu.udif import Image

        source = source or folder / OS
        with source.open("rb") as stream:
            if digest(stream, "sha384") != OS_DIGEST:
                raise ValueError("21H461 OS member checksum mismatch")
        image = Image(source)
        if image.size != RAW_BYTES:
            raise ValueError("unexpected expanded OS size")
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            with (Path(tmp) / "OS.raw").open("xb") as out:
                for block in image.blocks():
                    out.write(block)
            disk, sector, volume = inspect_disk(Path(tmp))
            disk.rename(dest)
            return dest.resolve(), sector, volume
    return inspect_disk(folder)


def prepare_from_profile(folder, profile):
    """Keep the compressed OS member in an anonymous Linux file during expansion."""
    import os
    import shutil
    import tomllib
    import zipfile
    from unixnu.ipsw import RangeFile

    payload(folder)
    if (folder / "OS.raw").exists():
        return inspect_disk(folder)
    with profile.open("rb") as stream:
        spec = tomllib.load(stream)["ipsw"]
    if spec["build"] != "21H461" or spec["device_class"] != "j120ap":
        raise ValueError("expected the pinned j120ap restore profile")
    with os.fdopen(os.memfd_create("stallion-udif"), "wb") as staging:
        with RangeFile(spec["url"]) as remote, zipfile.ZipFile(remote) as archive:
            member = archive.getinfo(OS)
            if member.file_size != 5157406069 or member.compress_type != zipfile.ZIP_STORED:
                raise ValueError("unexpected 21H461 OS archive entry")
            with archive.open(member) as src, remote.prefetch(remote.tell(), member.compress_size, workers=12):
                shutil.copyfileobj(src, staging, length=8 << 20)
        staging.flush()
        return prepare(folder, source=Path(f"/proc/self/fd/{staging.fileno()}"))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ram-source", type=Path, metavar="PROFILE",
                        help="Linux only, stage the OS member in RAM from the pinned IPSW profile")
    opts = parser.parse_args()
    disk, _, info = prepare_from_profile(opts.folder, opts.ram_source) if opts.ram_source else prepare(opts.folder)
    print(info)
    print(f"Verified {disk} and the 21H461 SystemVolume member")
