"""Package a freestanding ARM64 diagnostic in a minimal Mach-O for QEMU."""
import os
from pathlib import Path
import struct
import subprocess

if __package__:
    from .handoff import VIRT
else:
    from handoff import VIRT

SRC = Path(__file__).resolve().parents[1] / "tests/dxe"
BASE = VIRT.virtual + VIRT.image - VIRT.physical
PAGE = 4096
THREAD = 32 + 2 * 72


def package(code):
    if not code or len(code) > PAGE or len(code) % 4:
        raise ValueError("expected one page or less of aligned ARM64 code")
    header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 0, 2, 3, 2 * 72 + 288, 1, 0)

    def segment(name, offset, size, length, permissions):
        return struct.pack("<II16sQQQQ4I", 0x19, 72, name, BASE + offset, size,
                           offset, length, permissions, permissions, 0, 0)

    text = segment(b"__TEXT", 0, 2 * PAGE, 2 * PAGE, 5)
    data = segment(b"__DATA", 2 * PAGE, PAGE, 8, 3)
    thread = struct.pack("<4I256xQ8x", 5, 288, 6, 68, BASE + PAGE)
    image = (header + text + data + thread).ljust(PAGE, b"\0")
    return image + code.ljust(PAGE, b"\0") + struct.pack("<Q", 0x5354414c4c494f4e)


def compile_image(work):
    obj, binary = work / "payload.o", work / "payload.bin"
    subprocess.run([os.environ.get("CLANG", "clang"), "--target=aarch64-none-elf", "-Oz",
                    "-ffreestanding", "-mgeneral-regs-only", "-mstrict-align", "-fno-stack-protector",
                    "-DSTALLION_QEMU_LOADER", "-Wall", "-Wextra", "-Werror",
                    "-c", SRC / "Payload.c", "-o", obj], check=True)
    subprocess.run([os.environ.get("LLD", "ld.lld"), "-T", SRC / "Payload.ld",
                    "--oformat=binary", obj, "-o", binary], check=True)
    return package(binary.read_bytes())


def fixtures(image):
    yield "no-image", None
    yield "short-image", image[:-1]
    yield "long-image", image + b"\0"
    yield "bad-data", image[:-1] + bytes([image[-1] ^ 1])
    for name, offset, fmt, value in (
        ("wrong-cpu", 4, "I", 0x1000007),
        ("bad-command", 36, "I", 0xffffffff),
        ("overlap", 104 + 24, "Q", BASE + PAGE),
        ("writable-code", 32 + 60, "I", 7),
        ("bad-entry", THREAD + 272, "Q", BASE + 2 * PAGE),
    ):
        bad = bytearray(image)
        struct.pack_into("<" + fmt, bad, offset, value)
        yield name, bytes(bad)
