"""Classify CP4A memory evidence without mounting filesystems or reading physical memory."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re

from . import boot_layout, cp4a, cp4a_placement as placement, inventory

EFI = ("system-table", "mmap-start", "mmap-size", "mmap-desc-size", "mmap-desc-ver")
PATHS = ("/sys/firmware/efi/memmap", "/sys/firmware/memmap",
         "/sys/kernel/debug/memblock/memory", "/sys/kernel/debug/memblock/reserved")
# Read only metadata. A zero-match grep exits 1, an unreadable mount table is an error.
QUERY = """sha256sum /proc/config.gz || exit 1
for f in /proc/self/mountinfo /proc/1/mountinfo; do
    grep -c ' - debugfs ' "$f" || [ "$?" = 1 ] || exit 1
done
for f in %s; do
    if [ -r "$f" ]; then echo 1; else echo 0; fi
done""" % " ".join(PATHS)


def config_digest(image):
    """The caller pins the complete GKI before decoding its embedded configuration."""
    if image.count(b"IKCFG_ST") != 1 or image.count(b"IKCFG_ED") != 1:
        raise ValueError("ambiguous kernel config")
    start, end = image.index(b"IKCFG_ST") + 8, image.index(b"IKCFG_ED")
    if end <= start:
        raise ValueError("bad config bounds")
    blob = image[start:end]
    lines = gzip.decompress(blob).splitlines()
    for key, enabled in ((b"IKCONFIG_PROC", True), (b"EFI", True), (b"DEBUG_FS", True),
                         (b"ARCH_KEEP_MEMBLOCK", True), (b"FIRMWARE_MEMMAP", False)):
        flag = b"CONFIG_" + key
        expected = flag + b"=y" if enabled else b"# " + flag + b" is not set"
        if [s for s in lines if s.startswith(flag + b"=") or s == b"# " + flag + b" is not set"] != [expected]:
            raise ValueError("unexpected CP4A configuration")
    return hashlib.sha256(blob).hexdigest()


def classify(tree, digest, metadata):
    rows = metadata.splitlines()
    if (len(rows) != 3 + len(PATHS) or not re.fullmatch("[a-f0-9]{64}", digest) or
            rows[0].split() != [digest, "/proc/config.gz"] or
            any(not re.fullmatch("0|[1-9][0-9]*", n) for n in rows[1:3]) or
            any(v not in ("0", "1") for v in rows[3:])):
        raise ValueError("unmatched config or invalid memory metadata")
    fields = [tree.prop("/chosen", "linux,uefi-" + k, optional=True) for k in EFI]
    if any(v is not None for v in fields) and not all(fields):
        raise ValueError("incomplete native UEFI metadata")
    efi, generic, memory, reserved = [v == "1" for v in rows[3:]]
    return dict(gki_config_matches=True, native_uefi_fields_present=all(fields),
                sysfs_efi_map_readable=efi, sysfs_firmware_map_readable=generic,
                memblock_retained_by_config=True, shell_debugfs_visible=rows[1] != "0",
                init_debugfs_visible=rows[2] != "0", memblock_memory_readable=memory,
                memblock_reserved_readable=reserved, ownership_verified=False, usable_ranges=[])


def intervals(text):
    """Convert Linux inclusive debugfs bounds into nonoverlapping half-open ranges."""
    result = []
    for index, line in enumerate(text.splitlines()):
        match = re.fullmatch(r" *([0-9]+): 0x([0-9a-f]{16})\.\.0x([0-9a-f]{16})", line)
        if not match or int(match[1]) != index:
            raise ValueError("unexpected memblock sequence")
        lo, hi = int(match[2], 16), int(match[3], 16) + 1
        if not 0 < lo < hi <= 1 << 48 or (result and result[-1][1] > lo):
            raise ValueError("invalid or overlapping memblock row")
        result.append((lo, hi))
    if not result:
        raise ValueError("empty memblock table")
    return result


def fdt_offset(layout, memory, reserved):
    """Infer a candidate DTB offset only from a single byte-exact reservation."""
    start, end = layout.tree_window
    lo, hi = placement.unique([pair for pair in reserved if pair[1] - pair[0] == layout.tree_size])
    if (start % placement.PAGE or lo - start not in layout.offsets or hi > end or
            boot_layout.align(hi) != end or
            [pair for pair in reserved if placement.overlap(pair, layout.tree_window)] != [(lo, hi)] or
            not any(a <= lo < hi <= b for a, b in memory)):
        raise ValueError("memblock and resource windows disagree")
    return lo - start


def compare(layout, memory, reserved, *, initial_surface=None):
    def coverage(region, table):
        lo, hi = region
        covered = sum(max(0, min(b, hi) - max(a, lo)) for a, b in table)
        return "full" if covered == hi - lo else ("partial" if covered else "none")

    end = layout.image[1]
    regions = dict(kernel=layout.image, initrd=layout.initrd, fdt_window=layout.tree_window,
                   simulated_extension=(end, end + placement.entry_signal.OFFSET))
    if initial_surface is not None:
        if not 0 < initial_surface[0] < initial_surface[1] <= 1 << 48:
            raise ValueError("invalid initial surface")
        regions["initial_surface"] = initial_surface
    return {key: dict(memory=coverage(pair, memory), reserved=coverage(pair, reserved))
            for key, pair in regions.items()}


def observe(path, tree, privileged, tree_size, resource_rows):
    image = inventory.checked(path, cp4a.GKI)
    digest = config_digest(image)
    metadata = privileged(QUERY)
    result = classify(tree, digest, metadata)
    if result["memblock_memory_readable"] and result["memblock_reserved_readable"]:
        def snapshot():
            memory, reserved = [intervals(privileged("cat " + p, 256 << 10)) for p in PATHS[-2:]]
            return memory, reserved, resource_rows(privileged("cat /proc/iomem", 128 << 10))

        memory, reserved, rows = snapshot()
        bounds = [tree.prop("/chosen", "linux,initrd-" + k) for k in ("start", "end")]
        if any(len(b) != 8 for b in bounds):
            raise ValueError("invalid ramdisk bounds")
        record = dict(resources=rows, initrd=[int.from_bytes(b, "big") for b in bounds])
        layout = placement.resources(record, tree_size, placement.image_layout(image), [])
        result["linux_coverage"] = compare(layout, memory, reserved)
        result["exact_fdt_at_window_start"] = fdt_offset(layout, memory, reserved) == 0
        if snapshot() != (memory, reserved, rows):
            raise ValueError("changed Linux memory tables")
    if metadata != privileged(QUERY):
        raise ValueError("memory metadata changed")
    return result


def snapshot_tables(folder, dtb, tree, resource_rows):
    """Local metadata only. A digest ties the FDT to an observation, not a device identity."""
    if hashlib.sha256(dtb).hexdigest() != (folder / "fdt.sha256").read_text().strip():
        raise ValueError("different raw tree")
    bounds = json.loads((folder / "bounds.json").read_text())
    disk = [tree.prop("/chosen", "linux,initrd-" + k) for k in ("start", "end")]
    if (any(len(v) != 8 for v in disk) or
            bounds != dict(tree_size=len(dtb), initrd=[int.from_bytes(v, "big") for v in disk])):
        raise ValueError("different snapshot bounds")
    rows = resource_rows((folder / "iomem.txt").read_text(encoding="ascii"))
    tables = tuple(intervals((folder / name).read_text(encoding="ascii"))
                   for name in ("memory.txt", "reserved.txt"))
    return rows, tables


def review(folder, dtb, archive, library):
    from . import cp4a_handover, cp4a_panel, cp4a_surface
    tree = inventory.Tree.standalone(library, dtb)
    rows, tables = snapshot_tables(folder, dtb, tree, cp4a_panel.resource_rows)
    if cp4a_panel.sources(tree) != cp4a_panel.factory(library):
        raise ValueError("different DPP profile")
    cp4a_handover.ownership(tree)
    abl = cp4a_surface.factory_abl(archive, library)
    return cp4a_surface.graphics(abl, rows, tree, len(dtb), memblock=tables)["startup"]


if __name__ == "__main__":
    from .handoff_tree import MAX_DTB
    parser = argparse.ArgumentParser(description="Offline CP4A memblock and stock firmware comparison")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--dtb", type=Path, required=True)
    parser.add_argument("--factory", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    if args.dtb.stat().st_size > MAX_DTB:
        parser.error("oversized DTB")
    print(json.dumps(review(args.snapshot, args.dtb.read_bytes(), args.factory, args.libfdt), indent=2))
