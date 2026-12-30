"""QEMU-only FAT delivery for trusted locally built Stallion kernels."""
from pathlib import Path
import struct
import subprocess

MEDIA = 64 << 20
ADDRESS = 0x60000000
BOOT = Path(__file__).resolve().parents[1] / "build/bootshim"
MARKERS = ("EL1", "FDT HOB captured", "DXE Boot Services verified", "BDS FAT mounted",
           "EFI application entered from FAT", "Timer callbacks verified",
           "XNU segments and boot metadata installed", "Loader memory map verified",
           "ExitBootServices complete", "Entering physical XNU at EL1")


def samples(layout, ram, entry):
    """Cross-check EFI-loaded memory against the independent direct runner at entry."""
    def block(address, length):
        off = address - layout.physical
        if off < 0 or length <= 0 or off + length > len(ram):
            raise ValueError("invalid EFI readback range")
        return ram[off:off + length]

    tree_size, = struct.unpack("<I", block(layout.args + 104, 4))
    return {layout.image: block(layout.image, 4096), entry: block(entry, 64),
            layout.args: block(layout.args, 0x480), layout.tree: block(layout.tree, tree_size)}


def make_disk(path, kernel, metadata, *, retry=False):
    if not 32 <= len(kernel) <= 60 << 20 or len(metadata) != 2 << 20:
        raise ValueError("invalid XNU or handoff file size")
    # 32 KiB clusters keep the enlarged removable medium in the FAT12 profile.
    subprocess.run(["mformat", "-i", path, "-C", "-T", str(MEDIA // 512), "-c", "64", "::"], check=True)
    subprocess.run(["mmd", "-i", path, "::/EFI", "::/EFI/BOOT"], check=True)
    files = {"EFI/BOOT/BOOTAA64.EFI": (BOOT / "XnuLoader.efi").read_bytes(),
             "KERNEL.MAC": kernel, "HANDOFF.BIN": metadata}
    if retry:
        files["STALE.KEY"] = b"retry"
    for name, data in files.items():
        target = "::/" + name
        subprocess.run(["mcopy", "-i", path, "-", target], input=data, check=True)
        if subprocess.check_output(["mcopy", "-i", path, target, "-"]) != data:
            raise ValueError(f"FAT readback mismatch for {name}")
    if path.stat().st_size != MEDIA:
        raise ValueError("wrong FAT image size")


def command(path, serial):
    return ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max,lpa2=off,cntfrq=24576000",
            "-m", "1280M", "-smp", "1", "-nodefaults", "-display", "none", "-monitor", "none",
            "-serial", f"file:{serial}", "-no-reboot", "-device", "ramfb",
            "-kernel", BOOT / "xnu.Image", "-dtb", BOOT / "xnu.dtb",
            "-device", f"loader,file={path},addr={ADDRESS:#x},force-raw=on"]


def check_serial(serial, retry):
    lines = serial.read_text(encoding="ascii").splitlines()
    expected = list(MARKERS)
    if retry:
        expected.insert(-2, "Refreshing stale map key")
    if [line for line in lines if line in (*MARKERS, "Refreshing stale map key")] != expected:
        raise RuntimeError(f"incomplete EFI boot trace: {lines!r}")
    return lines
