"""Check a local Google factory archive and report radio metadata only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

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


def inspect(path):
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
            return {"board": BOARD, "build": BUILD, "factory_sha256": FACTORY_SHA256,
                    "radio": RADIO, "bytes": image.file_size, "radio_sha256": checksum,
                    "signature_verified": False}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    try:
        print(json.dumps(inspect(cli.parse_args().archive), indent=2))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        sys.exit(str(exc))
