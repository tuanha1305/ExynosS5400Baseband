"""Prepare the Pixel 10a diagnostic ADT and ARM64 XNU boot_args for an owned window."""
from dataclasses import dataclass
import json
import struct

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
    if (a | t | image | top) % PAGE or not p <= a < t < image < top < p + n:
        raise ValueError("invalid handoff placement")


def prepare(layout):
    """Caller must own the full range after any runtime reservations."""
    validate(layout, json.loads(stallion.MEMORY.read_text()))
    p, size, v = layout.physical, layout.size, layout.virtual
    base = adt.parse(stallion.build())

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
            b"dram-base": struct.pack("<Q", p),
            b"dram-size": struct.pack("<Q", size),
            b"darwinboot-memory-size": struct.pack("<Q", size),
        }, [regions])
        return adt.encode(base.props, [chosen, *(encode(c) for c in base.children.values())])

    tree = render(len(render(0)))
    if layout.tree + len(tree) > layout.image:
        raise ValueError("device tree overlaps image")
    args = bytearray(ARGS_SIZE)
    struct.pack_into("<HH4xQQQQ", args, 0, 2, 2, v, p, size, layout.top)
    struct.pack_into("<QI", args, 96, v + (layout.tree - p), len(tree))
    struct.pack_into("<Q", args, ARGS_SIZE - 8, size)
    return bytes(args), tree
