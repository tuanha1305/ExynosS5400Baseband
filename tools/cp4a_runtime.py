"""Offline comparison of a private CP4A FDT with a same-boot Linux resource snapshot."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from . import bootloader, cp4a, entry_screen, first_entry, handoff_tree, inventory, ram


def covered(resources, lo, hi):
    """Require an explicit reserved resource, without contradictory kernel or RAM coverage."""
    if not 0 <= lo < hi <= 1 << 48:
        raise ValueError("invalid reservation")
    reserved = False
    for kind, start, end in resources:
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= 1 << 64):
            raise ValueError("invalid iomem record")
        if start < hi and lo < end:
            if kind not in ("reserved", "Reserved"):
                raise ValueError("resource overlaps a non-reserved interval")
            if start <= lo and hi <= end:
                reserved = True
    if not reserved:
        raise ValueError("incomplete iomem reservation")


def compare(tree, record):
    checks = record["config_check"]
    if (record["build"] != cp4a.BUILD or record["android_after_patch"] is not True or
            record["privileged"] is not True or
            any(checks.get("androidboot." + key) is not True for key in (
                "slot_suffix", "bootloader", "verifiedbootstate", "vbmeta.device_state",
                "dtbo_idx", "hardware"))):
        raise ValueError("incomplete CP4A boot observations")
    spans = {}
    for name in ram.EXTRA:
        path = "/reserved-memory/" + name
        lo, hi = handoff_tree.interval(tree.prop(path, "reg"))
        covered(record["resources"], lo, hi)
        if name == "pkvm_guest_firmware":
            if ((lo | hi) & 4095 or tree.prop(path, "compatible") != b"linux,pkvm-guest-firmware-memory\0"
                    or any(lo < b and a < hi for a, b in ram.fixed_reservations() + list(bootloader.EXCLUSIONS))):
                raise ValueError("unresolved pKVM reservation")
        spans[name.split("@")[0]] = lo, hi
    start, end = spans["abl"]
    if (start != bootloader.ABL[0] or end <= bootloader.ABL[1] or
            (spans["sec_dram"], spans["sec_pt"]) != ram.cp4a_secure()):
        raise ValueError("unexpected ABL or secure profile")
    info = handoff_tree.inspect_tree(tree, runtime_abl_end=end)
    if (info["reported_banks"] != len(ram.BANKS) or info["extra_no_map"] != len(ram.EXTRA) or
            info["missing_reference_nodes"] or info["additional_unclassified"] or
            info["initrd_bounds"] != "within_inferred_bank" or info["simple_framebuffers"] or
            info["display_memory_link"]):
        raise ValueError("expected a complete headless memory review")
    values = [tree.prop("/chosen", "linux,initrd-" + suffix) for suffix in ("start", "end")]
    if (any(len(v) != 8 for v in values) or
            record["initrd"] != [int.from_bytes(v, "big") for v in values]):
        raise ValueError("initrd observations disagree")
    return end


def replay(folder, core, library):
    path = folder / "handoff.dtb"
    if path.stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized tree")
    data = path.read_bytes()
    record = json.loads((folder / "runtime.json").read_text())
    if record["dt_sha256"] != hashlib.sha256(data).hexdigest():
        raise ValueError("snapshot digest mismatch")
    tree = inventory.Tree.standalone(library, data)
    end = compare(tree, record)
    try:
        handoff_tree.inspect_tree(tree)
    except handoff_tree.AblMismatch:
        pass
    else:
        raise ValueError("expected historical ABL mismatch")

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        captured = root / "observed.dtb"
        captured.write_bytes(data)
        for extended in (False, True):
            out = root / ("extended" if extended else "factory")
            first_entry.build(core, out, cp4a=True, runtime_abl_end=end if extended else None)
            symbols = subprocess.check_output(["llvm-nm", out / "entry.elf"], text=True).splitlines()
            parked, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T parked")]

            def check(dt, expected, layout):
                for el2 in (False, True):
                    # Always place the test inputs outside Pixel RAM. Both must be rejected.
                    first_entry.exercise(out / "entry.Image", parked, dt, 0x40200000, el2,
                                         expected, layout=layout)

            check(captured, 0x80 if extended else 0xc0, 3)
            if extended:
                changed = root / "negative.dtb"
                changed.write_bytes(data)
                base, limit = bootloader.ABL
                entry_screen.put(changed, "x", entry_screen.ABL, "reg", "0", f"{base:x}", f"{limit-base:x}")
                check(changed, 0xc0, 3)
                # Even when the input understates ABL, the last excluded byte stays denied.
                for suffix, address in (("start", end - 1), ("end", end)):
                    entry_screen.put(changed, "x", "/chosen", "linux,initrd-" + suffix,
                                     f"{address >> 32:x}", f"{address & 0xffffffff:x}")
                check(changed, 0xc0, 11)
    return dict(parked_cases=8, reservation_checks_passed=True, scanout_verified=False,
                placement_verified=False, usable_ranges=[], physical_boot_ready=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", required=True, type=Path)
    parser.add_argument("--capture", required=True, type=Path)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    print(json.dumps(replay(args.capture.resolve(), args.edk2.resolve(), args.libfdt), indent=2))
