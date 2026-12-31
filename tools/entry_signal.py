"""Observe ARM64 entry findings through the original GKI on a diskless QEMU virt."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import threading
import time
from typing import NamedTuple

if __package__:
    from . import first_entry, phone_review, ramdisk_vm, ramoops_vm, xnu_virt
else:
    import first_entry
    import phone_review
    import ramdisk_vm
    import ramoops_vm
    import xnu_virt


OUT = first_entry.OUT / "vm-signal"
PLACEHOLDER = "uvm-000000000000-0-00-00-000000"
# All placements below are exclusively QEMU virt addresses.
RAM, GKI, PROBE, MP, VIRT, INITRD = 0x40000000, 0x40200000, 0x44000000, 0x48000000, 0x4a000000, 0x4c000000
COMBINED = ("combined", "combined-moved", "reserved-gap")
LARGE = (*COMBINED, "fragments", "wrong-fragment", "reserved-last")
PID_ERRORS = {"wrong-cmdline": "cmdline", "wrong-bootconfig": "bootconfig", "wrong-fragment": "fragment"}
PARK_COPY = ("existing-node", "wrong-virt", "short-initrd", "aliased-initrd",
             "reserved-output", "reserved-gki", "reserved-initrd", "too-large", "reserved-stack",
             "reserved-tail", "reserved-source", "tree-tail", "initrd-tail", "no-gki",
             "outside-initrd", "empty-initrd", "reserved-last", "reserved-gap")
COPY_CASES = ("combined", "combined-moved", "fragments", "copy", "moved", "adjacent",
              "at-limit", *PID_ERRORS, *PARK_COPY)
CAPACITY, GUARD = 896 << 10, b"\xa5" * 4096
OFFSET = 2 << 20


def kernel_profile(december):
    if december:
        from . import cp4a
        return cp4a.GKI, 0x22c0000
    return ramoops_vm.GKI, 0x22a0000


def bundle(probe, kernel, *, december=False):
    if (not 16384 < len(probe) <= 1 << 20 or probe[56:60] != b"QEMU" or
            struct.unpack_from("<Q", probe, 16)[0] != len(probe) or
            probe[-16384:] != bytes(16384)):
        raise ValueError("expected a QEMU-only diagnostic")
    digest, expected = kernel_profile(december)
    if hashlib.sha256(kernel).hexdigest() != digest:
        raise ValueError("expected unmodified GKI")
    span = first_entry.boot_layout.arm64(kernel)["memory_bytes"]
    if span != expected or span - len(kernel) < 4096:
        raise ValueError("unexpected kernel extent")
    return probe.ljust(OFFSET, b"\0") + kernel.ljust(span, b"\0")


class Placement(NamedTuple):
    base: int
    gki: int
    tree: int
    initrd: int
    parked: int
    output: int


def placement(case, parked, offset, span):
    if case not in COPY_CASES:
        return Placement(PROBE, GKI, MP, INITRD, PROBE + parked, VIRT)
    # The guest derives its target from its own PC.
    moved = case in ("moved", "combined-moved", "reserved-output", "reserved-stack",
                     "reserved-source", "reserved-tail")
    base, tree, initrd = (0x46000000, 0x50000000, 0x53000000) if moved else (PROBE, MP, INITRD)
    gki = base + OFFSET
    if case == "tree-tail":
        tree = gki + span - (512 << 10)
    if case in ("adjacent", "initrd-tail"):
        initrd = gki + span - (4096 if case == "initrd-tail" else 0)
    return Placement(base, gki, tree, initrd, base + parked, base + offset)


def usb_visibility(read):
    """Check name visibility only. Never export node names or read property values."""
    before = phone_review.setup_observation(read)
    names = read("ls", "-1", "/proc/device-tree").splitlines()
    if not {"chosen", "timer", "memory@80000000", "compatible", "reserved-memory"} <= set(names):
        raise ValueError("incomplete root listing")
    if phone_review.setup_observation(read) != before:
        raise ValueError("Android session changed")
    return dict(root_names_visible=True, vm_prefix_present=any(n.startswith("uvm-") for n in names),
                physical_marker_verified=False, physical_boot_ready=False)


def marker(token, el, board, layout, counter):
    if (not re.fullmatch("[0-9a-f]{12}", token) or el not in (1, 2) or
            not 0 <= board <= 255 or not (0 <= layout <= 31 or layout == 2**64-1)):
        raise ValueError("invalid marker fields")
    return f"uvm-{token}-{el}-{board:02x}-{layout & 255:02x}-{counter & 0xffffff:06x}"


def check_tree(before, after, expected):
    slot = PLACEHOLDER.encode() + b"\0"
    if (before.count(slot) != 1 or expected.encode() in before or
            before.replace(slot, expected.encode() + b"\0") != after):
        raise ValueError("unexpected virtual DTB change")


def check_serial(text, expected, error=None):
    event = "VM FAIL " + error if error else "VM NODE " + expected
    events = [line for line in text.splitlines() if line.startswith("VM ")]
    if (events != [event] or text.count("Linux version ") != 1 or
            text.index("Linux version ") > text.index(event) or "Kernel panic" in text):
        raise ValueError("missing, repeated or stale VM observation")


add_bootconfig = ramdisk_vm.add_bootconfig


def check_copy(folder, source, after, expected):
    # Independently add the one allowed child with host dtc. Comparing the
    # entire packed tree covers /chosen, reservations, seeds and other nodes.
    if expected.encode() in source or len(after) != len(source) + 40:
        raise ValueError("unexpected marker or DTB size")
    path = folder / "expected.dtb"
    path.write_bytes(source)
    subprocess.run(["fdtput", "-c", path, "/" + expected], check=True)
    if path.read_bytes() != after:
        raise ValueError("copied DTB differs beyond the new marker")


def check_workspace(raw, offset):
    start = offset - len(GUARD)
    end = offset + CAPACITY + len(GUARD)
    if (offset % 4096 or start < 4096 or end > len(raw) - 16384 or
            raw[start:end] != GUARD + bytes(CAPACITY) + GUARD):
        raise ValueError("invalid embedded DTB workspace")


def prepare(folder, core, token, case, span, *, review=False, retain=False, cp4a_extent=None):
    copy = case in COPY_CASES
    december = cp4a_extent is not None
    if december and (retain or not copy or span != kernel_profile(True)[1]):
        raise ValueError("invalid CP4A single-tree fixture")
    large = case in LARGE or december
    subprocess.run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
                    "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
                    *(["-DVM_CHECK_BOOTCONFIG"] if copy else []),
                    *(["-DVM_RETAIN"] if retain else []),
                    *(["-DVM_LZ4"] if large else []),
                    "-Wall", "-Wextra", "-Werror", first_entry.ROOT / "tests/entry_signal_init.c",
                    "-o", "init"], cwd=folder, check=True)
    initrd = ramoops_vm.initrd((folder / "init").read_bytes(), proc=True)
    if december:
        initrd = ramdisk_vm.december_initrd(initrd, cp4a_extent, missing=case == "wrong-fragment",
                                            wrong=case == "wrong-bootconfig")
    else:
        if large:
            initrd = ramdisk_vm.assemble(initrd, missing=case == "wrong-fragment")
        if copy:
            initrd = add_bootconfig(initrd, wrong=case == "wrong-bootconfig")
    if token.encode() in initrd or len(initrd) > (64 if large else 1) << 20:
        raise ValueError("unexpected initramfs")
    (folder / "initrd").write_bytes(initrd)
    first_entry.build(core, folder, signal_token=token, vm_initrd_bytes=len(initrd) if copy else None,
                      vm_lz4=large, vm_review=review, vm_contiguous=december or case in COMBINED,
                      cp4a=retain or december)
    symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    parked, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T parked")]
    offset = 0
    if copy:
        offset, = [int(s.split()[0], 16) for s in symbols if s.endswith(" vm_tree")]
        check_workspace((folder / "vm-signal.bin").read_bytes(), offset)
    return placement(case, parked, offset, span)


def fill_tree(folder):
    # Exercise actual structure bytes, not just a large totalsize header.
    # Vary the property name length to align the string table end.
    def convert(src, dst):
        subprocess.run(["dtc", "-q", "-I", src, "-O", dst, "-o", "virt." + dst,
                        "virt." + src], cwd=folder, check=True)

    convert("dtb", "dts")
    dts = folder / "virt.dts"
    tree = dts.read_bytes()

    def pad(suffix, size):
        (folder / "pad.bin").write_bytes(bytes(size))
        dts.write_bytes(tree + b'\n/ { vm-padding' + b'x' * suffix + b' = /incbin/("pad.bin"); };\n')
        convert("dts", "dtb")
        return (folder / "virt.dtb").stat().st_size

    limit = CAPACITY - 40
    extra = limit - pad(0, 4)
    if extra < 0 or pad(extra % 4, 4 + extra - extra % 4) != limit:
        raise ValueError("cannot construct exact-limit packed DTB")


def exercise(folder, kernel, reference, layout, span, token, case, el, *, retention=None, december=False, out=OUT):
    base, gki, tree_addr, initrd_addr, parked, output = layout
    vm = ["qemu-system-aarch64", "-cpu", "max", "-m", "512M", "-nodefaults",
          "-display", "none", "-monitor", "none", "-nic", "none", "-no-reboot"]
    machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
    subprocess.run([*vm, "-machine", machine + ",dumpdtb=virt.dtb"], cwd=folder, check=True)

    def put(tree, *args):
        subprocess.run(["fdtput", *args[:1], tree, *args[1:]], cwd=folder, check=True)

    copy = case in COPY_CASES
    combined_image = december or case in COMBINED
    if december and (not copy or retention or span != kernel_profile(True)[1]):
        raise ValueError("unexpected CP4A GKI or tree mode")
    if retention and (copy or (base, gki, tree_addr, output) != (PROBE, GKI, MP, VIRT)):
        raise ValueError("retention requires separate QEMU input and output trees")
    args = "console=ttyAMA0 earlycon=pl011,mmio32,0x9000000 panic=0 pci=off"
    if copy:
        args += " bootconfig vmprobe.input=original"
        if case == "wrong-cmdline":
            args += "-changed"
    put("virt.dtb", "-ts", "/chosen", "bootargs", args)
    initrd = (folder / "initrd").read_bytes()
    start = {"aliased-initrd": output, "outside-initrd": RAM + (512 << 20),
             "empty-initrd": initrd_addr + (2 << 20)}.get(case, initrd_addr)
    end = start + len(initrd) - int(case == "short-initrd")
    for key, addr in (("start", start), ("end", end)):
        put("virt.dtb", "-tx", "/chosen", "linux,initrd-" + key, "0", f"{addr:x}")
    if case == "wrong-virt":
        put("virt.dtb", "-ts", "/", "compatible", "other")
    if case.startswith("reserved-") or case == "moved":
        # Reserve the former external buffer in the relocated positive case.
        stack = base + (folder / "vm-signal.bin").stat().st_size - 16384
        addr = {"reserved-gki": gki, "reserved-output": output, "moved": VIRT,
                "reserved-gap": base + (1 << 20),
                "reserved-last": (end - 1) & ~4095,
                "reserved-stack": stack, "reserved-tail": gki + span - 4096,
                "reserved-source": tree_addr, "reserved-initrd": initrd_addr}[case]
        parent = "/reserved-memory"
        child = f"{parent}/test@{addr:x}"
        put("virt.dtb", "-cp", child)
        for key in ("#address-cells", "#size-cells"):
            put("virt.dtb", "-tx", parent, key, "2")
        put("virt.dtb", "-tx", parent, "ranges")
        put("virt.dtb", "-tx", child, "reg", "0", f"{addr:x}", "0", "1000")
    if retention:
        retention.configure(folder, case, token)
    if (not copy and case != "absent") or case == "existing-node":
        put("virt.dtb", "-c", "/" + PLACEHOLDER)
    if case == "duplicate":
        put("virt.dtb", "-c", "/uvm-other")
    if case == "nonempty":
        put("virt.dtb", "-ts", "/" + PLACEHOLDER, "status", "okay")
    if case in ("at-limit", "too-large"):
        fill_tree(folder)
    before = (folder / "virt.dtb").read_bytes()
    if case == "too-large":
        # Valid FDT with enough free padding to exceed the conservative
        # source-plus-node bound by one byte.
        size = CAPACITY - 39
        before = before[:4] + struct.pack(">I", size) + before[8:].ljust(size - 8, b"\0")
    (folder / "mp.dtb").write_bytes(before if copy else reference)
    if case == "wrong-board":
        put("mp.dtb", "-ts", "/", "model", "OTHER")
    source = (folder / "mp.dtb").read_bytes()
    if token.encode() in before or len(before) > 1 << 20 or len(source) > 2 << 20:
        raise ValueError("invalid test inputs")
    stop = case in ("absent", "duplicate", "nonempty") or case in PARK_COPY
    direct = case == "direct"
    bp = parked if stop else gki
    serial = folder / f"{case}-el{el}.log"
    memory = folder / "ram"
    with memory.open("wb") as ram:
        ram.truncate(512 << 20)
        if copy:
            ram.seek(VIRT - RAM)
            ram.write(GUARD)
    cmd = [*vm, "-machine", machine + ",memory-backend=guest",
           "-object", "memory-backend-file,id=guest,mem-path=ram,size=512M,share=on",
           "-serial", "file:" + serial.name, "-S", "-gdb", "stdio"]
    if retention:
        cmd.remove("-no-reboot")
        cmd.extend(["-qmp", "unix:qmp,server=on,wait=off",
                    "-device", "loader,file=collect.dtb,addr=0x4b000000,force-raw=on",
                    "-device", "loader,file=reset.bin,addr=0x40100000,force-raw=on,cpu-num=0"])
    payload = "vm-signal.bin"
    if combined_image:
        combined = bundle((folder / payload).read_bytes(), kernel.read_bytes(), december=december)
        payload = "combined.bin"
        (folder / payload).write_bytes(combined)
    for file, addr in ((kernel, gki), (payload, base), ("mp.dtb", tree_addr),
                       ("virt.dtb", VIRT), ("initrd", initrd_addr)):
        if ((direct and addr == base) or (copy and addr == VIRT) or
                ((case == "no-gki" or combined_image) and addr == gki)):
            continue
        cpu = ",cpu-num=0" if not retention and addr == (gki if direct else base) else ""
        cmd.extend(["-device", f"loader,file={file},addr={addr:#x},force-raw=on{cpu}"])

    with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
        timer = threading.Timer(35, guest.kill)
        timer.start()
        try:
            def ask(command):
                return xnu_virt.packet(guest, command)

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("unexpected VM startup")
            regs = bytearray.fromhex(ask("g"))
            if retention:
                struct.pack_into("<Q", regs, 32 * 8, gki if direct else base)
            struct.pack_into("<4Q", regs, 0, VIRT if direct else tree_addr, 0, 0, 0)
            if ask("G" + regs.hex()) != "OK":
                raise RuntimeError("cannot supply guest DTB pointer")
            if not direct:
                if ask(f"Z1,{bp:x},4") != "OK" or not ask("c").startswith(("T05", "S05")):
                    raise RuntimeError("diagnostic did not reach the expected stop")
            regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if regs[32] != bp:
                raise RuntimeError("unexpected VM PC")
            with memory.open("rb") as ram:
                ram.seek(gki - RAM)
                if case == "no-gki":
                    if ram.read(64) != bytes(64):
                        raise ValueError("expected an absent kernel")
                elif hashlib.sha256(ram.read(kernel.stat().st_size)).hexdigest() != (
                        retention.kernel_digest if retention else kernel_profile(december)[0]):
                    raise ValueError("GKI bytes changed before handoff")
                if combined_image:
                    if any(ram.read(span - kernel.stat().st_size)):
                        raise ValueError("nonzero GKI tail")
                    length = (folder / "vm-signal.bin").stat().st_size
                    ram.seek(base + length - RAM)
                    if any(ram.read(OFFSET - length)):
                        raise ValueError("combined image gap changed")
                ram.seek(tree_addr - RAM)
                if ram.read(len(source)) != source:
                    raise ValueError("input tree changed")
                ram.seek(initrd_addr - RAM)
                if ram.read(len(initrd)) != initrd:
                    raise ValueError("initramfs or bootconfig changed")
                if copy:
                    ram.seek(VIRT - RAM)
                    if ram.read(len(GUARD)) != GUARD:
                        raise ValueError("former VM buffer changed")
                    ram.seek(output - RAM - len(GUARD))
                    if ram.read(len(GUARD)) != GUARD:
                        raise ValueError("leading guard changed")
                    workspace = ram.read(CAPACITY)
                    if ram.read(len(GUARD)) != GUARD or (stop and any(workspace)):
                        raise ValueError("unexpected workspace write")
                ram.seek(output - RAM)
                after = ram.read(min(CAPACITY, len(before) + 40) if copy else len(before))
            if not direct:
                board, finding = (2, 2**64-1) if copy or case == "wrong-board" else (0xe0, 3)
                if retention and case == "pt-conflict":
                    finding = 11
                if regs[19:23] != (tree_addr, el * 4, board, finding) or regs[24] != gki:
                    raise RuntimeError(f"unexpected entry registers {regs[19:25]}")
                if ask(f"z1,{bp:x},4") != "OK":
                    raise RuntimeError("cannot remove VM stop")
            if stop:
                if (not copy and after != before) or serial.stat().st_size:
                    raise ValueError("invalid slot changed the tree or started Linux")
                return {"result": "parked"}
            if regs[:4] != (output, 0, 0, 0):
                raise ValueError("unexpected GKI entry registers")
            if direct:
                if after != before:
                    raise ValueError("direct control modified the tree")
                expected = PLACEHOLDER
            else:
                expected = marker(token, el, board, finding, regs[23])
                if copy:
                    check_copy(folder, source, after, expected)
                else:
                    check_tree(before, after, expected)
            guest.stdin.write(b"$c#63")
            guest.stdin.flush()
            if retention:
                return retention.observe(folder, serial, guest, case, expected)
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and guest.poll() is None:
                text = serial.read_text(errors="replace")
                if "Kernel panic" in text or re.search(r"^VM .*\n", text, re.M):
                    error = PID_ERRORS.get(case)
                    check_serial(text, expected, error)
                    if error:
                        return {"result": "PID 1 rejected " + error}
                    return {"result": "unchanged placeholder" if direct else "matched entry registers",
                            "node": expected}
                time.sleep(0.05)
            raise RuntimeError("no PID 1 result")
        finally:
            timer.cancel()
            if guest.poll() is None:
                guest.kill()
            guest.wait()
            if serial.exists():
                serial.replace((retention.out if retention else out) / serial.name)


def run(core):
    kernel = ramoops_vm.OUT / "gki.Image"
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "signal.json"
    report.write_text('{"passed": false}\n')
    raw = kernel.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ramoops_vm.GKI:
        raise ValueError("expected the unmodified pinned Google GKI")
    hashes = json.loads((first_entry.OUT / "entry.json").read_text())["stock_inputs"]
    trees = [(first_entry.OUT / f"inputs/mp-{i}.dtb").read_bytes() for i in range(4)]
    if [hashlib.sha256(tree).hexdigest() for tree in trees] != hashes:
        raise ValueError("unexpected MP reference inputs")
    if any(len(tree) > CAPACITY - 40 for tree in trees):
        raise ValueError("VM workspace smaller than a merged factory tree plus marker")
    span = first_entry.boot_layout.arm64(raw)["memory_bytes"]
    if span - len(raw) < 512 << 10 or span % 4096:
        raise ValueError("expected space for isolated zero-fill overlap tests")
    reference = trees[0]
    results = {}
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        folder = Path(temp)
        for el in (1, 2):
            for case in (*COPY_CASES, "reference", "wrong-board", "direct", "absent", "duplicate", "nonempty"):
                token = secrets.token_hex(6)
                layout = prepare(folder, core, token, case, span)
                key = f"{case}-el{el}"
                print(key, flush=True)
                results[key] = exercise(folder, kernel, reference, layout, span, token, case, el)
                results[key]["placement"] = layout._asdict()
                results[key]["initrd_bytes"] = (folder / "initrd").stat().st_size
                results[key]["log_sha256"] = hashlib.sha256((OUT / f"{key}.log").read_bytes()).hexdigest()
    report.write_text(json.dumps(dict(passed=True, machine="QEMU virt", cases=results,
                                      kernel_sha256=ramoops_vm.GKI, kernel_memory_bytes=span,
                                      kernel_file_bytes=len(raw), xnu_boot_tested=False,
                                      workspace_bytes=CAPACITY, largest_factory_tree=max(map(len, trees)),
                                      physical_boot_ready=False), indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--edk2", type=Path, help="run the diskless QEMU fixture")
    mode.add_argument("--usb-check", action="store_true", help="only check visibility of Android DT root names")
    args = cli.parse_args()
    if args.usb_check:
        try:
            reader = phone_review.usb_reader(phone_review.usb_target())
            print(json.dumps(usb_visibility(reader), indent=2))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            cli.exit(1, "Cannot confirm Android device-tree visibility.\n")
    else:
        run(args.edk2.resolve())
