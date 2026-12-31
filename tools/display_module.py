"""Identify display handover metadata in the pinned vendor_kernel_boot ramdisk."""
import hashlib
import re
import struct

if __package__:
    from . import boot_layout
else:
    import boot_layout

DRM = b"lib/modules/exynos-drm.ko"
LOAD = b"lib/modules/modules.load"
PANEL = b"lib/modules/panel-gs-staea.ko"


def members(raw):
    # Read only the three expected files in one newc stream. Never extract.
    found = {}
    pos = 0
    for _ in range(4096):
        header = raw[pos:pos + 110]
        if not re.fullmatch(rb"070701[0-9a-fA-F]{104}", header):
            raise ValueError("invalid newc header or missing trailer")
        mode = int(header[14:22], 16)
        size = int(header[54:62], 16)
        length = int(header[94:102], 16)
        pos += 110
        if not 2 <= length <= 4096 or pos + length > len(raw):
            raise ValueError("bad newc name length")
        name = bytes(raw[pos:pos + length - 1])
        if raw[pos + length - 1] or b"\0" in name:
            raise ValueError("bad newc name")
        start = boot_layout.align(pos + length, 4)
        pos = boot_layout.align(start + size, 4)
        if pos > len(raw):
            raise ValueError("truncated newc data")
        if name == b"TRAILER!!!":
            if size or any(raw[pos:]) or found.keys() != {DRM, PANEL, LOAD}:
                raise ValueError("incomplete or ambiguous module archive")
            return found
        if name in (DRM, PANEL, LOAD):
            if name in found or mode & 0o170000 != 0o100000 or not 0 < size <= 4 << 20:
                raise ValueError("invalid display module entry")
            found[name] = bytes(raw[start:start + size])
    raise ValueError("too many newc entries")


def platform_files(image, layout):
    # boot_layout.inspect has checked the vendor v4 header and table extent.
    page = layout["page"]
    start = boot_layout.align(layout["header"], page)
    size = layout["ramdisk"]
    table = start + boot_layout.align(size, page) + boot_layout.align(layout["dtb_bytes"], page)
    if (layout["fragments"] != 1 or table + 108 > len(image) or
            struct.unpack_from("<III32s", image, table) != (size, 0, 1, bytes(32))):
        raise ValueError("expected a single default platform fragment")
    files = members(boot_layout.unpack_legacy(image[start:start + size], 32 << 20))
    order = files[LOAD].splitlines()
    for path in (DRM, PANEL):
        if (order.count(path.split(b"/")[-1]) != 1 or files[path][:6] != b"\x7fELF\x02\x01" or
                files[path][16:20] != b"\x01\x00\xb7\x00"):
            raise ValueError("expected listed AArch64 display modules")
    module = files[DRM]
    markers = (b"name=exynos_drm", b"_decon_handover_check", b"memory-region", b"of_reserved_mem_lookup")
    if not all(b"\0" + token + b"\0" in module for token in markers):
        raise ValueError("unexpected Exynos DRM handover metadata")
    return files


def profile(image, layout):
    module = platform_files(image, layout)[DRM]
    return {"drm_sha256": hashlib.sha256(module).hexdigest(), "panel_and_drm_listed": True,
            "handover_markers_present": True, "early_scanout_verified": False}
