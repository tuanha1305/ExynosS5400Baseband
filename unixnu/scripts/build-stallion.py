"""UniXNU device archive builder. Run from the assembled kernel tree."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

DEVICE = Path(__file__).resolve().parents[1]
ROOT = DEVICE.parent
sys.path.insert(0, str(ROOT / "tools"))
from xnu_inputs import prepare_arm64


def build(tree, xnu):
    out = tree / "build/stallion"
    out.mkdir(parents=True, exist_ok=True)
    archive = out / "libStallion.a"
    cc = os.environ.get("CROSS_CLANG") or "clang"
    ar = shutil.which("llvm-ar") or ("ar" if sys.platform == "darwin" else None)
    if not ar:
        raise SystemExit("need llvm-ar or Apple ar for the Mach-O archive")
    if os.environ.get("XNU_NATIVE_VIRTIO_BLOCK") == "1":
        if Path(os.environ.get("UNIXNU_OS_PROFILE", "")).parent.name != "ipados-17.7.11-21H461":
            raise SystemExit("VirtIO bindings require 21H461")
        subprocess.run([sys.executable, tree / "scripts/build-software-aes-bindings.py"], cwd=tree, check=True)
        binding = out / "storage-bindings.o"
        subprocess.run([cc, "--target=arm64-apple-ios17.0", "-c", Path(__file__).with_name("storage-bindings.S"),
                        "-o", binding], check=True)
        subprocess.run([ar, "rcs", tree / "build/virtio-mmio-block/libVirtioMmioBlock.a", binding], check=True)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        d = Path(temp)
        prepare_arm64(d, xnu / "pexpert/gen/device_tree.c", xnu / "pexpert/pexpert/device_tree.h",
                      xnu / "pexpert/pexpert/arm64/boot.h")
        flags = [cc, "--target=arm64-apple-ios17.0", "-mgeneral-regs-only", "-mstrict-align",
                 "-ffreestanding", "-mno-red-zone", "-fno-stack-protector", "-fno-unwind-tables",
                 "-O2", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wconversion",
                 "-I", d, "-I", ROOT / "include", "-I", ROOT / "src"]
        objects = []
        for source in ("boot/stallion.c", "boot/early.c", "src/adt.c", "src/boards.c"):
            obj = d / (Path(source).stem + ".o")
            extra = ["-include", ROOT / "boot/compat.h"] if source == "boot/stallion.c" else []
            subprocess.run([*flags, *extra, "-c", ROOT / source, "-o", obj], check=True)
            objects.append(obj)
        subprocess.run([ar, "rcs", d / archive.name, *objects], check=True,
                       env=dict(os.environ, ZERO_AR_DATE="1"))
        (d / archive.name).replace(archive)
    print(archive)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--tree", type=Path, default=Path.cwd())
    cli.add_argument("--xnu", type=Path)
    args = cli.parse_args()
    if os.environ.get("XNU_ARM64_16K_PAGES", "0") != "0":
        sys.exit("stallion requires a 4 KiB kernel")
    if os.environ.get("UNIXNU_XNU_VERSION", "10063.141.1") != "10063.141.1":
        sys.exit("unsupported XNU version")
    build(args.tree.resolve(), (args.xnu or args.tree / "refer/xnu").resolve())
