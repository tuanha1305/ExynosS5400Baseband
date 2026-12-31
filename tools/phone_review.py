"""Read selected Android boot facts. No bootloader or partition operations."""
import argparse
import json
import re
import struct
import subprocess

if __package__:
    from . import android, boot_layout, boot_logs, bootloader, debug_logs, firmware, peripherals, ram, ramoops, typec, uart
else:
    import android
    import boot_layout
    import boot_logs
    import bootloader
    import debug_logs
    import firmware
    import peripherals
    import ram
    import ramoops
    import typec
    import uart


def reg(path, target=()):
    # shell -T preserves binary bytes and the remote exit code on Android 17.
    data = subprocess.run(["adb", *target, "shell", "-T", "cat", path],
                          capture_output=True, timeout=10)
    if data.returncode and b"Permission denied" in data.stderr:
        return None
    if data.returncode:
        raise ValueError("failed to read memory descriptor")
    return data.stdout


def usb_target():
    # Pin one transport even if a wireless connection is also active. Never
    # include the serial in diagnostics or silently switch after a disconnect.
    def query(*args):
        proc = subprocess.run(["adb", *args], capture_output=True, timeout=10)
        if proc.returncode:
            raise ValueError("expected one authorized USB device")
        return proc.stdout.decode("ascii").strip()

    serial = query("-d", "get-serialno")
    matches = []
    for line in query("devices", "-l").splitlines():
        fields = line.split()
        if fields[:2] == [serial, "device"] and "product:stallion" in fields:
            matches.extend(v[13:] for v in fields if re.fullmatch(r"transport_id:[1-9][0-9]*", v))
    if len(matches) != 1:
        raise ValueError("expected one authorized USB Stallion transport")
    return ("-t", matches[0])


def usb_review():
    target = usb_target()

    def read(*args):
        proc = subprocess.run(["adb", *target, "shell", *args], capture_output=True, timeout=10)
        if proc.returncode and args == ("cat", typec.PARAMETER) and b"Permission denied" in proc.stderr:
            raise PermissionError("Type-C parameter unavailable")
        if proc.returncode:
            raise ValueError("USB observation failed")
        return proc.stdout.decode("ascii").strip()

    return baseline(read, lambda path: reg(path, target))


def baseline(read, binary):
    def check():
        for key, value in (("sys.boot_completed", "1"), ("ro.boot.flash.locked", "1"),
                           ("ro.boot.vbmeta.device_state", "locked"),
                           ("ro.boot.verifiedbootstate", "green"), ("ro.build.id", boot_layout.BUILD)):
            if read("getprop", key) != value:
                raise ValueError("stock Android baseline mismatch for " + key)

    check()
    result = review(read, binary)
    result["ram"] = ram.collect(read)
    result["display_handoff"] = peripherals.display_handoff(read)
    result["uart"] = uart.android(read)
    result["typec"] = typec.android(read)
    result["ramoops"] = ramoops.android(read)
    result["debug_logs"] = debug_logs.android(read)
    result["boot_logs"] = boot_logs.android(read)
    nodes = set(read("ls", "-1", ram.DT).splitlines())
    # Return only membership checks, never a directory listing or display dump.
    result["android_observations"] = {
        "physical_size_matches": "Physical size: 1080x2424" in read("wm", "size").splitlines(),
        "dsi_connector_present": "card0-DSI-1" in read("ls", "-1", "/sys/class/drm").splitlines(),
        "uart_node_present": "uart@10870000" in nodes,
        "gic_node_present": "interrupt-controller@10400000" in nodes,
        "timer_node_present": "timer" in nodes,
    }
    check()
    if (result["ram"]["build"] != result["build"] or
            result["properties"]["flash.locked"] != "1" or
            result["properties"]["verifiedbootstate"] != "green" or
            result["properties"]["slot_suffix"] == "unknown" or
            read("getprop", "ro.boot.slot_suffix") != result["properties"]["slot_suffix"]):
        raise ValueError("inconsistent Android baseline")
    return result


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
    abl_match = None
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
        if node.startswith("abl@"):
            abl_match = (addr, addr + size) == bootloader.ABL
            if not abl_match:
                raise ValueError("live ABL extent differs from the offline GCF candidate")
        target[node] = [hex(addr), hex(size)]
    if read("getprop", "ro.build.id") != build:
        raise ValueError("build changed during observation")
    return dict(board="stallion", build=build, overlay_index=8, bootloader=boot_layout.BOOTLOADER,
                properties=evidence, memory_nodes=banks, no_map=exclusions,
                abl_reg_matches_gcf=abl_match, temporary_boot="unverified", physical_boot_ready=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--device", action="store_true", help="read from authorized Android ADB")
    mode.add_argument("--usb", action="store_true", help="check a locked stock Android baseline via USB")
    args = cli.parse_args()
    try:
        print(json.dumps(usb_review() if args.usb else review(android.adb, reg), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        cli.exit(1, f"{exc}\n")
