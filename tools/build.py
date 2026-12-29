"""Build host checks or a freestanding archive for a UniXNU board."""
import argparse
import os
import subprocess
from pathlib import Path

from adt_fixture import write_fixture
from profiles import ROOT, render


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("test", "arm64", "arm64e"))
    parser.add_argument("--adt", type=Path, help="test an augmented UniXNU tree")
    parser.add_argument("--link-test", action="store_true", help="check C++ calls with Darwin LLD")
    parser.add_argument("--with-handoff", action="store_true",
                        help="include the matching tools/virt.py early object in the link test")
    args = parser.parse_args()
    if args.with_handoff and not args.link_test:
        parser.error("--with-handoff requires --link-test")
    if args.link_test and args.target == "test":
        parser.error("--link-test requires an ARM target")
    if args.adt and args.target != "test":
        parser.error("--adt is only for the test target")
    if (ROOT / "src/boards.inc").read_text() != render():
        raise SystemExit("Board data changed. Run python tools/profiles.py and review the diff.")
    out = ROOT / "build" / args.target
    out.mkdir(exist_ok=True, parents=True)
    flags = ["-Iinclude", "-Wall", "-Wextra", "-Werror", "-Wconversion", "-O2"]
    cc = os.environ.get("CC", "gcc" if args.target == "test" else "clang")
    if args.target != "test":
        flags.extend([f"--target={args.target}-apple-ios17.0", "-ffreestanding",
                      "-fno-stack-protector", "-mgeneral-regs-only", "-mno-red-zone"])
    objects = []
    for name in ("boards", "probe", "fmt", "message", "xnu", "rc", "boot", "pixel", "phy", "adt", "tensor", "xnu_bus", "stallion"):
        obj = out / (name + ".o")
        run(cc, "-std=c11", *flags, "-c", "src/" + name + ".c", "-o", obj)
        objects.append(obj)
    if args.target == "test":
        write_fixture(out, args.adt)
        flags.extend(["-I", str(out)])
        for compiler, lang, std in [(cc, "c", "c11"), (os.environ.get("CXX", "g++"), "c++", "c++17")]:
            binary = out / (std + (".exe" if os.name == "nt" else ""))
            run(compiler, "-std=" + std, *flags, "-x", lang, "tests/test.c", "-x", "none",
                *objects, "-o", binary)
            run(binary)
    else:
        archive = out / "libExynosS5400Baseband.a"
        run(os.environ.get("AR", "llvm-ar"), "rcs", archive, *objects)
        print(archive)
        if args.link_test:
            # Keep stand-ins for XNU symbols out of the archive.
            extra = []
            if args.with_handoff:
                for name in ("StallionBoot", "StallionEarly"):
                    early = ROOT / "build/virt" / f"{name}-{args.target}.o"
                    if not early.is_file():
                        parser.error("run tools/virt.py to build the early objects first")
                    extra.append(early)
                flags.append("-DS5400_TEST_HANDOFF")
            caller = out / "link.o"
            run(os.environ.get("CXX", "clang++"), "-std=c++17", *flags, "-fno-exceptions",
                "-fno-rtti", "-c", "tests/link_xnu.cpp", "-o", caller)
            run(os.environ.get("LLD", "ld.lld.exe" if os.name == "nt" else "ld.lld"), "-flavor", "darwin", "-arch", args.target,
                "-platform_version", "ios", "17.0", "17.0", "-dylib", "-o", out / "check.dylib",
                caller, *extra, archive)


if __name__ == "__main__":
    main()
