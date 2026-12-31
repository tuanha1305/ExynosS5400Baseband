"""Build and exercise a RAM-only ARM64 DTB reader under QEMU's GDB stub."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import threading

if __package__:
    from . import boot_layout, dxe, inventory, ram, xnu_virt
else:
    import boot_layout
    import dxe
    import inventory
    import ram
    import xnu_virt

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "boot/entry"
UEFI = ROOT / "boot/uefi"
OUT = ROOT / "build/first-entry"


def check_leaf(listing, size):
    """Reject spills, calls, special registers and indirect control flow before SP."""
    safe = set(("add adds adr adrp and ands asr b bic cbnz cbz ccmp cinc cmp csel cset csinc "
                "eor ldp ldr ldrb ldrh ldur ldurb lsl lsr mov movk msub mul mvn nop orr "
                "ret rev sub subs tbnz tbz tst ubfx umull").split())
    pc, returned = 0, False
    for line in listing.splitlines():
        insn = re.match(r"^\s*([0-9a-f]+):\s+(\S+)(.*)$", line)
        if not insn:
            continue
        addr, op, args = insn.groups()
        if (int(addr, 16) != pc or
                (op not in safe and not re.fullmatch(r"b\.[a-z]{2}", op)) or
                re.search(r"\b(?:w?sp|[wx](?:18|29|30)|fp|lr)\b", args) or
                (op == "ret" and args.strip())):
            raise ValueError("unsafe instruction in pre-stack leaf")
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            target = re.search(r"\b0x([0-9a-f]+)\s+<preflight(?:\+0x[0-9a-f]+)?>", args)
            if not target or int(target[1], 16) not in range(0, size, 4):
                raise ValueError("branch leaves pre-stack leaf")
        pc += 4
        returned |= op == "ret"
    if pc != size or not returned:
        raise ValueError("incomplete pre-stack disassembly")


def build(core, out=OUT, *, screen=False, signal_token=None, vm_initrd_bytes=None, vm_lz4=False,
          vm_review=False, vm_contiguous=False, cp4a=False, relay_token=None, runtime_abl_end=None,
          vm_early_token=None, vm_pmsg=False, vm_packed=False, preflight=False, virt_preflight=False):
    if virt_preflight and (not cp4a or not relay_token or preflight or runtime_abl_end is not None or
                           screen or signal_token or vm_early_token or
                           out.resolve() in (OUT.resolve(), (ROOT / "build/cp4a").resolve())):
        raise ValueError("guarded virt requires an isolated VM relay without phone inputs")
    if preflight and (runtime_abl_end is None or not cp4a or screen or signal_token or vm_early_token):
        raise ValueError("preflight requires a stopped CP4A runtime review")
    if vm_packed and (not screen or runtime_abl_end is None):
        raise ValueError("packed rows require a CP4A runtime screen fixture")
    signal = signal_token is not None
    relay = relay_token is not None
    if relay and (not cp4a or screen or signal or not re.fullmatch("[0-9a-f]{12}", relay_token)):
        raise ValueError("expected a separate CP4A relay and 12-digit hex token")
    if signal and (screen or not re.fullmatch("[0-9a-f]{12}", signal_token)):
        raise ValueError("expected a single VM fixture and a 12-digit hex token")
    limit = (64 if vm_lz4 else 1) << 20
    if vm_lz4 and vm_initrd_bytes is None:
        raise ValueError("missing VM fragment size")
    if (vm_review or vm_contiguous) and not vm_lz4:
        raise ValueError("combined image requires a diskless LZ4 VM fixture")
    if vm_initrd_bytes is not None and (not signal or type(vm_initrd_bytes) is not int or
                                        not 0 < vm_initrd_bytes <= limit):
        raise ValueError("invalid VM handoff size or mode")
    fixture = screen or signal
    early = vm_early_token is not None
    if vm_pmsg and not early:
        raise ValueError("pmsg requires the QEMU early log fixture")
    if early and (fixture or relay or not cp4a or not re.fullmatch("[0-9a-f]{12}", vm_early_token)
                  or out.resolve() in (OUT.resolve(), (ROOT / "build/cp4a").resolve())):
        raise ValueError("expected isolated CP4A QEMU early log build")
    stopped_relay = relay and runtime_abl_end is not None
    if runtime_abl_end is not None and (not cp4a or signal or
                                         out.resolve() in (OUT.resolve(), (ROOT / "build/cp4a").resolve())):
        raise ValueError("runtime ABL review requires a separate stopped CP4A build")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=core, text=True).strip() != dxe.BASECORE:
        raise ValueError("expected pinned Mu Basecore")
    if (fixture or relay) and out.resolve() == OUT.resolve():
        raise ValueError("keep VM fixture outside the packer input directory")
    out.mkdir(parents=True, exist_ok=True)
    (out / "stallion_ranges.inc").write_text(ram.header(cp4a=cp4a, runtime_abl_end=runtime_abl_end),
                                            encoding="ascii")
    inc = core / "MdePkg/Include"
    fdt = core / "MdePkg/Library/BaseFdtLib"
    dtc = fdt / "libfdt/libfdt"
    target = [os.environ.get("CLANG", "clang"), "--target=aarch64-none-elf"]
    flags = ["-std=c11", "-ffreestanding", "-fpie", "-fvisibility=hidden", "-fshort-wchar",
             "-ffunction-sections", "-fdata-sections", "-fno-stack-protector", "-mstrict-align",
             "-mgeneral-regs-only", "-Os", "-I", inc, "-I", inc / "AArch64", "-I", fdt,
             "-I", dtc, "-I", out, "-I", SRC, "-I", UEFI, "-I", UEFI / "StallionPkg", "-include", "Uefi.h",
             "-DMDEPKG_NDEBUG"]
    objects = ["start.o"]
    if virt_preflight:
        target.append("-DSTALLION_VIRT_PREFLIGHT")
    if preflight or virt_preflight:
        target.append("-DSTALLION_PREFLIGHT")
        # Limit loop-invariant hoisting to avoid register spills in this leaf.
        subprocess.run([*target, "-std=c11", "-Os", "-ffreestanding", "-fpie", "-ffixed-x18",
                        "-mgeneral-regs-only", "-mstrict-align", "-fno-stack-protector",
                        "-fno-strict-aliasing", "-fomit-frame-pointer", "-fno-jump-tables",
                        "-mllvm", "-disable-machine-licm", "-Wall", "-Wextra", "-Werror", "-I.",
                        "-c", SRC / "Preflight.c", "-o", "preflight.o"], cwd=out, check=True)
        nm = subprocess.check_output(["llvm-nm", "-S", "preflight.o"], cwd=out, text=True)
        size, = re.findall(r"^0+ ([0-9a-f]+) T preflight$", nm, re.M)
        check_leaf(subprocess.check_output(["llvm-objdump", "-d", "--no-show-raw-insn",
                                            "preflight.o"], cwd=out, text=True), int(size, 16))
        objects.append("preflight.o")
    if early:
        target.append(f'-DVM_EARLY_TOKEN="{vm_early_token}"')
        if vm_pmsg:
            target.append("-DVM_PMSG")
        subprocess.run([*target, "-c", ROOT / "tests/early_record.S", "-o", "early.o"], cwd=out, check=True)
        objects.append("early.o")
    if relay:
        target.extend(["-DSTALLION_RELAY", f'-DRELAY_TOKEN="{relay_token}"'])
    if stopped_relay:
        target.append("-DSTALLION_RELAY_STOP")
    if screen:
        target.append("-DSTALLION_ENTRY_SCREEN")
        if runtime_abl_end is not None:
            target.append("-DSTALLION_RUNTIME_SCREEN")
        if vm_packed:
            target.append("-DSTALLION_VM_PACKED")
    if signal:
        target.extend(["-DSTALLION_VM_SIGNAL", f'-DVM_TOKEN="{signal_token}"'])
        if cp4a:
            target.append("-DSTALLION_VM_CP4A")
    if vm_initrd_bytes is not None:
        target.append(f"-DVM_INITRD_BYTES={vm_initrd_bytes}")
    if vm_lz4:
        target.append("-DVM_LZ4")
    if vm_review or vm_contiguous:
        target.append("-DSTALLION_VM_CONTIGUOUS")
    if vm_review:
        target.append("-DSTALLION_VM_REVIEW")
    subprocess.run([*target, "-c", SRC / "Entry.S", "-o", objects[0]], cwd=out, check=True)
    sources = [SRC / "Entry.c", UEFI / "boot_fdt.c", UEFI / "StallionPkg/Review.c",
               fdt / "LibFdtWrapper.c", dtc / "fdt.c", dtc / "fdt_check.c", dtc / "fdt_ro.c"]
    if screen:
        sources.append(ROOT / "tests/entry_screen.c")
        objects.append("--wrap=inspect_tree")
    if signal:
        sources.append(ROOT / "tests/entry_signal.c")
    if signal or relay:
        sources.extend([SRC / "Handoff.c", dtc / "fdt_rw.c"])
    for source in sources:
        warnings = [] if core in source.parents else ["-Wall", "-Wextra", "-Werror"]
        obj = source.stem + ".o"
        subprocess.run([*target, *flags, *warnings, "-c", source, "-o", obj], cwd=out, check=True)
        objects.append(obj)
    subprocess.run([os.environ.get("LLD", "ld.lld"), "--gc-sections", "-T", SRC / "Entry.ld",
                    *objects, "-o", "entry.elf"], cwd=out, check=True)
    filename = "vm-signal.bin" if signal else ("vm-screen.bin" if screen else "entry.Image")
    if relay:
        filename = "relay-prefix.bin"
    if early:
        filename = "vm-early.bin"
    subprocess.run([os.environ.get("OBJCOPY", "llvm-objcopy"), "-O", "binary", "entry.elf",
                    filename], cwd=out, check=True)
    raw = (out / filename).read_bytes()
    if fixture or stopped_relay or early or preflight or virt_preflight:
        if raw[56:60] != b"QEMU":
            raise ValueError("missing QEMU-only marker")
        size, = struct.unpack_from("<Q", raw, 16)
    else:
        size = boot_layout.arm64(raw)["memory_bytes"]
    if size != (0x24c0000 if relay else len(raw)) or raw[-16384:] != bytes(16384):
        raise ValueError("invalid ARM64 image or stack")
    print(f"{filename} {len(raw)} bytes SHA-256 {hashlib.sha256(raw).hexdigest()}")


def exercise(image, parked, dt, base, el2, expected, *, pointer=None, extra=0, linux=False,
             layout=None, screen_ram=None, monitor=None):
    # The VM sees the raw image at two different placements. Set x0 before
    # executing its first instruction, exactly as a Linux loader would.
    machine = "virt,virtualization=on" if el2 else "virt"
    tree = 0x48000000
    ram_args = ["-m", "512M"]
    if screen_ram is not None:
        tree = 0x81000000
        machine += ",memory-backend=screenmem"
        ram_args = ["-m", "1152M", "-object",
                    f"memory-backend-file,id=screenmem,size=1152M,mem-path={screen_ram},share=on"]
    arg = tree if pointer is None else pointer
    cmd = ["qemu-system-aarch64", "-machine", machine, "-cpu", "cortex-a72", *ram_args,
           "-nodefaults", "-display", "none", "-monitor", "none", "-serial", "none",
           "-S", "-gdb", "stdio"]
    if linux:
        cmd.extend(["-kernel", image])
        if dt:
            cmd.extend(["-dtb", dt])
    else:
        cmd.extend(["-device", f"loader,file={image},addr={base:#x},cpu-num=0,force-raw=on",
                    "-device", f"loader,file={dt},addr={tree:#x},force-raw=on"])
    if monitor is not None:
        if linux or screen_ram is None or image.read_bytes()[56:60] != b"QEMU":
            raise ValueError("scanout needs a VM screen fixture")
        cmd.extend(monitor.arguments())
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
        watchdog = threading.Timer(15 if monitor else 6, vm.kill)
        watchdog.start()
        try:
            def ask(command):
                return xnu_virt.packet(vm, command)

            if not ask("?").startswith(("T05", "S05")):
                raise RuntimeError("QEMU failed to stop")
            if monitor is not None:
                monitor.before()
            if not linux:
                regs = bytearray.fromhex(ask("g"))
                struct.pack_into("<4Q", regs, 0, arg, extra, 0, 0)
                if ask("G" + regs.hex()) != "OK":
                    raise RuntimeError("could not set test registers")
            if ask(f"Z1,{base + parked:x},4") != "OK":
                raise RuntimeError("failed to initialize entry diagnostic")
            if monitor is not None and hasattr(monitor, "service"):
                monitor.service(ask)
            reason = ask("c")
            result = struct.unpack_from("<33QI", bytes.fromhex(ask("g")))
            if (not reason.startswith(("T05", "S05")) or result[32] != base + parked or
                    result[19:22] != (arg, 8 if el2 else 4, expected) or result[33] & 0x3c0 != 0x3c0):
                raise RuntimeError(f"unexpected stop at {result[32]:#x}, registers {result[19:22]}")
            if layout is None:
                # Board or entry rejection skips placement. QEMU's Linux loader
                # rewrites the RAM node, unlike the direct stock-tree tests.
                layout = (1 << 64) - 1 if expected in (1, 2, 0x100) else (0 if linux else 3)
            if result[22] != layout:
                raise RuntimeError(f"layout {result[22]:#x}, expected {layout:#x}")
            if expected != 0x100 and result[31] != base + image.stat().st_size:
                raise RuntimeError("stack did not return to the image boundary")
            if monitor is not None:
                monitor.after()
        finally:
            watchdog.cancel()
            vm.kill()
    print(f"EL{2 if el2 else 1} base={base:#x} x0={result[19]:#x} findings={expected:#x} layout={result[22]:#x}")


def placement_cases(image, parked, dt, *, cp4a=False):
    # Deliberately synthetic QEMU addresses. Include a remote bank to test
    # the ARM64 window limit without ever mapping or reading that bank.
    end = 0x40200000 + image.stat().st_size
    cases = [
        ("empty", None, None, 0),
        ("adjacent", (end,), (end + 4096,), 0),
        ("stack", (end - 1,), (end + 4096,), 8),
        ("tree", (0, 0x48000000), (0, 0x48001000), 8),
        ("gap", (0x60000000,), (0x60001000,), 8),
        ("cross-bank", (0x5ffff000,), (0x60000001,), 8),
        ("no-end", (0x45000000,), None, 4),
        ("no-start", None, (0x45001000,), 4),
        ("mixed", (0, 0x45000000), (0x45001000,), 4),
        ("wide", (0, 0, 1), (0, 0, 2), 4),
        ("reverse", (0x45001000,), (0x45000000,), 4),
        ("zero", (0x45000000,), (0x45000000,), 4),
        ("edge", (8, 0x3ffff000), (8, 0x40000000), 0),
        ("too-far", (8, 0x3ffff000), (8, 0x40000001), 16),
        ("memreserve", (0x45000000,), (0x45001000,), 8),
        ("before-abl", (0xf87ff000,), (0xf8800000,), 0),
        ("cross-abl", (0xf87ff000,), (0xf8800001,), 8),
        ("inside-abl", (0xf8bff000,), (0xf8c00000,), 8),
        ("after-abl", (0xf8c00000,), (0xf8c01000,), 0),
        ("nested-gcf", (0xa0200000,), (0xa0201000,), 8),
        ("merged-gcf", (0xbffff000,), (0xc0000000,), 8),
        ("fixed", None, None, 1),
        ("scanout", None, None, 2),
    ]
    if cp4a:
        _, (start, end_pt) = ram.cp4a_secure()
        old_end = ram.bootloader.EXCLUSIONS[2][1]
        cases.extend([
            ("before-sec-pt", (start - 4096,), (start,), 0),
            ("cross-sec-pt", (start - 4096,), (start + 1,), 8),
            ("beyond-gcf", (old_end,), (old_end + 4096,), 8),
            ("last-sec-pt-byte", (end_pt - 1,), (end_pt,), 8),
            ("after-sec-pt", (end_pt,), (end_pt + 4096,), 0),
        ])
    for name, start, stop, expected in cases:
        def prop(key, values):
            if values is None:
                return ""
            cells = " ".join(hex(v) for v in values)
            return f"linux,initrd-{key} = <{cells}>;"

        rsv = "/memreserve/ 0x45000fff 0x1000;" if name == "memreserve" else ""
        fixed = 'pool@40200000 { reg = <0 0x40200000 4096>; no-map; };' if name == "fixed" else ""
        fb = """
            framebuffer@48000000 {
                compatible = "simple-framebuffer"; reg = <0 0x48000000 0x1000>;
                width = <1>; height = <1>; stride = <4>; format = "x8r8g8b8";
            };
        """ if name == "scanout" else ""
        source = f"""/dts-v1/;
        {rsv}
        / {{
            model = "ZUMA PRO STALLION MP on ZUMA PRO";
            compatible = "google,ZUMA PRO STALLION";
            #address-cells = <2>; #size-cells = <1>;
            memory@40000000 {{
                device_type = "memory"; reg = <0 0x40000000 0x20000000
                                                0 0x80000000 0x80000000 8 0 0x50000000>;
            }};
            reserved-memory {{ #address-cells = <2>; #size-cells = <1>; ranges; {fixed} }};
            chosen {{ #address-cells = <2>; #size-cells = <1>;
                {prop("start", start)} {prop("end", stop)} {fb}
            }};
        }};"""
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dt],
                       input=source.encode(), check=True)
        print(f"Synthetic placement: {name}")
        for el2 in (False, True):
            exercise(image, parked, dt, 0x40200000, el2, 0xfc, layout=expected)
    return 2 * len(cases)


def route_cases(dt):
    dsi = "/drmdsim@19440000"
    decon = "/drmdecon@19470000"
    fb = "/chosen/framebuffer@82000000"
    mmu = "/sysmmu@19840000"
    on = "/pinctrl@10840000/disp-te-pri-on"
    phy = "/dphy_m4s4_dsim0@19460000"
    port = dsi + "/ports/port@0"
    src = port + "/endpoint"
    dst = "/gs-drm-connector/port/endpoint"

    def handle(node):
        return subprocess.check_output(["fdtget", "-t", "x", dt, node, "phandle"], text=True).strip()

    return [
        ("wrong DSI host", "i", dsi, "dsim,id", "1"),
        ("disabled DSI", "s", dsi, "status", "disabled"),
        ("inactive PHY", "s", phy, "status", "disabled"),
        ("wrong PHY index", "x", dsi, "phys", handle(phy), "1"),
        ("short PHY reference", "x", dsi, "phys", handle(phy)),
        ("disabled port", "s", port, "status", "disabled"),
        ("wrong connector target", "x", src, "remote-endpoint", handle(src)),
        ("missing return link", "x", dst, "remote-endpoint", "0"),
        ("ambiguous endpoint", "x", "/chosen", "linux,phandle", handle(dst)),
        ("extra target", "x", dst, "remote-endpoint", handle(src), handle(src)),
        ("wrong TE source", "i", dsi, "te_from", "1"),
        ("reversed TE states", "s", dsi, "pinctrl-names", "hw_te_off", "hw_te_on"),
        ("aliased TE states", "x", dsi, "pinctrl-1", handle(on)),
        ("disabled TE state", "s", on, "status", "disabled"),
        ("short TE reference", "x", dsi, "te-gpio", "0"),
        ("wrong TE bank", "x", dsi, "te-gpio", handle(phy), "0", "0"),
        ("inactive SysMMU", "s", mmu, "status", "disabled"),
        ("wrong IOMMU specifier", "i", mmu, "#iommu-cells", "1"),
        ("duplicate SysMMU", "x", decon, "iommus", handle(mmu), handle(mmu)),
        ("incomplete SysMMU list", "x", decon, "iommus", handle(mmu)),
        ("wrong DMA group", "x", decon, "samsung,iommu-group", handle(mmu)),
        ("DMA framebuffer", "x", fb, "iommus", handle(mmu)),
        ("unresolved DMA translation", "x", "/chosen", "dma-ranges", "0", "0", "0"),
        ("framebuffer IOVA", "x", fb, "iommu-addresses", handle(decon), "0", "82000000", "b00000"),
        ("owner IOVA", "x", "/reserved-memory/display@82000000", "iommu-addresses",
         handle(decon), "0", "82000000", "b00000"),
    ]


def display_cases(image, parked, dt, source, *, cp4a=False):
    # Synthetic descriptions in a temporary tree. The candidate addresses
    # are outside QEMU's 512 MiB of RAM. Any pixel access would be a bug.
    dt.write_bytes(source)
    fb = "/chosen/framebuffer@82000000"
    owner = "/reserved-memory/display@82000000"
    decon = "/drmdecon@19470000"
    panel = "/gs-drm-connector/panel@0"
    handle = "fe0001"

    def put(kind, *args):
        subprocess.run(["fdtput", "-t", kind, dt, *args], check=True)

    completed = 0
    def run(name, expected):
        nonlocal completed
        print(f"Synthetic display: {name}")
        for el2 in (False, True):
            exercise(image, parked, dt, 0x40200000, el2, expected)
            completed += 1

    subprocess.run(["fdtput", "-c", dt, fb], check=True)
    put("s", fb, "compatible", "simple-framebuffer")
    put("s", fb, "format", "x8r8g8b8")
    for field, value in (("width", 1080), ("height", 2424), ("stride", 1088 * 4)):
        put("i", fb, field, str(value))
    put("x", fb, "reg", "0", "82000000", "b00000")
    # 0x60 still reports the incomplete RAM and bootloader exclusions.
    run("missing display target", 0xe0)
    def phandle(node):
        return subprocess.check_output(["fdtget", "-t", "x", dt, node, "phandle"], text=True).strip()

    controller, screen = phandle(decon), phandle(panel)
    put("x", fb, "display", controller)
    run("display without optional panel link", 0x60)
    put("x", fb, "panel", screen)
    run("direct padded stride", 0x60)
    direct = dt.read_bytes()
    if cp4a:
        _, (start, end) = ram.cp4a_secure()
        for name, base, expected in (("before PT", start - 0xb00000, 0x60),
                                     ("beyond GCF PT", ram.bootloader.EXCLUSIONS[2][1], 0xe0),
                                     ("last PT page", end - 4096, 0xe0),
                                     ("after PT", end, 0x60)):
            put("x", fb, "reg", "0", f"{base:x}", "b00000")
            run(name, expected)
    put("x", fb, "reg", "0", "f7d00000", "b00000")
    run("ends at firmware exclusion", 0x60)
    put("x", fb, "reg", "0", "f7d01000", "b00000")
    run("overlaps firmware exclusion by one page", 0xe0)
    put("x", fb, "reg", "0", "82000001", "b00000")
    run("unaligned pixels", 0xe0)
    dt.write_bytes(direct)
    subprocess.run(["fdtput", "-r", dt, "/reserved-memory/aoc@94000000"], check=True)
    put("x", fb, "reg", "0", "94000000", "b00000")
    run("omitted fixed exclusion", 0xe0)

    dt.write_bytes(direct)
    subprocess.run(["fdtput", "-c", dt, owner], check=True)
    put("x", owner, "reg", "0", "82000000", "b00000")
    put("x", owner, "phandle", handle)
    put("x", fb, "memory-region", handle)
    run("dedicated reservation", 0x60)
    put("x", decon, "memory-region", handle)
    run("matching DECON", 0x60)
    linked = dt.read_bytes()
    other = subprocess.check_output(["fdtget", "-t", "x", dt, "/dss", "memory-region"],
                                    text=True).split()[0]
    changes = [
        ("display points at panel", "x", fb, "display", screen),
        ("null display", "x", fb, "display", "0"),
        ("unresolved display", "x", fb, "display", "fe0002"),
        ("multiple display targets", "x", fb, "display", controller, screen),
        ("panel points at controller", "x", fb, "panel", controller),
        ("multiple panel targets", "x", fb, "panel", screen, screen),
        ("duplicate controller handle", "x", fb, "phandle", controller),
        ("conflicting legacy panel handle", "x", panel, "linux,phandle", "fe0003"),
        ("disabled connector", "s", "/gs-drm-connector", "status", "disabled"),
        ("different DECON target", "x", decon, "memory-region", other),
        ("multiple DECON targets", "x", decon, "memory-region", handle, handle),
        ("additional consumer", "x", "/dss", "memory-region", other, handle),
        ("wrong controller", "i", decon, "decon,id", "1"),
        ("inactive controller", "s", decon, "status", "disabled"),
        ("inactive panel", "s", panel, "status", "disabled"),
        ("wrong panel", "s", panel, "compatible", "other,panel"),
    ]
    if cp4a:
        changes.extend(route_cases(dt))
    for name, *change in changes:
        dt.write_bytes(linked)
        put(*change)
        run(name, 0xe0)
    return completed


def test(inputs, library, stock, *, out=OUT, cp4a_index=None):
    cp4a = cp4a_index is not None
    if cp4a:
        tree = inventory.Tree.standalone(library, (stock / f"mp-{cp4a_index}.dtb").read_bytes())
    else:
        prefix, ident, sha = inventory.TARGETS["stallion"]
        base = inventory.checked(inputs / (prefix + "-zumapro-a1-ipop.dtb"), inventory.BASE)
        table = inventory.checked(inputs / (prefix + "-dtbo.img"), sha)
        tree = inventory.Tree(library, base, inventory.select_overlay(table, ident))
    syms = subprocess.check_output(["llvm-nm", out / "entry.elf"], text=True).splitlines()
    parked, = [int(s.split()[0], 16) for s in syms if s.endswith(" T parked")]
    with tempfile.TemporaryDirectory(dir=out) as folder:
        dt = Path(folder) / "input.dtb"
        image = out / "entry.Image"
        dt.write_bytes(bytes(tree.buf))
        for el2 in (False, True):
            exercise(image, parked, None, 0x40200000, el2, 2, linux=True)
            for address in (0x40200000, 0x50000000):
                exercise(image, parked, dt, address, el2, 0xe0)
        for pointer in (0, 0x48000001, 0x40200000):
            exercise(image, parked, dt, 0x40200000, False, 0x100, pointer=pointer)
        exercise(image, parked, dt, 0x40200000, False, 0x100, extra=1)
        dt.write_bytes(bytes(tree.buf).replace(b"ZUMA PRO STALLION", b"ZUMA PRO XXXXXXXX"))
        exercise(image, parked, dt, 0x40200000, False, 2)
        dt.write_bytes(bytes(64))
        exercise(image, parked, dt, 0x40200000, False, 0x100)
        placements = placement_cases(image, parked, dt, cp4a=cp4a)
        displays = display_cases(image, parked, dt, bytes(tree.buf), cp4a=cp4a)
        # Change one property at a time in a temporary copy. The diagnostic
        # must report BAD_UART without touching the described controller.
        uart = "/uart@10870000"
        mutations = [
            ("-t", "s", dt, uart, "status", "disabled"),
            ("-t", "s", dt, "/aliases", "uart0", "/serial@155D0000"),
            ("-t", "i", dt, uart, "samsung,dbg-uart-baud", "9600"),
            ("-d", dt, uart, "samsung,dbg-uart-ch"),
        ]
        for change in mutations:
            dt.write_bytes(bytes(tree.buf))
            subprocess.run(["fdtput", *change], check=True)
            for el2 in (False, True):
                exercise(image, parked, dt, 0x40200000, el2, 0xe4)
        hashes = []
        if stock:
            for i in range(4):
                dt.write_bytes((stock / f"mp-{i}.dtb").read_bytes())
                hashes.append(hashlib.sha256(dt.read_bytes()).hexdigest())
                exercise(image, parked, dt, 0x40200000, False, 0xe0)
                exercise(image, parked, dt, 0x50000000, True, 0xe0)
                for el2 in (False, True):
                    exercise(image, parked, dt, 0x40200000, el2, 0xe0, linux=True)
    result = dict(sha256=hashlib.sha256(image.read_bytes()).hexdigest(), parked=parked,
                  qemu_cases=12 + placements + displays + 2 * len(mutations) + 4 * len(hashes),
                  display_cases=displays,
                  placement_cases=placements, uart_cases=2 * len(mutations),
                  stock_inputs=hashes)
    (out / "entry.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--edk2", type=Path, required=True)
    cli.add_argument("--inputs", type=Path, required=True)
    cli.add_argument("--libfdt", default="libfdt.so.1")
    cli.add_argument("--stock", type=Path, help="also test four local merged Android 17 trees")
    args = cli.parse_args()
    build(args.edk2.resolve())
    test(args.inputs, args.libfdt, args.stock)
