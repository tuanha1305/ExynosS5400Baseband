"""Inspect one already supplied raw Stallion DTB offline. Never print device properties."""
import argparse
import ctypes
import json
from pathlib import Path
import struct

if __package__:
    from . import bootloader, inventory, phone_review, ram, stallion, uefi
else:
    import bootloader
    import inventory
    import phone_review
    import ram
    import stallion
    import uefi


MAX_DTB = 2 << 20
RESERVED = "/reserved-memory"


class AblMismatch(ValueError):
    """An ABL node disagrees with the pinned bootloader metadata."""


def interval(raw):
    if not raw or len(raw) != 12:
        raise ValueError("expected one 64/32-bit memory descriptor")
    start, size = struct.unpack(">QI", raw)
    if not size or start + size > 1 << 48:
        raise ValueError("invalid memory interval")
    return start, start + size


def reservations(tree):
    count = tree.lib.fdt_num_mem_rsv(tree.buf)
    if not 0 <= count <= 4096:
        raise ValueError("invalid reservation count")
    intervals = []
    for i in range(count):
        start, size = ctypes.c_uint64(), ctypes.c_uint64()
        if tree.lib.fdt_get_mem_rsv(tree.buf, i, ctypes.byref(start), ctypes.byref(size)):
            raise ValueError("unreadable reservation")
        if not size.value or start.value + size.value > 1 << 64:
            raise ValueError("invalid reservation extent")
        intervals.append((start.value, start.value + size.value))
    return intervals


def inspect_tree(tree, *, runtime_abl_end=None):
    expected_abl = bootloader.ABL
    if runtime_abl_end is not None:
        expected_abl = (bootloader.ABL[0], ram.checked_abl_end(runtime_abl_end))
    if (tree.prop("/", "model") != b"ZUMA PRO STALLION MP on ZUMA PRO\0" or
            tree.prop("/", "compatible") != b"google,ZUMA PRO STALLION\0google,ZUMA PRO\0"):
        raise ValueError("wrong MP board")
    uefi.check_tree(tree, uefi.display_profile())
    for path in ("/", RESERVED):
        if (tree.cell(path, "#address-cells"), tree.cell(path, "#size-cells")) != (2, 1):
            raise ValueError("unsupported address encoding")
    if tree.prop(RESERVED, "ranges") != b"":
        raise ValueError("translated reservations")
    roots = list(tree.children("/"))
    if len(roots) != len(set(roots)) or "/chosen" not in roots or RESERVED not in roots:
        raise ValueError("incomplete or duplicate root")
    banks = set()
    for node in roots:
        is_memory = tree.prop(node, "device_type", optional=True) == b"memory\0"
        if not (is_memory or node.startswith("/memory@")):
            continue
        raw = tree.prop(node, "reg")
        if (not is_memory or not raw or len(raw) % 12 or len(raw) > 12 * len(ram.BANKS) or
                tree.prop(node, "status", optional=True) not in (None, b"ok\0", b"okay\0")):
            raise ValueError("unexpected memory bank")
        for i, (lo, size) in enumerate(struct.iter_unpack(">QI", raw)):
            if ((i == 0 and node.lower() != f"/memory@{lo:x}") or
                    lo not in ram.BANKS or lo in banks or size != ram.BANK_BYTES):
                raise ValueError("unexpected memory bank")
            banks.add(lo)
    if not banks:
        raise ValueError("missing RAM description")

    profile = json.loads(stallion.MEMORY.read_text())
    fixed = {name: tuple(int(v, 16) for v in pair) for name, pair in profile["fixed"].items()}
    dynamic = {name: int(value, 16) for name, value in profile["dynamic_sizes"].items()}
    names, extra = set(), {}
    table = reservations(tree)
    spans = list(table)
    unknown = 0
    for path in tree.children(RESERVED):
        name = path.rsplit("/", 1)[-1]
        if name in names:
            raise ValueError("duplicate reserved memory")
        if name.split("@", 1)[0] == "abl" and name != f"abl@{bootloader.ABL[0]:x}":
            raise AblMismatch("unexpected ABL unit address")
        names.add(name)
        raw = tree.prop(path, "reg", optional=True)
        if raw is None:
            if name not in dynamic or tree.cell(path, "size") != dynamic[name]:
                raise ValueError("unexpected dynamic pool")
            continue
        lo, hi = interval(raw)
        spans.append((lo, hi))
        if name in fixed:
            if (lo, hi - lo) != fixed[name]:
                raise ValueError("fixed reservation changed")
        elif name in ram.EXTRA:
            if (tree.prop(path, "no-map", optional=True) != b"" or
                    tree.prop(path, "status", optional=True) not in (None, b"ok\0", b"okay\0") or
                    not any(base in banks and base <= lo < hi <= base + ram.BANK_BYTES for base in ram.BANKS) or
                    any(a < hi and lo < b for a, b in extra.values())):
                raise ValueError("invalid additional reservation")
            if name.startswith("abl@") and (lo, hi) != expected_abl:
                raise AblMismatch("ABL differs from selected exclusion")
            extra[name] = (lo, hi)
        else:
            unknown += 1

    start, end = (tree.prop("/chosen", "linux,initrd-" + key, optional=True)
                  for key in ("start", "end"))
    status = "absent"
    if start is not None or end is not None:
        status = phone_review.initrd_status(start, end, {})
        lo, hi = int.from_bytes(start, "big"), int.from_bytes(end, "big")
        if not any(base <= lo < hi <= base + ram.BANK_BYTES for base in banks):
            raise ValueError("initrd outside described banks")
        if any(a < hi and lo < b for a, b in spans):
            status = "reservation_intersection_needs_review"

    display = uefi.stock_display_handoff(tree)
    return dict(mp_identity_matches=True, reported_banks=len(banks), extra_no_map=len(extra),
                missing_reference_nodes=len((set(fixed) | set(dynamic)) - names),
                additional_unclassified=unknown, reservation_table_entries=len(table),
                initrd_bounds=status, simple_framebuffers=display["simple_framebuffer_nodes"],
                display_memory_link=display["decon_memory_region_present"],
                vm_marker_present=any(name.startswith("/uvm-") for name in roots),
                provenance_verified=False, post_fixup_verified=False,
                kernel_placement_verified=False, ownership_verified=False, physical_boot_ready=False)


def inspect(path, library):
    with path.open("rb") as stream:
        data = stream.read(MAX_DTB + 1)
    if len(data) > MAX_DTB:
        raise ValueError("oversized DTB")
    return inspect_tree(inventory.Tree.standalone(library, data))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("--libfdt", default="libfdt.so.1")
    args = cli.parse_args()
    try:
        print(json.dumps(inspect(args.file, args.libfdt), indent=2))
    except (OSError, ValueError, struct.error, AttributeError):
        cli.exit(1, "DTB unavailable, malformed or inconsistent with Stallion MP. Stop review.\n")
