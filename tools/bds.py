"""Build read-only QEMU boot fixtures without mounting host or phone partitions."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ADDRESS = 0x4e000000
SIZE = 1440 * 1024
RETURNED = "BDS application returned"
HANDOFF = "Post-exit handoff verified"
PAYLOAD_ERRORS = ("no-image", "short-image", "long-image", "wrong-cpu", "bad-command",
                  "overlap", "writable-code", "bad-entry")
ERRORS = {
    "absent": "BDS no filesystem",
    "missing": "BDS boot file missing",
    "invalid": "BDS boot file rejected",
    "driver": "BDS wrong image",
}


def build_disks(binaries, out, guest="bds"):
    app_name = "StallionApp.efi" if guest == "bds" else "StallionLoader.efi"
    app = (binaries / app_name).read_bytes()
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
        if guest == "payload":
            if __package__:
                from . import payload
            else:
                import payload
            image = payload.compile_image(work)
            boot = out / "payload-boot.img"
            for label, data in payload.fixtures(image):
                variant = work / f"payload-{label}.img"
                shutil.copyfile(boot, variant)
                if data is not None:
                    add_image(work, variant, data)
                variant.replace(out / variant.name)
            add_image(work, boot, image)
            (out / "stallion.macho").write_bytes(image)
        if guest != "bds":
            (work / "STALE.KEY").write_bytes(b"retry")
            retry = work / f"{guest}-retry.img"
            shutil.copyfile(out / f"{guest}-boot.img", retry)
            subprocess.run(["mcopy", "-i", retry, work / "STALE.KEY", "::/STALE.KEY"], check=True)
            retry.replace(out / retry.name)
        app_dir = out if guest == "bds" else out / guest
        app_dir.mkdir(exist_ok=True)
        (work / "BOOTAA64.EFI").write_bytes(app)
        (work / "BOOTAA64.EFI").replace(app_dir / "BOOTAA64.EFI")


def add_image(work, disk, data):
    source = work / "STALLION.MAC"
    source.write_bytes(data)
    subprocess.run(["mcopy", "-i", disk, source, "::/STALLION.MAC"], check=True)
    if subprocess.check_output(["mcopy", "-i", disk, "::/STALLION.MAC", "-"]) != data:
        raise ValueError("Mach-O FAT readback mismatch")


def loader(disk, guest="bds"):
    if guest not in ("bds", "loader", "payload"):
        raise ValueError("unknown QEMU loader mode")
    if disk == "absent":
        return []
    retry = disk == "retry" and guest != "bds"
    fixture = guest == "payload" and disk in (*PAYLOAD_ERRORS, "bad-data")
    if disk != "boot" and disk not in ERRORS and not retry and not fixture:
        raise ValueError("unknown QEMU disk fixture")
    return ["-device", f"loader,file={guest}-{disk}.img,addr={ADDRESS:#x},force-raw=on"]


def verified(el2):
    return f"Stallion payload verified at EL{2 if el2 else 1}"


def trace(disk, display, graphics_ready, guest="bds", el2=False):
    if not display:
        return ["ramfb unavailable", "BDS entered", "BDS no display"]
    lines = ["BDS entered", "BDS storage ready"]
    if disk != "absent":
        lines.append("BDS FAT mounted")
    if disk in ERRORS:
        return [*lines, ERRORS[disk]]
    lines += ["BDS loaded BOOTAA64.EFI", "EFI application entered from FAT",
              "CPU interrupts enabled", "Timer callbacks verified", graphics_ready]
    if guest == "payload":
        if disk in PAYLOAD_ERRORS:
            return [*lines, "Mach-O payload rejected"]
        lines += ["ARM64 Mach-O read from FAT", "Mach-O segments installed"]
    if guest in ("loader", "payload"):
        lines.append("Loader memory map verified")
        if disk == "retry":
            lines.append("Refreshing stale map key")
        lines += ["ExitBootServices complete", "ARM64 boot_args and Stallion ADT verified"]
        if guest == "payload":
            result = "Payload data mismatch" if disk == "bad-data" else verified(el2)
            return [*lines, "Entering Mach-O payload", result]
        return [*lines, HANDOFF]
    return [*lines, RETURNED]
