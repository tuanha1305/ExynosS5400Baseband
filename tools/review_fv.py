"""Build a read-only Stallion diagnostic FV using the pinned Mu Basecore."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

if __package__:
    from . import dxe, inventory, ram, uefi
else:
    import dxe
    import inventory
    import ram
    import uefi


def build(core, out, *, cp4a=False):
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=core, text=True).strip() != dxe.BASECORE:
        raise ValueError("unexpected Mu Basecore revision")
    work = out / "review"
    pkg = work / "StallionPkg"
    pkg.mkdir(parents=True, exist_ok=True)
    (work / "Conf").mkdir(exist_ok=True)
    for name in ("Stallion.dsc", "Stallion.fdf", "StallionReview.inf", "ReviewApp.c", "Review.c", "Review.h"):
        shutil.copy(uefi.SOURCE / "StallionPkg" / name, pkg)
    for name in ("boot_fdt.h", "boot_fdt.c", "ranges.h", "display_ranges.h", "gop.h"):
        shutil.copy(uefi.SOURCE / name, pkg)
    (pkg / "stallion_ranges.inc").write_text(ram.header(cp4a=cp4a), encoding="ascii")
    width, height, _ = uefi.display_profile()
    (pkg / "Display.h").write_text(f"#define STALLION_WIDTH {width}\n#define STALLION_HEIGHT {height}\n")
    env = dict(os.environ, WORKSPACE=str(work), PACKAGES_PATH=str(core),
               EDK_TOOLS_PATH=str(core / "BaseTools"), PYTHON_COMMAND="python3")
    env["FDT_HEADERS"] = str(core / "MdePkg/Library/BaseFdtLib")
    with (out / "review.log").open("w") as log:
        subprocess.run(["bash", "-c", """
source "$EDK_TOOLS_PATH/BuildEnv" || exit 1
build -p StallionPkg/Stallion.dsc -a AARCH64 -t CLANGPDB -b RELEASE -n 4
"""], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    base = work / "Build/Stallion/RELEASE_CLANGPDB"
    app = base / "AARCH64/StallionReview.efi"
    fv = base / "FV/STALLION_REVIEW.Fv"
    if fv.read_bytes().count(app.read_bytes()) != 1:
        raise ValueError("missing or duplicate StallionReview application")
    for src in (app, fv):
        shutil.copy(src, out)
        print(out / src.name)


def check(core, inputs, library, out, *, cp4a=False):
    source = uefi.SOURCE
    dtc = core / "MdePkg/Library/BaseFdtLib/libfdt/libfdt"
    sources = ("fdt", "fdt_check", "fdt_ro", "fdt_rw", "fdt_wip")
    probe = out / "review-test"
    (out / "stallion_ranges.inc").write_text(ram.header(cp4a=cp4a), encoding="ascii")
    subprocess.run([os.environ.get("CLANG", "clang"), "-std=gnu11", "-I", dtc, "-I", source,
                    "-I", out, "-I", source / "StallionPkg", source / "boot_fdt.c", source / "StallionPkg/Review.c",
                    uefi.ROOT / "tests/stallion_review.c", *(dtc / f"{f}.c" for f in sources),
                    "-o", probe], check=True)
    if cp4a:
        for i in range(4):
            subprocess.run([probe], input=(inputs / f"mp-{i}.dtb").read_bytes(), check=True)
        return
    prefix, ident, sha = inventory.TARGETS["stallion"]
    base = inventory.checked(inputs / (prefix + "-zumapro-a1-ipop.dtb"), inventory.BASE)
    table = inventory.checked(inputs / (prefix + "-dtbo.img"), sha)
    tree = inventory.Tree(library, base, inventory.select_overlay(table, ident))
    subprocess.run([probe], input=bytes(tree.buf), check=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--edk2", type=Path, required=True)
    cli.add_argument("--inputs", type=Path, help="also test the pinned MP tree and bad resources")
    cli.add_argument("--libfdt", default="libfdt.so.1")
    args = cli.parse_args()
    build(args.edk2.resolve(), uefi.OUT)
    if args.inputs:
        check(args.edk2.resolve(), args.inputs, args.libfdt, uefi.OUT)
