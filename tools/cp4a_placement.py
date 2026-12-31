"""Private CP4A placement hypotheses and diskless QEMU controls. No device transport."""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import threading
import time

from . import boot_layout, bootloader, cp4a, cp4a_relay, cp4a_runtime, entry_screen
from . import entry_signal, first_entry, handoff_tree, inventory, ram, ramoops_vm, xnu_virt

PAGE = 4096
BLOCK = 2 << 20


@dataclass(frozen=True)
class Layout:
    image: tuple
    tree_window: tuple
    initrd: tuple
    tree_size: int

    @property
    def offsets(self):
        # x0 need only be aligned to eight bytes. The page record loses low bits.
        first, end = self.tree_window
        return range(0, end - first - self.tree_size + 1, 8)


def image_layout(raw):
    """Cross-check the pinned arm64 Image and its embedded PE32+ section table."""
    hdr = boot_layout.arm64(raw)
    if not hdr["pe_header"] or hashlib.sha256(raw).hexdigest() != cp4a.GKI:
        raise ValueError("wrong CP4A kernel")
    pe, = struct.unpack_from("<I", raw, 60)
    magic, arch, count, opt = struct.unpack_from("<4sHH12xH", raw, pe)
    start = pe + 24
    fmt, = struct.unpack_from("<H", raw, start)
    code, = struct.unpack_from("<I", raw, start + 20)
    size, headers = struct.unpack_from("<II", raw, start + 56)
    if ((magic, arch, count, fmt) != (b"PE\0\0", 0xaa64, 2, 0x20b) or
            not 0 < code == headers < size or size != hdr["memory_bytes"]):
        raise ValueError("unexpected Image or PE layout")
    text, data = [struct.unpack_from("<8sIIII", raw, start + opt + 40*i) for i in range(2)]
    if (text[0] != b".text\0\0\0" or text[1] != text[3] or text[2] != code or text[4] != code or
            data[0] != b".data\0\0\0" or code + text[1] != data[2] or
            data[2] != data[4] or data[4] + data[3] != len(raw) or data[2] + data[1] != size):
        raise ValueError("inconsistent kernel sections")
    return code, size


def unique(items):
    if len(items) != 1:
        raise ValueError("missing or ambiguous resource")
    return items[0]


def overlap(a, b):
    return a[0] < b[1] and b[0] < a[1]


def resources(record, tree_size, sections, exclusions):
    """Interpret only exact, unsplit nested resources in this capture format."""
    offset, span = sections
    rows = record["resources"]
    if not 40 <= tree_size <= BLOCK:
        raise ValueError("invalid DTB length")
    for _, lo, hi in rows:
        if type(lo) is not int or type(hi) is not int or not 0 < lo < hi <= 1 << 48:
            raise ValueError("invalid or masked resource")
    code = unique([(a, b) for k, a, b in rows if k == "Kernel code"])
    data = unique([(a, b) for k, a, b in rows if k == "Kernel data"])
    base = code[0] - offset
    if base % BLOCK or data[1] - span != base or code[1] >= data[0]:
        raise ValueError("kernel boundaries disagree")
    disk = tuple(record["initrd"])
    if (len(disk) != 2 or any(type(v) is not int for v in disk) or
            disk[0] % PAGE or not 0 < disk[1] - disk[0] <= 64 << 20):
        raise ValueError("unexpected initrd")
    reserved = [(a, b) for k, a, b in rows if k in ("reserved", "Reserved")]
    tree = unique([(a, b) for a, b in reserved if b - a == boot_layout.align(tree_size)])
    if tree[0] % PAGE:
        raise ValueError("unaligned tree window")
    image = (base, base + span)
    disk_pages = (disk[0], boot_layout.align(disk[1]))
    checks = [(image, (code[1], data[0])), (tree, tree), (disk_pages, disk_pages)]
    for region, expected in checks:
        if ([pair for pair in reserved if overlap(region, pair)] != [expected] or
                any(overlap(region, pair) for pair in exclusions) or
                not ram.BANKS[0] <= region[0] < region[1] <= ram.BANKS[0] + ram.BANK_BYTES):
            raise ValueError("conflicting or incomplete placement evidence")
        bank = unique([(a, b) for k, a, b in rows if k == "System RAM" and overlap(region, (a, b))])
        if not bank[0] <= region[0] < region[1] <= bank[1]:
            raise ValueError("placement crosses a RAM boundary")
    if overlap(tree, disk_pages) or overlap(image, tree) or overlap(image, disk_pages):
        raise ValueError("input collision")
    return Layout(image, tree, disk, tree_size)


def check_extension(layout, rows, exclusions):
    tail = layout.image[1], layout.image[1] + entry_signal.OFFSET
    if (tail[1] > ram.BANKS[0] + ram.BANK_BYTES or
            any(overlap(tail, r) for r in [layout.initrd, layout.tree_window, *exclusions])):
        raise ValueError("no room for the larger simulated handoff")
    kind, lo, hi = unique([row for row in rows if overlap(tail, row[1:])])
    if kind != "System RAM" or not lo <= tail[0] < tail[1] <= hi:
        raise ValueError("unexpected resource in simulated extension")
    return tail


def guest_resources(log, record, layout, sections, *, token=None, el=None, offset=0):
    from . import cp4a_memory_sources as sources

    cp4a_relay.check_log(log, token, el, layout.image[0])
    body = unique(re.findall(r"^RESOURCES BEGIN\n(.*?)^RESOURCES END\n", log, re.M | re.S))
    rows = [(k, int(a, 16), int(b, 16)+1) for a, b, k in re.findall(
        r"^ *([a-f0-9]+)-([a-f0-9]+) : (System RAM|Kernel code|Kernel data|reserved|Reserved)$", body, re.M)]
    guest = resources(dict(resources=rows, initrd=layout.initrd), layout.tree_size, sections, [])
    if guest != layout:
        raise ValueError("guest resource windows differ")
    memory, reserved = [sources.intervals(unique(re.findall(
        rf"^{name} BEGIN\n(.*?)^MEMBLOCK END\n", log, re.M | re.S))) for name in ("MEMORY", "RESERVED")]
    if sources.fdt_offset(guest, memory, reserved) != offset:
        raise ValueError("guest memblock reservation differs from observed x0")
    for tag in ("Kernel code", "Kernel data"):
        if [list(row) for row in rows if row[0] == tag] != [row for row in record["resources"] if row[0] == tag]:
            raise ValueError("guest kernel sections differ")


def prepare(folder, layout, kernel, machine, cmd, *, dual=False):
    # Use synthetic contents of the measured lengths. Never pass a phone DTB
    # or a phone command line to a running kernel.
    extra = ["-DVM_DUAL_MARKER", "-DVM_CHECK_BOOTCONFIG"] if dual else []
    subprocess.run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
                    "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
                    "-Wall", "-Wextra", "-Werror", "-DRELAY_READER", *extra, f"-DVM_RESOURCE_REPLAY={layout.tree_size}",
                    first_entry.ROOT / "tests/entry_signal_init.c", "-o", "init"], cwd=folder, check=True)
    rd = ramoops_vm.initrd((folder / "init").read_bytes(), proc=True)
    length = layout.initrd[1] - layout.initrd[0]
    if len(rd) > length:
        raise ValueError("guest init does not fit")
    if dual:
        # Match the measured byte length, including the synthetic bootconfig.
        aligned = length & ~3
        trailer = entry_signal.add_bootconfig(b"")
        if len(rd) + len(trailer) > aligned:
            raise ValueError("no room for synthetic bootconfig")
        rd = entry_signal.add_bootconfig(rd.ljust(aligned - len(trailer), b"\0"))
    (folder / "initrd").write_bytes(rd.ljust(length, b"\0"))
    (folder / "gki.Image").write_bytes(kernel)
    subprocess.run([*cmd, "-machine", machine + ",dumpdtb=virt.dtb"], cwd=folder, check=True)
    path = folder / "virt.dtb"
    entry_screen.put(path, "s", "/chosen", "bootargs",
                     "console=ttyAMA0 earlycon=pl011,mmio32,0x9000000 panic=0 pci=off" +
                     (" bootconfig vmprobe.input=original" if dual else ""))
    for suffix, address in zip(("start", "end"), layout.initrd):
        entry_screen.put(path, "x", "/chosen", "linux,initrd-" + suffix, "0", f"{address:x}")
    tree = bytearray(path.read_bytes())
    if len(tree) > layout.tree_size:
        raise ValueError("guest DTB too large")
    struct.pack_into(">I", tree, 4, layout.tree_size)
    path.write_bytes(tree.ljust(layout.tree_size, b"\0"))


def stopped_fixture(folder, core, end, raw, layout):
    token = secrets.token_hex(6)
    first_entry.build(core, folder, cp4a=True, runtime_abl_end=end, relay_token=token, preflight=True)
    syms = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    symbols = {s.split()[2]: int(s.split()[0], 16) for s in syms if len(s.split()) == 3}
    prefix = (folder / "relay-prefix.bin").read_bytes()
    span = layout.image[1] - layout.image[0]
    if (prefix[56:60] != b"QEMU" or len(prefix) != symbols["image_end"] or
            len(prefix) > entry_signal.OFFSET or struct.unpack_from("<Q", prefix, 16)[0] !=
            span + entry_signal.OFFSET):
        raise ValueError("wrong stopped relay")
    (folder / "review.bin").write_bytes(prefix.ljust(entry_signal.OFFSET, b"\0") + raw.ljust(span, b"\0"))
    return symbols, token


TRANSITION = 0x40200000  # QEMU virt only


def build_transition(folder):
    subprocess.run(["clang", "--target=aarch64-none-elf", "-nostdlib", "-fuse-ld=lld",
                    f"-Wl,-Ttext={TRANSITION:#x},--oformat=binary",
                    first_entry.ROOT / "tests/virt_transition.S", "-o", "transition.bin"],
                   cwd=folder, check=True)
    data = (folder / "transition.bin").read_bytes()
    if len(data) != 8192 or data[4096:] != struct.pack("<QQ", 0, 0x40000701) + bytes(4080):
        raise ValueError("invalid virtual transition table")


def check_transition(regs, el):
    # x13 sampled PC in the high alias. PAR_EL1 identifies the translated VM page.
    upper = 0xffffff8000000000 | TRANSITION
    if (el not in (1, 2) or regs[10:12] != (4*el, 4*el) or regs[12] & 5 != 5 or
            regs[8] & 5 or regs[9] & 5 or (regs[13] & ~4095) != upper or
            (regs[14] & 0xfffffffff001) != TRANSITION or (el == 2 and regs[15] >> 26 != 0x16)):
        raise ValueError("unexpected virtual MMU or exception transition")


def check_guest_el(log, el):
    boots = re.findall(r"CPU: (?:All CPU\(s\) started at EL\d+|CPUs started in inconsistent modes)", log)
    notices = re.findall(r"(?:Protected nVHE|Hyp|VHE) mode initialized successfully|HYP mode not available", log)
    misc = re.findall(r"^KVM (registered|absent)$", log, re.M)
    if (el not in (1, 2) or boots != [f"CPU: All CPU(s) started at EL{el}"] or
            notices != ["HYP mode not available" if el == 1 else "Protected nVHE mode initialized successfully"] or
            misc != ["absent" if el == 1 else "registered"]):
        raise ValueError("guest CPU and KVM observations disagree")


def exercise(folder, cmd, machine, layout, offset, el, *, review=None, collision=False, transition=False,
             relay=None, park_check=None):
    live_tree = review is not None or park_check is not None
    if park_check is not None and (review is not None or collision or transition):
        raise ValueError("direct parked diagnostic only")
    base, pointer = layout.image[0], layout.tree_window[0] + offset
    if offset not in layout.offsets:
        raise ValueError("outside tree window")
    files = [("review.bin" if live_tree else "gki.Image", base),
             ("observed.dtb" if live_tree else "virt.dtb", pointer)]
    if relay is not None:
        if live_tree or collision or not transition:
            raise ValueError("live tree and relay execution are mutually exclusive")
        files[0] = ("virt-relay.bin", base)
    if not live_tree:
        files.append(("initrd", layout.initrd[0]))
    if transition:
        if offset or any(addr < ram.BANKS[0] for _, addr in files):
            raise ValueError("transition requires the page-start hypothesis in a separate bank")
        files.insert(0, ("transition.bin", TRANSITION))
    serial = folder / "guest.log"
    serial.unlink(missing_ok=True)
    args = [*cmd, "-machine", machine, "-serial", "file:guest.log", "-S", "-gdb", "stdio"]
    for index, (name, addr) in enumerate(files):
        opts = ",cpu-num=0" if index == 0 else ""
        args.extend(["-device", f"loader,file={name},addr={addr:#x},force-raw=on{opts}"])
    with subprocess.Popen(args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as guest:
        watchdog = threading.Timer(35, guest.kill)
        watchdog.start()
        try:
            def ask(command):
                return xnu_virt.packet(guest, command)

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("guest startup failed")
            regs = bytearray.fromhex(ask("g"))
            inputs = (pointer, base, 1, 1) if transition else (pointer, 0, 0, 0)
            struct.pack_into("<4Q", regs, 0, *inputs)
            if ask("G" + regs.hex()) != "OK":
                raise RuntimeError("failed to set guest inputs")
            if transition:
                if (ask(f"Z1,{base:x},4") != "OK" or not ask("c").startswith(("T05", "S05")) or
                        ask(f"z1,{base:x},4") != "OK"):
                    raise RuntimeError("failed to stop after virtual transition")
            start = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if transition:
                check_transition(start, el)
            if (start[32] != base or start[:4] != (pointer, 0, 0, 0) or start[33] & 0x3cf != 0x3c1 + 4*el or
                    ask(f"m{pointer:x},8") != struct.pack(">II", 0xd00dfeed, layout.tree_size).hex()):
                raise ValueError("unexpected guest entry")
            if park_check is not None:
                park_check(ask, start)
                return None
            if live_tree:
                syms, token = review
                for point in ("review_stop", "parked"):
                    if ask(f"Z1,{base + syms[point]:x},4") != "OK":
                        raise RuntimeError("failed to install guest review stop")
                if not ask("c").startswith(("T05", "S05")):
                    raise RuntimeError("review failed to park")
                stop = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
                expected = "parked" if collision else "review_stop"
                findings = (0x101, 6) if collision else (0x80, 0)
                if (stop[32] != base + syms[expected] or stop[19:23] != (pointer, el*4, *findings)
                        or stop[31] != (start[31] if collision else base + syms["image_end"])):
                    raise ValueError("unexpected stopped diagnostic result")
                output = base + syms["vm_tree"]
                if collision:
                    if ask(f"m{output:x},8") != "00"*8:
                        raise ValueError("output changed on rejection")
                    return None
                disk = layout.initrd[0]
                order = int(pointer > base) | (int(disk > base) << 1) | (int(disk > pointer) << 2)
                gki = base + entry_signal.OFFSET
                if stop[:5] != (output, 0, 0, 0, gki) or stop[23:26] != (order, gki, base):
                    raise ValueError("unexpected handoff arguments")
                expected = f"uxr-{token}-{el}-80-00-{order:06x}"
                source = (folder / "observed.dtb").read_bytes()
                size = len(source) + 40
                copied = b"".join(bytes.fromhex(ask(f"m{output+i:x},{min(size-i, 1024):x}"))
                                  for i in range(0, size, 1024))
                entry_signal.check_copy(folder, source, copied, expected)
                return None
            if relay is not None:
                relay.check(ask, layout, pointer, el)
                if relay.reject:
                    return None
            guest.stdin.write(b"$c#63")
            guest.stdin.flush()
            deadline = time.monotonic() + 28
            while time.monotonic() < deadline and guest.poll() is None:
                time.sleep(0.1)
                if serial.exists():
                    log = serial.read_text(errors="replace")
                    if "Kernel panic" in log or re.search(r"^VM .*\n", log, re.M):
                        return log
            raise RuntimeError("no guest result")
        finally:
            watchdog.cancel()
            guest.kill()


def excluded_ranges(tree, end):
    exclusions = [*ram.fixed_reservations(), *bootloader.EXCLUSIONS, *ram.cp4a_secure(),
                  (bootloader.ABL[0], end), *handoff_tree.reservations(tree)]
    for path in tree.children("/reserved-memory"):
        reg = tree.prop(path, "reg", optional=True)
        if reg is not None:
            exclusions.append(handoff_tree.interval(reg))
    return exclusions


def run(capture, core, library, *, transition=False):
    raw = inventory.checked(capture.parent / "gki.Image", cp4a.GKI)
    sections = image_layout(raw)
    record = json.loads((capture / "runtime.json").read_text())
    observed = inventory.checked(capture / "handoff.dtb", record["dt_sha256"])
    tree = inventory.Tree.standalone(library, observed)
    end = cp4a_runtime.compare(tree, record)
    exclusions = excluded_ranges(tree, end)
    layout = resources(record, len(observed), sections, exclusions)
    cmd = ["qemu-system-aarch64", "-cpu", "max", "-m", "3072M", "-nodefaults",
           "-monitor", "none", "-display", "none", "-nic", "none", "-no-reboot"]
    with tempfile.TemporaryDirectory(dir=capture) as tmp:
        folder = Path(tmp)
        if transition:
            build_transition(folder)
        tail = check_extension(layout, record["resources"], exclusions)
        review = stopped_fixture(folder, core, end, raw, layout)
        path = folder / "observed.dtb"
        cases = 0
        for el in (1, 2):
            machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
            prepare(folder, layout, raw, machine, cmd)
            path.write_bytes(observed)
            for offset in ([0] if transition else sorted({layout.offsets[0], layout.offsets[-1]})):
                exercise(folder, cmd, machine, layout, offset, el, review=review, transition=transition)
                log = exercise(folder, cmd, machine, layout, offset, el, transition=transition)
                guest_resources(log, record, layout, sections, offset=offset)
                check_guest_el(log, el)
                cases += 1
                print(f"EL{el} stopped tree and diskless virt PID 1 matched", flush=True)
            for key, addr in (("start", tail[1]-1), ("end", tail[1])):
                entry_screen.put(path, "x", "/chosen", "linux,initrd-" + key, "0", f"{addr:x}")
            exercise(folder, cmd, machine, layout, 0, el, review=review, collision=True, transition=transition)
    return dict(stopped_cases=cases, tail_rejections=2, diskless_pid1_cases=cases,
                tree_offsets_in_single_window=len(layout.offsets), virtual_mmu_transition=transition,
                kernel_boundaries_agree=True, guest_cpu_and_kvm_agree=True, physical_entry_verified=False,
                original_x0_verified=False, usable_ranges=[], physical_boot_ready=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", required=True, type=Path)
    parser.add_argument("--capture", required=True, type=Path)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--transition", action="store_true", help="run via the QEMU-only dual-alias fixture")
    args = parser.parse_args()
    print(json.dumps(run(args.capture.resolve(), args.edk2.resolve(), args.libfdt,
                         transition=args.transition), indent=2))
