"""Build and run a QEMU-only BootShim to SEC DTB handoff test."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess

if __package__:
    from . import bds, dxe, mu_sec, ramfb
else:
    import bds
    import dxe
    import mu_sec
    import ramfb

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


def check_map_config(flags, source):
    # Cross-compile a synthetic >4 GiB heap and ensure invalid placements
    # fail in MemoryMapLib itself, before the VM starts.
    token = "_PCD_VALUE_PcdStallionHeapBase"
    for base, expected in (("0x100200000ULL", None), ("0", "invalid HEAP_BASE"),
                           ("0x44000001", "invalid HEAP_BASE"),
                           ("0x43000000", "STACK_BASE overlaps HEAP_BASE"),
                           ("0xfffffffffffff000ULL", "invalid HEAP_BASE")):
        check = subprocess.run([*flags, "-U" + token, f"-D{token}={base}", "-fsyntax-only", source],
                               cwd=OUT, capture_output=True, text=True)
        if expected is None:
            check.check_returncode()
        elif not check.returncode or expected not in check.stderr:
            raise ValueError(f"unexpected heap check for {base}: {check.stderr}")
    print("MemoryMapLib: high address and four invalid heap placements checked")


def build(mu, core, guest="capture"):
    with_dxe = guest != "capture"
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
    mmu = core / "UefiCpuPkg/Library/ArmMmuLib"
    memory_map = ROOT / "boot/uefi/StallionPkg/Library/MemoryMapLib/MemoryMapLib.c"
    target = [CC, "--target=aarch64-none-elf", "-I", inc, "-I", inc / "AArch64"]
    stack = ["-D_PCD_VALUE_PcdCPUCoresStackBase=0x43000000",
             "-D_PCD_VALUE_PcdCPUCorePrimaryStackSize=0x10000"]
    asm = [*target, "-imacros", "Base.h", "-imacros", "Library/PcdLib.h",
           "-imacros", "Library/ArmLib.h", "-DASM_FUNCTION_REMOVE_IF_UNREFERENCED=", *stack]
    c = [*target, "-ffreestanding", "-fshort-wchar", "-Os", "-ffunction-sections",
         "-mgeneral-regs-only", "-I", fdt, "-I", dtc, "-I", ROOT / "boot/uefi"]
    pkg = sec.parent.parent
    mem = pkg / "Library/MemoryInitPeiLib/MemoryInitPei.c"
    (OUT / "Sec.c").write_text(mu_sec.sec_source(checked(sec.parent / "Sec.c", mu_sec.SEC_SHA)))
    (OUT / "MemoryInitPei.c").write_text(mu_sec.memory_source(checked(mem, mu_sec.MEMORY_SHA)))
    c += [*stack, "-include", "PiPei.h", "-DMDEPKG_NDEBUG", "-I", sec.parent, "-I", pkg / "Include",
          "-I", mmu, "-D_PCD_VALUE_PcdSerialRegisterBase=0x09000000",
          "-D_PCD_VALUE_PcdStallionHeapBase=0x44000000", f"-D_PCD_VALUE_PcdStallionHeapSize={dxe.heap_size(guest):#x}",
          "-DSTALLION_DTB_START=0x40000000", f"-DSTALLION_DTB_END={0x40000000 + dxe.ram_size(guest):#x}",
          "-D_PCD_VALUE_PcdFdBaseAddress=0x42000000", "-D_PCD_VALUE_PcdFdSize=0x100000",
          "-D_PCD_VALUE_PcdSystemMemoryBase=0x40000000", "-D_PCD_GET_MODE_8_PcdPrePiCpuIoSize=16",
          "-D_PCD_GET_MODE_BOOL_PcdPrePiProduceMemoryTypeInformationHob=0"]
    for package in ("ArmPkg", "EmbeddedPkg", "ArmPlatformPkg", "MdeModulePkg", "UefiCpuPkg"):
        c += ["-I", core / package / "Include"]
    for pool in ("ACPIReclaimMemory", "ACPIMemoryNVS", "ReservedMemoryType",
                 "RuntimeServicesData", "RuntimeServicesCode"):
        c.append("-D_PCD_GET_MODE_32_PcdMemoryTypeEfi" + pool + "=0")
    # Also compile the integration as ARM64 COFF without the QEMU stop hook.
    # These objects use test PCDs and are never packaged as firmware.
    coff = [CC, "--target=aarch64-pc-windows-msvc", *c[2:]]
    for src in (memory_map, OUT / "Sec.c", OUT / "MemoryInitPei.c", ROOT / "boot/uefi/boot_fdt.c",
                ROOT / "boot/uefi/sec_fdt.c"):
        run(*coff, "-c", src, "-o", src.stem + ".obj")
    check_map_config(coff, memory_map)
    # Normally supplied by EDK II AutoGen for the MMU library constructor.
    (OUT / "MmuAutoGen.h").write_text("extern EFI_GUID gArmMmuReplaceLiveTranslationEntryFuncGuid;\n")
    if guest in dxe.LOADER_MODES:
        for flags in ([], ["-DSTALLION_QEMU_XNU"]):
            run(CC, "-std=c11", "-fshort-wchar", "-I", inc, "-I", inc / "X64", *flags,
                ROOT / "tests/loader_map.c", "-o", "check-map")
            run("./check-map")
        print("Loader: padded descriptors and ownership checks passed")
    if with_dxe:
        payload, defines, data_start, offset = dxe.build(core, OUT, guest)
        c.extend(defines)
        if guest in dxe.DISPLAY_MODES:
            c.extend(["-I", ROOT / "tests/dxe"])
    objects = []
    for src in (sec / "Helper.S", platform / "PlatformHelper.S", arm / "ArmLibSupport.S",
                arm / "AArch64Support.S", arm / "AArch64Lib.c", lib / "ArmLib/ArmLib.c",
                core / "ArmPkg/Library/ArmCacheMaintenanceLib/ArmCacheMaintenanceLib.c",
                core / "EmbeddedPkg/Library/PrePiMemoryAllocationLib/MemoryAllocationLib.c",
                core / "MdeModulePkg/Library/BaseSortLib/BaseSortLib.c", lib / "BaseLib/QuickSort.c",
                lib / "BaseLib/LShiftU64.c", lib / "BaseLib/Math64.c",
                mmu / "AArch64/ArmMmuLibCore.c", mmu / "AArch64/ArmMmuLibReplaceEntry.S",
                memory_map, fdt / "LibFdtWrapper.c",
                dtc / "fdt.c", dtc / "fdt_check.c", dtc / "fdt_ro.c",
                ROOT / "boot/uefi/boot_fdt.c", ROOT / "boot/uefi/sec_fdt.c",
                core / "EmbeddedPkg/Library/PrePiHobLib/Hob.c",
                core / "ArmPlatformPkg/Library/PrePiHobListPointerLib/PrePiHobListPointer.c",
                pkg / "Library/MemoryMapHelperLib/MemoryMapHelper.c", OUT / "MemoryInitPei.c"):
        flags = asm if src.suffix == ".S" else c
        if src.name == "ArmMmuLibCore.c":
            flags = [*flags, "-include", "MmuAutoGen.h"]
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
        flags = ["-DSTALLION_CONTROL"] if name == "control" else []
        run(*c, *flags, "-Wall", "-Wextra", "-Werror", "-c", ROOT / "tests/bootshim.c", "-o", "vm.o")
        extra = []
        if name == "capture":
            run(*c, "-DSTALLION_QEMU", "-c", "Sec.c", "-o", "Sec.o")
            extra.append("Sec.o")
        run(LD, "--gc-sections", "-T", "virt.ld", name + ".o", "vm.o", *extra,
            *objects, "-o", name + ".elf")
        run(COPY, "-O", "binary", name + ".elf", name + ".bin")
        data = (OUT / (name + ".bin")).read_bytes()
        if with_dxe and name == "capture":
            if len(data) > offset:
                raise ValueError("SEC overlaps DXE payload")
            data = data.ljust(offset, b"\0") + payload
            name = guest
        data += bytes(-len(data) % 16)
        if not 0 < len(data) <= 0x100000:
            raise ValueError("unexpected VM payload size")
        run(*target, "-DREQUIRES_KERNEL_HEADER=1", "-DFD_BASE=0x42000000",
            f"-DFD_SIZE={len(data)}", "-c", shim, "-o", "shim.o")
        run(COPY, "-O", "binary", "shim.o", "shim.bin")
        (OUT / (name + ".Image")).write_bytes((OUT / "shim.bin").read_bytes() + data)
    return data_start if with_dxe else None


def exercise(name, image, dtb, expected, el2=False, display=True, disk="boot"):
    devices = image in dxe.DISPLAY_MODES
    machine = "virt,virtualization=on" if el2 else "virt"
    if devices:
        machine += ",gic-version=2"
    cmd = ["qemu-system-aarch64", "-machine", machine, "-cpu", "cortex-a72", "-m",
           f"{dxe.ram_size(image) >> 20}M",
           "-nodefaults", "-display", "none", "-serial", "stdio", "-no-reboot",
           "-kernel", image + ".Image"]
    if dtb:
        cmd += ["-dtb", dtb]
    if image in dxe.DISK_MODES:
        cmd += bds.loader(disk, image)
    if devices and display:
        cmd += ["-device", "ramfb"]
    if devices and display and dtb == "panel.dtb" and disk == "boot":
        ready = {"bds": bds.RETURNED, "loader": bds.HANDOFF,
                 "payload": bds.verified(el2)}.get(image, ramfb.READY)
        output = ramfb.capture(cmd, OUT, el2, ready=ready, guest=image)
    else:
        # The diagnostic spins at its last checkpoint. Bound every VM invocation.
        try:
            result = subprocess.run(cmd, cwd=OUT, stdout=subprocess.PIPE, timeout=2, check=True)
            output = result.stdout
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout or b""
    lines = output.decode("ascii", "replace").splitlines()
    expected = ["EL2" if el2 else "EL1", *expected]
    if expected[-1] == "FDT HOB captured":
        expected.insert(1, "MMU active, mappings and RAM verified")
        expected.insert(2, "PEIM rejected out-of-bank heap")
        if image in ("dxe", *dxe.VOLUME_MODES):
            panel = "no panel" if "no simple-framebuffer" in expected else "panel"
            expected += ["DXE Core late init", f"DXE HOB {panel}", "DXE Boot Services verified"]
            if image == "fv":
                expected += ["FV provider installed", f"FV consumer {panel}", "DXE dispatch verified"]
            elif image in dxe.DISK_MODES:
                expected += bds.trace(disk, display, ramfb.READY, image, el2)
            elif image == "platform":
                if display:
                    expected += ["Platform driver ready", "CPU interrupts enabled",
                                 "Timer callbacks verified", ramfb.READY]
                else:
                    expected.append("ramfb unavailable")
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


def check_initrd(template, success):
    # These are incoming Linux DTB properties, independent of any XNU md0.
    # Use byte-granular endpoints so a rounded-down tail cannot hide a collision.
    for name, start, end, result in (
        ("adjacent", "0 0x43fff000", "0 0x44000000", success),
        ("short", "0x49000000", "0x49001001", success),
        ("dtb", "0x48000000", "0x48001001", ["map rejected"]),
        ("heap", "0 0x44000000", "0 0x44001000", ["map rejected"]),
        ("tail", "0 0x43fff000", "0 0x44000001", ["map rejected"]),
        ("stack", "0x43000000", "0x43000001", ["map rejected"]),
        ("firmware", "0 0x42000000", "0 0x42001000", ["map rejected"]),
        ("reserved", "0 0x51000000", "0 0x51000001", ["map rejected"]),
        ("display", "0 0x55000000", "0 0x55000001", ["map rejected"]),
        ("outside", "1 0x44000000", "1 0x44100000", ["map rejected"]),
        ("absent-end", "0 0x48000000", None, ["FDT rejected"]),
        ("absent-start", None, "0 0x48001000", ["FDT rejected"]),
        ("mixed", "0 0x48000000", "0x48001000", ["FDT rejected"]),
        ("wide", "0 0 0x48000000", "0 0 0x48001000", ["FDT rejected"]),
        ("empty", "0 0x48000000", "0 0x48000000", ["FDT rejected"]),
        ("reversed", "0x48001000", "0x48000000", ["FDT rejected"]),
    ):
        props = "".join(f"linux,initrd-{k} = <{v}>;" for k, v in (("start", start), ("end", end)) if v)
        (OUT / "initrd.dts").write_text(template.replace("chosen {", "chosen { " + props))
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", "initrd.dtb", "initrd.dts")
        for el2 in (False, True):
            exercise(f"initrd {name} EL{2 if el2 else 1}", "capture", "initrd.dtb", result, el2=el2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mu", type=Path, required=True)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, help="also test the pinned Stallion MP DTB and overlay")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--dxe", action="store_true", help="enter the Mu DXE Core in QEMU")
    parser.add_argument("--fv", action="store_true", help="dispatch two DXE drivers from a QEMU firmware volume")
    parser.add_argument("--platform", action="store_true", help="run the ARM CPU, GIC, timer and QEMU ramfb GOP")
    parser.add_argument("--bds", action="store_true", help="boot a separate BOOTAA64.EFI from a QEMU FAT disk")
    parser.add_argument("--loader", action="store_true", help="exit Boot Services and verify the ARM64 handoff")
    parser.add_argument("--payload", action="store_true", help="load and enter a separate ARM64 Mach-O diagnostic")
    parser.add_argument("--xnu", action="store_true", help="build the EL1/GICv3 firmware for xnu_virt.py --efi")
    args = parser.parse_args()
    guest = "capture"
    if args.dxe:
        guest = "dxe"
    if args.fv:
        guest = "fv"
    if args.platform:
        guest = "platform"
    if args.bds:
        guest = "bds"
    if args.loader:
        guest = "loader"
    if args.payload:
        guest = "payload"
    if args.xnu:
        guest = "xnu"
    OUT.mkdir(parents=True, exist_ok=True)
    if args.inputs:
        check_reference(args.edk2.resolve(), args.inputs, args.libfdt)
    data_start = build(args.mu.resolve(), args.edk2.resolve(), guest)
    template = (ROOT / "tests/bootshim.dts").read_text()
    if guest == "xnu":
        (OUT / "xnu.dts").write_text(template)
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", "xnu.dtb", "xnu.dts")
        print("Built XNU EFI loader. Run tools/xnu_virt.py --efi for the kernel trace.")
        return
    for name, text in (("panel", template), ("disabled", template.replace('"okay"', '"disabled"')),
                       ("short", template.replace("0x00b00000", "0x1000")),
                       ("pitch", template.replace("<4352>", "<1080>")),
                       ("missing", template.replace(" no-map;", "")),
                       ("stack", template.replace("0x53000000", "0x43000000")),
                       ("firmware", template.replace("0x54000000", "0x42000000")),
                       ("heap-fb", template.replace("55000000", "44000000")),
                       ("heap-nomap", template.replace("0x53000000", "0x440ff000")),
                       ("heap-other", template.replace("ranges;", """ranges;
                            other@43fff000 { reg = <0 0x43fff000 0x2000>; };""")),
                       ("heap-header", template.replace("/dts-v1/;", """/dts-v1/;
                            /memreserve/ 0x44000000 0x1000;"""))):
        (OUT / (name + ".dts")).write_text(text)
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", name + ".dtb", name + ".dts")
    memory = [f"ram 40000000+{dxe.ram_size(guest):x}"]
    reservations = ["abl 51000000+1000", "pkvm 52000000+2000", "sec_dram 53000000+3000",
                    "sec_pt 54000000+4000"]
    display = ["fb 55000000+b00000", "x8r8g8b8 width=438 height=978 stride=1100", "FDT HOB captured"]
    absent = ["no simple-framebuffer", "FDT HOB captured"]
    exercise("original SEC", "control", "panel.dtb", ["CONTROL: x0 is SecEntry"])
    exercise("QEMU default tree", guest, None, memory + absent)
    exercise("EL1", guest, "panel.dtb", memory + reservations + display)
    exercise("EL2", guest, "panel.dtb", memory + reservations + display, el2=True)
    exercise("disabled display", guest, "disabled.dtb", memory + reservations + absent)
    if guest == "capture":
        check_initrd(template, memory + reservations + display)
        # Decode the very same scanout using a reserved-memory reference.
        reg = "reg = <0 0x55000000 0x00b00000>;"
        linked = template.replace(reg, "memory-region = <&screen>;").replace(
            "ranges;", "ranges; screen: screen@55000000 { " + reg + " no-map; };")
        both = linked.replace("memory-region =", reg + " memory-region =")
        for name, text, ok in (
            ("region", linked, True), ("matching", both, True),
            ("conflicting", both.replace(reg, "reg = <0 0x56000000 0x00b00000>;", 1), False),
            ("dangling", both.replace("<&screen>", "<0x123456>"), False),
            ("multiple", both.replace("<&screen>", "<&screen &screen>"), False),
            ("disabled-region", linked.replace("screen@55000000 {", 'screen@55000000 { status = "disabled";'), False),
            ("dynamic", linked.replace(reg, "size = <0x00b00000>;"), False),
            ("reusable", linked.replace(reg + " no-map;", reg + " reusable;"), False),
            ("protected", linked.replace("screen: screen@55000000", "screen: sec_dram@55000000")
                         .replace("sec_dram {", "other {"), False),
            ("alias", linked.replace("0x53000000", "0x55001000"), False),
            ("non-reserved", linked.replace("screen: screen@", "screen@")
                             .replace("memory@40000000 {", "screen: memory@40000000 {"), False),
        ):
            (OUT / "region.dts").write_text(text)
            run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", "region.dtb", "region.dts")
            exercise(name, guest, "region.dtb", memory + reservations + display if ok else ["FDT rejected"])
    if guest in dxe.DISPLAY_MODES:
        exercise("missing ramfb", guest, "panel.dtb", memory + reservations + display, display=False)
    if guest in dxe.LOADER_MODES:
        for el2 in (False, True):
            exercise("stale key EL2" if el2 else "stale key EL1", guest, "panel.dtb",
                     memory + reservations + display, el2=el2, disk="retry")
    if guest == "payload":
        for disk in (*bds.PAYLOAD_ERRORS, "bad-data"):
            exercise(disk, guest, "panel.dtb", memory + reservations + display, disk=disk)
    if guest in dxe.DISK_MODES:
        for disk in bds.ERRORS:
            exercise(f"BDS {disk}", guest, "panel.dtb", memory + reservations + display, disk=disk)
    for name in ("short", "pitch", "missing"):
        exercise(name, guest, name + ".dtb", ["FDT rejected"])
    if guest != "capture":
        regions = [("code", dxe.BASE), ("data", data_start)]
        if guest in dxe.VOLUME_MODES:
            regions.append(("volume", dxe.FV_BASE))
        if guest in dxe.DISPLAY_MODES:
            regions.append(("ramfb", 0x4c000000))
        if guest in dxe.DISK_MODES:
            regions.append(("FAT", bds.ADDRESS))
        if guest in dxe.LOADER_MODES:
            regions.append(("handoff", 0x80010000))
        for label, address in regions:
            tree = template.replace("0x53000000", hex(address))
            dtb = f"dxe-{label}.dtb"
            (OUT / "reserved.dts").write_text(tree)
            run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb, "reserved.dts")
            exercise(f"reserved DXE {label}", guest, dtb, ["map rejected"])
    for name in ("heap-fb", "heap-nomap", "heap-other", "heap-header", "stack", "firmware"):
        exercise(name, guest, name + ".dtb", ["map rejected"])


if __name__ == "__main__":
    main()
