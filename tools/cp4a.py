"""Offline Stallion CP4A review. Run as python -m tools.cp4a. No USB access."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

from . import boot_layout, bootloader, firmware, inventory, ram, ramdisk_vm, review_image, stock

OUT = stock.ROOT / "build/cp4a"
FACTORY = "1286adacf8f289f5f974eddf09220b143a17dce937f51cc6d6ed97c15924a557"
BUILD, RADIO = firmware.FACTORIES[FACTORY]
BOOTLOADER = "stallion-17.0-16433847"
GCF = "99009df46eaf2aaf25765aeb18b5262aef7dede26b50c7d36d07ec969f193b1c"
BOOT = "51fbdb0ed943e4084d83a77e0d71a2ada4e0497c4ab8aa2dc0bfaab689bf81c1"
GKI = "c13f060ec5375cf867b7d065a057c768b0490bf5ccb21f8717f13a68763a007c"
ORDER = ("vendor_kernel_boot.img", "vendor_boot.img", "init_boot.img")
SIZES = (6643117, 41564983, 2974563)


def factory_components(outer, library):
    """Read the FBPK in an already digest-checked CP4A ZIP."""
    name = f"stallion-{BUILD.lower()}/bootloader-stallion-{BOOTLOADER}.img"
    fbpk = outer.read(stock.unique(outer, name, 32 << 20))
    abl, gcf = bootloader.components(fbpk, version=BOOTLOADER)
    bootloader.memory_profile(gcf, library, expected_sha=GCF)
    return abl, gcf


def factory(path, library):
    """Verify the archive in memory, without changing prepared build inputs."""
    prefix = "stallion-" + BUILD.lower()
    with path.open("rb") as src:
        if firmware.digest(src) != FACTORY:
            raise ValueError("wrong CP4A factory ZIP")
        src.seek(0)
        with zipfile.ZipFile(src) as outer:
            _, gcf = factory_components(outer, library)
            member = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            if member.compress_type != zipfile.ZIP_STORED:
                raise ValueError("expected stored image archive")
            with outer.open(member) as stream, zipfile.ZipFile(stream) as inner:
                names = ("android-info.txt", "dtbo.img", *ORDER, "boot.img", "gcf.img")
                parts = [stock.unique(inner, n, 64 << 20) for n in names]
                data = {e.filename: inner.read(e) for e in sorted(parts, key=lambda e: e.header_offset)}
    if (data.pop("gcf.img") != gcf or
            sorted(data.pop("android-info.txt").decode("ascii").splitlines()) !=
            sorted(["require board=stallion", "require version-baseband=" + RADIO,
                    "require version-bootloader=" + BOOTLOADER])):
        raise ValueError("inconsistent factory package")
    layout = {k: boot_layout.inspect(k, v) for k, v in data.items()}
    boot = layout["boot.img"]
    raw = boot_layout.unpack_legacy(data["boot.img"][4096:4096 + boot["kernel"]])
    if (boot["sha256"] != BOOT or review_image.sha(raw) != GKI or boot["memory_bytes"] != 0x22c0000 or
            tuple(layout[n]["ramdisk"] for n in ORDER) != SIZES or
            any(layout[n]["vendor_fields"] != boot_layout.DEFAULT_VENDOR_FIELDS for n in ORDER[:2])):
        raise ValueError("unexpected CP4A layout")
    table, vendor = data["dtbo.img"], data["vendor_kernel_boot.img"]
    parts = ramdisk_vm.fragments(vendor, layout[ORDER[0]], (1,), 0)
    parts.extend(ramdisk_vm.fragments(data[ORDER[1]], layout[ORDER[1]], (1, 0), 38))
    if (*parts, layout[ORDER[2]]["ramdisk"]) != ramdisk_vm.CP4A_PARTS:
        raise ValueError("unexpected CP4A vendor fragment boundaries")
    if stock.compare(table, vendor, library, "stallion", 8)["matched_bases"] != 4:
        raise ValueError("expected four Stallion MP trees")
    overlay = inventory.select_overlay(table[:layout["dtbo.img"]["original_bytes"]], 0x61306, expected_index=8)
    trees = [bytes(inventory.Tree(library, dtb, overlay).buf) for dtb in stock.dtbs(vendor)]
    if tuple(map(review_image.sha, trees)) != TREES:
        raise ValueError("unexpected CP4A merged trees")
    return trees, raw, vendor, layout


def prepare(path, library):
    folder = OUT / "inputs"
    folder.mkdir(parents=True, exist_ok=True)
    record = folder / "factory.json"
    record.unlink(missing_ok=True)
    trees, _, _, _ = factory(path, library)
    hashes = []
    for i, tree in enumerate(trees):
        (folder / f"mp-{i}.dtb").write_bytes(tree)
        hashes.append(review_image.sha(tree))
    summary = dict(build=BUILD, factory_sha256=FACTORY, bootloader=BOOTLOADER, gcf_sha256=GCF,
                   stock_boot_sha256=BOOT, gki_sha256=GKI, trees=hashes, vendor_addresses_usable=False,
                   physical_boot_ready=False)
    record.write_text(json.dumps(summary, indent=2) + "\n")
    print("CP4A inputs verified", hashes)


TREES = (
    "3a5d468b0e3e2145e2d487427587691ec741c9fe6c618ff0fcdacf48e07be895",
    "0cffcce00d37fa83c8a206c5aea2a03a3320ef76764cd382b433628cf7476846",
    "514c91c6a61b57449aa20ae81cfd61ed2d1f435cc82e28e7672f7a3f5ae6a835",
    "e8212d499b07cc38c97026834c64d0574338e5aae7749e547f160b65c5687d0f",
)


def validate_inputs(folder):
    info = json.loads((folder / "factory.json").read_text())
    expected = dict(build=BUILD, factory_sha256=FACTORY, bootloader=BOOTLOADER, gcf_sha256=GCF,
                    stock_boot_sha256=BOOT, gki_sha256=GKI, trees=list(TREES),
                    vendor_addresses_usable=False, physical_boot_ready=False)
    if info != expected:
        raise ValueError("wrong CP4A factory record")
    for i, digest in enumerate(TREES):
        inventory.checked(folder / f"mp-{i}.dtb", digest)


def validate_observation(record):
    # This checks a private summary for consistency. No provenance or ownership
    # claim follows, and no observed initrd address goes into the binaries.
    if (not isinstance(record, dict) or record.get("dtbo_matched") is not True or
            record.get("compressed_kernel_length_match") is not True or
            record.get("copy_lengths_match") is not True or
            record.get("copy_order") != ["vendor kernel ramdisk", "vendor ramdisk", "ramdisk"]):
        raise ValueError("missing bootloader evidence")
    index = record.get("soc_dtb_index")
    if type(index) is not int or not 0 <= index < len(TREES):
        raise ValueError("unexpected SoC tree")
    secure = record.get("secure")
    if secure != [list(r) for r in ram.cp4a_secure()] or any(type(v) is not int for r in secure for v in r):
        raise ValueError("secure reservations changed")
    pair = record.get("initrd")
    if not isinstance(pair, list) or len(pair) != 2 or any(type(x) is not int for x in pair):
        raise ValueError("missing initrd bounds")
    lo, hi = pair
    total = 0
    pads = []
    for n in SIZES:
        pad = -total % 32
        pads.append(pad)
        total += pad + n
    if (record.get("padding") != pads or any(type(n) is not int for n in record["padding"]) or
            type(record.get("copy_total")) is not int or type(record.get("remaining")) is not int or
            record["copy_total"] != total or
            record.get("remaining") != hi - lo - total or not 0 <= hi - lo - total <= 1 << 20 or
            not ram.BANKS[0] <= lo < hi <= ram.BANKS[0] + ram.BANK_BYTES or
            any(lo < b and a < hi for a, b in [*ram.fixed_reservations(), *bootloader.EXCLUSIONS, *secure])):
        raise ValueError("inconsistent or overlapping initrd")
    return index


def memory_map(record):
    """Private half-open exclusions only. Never derive an allocator from these."""
    index = validate_observation(record)
    return dict(build=BUILD, selected_tree=index, selected_sha256=TREES[index],
                fixed=ram.fixed_reservations(), gcf=bootloader.EXCLUSIONS,
                secure_dram=record["secure"][0], secure_page_tables=record["secure"][1],
                observed_initrd=record["initrd"], usable_ranges=[],
                placement_verified=False, pKVM_verified=False, framebuffer_verified=False)


def replay(profile, parked):
    from . import entry_screen, first_entry

    # Replay the observed metadata as data in QEMU. No matching pKVM span,
    # display or real placement is supplied. The board must remain rejected.
    index = profile["selected_tree"]
    tree = inventory.checked(OUT / f"inputs/mp-{index}.dtb", TREES[index])
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        dt = Path(folder) / "observed.dtb"
        dt.write_bytes(tree)
        for name, key in (("sec_pt", "secure_page_tables"), ("sec_dram", "secure_dram")):
            path = "/reserved-memory/" + name
            lo, hi = profile[key]
            subprocess.run(["fdtput", "-c", dt, path], check=True)
            entry_screen.put(dt, "x", path, "reg", "0", f"{lo:x}", f"{hi-lo:x}")
            entry_screen.put(dt, "x", path, "no-map")
        end = profile["secure_page_tables"][1]
        for bounds, flags in ((profile["observed_initrd"], 3), ((end - 4096, end), 11)):
            for name, address in zip(("start", "end"), bounds):
                entry_screen.put(dt, "x", "/chosen", "linux,initrd-" + name, "0", f"{address:x}")
            for el2 in (False, True):
                first_entry.exercise(OUT / "entry.Image", parked, dt, 0x40200000, el2, 0xe0, layout=flags)


def verify_runs(entry, screen, image):
    if (entry.get("stock_inputs") != list(TREES) or entry.get("sha256") != review_image.sha(image) or
            entry.get("placement_cases") != 56 or entry.get("display_cases") != 108 or
            entry.get("uart_cases") != 8 or entry.get("qemu_cases") != 200 or
            screen.get("qemu_runs") != 80 or screen.get("unchanged_buffers") != 76 or
            screen.get("hardware_scanout_verified") is not False or screen.get("physical_boot_ready") is not False):
        raise ValueError("incomplete CP4A review")


def review(core, mu, library, observation):
    from . import entry_screen, first_entry, review_fv, uefi
    folder, efi = OUT / "inputs", OUT / "uefi"
    report = OUT / "review.json"
    wrapper = OUT / "OFFLINE-ONLY-cp4a-v4.img"
    private_map = OUT / "memory-map.json"
    for stale in (report, wrapper, private_map):
        stale.unlink(missing_ok=True)
    validate_inputs(folder)
    profile = memory_map(json.loads(observation.read_text(encoding="utf-8-sig")))
    index = profile["selected_tree"]
    review_fv.build(core, efi, cp4a=True)
    review_fv.check(core, folder, library, efi, cp4a=True)
    for source in (None, mu):
        uefi.build(core, uefi.display_profile(), source, out=efi, cp4a=True)
    subprocess.run(["sh", stock.ROOT / "tests/uefi.sh", efi], check=True)
    first_entry.build(core, OUT, cp4a=True)
    entry = first_entry.test(None, library, folder, out=OUT, cp4a_index=index)
    replay(profile, entry["parked"])
    screen = entry_screen.run(core, root=OUT, cp4a_index=index)
    raw = (OUT / "entry.Image").read_bytes()
    verify_runs(entry, screen, raw)
    header = ram.header(cp4a=True)
    for directory in (OUT, efi, efi / "review/StallionPkg"):
        if (directory / "stallion_ranges.inc").read_text() != header:
            raise ValueError("inconsistent CP4A memory profile")
    data = review_image.pack(raw)
    layout = review_image.check(data, raw)
    if len(data) > 64 << 20:
        raise ValueError("offline diagnostic too large")
    wrapper.write_bytes(data)
    if wrapper.read_bytes() != data:
        raise ValueError("failed offline image readback")
    private_map.write_text(json.dumps(profile, indent=2) + "\n")
    files = [wrapper, private_map, OUT / "entry.Image", efi / "StallionReview.efi", efi / "STALLION_REVIEW.Fv",
             OUT / "stallion_ranges.inc"]
    digests = {p.relative_to(OUT).as_posix(): review_image.sha(p.read_bytes()) for p in files}
    result = dict(build=BUILD, sha256=digests, entry=entry, screen=screen, layout=layout,
                  secure_pt_bytes=56 << 20, replay_cases=4, physical_boot_ready=False, signed=False,
                  kernel_included=False, device_transport=False, placement_verified=False)
    report.write_text(json.dumps(result, indent=2) + "\n")
    print("Offline CP4A review passed. No device image authorized.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--archive", type=Path, help="prepare factory inputs")
    action.add_argument("--observation", type=Path, help="build using the private ABL summary")
    parser.add_argument("--edk2", type=Path)
    parser.add_argument("--mu", type=Path)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    if args.archive:
        prepare(args.archive, args.libfdt)
        validate_inputs(OUT / "inputs")
    elif args.edk2 and args.mu:
        review(args.edk2.resolve(), args.mu.resolve(), args.libfdt, args.observation)
    else:
        parser.error("the review requires --edk2 and --mu")
