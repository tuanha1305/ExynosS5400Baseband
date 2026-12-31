"""Prepare private stock rollback files and optionally compare a read-only USB baseline."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import zipfile

from . import boot_layout, cp4a, cp4a_console, firmware, phone_review, stock

OUT = stock.ROOT / "build/private/cp4a/recovery"
# From AOSP avbtool calculate_vbmeta_digest on the pinned factory images.
FACTORY_VBMETA = "7610cf0875209da57bee870c23a13962249b7a82855c081922729db5a3eb372b"
IMAGES = {
    "init_boot.img": "3707cab1ac9509e4a90d894f3876b31efbbed1bb13f5bd264ebc9315369fc550",
    "boot.img": cp4a.BOOT,
    "vendor_boot.img": "21c35138d98893a4e38502c0c3e8d9b3e39451af167fca60254133a1e3b67dd1",
    "vendor_kernel_boot.img": "36a0413f33ee0d1b3d4ce85fc5903e775dc39261fada1a7ddc13da0cd43af8a6",
    "dtbo.img": "72bd3587fd301977b2f803021422c8e1d00a1a9c52bef2fd7153aba01e3f1c1a",
    "vbmeta.img": "dcee2ccdca3a4a4118799894eb0891f96883f07ae4f60a91b68b495eb9c818ad",
    "vbmeta_system.img": "94445c6c52f81af722d5d0bb08e250658783cb52bb3034bb589579d846af4a2f",
    "vbmeta_vendor.img": "076ac96bc33a8023a07259fc220ae2b3bca2d0c5fe82158ab1c544121f541c86",
}


def verify(folder):
    sizes = {}
    for name, expected in IMAGES.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 << 20:
            raise ValueError("missing or invalid stock file")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("different stock file")
        if name.startswith("vbmeta"):
            continue
        layout = boot_layout.inspect(name, data)
        sizes[name.removesuffix(".img")] = len(data)
        if name == "init_boot.img" and (layout["bytes"] != 8 << 20 or
                                        layout["ramdisk"] != cp4a.SIZES[-1] or layout["kernel"]):
            raise ValueError("unexpected generic ramdisk")
    return sizes


def prepare(archive, folder):
    prefix = "stallion-" + cp4a.BUILD.lower()
    with archive.open("rb") as stream:
        if firmware.digest(stream) != cp4a.FACTORY:
            raise ValueError("wrong factory archive")
        stream.seek(0)
        with zipfile.ZipFile(stream) as outer:
            member = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            if member.compress_type != zipfile.ZIP_STORED:
                raise ValueError("expected a stored image archive")
            with outer.open(member) as source, zipfile.ZipFile(source) as images:
                parts = [stock.unique(images, name, 64 << 20) for name in IMAGES]
                folder.mkdir(parents=True, exist_ok=True)
                for part in sorted(parts, key=lambda p: p.header_offset):
                    raw = images.read(part)
                    if hashlib.sha256(raw).hexdigest() != IMAGES[part.filename]:
                        raise ValueError("unexpected factory image")
                    dst = folder / part.filename
                    if not dst.exists():
                        with dst.open("xb") as handle:
                            handle.write(raw)
    verify(folder)


def snapshot(read):
    slot = cp4a_console.identity(read)
    expected = {
        "ro.build.version.incremental": "16951543", "ro.boot.flash.locked": "0",
        "ro.boot.vbmeta.device_state": "unlocked", "ro.boot.verifiedbootstate": "orange",
        "ro.boot.vbmeta.hash_alg": "sha256", "ro.boot.vbmeta.digest": FACTORY_VBMETA,
        "ro.boot.vbmeta.size": "22016", "ro.build.type": "user",
    }
    if any(read("getprop", key) != value for key, value in expected.items()):
        raise ValueError("not the expected unlocked factory baseline")
    return slot


def check_usb():
    target = phone_review.usb_target()
    read = phone_review.usb_reader(target)
    slot = snapshot(read)
    if snapshot(read) != slot or target != phone_review.usb_target():
        raise ValueError("USB session changed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, help="extract original files without overwriting existing ones")
    cli.add_argument("--usb", action="store_true", help="compare boot properties without changing the device")
    opts = cli.parse_args()
    try:
        if opts.archive:
            prepare(opts.archive, OUT)
        else:
            verify(OUT)
        print("CP4A stock files matched. No partition readback or recovery test.")
        if opts.usb:
            check_usb()
            print("USB build and reported VBMeta digest matched. No device action authorized.")
    except (ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError):
        cli.exit(1, "Stock files or USB baseline unavailable or inconsistent. Stop review.\n")
