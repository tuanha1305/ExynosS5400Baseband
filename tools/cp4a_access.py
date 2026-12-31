"""Instrument stopped ARM64 guests in QEMU. No Android transport or image packaging."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from . import bootloader, cp4a, cp4a_memory_sources as sources, cp4a_panel
from . import cp4a_placement as placement, cp4a_relay, entry_screen, entry_signal
from . import first_entry, handoff_tree, inventory

HEADER = "c53a2af163e80e3f4bc6c60dbdfc84003db329d757e37cd8a16a77e1d82606ff"
OUT = cp4a.OUT / "access"
WORDS = struct.Struct("<10Q")
STACK = 16384
RESULT = {"header": 1, "entry": 0x12, "interrupt": 0x12, "collision": 0x123, "relay": 0x1234}
SITES = ("_start", "inspect_tree", "relay_measure", "copy_marked_tree")


class InterruptedReview(Exception):
    """Deliberately leave the guest before the relay runs."""


def partial(blob, control, el, case):
    """Retain only aggregate evidence on failure. Never serialize guest addresses."""
    result = dict(passed=False, virtual_only=True, physical_boot_ready=False,
                  failed_case=f"el{el}_{case}", checkpoints=[])
    if len(blob) == 2 * WORDS.size and blob[:WORDS.size] == control:
        path, _, _, stores, writes, depth, bad_r, bad_w, io, bad_pc = WORDS.unpack_from(blob, WORDS.size)
        if path in RESULT.values():
            result.update(checkpoints=list(SITES[:len(f"{path:x}")]),
                          stack_stores=stores, copy_stores=writes, deepest_stack_store=depth,
                          outside_policy=bool(bad_r or bad_w or io or bad_pc))
    return result


def plugin(folder, header):
    (folder / "qemu-plugin.h").write_bytes(inventory.checked(header, HEADER))
    subprocess.run(["cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-I.",
                    first_entry.ROOT / "tests/entry_trace.c", "-o", "trace.so"], cwd=folder, check=True)


def configure(folder, symbols, layout, offset):
    base = layout.image[0]
    end = base + symbols["image_end"]
    copy = "vm_tree" in symbols
    work = base + symbols["vm_tree"] if copy else 0
    cap = cp4a_relay.CAPACITY if copy else 0
    gki = base + entry_signal.OFFSET if copy else 0
    if (symbols["_start"] or offset not in layout.offsets or
            not base < base + symbols["inspect_tree"] < end - STACK or
            (copy and (not base + 4096 < work or work + cap + 4096 > end - STACK or end > gki))):
        raise ValueError("invalid diagnostic trace bounds")
    control = WORDS.pack(base, end, layout.tree_window[0] + offset, layout.tree_size,
                         work, cap, gki, base + symbols["inspect_tree"],
                         base + symbols["relay_measure"] if copy else 0,
                         base + symbols["copy_marked_tree"] if copy else 0)
    (folder / "trace.map").write_bytes(control + bytes(WORDS.size))
    return control


def validate(blob, control, case):
    if len(blob) != 2 * WORDS.size or blob[:WORDS.size] != control:
        raise ValueError("trace control changed")
    path, reads, header, stores, writes, depth, bad_r, bad_w, io, bad_pc = WORDS.unpack_from(blob, WORDS.size)
    if bad_r or bad_w or io or bad_pc:
        raise ValueError("access outside diagnostic policy")
    if (path != RESULT[case] or not reads or
            bool(header) != (case == "relay") or bool(writes) != (case == "relay") or
            bool(stores) != (case != "header") or bool(depth) != bool(stores) or depth > STACK):
        raise ValueError("unexpected entry log")
    return dict(checkpoints=list(SITES[:len(f"{path:x}")]), deepest_stack_store=depth, input_reads=reads,
                kernel_header_reads=header, stack_stores=stores, copy_stores=writes)


def symbols_for(elf):
    lines = subprocess.check_output(["llvm-nm", elf], text=True).splitlines()
    return {s.split()[2]: int(s.split()[0], 16) for s in lines if len(s.split()) == 3}


def stop_at(ask, pc):
    if ask(f"Z1,{pc:x},4") != "OK" or not ask("c").startswith(("T05", "S05")):
        raise ValueError("failed to stop guest")
    regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
    if regs[32] != pc:
        raise ValueError("unexpected breakpoint")
    return regs


def restored_byte(folder, cmd, machine, layout, el):
    symbols = symbols_for(folder / "control.elf")
    image = (folder / "control.bin").read_bytes()
    if image[56:60] != b"QEMU" or len(image) != symbols["image_end"]:
        raise ValueError("expected negative control")
    (folder / "review.bin").write_bytes(image)
    (folder / "observed.dtb").write_bytes(struct.pack(">II", 0xd00dfeed, 40) + bytes(32))
    current = replace(layout, tree_size=40)
    control = configure(folder, symbols, current, 0)

    def check(ask, start):
        address = start[32] + symbols["sentinel"]
        if ask(f"m{address:x},1") != "00":
            raise ValueError("unexpected sentinel")
        stop_at(ask, start[32] + symbols["parked"])
        if ask(f"m{address:x},1") != "00":
            raise ValueError("sentinel was not restored")

    placement.exercise(folder, cmd, machine, current, 0, el, park_check=check)
    expected = WORDS.pack(0x12, 0, 0, 0, 0, 0, 0, 2, 0, 0)
    if (folder / "trace.map").read_bytes() != control + expected:
        raise ValueError("missed transient store in control")


def parked(symbols, el, case):
    def check(ask, start):
        label = "relay_measure" if case == "interrupt" else "parked"
        pc = start[32] + symbols[label]
        regs = stop_at(ask, pc)
        early = case == "header"
        sp = start[31] if early else start[32] + symbols["image_end"]
        findings = (0x100, (1 << 64)-1) if early else (0x80, 0)
        if (regs[31:33] != (sp, pc) or regs[19:23] != (start[0], el*4, *findings)
                or regs[33] & 0x3cf != 0x3c1 + 4*el):
            raise ValueError("wrong diagnostic stop")
        if case == "interrupt":
            raise InterruptedReview
    return check


def run(folder, core, snapshot, raw, library, report):
    path = snapshot / "handoff.dtb"
    if path.stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized capture")
    dtb = path.read_bytes()
    tree = inventory.Tree.standalone(library, dtb)
    rows, tables = sources.snapshot_tables(snapshot, dtb, tree, cp4a_panel.resource_rows)
    _, limit = handoff_tree.interval(tree.prop(f"/reserved-memory/abl@{bootloader.ABL[0]:x}", "reg"))
    disk = [int.from_bytes(tree.prop("/chosen", "linux,initrd-" + k), "big") for k in ("start", "end")]
    exclusions = placement.excluded_ranges(tree, limit)
    layout = placement.resources(dict(resources=rows, initrd=disk), len(dtb),
                                 placement.image_layout(raw), exclusions)
    placement.check_extension(layout, rows, exclusions)
    offset = sources.fdt_offset(layout, *tables)
    first_entry.build(core, folder, cp4a=True, runtime_abl_end=limit)
    code = (folder / "entry.Image").read_bytes()
    small = symbols_for(folder / "entry.elf")
    subprocess.run(["clang", "--target=aarch64-none-elf", "-nostdlib", "-fuse-ld=lld", "-Wl,-Ttext=0",
                    first_entry.ROOT / "tests/entry_trace_control.S", "-o", "control.elf"], cwd=folder, check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "control.elf", "control.bin"], cwd=folder, check=True)
    review = placement.stopped_fixture(folder, core, limit, raw, layout)
    combined = (folder / "review.bin").read_bytes()
    cmd = ["qemu-system-aarch64", "-cpu", "max", "-m", "3072M", "-nodefaults", "-nic", "none",
           "-monitor", "none", "-display", "none", "-no-reboot", "-accel", "tcg,thread=single",
           "-smp", "1", "-plugin", "./trace.so"]
    results = {}
    path = folder / "observed.dtb"
    for el in (1, 2):
        machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
        restored_byte(folder, cmd, machine, layout, el)
        for case in RESULT:
            plain = case in ("header", "entry")
            direct_stop = plain or case == "interrupt"
            symbols = small if plain else review[0]
            (folder / "review.bin").write_bytes(code if plain else combined)
            path.write_bytes(dtb[:4] + struct.pack(">I", 39) + dtb[8:39] if case == "header" else dtb)
            if case == "collision":
                tail = layout.image[1] + entry_signal.OFFSET
                for k, v in (("start", tail-1), ("end", tail)):
                    entry_screen.put(path, "x", "/chosen", "linux,initrd-" + k, "0", f"{v:x}")
            current = replace(layout, tree_size=path.stat().st_size)
            control = configure(folder, symbols, current, offset)
            trace = folder / "trace.map"
            try:
                placement.exercise(folder, cmd, machine, current, offset, el,
                                   review=None if direct_stop else review, collision=case == "collision",
                                   park_check=parked(symbols, el, case) if direct_stop else None)
                if case == "interrupt":
                    raise ValueError("missing interruption")
                result = validate(trace.read_bytes(), control, case)
            except InterruptedReview:
                evidence = partial(trace.read_bytes(), control, el, case)
                if case != "interrupt" or evidence["checkpoints"] != list(SITES[:2]):
                    raise ValueError("wrong interrupted checkpoint")
                result = validate(trace.read_bytes(), control, case)
            except (Exception, KeyboardInterrupt):
                evidence = partial(trace.read_bytes(), control, el, case)
                report.write_text(json.dumps(evidence, indent=2) + "\n")
                raise
            results[f"el{el}_{case}"] = result
            print(f"EL{el} {case} deepest stack store {result['deepest_stack_store']}", flush=True)
    return dict(cases=results, virtual_only=True, restored_store_controls=2,
                diagnostic_outside_policy=False, physical_boot_ready=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("edk2", "snapshot", "kernel", "header"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "result.json"
    report.write_text('{"passed":false,"physical_boot_ready":false}\n')
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        directory = Path(tmp).resolve()
        plugin(directory, args.header)
        result = run(directory, args.edk2.resolve(), args.snapshot.resolve(),
                     inventory.checked(args.kernel, cp4a.GKI), args.libfdt, report)
    report.write_text(json.dumps(dict(passed=True, **result), indent=2) + "\n")
