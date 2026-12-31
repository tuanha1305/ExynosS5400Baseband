"""QEMU-only Stallion handoff review. Stops before entering the Google kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import struct
import subprocess
import tempfile
import threading

if __package__:
    from . import entry_signal as signal, entry_screen as screen, first_entry, handoff_tree, ramoops_vm, xnu_virt
else:
    import entry_signal as signal
    import entry_screen as screen
    import first_entry
    import handoff_tree
    import ramoops_vm
    import xnu_virt


OUT = first_entry.OUT / "vm-handoff"
# Test placements in QEMU guest RAM only. No address is exported for phone use.
RAM, BASE, TREE, INITRD = 0x40000000, 0x84000000, 0x81000000, 0x8c000000
OFFSET = signal.OFFSET
SKIP = (1 << 64) - 1
CASES = {
    "synthetic": (0, 0), "moved": (0, 0), "stock": (0xe0, 0),
    "wrong-board": (2, SKIP), "no-ramdisk": (0, 0), "short-ramdisk": (0, 0),
    "checksum": (0, 0), "oversize": (0, 0), "empty-config": (0, 0), "stale": (0, 0),
    "gap": (0, 1), "kernel-tail": (0, 1), "ramdisk-end": (0, 8),
    "tree-conflict": (0, 2), "tree-in-gap": (0x100, SKIP),
    "abl-base": (0x40, 0), "abl-length": (0x40, 0), "abl-node": (0x40, 0),
}


def configure(folder, raw, case, base, total, initrd, *, december=False):
    path = folder / "input.dtb"
    path.write_bytes(raw)
    if case == "stock":
        return raw, initrd
    screen.fixture(path, split_banks=case != "moved", cp4a=december,
                   abl_node="/reserved-memory/abl@f8700000" if case == "abl-node" else screen.ABL)
    if case == "abl-base":
        screen.put(path, "x", screen.ABL, "reg", "0", "f8700000", "400000")
    if case == "abl-length":
        screen.put(path, "x", screen.ABL, "reg", "0", "f8800000", "1000")
    if case == "wrong-board":
        screen.put(path, "s", "/", "model", "OTHER")
    if case == "stale":
        subprocess.run(["fdtput", "-c", path, "/uvm-stale"], check=True)
    if case != "no-ramdisk":
        end = INITRD + len(initrd) - int(case == "short-ramdisk")
        for key, value in (("start", INITRD), ("end", end)):
            screen.put(path, "x", "/chosen", "linux,initrd-" + key, "0", f"{value:x}")
    if case in ("checksum", "oversize", "empty-config"):
        changed = bytearray(initrd)
        if case == "checksum":
            changed[-16] ^= 1
        else:
            struct.pack_into("<I", changed, len(changed) - 20, 0 if case == "empty-config" else 0xffffffff)
        initrd = bytes(changed)
    reserved = {"gap": base + (1 << 20), "kernel-tail": base + total - 4096,
                "ramdisk-end": (INITRD + len(initrd) - 1) & ~4095, "tree-conflict": TREE}
    if case in reserved:
        child = "/reserved-memory/vm-conflict"
        subprocess.run(["fdtput", "-c", path, child], check=True)
        screen.put(path, "x", child, "reg", "0", f"{reserved[case]:x}", "1000")
    return path.read_bytes(), initrd


def exercise(folder, image, source, initrd, case, el, token, offsets, base, *, relay_capacity=None):
    tree = base + (1 << 20) if case == "tree-in-gap" else TREE
    expected = case in ("synthetic", "moved", "headless")
    board, layout = (0x80, 0) if case == "headless" else CASES[case]
    capacity = relay_capacity or signal.CAPACITY
    output = base + offsets["vm_tree"]
    bp = base + offsets["review_stop" if expected else "parked"]
    (folder / "ramdisk").write_bytes(initrd)
    memory = folder / "ram"
    with memory.open("wb") as ram:
        ram.truncate(1280 << 20)
    # Use one loader when the source tree occupies the alignment gap.
    payload = "review.bin"
    if case == "tree-in-gap":
        if len(source) > 1 << 20:
            raise ValueError("fixture does not fit in gap")
        payload = "collision.bin"
        (folder / payload).write_bytes(image[:tree-base] + source + image[tree-base+len(source):])
    machine = "virt,memory-backend=guest" + (",virtualization=on" if el == 2 else "")
    cmd = ["qemu-system-aarch64", "-machine", machine, "-cpu", "max", "-m", "1280M",
           "-nodefaults", "-display", "none", "-monitor", "none", "-serial", "none", "-nic", "none",
           "-object", "memory-backend-file,id=guest,mem-path=ram,size=1280M,share=on",
           "-S", "-gdb", "stdio", "-device", f"loader,file={payload},addr={base:#x},cpu-num=0,force-raw=on",
           "-device", f"loader,file=ramdisk,addr={INITRD:#x},force-raw=on"]
    if case != "tree-in-gap":
        cmd.extend(["-device", f"loader,file=input.dtb,addr={tree:#x},force-raw=on"])
    with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
        timer = threading.Timer(15, guest.kill)
        timer.start()
        try:
            def ask(command):
                return xnu_virt.packet(guest, command)

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("unexpected VM start")
            regs = bytearray.fromhex(ask("g"))
            struct.pack_into("<4Q", regs, 0, tree, 0, 0, 0)
            if ask("G" + regs.hex()) != "OK":
                raise RuntimeError("cannot supply DTB")
            for point in ("review_stop", "parked"):
                if ask(f"Z1,{base + offsets[point]:x},4") != "OK":
                    raise RuntimeError("missing breakpoint")
            if not ask("c").startswith(("T05", "S05")):
                raise RuntimeError("unexpected VM stop")
            regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if (regs[32] != bp or regs[19:23] != (tree, 4 * el, board, layout) or
                    regs[33] & 0x3c0 != 0x3c0):
                raise ValueError(f"unexpected PC or findings {regs[32]:x} {regs[19:23]}")
            if case != "tree-in-gap" and regs[31] != base + offsets["image_end"]:
                raise ValueError("private stack did not unwind")
            if expected and regs[:5] != (output, 0, 0, 0, base + OFFSET):
                raise ValueError("bad kernel arguments or target")
            if relay_capacity and expected and regs[23:26] != (6, base + OFFSET, base):
                raise ValueError("wrong ordering or image base in stopped relay")
            with memory.open("rb") as ram:
                def read(addr, length):
                    ram.seek(addr - RAM)
                    return ram.read(length)

                if read(tree, len(source)) != source or read(INITRD, len(initrd)) != initrd:
                    raise ValueError("handoff input changed")
                gap = offsets["image_end"]
                if case != "tree-in-gap" and any(read(base + gap, OFFSET - gap)):
                    raise ValueError("alignment gap changed")
                if read(base + OFFSET, len(image) - OFFSET) != image[OFFSET:]:
                    raise ValueError("GKI or zero-fill changed")
                guard = signal.GUARD
                if (read(output - len(guard), len(guard)) != guard or
                        read(output + capacity, len(guard)) != guard):
                    raise ValueError("workspace guard changed")
                data = read(output, capacity)
                if expected:
                    name = signal.marker(token, el, board, layout, regs[23])
                    if relay_capacity:
                        name = "uxr-" + name[4:]
                    signal.check_copy(folder, source, data[:len(source) + 40], name)
                elif any(data):
                    raise ValueError("rejected input modified output")
                if case == "tree-in-gap" and any(read(base + offsets["image_end"] - 16384, 16384)):
                    raise ValueError("pre-stack rejection wrote the stack")
            return {"checkpoint": "review_stop" if expected else "parked", "board": board, "layout": layout}
        finally:
            timer.cancel()
            guest.kill()
            guest.wait()


AUDIT = ("stock", "synthetic", "moved", "abl-base", "abl-length", "abl-node")


def audit(path, case, library):
    try:
        info = handoff_tree.inspect(path, library)
    except handoff_tree.AblMismatch:
        if case.startswith("abl-"):
            return "rejected-abl"
        raise
    fields = ("reported_banks", "extra_no_map", "initrd_bounds", "simple_framebuffers")
    expected = (1, 0, "absent", 0) if case == "stock" else (4, 4, "within_inferred_bank", 1)
    if (case.startswith("abl-") or tuple(info[key] for key in fields) != expected or
            info["missing_reference_nodes"] or info["additional_unclassified"] or
            info["ownership_verified"] or info["physical_boot_ready"]):
        raise ValueError("offline tree disagrees with handoff fixture")
    return "stock" if case == "stock" else "modeled"


def run(core, library="libfdt.so.1"):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "handoff.json"
    report.write_text('{"passed":false}\n')
    hashes = json.loads((first_entry.OUT / "entry.json").read_text())["stock_inputs"]
    trees = [(first_entry.OUT / f"inputs/mp-{i}.dtb").read_bytes() for i in range(4)]
    if [hashlib.sha256(tree).hexdigest() for tree in trees] != hashes:
        raise ValueError("unexpected stock trees")
    kernel = (ramoops_vm.OUT / "gki.Image").read_bytes()
    result = review(core, library, trees, kernel, OUT)
    report.write_text(json.dumps(result, indent=2) + "\n")


def review(core, library, trees, kernel, out, *, cp4a_extent=None):
    december = cp4a_extent is not None
    digest, span = signal.kernel_profile(december)
    cases, audits = {}, {}
    with tempfile.TemporaryDirectory(dir=out) as temp:
        folder = Path(temp)
        token = secrets.token_hex(6)
        signal.prepare(folder, core, token, "fragments", span, review=True, cp4a_extent=cp4a_extent)
        initrd = (folder / "initrd").read_bytes()
        probe = (folder / "vm-signal.bin").read_bytes()
        image = signal.bundle(probe, kernel, december=december)
        (folder / "review.bin").write_bytes(image)
        symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
        offsets = {s.split()[-1]: int(s.split()[0], 16) for s in symbols if len(s.split()) == 3}
        for index, tree in enumerate(trees):
            for case in (CASES if index == 0 else AUDIT):
                base = BASE + (32 << 20) if case == "moved" else BASE
                src, rd = configure(folder, tree, case, base, len(image), initrd, december=december)
                if case in AUDIT:
                    audits[f"mp-{index}-{case}"] = audit(folder / "input.dtb", case, library)
                if index and case not in ("stock", "synthetic"):
                    continue
                for el in (1, 2):
                    key = f"mp-{index}-{case}-el{el}"
                    print(key, flush=True)
                    cases[key] = exercise(folder, image, src, rd, case, el, token, offsets, base)
    if not december:
        (out / "review-probe.bin").write_bytes(probe)
    return dict(passed=True, cases=cases, host_tree_audit=audits, kernel_entered=False,
                physical_boot_ready=False, fixture_bytes=len(image),
                fixture_sha256=hashlib.sha256(image).hexdigest(),
                probe_sha256=hashlib.sha256(probe).hexdigest(),
                stock_inputs=[hashlib.sha256(tree).hexdigest() for tree in trees],
                kernel_sha256=digest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--edk2", required=True, type=Path)
    cli.add_argument("--libfdt", default="libfdt.so.1")
    args = cli.parse_args()
    run(args.edk2.resolve(), args.libfdt)
