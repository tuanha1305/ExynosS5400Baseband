"""Cross-check the Stallion MP 8 GiB address ranges over read-only ADB."""
import argparse
import json
import re
import subprocess

if __package__:
    from . import android, bootloader, stallion
else:
    import android, bootloader, stallion

# Address coverage only. Never publish these intervals as free UEFI memory.
BANKS = (0x80000000, 0x880000000, 0x900000000, 0x980000000)
BANK_BYTES = 2 << 30
RANGES = ((BANKS[0], BANKS[0] + BANK_BYTES), (BANKS[1], BANKS[-1] + BANK_BYTES))
EXTRA = {"abl@f8800000", "pkvm_guest_firmware", "sec_dram", "sec_pt"}
DT = "/proc/device-tree"
RESERVED = DT + "/reserved-memory"


def check_zones(text, page_size):
    zones = re.split(r"^Node \d+, zone\s+(\w+)\s*$", text, flags=re.M)
    populated = []
    for name, zone in zip(zones[1::2], zones[2::2]):
        def field(key):
            values = re.findall(rf"^\s*{key}\s+(\d+)\s*$", zone, re.M)
            if len(values) != 1:
                raise ValueError(f"missing or ambiguous {name} {key}")
            return int(values[0]) * page_size

        span, present = field("spanned"), field("present")
        if span or present:
            populated.append((name, field("start_pfn:"), span, present))
    total = sum(end - start for start, end in RANGES)
    if populated != [("Normal", BANKS[0], RANGES[-1][1] - BANKS[0], total)]:
        raise ValueError("unexpected zone extent or present page count")
    return total


def check_blocks(text, total):
    ids = sorted(int(m[1]) for s in text.splitlines() if (m := re.fullmatch(r"memory(\d+)", s)))
    # block_size_bytes is private on this build. Infer the size from both
    # outer endpoints, then require full coverage of both runs and no holes.
    if not ids or ids[0] == 0:
        raise ValueError("missing Stallion memory block IDs")
    size = BANKS[0] // ids[0]
    if (size != 128 << 20 or (ids[-1] + 1) * size != RANGES[-1][1] or
            len(ids) * size != total or
            [i * size for i in ids] != [p for a, b in RANGES for p in range(a, b, size)]):
        raise ValueError("memory block IDs disagree with Stallion coverage")
    return size


def collect(read):
    for key, expected in (("ro.product.device", "stallion"), ("ro.board.platform", "zumapro"),
                          ("ro.boot.hardware.revision", "MP1.0"), ("ro.boot.ddr_size", "8GiB")):
        if read("getprop", key) != expected:
            raise ValueError(f"unexpected {key}")
    build = read("getprop", "ro.build.id")
    if not re.fullmatch(r"[A-Z0-9.]+", build) or read("getconf", "PAGE_SIZE") != "4096":
        raise ValueError("unexpected build ID or Android page size")
    total = check_zones(read("cat", "/proc/zoneinfo"), 4096)
    block = check_blocks(read("ls", "-1", "/sys/devices/system/memory"), total)
    nodes = sorted(s for s in read("ls", "-1", DT).splitlines() if s.startswith("memory@"))
    if nodes != [f"memory@{base:x}" for base in BANKS]:
        raise ValueError("unexpected live memory nodes")
    for node in nodes:
        if not {"device_type", "reg"} <= set(read("ls", "-1", DT + "/" + node).splitlines()):
            raise ValueError(f"missing property in {node}")

    profile = json.loads(stallion.MEMORY.read_text())
    names = set(read("ls", "-1", RESERVED).splitlines())
    names -= {"#address-cells", "#size-cells", "name", "phandle", "ranges"}
    if names != set(profile["fixed"]) | set(profile["dynamic_sizes"]) | EXTRA:
        raise ValueError("reserved-memory names changed, review the platform exclusions")
    for node in sorted(EXTRA):
        keys = read("ls", "-1", RESERVED + "/" + node).splitlines()
        if not {"no-map", "reg"} <= set(keys):
            raise ValueError(f"missing no-map or reg in {node}")
    return {
        "board": "stallion", "build": build, "present_bytes": total,
        "inferred_block_bytes": block, "memory_nodes": nodes,
        "inferred_ranges_end_exclusive": [[hex(a), hex(b)] for a, b in RANGES],
        "additional_no_map_nodes": sorted(EXTRA),
        "unverified": ["live reg values", "boot framebuffer", "UEFI memory ownership"],
    }


def fixed_reservations():
    """Return half-open exclusions from the reference tree."""
    profile = json.loads(stallion.MEMORY.read_text())
    if tuple(int(v, 16) for v in profile["bank"]) != (BANKS[0], BANK_BYTES):
        raise ValueError("reference DRAM bank changed")
    fixed = []
    for addr, length in profile["fixed"].values():
        start, size = int(addr, 16), int(length, 16)
        if not 0 <= start < start + size < 1 << 64:
            raise ValueError("invalid fixed reservation")
        fixed.append((start, start + size))
    return sorted(fixed)


def cp4a_secure():
    # Keep GCF as a separate record. This wider interval is a deny policy
    # for the December review only. A larger live region must fail review.
    dram, pt = bootloader.EXCLUSIONS[1:3]
    return dram, (pt[0], pt[0] + (56 << 20))


def checked_abl_end(end):
    """An offline runtime profile may only extend the pinned ABL deny range."""
    start, minimum = bootloader.ABL
    if (type(end) is not int or end < minimum or end % 4096 or end > BANKS[0] + BANK_BYTES or
            any(start < b and a < end for a, b in fixed_reservations())):
        raise ValueError("invalid runtime ABL exclusion")
    return end


def header(*, cp4a=False, runtime_abl_end=None):
    """Generate deny checks for the EFI diagnostic, never a firmware allocation map."""

    def array(name, intervals):
        items = "".join(f"    {{0x{a:x}ULL, 0x{b:x}ULL}},\n" for a, b in intervals)
        return f"static const struct interval {name}[] = {{\n{items}}};\n"

    abl, end = bootloader.ABL
    if runtime_abl_end is not None:
        if not cp4a:
            raise ValueError("runtime review requires CP4A")
        end = checked_abl_end(runtime_abl_end)
    node = f"abl@{abl:x}"
    if node not in EXTRA or bootloader.ABL not in bootloader.EXCLUSIONS:
        raise ValueError("inconsistent ABL exclusion profile")
    exclusions = bootloader.EXCLUSIONS
    secure = ""
    if cp4a:
        secure = "#define STALLION_CP4A 1\n"
        dram, pt = cp4a_secure()
        if not exclusions[2][1] <= pt[1] <= abl:
            raise ValueError("invalid CP4A page table exclusion")
        exclusions = (*exclusions[:2], pt, *exclusions[3:])
        exclusions = tuple((abl, end) if item == bootloader.ABL else item for item in exclusions)
        for label, (lo, hi) in (("DRAM", dram), ("PT", pt)):
            secure += (f"#define STALLION_SEC_{label}_START 0x{lo:x}ULL\n"
                       f"#define STALLION_SEC_{label}_BYTES 0x{hi-lo:x}ULL\n")
    return (array("dram", RANGES) + array("fixed_reservations", fixed_reservations()) +
            array("firmware_exclusions", exclusions) + secure +
            f'#define STALLION_ABL_NODE "/reserved-memory/{node}"\n'
            f"#define STALLION_ABL_START 0x{abl:x}ULL\n"
            f"#define STALLION_ABL_BYTES 0x{end-abl:x}ULL\n")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        print(json.dumps(collect(android.adb), indent=2))
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc))
