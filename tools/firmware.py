"""Check a local Pixel 10a factory ZIP and optionally compare stock board resources."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

if __package__:
    from . import stock
    from .android import adb
else:
    import stock
    from android import adb

# https://developers.google.com/android/images#stallion
BOARD = "stallion"
# Select by the digest of the entire file, never its name or a device property.
FACTORIES = {
    "bbf7096a916e34a53e226a90f10a37d84936e89ae7dd1d023a41b262f619a97f":
        ("CP1A.260505.005", "g5400i-251201-260127-B-14784805"),
    "d1d2550268de9fd4bfdd4ff0910cc4471fec6ba361506278c25f34f312106675":
        ("CP3A.261005.005", "g5400i-260604-260807-B-16035863"),
    "1286adacf8f289f5f974eddf09220b143a17dce937f51cc6d6ed97c15924a557":
        ("CP4A.261205.008.B4", "g5400i-260818-261007-B-16536938"),
}


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    return h.hexdigest()


def phone_index(read, build, radio):
    for key, value in (("ro.product.device", BOARD), ("ro.build.id", build),
                       ("ro.boot.hardware.revision", "MP1.0"), ("ro.board.platform", "zumapro")):
        if read("getprop", key) != value:
            raise ValueError("unexpected phone property " + key)
    if set(read("getprop", "gsm.version.baseband").split(",")) != {radio}:
        raise ValueError("unexpected baseband version")
    index = read("getprop", "ro.boot.dtbo_idx")
    if not index.isascii() or not index.isdecimal():
        raise ValueError("expected a single bootloader DTBO index")
    return int(index)


def inspect(path, libfdt=None, read=None, *, boot=False):
    if boot and not libfdt:
        raise ValueError("boot layout verification requires --libfdt")
    if read and not libfdt:
        raise ValueError("device comparison needs --libfdt")
    with path.open("rb") as stream:
        sha = digest(stream)
        if sha not in FACTORIES:
            raise ValueError(f"unknown Google {BOARD} factory ZIP checksum")
        build, version = FACTORIES[sha]
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            prefix = f"{BOARD}-{build.lower()}/"
            candidates = [entry for entry in archive.infolist()
                          if entry.filename.lower().startswith(prefix + "radio-")
                          and entry.filename.lower().endswith(".img")]
            expected = f"{prefix}radio-{BOARD}-{version}.img"
            if len(candidates) != 1 or candidates[0].filename.lower() != expected.lower():
                raise ValueError("missing, ambiguous or mismatched radio version")
            image = candidates[0]
            if not 0 < image.file_size <= 1024**3:
                raise ValueError("unexpected radio image size")
            with archive.open(image) as radio:
                checksum = digest(radio)
            result = {"board": BOARD, "build": build, "factory_sha256": sha,
                      "radio": version, "bytes": image.file_size, "radio_sha256": checksum,
                      "signature_verified": False}
            if libfdt:
                index = phone_index(read, build, version) if read else None
                result.update(stock.check_images(archive, libfdt, BOARD, build, version, index, digest, boot=boot))
                if index is not None:
                    result["device_dtbo_index"] = index
            return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--libfdt", help="verify stock board resources using this libfdt library")
    cli.add_argument("--device", action="store_true", help="also compare selected ADB phone properties")
    cli.add_argument("--boot-layout", action="store_true", help="inspect the pinned Android 17 boot partitions")
    args = cli.parse_args()
    try:
        print(json.dumps(inspect(args.archive, args.libfdt, adb if args.device else None, boot=args.boot_layout), indent=2))
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
