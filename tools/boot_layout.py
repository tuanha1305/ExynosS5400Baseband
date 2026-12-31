"""Inspect the pinned Stallion Android 17 boot chain without writing partitions."""
import hashlib
import struct

if __package__:
    from . import uart
else:
    import uart

PAGE = 4096
HEADER = 1584
LZ4_LEGACY = b"\x02\x21\x4c\x18"
BUILD = "CP3A.261005.005"
BOOTLOADER = "stallion-17.0-15819938"
# AOSP mkbootimg defaults. These are a rejection fingerprint, never a load map.
DEFAULT_VENDOR_FIELDS = dict(kernel=0x10008000, ramdisk=0x11000000, tags=0x10000100, dtb=0x11f00000)


def vendor_fields(data):
    if len(data) < 2128 or data[:8] != b"VNDRBOOT" or struct.unpack_from("<I", data, 8)[0] != 4:
        raise ValueError("expected vendor v4 header")
    kernel, ramdisk = struct.unpack_from("<II", data, 16)
    tags, = struct.unpack_from("<I", data, 2076)
    dtb, = struct.unpack_from("<Q", data, 2104)
    return dict(kernel=kernel, ramdisk=ramdisk, tags=tags, dtb=dtb)


def vendor_placement(layout):
    """Require the known contradictory metadata before using this build's report."""
    if __package__:
        from . import ram
    else:
        import ram
    try:
        first = layout["vendor_boot.img"]["vendor_fields"]
        second = layout["vendor_kernel_boot.img"]["vendor_fields"]
        span = layout["boot.img"]["memory_bytes"]
    except (KeyError, TypeError) as exc:
        raise ValueError("missing vendor placement evidence") from exc
    if first != DEFAULT_VENDOR_FIELDS or second != first:
        raise ValueError("vendor v4 fields changed, review the pinned build")
    if type(span) is not int or span != 0x22a0000:
        raise ValueError("unexpected pinned GKI span")
    outside = sum(not any(lo <= address < hi for lo, hi in ram.RANGES) for address in first.values())
    inside = [key for key in ("ramdisk", "dtb")
              if first["kernel"] <= first[key] < first["kernel"] + span]
    if outside != 4 or len(inside) != 2:
        raise ValueError("unexpected vendor v4 placement profile")
    return dict(matching_headers=2, matches_mkbootimg_defaults=True, outside_ram=outside,
                starts_within_kernel=inside, runtime_load_verified=False, usable_as_load_map=False)


def align(n, page=PAGE):
    return (n + page - 1) // page * page


def unpack_legacy(data, limit=64 << 20):
    import lz4.block
    if data[:4] != LZ4_LEGACY:
        raise ValueError("expected legacy LZ4")
    output = bytearray()
    pos = 4
    while pos < len(data):
        if len(data) - pos < 4:
            raise ValueError("truncated LZ4 block header")
        size, = struct.unpack_from("<I", data, pos)
        pos += 4
        if not size or size > len(data) - pos or len(output) >= limit:
            raise ValueError("bad LZ4 block size")
        try:
            block = lz4.block.decompress(data[pos:pos + size], uncompressed_size=min(8 << 20, limit - len(output)))
        except lz4.block.LZ4BlockError as exc:
            raise ValueError("invalid or oversized LZ4 block") from exc
        if not block:
            raise ValueError("empty LZ4 block")
        output.extend(block)
        pos += size
    if not output:
        raise ValueError("missing legacy frame")
    return output


def arm64(raw):
    if len(raw) < 64 or raw[56:60] != b"ARM\x64":
        raise ValueError("missing AArch64 Image header")
    offset, size, flags = struct.unpack_from("<3Q", raw, 8)
    if offset or size < len(raw) or size > 64 << 20 or flags != 10:
        raise ValueError("unexpected Stallion Image placement or flags")
    return dict(image_bytes=len(raw), load_offset=offset, memory_bytes=size, flags=flags,
                pe_header=raw[:2] == b"MZ")


def footer(data):
    if len(data) < PAGE or len(data) % PAGE:
        raise ValueError("invalid Android partition size")
    magic, major, minor, original, offset, size = struct.unpack_from(">4sIIQQQ", data, len(data) - 64)
    if ((magic, major, minor) != (b"AVBf", 1, 0) or not PAGE <= original <= offset or
            offset % PAGE or size < 256 or offset + size > len(data) - 64 or
            data[offset:offset + 4] != b"AVB0"):
        raise ValueError("invalid AVB footer extent")
    auth, aux = struct.unpack_from(">QQ", data, offset + 12)
    if 256 + auth + aux != size:
        raise ValueError("invalid vbmeta size")
    return original


def header(data):
    if len(data) < PAGE or data[:8] != b"ANDROID!":
        raise ValueError("missing boot header")
    kernel, ramdisk, _, length, *reserved, version = struct.unpack_from("<9I", data, 8)
    signature, = struct.unpack_from("<I", data, HEADER - 4)
    end = PAGE + align(kernel) + align(ramdisk) + align(signature)
    if length != HEADER or version != 4 or any(reserved) or end > len(data) or any(data[HEADER:PAGE]):
        raise ValueError("invalid v4 boot header")
    return dict(kernel=kernel, ramdisk=ramdisk, signature=signature, header=length, page=PAGE, end=end)


def inspect(name, data):
    original = footer(data)
    result = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), original_bytes=original)
    if name in ("boot.img", "init_boot.img"):
        info = header(data)
        kernel, ramdisk = info["kernel"], info["ramdisk"]
        if bool(kernel) != (name == "boot.img") or bool(kernel) == bool(ramdisk) or info["signature"]:
            raise ValueError("unexpected split boot layout")
        raw = unpack_legacy(data[PAGE:PAGE + kernel + ramdisk])
        if kernel:
            info.update(arm64(raw))
            if original != info["end"] + 16384 or data[info["end"]:info["end"] + 4] != b"AVB0":
                raise ValueError("expected embedded GKI metadata")
            info["gki_region_bytes"] = 16384
        elif original != info["end"] or raw[:6] != b"070701":
            raise ValueError("unexpected init_boot ramdisk")
        result.update(info)
        result["console_args"] = uart.arguments(data[44:1580].split(b"\0", 1)[0].decode("ascii"))
    elif name in ("vendor_boot.img", "vendor_kernel_boot.img"):
        version, page = struct.unpack_from("<II", data, 8)
        ramdisk, = struct.unpack_from("<I", data, 24)
        length, dtb, _, table, count, stride, config = struct.unpack_from("<IIQIIII", data, 2096)
        if (data[:8] != b"VNDRBOOT" or (version, page, length, stride) != (4, 2048, 2128, 108) or
                not count or table != count * stride or bool(dtb) != (name == "vendor_kernel_boot.img") or
                sum(align(n, page) for n in (length, ramdisk, dtb, table, config)) != original):
            raise ValueError("invalid vendor boot layout")
        result.update(page=page, header=length, ramdisk=ramdisk, dtb_bytes=dtb, fragments=count,
                      vendor_fields=vendor_fields(data))
        result["console_args"] = uart.arguments(data[28:2076].split(b"\0", 1)[0].decode("ascii"))
    elif name == "dtbo.img":
        if struct.unpack_from(">II", data) != (0xd7b7ab1e, original):
            raise ValueError("invalid overlay table")
    else:
        raise ValueError("unsupported boot partition")
    return result
