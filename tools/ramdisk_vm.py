"""Compare factory ramdisk lengths offline and generate independent QEMU fixtures."""
import argparse
from pathlib import Path
import struct
import zipfile

if __package__:
    from . import boot_layout, ramoops_vm
else:
    import boot_layout
    import ramoops_vm


# CP3A.261005.005 compressed lengths. Include every fragment for a size
# stress test. The phone bootloader's selection and order remain unknown.
SIZES = (23970643, 16863133, 6641020, 2690142)
# December factory sizes in the observed partition order. The two middle
# fragments share a vendor_boot section and have no inter-fragment padding.
CP4A_PARTS = (6643117, 24693550, 16871433, 2974563)


def fragments(data, info, types, config):
    page = info["page"]
    begin = boot_layout.align(info["header"], page)
    end = begin + info["ramdisk"]
    table = boot_layout.align(end, page) + boot_layout.align(info["dtb_bytes"], page)
    if (len(types) != info["fragments"] or table + 108 * len(types) > len(data) or
            struct.unpack_from("<I", data, 2124)[0] != config):
        raise ValueError("unexpected vendor table or bootconfig length")
    sizes = []
    pos = begin
    for index, expected in enumerate(types):
        size, offset, kind, _, ids = struct.unpack_from("<III32s64s", data, table + 108 * index)
        if (kind != expected or any(ids) or begin + offset != pos or size <= 4 or
                pos + size > end or data[pos:pos + 4] != boot_layout.LZ4_LEGACY):
            raise ValueError("unexpected vendor fragment")
        sizes.append(size)
        pos += size
    if pos != end:
        raise ValueError("incomplete vendor ramdisk coverage")
    return sizes


def verify(path):
    if __package__:
        from . import firmware, review_image, stock
    else:
        import firmware, review_image, stock
    prefix = "stallion-" + boot_layout.BUILD.lower()
    sizes = []
    with path.open("rb") as handle:
        if firmware.digest(handle) != review_image.FACTORY:
            raise ValueError("unexpected factory SHA-256")
        handle.seek(0)
        with zipfile.ZipFile(handle) as outer:
            item = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            with outer.open(item) as stream, zipfile.ZipFile(stream) as images:
                for name, types, config in (("vendor_boot.img", (1, 0), 38),
                                            ("vendor_kernel_boot.img", (1,), 0),
                                            ("init_boot.img", (), 0)):
                    data = images.read(stock.unique(images, name, 128 << 20))
                    info = boot_layout.inspect(name, data)
                    if types:
                        sizes.extend(fragments(data, info, types, config))
                    else:
                        sizes.append(info["ramdisk"])
    if tuple(sizes) != SIZES:
        raise ValueError("unexpected CP3A.261005.005 ramdisk sizes")


def literal_stream(archive, size):
    # LZ4 legacy blocks with literals only. Zero padding after TRAILER!!!
    # lets the VM exercise the compressed byte boundaries without using
    # any vendor executables. Keep each decoded stream 4-byte aligned.
    def block(n, payload=b""):
        extra, last = divmod(n - 15, 255)
        packed = b"\xf0" + b"\xff" * extra + bytes([last]) + payload.ljust(n, b"\0")
        return struct.pack("<I", len(packed)) + packed

    if size not in (*SIZES, *CP4A_PARTS) or len(archive) > 8192:
        raise ValueError("unexpected VM fragment or archive")
    chunk = 4 << 20
    count, left = divmod(size - 4, chunk + 6 + (chunk - 15) // 255)
    # Each short block emits 272 bytes in 279 encoded bytes. Choose the
    # number that permits a single aligned final literal run.
    for short in range(16):
        extra, last = divmod(left - 279 * short - 21, 256)
        final = 15 + extra * 255 + last
        if last < 255 and 8192 <= final <= chunk and final % 4 == 0:
            break
    else:
        raise ValueError("cannot fill VM fragment")
    stream = bytearray(boot_layout.LZ4_LEGACY)
    for i, n in enumerate([chunk] * count + [final] + [272] * short):
        stream.extend(block(n, archive if i == 0 else b""))
    if len(stream) != size:
        raise ValueError("wrong VM fragment length")
    return stream


def add_bootconfig(archive, wrong=False):
    # Synthetic test key only. The Linux bootconfig trailer covers padded text.
    data = b'vmprobe.handoff = "preserved"\n\0'
    if wrong:
        data = data.replace(b"preserved", b"different")
    data += bytes(-(len(archive) + len(data)) % 4)
    return archive + data + struct.pack("<II", len(data), sum(data)) + b"#BOOTCONFIG\n"


def assemble(init, missing=False, *, december=False):
    output = bytearray()
    sizes = CP4A_PARTS if december else SIZES
    for index, size in enumerate(sizes[:-1]):
        if december and index == 1:
            output.extend(bytes(-len(output) % 32))
        name = f"vm-part-{index}"
        body = b"missing" if missing and index == 1 else name.encode()
        archive = ramoops_vm.newc([(name, 0o100444, 0, 0, body), ("TRAILER!!!", 0, 0, 0, b"")])
        output.extend(literal_stream(archive, size))
    if december:
        output.extend(bytes(-len(output) % 32))
    output.extend(literal_stream(init, sizes[-1]))
    return output


def december_initrd(init, extent, *, missing=False, wrong=False):
    """Model the unknown post-copy area with zeros and a small synthetic trailer."""
    if type(extent) is not int or extent % 4 or not sum(CP4A_PARTS) < extent <= 64 << 20:
        raise ValueError("invalid CP4A VM initrd extent")
    data = assemble(init, missing, december=True)
    trailer = add_bootconfig(b"", wrong)
    spare = extent - len(data) - len(trailer)
    if not 0 <= spare <= 1 << 20:
        raise ValueError("unexpected VM bootconfig space")
    return data + bytes(spare) + trailer


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--factory", type=Path, required=True)
    verify(cli.parse_args().factory)
    print("Factory ramdisk lengths matched", SIZES, "total", sum(SIZES))
