"""QEMU-only control for transient guest writes, independent of the EFI disk and XNU."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from tools import efi_xnu, xnu_virt


def control(folder, header):
    # End the watched span four bytes before the page boundary. The final
    # aligned eight-byte stores therefore touch both watched and spare bytes.
    rd = dict(start=0x48000000, size=4092)
    plugin = efi_xnu.store_plugin(folder, header, rd["size"])
    asm = folder / "probe.S"
    asm.write_text("""
    mov x0, #0x48000000
    mov x1, #0x4c000000
    mov x2, #-1
    strb w2, [x1]
    sturb w2, [x0, #-1]
    strb w2, [x0, #4092]
    strb w2, [x0]
    strb wzr, [x0]
    strb w2, [x0, #4091]
    strb wzr, [x0, #4091]
    str x2, [x0, #4088]
    str xzr, [x0, #4088]
    b .
""")
    code = folder / "probe.bin"
    subprocess.run(["clang", "--target=aarch64-none-elf", "-c", asm, "-o", folder / "probe.o"], check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "-j", ".text", folder / "probe.o", code], check=True)
    base = 0x41000000
    stop = base + code.stat().st_size - 4
    cmd = ["timeout", "-k", "1", "10", "qemu-system-aarch64", "-machine", "virt", "-cpu", "max",
           "-m", "256M", "-smp", "1", "-nodefaults", "-display", "none", "-monitor", "none",
           "-serial", "none", "-S", "-gdb", "stdio", "-plugin", plugin,
           "-device", f"loader,file={code},addr={base:#x},cpu-num=0,force-raw=on"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def ask(command):
            return xnu_virt.packet(proc, command)

        try:
            if not ask("?").startswith(("S05", "T05")) or ask(f"Z0,{stop:x},4") != "OK":
                raise RuntimeError("cannot prepare control")
            before = xnu_virt.read_memory(ask, rd["start"], rd["size"])
            if not ask("c").startswith(("S05", "T05")):
                raise RuntimeError("control did not stop")
            after = xnu_virt.read_memory(ask, rd["start"], rd["size"])
            if before != bytes(rd["size"]) or after != before:
                raise RuntimeError("probe did not restore watched bytes")
            counters = efi_xnu.STORES.unpack((folder / "stores.map").read_bytes())
            if counters[2:] != (9, 0, 6, 1):
                raise RuntimeError(f"unexpected store counters {counters[2:]}")
            try:
                efi_xnu.store_counts(folder, rd)
            except RuntimeError as exc:
                if "6 initrd stores" not in str(exc):
                    raise
            else:
                raise RuntimeError("transient writes went undetected")
        finally:
            proc.stdin.write(b"$k#6b")
            proc.stdin.flush()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--header", required=True, type=Path)
    opts = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        control(Path(tmp), opts.header)
    print("Identical readbacks. Detected all six transient stores and excluded three outside.")
