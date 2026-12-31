"""Diskless QEMU-only pre-Linux checkpoint and independent GKI recovery."""
import argparse
import json
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import threading
import time

from . import cp4a, cp4a_output, cp4a_runtime, debug_logs, efi_xnu, entry_screen
from . import entry_signal as signal, first_entry, inventory, ramoops, ramoops_vm, xnu_virt

OUT = cp4a.OUT / "early"
# Fixed QEMU virt addresses only. Never derive the output location from the capture.
ZONE, EXTENT, COOKIE = 0x5c000000, 4 << 20, 0x31454d56
CASES = ("review", "invalid-x0", "wrong-board", "no-cookie", "bad-guard",
         "occupied", "stale", "no-backend", "lost-header")
SKIP = (1 << 64) - 1


def record(token, el, board, layout, pmsg=False):
    if board not in (0x100, 0x80, 2):
        raise ValueError("unexpected entry finding")
    marker = signal.marker(token, el, board & 255, layout, board)
    text = f"UXNU-VME {marker}\n".encode("ascii")
    if pmsg:
        body = b"UXNU-VME\0" + marker.encode("ascii") + b"\0"
        text = struct.pack("<cHHHBHIIB", b"l", 19 + len(body), 0, 0, 0, 0, 0, 0, 4) + body
    return marker, struct.pack("<III", 0x43474244, len(text), len(text)) + text


def verify(text, expected, backend, *, malformed=False):
    events = [s for s in text.splitlines(keepends=True) if s.startswith("VM ")]
    result = "VM RECOVERED " + expected if expected else "VM NO RECORD"
    if malformed:
        if expected or not backend:
            raise ValueError("malformed control requires the pmsg reader")
        result = "VM BAD PMSG"
    registration = "pstore: Registered ramoops as persistent store backend"
    start, init = "Linux version ", "Run /init as init process"
    if (len(events) != 1 or events[0].rstrip("\r\n") != result or not events[0].endswith("\n") or
            text.count(start) != 1 or text.count(init) != 1 or text.count(registration) != int(backend) or
            not text.index(start) < text.index(init) < text.index(events[0]) or
            (backend and not text.index(start) < text.index(registration) < text.index(init)) or
            text.count("uvm-") != int(expected is not None) or
            "Kernel panic" in text or "UXNU-VM" in text):
        raise ValueError("unexpected collector sequence or marker")
    return bool(expected)


def prepare(folder, core, end, raw, machine, cmd, case, token, pmsg):
    first_entry.build(core, folder, cp4a=True, runtime_abl_end=end, vm_early_token=token, vm_pmsg=pmsg)
    symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    stop, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T vm_early_stop")]
    (folder / "review.dtb").write_bytes(raw)
    if case == "wrong-board":
        entry_screen.put(folder / "review.dtb", "s", "/", "model", "OTHER")
    subprocess.run([*cmd, "-machine", machine + ",dumpdtb=virt.dtb"], cwd=folder, check=True,
                   stderr=subprocess.DEVNULL)
    dt = folder / "virt.dtb"
    entry_screen.put(dt, "s", "/chosen", "bootargs", "console=ttyAMA0 panic=0 pci=off")
    size = (folder / "initrd").stat().st_size
    for key, address in (("start", signal.INITRD), ("end", signal.INITRD + size)):
        entry_screen.put(dt, "x", "/chosen", "linux,initrd-" + key, "0", f"{address:x}")
    cp4a_output.Retention.configure(folder, case, token)
    for name in ("collect.dtb", "reset.bin", "initrd", "review.dtb", "gki.Image"):
        if token.encode() in (folder / name).read_bytes():
            raise ValueError("token supplied to collector or input")
    return signal.PROBE + stop


def exercise(folder, core, end, raw, el, case, pmsg=False):
    machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
    cmd = ["qemu-system-aarch64", "-cpu", "max", "-m", "512M", "-nodefaults", "-display", "none",
           "-monitor", "none", "-nic", "none"]
    token = secrets.token_hex(6)
    stop = prepare(folder, core, end, raw, machine, cmd, case, token, pmsg)
    before = bytearray(signal.GUARD + bytes(EXTENT) + signal.GUARD)
    zone = ZONE - signal.RAM
    guard = len(signal.GUARD)
    offset = EXTENT // 2 if pmsg else 0
    position = guard + offset
    if pmsg:
        # An occupied console must survive even if the pmsg zone is empty.
        before[guard:position] = b"\xa6" * offset
    if case == "occupied":
        before[position:position+4] = b"BUSY"
    if case == "stale":
        old, prior = record(f"{int(token, 16) ^ 1:012x}", el, 0x80, 3, pmsg)
        before[position:position+len(prior)] = prior
    if case == "bad-guard":
        before[guard-1] = 0
    path = folder / "ram"
    with path.open("wb") as ram:
        ram.truncate(512 << 20)
        ram.seek(zone-guard)
        ram.write(before)
    serial = folder / "guest.log"
    serial.unlink(missing_ok=True)
    cmd += ["-machine", machine + ",memory-backend=guest", "-serial", "file:guest.log",
            "-object", "memory-backend-file,id=guest,mem-path=ram,size=512M,share=on",
            "-qmp", "unix:qmp,server=on,wait=off", "-S", "-gdb", "stdio",
            "-device", "loader,file=reset.bin,addr=0x40100000,force-raw=on,cpu-num=0"]
    for name, address in (("collect.dtb", 0x4b000000), ("gki.Image", signal.GKI),
                          ("vm-early.bin", signal.PROBE), ("review.dtb", signal.MP), ("initrd", signal.INITRD)):
        cmd += ["-device", f"loader,file={name},addr={address:#x},force-raw=on"]
    with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
        timer = threading.Timer(32, guest.kill)
        timer.start()
        try:
            def ask(command):
                return xnu_virt.packet(guest, command)

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("guest did not pause")
            cpu = bytearray.fromhex(ask("g"))
            pointer = 0 if case == "invalid-x0" else signal.MP
            struct.pack_into("<4Q", cpu, 0, pointer, 0, 0, 0)
            struct.pack_into("<Q", cpu, 28*8, 0 if case == "no-cookie" else COOKIE)
            struct.pack_into("<Q", cpu, 32*8, signal.PROBE)
            if ask("G" + cpu.hex()) != "OK" or ask(f"Z1,{stop:x},4") != "OK":
                raise RuntimeError("failed to set initial CPU state")
            if not ask("c").startswith(("T05", "S05")):
                raise RuntimeError("missing early stop")
            regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            board, layout = {"invalid-x0": (0x100, SKIP), "wrong-board": (2, SKIP)}.get(case, (0x80, 3))
            if (regs[32] != stop or regs[19:23] != (pointer, el*4, board, layout) or
                    regs[33] & 0x3cf != 0x3c1 + el*4 or serial.stat().st_size):
                raise ValueError("unexpected pre-Linux state")
            marker, payload = record(token, el, board, layout, pmsg)
            written = case not in ("no-cookie", "bad-guard", "occupied", "stale")
            if written:
                before[position:position+len(payload)] = payload
            with path.open("r+b") as ram:
                ram.seek(zone-guard)
                if ram.read(len(before)) != before:
                    raise ValueError("unexpected zone, record or guard change")
                if case == "lost-header":
                    ram.seek(zone + offset)
                    ram.write(bytes(12))
                elif case == "bad-length":
                    ram.seek(zone + offset + 12 + 1)
                    ram.write(b"\x3b")
                elif case == "replace-console":
                    ram.seek(zone)
                    ram.write(bytes(offset))
                    ram.seek(zone)
                    ram.write(struct.pack("<III", 0x43474244, 8, 8) + b"VM TEST\n")
            if ask(f"z1,{stop:x},4") != "OK":
                raise RuntimeError("failed to clear early breakpoint")
            # The first CPU path ends in WFE. Only a QMP reset enters the GKI.
            guest.stdin.write(b"$c#63")
            guest.stdin.flush()
            efi_xnu.qmp(folder, [{"execute": "system_reset"}])
            deadline = time.monotonic() + 23
            while time.monotonic() < deadline and guest.poll() is None:
                text = serial.read_text(errors="replace")
                if "Kernel panic" in text or re.search(r"(?m)^VM .*\n", text):
                    if case == "stale":
                        verify(text, old, True)
                        try:
                            verify(text, marker, True)
                        except ValueError:
                            return dict(written=False, recovered=False, first_kernel_started=False,
                                        stale_record_rejected=True)
                        raise ValueError("previous boot accepted as current")
                    recover = written and case not in ("no-backend", "lost-header", "bad-length")
                    got = verify(text, marker if recover else None, case != "no-backend",
                                 malformed=case == "bad-length")
                    return dict(written=written, recovered=got, first_kernel_started=False)
                time.sleep(0.05)
            raise RuntimeError("missing collector output")
        finally:
            timer.cancel()
            guest.kill()


def run(core, capture, library, pmsg=False):
    out = OUT / "pmsg" if pmsg else OUT
    out.mkdir(parents=True, exist_ok=True)
    report = out / "result.json"
    report.write_text('{"passed":false,"physical_boot_ready":false}\n')
    evidence = json.loads((capture / "runtime.json").read_text())
    raw = inventory.checked(capture / "handoff.dtb", evidence["dt_sha256"])
    tree = inventory.Tree.standalone(library, raw)
    end = cp4a_runtime.compare(tree, evidence)
    ramoops.profile(tree)
    debug_logs.profile(tree)
    gki = inventory.checked(capture.parent / "gki.Image", cp4a.GKI)
    cases = {}
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        (folder / "gki.Image").write_bytes(gki)
        subprocess.run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
                        "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
                        "-Wall", "-Wextra", "-Werror", "-DVM_RETAIN", "-DVM_EARLY_COLLECT",
                        *(["-DVM_PMSG"] if pmsg else []),
                        first_entry.ROOT / "tests/entry_signal_init.c", "-o", "init"], cwd=folder, check=True)
        (folder / "initrd").write_bytes(ramoops_vm.initrd((folder / "init").read_bytes(), proc=True))
        for el in (1, 2):
            for case in CASES + (("replace-console", "bad-length") if pmsg else ()):
                key = f"{case}-el{el}"
                print(key, flush=True)
                cases[key] = exercise(folder, core, end, raw, el, case, pmsg)
    result = dict(passed=True, cases=cases, physical_boot_ready=False, physical_retention_verified=False,
                  phone_memory_written=False, xnu_boot_tested=False, kernel_sha256=cp4a.GKI)
    if pmsg:
        result.update(channel="pmsg", android_logcat_verified=False)
    report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--pmsg", action="store_true", help="use the separate virt pmsg zone")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    run(args.edk2.resolve(), args.capture.resolve(), args.libfdt, args.pmsg)
