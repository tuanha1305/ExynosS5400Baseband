"""Trace an unmodified Stallion ARM64 XNU executable in a single-core QEMU virt VM."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import threading

if __package__:
    from .handoff import NATIVE as RAM, prepare
else:
    from handoff import NATIVE as RAM, prepare

OUT = Path(__file__).resolve().parents[1] / "build/xnu-virt"
KERNEL = OUT.parent / "unixnu/stallion-native/kernel.macho"


def load_kernel(data):
    if len(data) < 32:
        raise ValueError("truncated Mach-O header")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    if size > len(data) - 32:
        raise ValueError("truncated Mach-O commands")
    if (magic, cpu, subtype, kind) != (0xfeedfacf, 0x100000c, 0, 2):
        raise ValueError("expected an ARM64 Mach-O executable")
    ram = bytearray(RAM.top - RAM.physical)
    segments = []
    entry = None
    at = 32
    for _ in range(count):
        if at + 8 > 32 + size:
            raise ValueError("truncated Mach-O command")
        cmd, length = struct.unpack_from("<II", data, at)
        if length < 8 or length % 8 or at + length > 32 + size:
            raise ValueError("invalid Mach-O commands")
        if cmd == 0x19:
            if length < 72 or length != 72 + struct.unpack_from("<I", data, at + 64)[0] * 80:
                raise ValueError("invalid segment command")
            va, mem, off, n, _, prot = struct.unpack_from("<QQQQII", data, at + 24)
            if n > mem or off + n > len(data):
                raise ValueError("bad file range")
            if mem:
                start = va - RAM.virtual
                end = start + mem
                if start < RAM.image - RAM.physical or end > RAM.args - RAM.physical:
                    raise ValueError("segment outside kernel window")
                if any(a < end and start < b for a, b, _, _ in segments):
                    raise ValueError("overlapping segments")
                ram[start:start + n] = data[off:off + n]
                segments.append((start, end, n, prot))
        elif cmd == 5:
            if length != 288 or entry is not None or struct.unpack_from("<II", data, at + 8) != (6, 68):
                raise ValueError("unexpected ARM64 thread state")
            entry = struct.unpack_from("<Q", data, at + 272)[0] - RAM.virtual
        at += length
    header = RAM.image - RAM.physical
    if ram[header:header + 32 + size] != data[:32 + size]:
        raise ValueError("missing Mach header at XNU image base")
    if (at != 32 + size or entry is None or entry % 4 or
            not any(prot & 4 and start <= entry and entry + 4 <= start + n for start, _, n, prot in segments)):
        raise ValueError("bad kernel entry")
    # ldr x0, literal; b entry; .quad boot_args_pa
    struct.pack_into("<IIQ", ram, 0, 0x58000040, 0x14000000 | ((entry - 4) // 4), RAM.args)
    return ram, RAM.physical + entry


def packet(p, cmd):
    data = cmd.encode()
    p.stdin.write(b"$" + data + b"#%02x" % (sum(data) & 255))
    p.stdin.flush()
    if p.stdout.read(2) != b"+$":
        raise RuntimeError("no QEMU reply to " + cmd)
    data = bytearray()
    while True:
        c = p.stdout.read(1)
        if not c or len(data) > 65536:
            raise RuntimeError("truncated QEMU reply")
        if c == b"#":
            break
        data.extend(c)
    if int(p.stdout.read(2), 16) != sum(data) & 255:
        raise RuntimeError("bad checksum")
    p.stdin.write(b"+")
    p.stdin.flush()
    return data.decode()


# Stop at function entry. A hit records execution, not successful return.
STEPS = (
    "entry", "_arm_init", "_PE_init_platform", "_SecureDTInit",
    "_s5400_stallion_kernel_entry", "_ml_parse_cpu_topology", "_arm_vm_init",
    "_pmap_bootstrap", "_PE_create_console", "_PE_init_cpu", "_machine_startup",
    "_kernel_bootstrap", "_vm_mem_bootstrap", "_machine_init", "_kernel_bootstrap_thread",
    "_PE_init_iokit", "_OSlibkernInit", "_corecrypto_kext_start", "_lockdown_mode_init",
    "_trust_cache_runtime_init",
)
PANICS = ("_panic", "_panic_with_options", "_Debugger")
RESULT = "_s5400_stallion_boot_result"
# enum s5400_result in include/S5400.h
BOARD_MISMATCH, DISABLED, NOT_READY = 2, 12, 13


def read_memory(ask, addr, size):
    data = bytearray()
    while size:
        n = min(size, 1024)
        block = ask(f"m{addr:x},{n:x}")
        if len(block) != n * 2:
            raise RuntimeError(f"QEMU could not read {n} bytes at {addr:#x}")
        data.extend(bytes.fromhex(block))
        addr += n
        size -= n
    return bytes(data)


def messages(ask, syms):
    # bsd/sys/msgbuf.h. Read the written prefix or rotate a wrapped ring.
    raw = read_memory(ask, syms["_msgbuf"], 24)
    magic, size, write, _, base = struct.unpack("<4IQ", raw)
    if magic != 0x63061 or not 0 < size <= 1 << 20 or write >= size or not base:
        raise RuntimeError("invalid XNU msgbuf")
    data = read_memory(ask, base, write)
    if read_memory(ask, base + write, 1) != b"\0":
        data = read_memory(ask, base + write, size - write) + data
    return data.decode("utf-8", errors="replace")


def trace(p, syms, mode, report):
    def ask(cmd):
        return packet(p, cmd)

    def breakpoint(op, addr):
        if ask(f"{op}1,{addr:x},4") != "OK":
            raise RuntimeError(f"breakpoint failed at {addr:#x}")

    if not ask("?").startswith(("T05", "S05")):
        raise RuntimeError("unexpected QEMU initial stop")
    points = {syms[name]: name for name in (*STEPS, *PANICS)}
    for addr in points:
        breakpoint("Z", addr)
    alias = RAM.virtual - RAM.physical
    expected_x0 = {"entry": RAM.args, "_arm_init": alias + RAM.args,
                   "_PE_init_platform": 0, "_SecureDTInit": alias + RAM.tree,
                   "_s5400_stallion_kernel_entry": alias + RAM.args}
    for expected in (*STEPS, "after checkpoint"):
        reason = ask("c")
        regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
        pc, pstate = regs[32:]
        name = points.pop(pc, "unexpected stop")
        report["events"].append({"name": name, "pc": hex(pc), "el": (pstate >> 2) & 3})
        if name in PANICS:
            detail = name
            if name == "_panic":
                detail = read_memory(ask, regs[0], 128).split(b"\0")[0].decode(errors="replace")
            report["panic"] = detail
            raise RuntimeError(f"{name} from {regs[30]:#x}: {detail}")
        if name != expected or not reason.startswith(("T05", "S05")) or (pstate >> 2) & 3 != 1:
            raise RuntimeError(f"expected {expected} at EL1, got {name} at {pc:#x} ({reason})")
        if name in expected_x0 and regs[0] != expected_x0[name]:
            raise RuntimeError(f"{name} x0 mismatch: {regs[0]:#x}")
        if name in ("_s5400_stallion_kernel_entry", "_arm_vm_init"):
            status = int.from_bytes(read_memory(ask, syms[RESULT], 4), "little")
            report["events"][-1]["board_result"] = status
            target = BOARD_MISMATCH if mode == "wrong-id" else DISABLED
            if status != (target if name == "_arm_vm_init" else NOT_READY):
                raise RuntimeError(f"unexpected board result {status} at {name}")
            if name == "_arm_vm_init" and mode == "wrong-id":
                return
        if name == STEPS[-1] and mode != "diagnose":
            return
        breakpoint("z", pc)
    raise RuntimeError("no diagnostic stop")


def guest(docker, path, syms, mode, report):
    runner = []
    if docker:
        runner = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop=ALL",
                  "--mount", f"type=bind,source={path},target=/ram.bin,readonly", docker,
                  "timeout", "-k", "2", "30"]
    cmd = [*runner, "qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max",
           "-m", "1280M", "-smp", "1", "-nodefaults", "-display", "none", "-monitor", "none",
           "-serial", "none", "-no-reboot", "-S", "-gdb", "stdio", "-device",
           f"loader,file={'/ram.bin' if docker else path},addr={RAM.physical:#x},cpu-num=0,force-raw=on"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        watchdog = threading.Timer(35, p.kill)
        watchdog.start()
        try:
            trace(p, syms, mode, report)
        finally:
            try:
                if any(e["name"] == "_kernel_bootstrap_thread" for e in report["events"]):
                    log = messages(lambda cmd: packet(p, cmd), syms)
                    (OUT / f"{mode}.log").write_text(log, encoding="utf-8")
                    report["provider_started"] = "corecrypto_kext_start completed successfully" in log
                    report["post_passed"] = "all tests PASSED" in log and "FIPSPOST_KEXT" in log
            finally:
                if p.poll() is None:
                    try:
                        p.stdin.write(b"$k#6b")
                        p.stdin.flush()
                        p.wait(timeout=4)
                    except (BrokenPipeError, subprocess.TimeoutExpired):
                        p.kill()
                watchdog.cancel()


def boot_image(data, negative):
    ram, entry = load_kernel(data)
    args, tree = prepare(RAM, guest=True)
    if negative:
        key = struct.pack("<32sII", b"loader-dtbo-id", 4, 0x61306)
        if tree.count(key) != 1:
            raise ValueError("missing or ambiguous overlay ID")
        tree = tree.replace(key, struct.pack("<32sII", b"loader-dtbo-id", 4, 0x60806))
    for addr, raw in ((RAM.args, args), (RAM.tree, tree)):
        off = addr - RAM.physical
        ram[off:off + len(raw)] = raw
    return ram, entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, default=KERNEL)
    parser.add_argument("--docker", metavar="IMAGE", help="run QEMU in the specified container image")
    parser.add_argument("--diagnose", action="store_true", help="continue past the checkpoint to the first panic")
    opts = parser.parse_args()
    data = opts.kernel.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    syms = {}
    for line in subprocess.check_output(["llvm-nm", "--defined-only", opts.kernel], text=True).splitlines():
        row = line.split()
        if len(row) == 3:
            syms[row[2]] = int(row[0], 16)
    missing = set((*STEPS[1:], *PANICS, RESULT, "_msgbuf")) - syms.keys()
    if missing:
        parser.error(f"missing kernel symbols: {sorted(missing)}")
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Kernel SHA-256 {digest}")
    for mode in (("diagnose",) if opts.diagnose else ("checkpoint", "wrong-id")):
        report = {"mode": mode, "sha256": digest, "events": [], "passed": False}
        (OUT / f"{mode}.log").unlink(missing_ok=True)
        try:
            ram, syms["entry"] = boot_image(data, mode == "wrong-id")
            with tempfile.TemporaryDirectory(dir=OUT) as tmp:
                path = Path(tmp) / "ram.bin"
                path.write_bytes(ram)
                guest(opts.docker, path, syms, mode, report)
            if mode == "checkpoint" and not (report.get("provider_started") and report.get("post_passed")):
                raise RuntimeError("missing provider startup or self-test log")
            report["passed"] = True
        except (RuntimeError, ValueError, OSError, struct.error) as err:
            report["error"] = str(err)
            raise SystemExit(f"{mode}: {err}") from err
        finally:
            (OUT / f"{mode}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            for e in report["events"]:
                result = f" result={e['board_result']}" if "board_result" in e else ""
                print(f"EL{e['el']} {e['pc']} {e['name']}{result}")
        print(f"PASS: {mode}")


if __name__ == "__main__":
    main()
