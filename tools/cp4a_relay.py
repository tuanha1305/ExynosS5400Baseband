"""Offline CP4A Linux entry and privileged visibility experiment. No device transport."""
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

from . import boot_layout, cp4a, entry_handoff as handoff, entry_signal as signal
from . import first_entry, inventory, ramoops_vm, xnu_virt

OUT = cp4a.OUT / "relay"
CAPACITY = 0x110000
OFFSET = signal.OFFSET


def assemble(prefix, kernel, *, guarded_vm=False):
    digest, span = signal.kernel_profile(True)
    if guarded_vm:
        if (prefix[56:60] != b"QEMU" or
                struct.unpack_from("<3Q", prefix, 8) != (0, span + OFFSET, 10)):
            raise ValueError("expected guarded QEMU prefix")
    elif boot_layout.arm64(prefix)["memory_bytes"] != span + OFFSET:
        raise ValueError("invalid relay header")
    if (len(prefix) > OFFSET or len(prefix) < CAPACITY + 16384 or
            prefix[-16384:] != bytes(16384) or hashlib.sha256(kernel).hexdigest() != digest or
            boot_layout.arm64(kernel)["memory_bytes"] != span):
        raise ValueError("invalid relay extent or unpinned GKI")
    image = prefix.ljust(OFFSET, b"\0") + kernel.ljust(span, b"\0")
    if len(image) != span + OFFSET or (not guarded_vm and boot_layout.arm64(image)["memory_bytes"] != len(image)):
        raise ValueError("incomplete relay")
    return image


def check_log(text, token, el, entry):
    # Correlate privileged procfs output with a separately observed *VM* PC.
    # Do not turn a difference measured here into a physical placement rule.
    launch = "Run /init as init process"
    events = [s for s in text.splitlines() if s.startswith("ACCESS ")]
    if (len(events) != 4 or events[:2] != ["ACCESS raw-fdt", "ACCESS initrd"] or
            events[-1] != "ACCESS uid0" or text.count("Linux version ") != 1 or
            text.count(launch) != 1 or "Kernel panic" in text or not text.endswith("\n") or
            not text.index("Linux version ") < text.index(launch) < text.index("ACCESS raw-fdt")
            < text.index("ACCESS uid0") < text.find("\nVM ")):
        raise ValueError("missing or ambiguous privileged observations")
    match = re.fullmatch(r"ACCESS code ([a-f0-9]{8,16})-([a-f0-9]{8,16})", events[2])
    if not match:
        raise ValueError("invalid kernel resource")
    lo, hi = [int(s, 16) for s in match.groups()]
    if not entry <= lo <= hi < entry + signal.kernel_profile(True)[1]:
        raise ValueError("masked or unrelated code resource")
    if token:
        signal.check_serial(text, f"uxr-{token}-{el}-02-ff-000003")
    elif [s for s in text.splitlines() if s.startswith("VM ")] != ["VM NO NODE"]:
        raise ValueError("direct GKI unexpectedly inherited a marker")
    return dict(code_offset=lo-entry, code_bytes=hi-lo+1, raw_fdt=True, initrd_bounds=True,
                marker=bool(token), synthetic_bootconfig=True, uid=0)


def trace(cmd, folder, offsets, el):
    # Observe the Linux loader at reset without injecting registers, RAM or DTB.
    base = signal.GKI
    entry = base + (OFFSET if offsets else 0)
    with subprocess.Popen([*cmd, "-S", "-gdb", "stdio"], cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
        watchdog = threading.Timer(12, guest.kill)
        watchdog.start()
        try:
            def ask(command):
                return xnu_virt.packet(guest, command)

            def stop(pc):
                if (ask(f"Z1,{pc:x},4") != "OK" or not ask("c").startswith(("T05", "S05")) or
                        ask(f"z1,{pc:x},4") != "OK"):
                    raise RuntimeError("missed VM breakpoint")
                regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
                if (regs[32] != pc or regs[1:4] != (0, 0, 0) or regs[33] & 0x3cf != 0x3c1 + el*4 or
                        regs[0] & 7 or ask(f"m{regs[0]:x},4") != "d00dfeed"):
                    raise ValueError("unexpected Linux entry state")
                return regs

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("unexpected guest start")
            original = stop(base)
            if offsets:
                ready = stop(base + offsets["relay_ready"])
                if (ready[19:26] != (original[0], el*4, 2, handoff.SKIP, 3, entry, base) or
                        ready[0] != base + offsets["vm_tree"] or ready[4] != entry or
                        ready[31] != base + offsets["image_end"] or stop(entry)[:5] != ready[:5]):
                    raise ValueError("unexpected relay transition")
            return entry
        finally:
            watchdog.cancel()
            guest.kill()


def boot(folder, el, token=None, offsets=None):
    label = ("relay" if token else "direct") + f"-el{el}"
    log = OUT / (label + ".log")
    machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
    cmd = ["qemu-system-aarch64", "-machine", machine, "-cpu", "max", "-m", "512M",
           "-nodefaults", "-display", "none", "-monitor", "none", "-nic", "none", "-no-reboot",
           "-kernel", "review.bin" if token else "gki.Image", "-initrd", "initrd",
           "-append", "console=ttyAMA0 earlycon=pl011,mmio32,0x9000000 panic=0 pci=off "
                      "bootconfig vmprobe.input=original"]
    entry = trace([*cmd, "-serial", "none"], folder, offsets, el)
    # Independent run to PID 1, without a debugger.
    log.unlink(missing_ok=True)
    with subprocess.Popen([*cmd, "-serial", f"file:{log}"], cwd=folder) as guest:
        deadline = time.monotonic() + 20
        try:
            while guest.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
                if not log.exists():
                    continue
                text = log.read_text(errors="replace")
                if re.search(r"(?m)^VM .*\n", text):
                    return check_log(text, token, el, entry)
            raise RuntimeError(f"missing guest observation in {label}")
        finally:
            guest.kill()


def stopped(folder, image, rd, token, offsets):
    results = {}
    for i, digest in enumerate(cp4a.TREES):
        tree = inventory.checked(cp4a.OUT / f"inputs/mp-{i}.dtb", digest)
        cases = ["stock", "headless"]
        if i == 0:
            cases += ["synthetic", "moved", "wrong-board", "no-ramdisk", "stale", "stale-relay",
                      "kernel-tail", "ramdisk-end", "tree-conflict", "abl-base", "gap"]
        for case in cases:
            base = handoff.BASE + (32 << 20 if case == "moved" else 0)
            src, disk = handoff.configure(folder, tree, case, base, len(image), rd, december=True)
            if case == "headless":
                subprocess.run(["fdtput", "-r", folder / "input.dtb", handoff.screen.FB], check=True)
                src = (folder / "input.dtb").read_bytes()
            if case == "stale-relay":
                subprocess.run(["fdtput", "-c", folder / "input.dtb", "/uxr-stale"], check=True)
                src = (folder / "input.dtb").read_bytes()
            expected = "stale" if case == "stale-relay" else case
            for el in (1, 2):
                key = f"mp-{i}-{case}-el{el}"
                results[key] = handoff.exercise(folder, image, src, disk, expected, el, token, offsets,
                                                base, relay_capacity=CAPACITY)
    return results


def run(core, path):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "result.json"
    report.write_text('{"passed":false,"physical_boot_ready":false}\n')
    cp4a.validate_inputs(cp4a.OUT / "inputs")
    kernel = inventory.checked(path, cp4a.GKI)
    token = secrets.token_hex(6)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp)
        first_entry.build(core, folder, relay_token=token, cp4a=True)
        prefix = (folder / "relay-prefix.bin").read_bytes()
        image = assemble(prefix, kernel)
        (folder / "review.bin").write_bytes(image)
        (folder / "gki.Image").write_bytes(kernel)
        symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
        offsets = {s.split()[-1]: int(s.split()[0], 16) for s in symbols if len(s.split()) == 3}
        subprocess.run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
                        "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
                        "-Wall", "-Wextra", "-Werror", "-DRELAY_READER", "-DVM_CHECK_BOOTCONFIG",
                        first_entry.ROOT / "tests/entry_signal_init.c", "-o", "init"], cwd=folder, check=True)
        rd = signal.add_bootconfig(ramoops_vm.initrd((folder / "init").read_bytes(), proc=True))
        if token.encode() in rd:
            raise ValueError("marker present in guest input")
        (folder / "initrd").write_bytes(rd)
        runs = {}
        for el in (1, 2):
            direct = boot(folder, el)
            relay = boot(folder, el, token, offsets)
            if dict(direct, marker=True) != relay:
                raise ValueError("visibility or code position differs from direct GKI")
            runs[f"el{el}"] = dict(direct=direct, relay=relay)
            print(f"EL{el} direct and relay", relay, flush=True)
        cases = stopped(folder, image, rd, token, offsets)
        (OUT / "OFFLINE-ONLY-relay.Image").write_bytes(image)
    result = dict(passed=True, build=cp4a.BUILD, kernel_sha256=cp4a.GKI,
                  image_sha256=hashlib.sha256(image).hexdigest(), image_bytes=len(image),
                  virt=runs, stopped=cases, physical_boot_ready=False, phone_access_verified=False)
    report.write_text(json.dumps(result, indent=2) + "\n")
    print(len(cases), "stopped checks passed. QEMU only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    args = parser.parse_args()
    run(args.edk2.resolve(), args.kernel)
