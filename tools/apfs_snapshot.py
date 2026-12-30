"""Read-only APFS metadata for the QEMU boot probe. XNU authenticates the root.

Support 4 KiB, clean, single-container media with a contiguous checkpoint
area and small physical metadata trees. Reject unsupported layouts rather
than scanning for stale APSB records. See Apple's File System Reference.
"""
import struct
import uuid
import zlib

BLOCK = 4096
APFS_GUID = uuid.UUID("7c3457ef-0000-11aa-aa11-00306543ecac").bytes_le


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_at(stream, offset, size):
    stream.seek(offset)
    data = stream.read(size)
    require(len(data) == size, "truncated APFS image")
    return data


def container(stream, size):
    if read_at(stream, 32, 4) == b"NXSB":
        return 0, size, "disk0"
    header = bytearray(read_at(stream, 512, 512))
    require(header[:8] == b"EFI PART", "expected raw APFS or 512-byte GPT")
    length, checksum = struct.unpack_from("<II", header, 12)
    header[16:20] = bytes(4)
    require(92 <= length <= 512 and zlib.crc32(header[:length]) == checksum, "invalid GPT header")
    lba, count, stride, crc = struct.unpack_from("<QIII", header, 72)
    require(0 < count <= 4096 and stride == 128 and lba * 512 + count * stride <= size, "invalid GPT entries")
    table = read_at(stream, lba * 512, count * stride)
    require(zlib.crc32(table) == crc, "invalid GPT table checksum")
    matches = [i for i in range(count) if table[i * stride:i * stride + 16] == APFS_GUID]
    require(len(matches) == 1, "expected one APFS partition")
    index = matches[0]
    start, last = struct.unpack_from("<QQ", table, index * stride + 32)
    require(0 < start <= last < size // 512, "invalid APFS partition extent")
    return start * 512, (last - start + 1) * 512, f"disk0s{index + 1}"


def checksum_ok(block):
    # APFS Fletcher-64 metadata checksum, independent of volume authentication.
    a = b = 0
    for word in struct.unpack_from("<1022I", block, 8):
        a += word
        b += a
    mod = 0xffffffff
    low = mod - (a + b) % mod
    return block[:8] == struct.pack("<II", low, mod - (a + low) % mod)


def u64(block, offset):
    return struct.unpack_from("<Q", block, offset)[0]


def records(node, subtype, fixed):
    require(struct.unpack_from("<II", node, 24) == (0x40000002, subtype), "unexpected APFS tree")
    flags, level, count, offset, length = struct.unpack_from("<HHIHH", node, 32)
    require(level == 0 and flags == (7 if fixed else 3), "expected a single physical APFS leaf")
    stride = 4 if fixed else 8
    start, end = 56 + length, BLOCK - 40
    require(offset == 0 and count * stride <= length and start <= end, "invalid APFS table of contents")
    for i in range(count):
        pos = 56 + i * stride
        if fixed:
            key, val = struct.unpack_from("<HH", node, pos)
            klen = vlen = 16
        else:
            key, klen, val, vlen = struct.unpack_from("<4H", node, pos)
        require(klen >= 8 and start + key + klen <= end - val and vlen <= val, "invalid APFS record")
        yield node[start + key:start + key + klen], node[end - val:end - val + vlen]


def inspect(stream, size):
    require(BLOCK <= size <= 1 << 40 and size % 512 == 0, "invalid raw disk size")
    base, length, device = container(stream, size)
    blocks = length // BLOCK

    def read(number):
        require(number < blocks, "APFS block outside container")
        return read_at(stream, base + number * BLOCK, BLOCK)

    def checked(number):
        block = read(number)
        require(checksum_ok(block), "APFS metadata checksum mismatch")
        return block

    nx = checked(0)
    require(nx[32:36] == b"NXSB" and struct.unpack_from("<I", nx, 36)[0] == BLOCK,
            "expected a 4 KiB APFS container")
    blocks = u64(nx, 40)
    require(0 < blocks <= length // BLOCK, "invalid APFS block count")
    count, = struct.unpack_from("<I", nx, 104)
    base_desc = u64(nx, 112)
    require(0 < count <= 4096 and base_desc + count <= blocks, "unsupported APFS checkpoint area")
    xid = u64(nx, 16)
    # Limit this reader to clean images with a matching final checkpoint.
    latest = 0
    for number in range(base_desc, base_desc + count):
        candidate = read(number)
        if candidate[32:36] == b"NXSB" and candidate[72:88] == nx[72:88] and checksum_ok(candidate):
            latest = max(latest, u64(candidate, 16))
            if u64(candidate, 16) == xid:
                require(candidate[160:984] == nx[160:984], "APFS checkpoint map mismatch")
    require(latest == xid and xid > 0, "inconsistent APFS checkpoint")
    omap = checked(u64(nx, 160))
    require(struct.unpack_from("<I", omap, 24)[0] == 0x4000000b, "unexpected APFS object map")
    entries = {}
    for key, value in records(checked(u64(omap, 48)), 11, True):
        oid, tx = struct.unpack("<QQ", key)
        if tx <= xid and tx > entries.get(oid, (0,))[0]:
            entries[oid] = (tx, value)
    systems = []
    for oid in struct.unpack_from("<100Q", nx, 184):
        if not oid:
            continue
        require(oid in entries, "missing volume in APFS object map")
        tx, value = entries[oid]
        flags, size_on_disk, address = struct.unpack("<IIQ", value)
        require(not flags & 13 and size_on_disk == BLOCK, "unsupported APFS volume mapping")
        volume = checked(address)
        require(volume[32:36] == b"APSB" and (u64(volume, 8), u64(volume, 16)) == (oid, tx),
                "APFS volume identity mismatch")
        if struct.unpack_from("<H", volume, 0x3c4)[0] == 1:
            systems.append(volume)
    require(len(systems) == 1, "expected exactly one System-role volume")
    volume = systems[0]
    snapshots = u64(volume, 0xd8)
    names = {}
    if snapshots:
        require(struct.unpack_from("<I", volume, 0x7c)[0] == 0x40000002, "unsupported snapshot tree type")
        for key, val in records(checked(u64(volume, 0x98)), 16, False):
            if u64(key, 0) >> 60 != 1:
                continue
            require(len(val) >= 51, "truncated snapshot metadata")
            length, = struct.unpack_from("<H", val, 48)
            require(1 < length <= 256 and len(val) == 50 + length and val[-1] == 0 and 0 not in val[50:-1],
                    "invalid snapshot name")
            snap_xid = u64(key, 0) & ((1 << 60) - 1)
            name = val[50:-1].decode()
            require(0 < snap_xid <= xid and name not in names, "invalid or duplicate snapshot record")
            snap = checked(u64(val, 8))
            require(snap[32:36] == b"APSB" and snap[240:256] == volume[240:256], "snapshot UUID mismatch")
            sealed = bool(u64(snap, 56) & 0x20 and u64(snap, 0x400))
            names[name] = snap_xid if sealed else None
        require(len(names) == snapshots, "inconsistent APFS snapshot count")
    return dict(name=volume[704:960].split(b"\0", 1)[0].decode(), uuid=str(uuid.UUID(bytes=volume[240:256])).upper(),
                xid=xid, snapshots=snapshots, sealed=bool(u64(volume, 56) & 0x20),
                sealed_snapshots={name: tx for name, tx in names.items() if tx}, container=device, sectors=size // 512)
