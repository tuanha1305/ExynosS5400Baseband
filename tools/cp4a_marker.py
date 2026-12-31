"""QEMU-only CP4A marker after a virtual MMU transition. Never run a captured phone tree."""
import argparse
import ctypes
from dataclasses import dataclass, replace
import json
from pathlib import Path
import secrets
import struct
import subprocess
import tempfile

from . import boot_layout, cp4a, cp4a_access, cp4a_placement as placement, cp4a_relay as relay, cp4a_runtime
from . import entry_screen, entry_signal, first_entry, handoff_image, handoff_tree, inventory

OUT = cp4a.OUT / "marker"


def publish(path, result):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(result, indent=2) + "\n")
    pending.replace(path)


@dataclass
class BootLog:
    path: Path
    el: int
    attempt: int
    completed: int = 0

    def record(self, phase):
        stages = ("prepared", "preflight", "gki_entry", "pid1")
        if self.completed >= len(stages) or stages[self.completed] != phase:
            raise ValueError("unexpected handoff checkpoint order")
        publish(self.path, dict(passed=False, virtual_only=True, physical_boot_ready=False,
                                last_marked_boot=dict(el=self.el, attempt=self.attempt,
                                                      checkpoints=stages[:self.completed + 1])))
        self.completed += 1


def narrow_reg(data):
    """Convert a virt root child's 2+2 tuples to 2+1 without truncation."""
    if not data or len(data) % 16:
        raise ValueError("invalid virtual reg")
    cells = []
    for high, low, size in struct.iter_unpack(">IIQ", data):
        if not 0 < size <= 0xffffffff or (high << 32) + low + size >= 1 << 64:
            raise ValueError("virtual interval cannot be represented")
        cells.extend([high, low, size])
    return cells


def virt_cells(path, library):
    """Keep every QEMU device address and size. Only the root bus changes width."""
    original = path.read_bytes()
    tree = inventory.Tree.standalone(library, original)
    if (tree.prop("/", "compatible") != b"linux,dummy-virt\0" or
            tree.cell("/", "#address-cells") != 2 or tree.cell("/", "#size-cells") != 2 or
            "/reserved-memory" in tree.children("/")):
        raise ValueError("unexpected virt bus")
    regs = {}
    for child in tree.children("/"):
        data = tree.prop(child, "reg", optional=True)
        if data is not None:
            regs[child] = narrow_reg(data)
    for child, cells in regs.items():
        entry_screen.put(path, "x", child, "reg", *(f"{v:x}" for v in cells))
    entry_screen.put(path, "x", "/", "#size-cells", "1")
    subprocess.run(["fdtput", "-c", path, "/reserved-memory"], check=True)
    for key, value in (("#address-cells", "2"), ("#size-cells", "1")):
        entry_screen.put(path, "x", "/reserved-memory", key, value)
    entry_screen.put(path, "x", "/reserved-memory", "ranges")
    data = bytearray(path.read_bytes())
    if len(data) > len(original):
        raise ValueError("virtual tree exceeds replay window")
    struct.pack_into(">I", data, 4, len(original))
    converted = data.ljust(len(original), b"\0")
    new = inventory.Tree.standalone(library, bytes(converted))
    for child in regs:
        decoded = [(a, n) for a, n in struct.iter_unpack(">QI", new.prop(child, "reg"))]
        if decoded != list(struct.iter_unpack(">QQ", tree.prop(child, "reg"))):
            raise ValueError("changed virtual device ranges")
    return bytes(converted)


def packed_virt(library, original):
    """Make the source tree's measured size survive fdt_pack by storing real padding."""
    tree = inventory.Tree.standalone(library, original)
    if (tree.prop("/", "compatible") != b"linux,dummy-virt\0" or
            any(n.startswith(("/uxr-", "/uvm-")) for n in tree.children("/"))):
        raise ValueError("expected an unmarked virtual platform")
    size = len(original)
    if size > relay.CAPACITY - 40 or tree.lib.fdt_pack(tree.buf):
        raise ValueError("invalid source tree capacity")
    used, = struct.unpack_from(">I", tree.buf, 4)
    # The new property uses a 12-byte header and an aligned zero value.
    key = b"uxnu-vm-padding"
    key += b"x" * ((size - used - len(key) - 1) % 4)
    padding = size - used - 12 - len(key) - 1
    buf = ctypes.create_string_buffer(size)
    if (padding <= 0 or padding % 4 or tree.lib.fdt_open_into(tree.buf, buf, size) or
            tree.lib.fdt_setprop(buf, 0, key, ctypes.create_string_buffer(padding), padding) or
            tree.lib.fdt_pack(buf)):
        raise ValueError("cannot fit the synthetic padding property")
    packed = inventory.Tree.standalone(library, buf.raw)
    if packed.prop("/", key.decode()) != bytes(padding):
        raise ValueError("inconsistent padding")
    return buf.raw


def shifted_layout(original, output):
    start, end = original.image
    lo, hi = start + relay.OFFSET, end + relay.OFFSET
    size = original.tree_size + 40
    window = output, output + boot_layout.align(size)
    if (original.tree_size < 40 or output % placement.PAGE or not start < output < window[1] <= lo or
            end <= start or size > relay.CAPACITY or
            not hi <= original.initrd[0] < original.initrd[1] <= original.tree_window[0]):
        raise ValueError("unexpected VM marker placement")
    return placement.Layout((lo, hi), window, original.initrd, size)


def read_guest(ask, address, length):
    data = bytearray()
    while len(data) < length:
        count = min(1024, length - len(data))
        chunk = bytes.fromhex(ask(f"m{address + len(data):x},{count:x}"))
        if len(chunk) != count:
            raise ValueError("short debugger read")
        data.extend(chunk)
    return bytes(data)


@dataclass
class Probe:
    folder: Path
    symbols: dict
    token: str
    reject: bool = False
    guarded: bool = False
    reason: int = 0
    nonvirt: bool = False
    control: bytes = b""
    trace: dict = None
    boot_log: BootLog = None
    frame_bytes: int = 0

    def check(self, ask, layout, pointer, el):
        base = layout.image[0]
        output = base + self.symbols["vm_tree"]
        guest = shifted_layout(layout, output)
        entry = guest.image[0]
        parked = base + self.symbols["parked"]
        sp = base + self.symbols["image_end"]
        findings = (2, (1 << 64)-1)
        if ((self.reason or self.nonvirt) and not (self.guarded and self.reject)) or (self.reason and self.nonvirt):
            raise ValueError("expected guarded rejection")
        if self.guarded:
            original_sp = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))[31]
            pc = base + self.symbols["preflight"]
            if (ask(f"Z1,{pc:x},4") != "OK" or not ask("c").startswith(("T05", "S05")) or
                    ask(f"z1,{pc:x},4") != "OK"):
                raise RuntimeError("failed to trace preflight")
            regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if (regs[31:33] != (original_sp, pc) or
                    regs[20:24] != (pointer, layout.tree_size, base, guest.image[1])):
                raise ValueError("unexpected preflight arguments")
            if self.reason:
                sp, findings = original_sp, (0x101, self.reason)
            if not self.reject and self.boot_log:
                self.boot_log.record("preflight")
        for pc in (entry, parked):
            if ask(f"Z1,{pc:x},4") != "OK":
                raise RuntimeError("cannot trace VM relay")
        if not ask("c").startswith(("T05", "S05")):
            raise RuntimeError("missing VM relay breakpoint")
        regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
        if (regs[32] != (parked if self.reject else entry) or regs[33] & 0x3cf != 0x3c1 + 4*el or
                regs[31] != sp or regs[19:23] != (pointer, el*4, *findings)):
            raise ValueError("wrong PC, stack, EL or source tree")
        if self.guarded:
            case = "stale" if self.reject else "relay"
            if self.reason or self.nonvirt:
                case = "preflight_stop" if self.reason else "nonvirt"
            self.trace = cp4a_access.validate((self.folder / "trace.map").read_bytes(), self.control, case)
        for pc in (entry, parked):
            if ask(f"z1,{pc:x},4") != "OK":
                raise RuntimeError("failed to remove breakpoint")
        guard = entry_signal.GUARD
        for address in (output - len(guard), output + relay.CAPACITY):
            if read_guest(ask, address, len(guard)) != guard:
                raise ValueError("tree guard changed")
        source = (self.folder / "virt.dtb").read_bytes()
        if read_guest(ask, pointer, len(source)) != source:
            raise ValueError("original tree changed")
        if self.reject:
            if self.reason and any(read_guest(ask, base + self.symbols["image_end"] - 16384, 16384)):
                raise ValueError("preflight changed stack bytes")
            if any(read_guest(ask, output, relay.CAPACITY)):
                raise ValueError("rejection touched tree workspace")
            return
        if (regs[:5] != (output, 0, 0, 0, entry) or regs[23:26] != (3, entry, base) or
                read_guest(ask, entry, 64) != (self.folder / "gki.Image").read_bytes()[:64]):
            raise ValueError("unexpected GKI argument or header")
        copied = read_guest(ask, output, guest.tree_size)
        entry_signal.check_copy(self.folder, source, copied, f"uxr-{self.token}-{el}-02-ff-000003")
        if self.boot_log:
            # The debugger is still stopped before the first GKI instruction.
            self.boot_log.record("gki_entry")


def build(folder, core, raw, *, guarded=False):
    token = secrets.token_hex(6)
    first_entry.build(core, folder, cp4a=True, relay_token=token, virt_preflight=guarded)
    prefix = (folder / "relay-prefix.bin").read_bytes()
    image = relay.assemble(prefix, raw, guarded_vm=guarded)
    frame_bytes = 0
    if guarded:
        # Exercise the host v4 parser before the VM gets a single byte. Never
        # persist the wrapper or mix the fixture with signed Google metadata.
        fields, image = handoff_image.decode_vm(handoff_image.encode(image), image)
        frame_bytes = fields["end"]
    (folder / "virt-relay.bin").write_bytes(image)
    lines = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    symbols = {s.split()[2]: int(s.split()[0], 16) for s in lines if len(s.split()) == 3}
    offset = symbols["vm_tree"]
    guard = entry_signal.GUARD
    if (len(prefix) != symbols["image_end"] or offset < len(guard) + placement.PAGE or
            offset + relay.CAPACITY + len(guard) > len(prefix) - 16384 or
            prefix[offset-len(guard):offset+relay.CAPACITY+len(guard)] != guard + bytes(relay.CAPACITY) + guard):
        raise ValueError("invalid VM tree workspace")
    if guarded != ("preflight" in symbols):
        raise ValueError("wrong preflight build")
    return Probe(folder, symbols, token, guarded=guarded, frame_bytes=frame_bytes)


def verify(log, record, layout, sections, el, token=None):
    if (log.splitlines().count("FDT views agree") != 1 or
            not 0 <= log.find("\nACCESS uid0\n") < log.find("\nFDT views agree\n") < log.find("\nVM ")):
        raise ValueError("missing independent FDT comparison")
    placement.check_guest_el(log, el)
    if token:
        # Linux now reserves the copy and runs one relay slot later. Compare
        # the guest resources with that prediction rather than the old PC.
        record = dict(resources=[[k, a + relay.OFFSET, b + relay.OFFSET]
                                 for k, a, b in record["resources"] if k in ("Kernel code", "Kernel data")])
    placement.guest_resources(log, record, layout, sections, token=token, el=el)


def run(core, capture, library, *, kernel=None, header=None):
    guarded = kernel is not None
    if guarded != (header is not None):
        raise ValueError("guarded replay requires the TCG plugin header")
    out = OUT / "guarded" if guarded else OUT
    out.mkdir(parents=True, exist_ok=True)
    report = out / "result.json"
    publish(report, dict(passed=False, physical_boot_ready=False))
    raw = inventory.checked(kernel if guarded else capture.parent / "gki.Image", cp4a.GKI)
    sections = placement.image_layout(raw)
    path = capture / "handoff.dtb"
    if path.stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized capture")
    if guarded:
        from . import bootloader, cp4a_memory_sources as sources, cp4a_panel
        data = path.read_bytes()
        tree = inventory.Tree.standalone(library, data)
        rows, tables = sources.snapshot_tables(capture, data, tree, cp4a_panel.resource_rows)
        _, end = handoff_tree.interval(tree.prop(f"/reserved-memory/abl@{bootloader.ABL[0]:x}", "reg"))
        disk = [int.from_bytes(tree.prop("/chosen", "linux,initrd-" + k), "big") for k in ("start", "end")]
        record = dict(resources=[list(r) for r in rows], initrd=disk)
    else:
        record = json.loads((capture / "runtime.json").read_text())
        data = inventory.checked(path, record["dt_sha256"])
        tree = inventory.Tree.standalone(library, data)
        end = cp4a_runtime.compare(tree, record)
    exclusions = placement.excluded_ranges(tree, end)
    layout = placement.resources(record, len(data), sections, exclusions)
    placement.check_extension(layout, record["resources"], exclusions)
    if guarded and sources.fdt_offset(layout, *tables):
        raise ValueError("guarded test requires the observed page-start reservation")
    cmd = ["qemu-system-aarch64", "-cpu", "max", "-m", "3072M", "-nodefaults",
           "-monitor", "none", "-display", "none", "-nic", "none", "-no-reboot"]
    results = {}
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp).resolve()
        if guarded:
            cp4a_access.plugin(folder, header)
        placement.build_transition(folder)
        for el in (1, 2):
            machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
            placement.prepare(folder, layout, raw, machine, cmd, dual=True)
            path = folder / "virt.dtb"
            source = packed_virt(library, virt_cells(path, library) if guarded else path.read_bytes())
            path.write_bytes(source)
            traces = []

            def exercise(trial=None):
                size = path.stat().st_size
                if boot_layout.align(size) != layout.tree_window[1] - layout.tree_window[0]:
                    raise ValueError("test input exceeds its reserved window")
                current = replace(layout, tree_size=size)
                if not guarded or trial is None:
                    return placement.exercise(folder, cmd, machine, current, 0, el, transition=True, relay=trial)
                trial.control = cp4a_access.configure(folder, trial.symbols, current, 0)
                trial.trace = None
                traced = [*cmd, "-accel", "tcg,thread=single", "-smp", "1", "-plugin", "./trace.so,handoff=on"]
                log = placement.exercise(folder, traced, machine, current, 0, el, transition=True, relay=trial)
                if not trial.trace:
                    raise ValueError("missing guest memory trace")
                traces.append(trial.trace)
                return log

            verify(exercise(), record, layout, sections, el)
            print(f"EL{el} direct GKI reached PID 1 without a marker", flush=True)
            # Replay the entire first copied tree against a separately built second relay.
            def marked_boot(attempt):
                probe = build(folder, core, raw, guarded=guarded)
                if probe.token.encode() in source or probe.token.encode() in (folder / "initrd").read_bytes():
                    raise ValueError("marker present before relay")
                expected = shifted_layout(layout, layout.image[0] + probe.symbols["vm_tree"])
                if guarded:
                    probe.boot_log = BootLog(report, el, attempt)
                    probe.boot_log.record("prepared")
                log = exercise(probe)
                verify(log, record, expected, sections, el, probe.token)
                if guarded:
                    probe.boot_log.record("pid1")
                return probe, log

            first, old_log = marked_boot(1)
            old_tree = (folder / "expected.dtb").read_bytes()
            probe, _ = marked_boot(2)
            if first.token == probe.token:
                raise ValueError("reused VM marker")
            # The first log already passed all checks. Change only the expected token.
            try:
                entry_signal.check_serial(old_log, f"uxr-{probe.token}-{el}-02-ff-000003")
            except ValueError:
                pass
            else:
                raise ValueError("accepted the previous boot log")
            print(f"EL{el} distinct markers at PID 1, previous log rejected", flush=True)
            probe.reject = True
            path.write_bytes(old_tree)
            exercise(probe)
            for old in ("uxr-stale", "uvm-stale"):
                path.write_bytes(source)
                subprocess.run(["fdtput", "-c", path, "/" + old], check=True)
                exercise(probe)
            results[f"el{el}"] = dict(direct_no_marker=True, relay_marker=True, raw_and_proc_agree=True,
                                      bootconfig_preserved=True, shifted_resources_match=True,
                                      fresh_boots=2, previous_log_rejected=True, rejected_stale_nodes=3)
            if guarded:
                for compatible in (("linux,other-virt",), ("linux,dummy-virt", "linux,other-virt")):
                    path.write_bytes(source)
                    entry_screen.put(path, "s", "/", "compatible", *compatible)
                    exercise(replace(probe, nonvirt=True))
                faults = ("stack_initrd", "relay_gap", "relay_workspace", "relay_tail", "bad_cells", "bad_disk")
                for fault in faults:
                    cp4a_access.test_input(path, fault, source, layout.image[0], probe.symbols,
                                           layout.image[1] + relay.OFFSET, layout.tree_window[0])
                    exercise(replace(probe, reason=cp4a_access.DENIED[fault]))
                results[f"el{el}"].update(preflight_observed=True, rejected_before_stack=list(faults),
                                          v4_roundtrips=2, v4_page_extents=[first.frame_bytes, probe.frame_bytes],
                                          rejected_incompatible=2,
                                          traced_prefixes=len(traces),
                                          deepest_stack_store=max(t["deepest_stack_store"] for t in traces))
    result = dict(passed=True, virtual_only=True, cases=results, kernel_sha256=cp4a.GKI,
                  physical_marker_verified=False, physical_boot_ready=False)
    publish(report, result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--capture", type=Path)
    source.add_argument("--snapshot", type=Path, help="guarded virt replay with private memblock metadata")
    parser.add_argument("--kernel", type=Path, help="pinned GKI for --snapshot")
    parser.add_argument("--header", type=Path, help="pinned QEMU plugin header for --snapshot")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    if bool(args.snapshot) != bool(args.kernel) or bool(args.snapshot) != bool(args.header):
        parser.error("--snapshot, --kernel and --header must be supplied together")
    run(args.edk2.resolve(), (args.snapshot or args.capture).resolve(), args.libfdt,
        kernel=args.kernel, header=args.header)
