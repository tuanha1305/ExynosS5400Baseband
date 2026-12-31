"""Produce a local unsigned format test. This command has no device transport."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zipfile

if __package__:
    from . import boot_layout, bootloader, firmware, inventory, stock
else:
    import boot_layout
    import bootloader
    import firmware
    import inventory
    import stock

OUT = Path(__file__).resolve().parents[1] / "build/first-entry"
FACTORY = "d1d2550268de9fd4bfdd4ff0910cc4471fec6ba361506278c25f34f312106675"
BOOT = "111d6dc158fc2f8fe81124ccb1f54b1da9246b314a54cc0d790b06de3efaeccf"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_stock(path):
    """Verify the complete local control file, including padding and AVB data."""
    size = 64 << 20
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError("expected a full 64 MiB stock boot.img")
    with path.open("rb") as handle:
        data = handle.read(size + 1)
    if len(data) != size or sha(data) != BOOT:
        raise ValueError("stock boot.img SHA-256 mismatch")
    return boot_layout.inspect("boot.img", data)


def trees(path, library):
    prefix = "stallion-" + boot_layout.BUILD.lower()
    with path.open("rb") as handle:
        if firmware.digest(handle) != FACTORY:
            raise ValueError("expected the checked Android 17 factory ZIP")
        handle.seek(0)
        with zipfile.ZipFile(handle) as outer:
            entry = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            with outer.open(entry) as archive, zipfile.ZipFile(archive) as images:
                table = images.read(stock.unique(images, "dtbo.img", 16 << 20))
                vendor = images.read(stock.unique(images, "vendor_kernel_boot.img", 64 << 20))
    result = stock.compare(table, vendor, library, "stallion", 8)
    if result["matched_bases"] != 4:
        raise ValueError("unexpected number of trees")
    overlay = inventory.select_overlay(table[:struct.unpack_from(">I", table, 4)[0]], 0x61306, expected_index=8)
    folder = OUT / "inputs"
    folder.mkdir(parents=True, exist_ok=True)
    for i, base in enumerate(stock.dtbs(vendor)):
        merged = inventory.Tree(library, base, overlay)
        data = bytes(merged.buf)
        (folder / f"mp-{i}.dtb").write_bytes(data)
        print(f"Local merged tree {i} SHA-256 {sha(data)}")


def pack(raw):
    info = boot_layout.arm64(raw)
    if (info["memory_bytes"] != len(raw) or info["pe_header"] or
            not 16384 < len(raw) <= 1 << 20 or len(raw) % 4096 or raw[-16384:] != bytes(16384)):
        raise ValueError("unexpected diagnostic layout")
    import lz4.block
    block = lz4.block.compress(raw, store_size=False)
    kernel = boot_layout.LZ4_LEGACY + struct.pack("<I", len(block)) + block
    header = struct.pack("<8s4I16xI", b"ANDROID!", len(kernel), 0, 0, boot_layout.HEADER, 4)
    return header.ljust(4096, b"\0") + kernel.ljust(boot_layout.align(len(kernel)), b"\0")


def check(data, raw):
    fields = boot_layout.header(data)
    end = 4096 + fields["kernel"]
    if (len(data) != fields["end"] or fields["ramdisk"] or fields["signature"] or
            any(data[12:20]) or any(data[44:4096]) or any(data[end:]) or
            boot_layout.unpack_legacy(data[4096:end], 1 << 20) != raw):
        raise ValueError("diagnostic header, padding or payload mismatch")
    return fields


def package(report):
    reference = json.loads(report.read_text())
    entry = json.loads((OUT / "entry.json").read_text())
    raw = (OUT / "entry.Image").read_bytes()
    stock_boot = reference["boot_layout"]["boot.img"]
    package = reference.get("bootloader_package")
    placement = boot_layout.vendor_placement(reference["boot_layout"])
    if (reference["factory_sha256"] != FACTORY or stock_boot["sha256"] != BOOT or
            reference.get("vendor_placement") != placement or
            not isinstance(package, dict) or package.get("image_sha256") != bootloader.IMAGE_SHA or
            package.get("version") != boot_layout.BOOTLOADER or package.get("gcf") != bootloader.expected_profile() or
            reference["bootloader"] != boot_layout.BOOTLOADER or reference["overlay_index"] != 8 or
            reference["stock_tree"]["matched_bases"] != 4 or entry["sha256"] != sha(raw) or
            entry.get("placement_cases") != 46 or entry.get("uart_cases") != 8 or
            entry.get("display_cases") != 50 or entry.get("qemu_cases") != 132 or
            len(set(entry["stock_inputs"])) != 4 or
            entry["stock_inputs"] != [sha((OUT / "inputs" / f"mp-{i}.dtb").read_bytes()) for i in range(4)]):
        raise ValueError("missing Android 17 or entry test evidence")
    data = pack(raw)
    if len(data) > stock_boot["bytes"]:
        raise ValueError("diagnostic exceeds stock boot partition")
    fields = check(data, raw)
    image = OUT / "OFFLINE-ONLY-stallion-v4.img"
    image.write_bytes(data)
    if image.read_bytes() != data:
        raise ValueError("failed image readback")
    result = dict(name=image.name, sha256=sha(data), bytes=len(data), layout=fields,
                  entry=entry, stock_boot_sha256=BOOT, bootloader_sha256=package["image_sha256"],
                  gcf=package["gcf"], vendor_placement=placement, physical_boot_ready=False,
                  unverified=["current device build and lock state", "temporary boot support",
                              "load and DTB placement", "physical observation and recovery"],
                  absent=["GKI signature region", "AVB footer", "EFI stub", "XNU"])
    (OUT / "offline.json").write_text(json.dumps(result, indent=2) + "\n")
    print("Offline format test only. Hardware boot blocked.", image, sha(data))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-stock", type=Path, help="verify a local, unmodified Android 17 boot.img")
    mode.add_argument("--trees", type=Path, help="extract merged local test inputs from the pinned factory ZIP")
    mode.add_argument("--package", type=Path, help="use a local firmware.py --boot-layout report")
    cli.add_argument("--libfdt", default="libfdt.so.1")
    args = cli.parse_args()
    if args.check_stock:
        print(json.dumps(check_stock(args.check_stock), indent=2))
    elif args.trees:
        trees(args.trees, args.libfdt)
    else:
        package(args.package)
