"""CP4A stock USB size review. Offline by default. No mode changes or transfers."""
import argparse
import json
import re
import subprocess

from . import cp4a, cp4a_recovery, fastboot_review, phone_review


def stock_sizes():
    return cp4a_recovery.verify(cp4a_recovery.OUT)


def observation(read, suffix, sizes):
    if suffix not in ("_a", "_b") or set(sizes) != set(fastboot_review.PARTITIONS):
        raise ValueError("missing baseline")
    slot = suffix[1]
    expected = {
        "product": "stallion", "version-bootloader": cp4a.BOOTLOADER,
        "is-userspace": "no", "current-slot": slot, "secure": "yes", "unlocked": "yes",
        "slot-count": "2", "has-slot:boot": "yes",
        f"slot-successful:{slot}": "yes", f"slot-unbootable:{slot}": "no",
    }
    for key, value in expected.items():
        if read(key) != value:
            raise ValueError("unexpected bootloader observation")

    def extent(key):
        value = read(key)
        if not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", value) or not int(value, 16):
            raise ValueError("invalid bootloader extent")
        return int(value, 16)

    for part in fastboot_review.PARTITIONS:
        if extent(f"partition-size:{part}{suffix}") != sizes[part]:
            raise ValueError("partition size mismatch")
    return extent("max-download-size")


def result(sizes, limit=None):
    return dict(build=cp4a.BUILD, stock_file_bytes=sizes["boot"], usb_observed=limit is not None,
                matching_partitions=0 if limit is None else len(sizes),
                reported_download_bytes=limit,
                stock_file_fits=None if limit is None else sizes["boot"] <= limit,
                temporary_boot_verified=False, custom_entry_verified=False, physical_boot_ready=False)


def query(*args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, timeout=10)
    if proc.returncode or len(proc.stdout) > 2048:
        raise ValueError("USB query failed")
    return proc.stdout.decode("ascii").strip()


def getvar(serial, key):
    lines = query("fastboot", "-s", serial, "getvar", key).splitlines()
    if len(lines) == 2 and re.fullmatch(r"Finished\. Total time: [0-9]+\.[0-9]+s", lines[-1]):
        lines.pop()
    if len(lines) != 1 or not lines[0].startswith(key + ": "):
        raise ValueError("ambiguous getvar output")
    return lines[0][len(key) + 2:]


def usb_review(sizes):
    target = phone_review.usb_target()
    serial = query("adb", *target, "get-serialno")
    if not re.fullmatch(r"[A-Za-z0-9]{6,64}", serial):
        raise ValueError("unexpected USB identifier")
    reader = phone_review.usb_reader(target)
    suffix = cp4a_recovery.snapshot(reader)
    if (cp4a_recovery.snapshot(reader) != suffix or phone_review.usb_target() != target or
            query("adb", *target, "get-serialno") != serial):
        raise ValueError("Android baseline changed")
    # Mode changes are outside this tool. Never wait for or select a different device.
    if input("Android checked. Only after separate approval and manual entry, type READ to query Fastboot. ") != "READ":
        raise ValueError("cancelled")

    def require_target():
        if query("fastboot", "devices").split() != [serial, "fastboot"]:
            raise ValueError("different or ambiguous Fastboot device")

    def read(key):
        return getvar(serial, key)

    require_target()
    limit = observation(read, suffix, sizes)
    require_target()
    if observation(read, suffix, sizes) != limit:
        raise ValueError("reported limit changed")
    require_target()
    return result(sizes, limit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usb-review", action="store_true", help="authorized two-stage read-only review")
    args = parser.parse_args()
    try:
        sizes = stock_sizes()
        report = usb_review(sizes) if args.usb_review else result(sizes)
    except (ValueError, OSError, EOFError, subprocess.SubprocessError):
        parser.exit(1, "Stock or USB review incomplete. Stop. No transfer or boot attempted.\n")
    print(json.dumps(report, indent=2))
