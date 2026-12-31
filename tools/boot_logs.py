"""Check previous-boot metadata or inspect an explicitly supplied local Android report."""
import argparse
import json
from pathlib import Path
import re
import zipfile
import zlib

if __package__:
    from . import boot_layout
else:
    import boot_layout

TAGS = ("SYSTEM_BOOT", "SYSTEM_LAST_KMSG")
LIMIT = 256 << 20
LINE_LIMIT = 1 << 20
SOURCES = (b"/sys/fs/pstore/console-ramoops", b"/sys/fs/pstore/console-ramoops-0", b"/proc/last_kmsg")


def query(tag):
    # --file suppresses entry bodies. Strip timestamps and file paths on Android.
    if tag not in TAGS:
        raise ValueError("unsupported DropBox tag")
    return (f"dumpsys dropbox --file {tag} | sed -n -E '"
            f"s/^Searching for: {tag}$/index/p;"
            r"s/^\(No entries found\.\)$/none/p;"
            rf"s/^[0-9:-]+ [0-9:]+ {tag} \((.*)\)$/entry \1/p;"
            r"s/^.*Permission Denial.*$/denied/p'")


def index(text):
    rows = text.splitlines()
    if "denied" in rows:
        return {"status": "denied"}
    if rows == ["index", "none"]:
        return {"status": "empty", "retained": 0, "unavailable": 0}
    if len(rows) < 2 or rows[0] != "index":
        return {"status": "unknown"}
    retained = lost = 0
    for row in rows[1:]:
        if row in ("entry contents lost", "entry no file"):
            lost += 1
            continue
        match = re.fullmatch(r"entry (?:compressed )?(?:text|data), ([0-9]{1,16}) bytes", row)
        if not match:
            return {"status": "unknown"}
        if int(match[1]):
            retained += 1
        else:
            lost += 1
    return {"status": "listed", "retained": retained, "unavailable": lost}


def android(read):
    service = read("service", "check", "dropbox") == "Service dropbox: found"
    tags = {tag: index(read(query(tag))) for tag in TAGS} if service else {}
    return {"dropbox_service": service, "tags": tags,
            "bugreport_service": read("service", "check", "bugreport") == "Service bugreport: found",
            "report_requested": False, "entry_contents_read": False, "previous_boot_verified": False}


def scan(stream):
    """Classify recognizable lines, without retaining log text or identifiers."""
    result = {"last_kmsg": "absent", "last_logcat": "absent"}
    active = None
    fingerprint = None
    prefix = b"Build fingerprint: 'google/stallion/stallion:17/" + boot_layout.BUILD.encode() + b"/"
    total = 0
    while True:
        line = stream.readline(LINE_LIMIT + 1)
        if not line:
            break
        total += len(line)
        if total > LIMIT:
            raise ValueError("oversized report")
        if len(line) > LINE_LIMIT:
            # Some dumpsys sections have huge single-line values. Drain only
            # unrelated lines. A continuation can never start a new section.
            if (active or total - len(line) < 65536 or
                    line.startswith((b"------ ", b"*** Error dumping ", b"Build fingerprint:"))):
                raise ValueError("oversized report line")
            while line and not line.endswith(b"\n"):
                line = stream.readline(65536)
                total += len(line)
                if total > LIMIT:
                    raise ValueError("oversized report")
            continue
        line = line.rstrip(b"\r\n")
        if total <= 65536 and line.startswith(b"Build fingerprint: "):
            if fingerprint is not None:
                raise ValueError("ambiguous report identity")
            fingerprint = line.startswith(prefix) and line.endswith(b":user/release-keys'")
        if line.startswith(b"------ "):
            active = None
            if any(line == b"------ LAST KMSG (" + path + b") ------" for path in SOURCES):
                active = "last_kmsg"
            elif re.fullmatch(rb"------ LAST LOGCAT \((?:/system/bin/)?logcat -L [^)]*\) ------", line):
                active = "last_logcat"
            if active:
                if result[active] != "absent":
                    raise ValueError("duplicate previous-boot section")
                result[active] = "empty"
            continue
        if any(line.startswith(b"*** Error dumping " + path + b" (LAST KMSG):") for path in SOURCES):
            result["last_kmsg"] = "error"
            if b"No such file or directory" in line:
                result["last_kmsg_error"] = "source_missing"
            elif b"Permission denied" in line:
                result["last_kmsg_error"] = "access_denied"
            active = None
        if not active or not line.strip():
            continue
        if line.startswith(b"***") or b"skipped on dry run" in line:
            result[active] = "error"
            if active == "last_logcat" and re.search(rb"exit code [1-9]\d*\b", line):
                result["last_logcat_error"] = "nonzero_exit"
            active = None
        elif active == "last_kmsg" and re.match(rb"^(?:<[0-7]>)?\[\s*\d+\.\d+\]", line):
            result[active] = "records"
        elif active == "last_logcat" and re.match(rb"^(?:\d{4}-)?\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s", line):
            result[active] = "records"
        elif result[active] == "empty" and not line.startswith(b"--------- beginning of "):
            result[active] = "unrecognized"
    if fingerprint is not True:
        raise ValueError("expected the pinned Stallion user build")
    return dict(result, previous_boot_verified=False, physical_retention_verified=False)


def board_header(stream):
    """Recognize dump_ramdump's ABL header only. Never decode the payload."""
    state = "absent"
    total = 0
    while True:
        line = stream.readline(LINE_LIMIT + 1)
        if not line:
            return state
        total += len(line)
        if len(line) > LINE_LIMIT or total > LIMIT:
            raise ValueError("oversized board report or line")
        line = line.rstrip(b"\r\n")
        if not line.startswith((b"------ Ramdump misc file: abl.log", b"*** Ramdump misc file: abl.log")):
            continue
        if state != "absent":
            raise ValueError("ambiguous ABL header")
        if line == b"*** Ramdump misc file: abl.log: File not found":
            # The helper uses this for any ReadFileToString failure.
            state = "read_failed"
        elif re.fullmatch(rb"------ Ramdump misc file: abl\.log \(i:0x[0-9a-f]{1,16} "
                          rb"size:0x[0-9a-f]{1,16}\) ------", line):
            state = "header_present"
        else:
            state = "unrecognized"


def inspect(path, *, board=False):
    # Only the named main report and, on request, dumpstate_board.txt.
    with zipfile.ZipFile(path) as archive:
        def member(name, limit):
            matches = [i for i in archive.infolist() if i.filename == name]
            if len(matches) != 1 or not 0 < matches[0].file_size <= limit or matches[0].flag_bits & 1:
                raise ValueError("expected a unique bounded report member")
            return matches[0]

        name = archive.read(member("main_entry.txt", 512)).rstrip(b"\r\n")
        if not re.fullmatch(rb"bugreport-[A-Za-z0-9._-]+\.txt", name):
            raise ValueError("invalid main report name")
        with archive.open(member(name.decode("ascii"), LIMIT)) as stream:
            report = scan(stream)
        if board:
            report["board_abl"] = "board_report_absent"
            if "dumpstate_board.txt" in archive.namelist():
                with archive.open(member("dumpstate_board.txt", LIMIT)) as stream:
                    report["board_abl"] = board_header(stream)
        return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True, help="existing local bugreport ZIP")
    cli.add_argument("--board", action="store_true", help="also check dumpstate_board.txt for an ABL header")
    args = cli.parse_args()
    try:
        print(json.dumps(inspect(args.archive, board=args.board), indent=2))
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
        cli.exit(1, "Cannot verify this local report. No log text exported.\n")
