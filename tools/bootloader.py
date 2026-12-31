"""Read-only, build-specific inventory of the stock Stallion FBPK and GCF."""
import hashlib
import struct

if __package__:
    from . import boot_layout
    from .inventory import Tree
else:
    import boot_layout
    from inventory import Tree

IMAGE_SHA = "a42e52ff1e1f4f99e767a85b1c67ad5921cf132db01f949efb9cc07b429b3ea7"
GCF_SHA = "bccaf98cf54098d71862c7ffcf7f3132be8a0bd8922d71436fc22645f7c64bf7"
# Union of the pinned GCF's low-bank records. Exclude only, even when the
# runtime DTB omits a range. Never infer the current owner or usable space.
ABL = (0xf8800000, 0xf8c00000)
EXCLUSIONS = ((0xa0000000, 0xa0201000), (0xb6200000, 0xc0000000),
              (0xe0000000, 0xe0080000), ABL)


def expected_profile():
    return {"low_bank_records": 12, "merged_ranges": len(EXCLUSIONS),
            "excluded_bytes": sum(hi - lo for lo, hi in EXCLUSIONS),
            "abl_candidate_bytes": ABL[1] - ABL[0], "live_ownership_verified": False}


def components(image, *, version=boot_layout.BOOTLOADER):
    """Check the observed FBPK v2 layout, not a general-purpose unpacker."""
    if len(image) < 112 or struct.unpack_from("<4sIII", image) != (b"FBPK", 2, 112, 104):
        raise ValueError("unexpected FBPK header")
    if (image[16:32] != b"ripcurrentpro".ljust(16, b"\0") or
            image[32:100] != version.encode().ljust(68, b"\0")):
        raise ValueError("unexpected FBPK identity")
    block, count, total = struct.unpack_from("<III", image, 100)
    if (block, count, total) != (512, 17, len(image)) or 112 + count * 104 > total:
        raise ValueError("unexpected FBPK table")
    selected = {}
    end = 112 + count * 104
    for i in range(count):
        pos = 112 + i * 104
        kind, field, offset, size = struct.unpack_from("<I76sQQ", image, pos)
        name, sep, padding = field.partition(b"\0")
        if (kind != (2 if name == b"ufsfwupdate" else 1) or not name or not sep or any(padding) or not size or
                offset != boot_layout.align(end, block) or offset + size > total):
            raise ValueError("invalid FBPK member")
        end = offset + size
        if name in (b"abl", b"gcf"):
            if name in selected:
                raise ValueError("duplicate bootloader component")
            selected[name] = image[offset:end]
    if end != total or selected.keys() != {b"abl", b"gcf"}:
        raise ValueError("incomplete FBPK")
    return selected[b"abl"], selected[b"gcf"]


def carveouts(tree):
    if tree.prop("/mem-co", "compatible") != b"gc, zuma\0":
        raise ValueError("unexpected GCF platform")
    records = {}
    for node in tree.children("/mem-co"):
        raw = [tree.prop(node, key) for key in ("base", "size")]
        if node in records or any(len(field) != 4 for field in raw):
            raise ValueError("invalid GCF record")
        base, size = struct.unpack(">II", b"".join(raw))
        end = base + size
        if end > 1 << 32 or base < 0x80000000 < end or (base >= 0x80000000 and not size):
            raise ValueError("invalid GCF interval")
        records[node] = (base, end)
    dram = sorted(pair for pair in records.values() if pair[0] >= 0x80000000)
    # Different stages may describe the same bytes. Merge nested and
    # adjacent intervals without counting them twice or filling gaps.
    union = []
    for lo, hi in dram:
        if union and lo <= union[-1][1]:
            start, stop = union[-1]
            union[-1] = start, max(stop, hi)
        else:
            union.append((lo, hi))
    if (len(dram) != expected_profile()["low_bank_records"] or tuple(union) != EXCLUSIONS or
            records.get("/mem-co/ABL") != ABL):
        raise ValueError("GCF exclusions differ from the diagnostic profile")
    return expected_profile()


def memory_profile(gcf, library, *, expected_sha=None):
    if expected_sha is None:
        expected_sha = GCF_SHA
    if len(gcf) != 8192 or hashlib.sha256(gcf).hexdigest() != expected_sha:
        raise ValueError("unexpected GCF component")
    # The registry starts after this build's wrapper. Resolve its relative
    # offset instead of treating every DTB signature as a candidate table.
    payload = gcf[4120:]

    def dtb(start):
        if start < 0 or start + 40 > len(payload):
            raise ValueError("invalid GCF tree offset")
        size, = struct.unpack_from(">I", payload, start + 4)
        if size < 40 or start + size > len(payload):
            raise ValueError("invalid GCF tree size")
        return Tree.standalone(library, payload[start:start + size]), start + size

    registry, end = dtb(0)
    if (registry.prop("/dtb-registry", "compatible") != b"gc, zuma\0" or
            registry.prop("/dtb-registry/mem-co", "load-address") != struct.pack(">I", end)):
        raise ValueError("invalid GCF memory tree reference")
    tree, end = dtb(end)
    if any(payload[end:]):
        raise ValueError("unexpected GCF trailing data")
    return carveouts(tree)


def tree_diagnostics(abl):
    """Presence of log strings only. Never treat them as an OEM command API."""
    def exact(item):
        return b"\0" + item + b"\0" in abl

    return {
        "dtb_label": exact(b"dtbdump"),
        "status_text": exact(b"INFOdtbdump %s"),
        "mode_change_text": exact(b"FAILdtbdump [enable|disable]"),
        "staging_hint": exact(b'INFO"fastboot get_staged dtbdump.bin"'),
        "memory_node_text": exact(b"/memory@%llx"),
        "initrd_field_text": exact(b"linux,initrd-start") and exact(b"linux,initrd-end"),
        "device_support_verified": False,
        "read_only_operation_verified": False,
        "post_fixup_tree_verified": False,
    }


def inspect(image, library):
    if hashlib.sha256(image).hexdigest() != IMAGE_SHA:
        raise ValueError("unexpected Stallion bootloader digest")
    abl, gcf = components(image)

    def labels(*names):
        return all(b"\0" + name + b"\0" in abl for name in names)

    return {"image_sha256": IMAGE_SHA, "version": boot_layout.BOOTLOADER,
            "gcf": memory_profile(gcf, library),
            "tree_diagnostics": tree_diagnostics(abl),
            "abl_panel_labels": labels(b"staea_lcd_get_chip_id", b"Boot/Splash1080x2424.bmp"),
            "abl_other_geometry": labels(b"Boot/Splash1344x2992.bmp"),
            "abl_protocol_labels": labels(b"getvar:", b"download:", b"max-download-size"),
            "abl_boot_label": labels(b"boot"),
            "temporary_boot": "unverified", "early_scanout_verified": False}
