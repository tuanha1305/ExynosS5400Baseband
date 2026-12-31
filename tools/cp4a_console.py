"""Read-only CP4A output checks. Never print raw records, names, addresses or device IDs."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess

from . import boot_layout, cp4a, firmware, inventory, phone_review

LIMIT = 2 << 20
CONSOLE = "/sys/fs/pstore/console-ramoops-0"
NODE = re.compile(r"uvm-([0-9a-f]{12})-([12])-([0-9a-f]{2})-([0-9a-f]{2})-([0-9a-f]{6})")
TAG = "UXNU-VM1 "
ROOT_NODES = {"chosen", "reserved-memory", "timer", "memory@80000000"}


def marker_baseline(tree, listing):
    """Compare direct children. Only directories from ls -1p count as nodes."""
    raw = [path[1:] for path in tree.children("/")]
    nodes = [n[:-1] for n in listing if n.endswith("/")]
    for view in (raw, [n.removesuffix("/") for n in listing]):
        if (len(view) != len(set(view)) or not ROOT_NODES.issubset(view) or
                any(not n or "/" in n or n.startswith(("uvm-", "uxr-")) for n in view)):
            raise ValueError("missing, ambiguous or marked root listing")
    if set(raw) != set(nodes):
        raise ValueError("inconsistent root directories")
    return dict(raw_roots_visible_in_proc=True, unmarked=True, physical_marker_verified=False)


def console_marker(text):
    """Return the sole complete guest marker, or reject malformed and duplicate records."""
    tagged = [line for line in text.splitlines(keepends=True) if "UXNU-VM1" in line]
    if not tagged:
        return None
    if len(tagged) != 1 or not tagged[0].endswith("\n"):
        raise ValueError("ambiguous or truncated marker")
    prefix, sep, node = tagged[0].rstrip("\r\n").partition(TAG)
    if (not sep or not re.fullmatch(r"(?:<[0-7]>)?(?:\[\s*\d+\.\d+\](?:\[\s*T\d+\])? )?", prefix)
            or not NODE.fullmatch(node)):
        raise ValueError("invalid marker framing")
    return node


def summarize(raw, names, previous=None):
    if not 0 < len(raw) <= LIMIT:
        raise ValueError("missing or oversized console")
    if not ROOT_NODES.issubset(names):
        raise ValueError("incomplete Android root listing")
    nodes = [n for n in names if n.startswith("uvm-")]
    if len(nodes) > 1 or (nodes and not NODE.fullmatch(nodes[0])):
        raise ValueError("ambiguous or invalid VM node")
    text = raw.decode("ascii", errors="replace")
    node = console_marker(text)
    same = None
    if previous is not None:
        cp4a.validate_observation(previous)
        digest = previous.get("source_sha256")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("invalid previous record")
        same = hashlib.sha256(raw).hexdigest() == digest
    # The archive's compressed length alone cannot establish execution.
    lengths = re.findall(r"(?m)^\[\s*\d+\.\d+\] \[I\] \[AND\] kernel: addr:0x[0-9a-f]+, size:([0-9a-f]{1,16})\r?$", text)
    if len(lengths) > 1:
        raise ValueError("ambiguous ABL record")
    return dict(abl_kernel_record=bool(lengths), same_console_as_baseline=same,
                stock_length_matches=(int(lengths[0], 16) == 16669483 if lengths else None),
                kernel_log_absent_notice="No kernel logs" in text,
                dummy_buffer_notice="create a dummy pram buffer" in text,
                vm_node_present=bool(nodes), vm_console_marker_present=node is not None,
                vm_values_agree=(nodes[0] == node if nodes and node else None),
                physical_marker_verified=False, physical_retention_verified=False,
                physical_boot_ready=False)


def identity(read):
    if (firmware.phone_index(read, cp4a.BUILD, cp4a.RADIO) != 8 or
            read("getprop", "ro.bootloader") != cp4a.BOOTLOADER or
            read("getprop", "sys.boot_completed") != "1"):
        raise ValueError("unexpected Android session")
    slot = read("getprop", "ro.boot.slot_suffix")
    if slot not in ("_a", "_b"):
        raise ValueError("unknown slot")
    return slot


def read_console(target):
    result = subprocess.run(["adb", *target, "shell", "-T", "head", "-c", str(LIMIT+1), CONSOLE],
                            capture_output=True, timeout=10)
    if result.returncode:
        raise ValueError("console inaccessible")
    if not 0 < len(result.stdout) <= LIMIT:
        raise ValueError("missing or oversized console")
    return result.stdout


def compare_handoff(raw, previous):
    """Compare a private summary with its source. Never export logged pointers."""
    cp4a.validate_observation(previous)
    if not 0 < len(raw) <= LIMIT or hashlib.sha256(raw).hexdigest() != previous.get("source_sha256"):
        raise ValueError("different CP4A console")
    return _compare(raw, previous, cp4a.SIZES)


def runtime_inputs(folder, image):
    """Load the separately reviewed Android capture and local init_boot file."""
    record = json.loads((folder / "runtime.json").read_text())
    inventory.checked(folder / "handoff.dtb", record["dt_sha256"])
    review = json.loads(image.with_suffix(".review.json").read_text(encoding="utf-8-sig"))
    if (review["build"] != cp4a.BUILD or not 0 < image.stat().st_size <= 16 << 20 or
            image.stat().st_size != review["candidate_bytes"]):
        raise ValueError("unexpected local init_boot")
    header = boot_layout.header(inventory.checked(image, review["candidate_sha256"]))
    if header["kernel"] or header["signature"] or not header["ramdisk"]:
        raise ValueError("expected a split v4 init_boot")
    return record, header["ramdisk"]


def compare_runtime(raw, previous, record, size):
    """Compare lengths and bounds only. No claim about freshness or loaded bytes."""
    cp4a.validate_observation(previous)
    pair = record.get("initrd")
    if (not 0 < len(raw) <= LIMIT or record.get("build") != cp4a.BUILD or
            record.get("privileged") is not True or record.get("android_after_patch") is not True or
            type(size) is not int or not 0 < size < 16 << 20 or size == cp4a.SIZES[-1] or
            not isinstance(pair, list) or len(pair) != 2 or
            any(type(x) is not int or not 0 <= x < 1 << 64 for x in pair)):
        raise ValueError("unexpected Android capture or ramdisk")
    # The first two components are unchanged, so the leading padding is unchanged too.
    total = previous["copy_total"] - cp4a.SIZES[-1] + size
    if not 0 <= pair[1] - pair[0] - total <= 1 << 20:
        raise ValueError("unexpected runtime initrd extent")
    secure = {i: (hex(a), hex(b-a)) for i, (a, b) in enumerate(previous["secure"])}
    phone_review.initrd_status(pair[0].to_bytes(8, "big"), pair[1].to_bytes(8, "big"), secure)
    expected = dict(previous, initrd=pair, copy_total=total)
    result = _compare(raw, expected, (*cp4a.SIZES[:-1], size))
    return dict(result, fresh_boot_proven=False, loaded_contents_verified=False)


def _compare(raw, previous, sizes):
    # Pointers printed by the copy routine and /chosen are separate observations.
    # No consistent relocation or equivalence of address spaces is assumed.
    hexword = r"(0x[0-9a-f]{1,16})"
    events = [
        ("AND", "kernel: addr:", rf"kernel: addr:{hexword}, size:([0-9a-f]{{1,16}})"),
    ]
    for name in previous["copy_order"]:
        events.extend([
            ("AND", name + " copy", name + " copy"),
            ("AND", "ramdisk dst addr:", rf"ramdisk dst addr: {hexword} src addr: {hexword} size: {hexword}\(([0-9]{{1,10}})\)"),
            ("AND", "padding prepended:", r"padding prepended: ([0-9]{1,3})"),
        ])
    events.extend([
        ("AND", "Ramdisk load size", r"Ramdisk load size with padding: ([0-9]{1,10})"),
        ("DTBO", "SOC DTB:", r"SOC DTB: index:([0-9]+)"),
        ("DTBO", "DTBO match:", rf"DTBO match: id {hexword}, rev {hexword}"),
        ("BOOT", "secure dram base", rf"secure dram base {hexword}, size {hexword}"),
        ("BOOT", "secure PGTBL base", rf"secure PGTBL base {hexword}, size ([0-9]{{1,10}})"),
        ("AND", "linux,initrd-start:", rf"linux,initrd-start: {hexword}, linux,initrd-end: {hexword}"),
    ])
    prefixes = tuple(f"[{tag}] {prefix}" for tag, prefix, _ in events)
    values = []
    for line in raw.decode("ascii", errors="replace").splitlines(keepends=True):
        if not any(prefix in line for prefix in prefixes):
            continue
        if len(values) >= len(events):
            raise ValueError("duplicate ABL record")
        tag, _, pattern = events[len(values)]
        match = re.fullmatch(r"\[ *[0-9]+\.[0-9]+\] \[I\] \[" + tag + r"\] " + pattern + r"\r?\n", line)
        if not match:
            raise ValueError("ambiguous or misordered ABL record")
        values.append(match.groups())
    if len(values) != len(events):
        raise ValueError("incomplete ABL record")
    kernel, length = (int(n, 16) for n in values[0])
    first = int(values[2][0], 16)
    used = 0
    for i, size in enumerate(sizes):
        dst, src, encoded, decimal = (int(n, 0) for n in values[2 + 3*i])
        pad = int(values[3 + 3*i][0])
        if (not src or not dst or src+size > 1 << 64 or dst+pad+size > 1 << 64 or
                dst != first + used or encoded != decimal or size != decimal or pad != previous["padding"][i]):
            raise ValueError("inconsistent copy sequence")
        used += pad + size
    protected = []
    for start, size in values[13:15]:
        base = int(start, 16)
        protected.append([base, base + int(size, 0)])
    initrd = [int(n, 16) for n in values[15]]
    if (not kernel or length != 16669483 or kernel + length > 1 << 64 or
            used != int(values[10][0]) or used != previous["copy_total"] or
            int(values[11][0]) != previous["soc_dtb_index"] or
            tuple(int(n, 16) for n in values[12]) != (0x61306, 0x10000) or
            protected != previous["secure"] or initrd != previous["initrd"]):
        raise ValueError("ABL summary disagrees with capture")
    return dict(copy_sequence_matches=True, final_bounds_match=True, secure_ranges_match=True,
                copy_destination_equals_initrd_start=first == initrd[0],
                compressed_pointer_2m_aligned=kernel % (2 << 20) == 0,
                kernel_placement_verified=False, dtb_placement_verified=False,
                address_translation_verified=False, bootconfig_contents_verified=False)


def wireless_target(endpoint):
    """Select one existing ADB transport. Never pair, connect or fall back to USB."""
    host, _, port = endpoint.partition(":")
    if (not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535 or
            str(ipaddress.IPv4Address(host)) != host):
        raise ValueError("expected an IPv4 ADB endpoint")
    proc = subprocess.run(["adb", "devices", "-l"], capture_output=True, timeout=10)
    rows = [line.split() for line in proc.stdout.decode("ascii").splitlines()]
    matches = [row for row in rows if row[:1] == [endpoint]]
    if (proc.returncode or len(matches) != 1 or matches[0][1:2] != ["device"] or
            "product:stallion" not in matches[0] or "device:stallion" not in matches[0]):
        raise ValueError("expected one connected Stallion endpoint")
    ids = [field[13:] for field in matches[0] if field.startswith("transport_id:")]
    if len(ids) != 1 or not re.fullmatch("[1-9][0-9]*", ids[0]):
        raise ValueError("ambiguous wireless transport")
    return "-t", ids[0]


def observe(previous=None, *, handoff=False, runtime=None, wireless=None):
    if (handoff or runtime is not None) and (not previous or (handoff and runtime is not None)):
        raise ValueError("select one comparison and a private baseline")
    def select():
        return phone_review.usb_target() if wireless is None else wireless_target(wireless)

    target = select()
    read = phone_review.usb_reader(target)
    slot = identity(read)
    names = read("ls", "-1", "/proc/device-tree").splitlines()
    raw = read_console(target)
    if (handoff or runtime is not None) and read_console(target) != raw:
        raise ValueError("changed console during handoff check")
    if target != select() or slot != identity(read):
        raise ValueError("changed Android session")
    summary = summarize(raw, names, previous)
    if handoff:
        summary["handoff"] = compare_handoff(raw, previous)
    if runtime is not None:
        if summary["same_console_as_baseline"]:
            raise ValueError("still seeing the stock console")
        summary["runtime"] = compare_runtime(raw, previous, *runtime)
    return summary


def usb(previous=None, *, handoff=False, runtime=None):
    return observe(previous, handoff=handoff, runtime=runtime)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    transport = parser.add_mutually_exclusive_group(required=True)
    transport.add_argument("--usb", action="store_true")
    transport.add_argument("--wireless", metavar="IP:PORT", help="already connected ADB endpoint")
    parser.add_argument("--baseline", type=Path, help="optional local private observation JSON")
    parser.add_argument("--handoff", action="store_true", help="check the copy sequence against --baseline")
    parser.add_argument("--runtime", type=Path, help="private folder reviewed with cp4a_runtime")
    parser.add_argument("--init-boot", type=Path, help="local patched v4 image with adjacent .review.json")
    opts = parser.parse_args()
    try:
        baseline = json.loads(opts.baseline.read_text(encoding="utf-8-sig")) if opts.baseline else None
        if bool(opts.runtime) != bool(opts.init_boot):
            raise ValueError("expected both runtime inputs")
        runtime = runtime_inputs(opts.runtime, opts.init_boot) if opts.runtime else None
        print(json.dumps(observe(baseline, handoff=opts.handoff, runtime=runtime, wireless=opts.wireless),
                         indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "CP4A console unavailable or inconsistent. No boot inference.\n")
