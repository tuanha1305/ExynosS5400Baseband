"""QEMU virt only. Present a synthetic framebuffer before ARM64 entry and verify scanout."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import struct
import subprocess
import tempfile

from . import cp4a, cp4a_panel, cp4a_runtime, efi_xnu, entry_screen as screen, first_entry, inventory
from . import handoff_tree

OUT = cp4a.OUT / "runtime-screen"
# QEMU virt fw_cfg and guest descriptor scratch. No addresses from Android.
FW, SCRATCH = 0x09020000, 0x40100000


class Scanout:
    def __init__(self, folder, expected):
        self.folder, self.expected = folder, expected

    def arguments(self):
        for name in ("qtest", "qmp", "frame.ppm"):
            (self.folder / name).unlink(missing_ok=True)
        return ["-device", "ramfb", "-qtest", f"unix:{self.folder}/qtest,server=on,wait=off",
                "-qtest-log", "/dev/null", "-qmp", f"unix:{self.folder}/qmp,server=on,wait=off"]

    def configure(self):
        # Configure the display outside the ARM64 diagnostic. Only the virtual
        # firmware test socket gets access to fw_cfg, never the guest renderer.
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(3)
            client.connect(str(self.folder / "qtest"))
            with client.makefile("rb") as replies:
                def request(cmd):
                    client.sendall((cmd + "\n").encode())
                    fields = replies.readline(256).split()
                    if not fields or fields[0] != b"OK":
                        raise RuntimeError("unexpected QTest reply")
                    return fields[1:]

                def write(address, data):
                    if request(f"write {address:#x} {len(data)} 0x{data.hex()}"):
                        raise RuntimeError("unexpected write response")

                def read(address, size):
                    value, = request(f"read {address:#x} {size}")
                    if not value.startswith(b"0x") or len(value) != 2 + size * 2:
                        raise RuntimeError("short QTest reply")
                    return bytes.fromhex(value[2:].decode())

                write(FW + 8, b"\x00\x19")
                count, = struct.unpack(">I", read(FW, 4))
                if not 0 < count <= 256:
                    raise RuntimeError(f"unexpected fw_cfg count {count}")
                keys = []
                for _ in range(count):
                    entry = b"".join(read(FW, 8) for _ in range(8))
                    size, key, reserved, name = struct.unpack(">IHH56s", entry)
                    if name.rstrip(b"\0") == b"etc/ramfb":
                        if size != 28 or reserved or not key:
                            raise RuntimeError("bad virtual framebuffer file")
                        keys.append(key)
                key, = keys
                config = struct.pack(">Q5I", screen.FRAME, 0x34325258, 0, screen.WIDTH,
                                     screen.HEIGHT, screen.PITCH)
                request_data = struct.pack(">IIQ", key << 16 | 24, len(config), SCRATCH + 16)
                write(SCRATCH, request_data + config)
                write(FW + 16, struct.pack(">Q", SCRATCH))
                if read(SCRATCH, 4) != bytes(4):
                    raise RuntimeError("QEMU ramfb setup failed")

    def pixels(self):
        path = self.folder / "frame.ppm"
        path.unlink(missing_ok=True)
        efi_xnu.qmp(self.folder, [{"execute": "screendump",
                                  "arguments": {"filename": str(path), "format": "ppm"}}])
        header = f"P6\n{screen.WIDTH} {screen.HEIGHT}\n255\n".encode()
        ppm = path.read_bytes()
        if not ppm.startswith(header) or len(ppm) != len(header) + screen.WIDTH * screen.HEIGHT * 3:
            raise ValueError("unexpected ramfb scanout geometry")
        return ppm[len(header):]

    def before(self):
        self.configure()
        if self.pixels() != b"\xa5" * (screen.WIDTH * screen.HEIGHT * 3):
            raise ValueError("unverified initial scanout")

    def after(self):
        rgb = self.pixels()
        if not self.expected:
            if rgb != b"\xa5" * len(rgb):
                raise ValueError("rejected entry changed the scanout")
            return
        stride = screen.WIDTH * 3
        digest = hashlib.sha256()
        for i in range(0, len(rgb), stride):
            digest.update(b"\0" + rgb[i:i+stride])
        if digest.hexdigest() != screen.EXPECTED[self.expected]:
            raise ValueError("unexpected displayed pixels")


def cases(path, original, refs):
    fb, dpp = screen.FB, "/drmdpp@19900000"
    path.write_bytes(original)
    yield "capture", 128
    screen.add_framebuffer(path)
    yield "no-owner", 128
    owner = "/reserved-memory/display@82000000"
    subprocess.run(["fdtput", "-c", path, owner], check=True)
    screen.put(path, "x", owner, "reg", "0", "82000000", "b00000")
    screen.put(path, "x", owner, "phandle", "fe0001")
    screen.put(path, "x", fb, "memory-region", "fe0001")
    owned = path.read_bytes()
    yield "synthetic", 0
    screen.put(path, "x", screen.DECON, "memory-region", "fe0001")
    yield "decon-release", 128
    subprocess.run(["fdtput", "-r", path, fb], check=True)
    yield "decon-only", 128
    pool = subprocess.check_output(["fdtget", "-t", "x", path, "/reserved-memory/vframe",
                                    "phandle"], text=True).strip()
    path.write_bytes(owned)
    screen.put(path, "x", fb, "memory-region", pool)
    yield "vframe", 1
    for name, kind, node, key, *values in (
        ("allocator", "s", owner, "compatible", "shared-dma-pool"),
        ("cma-default", "x", owner, "linux,cma-default"),
        ("dma-default", "x", owner, "linux,dma-default"),
        ("dynamic-size", "x", owner, "size", "b00000"),
        ("alloc-ranges", "x", owner, "alloc-ranges", "0", "82000000", "b00000"),
        ("heap-alias", "x", "/trusty/video_frame_dma_heap", "memory-region", "fe0001"),
        ("missing-source", "x", screen.DECON, "dpps", *refs[1:]),
        ("duplicate-source", "x", screen.DECON, "dpps", refs[1], *refs[1:]),
        ("reordered", "x", screen.DECON, "dpps", refs[1], refs[0], *refs[2:]),
        ("disabled", "s", dpp, "status", "disabled"),
        ("port", "i", dpp, "port", "1"),
        ("attributes", "i", dpp, "attr", "0"),
        ("wrong-id", "i", dpp, "dpp,id", "1"),
        ("ambiguous-source", "x", "/chosen", "phandle", refs[0]),
        ("shared-owner", "x", dpp, "memory-region", "fe0001"),
        ("unknown-map", "x", dpp, "dma-ranges"),
        ("owner-iova", "x", owner, "iommu-addresses", "0", "82000000", "b00000"),
        ("panel", "x", fb, "panel", "0"),
        ("pixel-order", "s", fb, "format", "a8r8g8b8"),
        ("stride", "i", fb, "stride", "4320"),
    ):
        path.write_bytes(owned)
        screen.put(path, kind, node, key, *values)
        yield name, 0 if name == "stride" else 128


def run(core, capture, library):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "result.json"
    report.write_text('{"passed":false,"physical_boot_ready":false}\n')
    evidence = json.loads((capture / "runtime.json").read_text())
    if (capture / "handoff.dtb").stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized capture")
    raw = inventory.checked(capture / "handoff.dtb", evidence["dt_sha256"])
    tree = inventory.Tree.standalone(library, raw)
    end = cp4a_runtime.compare(tree, evidence)
    if cp4a_panel.sources(tree) != cp4a_panel.factory(library):
        raise ValueError("captured DPP profile differs from the factory trees")
    refs = [f"{v:x}" for v in tree.cells(screen.DECON, "dpps")]
    results = {}
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp).resolve()
        first_entry.build(core, folder, screen=True, cp4a=True, runtime_abl_end=end)
        image = folder / "vm-screen.bin"
        symbols = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
        parked, = [int(s.split()[0], 16) for s in symbols if s.endswith(" T parked")]
        dt, memory = folder / "review.dtb", folder / "ram"
        sentinel = b"\xa5" * (screen.SIZE + 2 * screen.GUARD)
        position = screen.FRAME - screen.RAM_BASE - screen.GUARD
        for case, flags in cases(dt, raw, refs):
            print(case, flush=True)
            for el in (1, 2):
                with memory.open("wb") as stream:
                    stream.truncate(1152 << 20)
                    stream.seek(position)
                    stream.write(sentinel)
                valid = case == "synthetic"
                monitor = Scanout(folder, el if valid else None)
                first_entry.exercise(image, parked, dt, 0x80200000, el == 2, flags,
                                     layout=(1 << 64) - 1 if flags == 1 else 0,
                                     screen_ram=memory, monitor=monitor)
                with memory.open("rb") as stream:
                    stream.seek(position)
                    data = stream.read(len(sentinel))
                if valid:
                    _, png = screen.capture(data, el)
                    (OUT / f"entry-el{el}.png").write_bytes(png)
                elif data != sentinel:
                    raise ValueError("rejected input changed memory")
                results[f"{case}-el{el}"] = "displayed" if valid else "unchanged"
    report.write_text(json.dumps(dict(passed=True, cases=results, scanlines_sha256=screen.EXPECTED,
                                      physical_boot_ready=False, hardware_scanout_verified=False),
                                 indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    run(args.edk2.resolve(), args.capture.resolve(), args.libfdt)
