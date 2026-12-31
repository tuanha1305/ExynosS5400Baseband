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

from . import boot_layout, cp4a, cp4a_placement as placement, cp4a_relay as relay, cp4a_runtime
from . import entry_signal, first_entry, handoff_tree, inventory

OUT = cp4a.OUT / "marker"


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

    def check(self, ask, layout, pointer, el):
        base = layout.image[0]
        output = base + self.symbols["vm_tree"]
        guest = shifted_layout(layout, output)
        entry = guest.image[0]
        parked = base + self.symbols["parked"]
        for pc in (entry, parked):
            if ask(f"Z1,{pc:x},4") != "OK":
                raise RuntimeError("cannot trace VM relay")
        if not ask("c").startswith(("T05", "S05")):
            raise RuntimeError("missing VM relay breakpoint")
        regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
        if (regs[32] != (parked if self.reject else entry) or regs[33] & 0x3cf != 0x3c1 + 4*el or
                regs[31] != base + self.symbols["image_end"] or
                regs[19:23] != (pointer, el*4, 2, (1 << 64)-1)):
            raise ValueError("wrong PC, stack, EL or source tree")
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
            if any(read_guest(ask, output, relay.CAPACITY)):
                raise ValueError("rejection touched tree workspace")
            return
        if (regs[:5] != (output, 0, 0, 0, entry) or regs[23:26] != (3, entry, base) or
                read_guest(ask, entry, 64) != (self.folder / "gki.Image").read_bytes()[:64]):
            raise ValueError("unexpected GKI argument or header")
        copied = read_guest(ask, output, guest.tree_size)
        entry_signal.check_copy(self.folder, source, copied, f"uxr-{self.token}-{el}-02-ff-000003")


def build(folder, core, raw):
    token = secrets.token_hex(6)
    first_entry.build(core, folder, cp4a=True, relay_token=token)
    prefix = (folder / "relay-prefix.bin").read_bytes()
    image = relay.assemble(prefix, raw)
    (folder / "virt-relay.bin").write_bytes(image)
    lines = subprocess.check_output(["llvm-nm", folder / "entry.elf"], text=True).splitlines()
    symbols = {s.split()[2]: int(s.split()[0], 16) for s in lines if len(s.split()) == 3}
    offset = symbols["vm_tree"]
    guard = entry_signal.GUARD
    if (len(prefix) != symbols["image_end"] or offset < len(guard) + placement.PAGE or
            offset + relay.CAPACITY + len(guard) > len(prefix) - 16384 or
            prefix[offset-len(guard):offset+relay.CAPACITY+len(guard)] != guard + bytes(relay.CAPACITY) + guard):
        raise ValueError("invalid VM tree workspace")
    return Probe(folder, symbols, token)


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


def run(core, capture, library):
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / "result.json"
    report.write_text('{"passed":false,"physical_boot_ready":false}\n')
    raw = inventory.checked(capture.parent / "gki.Image", cp4a.GKI)
    sections = placement.image_layout(raw)
    record = json.loads((capture / "runtime.json").read_text())
    path = capture / "handoff.dtb"
    if path.stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized capture")
    data = inventory.checked(path, record["dt_sha256"])
    tree = inventory.Tree.standalone(library, data)
    end = cp4a_runtime.compare(tree, record)
    exclusions = placement.excluded_ranges(tree, end)
    layout = placement.resources(record, len(data), sections, exclusions)
    placement.check_extension(layout, record["resources"], exclusions)
    cmd = ["qemu-system-aarch64", "-cpu", "max", "-m", "3072M", "-nodefaults",
           "-monitor", "none", "-display", "none", "-nic", "none", "-no-reboot"]
    results = {}
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp).resolve()
        placement.build_transition(folder)
        for el in (1, 2):
            machine = "virt,gic-version=3" + (",virtualization=on" if el == 2 else "")
            placement.prepare(folder, layout, raw, machine, cmd, dual=True)
            path = folder / "virt.dtb"
            source = packed_virt(library, path.read_bytes())
            path.write_bytes(source)

            def exercise(trial=None):
                size = path.stat().st_size
                if boot_layout.align(size) != layout.tree_window[1] - layout.tree_window[0]:
                    raise ValueError("test input exceeds its reserved window")
                current = replace(layout, tree_size=size)
                return placement.exercise(folder, cmd, machine, current, 0, el, transition=True, relay=trial)

            verify(exercise(), record, layout, sections, el)
            print(f"EL{el} direct GKI reached PID 1 without a marker", flush=True)
            # Replay the entire first copied tree against a separately built second relay.
            def marked_boot():
                probe = build(folder, core, raw)
                if probe.token.encode() in source or probe.token.encode() in (folder / "initrd").read_bytes():
                    raise ValueError("marker present before relay")
                expected = shifted_layout(layout, layout.image[0] + probe.symbols["vm_tree"])
                log = exercise(probe)
                verify(log, record, expected, sections, el, probe.token)
                return probe, log

            first, old_log = marked_boot()
            old_tree = (folder / "expected.dtb").read_bytes()
            probe, _ = marked_boot()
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
    result = dict(passed=True, virtual_only=True, cases=results, kernel_sha256=cp4a.GKI,
                  physical_marker_verified=False, physical_boot_ready=False)
    report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    run(args.edk2.resolve(), args.capture.resolve(), args.libfdt)
