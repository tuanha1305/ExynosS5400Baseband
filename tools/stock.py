"""Read the documented Android DT formats from an already checked factory ZIP."""
import hashlib
import json
from pathlib import Path
import struct
import zipfile

if __package__:
    from . import debug_logs, ramoops, stallion, typec, uart
    from .inventory import Tree, inventory, select_overlay
else:
    import debug_logs
    import ramoops
    import stallion
    import typec
    import uart
    from inventory import Tree, inventory, select_overlay

ROOT = Path(__file__).resolve().parents[1]


def unique(archive, name, limit):
    matches = [i for i in archive.infolist() if i.filename == name]
    if len(matches) != 1 or not 0 < matches[0].file_size <= limit:
        raise ValueError(f"expected one bounded {name}")
    return matches[0]


def dtbs(image):
    # Android vendor boot v4. Header and vendor ramdisks are padded independently.
    if len(image) < 2128 or image[:8] != b"VNDRBOOT":
        raise ValueError("invalid vendor kernel boot image")
    version, page = struct.unpack_from("<II", image, 8)
    ramdisk, = struct.unpack_from("<I", image, 24)
    header, length = struct.unpack_from("<II", image, 2096)
    if version != 4 or header != 2128 or page not in (2048, 4096, 8192, 16384):
        raise ValueError("unsupported vendor boot layout")
    pos = sum((n + page - 1) // page * page for n in (header, ramdisk))
    end = pos + length
    if not length or end > len(image):
        raise ValueError("missing or truncated DTB section")
    while pos < end:
        if end - pos < 40:
            raise ValueError("truncated DTB header")
        magic, size = struct.unpack_from(">II", image, pos)
        if magic != 0xd00dfeed or not 40 <= size <= end - pos:
            raise ValueError("invalid concatenated DTB")
        yield image[pos:pos + size]
        pos += size


def compare(dtbo, vendor, libfdt, board, index):
    expected = json.loads((ROOT / "boards/mp.json").read_text())[board]
    ident = int(expected["dtbo_id"], 16)
    if len(dtbo) < 32:
        raise ValueError("truncated DTBO image")
    # The partition includes padding and verification data outside the table.
    length, = struct.unpack_from(">I", dtbo, 4)
    overlay = select_overlay(dtbo[:length], ident, expected_index=index)
    bases = []
    for seq, base in enumerate(dtbs(vendor)):
        merged = Tree(libfdt, base, overlay)
        actual = json.loads(json.dumps(inventory(merged, board, ident)))
        if actual != expected:
            keys = sorted(k for k in actual.keys() | expected.keys()
                          if actual.get(k) != expected.get(k))
            raise ValueError(f"stock DTB {seq} differs from board profile in {keys}")
        if board == "stallion":
            stallion.validate(merged, seq)
        bases.append(hashlib.sha256(base).hexdigest())
    return {"dtbo_id": expected["dtbo_id"], "dtbo_rev": expected["dtbo_rev"],
            "overlay_sha256": hashlib.sha256(overlay).hexdigest(),
            "matched_bases": len(bases), "base_sha256": bases}


def check_images(outer, libfdt, board, build, radio, index, digest, *, boot=False):
    prefix = f"{board}-{build.lower()}"
    package = unique(outer, f"{prefix}/image-{prefix}.zip", 6 * 1024**3)
    if package.compress_type != zipfile.ZIP_STORED:
        raise ValueError("expected stored image archive")
    limits = {"android-info.txt": 65536, "dtbo.img": 32 << 20,
              "vendor_kernel_boot.img": 128 << 20, "modem.img": 1024**3}
    layout = {}
    if boot:
        if __package__:
            from . import boot_layout, bootloader, display_module, uefi
        else:
            import boot_layout
            import bootloader
            import display_module
            import uefi
        if build != boot_layout.BUILD:
            raise ValueError("boot layout check requires the pinned Android 17 build")
        limits.update({"boot.img": 64 << 20, "init_boot.img": 8 << 20, "vendor_boot.img": 64 << 20})
    data = {}
    with outer.open(package) as stream, zipfile.ZipFile(stream) as inner:
        entries = [unique(inner, name, size) for name, size in limits.items()]
        for entry in sorted(entries, key=lambda e: e.header_offset):
            if entry.filename == "modem.img":
                with inner.open(entry) as modem:
                    data[entry.filename] = {"bytes": entry.file_size, "sha256": digest(modem)}
            else:
                raw = inner.read(entry)
                if boot and entry.filename.endswith(".img"):
                    layout[entry.filename] = boot_layout.inspect(entry.filename, raw)
                if entry.filename not in ("boot.img", "init_boot.img", "vendor_boot.img"):
                    data[entry.filename] = raw
    lines = data["android-info.txt"].decode("ascii").splitlines()
    for name, value in (("board", board), ("version-baseband", radio)):
        key = f"require {name}="
        if [line for line in lines if line.startswith(key)] != [key + value]:
            raise ValueError(f"unexpected {name} requirement in android-info.txt")
    result = compare(data["dtbo.img"], data["vendor_kernel_boot.img"], libfdt, board, index)
    report = {"stock_tree": result, "modem_image": data["modem.img"]}
    if boot:
        report["vendor_placement"] = boot_layout.vendor_placement(layout)
        name = f"{prefix}/bootloader-{board}-{boot_layout.BOOTLOADER}.img"
        report["bootloader_package"] = bootloader.inspect(outer.read(unique(outer, name, 32 << 20)), libfdt)
        report["display_module"] = display_module.profile(data["vendor_kernel_boot.img"],
                                                          layout["vendor_kernel_boot.img"])
        if [s for s in lines if s.startswith("require version-bootloader=")] != [
                "require version-bootloader=" + boot_layout.BOOTLOADER]:
            raise ValueError("unexpected bootloader requirement")
        size = uefi.display_profile()
        table = data["dtbo.img"]
        overlay = select_overlay(table[:struct.unpack_from(">I", table, 4)[0]], 0x61306, expected_index=8)
        displays = []
        serial = []
        ports = []
        logs = []
        debug = []
        for base in dtbs(data["vendor_kernel_boot.img"]):
            merged = Tree(libfdt, base, overlay)
            uefi.check_tree(merged, size)
            displays.append(uefi.stock_display_handoff(merged))
            serial.append(uart.stock_tree(merged))
            ports.append(typec.profile(merged))
            logs.append(ramoops.profile(merged))
            debug.append(debug_logs.profile(merged))
        report["display_handoff"] = displays
        report["uart"] = {"trees": serial, "external_capture_verified": False}
        report["typec"] = ports
        report["ramoops"] = logs
        report["debug_logs"] = debug
        if result["matched_bases"] != 4:
            raise ValueError("expected four Android 17 base trees")
        report.update(boot_layout=layout, bootloader=boot_layout.BOOTLOADER, overlay_index=8)
    return report
