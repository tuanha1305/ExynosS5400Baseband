"""Build host checks or a freestanding archive for a UniXNU board."""
import argparse
import os
import subprocess

from profiles import ROOT, render


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("test", "arm64", "arm64e"))
    args = parser.parse_args()
    if (ROOT / "src/boards.inc").read_text() != render():
        raise SystemExit("Board data changed. Run python tools/profiles.py and review the diff.")
    out = ROOT / "build" / args.target
    out.mkdir(exist_ok=True, parents=True)
    flags = ["-Iinclude", "-Wall", "-Wextra", "-Werror", "-Wconversion", "-O2"]
    cc = os.environ.get("CC", "gcc" if args.target == "test" else "clang")
    if args.target != "test":
        flags.extend([f"--target={args.target}-apple-ios18.0", "-ffreestanding",
                      "-fno-stack-protector", "-mgeneral-regs-only", "-mno-red-zone"])
    objects = []
    for name in ("probe", "fmt", "message", "xnu", "rc", "boot", "pixel", "phy"):
        obj = out / (name + ".o")
        run(cc, "-std=c11", *flags, "-c", "src/" + name + ".c", "-o", obj)
        objects.append(obj)
    if args.target == "test":
        for compiler, lang, std in [(cc, "c", "c11"), (os.environ.get("CXX", "g++"), "c++", "c++17")]:
            binary = out / (std + (".exe" if os.name == "nt" else ""))
            run(compiler, "-std=" + std, *flags, "-x", lang, "tests/test.c", "-x", "none",
                *objects, "-o", binary)
            run(binary)
    else:
        archive = out / "libExynosS5400Baseband.a"
        run(os.environ.get("AR", "llvm-ar"), "rcs", archive, *objects)
        print(archive)


if __name__ == "__main__":
    main()
