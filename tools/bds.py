"""Build read-only QEMU boot fixtures without mounting host or phone partitions."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ADDRESS = 0x4e000000
SIZE = 1440 * 1024
RETURNED = "BDS application returned"
HANDOFF = "Post-exit handoff verified"
ERRORS = {
    "absent": "BDS no filesystem",
    "missing": "BDS boot file missing",
    "invalid": "BDS boot file rejected",
    "driver": "BDS wrong image",
}


def build_disks(binaries, out, guest="bds"):
    name = "StallionLoader.efi" if guest == "loader" else "StallionApp.efi"
    app = (binaries / name).read_bytes()
    driver = (binaries / "StallionRamfb.efi").read_bytes()
    with tempfile.TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        for name, data, filename in (
            ("boot", app, "BOOTAA64.EFI"),
            ("missing", app, "OTHER.EFI"),
            ("invalid", b"Not an EFI application\n", "BOOTAA64.EFI"),
            ("driver", driver, "BOOTAA64.EFI"),
        ):
            disk = work / f"{guest}-{name}.img"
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
        if guest == "loader":
            (work / "STALE.KEY").write_bytes(b"retry")
            retry = work / "loader-retry.img"
            shutil.copyfile(out / "loader-boot.img", retry)
            subprocess.run(["mcopy", "-i", retry, work / "STALE.KEY", "::/STALE.KEY"], check=True)
            retry.replace(out / retry.name)
        app_dir = out / "loader" if guest == "loader" else out
        app_dir.mkdir(exist_ok=True)
        (work / "BOOTAA64.EFI").write_bytes(app)
        (work / "BOOTAA64.EFI").replace(app_dir / "BOOTAA64.EFI")


def loader(disk, guest="bds"):
    if guest not in ("bds", "loader"):
        raise ValueError("unknown QEMU loader mode")
    if disk == "absent":
        return []
    if disk != "boot" and disk not in ERRORS and (guest, disk) != ("loader", "retry"):
        raise ValueError("unknown QEMU disk fixture")
    return ["-device", f"loader,file={guest}-{disk}.img,addr={ADDRESS:#x},force-raw=on"]


def trace(disk, display, graphics_ready, guest="bds"):
    if not display:
        return ["ramfb unavailable", "BDS entered", "BDS no display"]
    lines = ["BDS entered", "BDS storage ready"]
    if disk != "absent":
        lines.append("BDS FAT mounted")
    if disk in ERRORS:
        return [*lines, ERRORS[disk]]
    lines += ["BDS loaded BOOTAA64.EFI", "EFI application entered from FAT",
              "CPU interrupts enabled", "Timer callbacks verified", graphics_ready]
    if guest == "loader":
        lines.append("Loader memory map verified")
        if disk == "retry":
            lines.append("Refreshing stale map key")
        return [*lines, "ExitBootServices complete", "ARM64 boot_args and Stallion ADT verified", HANDOFF]
    return [*lines, RETURNED]
