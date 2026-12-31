"""Cross-build the Stallion GOP probe and optional Mu SimpleFb VM fixture."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

if __package__:
    from . import android, inventory, peripherals, ram, stallion
else:
    import android, inventory, peripherals, ram, stallion

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "boot/uefi"
OUT = ROOT / "build/uefi"
SIMPLE_FB = "926136fbf45aef45fda9a18c797e21cc361c2dbe34003176eadf9e98034a05d6"


def display_profile(path=SOURCE / "StallionDisplay.dsc.inc"):
    values = {}
    for line in path.read_text(encoding="ascii").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r'gSiliciumPkgTokenSpaceGuid\.Pcd(\w+)\|("[\w ]+"|[0-9]+)', line)
        if not match or match[1] in values:
            raise ValueError(f"invalid or duplicate Stallion PCD: {line}")
        values[match[1]] = match[2]
    size = tuple(int(values.pop("FrameBuffer" + k, "0")) for k in ("Width", "Height", "ColorDepth"))
    if values != {
        "SmbiosSystemManufacturer": '"Google"', "SmbiosSystemRetailModel": '"stallion"',
        "SmbiosSystemModel": '"Pixel 10a"', "SmbiosSystemBoardModel": '"Pixel 10a"',
        "SmbiosSystemRetailSku": '"Pixel_10a_stallion"',
    } or size != (1080, 2424, 32):
        raise ValueError("unexpected Stallion MP identity or SimpleFb mode")
    return size


def check_tree(tree, size):
    touch = "/spi@111D0000/touchscreen@0"
    width, height, _ = size
    if (tree.text("/gs-drm-connector/panel@0", "compatible") != "google,gs-staea" or
            tree.text(touch, "compatible") != "focaltech,ts" or
            tree.cell(touch, "goog,display-resolution") != (width << 16 | height)):
        raise ValueError("Stallion MP panel or touch geometry differs from the profile")


def stock_display_handoff(tree):
    decon = "/drmdecon@19470000"
    if (tree.text(decon, "compatible") != "samsung,exynos-decon" or
            tree.text("/gs-drm-connector/panel@0", "label") != "google-staea"):
        raise ValueError("unexpected stock DECON or panel family")
    simple = []
    for node in tree.children("/chosen"):
        compat = tree.prop(node, "compatible", optional=True) or b""
        if b"simple-framebuffer" in compat.split(b"\0"):
            simple.append(node)
    return {"decon_memory_region_present": tree.prop(decon, "memory-region", optional=True) is not None,
            "simple_framebuffer_nodes": len(simple), "early_scanout_verified": False}


def check_inputs(folder, libfdt, size):
    prefix, ident, sha = inventory.TARGETS["stallion"]
    base = inventory.checked(folder / (prefix + "-zumapro-a1-ipop.dtb"), inventory.BASE)
    table = inventory.checked(folder / (prefix + "-dtbo.img"), sha)
    tree = inventory.Tree(libfdt, base, inventory.select_overlay(table, ident))
    stallion.validate(tree, 0)
    check_tree(tree, size)


def check_device(read, size):
    report = peripherals.collect(read)
    if tuple(report["display_pixels"]) != size[:2]:
        raise ValueError("physical display differs from the Stallion profile")
    if ram.collect(read)["build"] != report["build"]:
        raise ValueError("device changed between display and memory checks")
    print(f"Android {report['build']}, physical size, peripheral bindings and RAM topology match")


def build(core, size, mu=None, *, out=OUT, cp4a=False):
    width, height, depth = size
    inc = core / "MdePkg/Include"
    flags = ["--target=aarch64-pc-windows-msvc", "-std=c11", "-Os", "-ffreestanding",
             "-fno-stack-protector", "-mgeneral-regs-only", "-fshort-wchar",
             "-Wall", "-Wextra", "-Werror", "-I", inc, "-I", inc / "AArch64", "-I", SOURCE,
             f"-DSTALLION_WIDTH={width}", f"-DSTALLION_HEIGHT={height}"]
    name, src = "probe", SOURCE / "probe.c"
    if mu:
        pkg = mu / "Silicon/Silicium/SiliciumPkg"
        driver = pkg / "Drivers/SimpleFbDxe"
        data = (driver / "SimpleFb.c").read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != SIMPLE_FB:
            raise ValueError("expected SimpleFb.c from Trijal08/Mu-Silicium 213bce45")
        name, src = "fixture", ROOT / "tests/uefi.c"
        flags += ["-I", driver, "-I", pkg / "Include", "-I", core / "MdeModulePkg/Include",
                  "-I", core / "ArmPkg/Include", "-DMDEPKG_NDEBUG", "-Wno-unused-parameter",
                  "-Wno-unused-function", f"-D_PCD_VALUE_PcdFrameBufferWidth={width}",
                  f"-D_PCD_VALUE_PcdFrameBufferHeight={height}",
                  f"-D_PCD_VALUE_PcdFrameBufferColorDepth={depth}"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "stallion_ranges.inc").write_text(ram.header(cp4a=cp4a), encoding="ascii")
    flags += ["-I", out]
    obj, app = out / (name + ".obj"), out / (name + ".efi")
    subprocess.run([os.environ.get("CLANG", "clang"), *flags, "-c", src, "-o", obj], check=True)
    subprocess.run([os.environ.get("LLD", shutil.which("ld.lld") or "ld.lld"), "-flavor", "link", "/nodefaultlib",
                    "/entry:efi_main", "/machine:arm64", "/subsystem:efi_application",
                    "/out:" + str(app), obj], check=True)
    print(app)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True, help="Mu Basecore source tree")
    parser.add_argument("--mu", type=Path, help="also build the VM fixture from this Mu-Silicium tree")
    parser.add_argument("--inputs", type=Path, help="check the pinned MP DTB and overlay before building")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--device", action="store_true", help="also check the attached Android phone via ADB")
    args = parser.parse_args()
    try:
        size = display_profile()
        if args.inputs:
            check_inputs(args.inputs, args.libfdt, size)
            print("Pinned Stallion MP tree matches")
        if args.device:
            check_device(android.adb, size)
        build(args.edk2, size)
        if args.mu:
            build(args.edk2, size, args.mu)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
