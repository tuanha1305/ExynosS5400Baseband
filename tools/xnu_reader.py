"""Run the XNU 10063.141.1 SecureDT reader on a local augmented tree."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from adt import ROOT, MAX_TREE, PROFILES, parse

FILES = {
    "device_tree.c": "b77b874970a7930c646e957d89870cce68889ffa6035903bdc63994c8449f849",
    "pexpert/device_tree.h": "a558ceea1bfff5b5d381550db38cba482a6fe67096e2cab89073ab3c9ecb8ccf",
}
SUPPORT = """
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define __APPLE_API_PRIVATE 1
typedef uintptr_t vm_offset_t;
typedef size_t vm_size_t;
#define SECURITY_READ_ONLY_LATE(t) t
#define panic(...) abort()
#define kalloc_type(t, flags) malloc(sizeof(t))
#define kfree_type(t, ptr) free(ptr)
#define os_add3_overflow(a,b,c,out) (__builtin_add_overflow(a,b,out) || __builtin_add_overflow(*(out),c,out))
"""


def prepare_headers(d, source, header):
    for name in ("pexpert/protos.h", "pexpert/boot.h", "mach/mach_types.h", "mach/vm_types.h",
                 "mach/machine/vm_types.h", "kern/debug.h", "kern/kern_types.h", "kern/kalloc.h",
                 "libkern/kernel_mach_header.h", "os/overflow.h", "sys/appleapiopts.h"):
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).touch()
    for path, name in ((source, "device_tree.c"), (header, "pexpert/device_tree.h")):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != FILES[name]:
            raise SystemExit("expected unmodified xnu-10063.141.1 " + name)
        (d / name).write_bytes(raw)


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--source", type=Path, required=True, help="Apple pexpert/gen/device_tree.c")
    arg.add_argument("--header", type=Path, required=True, help="Apple pexpert/pexpert/device_tree.h")
    arg.add_argument("--board", required=True, choices=PROFILES)
    arg.add_argument("--expect-managed", action="store_true",
                     help="expect simulated startup instead of a disabled node")
    arg.add_argument("tree", type=Path)
    args = arg.parse_args()
    with args.tree.open("rb") as src:
        data = src.read(MAX_TREE + 1)
    parse(data)
    with tempfile.TemporaryDirectory() as work:
        d = Path(work)
        prepare_headers(d, args.source, args.header)
        (d / "host.h").write_text(SUPPORT, encoding="ascii")
        (d / "tree.adt").write_bytes(data)
        test = d / ("reader.exe" if os.name == "nt" else "reader")
        subprocess.run([os.environ.get("CC", "gcc"), "-std=c11", "-Iinclude", "-I", d,
                        "-include", d / "host.h", d / "device_tree.c", "tests/xnu_reader.c",
                        "src/adt.c", "src/boards.c", "src/probe.c", "src/rc.c", "src/xnu.c",
                        "src/pixel.c", "src/boot.c", "src/phy.c", "src/tensor.c", "src/xnu_bus.c", "src/stallion.c", "-o", test],
                       cwd=ROOT, check=True)
        mode = "managed" if args.expect_managed else "disabled"
        subprocess.run([test, d / "tree.adt", args.board, mode], check=True)


if __name__ == "__main__":
    main()
