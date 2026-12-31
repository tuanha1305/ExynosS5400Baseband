"""Stallion debug reservations and Android visibility. Never open log files."""
import struct

if __package__:
    from .ramoops import access_query
else:
    from ramoops import access_query

RESERVED = "/reserved-memory/"
BLDR = RESERVED + "bldr_log_reserved@fd800000"
DSS = RESERVED + "dss_log_reserved@fd3f0000"
KINFO = RESERVED + "debug_kinfo_reserved@fd3fe000"
WINDOWS = {BLDR: ("0xfd800000", "0x100000"), DSS: ("0xfd3f0000", "0xe000"),
           KINFO: ("0xfd3fe000", "0x1000")}
DRIVERS = {"dss": "debug-snapshot", "dss-debug-kinfo": "debug-snapshot-debug-kinfo",
           "debug-kinfo": "debug-kinfo"}
SNAPSHOT = ("header", "log_kevents", "log_bcm", "log_s2d", "log_array_reset",
            "log_array_panic", "log_slcdump", "log_preslcdump", "log_itmon")
DISABLED = {"log_bcm", "log_array_panic", "log_slcdump", "log_preslcdump"}
RAMDUMP = "/mnt/vendor/ramdump"
# grep returns 1 for zero matches. Preserve failures to read the mount table.
MOUNT = "grep -c ' /mnt/vendor/ramdump ' /proc/mounts || test $? -eq 1"


def regions(tree):
    """Resolve standard memory-region links, including consumers outside /dss."""
    pending = ["/"]
    while pending:
        path = pending.pop()
        pending.extend(tree.children(path))
        raw = tree.prop(path, "memory-region", optional=True)
        if raw is None:
            continue
        if not raw or len(raw) % 4:
            raise ValueError("malformed memory-region")
        yield path, [tree.resolve(value) for value, in struct.iter_unpack(">I", raw)]


def profile(tree):
    # stallion.validate separately checks the entire fixed reservation map.
    for path, window in WINDOWS.items():
        if (tree.windows(path) != [window] or
                tree.prop(path, "compatible", optional=True) is not None or
                tree.prop(path, "status", optional=True) not in (None, b"okay\0", b"ok\0")):
            raise ValueError("unexpected debug reservation")
    for name in SNAPSHOT:
        status = tree.prop(RESERVED + name, "status", optional=True)
        allowed = (b"disabled\0",) if name in DISABLED else (None, b"okay\0", b"ok\0")
        if status not in allowed:
            raise ValueError("unexpected snapshot region status")
    for path in [*WINDOWS, *(RESERVED + name for name in SNAPSHOT)]:
        if (tree.prop(path, "no-map", optional=True) != b"" or
                tree.prop(path, "reusable", optional=True) is not None):
            raise ValueError("invalid debug memory exclusion")
    links = dict(regions(tree))
    for name, driver in DRIVERS.items():
        path = "/" + name
        expected = [RESERVED + n for n in SNAPSHOT] if name == "dss" else [KINFO]
        if (tree.prop(path, "compatible") != f"google,{driver}\0".encode() or
                tree.prop(path, "status", optional=True) not in (None, b"okay\0", b"ok\0") or
                links.get(path) != expected):
            raise ValueError("unexpected debug consumer")
    for path, targets in links.items():
        if path not in ("/dss-debug-kinfo", "/debug-kinfo") and WINDOWS.keys() & set(targets):
            raise ValueError("unexpected debug memory-region reference")
    return {"snapshot_regions": len(SNAPSHOT), "snapshot_disabled": sorted(DISABLED),
            "shared_kinfo": True, "bldr_memory_region_references": 0,
            "dss_log_memory_region_references": 0, "physical_retention_verified": False}


def android(read):
    for name, driver in DRIVERS.items():
        device = "/sys/bus/platform/devices/" + name
        if (read("readlink", "-f", device + "/of_node") != "/sys/firmware/devicetree/base/" + name or
                read("readlink", "-f", device + "/driver") != "/sys/bus/platform/drivers/" + driver):
            raise ValueError("unexpected debug driver binding")
    for path in WINDOWS:
        props = set(read("ls", "-1", "/proc/device-tree" + path).splitlines())
        if not {"reg", "no-map"} <= props or "reusable" in props:
            raise ValueError("unexpected live debug reservation properties")
    helpers = read("ls", "-1", "/vendor/bin/dump").splitlines()
    count = read(MOUNT)
    access = read(access_query(RAMDUMP + "/abl.log"))
    if count not in ("0", "1") or access not in ("yes", "no"):
        raise ValueError("ambiguous ramdump visibility")
    return {"drivers_bound": True, "reservation_properties_present": True,
            "dump_ramdump_listed": "dump_ramdump" in helpers, "ramdump_mount_visible": count == "1",
            "abl_log_readable": access == "yes", "log_contents_read": False,
            "early_capture_verified": False}
