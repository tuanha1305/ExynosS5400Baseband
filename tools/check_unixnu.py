"""Exercise the pinned UniXNU kernel profile without fetching or touching a phone."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from adt import ROOT
from xnu_inputs import prepare_arm64

UNIXNU = "8d507acef18c003e276199af3a72edecf27fa881"
XNU = "d8b80295118ef25ac3a784134bcf95cd8e88109f"
DEVICE = ROOT / "unixnu"


def run(*cmd, **opts):
    subprocess.run(cmd, check=True, **opts)


def read(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


def patch_check(xnu, series, d):
    # A shared, no-checkout clone keeps the source index and worktree intact.
    scratch = d / "source"
    run("git", "clone", "-q", "--shared", "--no-checkout", xnu, scratch)
    git = ["git", "-C", scratch, "-c", "core.autocrlf=false"]
    run(*git, "read-tree", XNU)
    for patch in series:
        run(*git, "apply", "--cached", "--whitespace=nowarn", patch)
    code = read(*git, "show", ":osfmk/arm/arm_init.c")
    before = code.index("stallion_original_args = args;")
    copied = code.index("const_boot_args = *args;")
    initialized = code.index("PE_init_platform(FALSE, args);")
    entered = code.index("s5400_stallion_kernel_entry(stallion_original_args);")
    if not before < copied < initialized < entered < code.index("arm_vm_init(xmaxmem, args);"):
        raise SystemExit("arm_init ordering mismatch")
    print(f"Applied {len(series)} patches to a temporary XNU index and checked arm_init order", flush=True)


def link_check(d, xnu, archive):
    prepare_arm64(d, xnu / "pexpert/gen/device_tree.c", xnu / "pexpert/pexpert/device_tree.h",
                  xnu / "pexpert/pexpert/arm64/boot.h")
    # These test-only runtime definitions are never packed in the device archive.
    flags = ["clang", "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-mno-red-zone",
             "-mgeneral-regs-only", "-fno-stack-protector", "-I", d, "-I", ROOT / "include",
             "-include", ROOT / "boot/compat.h", "-c"]
    run(*flags, d / "device_tree.c", "-o", d / "reader.o")
    run(*flags, ROOT / "tests/link_stallion.c", "-o", d / "caller.o")
    linker = shutil.which("ld.lld.exe" if os.name == "nt" else "ld.lld")
    if not linker:
        raise SystemExit("Darwin link check needs ld.lld")
    run(linker, "-flavor", "darwin", "-arch", "arm64", "-platform_version", "ios", "17.0", "17.0",
        "-dylib", "-undefined", "error", "-o", d / "caller.dylib",
        d / "caller.o", archive, d / "reader.o")
    print("Darwin ARM64 link with the pinned Apple SecureDT implementation passed")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--unixnu", type=Path, required=True)
    cli.add_argument("--xnu", type=Path, required=True)
    cli.add_argument("--out", type=Path, default=ROOT / "build/unixnu")
    cli.add_argument("--preflight", action="store_true", help="assemble the upstream tree on Linux or macOS")
    opts = cli.parse_args()
    upstream, xnu = opts.unixnu.resolve(), opts.xnu.resolve()
    for root, pin in ((upstream, UNIXNU), (xnu, XNU)):
        if read("git", "-C", root, "rev-parse", "HEAD") != pin:
            cli.error(f"expected {root} at {pin}")

    sys.path.insert(0, str(upstream / "scripts"))
    from unixnu import cli as driver, feeds, kernel, patches, tree
    args = driver.parser().parse_args(["defconfig", "stallion_defconfig", "-D", str(DEVICE),
                                       "--out", str(opts.out.resolve()),
                                       "--local-module", f"refer:xnu={xnu}"])
    ctx = driver.Context(args)
    driver.cmd_defconfig(ctx)
    modules = feeds.resolve(ctx)
    env = kernel.xnu_env(ctx)
    archive = ctx.tree / "build/stallion/libStallion.a"
    recipe = "device:scripts/build-stallion.py"
    if (ctx.name != "stallion" or ctx.board["os"]["xnu_revision"] != XNU or
            env["XNU_ARM64_16K_PAGES"] != "0" or Path(env["XNU_EXTRA_LD_ARCHIVES"]) != archive or
            env.get("XNU_CRYPTO_BOOTSTRAP") != "source" or env.get("XNU_NATIVE_AES") != "0" or
            not ctx.board["kernel"]["prelink"]["kernel"].endswith(".unstripped") or
            kernel.archive_plan(ctx).count(("script", recipe)) != 1):
        cli.error("inconsistent device configuration")
    if opts.preflight:
        tree.assemble(ctx, modules)
        kernel.preflight(ctx)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        patch_check(xnu, patches.plan(ctx, modules), d)
        run(sys.executable, DEVICE / "scripts/build-stallion.py", "--xnu", xnu, "--tree", ctx.tree,
            env={**os.environ, **env})
        link_check(d, xnu, archive)


if __name__ == "__main__":
    main()
