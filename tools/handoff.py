"""Prepare the Pixel 10a diagnostic ADT and ARM64 XNU boot_args for an owned window."""
from dataclasses import dataclass
import json
import secrets
import struct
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
    if layout == NATIVE:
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


def prepare(layout, *, guest=False):
    """Caller must own the full range after any runtime reservations."""
    validate(layout, json.loads(stallion.MEMORY.read_text()))
    p, size, v = layout.physical, layout.size, layout.virtual
    base = adt.parse(stallion.build())
    chosen_props = {}
    if guest:
        if layout not in (VIRT, NATIVE):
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

        if layout == NATIVE:
            chosen_props[b"random-seed"] = secrets.token_bytes(64)

    def encode(entry):
        return adt.encode(entry.props, [encode(child) for child in entry.children.values()])

    def render(length):
        regions = adt.encode({
            b"name": b"memory-map\0",
            b"BootArgs": struct.pack("<QQ", layout.args, ARGS_SIZE),
            b"DeviceTree": struct.pack("<QQ", layout.tree, length),
        })
        chosen = adt.encode({
            b"name": b"chosen\0",
            **chosen_props,
            b"dram-base": struct.pack("<Q", p),
            b"dram-size": struct.pack("<Q", size),
            b"darwinboot-memory-size": struct.pack("<Q", size),
        }, [regions])
        nodes = [chosen, *(encode(c) for c in base.children.values())]
        if guest:
            nodes.extend([adt.encode({b"name": b"defaults\0", b"sleep-disabled": struct.pack("<I", 1)}),
                          adt.encode({b"name": b"options\0"})])
        return adt.encode(base.props, nodes)

    tree = render(len(render(0)))
    if layout.tree + len(tree) > (layout.top if layout == NATIVE else layout.image):
        raise ValueError("device tree overlaps image")
    args = bytearray(ARGS_SIZE)
    struct.pack_into("<HH4xQQQQ", args, 0, 2, 2, v, p, size, layout.top)
    struct.pack_into("<QI", args, 96, v + (layout.tree - p), len(tree))
    struct.pack_into("<Q", args, ARGS_SIZE - 8, size)
    if layout == NATIVE:
        command = b"-v cpus=1 kt_fixed_zones=120"
        args[108:108 + len(command)] = command
    return bytes(args), tree
