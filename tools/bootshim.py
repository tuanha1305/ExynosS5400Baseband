"""Build and run a QEMU-only BootShim to SEC DTB handoff test."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/bootshim"
MU_SHIM = "8ec7c54b5ab61423e3d41c17df3e2cba807e11fda5ca0955390bc79854bad067"
MU_ENTRY = "72459260db12c31fa940dc4436a500dc7674e2bfc692ca799ccfa28f17ebe5e7"
CC = os.environ.get("CLANG", "clang")
LD = os.environ.get("LLD", "ld.lld")
COPY = os.environ.get("OBJCOPY", "llvm-objcopy")


def checked(path, digest):
    text = path.read_text(encoding="ascii")
    if sha256(text.encode("ascii")).hexdigest() != digest:
        raise ValueError(f"unexpected Mu 213bce45 source: {path}")
    return text


def preserve_x0(source):
    # Save the Linux DTB argument before the first call. The pinned platform
    # helpers preserve x19. Keep the indirect call target separate from x0.
    for old, new in (
        ("ASM_FUNC (_ModuleEntryPoint)", "ASM_FUNC (_ModuleEntryPoint)\n  mov   x19, x0"),
        ("ldr   x0, =ASM_PFX (SecEntry)", "ldr   x16, =ASM_PFX (SecEntry)"),
        ("blr   x0", "mov   x0, x19\n  blr   x16"),
    ):
        if source.count(old) != 1:
            raise ValueError("unknown SEC entry sequence")
        source = source.replace(old, new)
    return source


def run(*args):
    subprocess.run(args, check=True, cwd=OUT)


def build(mu, core):
    shim = mu / "BootShim/BootShim.S"
    sec = mu / "Silicon/Silicium/SiliciumPkg/Sec/AArch64"
    platform = mu / "Silicon/Samsung/S5P9875Pkg/Library/PlatformSecLib/AArch64"
    entry = sec / "ModuleEntryPoint.S"
    checked(shim, MU_SHIM)
    updated = OUT / "StallionEntry.S"
    updated.write_text(preserve_x0(checked(entry, MU_ENTRY)), encoding="ascii")
    inc = core / "MdePkg/Include"
    lib = core / "MdePkg/Library"
    arm = lib / "ArmLib/AArch64"
    fdt = lib / "BaseFdtLib"
    dtc = fdt / "libfdt/libfdt"
    target = [CC, "--target=aarch64-none-elf", "-I", inc, "-I", inc / "AArch64"]
    asm = [*target, "-imacros", "Base.h", "-imacros", "Library/PcdLib.h",
           "-imacros", "Library/ArmLib.h", "-DASM_FUNCTION_REMOVE_IF_UNREFERENCED=",
           "-D_PCD_VALUE_PcdCPUCoresStackBase=0x43000000",
           "-D_PCD_VALUE_PcdCPUCorePrimaryStackSize=0x10000"]
    c = [*target, "-ffreestanding", "-fshort-wchar", "-Os", "-ffunction-sections",
         "-mgeneral-regs-only", "-I", fdt, "-I", dtc, "-I", ROOT / "boot/uefi"]
    objects = []
    for src in (sec / "Helper.S", platform / "PlatformHelper.S", arm / "ArmLibSupport.S",
                arm / "AArch64Support.S", fdt / "LibFdtWrapper.c",
                dtc / "fdt.c", dtc / "fdt_check.c", dtc / "fdt_ro.c",
                ROOT / "boot/uefi/boot_fdt.c", ROOT / "tests/bootshim.c"):
        flags = asm if src.suffix == ".S" else c
        if ROOT / "tests" in src.parents or ROOT / "boot" in src.parents:
            flags = [*flags, "-Wall", "-Wextra", "-Werror"]
        obj = src.stem + ".o"
        run(*flags, "-c", src, "-o", obj)
        objects.append(obj)

    # A flat VM payload substitutes for the firmware volume. Put the real
    # module entry at byte zero, and pad the copy length to 16 bytes.
    (OUT / "virt.ld").write_text("""
ENTRY(_ModuleEntryPoint)
SECTIONS {
  . = 0x42000000;
  .text : { KEEP(*(.text._ModuleEntryPoint)) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { *(.bss*) }
  ASSERT(SIZEOF(.bss) == 0, "test payload requires initialized data")
  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
""", encoding="ascii")
    for name, src in (("control", entry), ("capture", updated)):
        run(*asm, "-c", src, "-o", name + ".o")
        run(LD, "--gc-sections", "-T", "virt.ld", name + ".o", *objects, "-o", name + ".elf")
        run(COPY, "-O", "binary", name + ".elf", name + ".bin")
        data = (OUT / (name + ".bin")).read_bytes()
        data += bytes(-len(data) % 16)
        if not 0 < len(data) <= 0x100000:
            raise ValueError("unexpected VM payload size")
        run(*target, "-DREQUIRES_KERNEL_HEADER=1", "-DFD_BASE=0x42000000",
            f"-DFD_SIZE={len(data)}", "-c", shim, "-o", "shim.o")
        run(COPY, "-O", "binary", "shim.o", "shim.bin")
        (OUT / (name + ".Image")).write_bytes((OUT / "shim.bin").read_bytes() + data)


def exercise(name, image, dtb, expected, el2=False):
    machine = "virt,virtualization=on" if el2 else "virt"
    cmd = ["qemu-system-aarch64", "-machine", machine, "-cpu", "cortex-a72", "-m", "512M",
           "-nodefaults", "-display", "none", "-serial", "stdio", "-no-reboot",
           "-kernel", image + ".Image"]
    if dtb:
        cmd += ["-dtb", dtb]
    # The assembly spins after SecEntry returns. Bound every VM invocation.
    try:
        result = subprocess.run(cmd, cwd=OUT, stdout=subprocess.PIPE, timeout=2, check=True)
        output = result.stdout
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
    lines = output.decode("ascii", "replace").splitlines()
    expected = ["EL2" if el2 else "EL1", *expected]
    if lines != expected:
        raise ValueError(f"{name}: unexpected serial output {lines!r}")
    print(f"{name}: {lines[-1]}")


def check_reference(core, inputs, library):
    if __package__:
        from . import inventory
    else:
        import inventory
    prefix, ident, sha = inventory.TARGETS["stallion"]
    base = inventory.checked(inputs / (prefix + "-zumapro-a1-ipop.dtb"), inventory.BASE)
    table = inventory.checked(inputs / (prefix + "-dtbo.img"), sha)
    tree = inventory.Tree(library, base, inventory.select_overlay(table, ident))
    dtc = core / "MdePkg/Library/BaseFdtLib/libfdt/libfdt"
    sources = ("fdt", "fdt_check", "fdt_ro", "fdt_rw", "fdt_wip")
    run(CC, "-std=gnu11", "-I", dtc, "-I", ROOT / "boot/uefi", ROOT / "boot/uefi/boot_fdt.c",
        ROOT / "tests/boot_fdt.c", *(dtc / f"{name}.c" for name in sources), "-o", "check-reference")
    subprocess.run([OUT / "check-reference"], input=bytes(tree.buf), check=True, cwd=OUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mu", type=Path, required=True)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, help="also test the pinned Stallion MP DTB and overlay")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.inputs:
        check_reference(args.edk2.resolve(), args.inputs, args.libfdt)
    build(args.mu.resolve(), args.edk2.resolve())
    template = (ROOT / "tests/bootshim.dts").read_text()
    for name, text in (("panel", template), ("disabled", template.replace('"okay"', '"disabled"')),
                       ("short", template.replace("0x00b00000", "0x1000")),
                       ("pitch", template.replace("<4352>", "<1080>")),
                       ("missing", template.replace(" no-map;", ""))):
        (OUT / (name + ".dts")).write_text(text)
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", name + ".dtb", name + ".dts")
    memory = ["ram 40000000+20000000"]
    reservations = ["abl 51000000+1000", "pkvm 52000000+2000", "sec_dram 53000000+3000",
                    "sec_pt 54000000+4000"]
    display = ["fb 55000000+b00000", "x8r8g8b8 width=438 height=978 stride=1100", "FDT captured"]
    absent = ["no simple-framebuffer", "FDT captured"]
    exercise("original SEC", "control", "panel.dtb", ["CONTROL: x0 is SecEntry"])
    exercise("QEMU default tree", "capture", None, memory + absent)
    exercise("EL1", "capture", "panel.dtb", memory + reservations + display)
    exercise("EL2", "capture", "panel.dtb", memory + reservations + display, el2=True)
    exercise("disabled display", "capture", "disabled.dtb", memory + reservations + absent)
    for name in ("short", "pitch", "missing"):
        exercise(name, "capture", name + ".dtb", ["FDT rejected"])


if __name__ == "__main__":
    main()
