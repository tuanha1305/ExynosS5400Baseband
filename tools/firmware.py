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
BUILD = "CP1A.260505.005"
RADIO = "g5400i-251201-260127-B-14784805"
FACTORY_SHA256 = "bbf7096a916e34a53e226a90f10a37d84936e89ae7dd1d023a41b262f619a97f"


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    return h.hexdigest()


def phone_index(read):
    for key, value in (("ro.product.device", BOARD), ("ro.build.id", BUILD),
                       ("ro.boot.hardware.revision", "MP1.0"), ("ro.board.platform", "zumapro")):
        if read("getprop", key) != value:
            raise ValueError("unexpected phone property " + key)
    if set(read("getprop", "gsm.version.baseband").split(",")) != {RADIO}:
        raise ValueError("unexpected baseband version")
    index = read("getprop", "ro.boot.dtbo_idx")
    if not index.isascii() or not index.isdecimal():
        raise ValueError("expected a single bootloader DTBO index")
    return int(index)


def inspect(path, libfdt=None, read=None):
    if read and not libfdt:
        raise ValueError("device comparison needs --libfdt")
    with path.open("rb") as stream:
        if digest(stream) != FACTORY_SHA256:
            raise ValueError(f"expected Google {BOARD} {BUILD} factory ZIP checksum")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            prefix = f"{BOARD}-{BUILD.lower()}/"
            candidates = [entry for entry in archive.infolist()
                          if entry.filename.lower().startswith(prefix + "radio-")
                          and entry.filename.lower().endswith(".img")]
            expected = f"{prefix}radio-{BOARD}-{RADIO}.img"
            if len(candidates) != 1 or candidates[0].filename.lower() != expected.lower():
                raise ValueError("missing, ambiguous or mismatched radio version")
            image = candidates[0]
            if not 0 < image.file_size <= 1024**3:
                raise ValueError("unexpected radio image size")
            with archive.open(image) as radio:
                checksum = digest(radio)
            result = {"board": BOARD, "build": BUILD, "factory_sha256": FACTORY_SHA256,
                      "radio": RADIO, "bytes": image.file_size, "radio_sha256": checksum,
                      "signature_verified": False}
            if libfdt:
                index = phone_index(read) if read else None
                result.update(stock.check_images(archive, libfdt, BOARD, BUILD, RADIO, index, digest))
                if index is not None:
                    result["device_dtbo_index"] = index
            return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--libfdt", help="verify stock board resources using this libfdt library")
    cli.add_argument("--device", action="store_true", help="also compare selected ADB phone properties")
    args = cli.parse_args()
    try:
        print(json.dumps(inspect(args.archive, args.libfdt, adb if args.device else None), indent=2))
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
