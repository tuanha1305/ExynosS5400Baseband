"""Read-only verification of an existing private Android pmsg trial. No writer or reset."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess

from . import cp4a, cp4a_console as console, phone_review

PMSG = "/sys/fs/pstore/pmsg-ramoops-0"
LIMIT = 2 << 20


def digest(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def packet(state):
    marker = state["probe"]
    stamp = state["stamp"]
    if (state["stage"] != "normal_reboot_requested" or state["build"] != cp4a.BUILD or
            state["prev_pmsg_present"] is not False or type(state["reboot_status"]) is not int or
            state["reboot_status"] != 0 or state["slot"] not in ("_a", "_b") or
            not re.fullmatch(r"probe-[a-f0-9]{24}!", marker) or
            type(stamp) is not int or not 0 < stamp < 1 << 32 or
            not all(re.fullmatch("[0-9a-f]{64}", state[key]) for key in ("before", "match"))):
        raise ValueError("invalid trial metadata")
    data = struct.pack("<cHHHBHIIB", b"l", 60, 0, 0, 0, 0, stamp, 0, 4)
    data += b"UXNU-CHK\0" + marker.encode("ascii") + b"\0"
    if len(data) != 60 or hashlib.sha256(data).hexdigest() != state["sha256"]:
        raise ValueError("trial digest mismatch")
    return data


def privileged(target, command):
    proc = subprocess.run(["adb", *target, "shell", "-T", "su", "-c", shlex.quote(command)],
                          capture_output=True, timeout=20)
    if proc.returncode or proc.stderr or len(proc.stdout) > 512:
        raise ValueError("privileged read unavailable")
    return proc.stdout.decode("ascii").strip()


def inspect_record(root, data):
    # Require a readable pstore directory and verify the mount before accepting absence.
    status = root("test -r /sys/fs/pstore && test -x /sys/fs/pstore && "
                  "grep -q ' /sys/fs/pstore pstore ' /proc/mounts && "
                  "test \"$(cat /sys/module/pstore/parameters/backend)\" = ramoops && "
                  "test \"$(cat /sys/module/ramoops/parameters/pmsg_size)\" = 2097152 && "
                  f"if test -e {PMSG}; then stat -c %s {PMSG}; else echo absent; fi")
    if status == "absent":
        return "absent"
    if not re.fullmatch("[1-9][0-9]{0,6}", status) or int(status) > LIMIT:
        raise ValueError("unexpected pmsg extent")
    # Only counts leave the device. A marker substring cannot stand in for the
    # exact binary liblog frame. Count zero is different from a command error.
    # Retain separators to avoid matching a half-byte shift. Check the byte
    # count independently, including when the search finds no marker.
    stream = f"od -An -v -tx1 {PMSG} | tr -s '[:space:]' ' '"
    cmd = ("set -o pipefail; " + stream + " | wc -w && " + stream +
           f" | sed 's/{data.hex(' ')}/@/g' | tr -cd '@' | wc -c")
    words, count = root(cmd).split()
    if words != status:
        raise ValueError("short pmsg read")
    if count not in ("0", "1"):
        raise ValueError("ambiguous pmsg")
    return "exact" if count == "1" else "different"


def observe(state, wireless=None):
    data = packet(state)

    def select():
        return console.wireless_target(wireless) if wireless is not None else phone_review.usb_target()

    target = select()
    read = phone_review.usb_reader(target)

    def root(command):
        return privileged(target, command)

    def session():
        if (console.identity(read) != state["slot"] or
                digest(read("getprop", "ro.serialno") + state["probe"]) != state["match"]):
            raise ValueError("unexpected device or slot")
        bid = root("cat /proc/sys/kernel/random/boot_id")
        if not re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", bid):
            raise ValueError("missing boot identifier")
        return digest(bid)

    current = session()
    if current == state["before"]:
        raise ValueError("same boot")
    status = inspect_record(root, data)
    raw = console.read_console(target)
    if (status != inspect_record(root, data) or raw != console.read_console(target) or
            session() != current or target != select()):
        raise ValueError("inconsistent recovery session")
    return dict(android_boot_changed=True, same_device_and_slot=True, pmsg=status,
                exact_android_marker_recovered=status == "exact",
                console_missing_kernel_notice=b"No kernel logs" in raw,
                dummy_buffer_notice=b"create a dummy pram buffer" in raw,
                pre_linux_retention_verified=False, physical_boot_ready=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--usb", action="store_true")
    group.add_argument("--wireless", metavar="IP:PORT")
    parser.add_argument("--trial", type=Path, required=True)
    opts = parser.parse_args()
    try:
        trial = json.loads(opts.trial.read_text(encoding="utf-8-sig"))
        print(json.dumps(observe(trial, opts.wireless), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "No reliable pmsg result for this session.\n")
