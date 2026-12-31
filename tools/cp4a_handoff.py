"""Diskless CP4A handoff tests. Only QEMU virt trees reach the GKI."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import tempfile

from . import cp4a, entry_handoff, entry_signal as signal, handoff_image, inventory

OUT = cp4a.OUT / "vm-handoff"
LINUX = ("combined", "combined-moved", "wrong-fragment", "wrong-cmdline", "wrong-bootconfig")
PARK = ("short-initrd", "reserved-last", "reserved-gap", "reserved-tail", "existing-node")


def validate_board(board):
    if (board.get("passed") is not True or board.get("kernel_entered") is not False or
            board.get("physical_boot_ready") is not False or board.get("stock_inputs") != list(cp4a.TREES) or
            board.get("kernel_sha256") != cp4a.GKI or board.get("fixture_bytes") != signal.OFFSET + 0x22c0000 or
            board.get("host_tree_audit") != handoff_image.expected_audits() or
            board.get("cases") != handoff_image.expected_results()):
        raise ValueError("incomplete CP4A board stop evidence")


def check_virt(folder, key, info, token, el):
    case = key.rsplit("-el", 1)[0]
    data = (folder / (key + ".log")).read_bytes()
    if case in PARK:
        if info != {"result": "parked"} or data:
            raise ValueError("rejected case continued into Linux")
    else:
        text = data.decode("ascii", errors="replace")
        error = signal.PID_ERRORS.get(case)
        launch = "Run /init as init process"
        if (case not in LINUX or text.count(launch) != 1 or
                not 0 <= text.find("Linux version ") < text.find(launch) < text.find("\nVM ") or
                not text.endswith("\n")):
            raise ValueError("missing CP4A init launch")
        if error:
            if info != {"result": "PID 1 rejected " + error}:
                raise ValueError("missing PID 1 rejection")
        elif (info.get("result") != "matched entry registers" or
              not re.fullmatch(f"uvm-{token}-{el}-02-ff-[0-9a-f]{{6}}", info.get("node", ""))):
            raise ValueError("unexpected CP4A entry result")
        signal.check_serial(text, info.get("node"), error)
    return {**info, "log_sha256": hashlib.sha256(data).hexdigest()}


def run(core, library, kernel, observation):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "handoff.json"
    report.write_text('{"passed":false}\n')
    cp4a.validate_inputs(cp4a.OUT / "inputs")
    record = json.loads(observation.read_text(encoding="utf-8-sig"))
    cp4a.validate_observation(record)
    lo, hi = record["initrd"]
    extent = hi - lo  # Never transfer a phone address into the VM.
    raw = inventory.checked(kernel, cp4a.GKI)
    span = cp4a.boot_layout.arm64(raw)["memory_bytes"]
    if span != signal.kernel_profile(True)[1] or span - len(raw) < 4096:
        raise ValueError("unexpected CP4A GKI")
    trees = [inventory.checked(cp4a.OUT / f"inputs/mp-{i}.dtb", digest)
             for i, digest in enumerate(cp4a.TREES)]
    board = entry_handoff.review(core, library, trees, raw, OUT, cp4a_extent=extent)
    validate_board(board)
    virt = {}
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp)
        for el in (1, 2):
            for case in (*LINUX, *PARK):
                key = f"{case}-el{el}"
                print(key, flush=True)
                token = secrets.token_hex(6)
                layout = signal.prepare(folder, core, token, case, span, cp4a_extent=extent)
                if (folder / "initrd").stat().st_size != extent:
                    raise ValueError("initrd extent changed")
                info = signal.exercise(folder, kernel, None, layout, span, token, case, el,
                                       december=True, out=OUT)
                virt[key] = check_virt(OUT, key, info, token, el)
    result = dict(passed=True, build=cp4a.BUILD, machine="QEMU virt", board=board, virt=virt,
                  kernel_sha256=cp4a.GKI, kernel_memory_bytes=span, initrd_bytes=extent,
                  synthetic_ramdisks=True, bootconfig_recovered=False, android_boot_tested=False,
                  xnu_boot_tested=False, physical_boot_ready=False)
    report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--edk2", type=Path, required=True)
    cli.add_argument("--libfdt", default="libfdt.so.1")
    cli.add_argument("--kernel", type=Path, required=True)
    cli.add_argument("--observation", type=Path, required=True)
    args = cli.parse_args()
    run(args.edk2.resolve(), args.libfdt, args.kernel.resolve(), args.observation)
