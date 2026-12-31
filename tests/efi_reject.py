"""Negative EFI boots. Run python3 -m tests.efi_reject after bootshim.py --xnu."""
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from tools import efi_xnu, xnu_virt


def cases(image, metadata):
    yield "truncated", image[:64], metadata
    count, = struct.unpack_from("<I", image, 16)
    offset = 32
    commands = {}
    for _ in range(count):
        cmd, size = struct.unpack_from("<II", image, offset)
        if cmd == 0x19:
            name = image[offset + 8:offset + 24].rstrip(b"\0")
            commands[name] = offset
        elif cmd == 5:
            commands[b"thread"] = offset
        offset += size
    text = commands[b"__TEXT_EXEC"]
    thread = commands[b"thread"]
    for label, position, fmt, value in (
        ("cpu", 4, "I", 0x1000007),
        ("command overflow", 36, "I", 0xfffffff8),
        ("section overflow", text + 64, "I", 0xffffffff),
        ("file overflow", text + 40, "Q", 0xffffffffffffffff),
        ("metadata overlap", text + 24, "Q", 0xfffffff008400000),
        ("segment overlap", text + 24, "Q", 0xfffffff007004000),
        ("writable code", text + 56, "Q", 0x700000007),
        ("wrong thread flavor", thread + 8, "I", 1),
        ("entry in header", thread + 272, "Q", 0xfffffff007004000),
    ):
        invalid = bytearray(image)
        struct.pack_into("<" + fmt, invalid, position, value)
        yield label, invalid, metadata
    for label, offset in (("wrong physical base", 16), ("bad ADT pointer", 96),
                          ("injected display address", 40), ("injected graphics flag", 48),
                          ("injected pitch", 56), ("injected width", 64),
                          ("injected height", 72), ("injected depth", 80)):
        invalid = bytearray(metadata)
        invalid[offset] ^= 1
        yield label, image, invalid


def main():
    image = xnu_virt.KERNEL.read_bytes()
    layout = xnu_virt.NATIVE
    ram, _ = xnu_virt.boot_image(image, False)
    metadata = ram[layout.args - layout.physical:]
    for label, kernel, meta in cases(image, metadata):
        with tempfile.TemporaryDirectory() as folder:
            disk, uart = Path(folder) / "boot.img", Path(folder) / "uart"
            efi_xnu.make_disk(disk, kernel, meta)
            with subprocess.Popen(efi_xnu.command(disk, uart)) as process:
                try:
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        log = uart.read_bytes() if uart.exists() else b""
                        if b"XNU image rejected\n" in log:
                            break
                        if process.poll() is not None or b"ExitBootServices complete" in log:
                            raise RuntimeError(f"{label} did not stop before exit: {log!r}")
                        time.sleep(0.04)
                    else:
                        raise RuntimeError(f"{label} timed out: {log!r}")
                finally:
                    process.kill()
            print("Rejected", label)


if __name__ == "__main__":
    main()
