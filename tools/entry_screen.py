"""Test ARM64 entry rendering in QEMU shared RAM. No display device or phone."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

if __package__:
    from . import bootloader, first_entry, ram, review_image
else:
    import bootloader
    import first_entry
    import ram
    import review_image

WIDTH, HEIGHT, PITCH = 1080, 2424, 4352
RAM_BASE, FRAME, SIZE, GUARD = 0x40000000, 0x82000000, 0xb00000, 4096
FB = "/chosen/framebuffer@82000000"
DECON = "/drmdecon@19470000"
PANEL = "/gs-drm-connector/panel@0"
ABL = f"/reserved-memory/abl@{bootloader.ABL[0]:x}"
OUT = first_entry.OUT / "vm-screen"
# Reviewed RGB scanlines including the PNG zero filter byte on each row.
EXPECTED = {
    1: "2debdbd0c03a5d35f770fa9c23ca8d0a2c523210156baaf468a7d28c9b2b3b75",
    2: "6da36cef4ee5aa83eeae86319a1177627cba598420cabe71897c657dc916252b",
}


def put(dt, kind, *args):
    subprocess.run(["fdtput", "-t", kind, dt, *args], check=True)


def fixture(dt, *, abl_node=ABL, split_banks=False, cp4a=False):
    # Model missing banks and exclusions as metadata only. The VM backs just
    # the low slice used for the test image, tree and scratch surface.
    cells = []
    for base in ram.BANKS:
        desc = [f"{base >> 32:x}", f"{base & 0xffffffff:x}", f"{ram.BANK_BYTES:x}"]
        if split_banks:
            if base == ram.BANKS[0]:
                continue  # Keep the original single bank from the MP tree.
            node = f"/memory@{base:x}"
            subprocess.run(["fdtput", "-c", dt, node], check=True)
            put(dt, "s", node, "device_type", "memory")
            put(dt, "x", node, "reg", *desc)
        else:
            cells.extend(desc)
    if cells:
        put(dt, "x", "/memory@80000000", "reg", *cells)
    start, end = bootloader.ABL
    subprocess.run(["fdtput", "-c", dt, abl_node], check=True)
    put(dt, "x", abl_node, "reg", "0", f"{start:x}", f"{end-start:x}")
    put(dt, "x", abl_node, "no-map")
    for i, name in enumerate(("pkvm_guest_firmware", "sec_dram", "sec_pt"), 1):
        node = "/reserved-memory/" + name
        subprocess.run(["fdtput", "-c", dt, node], check=True)
        if cp4a and i >= 2:
            lo, hi = ram.cp4a_secure()[i - 2]
            put(dt, "x", node, "reg", "0", f"{lo:x}", f"{hi-lo:x}")
        else:
            put(dt, "x", node, "reg", "9", f"{0x200000 + 0x2000*i:x}", "1000")
        put(dt, "x", node, "no-map")
    add_framebuffer(dt)


def add_framebuffer(dt, *, pitch=PITCH):
    """Add only the synthetic QEMU surface, preserving existing memory metadata."""
    subprocess.run(["fdtput", "-c", dt, FB], check=True)
    put(dt, "s", FB, "compatible", "simple-framebuffer")
    put(dt, "s", FB, "format", "x8r8g8b8")
    put(dt, "x", FB, "reg", "0", f"{FRAME:x}", f"{SIZE:x}")
    for key, value in (("width", WIDTH), ("height", HEIGHT), ("stride", pitch)):
        put(dt, "i", FB, key, str(value))
    for key, node in (("display", DECON), ("panel", PANEL)):
        handle = subprocess.check_output(["fdtget", "-t", "x", dt, node, "phandle"], text=True)
        put(dt, "x", FB, key, handle.strip())


def capture(data, el, *, pitch=None):
    """Check all unused bytes and export the actual XRGB rows as lossless RGB."""
    pitch = PITCH if pitch is None else pitch
    if pitch not in (WIDTH * 4, PITCH) or HEIGHT * pitch > SIZE:
        raise ValueError("unsupported VM pitch")
    if (len(data) != SIZE + 2 * GUARD or data[:GUARD] != b"\xa5" * GUARD or
            data[GUARD + HEIGHT * pitch:] != b"\xa5" * (SIZE + GUARD - HEIGHT * pitch)):
        raise ValueError("screen guard or trailing storage changed")
    rgb = bytearray()
    for y in range(HEIGHT):
        start = GUARD + y * pitch
        row = data[start:start + pitch]
        if row[WIDTH * 4:] != b"\xa5" * (pitch - WIDTH * 4):
            raise ValueError("screen row padding changed")
        pixels = row[:WIDTH * 4]
        if pixels[3::4] != bytes(WIDTH):
            raise ValueError("incomplete XRGB row")
        line = bytearray(3 * WIDTH)
        line[::3], line[1::3], line[2::3] = pixels[2::4], pixels[1::4], pixels[::4]
        rgb.extend(b"\0" + line)

    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

    digest = hashlib.sha256(rgb).hexdigest()
    if digest != EXPECTED[el]:
        raise ValueError(f"EL{el} unexpected RGB scanlines {digest}")
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
           chunk(b"IDAT", zlib.compress(rgb)) + chunk(b"IEND", b""))
    return digest, png


def run(core, *, root=first_entry.OUT, cp4a_index=None):
    cp4a = cp4a_index is not None
    out = root / "vm-screen"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        folder = Path(temp)
        first_entry.build(core, folder, screen=True, cp4a=cp4a)
        image, dt, memory = folder / "vm-screen.bin", folder / "test.dtb", folder / "vm.ram"
        try:
            review_image.pack(image.read_bytes())
        except ValueError as exc:
            if "missing AArch64 Image header" not in str(exc):
                raise
        else:
            raise ValueError("offline packer accepted QEMU-only renderer")
        symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
        parked, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T parked")]
        index = cp4a_index if cp4a else 0
        stock = root / f"inputs/mp-{index}.dtb"
        report = json.loads((root / "entry.json").read_text())
        source = stock.read_bytes()
        if review_image.sha(source) != report["stock_inputs"][index]:
            raise ValueError("reference tree changed")
        dt.write_bytes(source)
        fixture(dt, cp4a=cp4a, split_banks=cp4a)
        valid = dt.read_bytes()
        cases = [
            ("valid", 0, 0, None),
            ("unmodified stock", 0xe0, 0, None),
            ("wrong display", 0x80, 0, ("x", FB, "display", "0")),
            ("disabled panel", 0x80, 0, ("s", PANEL, "status", "disabled")),
            ("short row", 1, -1, ("i", FB, "stride", "4316")),
            ("different pitch", 0, 0, ("i", FB, "stride", "4320")),
            ("different base", 0, 0, ("x", FB, "reg", "0", "82001000", "b00000")),
            ("different extent", 0, 0, ("x", FB, "reg", "0", "82000000", "aff000")),
            ("wrong board", 2, -1, ("s", "/", "model", "OTHER")),
            ("image overlaps", 0, 1, ("x", FB, "reg", "0", "80200000", "b00000")),
            ("initrd overlaps", 0, 8, None),
        ]
        if cp4a:
            cases.extend((name, 0x80, 0, change) for name, *change in first_entry.route_cases(dt))
            owner = "/reserved-memory/display@82000000"
            subprocess.run(["fdtput", "-c", dt, owner], check=True)
            put(dt, "x", owner, "reg", "0", "82000000", "b00000")
            put(dt, "x", owner, "phandle", "fe0001")
            put(dt, "x", FB, "memory-region", "fe0001")
            owned = dt.read_bytes()
            cases.append(("valid owner", 0, 0, None))
            (dram, _), (pt, _) = ram.cp4a_secure()
            cases.extend([
                ("short secure PT", 0x40, 0, ("x", "/reserved-memory/sec_pt", "reg", "0", f"{pt:x}", "80000")),
                ("moved secure PT", 0x40, 0, ("x", "/reserved-memory/sec_pt", "reg", "0", f"{pt+4096:x}", "3800000")),
                ("short secure DRAM", 0x40, 0, ("x", "/reserved-memory/sec_dram", "reg", "0", f"{dram:x}", "1000")),
            ])
        sentinel = b"\xa5" * (SIZE + 2 * GUARD)
        results = {}
        for name, flags, layout, change in cases:
            dt.write_bytes(source if name == "unmodified stock" else valid)
            if cp4a and name in ("valid owner", "owner IOVA"):
                dt.write_bytes(owned)
            if change:
                put(dt, *change)
            if name == "initrd overlaps":
                put(dt, "x", "/chosen", "linux,initrd-start", "82000000")
                put(dt, "x", "/chosen", "linux,initrd-end", "82001000")
            print(name, flush=True)
            for el in (1, 2):
                with memory.open("wb") as stream:
                    stream.truncate(1152 << 20)
                    stream.seek(FRAME - RAM_BASE - GUARD)
                    stream.write(sentinel)
                first_entry.exercise(image, parked, dt, 0x80200000, el == 2, flags,
                                     layout=layout % (1 << 64), screen_ram=memory)
                with memory.open("rb") as stream:
                    stream.seek(FRAME - RAM_BASE - GUARD)
                    data = stream.read(len(sentinel))
                if name in ("valid", "valid owner"):
                    results[el] = capture(data, el)
                elif data != sentinel:
                    raise ValueError(f"unexpected framebuffer write in {name}")
        for el, (_, png) in results.items():
            (out / f"entry-el{el}.png").write_bytes(png)
        summary = dict(qemu_runs=2 * len(cases), unchanged_buffers=2 * (len(cases) - (2 if cp4a else 1)),
                       scanlines_sha256={el: result[0] for el, result in results.items()},
                       hardware_scanout_verified=False, physical_boot_ready=False)
        (out / "screen.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    run(parser.parse_args().edk2.resolve())
