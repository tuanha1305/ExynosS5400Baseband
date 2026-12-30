"""Build read-only QEMU boot fixtures without mounting host or phone partitions."""
from pathlib import Path
import subprocess
import tempfile

ADDRESS = 0x4e000000
SIZE = 1440 * 1024
RETURNED = "BDS application returned"
ERRORS = {
    "absent": "BDS no filesystem",
    "missing": "BDS boot file missing",
    "invalid": "BDS boot file rejected",
    "driver": "BDS wrong image",
}


def build_disks(binaries, out):
    app = (binaries / "StallionApp.efi").read_bytes()
    driver = (binaries / "StallionRamfb.efi").read_bytes()
    with tempfile.TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        for name, data, filename in (
            ("boot", app, "BOOTAA64.EFI"),
            ("missing", app, "OTHER.EFI"),
            ("invalid", b"Not an EFI application\n", "BOOTAA64.EFI"),
            ("driver", driver, "BOOTAA64.EFI"),
        ):
            disk = work / f"bds-{name}.img"
            source = work / filename
            source.write_bytes(data)
            subprocess.run(["mformat", "-i", disk, "-C", "-f", "1440", "::"], check=True)
            subprocess.run(["mmd", "-i", disk, "::/EFI", "::/EFI/BOOT"], check=True)
            target = f"::/EFI/BOOT/{filename}"
            subprocess.run(["mcopy", "-i", disk, source, target], check=True)
            copy = subprocess.check_output(["mcopy", "-i", disk, target, "-"])
            if copy != data or disk.stat().st_size != SIZE:
                raise ValueError(f"FAT readback mismatch for {name}")
            disk.replace(out / disk.name)
        (work / "BOOTAA64.EFI").write_bytes(app)
        (work / "BOOTAA64.EFI").replace(out / "BOOTAA64.EFI")


def loader(disk):
    if disk == "absent":
        return []
    if disk != "boot" and disk not in ERRORS:
        raise ValueError("unknown QEMU disk fixture")
    return ["-device", f"loader,file=bds-{disk}.img,addr={ADDRESS:#x},force-raw=on"]


def trace(disk, display, graphics_ready):
    if not display:
        return ["ramfb unavailable", "BDS entered", "BDS no display"]
    lines = ["BDS entered", "BDS storage ready"]
    if disk != "absent":
        lines.append("BDS FAT mounted")
    if disk in ERRORS:
        return [*lines, ERRORS[disk]]
    return [*lines, "BDS loaded BOOTAA64.EFI", "EFI application entered from FAT",
            "CPU interrupts enabled", "Timer callbacks verified", graphics_ready, RETURNED]
