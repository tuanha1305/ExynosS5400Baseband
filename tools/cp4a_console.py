"""Read-only CP4A output checks. Never print raw records, names, addresses or device IDs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from . import cp4a, firmware, phone_review

LIMIT = 2 << 20
CONSOLE = "/sys/fs/pstore/console-ramoops-0"
NODE = re.compile(r"uvm-([0-9a-f]{12})-([12])-([0-9a-f]{2})-([0-9a-f]{2})-([0-9a-f]{6})")
TAG = "UXNU-VM1 "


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
    if not {"chosen", "reserved-memory", "timer", "memory@80000000"} <= set(names):
        raise ValueError("incomplete USB root listing")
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
        raise ValueError("unexpected USB session")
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


def usb(previous=None):
    target = phone_review.usb_target()
    read = phone_review.usb_reader(target)
    slot = identity(read)
    names = read("ls", "-1", "/proc/device-tree").splitlines()
    raw = read_console(target)
    if target != phone_review.usb_target() or slot != identity(read):
        raise ValueError("changed USB session")
    return summarize(raw, names, previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usb", action="store_true", required=True)
    parser.add_argument("--baseline", type=Path, help="optional local private observation JSON")
    opts = parser.parse_args()
    try:
        baseline = json.loads(opts.baseline.read_text(encoding="utf-8-sig")) if opts.baseline else None
        print(json.dumps(usb(baseline), indent=2))
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "CP4A console unavailable or inconsistent. No boot inference.\n")
