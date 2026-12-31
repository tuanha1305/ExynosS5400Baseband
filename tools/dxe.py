"""Build the pinned Mu DXE Core and lay out its fixed-address QEMU image."""
import os
from pathlib import Path
import shutil
from struct import unpack_from
import subprocess
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
BASECORE = "3c9c7b2e211e62d2a954ad760a36fe05adc43aa3"
BASE = 0x42080000
OFFSET = BASE - 0x42000000
LIMIT = 0x100000 - OFFSET
FV_BASE = 0x42040000
FV_SIZE = 0x10000


FV_DRIVERS = ("Probe/Consumer.inf", "Probe/Provider.inf")
PLATFORM_DRIVERS = (
    "Probe/Screen.inf",
    "Probe/Ramfb.inf",
    "ArmPkg/Drivers/TimerDxe/TimerDxe.inf",
    "ArmPkg/Drivers/ArmGicDxe/ArmGicV2Dxe.inf",
    "ArmPkg/Drivers/CpuDxe/CpuDxe.inf",
)
STORAGE_DRIVERS = (
    "MdeModulePkg/Universal/Disk/UnicodeCollation/EnglishDxe/EnglishDxe.inf",
    "MdeModulePkg/Universal/Disk/DiskIoDxe/DiskIoDxe.inf",
    "FatPkg/EnhancedFatDxe/Fat.inf",
)
BDS_DRIVERS = ("Probe/Bds.inf", *PLATFORM_DRIVERS[1:], *STORAGE_DRIVERS)
BDS_FV_SIZE = 0x30000
XNU_DRIVERS = tuple(path.replace("ArmGicV2Dxe", "ArmGicV3Dxe") for path in BDS_DRIVERS)
LOADER_MODES = ("loader", "payload", "xnu")
DISK_MODES = ("bds", *LOADER_MODES)
DISPLAY_MODES = ("platform", *DISK_MODES)
VOLUME_MODES = ("fv", *DISPLAY_MODES)


def ram_size(guest):
    return 0x50000000 if guest in LOADER_MODES else 0x20000000


def stage_handoff(probe):
    if __package__:
        from . import handoff
    else:
        import handoff
    args, tree = handoff.prepare(handoff.VIRT, guest=True)
    with (probe / "LoaderData.h").open("w", encoding="ascii") as out:
        for name, data in (("loader_args", args), ("loader_tree", tree)):
            out.write(f"static const UINT8 {name}[] = {{\n")
            for i in range(0, len(data), 32):
                out.write(",".join(map(str, data[i:i + 32])) + ",\n")
            out.write("};\n")


def heap_size(guest):
    if guest == "xnu":
        return 8 << 20  # Space for FAT caches and temporary page tables.
    # The FAT12 data cache alone takes 512 KiB in the pinned Mu driver.
    return 0x180000 if guest in DISK_MODES else 0x100000


def compile_core(core, out, guest):
    fv = guest in VOLUME_MODES
    devices = guest in DISPLAY_MODES
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=core, text=True).strip() != BASECORE:
        raise ValueError(f"DXE requires mu_basecore {BASECORE}")
    work = out / (f"workspace-{guest}" if fv else "workspace")
    probe = work / "Probe"
    probe.mkdir(parents=True, exist_ok=True)
    (work / "Conf").mkdir(exist_ok=True)
    for src in ("tests/dxe/Probe.inf", "tests/dxe/Probe.c", "boot/uefi/boot_fdt.h"):
        shutil.copy(ROOT / src, probe)
    drivers = PLATFORM_DRIVERS if devices else FV_DRIVERS
    if guest in DISK_MODES:
        drivers = XNU_DRIVERS if guest == "xnu" else BDS_DRIVERS
    if fv:
        files = (("Platform.dsc.inc", "Screen.c", "Screen.inf", "Pixels.h", "Virt.h", "Ramfb.c", "Ramfb.inf")
                 if devices else ("Provider.inf", "Provider.c", "Consumer.inf", "Consumer.c",
                                  "Driver.h", "Probe.dec"))
        if guest in DISK_MODES:
            files += ("App.c", "App.inf", "Bds.c", "Bds.inf")
        if guest in LOADER_MODES:
            files += ("Loader.c", "Loader.inf", "LoaderMap.h", "Payload.h")
            if guest == "xnu":
                files += ("Kernel.h", "BootVideo.h")
                (probe / "LoaderData.h").write_text("// XNU metadata is read from FAT.\n")
            else:
                stage_handoff(probe)
        for name in (*files, "Permissions.inf", "Permissions.c", "Stallion.fdf"):
            shutil.copy(ROOT / "tests/dxe" / name, probe)
        (probe / "Drivers.fdf.inc").write_text("".join(f"INF {driver}\n" for driver in drivers))
    # Use the package's own library selections, without its unrelated drivers.
    platform = (core / "MdeModulePkg/MdeModulePkg.dsc").read_text().split("[Components]")[0]
    extra = """
      ArmMmuLib|UefiCpuPkg/Library/ArmMmuLib/ArmMmuBaseLib.inf
      PeCoffExtraActionLib|Probe/Permissions.inf""" if fv else ""
    loader_flag = " -DSTALLION_QEMU_LOADER" if guest in LOADER_MODES else ""
    if guest == "xnu":
        loader_flag += " -DSTALLION_QEMU_XNU"
    if guest == "payload":
        loader_flag += " -DSTALLION_QEMU_PAYLOAD"
    platform += f"""
[BuildOptions]
  RELEASE_CLANGPDB_AARCH64_CC_FLAGS = -DVM_HEAP_LIMIT={0x44000000 + heap_size(guest):#x} -DVM_RAM_SIZE={ram_size(guest):#x}{loader_flag}

[Components]
  MdeModulePkg/Core/Dxe/DxeMain.inf {{
    <LibraryClasses>
      ArmLib|MdePkg/Library/ArmLib/ArmBaseLib.inf
      CacheMaintenanceLib|ArmPkg/Library/ArmCacheMaintenanceLib/ArmCacheMaintenanceLib.inf
      DebugAgentLib|Probe/Probe.inf{extra}
    <BuildOptions>
      RELEASE_CLANGPDB_AARCH64_DLINK_FLAGS = /BASE:{BASE:#x}
  }}
"""
    if fv:
        platform += "".join(f"  {driver}\n" for driver in drivers)
    if guest in DISK_MODES:
        platform += "  Probe/Loader.inf\n" if guest in LOADER_MODES else "  Probe/App.inf\n"
    if devices:
        platform += "!include Probe/Platform.dsc.inc\n"
    (work / "StallionDxe.dsc").write_text(platform)
    env = dict(os.environ, WORKSPACE=str(work), PACKAGES_PATH=str(core),
               EDK_TOOLS_PATH=str(core / "BaseTools"), PYTHON_COMMAND="python3")
    size = BDS_FV_SIZE if guest in DISK_MODES else FV_SIZE
    options = ["-f", "Probe/Stallion.fdf", "-D", f"VM_FV_SIZE={size:#x}",
               "-D", f"VM_BLOCKS={size // 4096}"] if fv else []
    with (out / f"{guest}.log").open("w") as log:
        subprocess.run(["bash", "-c", """
source "$EDK_TOOLS_PATH/BuildEnv" || exit 1
build -p StallionDxe.dsc -a AARCH64 -t CLANGPDB -b RELEASE -n 6 "$@"
""", "build", *options], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return work / "Build/MdeModule/RELEASE_CLANGPDB"


def layout(pe):
    # Accept only the layout of the AArch64 CLANGPDB build above. No runtime
    # relocator or external firmware loader is involved.
    if len(pe) < 64 or pe[:2] != b"MZ":
        raise ValueError("missing DOS header")
    nt, = unpack_from("<I", pe, 60)
    opt = nt + 24
    if opt + 240 > len(pe) or pe[nt:nt + 4] != b"PE\0\0":
        raise ValueError("invalid PE header")
    machine, count = unpack_from("<HH", pe, nt + 4)
    opt_size, = unpack_from("<H", pe, nt + 20)
    magic, = unpack_from("<H", pe, opt)
    entry, _, base, alignment = unpack_from("<IIQI", pe, opt + 16)
    size, headers = unpack_from("<II", pe, opt + 56)
    table = opt + opt_size
    if (machine != 0xaa64 or magic != 0x20b or base != BASE or alignment != 4096 or
            opt_size != 240 or count != 4 or not table + count * 40 <= headers <= min(len(pe), 4096)
            or not 0 < size <= LIMIT or size % 4096):
        raise ValueError("unexpected DXE Core image layout")
    image = bytearray(size)
    image[:headers] = pe[:headers]
    end, raw_end = headers, headers
    for i, name in enumerate((b".text", b".data", b".pdata", b".reloc")):
        off = table + i * 40
        length, rva, n, raw = unpack_from("<IIII", pe, off + 8)
        flags, = unpack_from("<I", pe, off + 36)
        if (pe[off:off + 8].rstrip(b"\0") != name or rva % 4096 or rva < end or
                not length or rva + max(n, length) > size or raw < raw_end or raw + n > len(pe)):
            raise ValueError(f"invalid DXE section {name!r}")
        if name == b".text":
            if flags >> 29 != 3 or not rva <= entry < rva + min(n, length) or entry % 4:
                raise ValueError("invalid DXE code or entry")
        elif flags & 0x20000000:
            raise ValueError("unexpected executable data")
        if name == b".data":
            if flags >> 29 != 6 or not n:
                raise ValueError("invalid DXE data permissions or size")
            data = rva
        image[rva:rva + n] = pe[raw:raw + n]
        end, raw_end = rva + max(n, length), raw + n
    return bytes(image), data, entry


def check_files(volume, files, size=FV_SIZE):
    """Verify the exact uncompressed FFS files, including their dependency order."""
    if len(volume) != size or volume[40:44] != b"_FVH":
        raise ValueError("invalid driver FV")
    length, = unpack_from("<Q", volume, 32)
    cursor, = unpack_from("<H", volume, 48)
    if length != size or cursor != 72 or sum(unpack_from("<36H", volume)) & 0xffff:
        raise ValueError("invalid FV header length or checksum")
    for guid, dependency, pe in files:
        header = volume[cursor:cursor + 24]
        if (len(header) != 24 or header[:16] != UUID(guid).bytes_le or header[18] != 7 or
                header[19] != 0 or header[23] != 0xf8):
            raise ValueError("missing or out-of-order FV driver")
        end = cursor + int.from_bytes(header[20:23], "little")
        cursor += 24
        sections = [(0x10, pe)]
        if dependency is not None:
            sections.insert(0, (0x13, dependency))
        for kind, expected in sections:
            section_end = cursor + 4 + len(expected)
            if (section_end > end or volume[cursor:cursor + 4] !=
                    (len(expected) + 4).to_bytes(3, "little") + bytes([kind]) or
                    volume[cursor + 4:section_end] != expected):
                raise ValueError(f"unexpected section {kind:#x} in {guid}")
            cursor = (section_end + 3) & ~3
        if section_end != end:
            raise ValueError("extra sections in FV driver")
        cursor = (end + 7) & ~7
    if volume[cursor:] != b"\xff" * (size - cursor):
        raise ValueError("extra files in driver FV")


def check_volume(volume, consumer, provider):
    protocol = UUID("30b32fc0-639b-4474-8c32-047107ab6463").bytes_le
    # Consumer requires PUSH protocol, END. Provider requires TRUE, END.
    check_files(volume, (
        ("5325db66-304c-4add-ba14-f0fdc69b55bc", b"\x02" + protocol + b"\x08", consumer),
        ("e2481cbb-20c7-4900-bd29-c8aa60f7624c", b"\x06\x08", provider),
    ))


def platform_files(binaries, drivers=PLATFORM_DRIVERS):
    # Check against each module's actual build outputs before QEMU dispatch.
    for driver in drivers:
        folder = binaries / Path(driver).with_suffix("") / "OUTPUT"
        metadata, = folder.glob("*.inf")
        name = metadata.stem
        inf = metadata.read_text()
        guid, = [line.split("=")[1].strip() for line in inf.splitlines()
                 if line.strip().startswith("FILE_GUID ")]
        dependency = None if driver in STORAGE_DRIVERS else (folder / f"{name}.depex").read_bytes()
        yield guid, dependency, (binaries / f"{name}.efi").read_bytes()


def build(core, out, guest="dxe"):
    if guest not in ("dxe", *VOLUME_MODES):
        raise ValueError("unknown DXE test")
    artifacts = compile_core(core, out, guest)
    binaries = artifacts / "AARCH64"
    image, data, entry = layout((binaries / "DxeCore.efi").read_bytes())
    flags = ["-DSTALLION_QEMU_DXE", f"-DDXE_BASE={BASE:#x}", f"-DDXE_SIZE={len(image):#x}",
             f"-DDXE_DATA={BASE + data:#x}", f"-DDXE_ENTRY={BASE + entry:#x}"]
    offset = OFFSET
    if guest in VOLUME_MODES:
        volume = (artifacts / "FV/DRIVERS.Fv").read_bytes()
        if guest in DISPLAY_MODES:
            if guest in DISK_MODES:
                drivers = XNU_DRIVERS if guest == "xnu" else BDS_DRIVERS
                check_files(volume, platform_files(binaries, drivers), BDS_FV_SIZE)
                if __package__:
                    from . import bds
                else:
                    import bds
                if guest == "xnu":
                    shutil.copyfile(binaries / "StallionLoader.efi", out / "XnuLoader.efi")
                    flags.append("-DSTALLION_QEMU_XNU")
                else:
                    bds.build_disks(binaries, out, guest)
                if guest in LOADER_MODES:
                    flags.append("-DSTALLION_QEMU_LOADER")
                flags.append("-DSTALLION_QEMU_BDS")
            else:
                check_files(volume, platform_files(binaries))
            flags.append("-DSTALLION_QEMU_PLATFORM")
        else:
            check_volume(volume, (binaries / "StallionConsumer.efi").read_bytes(),
                         (binaries / "StallionProvider.efi").read_bytes())
        flags.extend([f"-DFV_BASE={FV_BASE:#x}", f"-DFV_SIZE={len(volume):#x}"])
        offset = FV_BASE - 0x42000000
        image = volume.ljust(BASE - FV_BASE, b"\0") + image
    return image, flags, BASE + data, offset
