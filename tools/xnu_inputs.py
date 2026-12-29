"""Check the ARM64 XNU inputs shared by the device archive and EL1 guest."""
import hashlib
import json

from stallion import MEMORY
from xnu_reader import prepare_headers

BOOT_SHA = "163109e86604a31d7c6f880b4c96bfdecfa110d737f48417adb8e6e5fce0773c"


def prepare_arm64(d, source, header, boot_header):
    prepare_headers(d, source, header)
    for stub in ("pexpert/arm/consistent_debug.h", "pexpert/arm/protos.h", "sys/types.h"):
        (d / stub).parent.mkdir(parents=True, exist_ok=True)
        (d / stub).touch()
    raw = boot_header.read_bytes()
    if hashlib.sha256(raw).hexdigest() != BOOT_SHA:
        raise SystemExit("expected xnu-10063.141.1 pexpert/pexpert/arm64/boot.h")
    (d / "pexpert/arm64").mkdir()
    (d / "pexpert/arm64/boot.h").write_bytes(raw)
    memory = json.loads(MEMORY.read_text())
    if memory["bank"] != ["0x80000000", "0x80000000"] or len(memory["fixed"]) != 33:
        raise ValueError("unexpected Stallion memory profile")
    fixed = "".join(f"{{{int(a, 16):#x}, {int(n, 16):#x}}},\n"
                    for a, n in memory["fixed"].values())
    (d / "stallion-memory.inc").write_text(fixed, encoding="ascii")
