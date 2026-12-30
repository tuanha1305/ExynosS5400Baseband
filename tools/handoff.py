"""Prepare the Pixel 10a diagnostic ADT and ARM64 XNU boot_args for an owned window."""
from dataclasses import dataclass
import json
import secrets
import struct
import uuid
import zlib

if __package__:
    from . import adt, stallion
else:
    import adt
    import stallion

BLOCK = 2 << 20
PAGE = 4096
ARGS_SIZE = 0x480  # checked against the pinned ARM64 header by the guest build


@dataclass(frozen=True)
class Layout:
    physical: int
    size: int
    virtual: int
    args: int
    tree: int
    image: int
    top: int


# Only QEMU grants this window. The stock DT alone cannot establish ownership.
VIRT = Layout(0x80000000, 0x10000000, 0xffffff8000000000,
              0x80010000, 0x80020000, 0x80200000, 0x80400000)

# XNU start.s maps from the block containing the Mach header. Keep the
# metadata above all segments, including LINKEDIT and zero-filled data.
NATIVE = Layout(0x80000000, 0x10000000, 0xfffffff007000000,
                0x81400000, 0x81410000, 0x80004000, 0x81600000)

# The 21H461 prelinked extensions occupy virtual addresses below __TEXT.
PRELINK = Layout(0x80000000, 0x10000000, 0xfffffff004000000,
                 0x84800000, 0x84810000, 0x83004000, 0x84a00000)
TRUST_ADDR = 0x84900000
TRUST_SIZE = 61356
RAMDISK_ADDR = 0x84910000
RAMDISK_SIZE = 7 * PAGE
# Three offsets instead of two, plus one test module with one entry.
GUEST_TRUST_SIZE = TRUST_SIZE + 4 + 48


def validate(layout, profile):
    p, n, v = layout.physical, layout.size, layout.virtual
    bank, length = (int(x, 16) for x in profile["bank"])
    if (n < 256 << 20 or (p | n | v) % BLOCK or not bank <= p < p + n <= bank + length
            or v < 0xffff000000000000 or v + n > 1 << 64):
        raise ValueError("invalid contiguous DRAM window or virtual alias")
    for name, pair in profile["fixed"].items():
        start, size = (int(x, 16) for x in pair)
        if start < p + n and p < start + size:
            raise ValueError(f"window overlaps reserved {name}")
    a, t, image, top = layout.args, layout.tree, layout.image, layout.top
    if layout in (NATIVE, PRELINK):
        ordered = p <= image < a < t < top < p + n
    else:
        ordered = p <= a < t < image < top < p + n
    if (a | t | image | top) % PAGE or not ordered:
        raise ValueError("invalid handoff placement")


def volatile_nvram():
    """Empty CHRP v1 bank for the diagnostic guest. No persistent storage."""
    bank = bytearray(8192)
    for offset, end, tag, name in ((0, 32, 0x70, b"nvram"),
                                   (32, 2096, 0x70, b"common"),
                                   (2096, len(bank), 0x7f, b"free")):
        struct.pack_into("<BBH12s", bank, offset, tag, 0, (end - offset) // 16, name)
        total = sum(bank[offset:offset + 16])
        bank[offset + 1] = 1 + (total - 1) % 255
    # CHRP v1 covers the generation field through the end of the bank.
    struct.pack_into("<I", bank, 16, zlib.adler32(bank[20:]))
    return bytes(bank)


def prepare(layout, *, guest=False, ramdisk=False, storage=False, boot_data=False, disk_root=False,
            system_blob=None, root_uuid=None, system_data=False, snapshot=None):
    """Caller must own the full range after any runtime reservations."""
    validate(layout, json.loads(stallion.MEMORY.read_text()))
    p, size, v = layout.physical, layout.size, layout.virtual
    if system_data and not boot_data:
        raise ValueError("system data requires the boot mount")
    if boot_data and not storage:
        raise ValueError("boot data requires VirtIO storage")
    if disk_root and (not storage or ramdisk or boot_data or layout != PRELINK or not guest):
        raise ValueError("disk root requires only the prelinked QEMU storage guest")
    if snapshot is not None and (not root_uuid or system_blob is None or not snapshot
                                 or "\0" in snapshot or len(snapshot.encode()) > 255):
        raise ValueError("expected a named system snapshot with UUID and SystemVolume payload")
    if root_uuid is not None and not disk_root:
        raise ValueError("root UUID requires a disk root")
    if system_blob is not None and (not disk_root or len(system_blob) != 208):
        raise ValueError("SystemVolume payload requires a disk root and 208 bytes")
    if storage and not (ramdisk or disk_root):
        raise ValueError("VirtIO storage requires the md0 test root")
    if ramdisk and (layout != PRELINK or not guest):
        raise ValueError("RAMDisk requires the prelinked QEMU guest")
    base = adt.parse(stallion.build())
    chosen_props = {}
    if guest:
        if layout not in (VIRT, NATIVE, PRELINK):
            raise ValueError("synthetic loader properties are limited to QEMU")
        bank = volatile_nvram()
        chosen_props = {
            b"nvram-bank-size": struct.pack("<I", len(bank)),
            b"nvram-bank-count": struct.pack("<I", 1),
            b"nvram-current-bank": struct.pack("<I", 0),
            b"nvram-proxy-data": bank,
            b"loader-dtbo-id": struct.pack("<I", 0x61306),
            b"loader-dtbo-rev": struct.pack("<I", 0x10000),
        }

        if layout in (NATIVE, PRELINK):
            chosen_props[b"random-seed"] = secrets.token_bytes(64)

        if layout == PRELINK:
            # The guest has one vCPU. Other Stallion MPIDRs describe physical hardware.
            cpus = base.children[b"cpus"]
            cpus.children = {b"cpu0": cpus.children[b"cpu0"]}
            base.props[b"model"] = b"stallion-qemu\0"
            chosen_props[b"amfi-only-platform-code"] = struct.pack("<I", 1)
            chosen_props[b"crypto-hash-method"] = b"sha2-384\0"

        if storage:
            chosen_props[b"osenvironment"] = b"main\0" if disk_root else b"ramdisk\0"

        if root_uuid is not None:
            volume = str(uuid.UUID(root_uuid)).upper()
            chosen_props[b"root-matching"] = (
                "<dict><key>IOProviderClass</key><string>IOMedia</string>"
                "<key>IOPropertyMatch</key><dict><key>UUID</key>"
                f"<string>{volume}</string></dict></dict>\0").encode("ascii")

        if system_blob is not None:
            chosen_props[b"system-volume-auth-blob"] = system_blob
        if snapshot is not None:
            chosen_props[b"root-snapshot-name"] = snapshot.encode() + b"\0"

    def encode(entry):
        return adt.encode(entry.props, [encode(child) for child in entry.children.values()])

    def render(length):
        regions = {
            b"name": b"memory-map\0",
            b"BootArgs": struct.pack("<QQ", layout.args, ARGS_SIZE),
            b"DeviceTree": struct.pack("<QQ", layout.tree, length),
        }
        if layout == PRELINK:
            if not guest:
                raise ValueError("prelink metadata requires QEMU")
            trust_size = GUEST_TRUST_SIZE if ramdisk else TRUST_SIZE
            regions[b"TrustCache"] = struct.pack("<QQ", TRUST_ADDR, trust_size)
        if ramdisk:
            if not (TRUST_ADDR + GUEST_TRUST_SIZE <= RAMDISK_ADDR
                    and RAMDISK_ADDR + RAMDISK_SIZE <= layout.top):
                raise ValueError("RAMDisk outside guest handoff")
            regions[b"RAMDisk"] = struct.pack("<QQ", RAMDISK_ADDR, RAMDISK_SIZE)
        children = [adt.encode(regions)]
        if layout == PRELINK:
            children.append(adt.encode({b"name": b"manifest-properties\0"}))
        chosen = adt.encode({
            b"name": b"chosen\0",
            **chosen_props,
            b"dram-base": struct.pack("<Q", p),
            b"dram-size": struct.pack("<Q", size),
            b"darwinboot-memory-size": struct.pack("<Q", size),
        }, children)
        nodes = [chosen, *(encode(c) for c in base.children.values())]
        if guest:
            nodes.extend([adt.encode({b"name": b"defaults\0", b"sleep-disabled": struct.pack("<I", 1)}),
                          adt.encode({b"name": b"options\0"})])
        if layout == PRELINK:
            # QEMU virt GICv3, separate from the physical Stallion description.
            gic = adt.encode({b"name": b"intc\0", b"compatible": b"arm,gic-v3\0",
                              b"reg": struct.pack("<4Q", 0, 0x10000, 0xa0000, 0xf60000)})
            bus = {b"name": b"qemu-io\0", b"ranges": struct.pack("<3Q", 0, 0x8000000, 0x4000000)}
            devices = [gic]
            if storage:
                cells = {key: struct.pack("<I", 2) for key in (b"#address-cells", b"#size-cells")}
                base.props.update(cells)
                bus.update(cells)
                # QEMU virtio-mmio-bus.0 at 0x0a000000, relative to qemu-io.
                devices.append(adt.encode({b"name": b"virtio-mmio-0\0", b"compatible": b"virtio,mmio\0",
                                           b"reg": struct.pack("<2Q", 0x2000000, 0x200), b"dma-coherent": b""}))
            nodes.append(adt.encode(bus, devices))
            nodes.append(adt.encode({b"name": b"product\0", b"product-name": b"QEMU virt\0",
                                     b"model": b"linux,dummy-virt\0"}))
        return adt.encode(base.props, nodes)

    tree = render(len(render(0)))
    limit = layout.top if layout == NATIVE else layout.image
    if layout == PRELINK:
        if TRUST_ADDR + TRUST_SIZE > layout.top:
            raise ValueError("trust cache outside guest handoff")
        limit = TRUST_ADDR
    if layout.tree + len(tree) > limit:
        raise ValueError("device tree overlaps image")
    args = bytearray(ARGS_SIZE)
    struct.pack_into("<HH4xQQQQ", args, 0, 2, 2, v, p, size, layout.top)
    struct.pack_into("<QI", args, 96, v + (layout.tree - p), len(tree))
    struct.pack_into("<Q", args, ARGS_SIZE - 8, size)
    if layout in (NATIVE, PRELINK):
        command = b"-v cpus=1 kt_fixed_zones=120"
        if ramdisk:
            command += b" rd=md0"
        if disk_root and root_uuid is None:
            command += b" rd=disk1s1"
        if boot_data:
            command += b" stallion-data=2" if system_data else b" stallion-data=1"
        args[108:108 + len(command)] = command
    return bytes(args), tree
