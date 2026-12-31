"""Check CP4A entry output in QEMU virt with an independent post-reset reader."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from . import cp4a, cp4a_console, efi_xnu, entry_signal as signal, first_entry, inventory, ram, ramoops_vm

OUT = cp4a.OUT / "output"


def verify_log(text, case, expected):
    logged = cp4a_console.console_marker(text)
    if case == "direct":
        if expected != signal.PLACEHOLDER or logged is not None:
            raise ValueError("direct boot produced a diagnostic marker")
    elif logged != expected:
        raise ValueError("kernel message disagrees with entry registers")
    if any(line.startswith("VM ") and not line.endswith("\n") for line in text.splitlines(keepends=True)):
        raise ValueError("truncated VM event")
    lines = text.splitlines()
    events = [line for line in lines if line.startswith("VM ")]
    if case == "direct":
        required = ["VM FAIL unmarked"]
        boots = 1
    else:
        recovered = "VM NO RECORD" if case == "no-backend" else "VM RECOVERED " + expected
        required = ["VM NODE " + expected, recovered]
        boots = 2
    starts = [i for i, line in enumerate(lines) if "Linux version " in line]
    indices = [i for i, line in enumerate(lines) if line.startswith("VM ")]
    messages = [i for i, line in enumerate(lines) if cp4a_console.TAG in line]
    backend = "pstore: Registered ramoops as persistent store backend"
    registrations = [i for i, line in enumerate(lines) if backend in line]
    if events != required or len(starts) != boots or "Kernel panic" in text:
        raise ValueError("unexpected CP4A boot sequence or persistent marker")
    order = []
    for i in range(boots):
        order.append(starts[i])
        if case != "no-backend":
            if len(registrations) != boots:
                raise ValueError("missing or duplicate ramoops registration")
            order.append(registrations[i])
        if i == 0 and boots == 2:
            order.extend(messages)
        order.append(indices[i])
    if (case == "no-backend" and registrations) or order != sorted(set(order)):
        raise ValueError("inconsistent ramoops backend or boot order")
    return dict(boots=boots, marker_seen=boots == 2, recovered=boots == 2 and case != "no-backend")


class Retention:
    kernel_digest = cp4a.GKI
    out = OUT

    @staticmethod
    def configure(folder, case, token):
        # Keep the recovery DTB entirely separate from the mutable placeholder.
        dt = folder / "virt.dtb"
        if case != "no-backend":
            ramoops_vm.add_backend(dt)
        collect = folder / "collect.dtb"
        collect.write_bytes(dt.read_bytes())
        subprocess.run(["fdtput", "-c", collect, "/uxnu-collect"], check=True)
        if b"uvm-" in collect.read_bytes() or token.encode() in collect.read_bytes():
            raise ValueError("recovery tree already has a marker")
        subprocess.run(["clang", "--target=aarch64-none-elf", "-c", first_entry.ROOT / "tests/entry_output.S",
                        "-o", "reset.o"], cwd=folder, check=True)
        subprocess.run(["llvm-objcopy", "-O", "binary", "-j", ".text", "reset.o", "reset.bin"],
                       cwd=folder, check=True)
        if (folder / "reset.bin").stat().st_size != 28:
            raise ValueError("unexpected virtual reset entry size")
        (folder / "qmp").unlink(missing_ok=True)

    @staticmethod
    def observe(folder, serial, guest, case, expected):
        def wait(count):
            deadline = time.monotonic() + 15
            while guest.poll() is None and time.monotonic() < deadline:
                text = serial.read_text(errors="replace")
                lines = [s for s in text.splitlines(keepends=True) if s.startswith("VM ") and s.endswith("\n")]
                if len(lines) >= count or "Kernel panic" in text:
                    return text
                time.sleep(0.03)
            raise RuntimeError("no complete VM marker")

        text = wait(1)
        if case != "direct":
            signal.check_serial(text, expected)
            efi_xnu.qmp(folder, [{"execute": "system_reset"}])
            text = wait(2)
        result = verify_log(text, case, expected)
        if case != "direct":
            result["node"] = expected
        return result


def check_parked(folder, entry, info, el):
    # Compare the message against the register-only build on the exact same
    # input bytes. No marker is inserted into the offline diagnostic itself.
    match = cp4a_console.NODE.fullmatch(info["node"])
    if not match or int(match[2]) != el:
        raise ValueError("incorrect marker exception level")
    board, layout = int(match[3], 16), int(match[4], 16)
    if layout == 255:
        layout = (1 << 64) - 1
    first_entry.exercise(cp4a.OUT / "entry.Image", entry["parked"], folder / "mp.dtb",
                         signal.PROBE, el == 2, board, layout=layout)
    info["parked_registers_match"] = True


def run(core, kernel, observation):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "result.json"
    report.write_text('{"passed":false}\n')
    cp4a.validate_inputs(cp4a.OUT / "inputs")
    entry = json.loads((cp4a.OUT / "entry.json").read_text())
    screen = json.loads((cp4a.OUT / "vm-screen/screen.json").read_text())
    cp4a.verify_runs(entry, screen, (cp4a.OUT / "entry.Image").read_bytes())
    profile = cp4a.memory_map(json.loads(observation.read_text(encoding="utf-8-sig")))
    i = profile["selected_tree"]
    raw = inventory.checked(kernel, cp4a.GKI)
    span = cp4a.boot_layout.arm64(raw)["memory_bytes"]
    if span != 0x22c0000:
        raise ValueError("unexpected CP4A GKI extent")
    tree = inventory.checked(cp4a.OUT / f"inputs/mp-{i}.dtb", cp4a.TREES[i])
    results = {}
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp)
        for el in (1, 2):
            for case in ("reference", "pt-conflict", "wrong-board", "no-backend", "direct"):
                source = tree
                if case == "pt-conflict":
                    path = folder / "bad.dtb"
                    path.write_bytes(tree)
                    limit = ram.cp4a_secure()[1][1]
                    for key, addr in (("start", limit - 4096), ("end", limit)):
                        subprocess.run(["fdtput", "-tx", path, "/chosen", "linux,initrd-" + key,
                                        "0", f"{addr:x}"], check=True)
                    source = path.read_bytes()
                key = f"{case}-el{el}"
                print(key, flush=True)
                token = secrets.token_hex(6)
                layout = signal.prepare(folder, core, token, case, span, retain=True)
                info = signal.exercise(folder, kernel, source, layout, span, token, case, el, retention=Retention)
                if case != "direct":
                    check_parked(folder, entry, info, el)
                info["log_sha256"] = hashlib.sha256((OUT / (key + ".log")).read_bytes()).hexdigest()
                results[key] = info
    report.write_text(json.dumps(dict(passed=True, cases=results, kernel_sha256=cp4a.GKI, machine="QEMU virt",
                                      diagnostic_sha256=entry["sha256"],
                                      physical_boot_ready=False, physical_retention_verified=False,
                                      xnu_boot_tested=False), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--observation", type=Path, required=True)
    args = parser.parse_args()
    run(args.edk2.resolve(), args.kernel.resolve(), args.observation)
