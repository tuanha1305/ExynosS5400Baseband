"""Classify Android SYSTEM_LAST_KMSG history without exporting any log lines."""
import argparse
import json
from pathlib import Path
import subprocess

from . import boot_logs, cp4a, cp4a_console as console, phone_review

TAG = "SYSTEM_LAST_KMSG"
MAX_ENTRIES = 32


def query(patched):
    if type(patched) is not int or not 0 < patched < 16 << 20 or patched in cp4a.SIZES:
        raise ValueError("invalid comparison size")
    # All replies are fixed tokens. Neither Android headers, addresses nor
    # free-form console text should cross the transport. DropBox may concatenate
    # a previous boot header with an ABL transcript from a different build.
    rules = [
        (r"Searching for: SYSTEM_LAST_KMSG", "index"),
        (r"[0-9:-]+ [0-9:]+ SYSTEM_LAST_KMSG \(.*\)", "entry"),
        (r"isPrevious: (true|false)", "header"),
        (r"Kernel: Linux version .*", "version-header"),
        (r".*No kernel logs.*", "missing"),
        (r".*create a dummy pram buffer.*", "dummy"),
        (r".*\[AND\] kernel: addr:0x[0-9a-f]+, size:fe5b2b", "compressed"),
        (r".*\[AND\] linux,initrd-start:.*", "bounds"),
        (r".*\[AND\] Ramdisk load size with padding:.*", "total"),
        (r".*\[AND\] console is disabled", "disabled"),
        (r"(<[0-7]>)?\[ *[0-9]+\.[0-9]+\] *(\[ *T[0-9]+\] *)?Linux version .*", "linux"),
        (r".*Kernel panic - not syncing:.*", "panic"),
        (r".*Boot info:.*", "footer"),
        (r".*(Permission Denial|\[\[TRUNCATED\]\]).*", "invalid"),
    ]
    for n, name in zip((*cp4a.SIZES, patched), ("vendor-kernel", "vendor", "stock", "patched")):
        rules.append((rf".*\[AND\] ramdisk dst addr:.* size: {n:#x}\({n}\)", name))
    rules.append((r".*\[AND\] ramdisk dst addr:.*", "other-size"))
    # A broken or unexpectedly verbose stream must fail validation.
    script = "\n".join(f"s/^{pattern}$/{token}/p" for pattern, token in rules)
    return f"dumpsys dropbox --print {TAG} | sed -n -E '{script}' | head -n {MAX_ENTRIES*20+2}"


def classify(text, count):
    lines = text.splitlines()
    if (type(count) is not int or not 1 <= count <= MAX_ENTRIES or len(lines) > MAX_ENTRIES*20+1
            or lines[:2] != ["index", "entry"] or lines.count("entry") != count):
        raise ValueError("incomplete Android log history")
    starts = [i for i, line in enumerate(lines) if line == "entry"] + [len(lines)]
    result = dict(entries=count, stock_size=0, patched_size=0, linux_banner=0, panic_notice=0,
                  no_kernel_logs=0, dummy_buffer=0, console_disabled=0,
                  identity_of_previous_boot_proven=False, physical_retention_verified=False,
                  physical_boot_ready=False)
    optional = {"missing": "no_kernel_logs", "dummy": "dummy_buffer", "linux": "linux_banner",
                "panic": "panic_notice", "disabled": "console_disabled"}
    for a, b in zip(starts, starts[1:]):
        tokens = lines[a+1:b]
        if (tokens[:2] != ["header", "version-header"] or tokens[-1:] != ["footer"] or
                len(tokens) != len(set(tokens))):
            raise ValueError("ambiguous history entry")
        body = [t for t in tokens[2:-1] if t not in optional]
        if (len(body) != 6 or body[:3] != ["compressed", "vendor-kernel", "vendor"] or
                body[3] not in ("stock", "patched") or body[4:] != ["total", "bounds"]):
            raise ValueError("unexpected ABL history")
        result[body[3] + "_size"] += 1
        for tag, key in optional.items():
            result[key] += int(tag in tokens)
    return result


def observe(patched, wireless=None):
    def select():
        return console.wireless_target(wireless) if wireless is not None else phone_review.usb_target()

    target = select()
    read = phone_review.usb_reader(target)
    slot = console.identity(read)
    before = read(boot_logs.query(TAG))
    index = boot_logs.index(before)
    if (index["status"] != "listed" or index["unavailable"] or
            not 1 <= index["retained"] <= MAX_ENTRIES):
        raise ValueError("no complete history index")
    command = query(patched)
    output = read(command)
    if (output != read(command) or before != read(boot_logs.query(TAG)) or
            slot != console.identity(read) or target != select()):
        raise ValueError("history or transport changed")
    return classify(output, index["retained"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--usb", action="store_true")
    group.add_argument("--wireless", metavar="IP:PORT")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--init-boot", type=Path, required=True)
    args = parser.parse_args()
    try:
        _, size = console.runtime_inputs(args.runtime, args.init_boot)
        print(json.dumps(observe(size, args.wireless), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Unavailable or inconsistent CP4A history.\n")
