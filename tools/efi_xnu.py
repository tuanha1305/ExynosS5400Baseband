"""QEMU-only FAT delivery for trusted locally built Stallion kernels."""
import hashlib
import json
from pathlib import Path
import secrets
import socket
import struct
import subprocess

if __package__:
    from . import ramdisk_vm, ramfb, ramoops_vm
else:
    import ramdisk_vm, ramfb, ramoops_vm

MEDIA = 64 << 20
ADDRESS = 0x60000000
BOOT = Path(__file__).resolve().parents[1] / "build/bootshim"
MARKERS = ("EL1", "FDT HOB captured", "DXE Boot Services verified", "BDS FAT mounted",
           "EFI application entered from FAT", "Timer callbacks verified",
           "GOP 1080x2424 pitch 4352 verified", "GOP boot video captured",
           "XNU segments and boot metadata installed", "Loader memory map verified",
           "ExitBootServices complete", "Entering physical XNU at EL1")


# Independent oracle for QEMU's dedicated ramfb. Boot_Video and PE_Video
# have different field orders. Do not derive either from the guest's values.
VIDEO = struct.pack("<6Q", 0x4c000000, 0, 4352, 1080, 2424, 32)


def check_pe_video(state):
    """Check the pinned ARM64 PE_state at PE_create_console before remapping."""
    if len(state) != 138 or struct.unpack_from("<I", state)[0] != 1:
        raise RuntimeError("XNU platform state unavailable")
    base, pitch, width, height, depth, graphics = struct.unpack_from("<6Q", state, 8)
    if ((base, pitch, width, height, depth, graphics) != (0x4c000000, 4352, 1080, 2424, 32, 0) or
            state[56:81] != b"BBBBBBBBGGGGGGGGRRRRRRRR\0" or state[136:138] != b"\x00\x01"):
        raise RuntimeError("XNU platform video does not match the VM GOP")
    return dict(base=hex(base), pitch=pitch, width=width, height=height, depth=depth, graphics=graphics)


def check_console(info, read):
    """Check ARM64 vc_info and sample six EFI color bars through XNU's virtual alias."""
    height, width, depth, pitch, virt = struct.unpack_from("<4IQ", info)
    physical, = struct.unpack_from("<Q", info, 64)
    if ((height, width, depth, pitch, physical) != (2424, 1080, 32, 4352, 0x4c000000) or
            virt < 0xffff000000000000 or virt % 4096 or virt + pitch * height > 1 << 64):
        raise RuntimeError("unexpected XNU console mapping")
    for i, color in enumerate((0x61efd0, 0x44bafa, 0x8b93ff, 0xe385bf, 0xff8875, 0xffd477)):
        offset = 2252 * pitch + (160 + 152 * i) * 4
        if read(virt + offset, 3) != color.to_bytes(3, "little"):
            raise RuntimeError("XNU console pixel mismatch")
    return dict(virtual=hex(virt), physical=hex(physical), color_bars=6)


def console_markers(rgb, font):
    """Match exact 8x16 glyphs from the running kernel, without exporting console text."""
    if len(rgb) != 1080 * 2424 * 3 or len(font) != 128 * 16:
        raise ValueError("invalid VM raster or font")
    markers = {"darwin": b"Darwin Kernel Version", "screen": b"initialize_screen: b=4C000000"}
    stride = 1080 * 3
    results = {}
    for key, label in markers.items():
        rows = [b"".join(b"\xff\xff\xff" if font[16 * c + line] & (1 << x) else b"\0\0\0"
                         for c in label for x in range(8)) for line in range(16)]
        anchor = max(range(16), key=lambda line: rows[line].count(255))
        if b"\xff" not in rows[anchor]:
            raise ValueError("empty XNU font")
        pos = rgb.find(rows[anchor])
        while pos != -1:
            start = pos - anchor * stride
            if (start >= 0 and start % stride % 24 == 0 and start // stride % 16 == 0 and
                    start % stride + len(rows[anchor]) <= stride and
                    all(rgb.startswith(row, start + line * stride) for line, row in enumerate(rows))):
                results[key] = True
                break
            pos = rgb.find(rows[anchor], pos + 1)
        else:
            raise RuntimeError(f"missing {key} marker on QEMU console")
    return results


def qmp(folder, commands):
    """Query the paused VM through its private QMP socket, independently of GDB."""
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(4)
        client.connect(str(folder / "qmp"))
        with client.makefile("rb") as replies:
            if "QMP" not in json.loads(replies.readline()):
                raise RuntimeError("no QMP greeting")
            for cmd in [{"execute": "qmp_capabilities"}, *commands]:
                client.sendall(json.dumps(cmd).encode() + b"\n")
                while True:
                    reply = json.loads(replies.readline())
                    if "event" not in reply:
                        break
                if "return" not in reply:
                    raise RuntimeError("VM capture failed")


def scanout(folder, stage, png=None):
    target = folder / (stage + ".ppm")
    commands = [{"execute": "screendump", "arguments": {"filename": str(target), "format": "ppm"}}]
    if png:
        commands.append({"execute": "screendump", "arguments": {"filename": str(png), "format": "png"}})
    qmp(folder, commands)
    ppm = target.read_bytes()
    if stage == "entry":
        ramfb.check_screen(ppm, False, application=True)
    else:
        header = b"P6\n1080 2424\n255\n"
        if not ppm.startswith(header) or len(ppm) != len(header) + 1080 * 2424 * 3:
            raise RuntimeError("VM display changed geometry")
    return hashlib.sha256(ppm).hexdigest()


def cp4a_extent(observation):
    """Only the validated byte count crosses from the private record into the VM fixture."""
    from . import cp4a
    if observation.is_symlink() or not observation.is_file() or observation.stat().st_size > 1 << 20:
        raise ValueError("invalid CP4A observation file")
    record = json.loads(observation.read_bytes())
    if not isinstance(record, dict):
        raise ValueError("missing CP4A observation")
    cp4a.validate_observation(record)
    start, end = record["initrd"]
    if (end - start) % 4 or record["remaining"] < len(ramdisk_vm.add_bootconfig(b"")):
        raise ValueError("CP4A extent cannot hold aligned VM bootconfig")
    return end - start


def external_initrd(path, *, december_bytes=None):
    # A fresh marker in a synthetic CPIO, never executed or passed to XNU as md0.
    archive = ramoops_vm.newc([("probe", 0o100444, 0, 0, secrets.token_bytes(32)),
                                ("TRAILER!!!", 0, 0, 0, b"")])
    if december_bytes is None:
        data = ramdisk_vm.add_bootconfig(ramdisk_vm.assemble(archive))
    else:
        data = ramdisk_vm.december_initrd(archive, december_bytes)
        if len(data) != december_bytes:
            raise ValueError("CP4A VM extent changed")
    path.write_bytes(data)
    return dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())


def require_readbacks(rd, *, december, wrong_board, pid1):
    required = {"sec_bytes_checked", "xnu_bytes_checked"}
    if december and not wrong_board:
        required.add("bootstrap_bytes_checked")
        if pid1:
            required.add("pid1_bytes_checked")
    if ({k for k in rd if k.endswith("_bytes_checked")} != required or
            any(rd[k] != rd["size"] for k in required)):
        raise RuntimeError("missing or unexpected external ramdisk evidence")


STORES = struct.Struct("<6Q")


def store_plugin(folder, header, size):
    """Build the optional single-vCPU TCG observer in a fresh guest directory."""
    from . import cp4a_access, inventory
    if not 0 < size <= 64 << 20 or "," in str(folder):
        raise ValueError("invalid VM store trace")
    (folder / "qemu-plugin.h").write_bytes(inventory.checked(header, cp4a_access.HEADER))
    source = BOOT.parents[1] / "tests/efi_stores.c"
    subprocess.run(["cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-I.",
                    source, "-o", "stores.so"], cwd=folder, check=True)
    # QEMU's -initrd placement is independently checked at SEC through x0.
    (folder / "stores.map").write_bytes(STORES.pack(0x48000000, 0x48000000 + size, 0, 0, 0, 0))
    return f"{folder / 'stores.so'},map={folder / 'stores.map'}"


def store_counts(folder, rd, previous=None):
    start, end, stores, unknown, overlap, frame = STORES.unpack((folder / "stores.map").read_bytes())
    if (start != rd["start"] or end != start + rd["size"] or not 0 < frame <= stores or
            (previous and (stores <= previous["stores"] or frame < previous["framebuffer"]))):
        raise RuntimeError("inactive or inconsistent VM store observer")
    if unknown or overlap:
        raise RuntimeError(f"VM store trace has {unknown} unknown and {overlap} initrd stores")
    return dict(stores=stores, framebuffer=frame, unknown=unknown, initrd=overlap)


def incoming_tree(folder, address, read, size):
    # QEMU virt only. Check the actual x0 and /chosen after the shim copies its payload.
    if address & 7 or not 0x40000000 <= address <= 0x90000000 - 40:
        raise ValueError("invalid VM DTB address")
    magic, length = struct.unpack(">II", read(address, 8))
    if magic != 0xd00dfeed or not 40 <= length <= 2 << 20 or address + length > 0x90000000:
        raise ValueError("invalid VM DTB header")
    tree = folder / "incoming.dtb"
    tree.write_bytes(read(address, length))
    bounds = []
    for key in ("start", "end"):
        cells = subprocess.check_output(["fdtget", "-t", "x", tree, "/chosen", "linux,initrd-" + key]).split()
        if len(cells) != 2 or int(cells[0], 16):
            raise ValueError("unexpected VM ramdisk encoding")
        bounds.append(int(cells[1], 16))
    start, end = bounds
    if (start != 0x48000000 or size <= 0 or end - start != size or end > 0x4c000000 or
            (start < address + length and address < end)):
        raise ValueError("unexpected VM ramdisk placement")
    return start


def verify_external(folder, evidence):
    target = folder / "ramdisk.readback"
    target.unlink(missing_ok=True)
    qmp(folder, [{"execute": "pmemsave", "arguments": {
        "val": evidence["start"], "size": evidence["size"], "filename": str(target)}}])
    data = target.read_bytes()
    if (len(data) != evidence["size"] or hashlib.sha256(data).hexdigest() != evidence["sha256"] or
            data != (folder / "incoming.initrd").read_bytes()):
        raise RuntimeError("external VM ramdisk changed")
    return len(data)


def samples(layout, ram, entry):
    """Cross-check EFI-loaded memory against the independent direct runner at entry."""
    def block(address, length):
        off = address - layout.physical
        if off < 0 or length <= 0 or off + length > len(ram):
            raise ValueError("invalid EFI readback range")
        return ram[off:off + length]

    tree_size, = struct.unpack("<I", block(layout.args + 104, 4))
    args = bytearray(block(layout.args, 0x480))
    if any(args[40:88]):
        raise ValueError("the EFI disk must not supply boot video")
    args[40:88] = VIDEO
    return {layout.image: block(layout.image, 4096), entry: block(entry, 64),
            layout.args: bytes(args), layout.tree: block(layout.tree, tree_size)}


def make_disk(path, kernel, metadata, *, retry=False):
    if not 32 <= len(kernel) <= 60 << 20 or len(metadata) != 2 << 20:
        raise ValueError("invalid XNU or handoff file size")
    # 32 KiB clusters keep the enlarged removable medium in the FAT12 profile.
    subprocess.run(["mformat", "-i", path, "-C", "-T", str(MEDIA // 512), "-c", "64", "::"], check=True)
    subprocess.run(["mmd", "-i", path, "::/EFI", "::/EFI/BOOT"], check=True)
    files = {"EFI/BOOT/BOOTAA64.EFI": (BOOT / "XnuLoader.efi").read_bytes(),
             "KERNEL.MAC": kernel, "HANDOFF.BIN": metadata}
    if retry:
        files["STALE.KEY"] = b"retry"
    for name, data in files.items():
        target = "::/" + name
        subprocess.run(["mcopy", "-i", path, "-", target], input=data, check=True)
        if subprocess.check_output(["mcopy", "-i", path, target, "-"]) != data:
            raise ValueError(f"FAT readback mismatch for {name}")
    if path.stat().st_size != MEDIA:
        raise ValueError("wrong FAT image size")


def command(path, serial):
    return ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max,lpa2=off,cntfrq=24576000",
            "-m", "1280M", "-smp", "1", "-nodefaults", "-display", "none", "-monitor", "none",
            "-serial", f"file:{serial}", "-no-reboot", "-device", "ramfb",
            "-kernel", BOOT / "xnu.Image", "-dtb", BOOT / "xnu.dtb",
            "-device", f"loader,file={path},addr={ADDRESS:#x},force-raw=on"]


def check_serial(serial, retry):
    lines = serial.read_text(encoding="ascii").splitlines()
    expected = list(MARKERS)
    if retry:
        expected.insert(-2, "Refreshing stale map key")
    if [line for line in lines if line in (*MARKERS, "Refreshing stale map key")] != expected:
        raise RuntimeError(f"incomplete EFI boot trace: {lines!r}")
    return lines
