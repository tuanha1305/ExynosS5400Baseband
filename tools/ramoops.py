"""Read-only checks of the pinned Stallion ramoops layout and Android visibility."""
import struct

NODE = "/reserved-memory/ramoops_mem@fd3ff000"
DEVICE = "/sys/bus/platform/devices/fd3ff000.ramoops_mem"
CHANNELS = ("console", "pmsg", "dmesg")
MOUNT = "grep ' /sys/fs/pstore ' /proc/mounts"


def profile(tree):
    # The full fixed reservation map is checked independently by stallion.validate.
    nodes = [path for path in tree.children("/reserved-memory")
             if b"ramoops" in (tree.prop(path, "compatible", optional=True) or b"").split(b"\0")]
    if nodes != [NODE] or tree.windows(NODE) != [("0xfd3ff000", "0x400000")]:
        raise ValueError("unexpected ramoops reservation")
    if tree.prop(NODE, "status", optional=True) not in (None, b"okay\0", b"ok\0"):
        raise ValueError("inactive ramoops node")
    sizes = {}
    for key in ("console-size", "pmsg-size", "record-size", "ftrace-size", "ecc-size", "mem-type"):
        raw = tree.prop(NODE, key, optional=True)
        if raw is not None and len(raw) != 4:
            raise ValueError("malformed ramoops field")
        sizes[key] = 0 if raw is None else struct.unpack(">I", raw)[0]
    if (sizes["console-size"] != 2 << 20 or sizes["pmsg-size"] != 2 << 20 or
            any(sizes[k] for k in ("record-size", "ftrace-size", "ecc-size", "mem-type"))):
        raise ValueError("unexpected ramoops partitioning")
    return {"reserved_bytes": 4 << 20, "console_bytes": sizes["console-size"],
            "pmsg_bytes": sizes["pmsg-size"], "dedicated_dmesg_bytes": 0,
            "physical_retention_verified": False}


def access_query(path):
    # Only fixed paths below. No file contents or directory entries are requested.
    return f"if test -r {path}; then echo yes; else echo no; fi"


def android(read):
    def readable(path):
        result = read(access_query(path))
        if result not in ("yes", "no"):
            raise ValueError("ambiguous pstore access check")
        return result == "yes"

    if (read("readlink", "-f", DEVICE + "/of_node") != "/sys/firmware/devicetree/base" + NODE or
            read("readlink", "-f", DEVICE + "/driver") != "/sys/bus/platform/drivers/ramoops"):
        raise ValueError("unexpected ramoops driver binding")
    props = set(read("ls", "-1", "/proc/device-tree" + NODE).splitlines())
    if not {"compatible", "reg", "console-size", "pmsg-size"} <= props:
        raise ValueError("missing live ramoops properties")
    mount = read(MOUNT).splitlines()
    if len(mount) != 1 or mount[0].split()[1:3] != ["/sys/fs/pstore", "pstore"]:
        raise ValueError("no unique pstore mount")
    return {"driver_bound": True, "mounted": True,
            "directory_readable": readable("/sys/fs/pstore"),
            "record_readable": {k: readable(f"/sys/fs/pstore/{k}-ramoops-0") for k in CHANNELS},
            "physical_retention_verified": False, "log_contents_read": False}
