"""Trace an unmodified Stallion ARM64 XNU executable in a single-core QEMU virt VM."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import struct
import subprocess
import tempfile
import threading

if __package__:
    from . import efi_xnu, guest_init, prelink_inputs, system_root
    from .handoff import NATIVE, PRELINK, GUEST_TRUST_SIZE, RAMDISK_ADDR, TRUST_ADDR, prepare
else:
    import efi_xnu
    import guest_init, prelink_inputs, system_root
    from handoff import NATIVE, PRELINK, GUEST_TRUST_SIZE, RAMDISK_ADDR, TRUST_ADDR, prepare

OUT = Path(__file__).resolve().parents[1] / "build/xnu-virt"
KERNEL = OUT.parent / "unixnu/stallion-native/kernel.macho"


def load_kernel(data, layout=NATIVE):
    if len(data) < 32:
        raise ValueError("truncated Mach-O header")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    if size > len(data) - 32:
        raise ValueError("truncated Mach-O commands")
    if (magic, cpu, subtype, kind) != (0xfeedfacf, 0x100000c, 0, 2):
        raise ValueError("expected an ARM64 Mach-O executable")
    ram = bytearray(layout.top - layout.physical)
    segments = []
    entry = None
    at = 32
    for _ in range(count):
        if at + 8 > 32 + size:
            raise ValueError("truncated Mach-O command")
        cmd, length = struct.unpack_from("<II", data, at)
        if length < 8 or length % 8 or at + length > 32 + size:
            raise ValueError("invalid Mach-O commands")
        if cmd == 0x19:
            if length < 72 or length != 72 + struct.unpack_from("<I", data, at + 64)[0] * 80:
                raise ValueError("invalid segment command")
            va, mem, off, n, _, prot = struct.unpack_from("<QQQQII", data, at + 24)
            if n > mem or off + n > len(data):
                raise ValueError("bad file range")
            if mem:
                start = va - layout.virtual
                end = start + mem
                floor = 0x4000 if layout == PRELINK else layout.image - layout.physical
                if start < floor or end > layout.args - layout.physical:
                    raise ValueError("segment outside kernel window")
                if any(a < end and start < b for a, b, _, _ in segments):
                    raise ValueError("overlapping segments")
                ram[start:start + n] = data[off:off + n]
                segments.append((start, end, n, prot))
        elif cmd == 5:
            if length != 288 or entry is not None or struct.unpack_from("<II", data, at + 8) != (6, 68):
                raise ValueError("unexpected ARM64 thread state")
            entry = struct.unpack_from("<Q", data, at + 272)[0] - layout.virtual
        at += length
    header = layout.image - layout.physical
    if ram[header:header + 32 + size] != data[:32 + size]:
        raise ValueError("missing Mach header at XNU image base")
    if (at != 32 + size or entry is None or entry % 4 or
            not any(prot & 4 and start <= entry and entry + 4 <= start + n for start, _, n, prot in segments)):
        raise ValueError("bad kernel entry")
    # ldr x0, literal; b entry; .quad boot_args_pa
    struct.pack_into("<IIQ", ram, 0, 0x58000040, 0x14000000 | ((entry - 4) // 4), layout.args)
    return ram, layout.physical + entry


def packet(p, cmd):
    data = cmd.encode()
    p.stdin.write(b"$" + data + b"#%02x" % (sum(data) & 255))
    p.stdin.flush()
    if p.stdout.read(2) != b"+$":
        raise RuntimeError("no QEMU reply to " + cmd)
    data = bytearray()
    while True:
        c = p.stdout.read(1)
        if not c or len(data) > 65536:
            raise RuntimeError("truncated QEMU reply")
        if c == b"#":
            break
        data.extend(c)
    if int(p.stdout.read(2), 16) != sum(data) & 255:
        raise RuntimeError("bad checksum")
    p.stdin.write(b"+")
    p.stdin.flush()
    return data.decode()


# Stop at function entry. A hit records execution, not successful return.
STEPS = (
    "entry", "_arm_init", "_PE_init_platform", "_SecureDTInit",
    "_s5400_stallion_kernel_entry", "_ml_parse_cpu_topology", "_arm_vm_init",
    "_pmap_bootstrap", "_PE_create_console", "_PE_init_cpu", "_machine_startup",
    "_kernel_bootstrap", "_vm_mem_bootstrap", "_machine_init", "_kernel_bootstrap_thread",
    "_PE_init_iokit", "_OSlibkernInit", "_corecrypto_kext_start", "_lockdown_mode_init",
    "_trust_cache_runtime_init",
)
DRIVER_STATE = {"_armdt_platform_configured": 4, "_armdt_platform_cpu_count": 4,
                "_armcpu_gic_ready": 4, "_armcpu_timer_interrupts": 8}
POLICY_LOG = (
    "Security policy loaded: AppleImage4 hooks (AppleImage4)",
    "Security policy loaded: Apple Mobile File Integrity (AMFI)",
    "Security policy loaded: Seatbelt sandbox policy (Sandbox)",
    "loaded external trust cache module: 0", "loaded external trust cache module: 1",
    "completed loading external trust cache modules",
)
PRELINK_STEPS = tuple(name for name in STEPS if name != "_corecrypto_kext_start") + (
    "_load_static_trust_cache", "_machine_lockdown", "_PE_lockdown_iokit", "_bsd_init",
    "_IOKitBSDInit", "_IOFindBSDRoot",
)
# bsd/sys/fsctl.h: _IOW('h', 51, uint32_t)
ROOTAUTH = 0x80046833
DISK_ROOT = PRELINK_STEPS + ("_vfs_mountroot", "mount return", "_IOSecureBSDRoot",
                             "_VNOP_IOCTL", "rootauth return", "_bsd_utaskbootstrap")
BSD_ROOT = PRELINK_STEPS + (
    "_mdevadd", "_vfs_mountroot", "_mockfs_mountroot", "_mdevstrategy",
    "_IOSecureBSDRoot", "_bsd_utaskbootstrap", "_bsdinit_task", "_load_init_program",
)
INIT_STEPS = ("_mockfs_read", "_exec_mach_imgact", "_start")
ROOT_STEPS = BSD_ROOT + INIT_STEPS + ("_done",)
DISK_STEPS = ROOT_STEPS[:-1] + ("_discovered", "_mount")
DIRECT_STEPS = DISK_STEPS + ("mount return", "_statfs64", "_done")
APFS_STEPS = BSD_ROOT + ("_mount", "mount return") + INIT_STEPS + ("_discovered", "_statfs64", "_done")
STORAGE_STATE = {"_native_virtio_ready": 4, "_native_virtio_mmio_physical": 8,
                 "_native_virtio_sectors": 8, "_native_virtio_read_requests": 4, "_native_virtio_read_failures": 4}
BLOCK_META = "__ZN20IOBlockStorageDevice10gMetaClassE"
SERVICE_META = "__ZN9IOService10gMetaClassE"
PANICS = ("_panic", "_panic_with_options", "_Debugger")
EARLY_LOGS = ("_PE_create_console", "_PE_init_cpu", "_kernel_bootstrap", "_kernel_bootstrap_thread", *PANICS)
RESULT = "_s5400_stallion_boot_result"
# enum s5400_result in include/S5400.h
BOARD_MISMATCH, DISABLED, NOT_READY = 2, 12, 13


def read_memory(ask, addr, size):
    data = bytearray()
    while size:
        n = min(size, 1024)
        block = ask(f"m{addr:x},{n:x}")
        if len(block) != n * 2:
            raise RuntimeError(f"QEMU could not read {n} bytes at {addr:#x}")
        data.extend(bytes.fromhex(block))
        addr += n
        size -= n
    return bytes(data)


def message_bytes(ask, syms):
    # bsd/sys/msgbuf.h. Read the written prefix or rotate a wrapped ring.
    raw = read_memory(ask, syms["_msgbuf"], 24)
    magic, size, write, _, base = struct.unpack("<4IQ", raw)
    if (magic != 0x63061 or not 0 < size <= 1 << 20 or write >= size or
            not base or base + size > 1 << 64):
        raise RuntimeError("invalid XNU msgbuf")
    data = read_memory(ask, base, write)
    if read_memory(ask, base + write, 1) != b"\0":
        data = read_memory(ask, base + write, size - write) + data
    return data


def messages(ask, syms):
    return message_bytes(ask, syms).decode("utf-8", errors="replace")


def capture_early(ask, syms, report, name):
    """Save the stopped EFI guest's console immediately, before resuming it."""
    if name not in EARLY_LOGS:
        raise ValueError("unknown log checkpoint")
    snapshots = report.setdefault("early_logs", {})
    try:
        raw = message_bytes(ask, syms)
    except (RuntimeError, ValueError, struct.error):
        # A panic before msgbuf initialization must still report its original cause.
        snapshots[name] = {"available": False}
        return
    if raw:
        path = OUT / f"{report['prefix']}.{name}.log"
        path.write_bytes(raw)
        snapshots[name] = dict(available=True, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                               kprintf=b"kprintf initialized" in raw, screen=b"initialize_screen:" in raw,
                               bank=b"BANK subsystem is initialized" in raw)
    else:
        snapshots[name] = {"available": False}


def storage_state(ask, syms):
    state = {var: int.from_bytes(read_memory(ask, syms[var], width), "little")
             for var, width in STORAGE_STATE.items()}
    state["sector_sha256"] = read_memory(ask, syms["_native_virtio_first_sector_sha256"], 32).hex()
    # OSMetaClass superClassLink and classSize offsets from the pinned DWARF.
    parent, size = struct.unpack("<Q8xI", read_memory(ask, syms[BLOCK_META] + 16, 20))
    parent_size, = struct.unpack("<I", read_memory(ask, syms[SERVICE_META] + 32, 4))
    state["class_layout"] = (parent, size, parent_size) == (syms[SERVICE_META], 0x90, 0x88)
    return state


def trace(p, syms, mode, report, layout, steps, reference=None, staged=None, display=None):
    def ask(cmd):
        return packet(p, cmd)

    def breakpoint(op, addr):
        if ask(f"{op}1,{addr:x},4") != "OK":
            raise RuntimeError(f"breakpoint failed at {addr:#x}")

    if not ask("?").startswith(("T05", "S05")):
        raise RuntimeError("unexpected QEMU initial stop")
    if "external_initrd" in report:
        rd = report["external_initrd"]
        sec = 0x42000000  # QEMU firmware destination in tools/bootshim.py
        breakpoint("Z", sec)
        if not ask("c").startswith(("T05", "S05")):
            raise RuntimeError("failed to stop before SEC")
        regs = struct.unpack_from("<33Q", bytes.fromhex(ask("g")))
        if regs[32] != sec:
            raise RuntimeError("unexpected SEC entry")
        breakpoint("z", sec)
        rd["start"] = efi_xnu.incoming_tree(display, regs[0], lambda a, n: read_memory(ask, a, n), rd["size"])
        rd["sec_bytes_checked"] = efi_xnu.verify_external(display, rd)
    deferred = {"mount return", "rootauth return", "_VNOP_IOCTL"}
    points = {syms[name]: name for name in (*steps, *PANICS) if name not in deferred}
    if steps in (ROOT_STEPS, DISK_STEPS, DIRECT_STEPS, APFS_STEPS):
        points[syms["_failed"]] = "_failed"
    for addr in points:
        breakpoint("Z", addr)
    alias = layout.virtual - layout.physical
    expected_x0 = {"entry": layout.args, "_arm_init": alias + layout.args,
                   "_PE_init_platform": 0, "_SecureDTInit": alias + layout.tree,
                   "_s5400_stallion_kernel_entry": alias + layout.args}

    def drivers():
        return {var: int.from_bytes(read_memory(ask, syms[var], width), "little")
                for var, width in DRIVER_STATE.items()}

    def interrupt():
        p.stdin.write(b"\x03")
        p.stdin.flush()

    auth_sp = None
    for expected in (*steps, "after checkpoint"):
        sample = layout == PRELINK and expected == "after checkpoint"
        if sample or expected in APFS_STEPS[len(PRELINK_STEPS):] or expected in ("_VNOP_IOCTL", "rootauth return"):
            # Bound root discovery and capture the XNU log.
            timer = threading.Timer(5 if mode == "diagnose" else 2, interrupt)
            timer.start()
            try:
                reason = ask("c")
            finally:
                timer.cancel()
                timer.join()
        else:
            reason = ask("c")
        regs = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
        pc, pstate = regs[32:]
        name = points.pop(pc, "unexpected stop")
        report["events"].append({"name": name, "pc": hex(pc), "el": (pstate >> 2) & 3})
        if sample and reason.startswith(("T02", "S02")) and name == "unexpected stop" and (pstate >> 2) & 3 == 1:
            report["events"][-1]["name"] = "root-wait sample"
            report["driver"] = drivers()
            return
        if steps == DISK_ROOT and name == "_vfs_mountroot":
            report["driver"] = drivers()
            report["storage"] = storage_state(ask, syms)
            report["root_device"] = read_memory(ask, syms["_rootdevice"], 16).split(b"\0", 1)[0].decode()
        if name in PANICS:
            if report.get("efi") and (pstate >> 2) & 3 == 1:
                capture_early(ask, syms, report, name)
            detail = name
            if name == "_panic":
                detail = read_memory(ask, regs[0], 128).split(b"\0")[0].decode(errors="replace")
                if detail == "%s":
                    addr = int.from_bytes(read_memory(ask, regs[31], 8), "little")
                    detail = read_memory(ask, addr, 192).split(b"\0")[0].decode(errors="replace")
            report["panic"] = detail
            raise RuntimeError(f"{name} from {regs[30]:#x}: {detail}")
        target_el = 0 if expected in guest_init.APFS_USER else 1
        if name == "_failed" and report.get("mount_errno"):
            denied = "System Policy: launchd(1) deny(1) file-read-data /dev/disk1s1" in report.get("kernel_log", "")
            detail = " (System Policy denied file-read-data)" if denied else ""
            raise RuntimeError(f"mount /dev/disk1s1 failed with errno {report['mount_errno']}{detail}")
        if name == "_failed":
            raise RuntimeError(f"guest syscall failed: x0={regs[0]}, x16={regs[16]}")
        if name != expected or not reason.startswith(("T05", "S05")) or (pstate >> 2) & 3 != target_el:
            raise RuntimeError(f"expected {expected} at EL{target_el}, got {name} at {pc:#x} ({reason})")
        if report.get("efi") and name in EARLY_LOGS:
            capture_early(ask, syms, report, name)
        if report.get("cp4a_extent") and name in ("_kernel_bootstrap", "_done"):
            rd = report["external_initrd"]
            key = "bootstrap_bytes_checked" if name == "_kernel_bootstrap" else "pid1_bytes_checked"
            rd[key] = efi_xnu.verify_external(display, rd)
        if steps == DISK_ROOT and name == "_IOSecureBSDRoot":
            # Only trace the root ioctl after mount. Earlier I/O calls are unrelated.
            points[syms["_VNOP_IOCTL"]] = "_VNOP_IOCTL"
            breakpoint("Z", syms["_VNOP_IOCTL"])
        if name == "_VNOP_IOCTL":
            vnode = int.from_bytes(read_memory(ask, syms["_rootvnode"], 8), "little")
            if not vnode or regs[0] != vnode or regs[1] != ROOTAUTH:
                raise RuntimeError(f"unexpected ioctl before root authentication: {regs[1]:#x}")
            report["rootauth_command"] = hex(regs[1])
            auth_sp = regs[31]
            points[regs[30]] = "rootauth return"
            breakpoint("Z", regs[30])
        if name == "rootauth return":
            if regs[31] != auth_sp:
                raise RuntimeError("root authentication returned on a different stack")
            report["rootauth_errno"] = regs[0] & 0xffffffff
        if name == "_bsd_utaskbootstrap":
            report["root_device"] = read_memory(ask, syms["_rootdevice"], 16).split(b"\0", 1)[0].decode()
            report["root_vnode"] = hex(int.from_bytes(read_memory(ask, syms["_rootvnode"], 8), "little"))
            report["driver"] = drivers()
            if steps == DISK_ROOT:
                return
        if name == "_discovered":
            if not 0 < regs[25] <= 16368:
                raise RuntimeError("invalid devfs directory byte count")
            names = guest_init.entries(read_memory(ask, regs[31], regs[25]))
            report["devices"] = sorted(n for n in names if n.startswith(("disk", "rdisk")))
        if ((name == "_mount" and steps in (DIRECT_STEPS, APFS_STEPS))
                or (name == "_vfs_mountroot" and steps == DISK_ROOT)):
            points[regs[30]] = "mount return"
            breakpoint("Z", regs[30])
        if name == "mount return":
            report["mount_errno"] = regs[0] & 0xffffffff
            if steps == DISK_ROOT and report["mount_errno"]:
                raise RuntimeError(f"vfs_mountroot failed with errno {report['mount_errno']}")
            if steps == APFS_STEPS and report["mount_errno"]:
                raise RuntimeError(f"boot data mount failed with errno {report['mount_errno']}")
        if name in ("_mount", "mount return"):
            report["storage"] = storage_state(ask, syms)
        if name in ("_exec_mach_imgact", "_mount", "mount return", "_statfs64"):
            # The guest kernel's mappings are unavailable to GDB at EL0.
            report["kernel_log"] = messages(ask, syms)
        if steps == DISK_STEPS and name == "_mount":
            return
        if name == "_done" and steps in (DIRECT_STEPS, APFS_STEPS):
            system_data = report.get("system_profile") == "system-data"
            file_read = reference is not None or system_data
            page = regs[26] if file_read else regs[31]
            report["volume"] = guest_init.volume(read_memory(ask, page, 4096), regs[24])
            if file_read:
                if regs[27] > guest_init.FILE_SIZE:
                    raise RuntimeError("unexpected APFS read length")
                data = read_memory(ask, regs[31], regs[27])
                if system_data:
                    report["system_version"] = guest_init.version_evidence(data, regs[28], regs[0])
                else:
                    report["apfs_file"] = guest_init.file_evidence(
                        reference, data, regs[27], regs[28], regs[0], report["volume"]["entries"])
            return
        if name in ("_done", "_discovered"):
            readback = read_memory(ask, regs[22] if name == "_discovered" else regs[31], guest_init.PROBE_SIZE)
            report["user"] = dict(pid=regs[19], fd=regs[20], size=regs[21], close=regs[0],
                                  sha256=hashlib.sha256(readback).hexdigest())
            if name == "_done":
                return
        if name == "entry" and report.get("efi"):
            if "external_initrd" in report:
                rd = report["external_initrd"]
                rd["xnu_bytes_checked"] = efi_xnu.verify_external(display, rd)
                if report.get("trace_stores"):
                    report["entry_stores"] = efi_xnu.store_counts(display, rd)
            if regs[1:4] != (0, 0, 0) or regs[31] != layout.top or pstate & 0x3c0 != 0x3c0:
                raise RuntimeError("invalid EFI entry state")
            report["events"][-1].update(x0=hex(regs[0]), sp=hex(regs[31]), daif=hex(pstate & 0x3c0))
            if not staged:
                raise RuntimeError("missing EFI entry comparison")
            for address, block in staged.items():
                if read_memory(ask, address, len(block)) != block:
                    raise RuntimeError(f"EFI readback mismatch at {address:#x}")
            report["entry_bytes_checked"] = sum(map(len, staged.values()))
            report["entry_ppm_sha256"] = efi_xnu.scanout(display, "entry")
        if name == "_PE_create_console" and report.get("efi"):
            report["pe_video"] = efi_xnu.check_pe_video(read_memory(ask, syms["_PE_state"], 138))
        if name == "_kernel_bootstrap" and report.get("efi"):
            copied = read_memory(ask, syms["_const_boot_args"] + 40, 48)
            if copied != efi_xnu.VIDEO or "pe_video" not in report:
                raise RuntimeError("XNU did not retain the EFI boot video")
            report["boot_video_retained"] = True
            info = read_memory(ask, syms["_vinfo"], 72)
            report["console"] = efi_xnu.check_console(info, lambda addr, size: read_memory(ask, addr, size))
            # Copy only the ASCII glyphs while kernel translation is active.
            (display / "font").write_bytes(read_memory(ask, syms["_iso_font"], 128 * 16))
        if name in expected_x0 and regs[0] != expected_x0[name]:
            raise RuntimeError(f"{name} x0 mismatch: {regs[0]:#x}")
        if name in ("_s5400_stallion_kernel_entry", "_arm_vm_init"):
            status = int.from_bytes(read_memory(ask, syms[RESULT], 4), "little")
            report["events"][-1]["board_result"] = status
            target = BOARD_MISMATCH if mode == "wrong-id" else DISABLED
            if status != (target if name == "_arm_vm_init" else NOT_READY):
                raise RuntimeError(f"unexpected board result {status} at {name}")
            if name == "_arm_vm_init" and mode == "wrong-id":
                return
        if layout == NATIVE and name == steps[-1] and mode != "diagnose":
            return
        breakpoint("z", pc)
    raise RuntimeError("no diagnostic stop")


def prelink_state(log, driver, root=None, *, disk_root=False):
    checks = {
        "policies_and_caches": all(text in log for text in POLICY_LOG),
        "gic_and_timer": (driver.get("_armdt_platform_configured") == 1
                          and driver.get("_armdt_platform_cpu_count") == 1
                          and driver.get("_armcpu_gic_ready") == 1
                          and driver.get("_armcpu_timer_interrupts", 0) > 0),
    }
    if disk_root:
        checks.update(guest_init.disk_root_evidence(log, root))
    elif root is None:
        checks["waiting_for_media"] = any("Waiting on " in line and "IOMedia" in line for line in log.splitlines())
    else:
        checks.update(guest_init.evidence(log, root))
    return checks


def output_name(steps, mode, file_test=False, system=None):
    if system:
        return system + "-" + mode
    if file_test:
        return "apfs-file-" + mode
    if steps == DISK_ROOT:
        return "apfs-root-" + mode
    if steps == DISK_STEPS:
        return "storage-" + mode
    if steps == DIRECT_STEPS:
        return "direct-" + mode
    if steps == APFS_STEPS:
        return "apfs-" + mode
    prefix = "ramdisk-" if steps == ROOT_STEPS else "prelink-" if steps == PRELINK_STEPS else ""
    return prefix + mode


def guest(docker, path, syms, mode, report, layout, steps, disk=None, reference=None, staged=None,
          store_header=None):
    runner = []
    mounts = []
    if disk:
        mounts = ["--mount", f"type=bind,source={disk},target=/data.img,readonly"]
    if docker:
        runner = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop=ALL",
                  *mounts, "--mount", f"type=bind,source={path},target=/ram.bin,readonly", docker,
                  "timeout", "-k", "2", "30"]
    cmd = [*runner, "qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max,cntfrq=24576000",
           "-m", "1280M", "-smp", "1", "-nodefaults", "-display", "none", "-monitor", "none",
           "-serial", "none", "-no-reboot", "-S", "-gdb", "stdio", "-device",
           f"loader,file={'/ram.bin' if docker else path},addr={layout.physical:#x},cpu-num=0,force-raw=on"]
    if disk:
        cmd.extend(["-global", "virtio-mmio.force-legacy=false", "-drive",
                    f"if=none,id=data,format=raw,readonly=on,file={'/data.img' if docker else disk}",
                    "-device", "virtio-blk-device,drive=data,bus=virtio-mmio-bus.0"])
    if report.get("efi"):
        serial = OUT / (report["prefix"] + ".uart")
        serial.unlink(missing_ok=True)
        screen = OUT / (report["prefix"] + ".png")
        screen.unlink(missing_ok=True)
        cmd = [*efi_xnu.command(path, serial), "-S", "-gdb", "stdio",
               "-qmp", f"unix:{path.parent / 'qmp'},server=on,wait=off"]
        if "external_initrd" in report:
            cmd.extend(["-initrd", path.parent / "incoming.initrd"])
        if store_header:
            cmd.extend(["-plugin", efi_xnu.store_plugin(path.parent, store_header, report["cp4a_extent"])])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        watchdog = threading.Timer(35, p.kill)
        watchdog.start()
        try:
            trace(p, syms, mode, report, layout, steps, reference, staged, path.parent)
            if store_header:
                rd = report["external_initrd"]
                report["final_stores"] = efi_xnu.store_counts(path.parent, rd, report["entry_stores"])
            if report.get("efi"):
                report["firmware"] = efi_xnu.check_serial(serial, mode == "wrong-id")
                png = path.parent / "console.png" if mode != "wrong-id" else None
                report["last_ppm_sha256"] = efi_xnu.scanout(path.parent, "last", png)
                report["scanout_changed"] = report["entry_ppm_sha256"] != report["last_ppm_sha256"]
                if mode == "wrong-id":
                    if report["scanout_changed"]:
                        raise RuntimeError("wrong-board control changed the EFI screen")
                else:
                    ppm = (path.parent / "last.ppm").read_bytes()
                    font = (path.parent / "font").read_bytes()
                    report["console_markers"] = efi_xnu.console_markers(ppm.split(b"\n", 3)[3], font)
                    png.replace(screen)
        finally:
            try:
                if any(e["name"] == "_kernel_bootstrap_thread" for e in report["events"]):
                    log = report.pop("kernel_log", None)
                    if report["events"][-1]["el"] == 1:
                        log = messages(lambda cmd: packet(p, cmd), syms)
                    log = log or ""
                    filename = output_name(steps, mode, reference is not None, report.get("system_profile"))
                    filename = report.get("prefix", filename)
                    (OUT / f"{filename}.log").write_text(log, encoding="utf-8")
                    report["provider_started"] = "corecrypto_kext_start completed successfully" in log
                    if layout == PRELINK:
                        root = None if steps == PRELINK_STEPS else report
                        report["prelink"] = prelink_state(log, report.get("driver", {}), root,
                                                          disk_root=steps == DISK_ROOT)
                        if steps == DISK_ROOT and "system_profile" in report:
                            report["root_auth"] = system_root.auth_trace(log, report)
                        if disk and steps != DISK_ROOT:
                            report["prelink"].update(guest_init.disk_evidence(
                                log, report, steps == DIRECT_STEPS, boot_data=steps == APFS_STEPS))
                            if reference is not None:
                                report["prelink"]["apfs_file"] = report.get("apfs_file", {}).get("verified", False)
                    report["post_passed"] = "all tests PASSED" in log and "FIPSPOST_KEXT" in log
            finally:
                if p.poll() is None:
                    try:
                        p.stdin.write(b"$k#6b")
                        p.stdin.flush()
                        p.wait(timeout=4)
                    except (BrokenPipeError, subprocess.TimeoutExpired):
                        p.kill()
                watchdog.cancel()


def boot_image(data, negative, trust=None, program=None, probe=None, storage=False, boot_data=False, file_test=False,
               disk_root=False, system_blob=None, root_uuid=None, system_data=False, snapshot=None):
    layout = PRELINK if trust is not None else NATIVE
    ram, entry = load_kernel(data, layout)
    args, tree = prepare(layout, guest=True, ramdisk=program is not None, storage=storage, boot_data=boot_data,
                         disk_root=disk_root, system_blob=system_blob, root_uuid=root_uuid,
                         system_data=system_data, snapshot=snapshot)
    if program is not None:
        trust, disk = guest_init.fixtures(trust, program, probe, storage, boot_data, file_test, system_data)
        start = RAMDISK_ADDR - layout.physical
        ram[start:start + len(disk)] = disk
    elif trust is not None and hashlib.sha256(trust).hexdigest() != prelink_inputs.TRUST_SHA:
        raise ValueError("expected the pinned 21H461 trust cache bundle")
    if trust is not None:
        start = TRUST_ADDR - layout.physical
        ram[start:start + len(trust)] = trust
    if negative:
        key = struct.pack("<32sII", b"loader-dtbo-id", 4, 0x61306)
        if tree.count(key) != 1:
            raise ValueError("missing or ambiguous overlay ID")
        tree = tree.replace(key, struct.pack("<32sII", b"loader-dtbo-id", 4, 0x60806))
    for addr, raw in ((layout.args, args), (layout.tree, tree)):
        off = addr - layout.physical
        ram[off:off + len(raw)] = raw
    return ram, entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path)
    parser.add_argument("--prelink", action="store_true", help="run the pinned Apple extension profile")
    parser.add_argument("--ramdisk", action="store_true", help="mount a synthetic md0 root on the prelinked VM")
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument("--storage", action="store_true", help="check APFS discovery before the mount syscall")
    storage.add_argument("--apfs", action="store_true", help="require a read-only APFS data mount")
    storage.add_argument("--apfs-file", action="store_true", help="verify an 8193-byte APFS file and EOF")
    storage.add_argument("--apfs-root", action="store_true", help="probe disk1s1 as root, stopping before PID 1")
    storage.add_argument("--system-root", type=Path, metavar="DIR", help="probe the 21H461 disk and SystemVolume payload")
    storage.add_argument("--system-uuid", type=Path, metavar="DIR", help="match the 21H461 APFS volume by UUID")
    storage.add_argument("--system-data", type=Path, metavar="DIR", help="boot md0 and read the original OS version")
    storage.add_argument("--installed-root", type=Path, metavar="IMAGE", help="probe a local installed 21H461 system disk")
    parser.add_argument("--snapshot", metavar="NAME", help="select an existing sealed snapshot for --installed-root")
    storage.add_argument("--system-media", type=Path, metavar="DIR", help="control with the same original disk alone")
    storage.add_argument("--apfs-direct", action="store_true", help="reproduce the direct userspace mount request")
    parser.add_argument("--docker", metavar="IMAGE", help="run QEMU in the specified container image")
    parser.add_argument("--diagnose", action="store_true", help="trace the guest through a known root failure, extend prelink timeouts and omit the wrong-ID run")
    parser.add_argument("--efi", action="store_true", help="boot via local Mu firmware and a FAT disk")
    external = parser.add_mutually_exclusive_group()
    external.add_argument("--external-initrd", action="store_true",
                          help="verify a separate synthetic Linux ramdisk across the QEMU EFI handoff")
    external.add_argument("--cp4a-initrd", type=Path, metavar="OBSERVATION",
                          help="model CP4A fragment lengths and the observed external initrd size")
    parser.add_argument("--store-header", type=Path, help="trace CP4A VM stores with the pinned QEMU plugin header")
    opts = parser.parse_args()
    if opts.store_header and not opts.cp4a_initrd:
        parser.error("--store-header requires --cp4a-initrd")
    december_bytes = None
    if opts.cp4a_initrd:
        if not opts.efi or not __package__:
            parser.error("--cp4a-initrd requires python3 -m tools.xnu_virt --efi")
        try:
            december_bytes = efi_xnu.cp4a_extent(opts.cp4a_initrd)
        except (OSError, ValueError, TypeError, KeyError):
            parser.error("invalid CP4A observation")
        opts.external_initrd = True
    if opts.external_initrd and not opts.efi:
        parser.error("--external-initrd requires --efi")
    opts.apfs = opts.apfs or opts.apfs_file or opts.system_data is not None
    system_dir = opts.system_root or opts.system_media or opts.system_uuid or opts.system_data
    if opts.snapshot is not None and not opts.installed_root:
        parser.error("--snapshot requires --installed-root")
    opts.apfs_root = (opts.apfs_root or opts.installed_root is not None
                      or (system_dir is not None and opts.system_data is None))
    if opts.apfs_root and opts.ramdisk:
        parser.error("disk root modes exclude --ramdisk")
    opts.storage = opts.storage or opts.apfs or opts.apfs_direct or opts.apfs_root
    if opts.efi and (opts.storage or opts.docker):
        parser.error("--efi requires local QEMU and a native or prelinked RAM-only profile")
    if opts.storage:
        opts.prelink = True
        opts.ramdisk = not opts.apfs_root
        opts.kernel = opts.kernel or KERNEL.parent.parent / "stallion-storage/kernel.macho"
    if opts.ramdisk and not opts.prelink:
        parser.error("--ramdisk requires --prelink")
    layout = PRELINK if opts.prelink else NATIVE
    steps = PRELINK_STEPS if opts.prelink else STEPS
    if opts.apfs_root:
        steps = DISK_ROOT
    elif opts.system_data:
        steps, executable, symbols = APFS_STEPS, "system-init", guest_init.SYSTEM_USER
    elif opts.apfs_file:
        steps, executable, symbols = APFS_STEPS, "file-init", guest_init.FILE_USER
    elif opts.apfs:
        steps, executable, symbols = APFS_STEPS, "volume-init", guest_init.VOLUME_USER
    elif opts.storage:
        steps = DIRECT_STEPS if opts.apfs_direct else DISK_STEPS
        executable, symbols = "apfs-init", guest_init.APFS_USER
    elif opts.ramdisk:
        steps, executable, symbols = ROOT_STEPS, "guest-init", guest_init.USER
    opts.kernel = opts.kernel or (KERNEL.parent.parent / "stallion-prelink/kernel.macho" if opts.prelink else KERNEL)
    trust = program = probe = disk = reference = system_blob = profile = root_uuid = snapshot = None
    disk_sha = system_root.RAW_SHA
    try:
        data = opts.kernel.read_bytes()
        if opts.prelink:
            trust = opts.kernel.with_name("TrustCache").read_bytes()
            record = json.loads(opts.kernel.with_suffix(".json").read_bytes())
            prelink_inputs.validate(record, data, trust)
        if opts.ramdisk:
            program = opts.kernel.with_name(executable).read_bytes()
            probe = secrets.token_bytes(guest_init.PROBE_SIZE)
        if opts.installed_root:
            profile = "installed-root"
            disk, sector, system_volume, disk_sha = system_root.inspect_installed(opts.installed_root, opts.snapshot)
            root_uuid = system_volume["uuid"]
            snapshot = system_volume["selected_snapshot"]
            system_blob = system_root.payload(disk.parent)
        elif system_dir:
            profile = "system-media" if opts.system_media else "system-root"
            disk, sector, system_volume = system_root.inspect_disk(system_dir)
            if opts.apfs_root and not opts.diagnose:
                system_root.check_boot_root(system_volume)
            if opts.system_data:
                profile = "system-data"
            elif opts.system_uuid:
                profile = "system-uuid"
                root_uuid = system_volume["uuid"]
            if opts.system_root or opts.system_uuid:
                system_blob = system_root.payload(system_dir)
        elif opts.storage:
            disk = opts.kernel.with_name("files.img" if opts.apfs_file or opts.apfs_root else "data.img").resolve()
            if opts.apfs_file:
                with disk.with_name("stallion.bin").open("rb") as f:
                    reference = f.read(guest_init.FILE_SIZE + 1)
                if len(reference) != guest_init.FILE_SIZE:
                    raise ValueError("expected an 8193-byte stallion.bin")
            sector = guest_init.inspect_disk(disk)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    digest = hashlib.sha256(data).hexdigest()
    syms = {}
    for line in subprocess.check_output(["llvm-nm", "--defined-only", opts.kernel], text=True).splitlines():
        row = line.split()
        if len(row) == 3:
            syms[row[2]] = int(row[0], 16)
    if opts.ramdisk:
        syms.update(symbols)
    missing = set((*steps[1:], *PANICS, RESULT, "_msgbuf")) - syms.keys()
    if opts.prelink:
        missing |= DRIVER_STATE.keys() - syms.keys()
    if opts.ramdisk or opts.apfs_root:
        missing |= {"_rootdevice", "_rootvnode"} - syms.keys()
    if opts.storage:
        missing.difference_update(("mount return", "rootauth return"))
        missing |= (set(STORAGE_STATE) | {"_native_virtio_first_sector_sha256", BLOCK_META, SERVICE_META}) - syms.keys()
    if missing:
        parser.error(f"missing kernel symbols: {sorted(missing)}")
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Kernel SHA-256 {digest}")
    modes = ("diagnose",) if opts.diagnose else ("checkpoint", "wrong-id")
    for mode in modes:
        filename = output_name(steps, mode, opts.apfs_file, profile)
        report = {"mode": mode, "sha256": digest, "events": [], "passed": False}
        if opts.efi:
            filename = "efi-" + filename
            if december_bytes:
                filename = ("cp4a-stores-" if opts.store_header else "cp4a-") + filename
                report.update(cp4a_extent=december_bytes, physical_boot_ready=False)
                if opts.store_header:
                    report["trace_stores"] = True
            elif opts.external_initrd:
                filename = "external-" + filename
            report.update(efi=True, prefix=filename)
            for name in EARLY_LOGS:
                (OUT / f"{filename}.{name}.log").unlink(missing_ok=True)
        if profile:
            report.update(system_profile=profile, disk_sha256=disk_sha, root_uuid=root_uuid,
                          system_blob_bytes=len(system_blob or b""), system_volume=system_volume)
        if opts.prelink:
            report["extensions"] = len(record["components"])
            report["trust_sha256"] = prelink_inputs.TRUST_SHA
        (OUT / f"{filename}.log").unlink(missing_ok=True)
        try:
            if opts.ramdisk:
                report["probe_sha256"] = hashlib.sha256(probe).hexdigest()
                report["guest_init"] = executable
                report["guest_init_sha256"] = hashlib.sha256(program).hexdigest()
            if opts.storage:
                report["sector_sha256"] = sector
            ram, syms["entry"] = boot_image(data, mode == "wrong-id", trust, program, probe, storage=opts.storage,
                                             boot_data=opts.apfs, file_test=opts.apfs_file,
                                             disk_root=opts.apfs_root, system_blob=system_blob,
                                             root_uuid=root_uuid, system_data=opts.system_data is not None,
                                             snapshot=snapshot)
            if opts.ramdisk:
                start = TRUST_ADDR - layout.physical
                report["vm_trust_sha256"] = hashlib.sha256(ram[start:start + GUEST_TRUST_SIZE]).hexdigest()
            with tempfile.TemporaryDirectory(dir=OUT) as tmp:
                staged = None
                if opts.efi:
                    # Feed EFI only the original file and upper boot metadata.
                    # The direct runner's trampoline and staged segments stay on the host.
                    path = Path(tmp) / "xnu.img"
                    metadata = ram[layout.args - layout.physical:]
                    staged = efi_xnu.samples(layout, ram, syms["entry"])
                    efi_xnu.make_disk(path, data, metadata, retry=mode == "wrong-id")
                    if opts.external_initrd:
                        report["external_initrd"] = efi_xnu.external_initrd(
                            path.parent / "incoming.initrd", december_bytes=december_bytes)
                else:
                    path = Path(tmp) / "ram.bin"
                    path.write_bytes(ram)
                guest(opts.docker, path, syms, mode, report, layout, steps, disk, reference, staged,
                      store_header=opts.store_header)
                if opts.efi:
                    snapshots = report.get("early_logs", {})
                    if mode == "wrong-id":
                        if snapshots:
                            raise RuntimeError("unexpected EFI log after board rejection")
                    else:
                        for name in ("_PE_init_cpu", "_kernel_bootstrap", "_kernel_bootstrap_thread"):
                            sample = snapshots.get(name, {})
                            if not (sample.get("kprintf") and sample.get("screen")):
                                raise RuntimeError(f"missing XNU early console at {name}")
                        if not snapshots["_kernel_bootstrap_thread"].get("bank"):
                            raise RuntimeError("missing XNU subsystem initialization log")
                if opts.external_initrd:
                    rd = report["external_initrd"]
                    efi_xnu.require_readbacks(rd, december=bool(december_bytes),
                                              wrong_board=mode == "wrong-id", pid1=opts.ramdisk)
            if opts.prelink and mode != "wrong-id":
                if opts.apfs_file and not report.get("apfs_file", {}).get("verified"):
                    raise RuntimeError("APFS file verification failed, see apfs_file in the JSON report")
                if not report.get("prelink") or not all(report["prelink"].values()):
                    raise RuntimeError(f"incomplete prelink evidence: {report.get('prelink')}")
                print("GICv3 timer interrupts:", report["driver"]["_armcpu_timer_interrupts"])
            if mode != "wrong-id" and not (report.get("provider_started") and report.get("post_passed")):
                raise RuntimeError("missing provider startup or self-test log")
            if opts.ramdisk and mode != "wrong-id":
                print("Mounted md0 on / via mockfs. Verified 32 bytes read by EL0 PID 1 from /probe.bin.")
            if opts.apfs_root and mode != "wrong-id":
                print("Disk root accepted. Stopped at bsd_utaskbootstrap before PID 1.")
            elif opts.storage and mode != "wrong-id":
                print("VirtIO data disk verified. PID 1 found /dev/disk1s1.")
                print("Read-only APFS mount verified." if opts.apfs or opts.apfs_direct else "Stopped before APFS mount.")
            if opts.system_data and mode != "wrong-id":
                print("PID 1 read SystemVersion.plist from read-only APFS: 17.7.11 (21H461).")
            if opts.apfs_file and mode != "wrong-id":
                print("Verified all 8193 bytes of /dev/stallion/stallion.bin and EOF.")
            report["passed"] = True
        except (RuntimeError, ValueError, OSError, struct.error) as err:
            report["error"] = str(err)
            raise SystemExit(f"{mode}: {err}") from err
        finally:
            (OUT / f"{filename}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            for e in report["events"]:
                result = f" result={e['board_result']}" if "board_result" in e else ""
                print(f"EL{e['el']} {e['pc']} {e['name']}{result}")
        print(f"PASS: {mode}")


if __name__ == "__main__":
    main()
