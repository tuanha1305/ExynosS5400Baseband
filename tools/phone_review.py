"""Read selected Android boot facts. No bootloader or partition operations."""
import argparse
import json
import struct
import subprocess

if __package__:
    from . import android, boot_layout, firmware, ram
else:
    import android
    import boot_layout
    import firmware
    import ram


def reg(path):
    # Only fixed local paths are passed here. Do not collect a full live DTB.
    data = subprocess.run(["adb", "exec-out", "cat", path], capture_output=True, timeout=10)
    if data.returncode or len(data.stdout) != 12:
        return None
    return data.stdout


def review(read, binary):
    if read("getprop", "ro.product.device") != "stallion":
        raise ValueError("expected an authorized Pixel 10a")
    build = read("getprop", "ro.build.id")
    if build != boot_layout.BUILD:
        raise ValueError("build changed, recheck the matching Google archive")
    radio, = [v for b, v in firmware.FACTORIES.values() if b == build]
    if firmware.phone_index(read, build, radio) != 8:
        raise ValueError("MP overlay index changed")
    if read("getprop", "ro.bootloader") != boot_layout.BOOTLOADER:
        raise ValueError("bootloader does not match the selected archive")
    evidence = {}
    for key, choices in (("flash.locked", ("0", "1")), ("slot_suffix", ("_a", "_b")),
                         ("verifiedbootstate", ("green", "yellow", "orange", "red"))):
        value = read("getprop", "ro.boot." + key)
        evidence[key] = value if value in choices else "unknown"
    banks = {}
    exclusions = {}
    for node in [*(f"memory@{base:x}" for base in ram.BANKS), *sorted(ram.EXTRA)]:
        memory = node.startswith("memory@")
        prefix = ram.DT if memory else ram.RESERVED
        data = binary(f"{prefix}/{node}/reg")
        target = banks if memory else exclusions
        target[node] = None
        if data is None:
            continue
        if len(data) != 12:
            raise ValueError("unexpected reg format")
        addr, size = struct.unpack(">QI", data)
        if not size or not any(lo <= addr < addr + size <= hi for lo, hi in ram.RANGES):
            raise ValueError("range outside the inferred RAM banks")
        if memory and (node != f"memory@{addr:x}" or size != ram.BANK_BYTES):
            raise ValueError("unexpected memory bank extent")
        target[node] = [hex(addr), hex(size)]
    if read("getprop", "ro.build.id") != build:
        raise ValueError("build changed during observation")
    return dict(board="stallion", build=build, overlay_index=8, bootloader=boot_layout.BOOTLOADER,
                properties=evidence, memory_nodes=banks, no_map=exclusions,
                temporary_boot="unverified", physical_boot_ready=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--device", action="store_true", required=True, help="read from authorized Android ADB")
    cli.parse_args()
    try:
        print(json.dumps(review(android.adb, reg), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        cli.exit(1, f"{exc}\n")
