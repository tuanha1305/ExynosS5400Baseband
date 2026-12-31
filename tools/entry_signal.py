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

if __package__:
    from . import first_entry, phone_review, ramoops_vm, xnu_virt
else:
    import first_entry
    import phone_review
    import ramoops_vm
    import xnu_virt


OUT = first_entry.OUT / "vm-signal"
PLACEHOLDER = "uvm-000000000000-0-00-00-000000"
# All placements below are exclusively QEMU virt addresses.
RAM, GKI, PROBE, MP, VIRT, INITRD = 0x40000000, 0x40200000, 0x44000000, 0x48000000, 0x4a000000, 0x4c000000
PID_ERRORS = {"wrong-cmdline": "cmdline", "wrong-bootconfig": "bootconfig"}
PARK_COPY = ("existing-node", "wrong-virt", "short-initrd", "aliased-initrd",
             "reserved-output", "reserved-gki", "reserved-initrd")
COPY_CASES = ("copy", *PID_ERRORS, *PARK_COPY)
CAPACITY, GUARD = 1 << 20, b"\xa5" * 4096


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


def add_bootconfig(archive, wrong=False):
    # Synthetic test key only. The Linux bootconfig trailer covers padded text.
    data = b'vmprobe.handoff = "preserved"\n\0'
    if wrong:
        data = data.replace(b"preserved", b"different")
    data += bytes(-(len(archive) + len(data)) % 4)
    return archive + data + struct.pack("<II", len(data), sum(data)) + b"#BOOTCONFIG\n"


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


def prepare(folder, core, token, case):
    copy = case in COPY_CASES
    subprocess.run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
                    "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
                    *(["-DVM_CHECK_BOOTCONFIG"] if copy else []),
                    "-Wall", "-Wextra", "-Werror", first_entry.ROOT / "tests/entry_signal_init.c",
                    "-o", "init"], cwd=folder, check=True)
    initrd = ramoops_vm.initrd((folder / "init").read_bytes(), proc=True)
    if copy:
        initrd = add_bootconfig(initrd, wrong=case == "wrong-bootconfig")
    if token.encode() in initrd or len(initrd) > 1 << 20:
        raise ValueError("unexpected initramfs")
    (folder / "initrd").write_bytes(initrd)
    first_entry.build(core, folder, signal_token=token, vm_initrd_bytes=len(initrd) if copy else None)
    symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    parked, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T parked")]
    return PROBE + parked


def exercise(folder, kernel, reference, parked, token, case, el):
    vm = ["qemu-system-aarch64", "-cpu", "max", "-m", "512M", "-nodefaults",
          "-display", "none", "-monitor", "none", "-nic", "none", "-no-reboot"]
    machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
    subprocess.run([*vm, "-machine", machine + ",dumpdtb=virt.dtb"], cwd=folder, check=True)

    def put(tree, *args):
        subprocess.run(["fdtput", *args[:1], tree, *args[1:]], cwd=folder, check=True)

    copy = case in COPY_CASES
    args = "console=ttyAMA0 earlycon=pl011,mmio32,0x9000000 panic=0 pci=off"
    if copy:
        args += " bootconfig vmprobe.input=original"
        if case == "wrong-cmdline":
            args += "-changed"
    put("virt.dtb", "-ts", "/chosen", "bootargs", args)
    initrd = (folder / "initrd").read_bytes()
    start = VIRT if case == "aliased-initrd" else INITRD
    end = start + len(initrd) - int(case == "short-initrd")
    for key, addr in (("start", start), ("end", end)):
        put("virt.dtb", "-tx", "/chosen", "linux,initrd-" + key, "0", f"{addr:x}")
    if case == "wrong-virt":
        put("virt.dtb", "-ts", "/", "compatible", "other")
    if case.startswith("reserved-"):
        addr = {"reserved-gki": GKI, "reserved-output": VIRT,
                "reserved-initrd": INITRD}[case]
        parent = "/reserved-memory"
        child = f"{parent}/test@{addr:x}"
        put("virt.dtb", "-cp", child)
        for key in ("#address-cells", "#size-cells"):
            put("virt.dtb", "-tx", parent, key, "2")
        put("virt.dtb", "-tx", parent, "ranges")
        put("virt.dtb", "-tx", child, "reg", "0", f"{addr:x}", "0", "1000")
    if (not copy and case != "absent") or case == "existing-node":
        put("virt.dtb", "-c", "/" + PLACEHOLDER)
    if case == "duplicate":
        put("virt.dtb", "-c", "/uvm-other")
    if case == "nonempty":
        put("virt.dtb", "-ts", "/" + PLACEHOLDER, "status", "okay")
    before = (folder / "virt.dtb").read_bytes()
    (folder / "mp.dtb").write_bytes(before if copy else reference)
    if case == "wrong-board":
        put("mp.dtb", "-ts", "/", "model", "OTHER")
    source = (folder / "mp.dtb").read_bytes()
    if token.encode() in before or len(before) > 1 << 20 or len(source) > 2 << 20:
        raise ValueError("invalid test inputs")
    stop = case in ("absent", "duplicate", "nonempty") or case in PARK_COPY
    direct = case == "direct"
    bp = parked if stop else GKI
    serial = folder / f"{case}-el{el}.log"
    memory = folder / "ram"
    with memory.open("wb") as ram:
        ram.truncate(512 << 20)
        if copy:
            ram.seek(VIRT - RAM - len(GUARD))
            ram.write(GUARD + bytes(CAPACITY) + GUARD)
    cmd = [*vm, "-machine", machine + ",memory-backend=guest",
           "-object", "memory-backend-file,id=guest,mem-path=ram,size=512M,share=on",
           "-serial", "file:" + serial.name, "-S", "-gdb", "stdio"]
    for file, addr in ((kernel, GKI), ("vm-signal.bin", PROBE), ("mp.dtb", MP),
                       ("virt.dtb", VIRT), ("initrd", INITRD)):
        if (direct and addr == PROBE) or (copy and addr == VIRT):
            continue
        cpu = ",cpu-num=0" if addr == (GKI if direct else PROBE) else ""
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
            struct.pack_into("<4Q", regs, 0, VIRT if direct else MP, 0, 0, 0)
            if ask("G" + regs.hex()) != "OK":
                raise RuntimeError("cannot supply guest DTB pointer")
            if not direct:
                if ask(f"Z1,{bp:x},4") != "OK" or not ask("c").startswith(("T05", "S05")):
                    raise RuntimeError("diagnostic did not reach the expected stop")
            regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if regs[32] != bp:
                raise RuntimeError("unexpected VM PC")
            with memory.open("rb") as ram:
                ram.seek(GKI - RAM)
                if hashlib.sha256(ram.read(kernel.stat().st_size)).hexdigest() != ramoops_vm.GKI:
                    raise ValueError("GKI bytes changed before handoff")
                ram.seek(MP - RAM)
                if ram.read(len(source)) != source:
                    raise ValueError("input tree changed")
                ram.seek(INITRD - RAM)
                if ram.read(len(initrd)) != initrd:
                    raise ValueError("initramfs or bootconfig changed")
                if copy:
                    ram.seek(VIRT - RAM - len(GUARD))
                    if ram.read(len(GUARD)) != GUARD:
                        raise ValueError("leading guard changed")
                    workspace = ram.read(CAPACITY)
                    if ram.read(len(GUARD)) != GUARD or (stop and any(workspace)):
                        raise ValueError("unexpected workspace write")
                ram.seek(VIRT - RAM)
                after = ram.read(len(before) + (40 if copy else 0))
            if not direct:
                board, layout = (2, 2**64-1) if copy or case == "wrong-board" else (0xe0, 3)
                if regs[19:23] != (MP, el * 4, board, layout):
                    raise RuntimeError(f"unexpected entry registers {regs[19:23]}")
                if ask(f"z1,{bp:x},4") != "OK":
                    raise RuntimeError("cannot remove VM stop")
            if stop:
                if (not copy and after != before) or serial.stat().st_size:
                    raise ValueError("invalid slot changed the tree or started Linux")
                return {"result": "parked"}
            if regs[:4] != (VIRT, 0, 0, 0):
                raise ValueError("unexpected GKI entry registers")
            if direct:
                if after != before:
                    raise ValueError("direct control modified the tree")
                expected = PLACEHOLDER
            else:
                expected = marker(token, el, board, layout, regs[23])
                if copy:
                    check_copy(folder, source, after, expected)
                else:
                    check_tree(before, after, expected)
            guest.stdin.write(b"$c#63")
            guest.stdin.flush()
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
                serial.replace(OUT / serial.name)


def run(core):
    kernel = ramoops_vm.OUT / "gki.Image"
    if hashlib.sha256(kernel.read_bytes()).hexdigest() != ramoops_vm.GKI:
        raise ValueError("expected the unmodified pinned Google GKI")
    reference = (first_entry.OUT / "inputs/mp-0.dtb").read_bytes()
    hashes = json.loads((first_entry.OUT / "entry.json").read_text())["stock_inputs"]
    if len(hashes) != 4 or hashlib.sha256(reference).hexdigest() != hashes[0]:
        raise ValueError("unexpected MP reference input")
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "signal.json"
    report.write_text('{"passed": false}\n')
    results = {}
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        folder = Path(temp)
        for el in (1, 2):
            for case in (*COPY_CASES, "reference", "wrong-board", "direct", "absent", "duplicate", "nonempty"):
                token = secrets.token_hex(6)
                parked = prepare(folder, core, token, case)
                key = f"{case}-el{el}"
                print(key, flush=True)
                results[key] = exercise(folder, kernel, reference, parked, token, case, el)
                results[key]["log_sha256"] = hashlib.sha256((OUT / f"{key}.log").read_bytes()).hexdigest()
    report.write_text(json.dumps(dict(passed=True, machine="QEMU virt", cases=results,
                                      kernel_sha256=ramoops_vm.GKI, xnu_boot_tested=False,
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
