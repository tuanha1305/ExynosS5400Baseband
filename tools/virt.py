"""Build and optionally execute the freestanding AArch64 Stallion handoff diagnostic."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from adt import ROOT
from handoff import VIRT, prepare
from stallion import MEMORY
from xnu_reader import prepare_headers

BOOT_SHA = "163109e86604a31d7c6f880b4c96bfdecfa110d737f48417adb8e6e5fce0773c"
OUT = ROOT / "build/virt"
BOOT = ROOT / "boot"
ELF = "stallion.elf"


def compile_guest(d, args):
    prepare_headers(d, args.source, args.header)
    for stub in ("pexpert/arm/consistent_debug.h", "pexpert/arm/protos.h", "sys/types.h"):
        (d / stub).parent.mkdir(parents=True, exist_ok=True)
        (d / stub).touch()
    raw = args.boot_header.read_bytes()
    if hashlib.sha256(raw).hexdigest() != BOOT_SHA:
        raise SystemExit("expected xnu-10063.141.1 pexpert/pexpert/arm64/boot.h")
    (d / "pexpert/arm64").mkdir()
    (d / "pexpert/arm64/boot.h").write_bytes(raw)
    memory = json.loads(MEMORY.read_text())
    if memory["bank"] != ["0x80000000", "0x80000000"] or len(memory["fixed"]) != 33:
        raise ValueError("unexpected Stallion memory profile")
    fixed = "".join(f"{{{int(a, 16):#x}, {int(n, 16):#x}}},\n"
                    for a, n in memory["fixed"].values())
    (d / "stallion-memory.inc").write_text(fixed, encoding="ascii")
    flags = ["clang", "--target=aarch64-none-elf", "-mgeneral-regs-only", "-mstrict-align",
             "-ffreestanding", "-fno-stack-protector", "-fno-pic", "-fno-unwind-tables",
             "-ffunction-sections", "-fdata-sections", "-O2", "-I", d, "-I", ROOT / "include",
             "-I", ROOT / "src", "-include", BOOT / "compat.h", "-std=gnu11"]
    for arch in ("arm64", "arm64e"):
        for src, name in (("stallion.c", "StallionBoot"), ("early.c", "StallionEarly")):
            subprocess.run(["clang", f"--target={arch}-apple-ios17.0", *flags[2:],
                            "-mno-red-zone", "-Wall", "-Wextra", "-Werror", "-Wconversion",
                            "-c", BOOT / src, "-o", OUT / f"{name}-{arch}.o"], check=True)
    objects = []
    for src in (d / "device_tree.c", ROOT / "src/adt.c", ROOT / "src/probe.c",
                BOOT / "stallion.c", BOOT / "early.c", BOOT / "virt.c"):
        obj = d / (src.stem + ".o")
        warnings = [] if src.parent == d else ["-Wall", "-Wextra", "-Werror", "-Wconversion"]
        subprocess.run([*flags, *warnings, "-c", src, "-o", obj], check=True)
        objects.append(obj)
    return objects


def link(d, objects, args, tree):
    (d / "args.bin").write_bytes(args)
    (d / "stallion.adt").write_bytes(tree)
    subprocess.run(["clang", "--target=aarch64-none-elf", "-c", BOOT / "virt.S", "-o", "entry.o"],
                   cwd=d, check=True)
    subprocess.run(["ld.lld.exe" if os.name == "nt" else "ld.lld", "-T", BOOT / "virt.ld", "--gc-sections", "entry.o", *objects,
                    "-o", ELF], cwd=d, check=True)


def run_guest(d, docker, expect):
    runner = []
    if docker:
        runner = ["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop=ALL",
                  "--mount", f"type=bind,source={d / ELF},target=/guest.elf,readonly", docker]
    result = subprocess.run([*runner, "qemu-system-aarch64", "-machine", "virt,gic-version=3",
                             "-cpu", "cortex-a57", "-m", "1280M", "-smp", "1", "-nodefaults",
                             "-display", "none", "-serial", "stdio", "-monitor", "none",
                             "-no-reboot", "-kernel", "/guest.elf" if docker else d / ELF],
                            timeout=20, check=True, stdout=subprocess.PIPE, text=True)
    print(result.stdout, end="")
    if expect.startswith("PASS:") and not all(marker in result.stdout for marker in (
            "GICv3: Group 1 enabled", "CNTV: 3 IRQs on INTID 27", "PL011: TX IRQ on INTID 33",
            "simulated Exynos TX and timeout passed")):
        raise SystemExit("guest skipped an interrupt or console test")
    if not result.stdout.endswith(expect + "\n"):
        raise SystemExit(f"guest did not reach {expect}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "header", "boot-header"):
        cli.add_argument("--" + flag, type=Path, required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="run native qemu-system-aarch64")
    mode.add_argument("--docker", metavar="IMAGE", help="run QEMU inside an existing image")
    opts = cli.parse_args()
    args, tree = prepare(VIRT)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as work:
        d = Path(work)
        objects = compile_guest(d, opts)
        link(d, objects, args, tree)
        if opts.run or opts.docker:
            run_guest(d, opts.docker, "PASS: stallion diagnostic, modem disabled")
        (OUT / ELF).write_bytes((d / ELF).read_bytes())
        (OUT / "args.bin").write_bytes(args)
        (OUT / "stallion.adt").write_bytes(tree)
        print(OUT / ELF)
        if opts.run or opts.docker:
            print("Negative tests (expected rejection)")
            bad = bytearray(args)
            bad[96] ^= 1
            link(d, objects, bad, tree)
            run_guest(d, opts.docker, "FAIL: boot_args")
            wrong = tree.replace(b"darwinboot-memory-size", b"invalidmem-memory-size")
            link(d, objects, args, wrong)
            run_guest(d, opts.docker, "FAIL: memory-map")
            wrong = tree.replace(b"google,stallion\0", b"google,invalid!\0")
            link(d, objects, args, wrong)
            run_guest(d, opts.docker, "FAIL: stallion platform")
            for name, expected, invalid in ((b"virtual-ppi", 11, 14), (b"reg-io-width", 4, 1)):
                original = struct.pack("<32sII", name, 4, expected)
                if tree.count(original) != 1:
                    raise ValueError(f"missing or ambiguous {name!r}")
                wrong = tree.replace(original, struct.pack("<32sII", name, 4, invalid))
                print("Rejecting invalid", name.decode())
                link(d, objects, args, wrong)
                run_guest(d, opts.docker, "FAIL: stallion platform")


if __name__ == "__main__":
    main()
