"""An isolated QEMU root with a single pinned, locally built ARM64 test process."""
import hashlib
import struct
import uuid

if __package__:
    from . import handoff, prelink_inputs
else:
    import handoff
    import prelink_inputs

# ld64-956.6 -no_uuid -adhoc_codesign from unixnu/linux/guest-init.sh.
INIT_SHA = "8be453b629c5eeb33667edf2623de7f1d290b6a36a6b8a106cbd288da62e6ab7"
CDHASH = bytes.fromhex("2b25742f0c6263db5d266ead65a0289f63b38a6a")
USER = {"_start": 0x100003f94, "_done": 0x100003fec, "_failed": 0x100003ff0}
PROBE_SIZE = 32


def fixtures(trust, program, probe):
    """Keep both original modules intact. Only the VM gets a third test module."""
    if hashlib.sha256(trust).hexdigest() != prelink_inputs.TRUST_SHA:
        raise ValueError("wrong 21H461 trust bundle")
    if hashlib.sha256(program).hexdigest() != INIT_SHA:
        raise ValueError("expected the pinned guest-init build")
    if probe is None or len(probe) != PROBE_SIZE:
        raise ValueError("wrong readback length")

    # Version 2 module for this exact test binary, following UniXNU's native-user fixture.
    ident = uuid.uuid5(uuid.NAMESPACE_URL, "stallion-qemu:" + CDHASH.hex())
    module = struct.pack("<I16sI20s4B", 2, ident.bytes, 1, CDHASH, 2, 0, 0, 0)
    _, first, second = struct.unpack_from("<3I", trust)
    bundle = struct.pack("<4I", 3, first + 4, second + 4, len(trust) + 4) + trust[first:] + module
    if len(bundle) != handoff.GUEST_TRUST_SIZE:
        raise ValueError("unexpected guest trust layout")

    # UniXNU mockfs-test-file.patch. One header, five program pages and one probe page.
    image = bytearray(handoff.RAMDISK_SIZE)
    page = handoff.PAGE
    offset = len(image) - page
    if page + len(program) > offset:
        raise ValueError("guest-init overlaps probe")
    struct.pack_into("<8sII4Q", image, 0, b"N4KROOT", 1, 2, page, len(program), offset, len(probe))
    image[page:page + len(program)] = program
    image[offset:offset + len(probe)] = probe
    return bundle, image


def evidence(log, report):
    user = report.get("user", {})
    return {
        "fixture_module": "loaded external trust cache module: 2" in log,
        "md0_root": ("Added memory device md0/rmd0" in log and "BSD root: md0," in log
                     and report.get("root_device") == "md0" and int(report.get("root_vnode", "0"), 16) != 0),
        "pid_one": ("load_init_program: attempting to load /sbin/launchd" in log and user.get("pid") == 1),
        "probe_read": (user.get("fd", -1) >= 0 and user.get("size") == PROBE_SIZE
                       and user.get("close") == 0 and bool(report.get("probe_sha256"))
                       and user.get("sha256") == report["probe_sha256"]),
    }
