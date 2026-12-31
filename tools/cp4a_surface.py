"""Offline CP4A display analysis. Never export a pointer or generate a boot descriptor."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import struct
import zipfile

from . import boot_layout, cp4a, cp4a_handover, cp4a_panel, cp4a_recovery, cp4a_runtime
from . import cp4a_trigger, display_module, firmware, handoff_tree, inventory, uefi

ABL_SHA = "d3746cc6029fb69c84a20d15acf9f8bd4f0886ce62b5e61f90067c8afd6fc894"


def surface_size(width, height, step, clear_bytes):
    if ((width, height, step) != (1080, 2424, 4) or
            not width * height * step <= clear_bytes <= 32 << 20 or clear_bytes % 64):
        raise ValueError("unexpected graphics extent")
    return width * step, width * height * step


def conflict(resources, word, length):
    """Test a counterfactual identity mapping for overlap, never infer a CPU address."""
    if not 0 < word < word + length <= 1 << 32:
        raise ValueError("invalid low-word extent")
    hits = []
    for kind, lo, hi in resources:
        if type(lo) is not int or type(hi) is not int or not 0 <= lo < hi <= 1 << 64:
            raise ValueError("malformed resource")
        if lo < word + length and word < hi:
            hits.append(kind == "System RAM" and lo <= word and word + length <= hi)
    if hits != [True]:
        raise ValueError("changed resource classification needs review")
    return True


def drm_order(table, code):
    # The build's first entry (C8) also uses code zero. Match only full
    # 32-bit, single-plane, eight-bit component unpadded formats.
    if len(table) != 23 * 32:
        raise ValueError("unexpected DPU format table")
    rows = [(fourcc, dma) for fourcc, dma, dpp, bits, pad, channel, planes in
            struct.iter_unpack("<8x4sII4B8x", table)
            if (dpp, bits, pad, channel, planes) == (0, 32, 0, 8, 1)]
    if rows != [(b"AR24", 3), (b"AB24", 2), (b"RA24", 1), (b"BA24", 0)]:
        raise ValueError("unrecognized DRM component mapping")
    match, = [name for name, value in rows if value == code]
    return match.decode("ascii")


def driver_review(code):
    from elftools.elf.elffile import ELFFile

    name = "vendor_kernel_boot.img"
    vendor = inventory.checked(cp4a_recovery.OUT / name, cp4a_recovery.IMAGES[name])
    files = display_module.platform_files(vendor, boot_layout.inspect(name, vendor))
    elf = ELFFile(io.BytesIO(files[display_module.DRM]))
    cp4a_handover.driver(elf)
    symbol, = elf.get_section_by_name(".symtab").get_symbol_by_name("dpu_formats_list") or ()
    ro = elf.get_section_index(".rodata")
    start, size = symbol["st_value"], symbol["st_size"]
    data = elf.get_section(ro).data()
    if (symbol["st_info"]["type"] != "STT_OBJECT" or symbol["st_shndx"] != ro or
            start % 8 or start + size > len(data)):
        raise ValueError("unexpected DPU symbol")
    return drm_order(data[start:start + size], code), cp4a_trigger.driver_path(elf)


def decoder_for(abl):
    """Decode instructions by file offset in the exact reviewed component only."""
    if hashlib.sha256(abl).hexdigest() != ABL_SHA:
        raise ValueError("unreviewed ABL")
    import capstone

    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    decoder.detail = True

    def op(pos, name):
        inst, = decoder.disasm(abl[pos:pos + 4], pos)
        if inst.mnemonic != name:
            raise ValueError("unexpected ABL instruction")
        return inst

    def imm(pos, name, index=-1):
        operand = op(pos, name).operands[index]
        if operand.type != capstone.arm64.ARM64_OP_IMM:
            raise ValueError("expected immediate")
        return operand.imm

    def wide(pos, patch):
        lo, hi = op(pos, "mov"), op(patch, "movk")
        if lo.operands[0].reg != hi.operands[0].reg:
            raise ValueError("split constant")
        shift = hi.operands[1].shift.value
        return (imm(pos, "mov") & ~(65535 << shift)) | (imm(patch, "movk") << shift)

    def mem(pos, name):
        values = [v.mem.disp for v in op(pos, name).operands if v.type == capstone.arm64.ARM64_OP_MEM]
        offset, = values
        return offset

    return op, imm, wide, mem


def graphics(abl, resources, tree, tree_size, *, memblock=None):
    from . import cp4a_mapping
    decode = decoder_for(abl)
    op, imm, wide, mem = decode

    # Primary graphics buffer, pre-display clear and cache clean. A non-null
    # supplied surface skips the allocator for pixel storage.
    pointer = wide(0x8cc0, 0x8cc4)
    clear = wide(0x8aa4, 0x8ab0)
    if (pointer >> 48 != 65535 or pointer != wide(0x8aa0, 0x8aa8) or
            pointer != wide(0x8ac0, 0x8ac8) or clear != wide(0x8ac4, 0x8acc) or
            imm(0x8ad0, "bl") != 0x174ec or op(0x174f4, "dc").op_str.split(",")[0] != "cvac" or
            op(0x17504, "dsb").op_str != "sy" or imm(0x93f8, "bl") != 0x8bc8 or
            imm(0x9404, "bl") != 0x10349c or imm(0x102cf4, "cbnz") != 0x102d08):
        raise ValueError("unexpected surface or cache path")

    # LCD width and height feed the descriptor. Follow the pixel stride
    # through the graphics format dispatch to the 32-bit fill loop.
    fmt = imm(0x8c48, "mov")
    formats = imm(0x1034f0, "adr")
    if fmt != 7 or struct.unpack_from("<I", abl, formats + (fmt - 2) * 4)[0] != 5:
        raise ValueError("unexpected surface dispatch")
    target = imm(0x102c04, "adr") + 4 * abl[imm(0x102c00, "adr") + 4]
    if (target != 0x102c14 or imm(0x102c20, "adr") != 0x1030a0 or
            [imm(i, "bl") for i in (0x8c68, 0x8c74)] != [0x81a48, 0x81ae8] or
            mem(0x8c6c, "str") != mem(0x8c8c, "ldr") or
            mem(0x8c94, "stp") != mem(0x103500, "ldr") or
            mem(0x8ccc, "str") != mem(0x1034f4, "ldr") or
            op(0x1030f4, "str").op_str != "w5, [x10], #4"):
        raise ValueError("unexpected surface layout")
    width, height, _ = uefi.display_profile()
    pitch, length = surface_size(width, height, imm(0x102c2c, "mov"), clear)

    # Named color inputs on the ABL full-screen test path. Verify they
    # reach the selected fill slot separately from Linux's DMA enum.
    colors = imm(0x10ee24, "adr")
    for ref, name, value in ((0x10ec24, b"red", 0xff0000), (0x10ec88, b"green", 0x008000),
                             (0x10ecc4, b"blue", 0x0000ff)):
        label = imm(ref, "adrp") + imm(ref + 4, "add")
        index = imm(imm(ref + 16, "cbz"), "mov")
        if (not abl.startswith(name + b"\0", label) or
                struct.unpack_from("<I", abl, colors + index * 16 + 8)[0] != value):
            raise ValueError("unexpected named color")
    if (imm(0x10ee30, "bl") != 0x10d274 or imm(0x10d2b4, "adr") != 0x10d328 or
            imm(0x10d34c, "bl") != 0x52824 or imm(0x5288c, "b") != 0x1029f8 or
            mem(0x102a40, "ldr") != mem(0x102c3c, "stp")):
        raise ValueError("unexpected fill path")

    # DPP0 probe consumes the same pointer via a separate table. Its
    # configuration carries a 32-bit field, which is not proof of identity DMA.
    table = imm(0x81c70, "adrp") + mem(0x81c7c, "ldr")
    selector = imm(0x822b8, "mov")
    if (struct.unpack_from("<Q", abl, table)[0] != pointer or imm(0x81c80, "bl") != 0x820dc or
            selector != 3 or imm(0x82310, "bl") != 0x83fe4 or
            mem(0x822f4, "stp") != mem(0x842a8, "ldr") or
            mem(0x841cc, "ldr") != mem(0x822f4, "stp") + 4 or
            op(0x841cc, "ldr").operands[0].reg != op(0x841d4, "str").operands[0].reg):
        raise ValueError("unexpected DPP source")
    arm = imm(0x842c4, "adr") + 4 * abl[imm(0x842b8, "adr") + selector]
    if (arm != 0x84404 or op(arm, "mov").op_str != "w10, wzr" or
            imm(arm + 16, "b") != 0x84510 or imm(0x8451c, "and") != 0xffffc0ff or
            op(0x84520, "orr").operands[2].shift.value != 8):
        raise ValueError("unexpected DPP format path")

    # Follow the installed flush callback to the primary update and timeout path.
    if (imm(0x10d350, "bl") != 0x52928 or imm(0x52974, "b") != 0x102b08 or
            imm(0x102b30, "bl") != 0x174ec or mem(0x102b34, "ldr") != mem(0x10350c, "str") or
            imm(0x8c50, "adr") != 0x8d04 or mem(0x8c60, "str") != mem(0x103508, "ldr") or
            imm(0x8d38, "b") != 0x819a8 or imm(0x819e0, "bl") != 0x7fbec or
            imm(0x7fc48, "bl") != 0x82da0 or imm(0x7fc5c, "bl") != 0x83178 or
            not abl.startswith(b"decon_show_buffer_update\0", imm(0x7fc80, "adrp") + imm(0x7fc84, "add"))):
        raise ValueError("unexpected update path")
    startup = cp4a_mapping.compare(abl, decode, pointer, clear, tree, tree_size, resources,
                                   cp4a_recovery.OUT.parent / "gki.Image", memblock=memblock)
    order, trigger = driver_review(0)
    trigger.update(cp4a_trigger.abl_path(abl, decode))
    return dict(cpu_pitch_bytes=pitch, visible_bytes=length, initialization_bytes=clear, startup=startup,
                trigger=trigger,
                preassigned_cpu_surface=True, named_fill_input="0x00RRGGBB",
                initial_cache_clean=True, flush_cache_clean=True, explicit_update_path=True,
                primary_pointer_matches_dpp_table=True, linux_32bit_fourcc_for_dma_code=order,
                identity_hypothesis_overlaps_system_ram=conflict(resources, pointer & 0xffffffff, length),
                cpu_physical_mapping_verified=False, hardware_color_order_verified=False,
                handoff_ownership_verified=False, refresh_verified=False, physical_boot_ready=False)


def factory_abl(path, library):
    with path.open("rb") as stream:
        if firmware.digest(stream) != cp4a.FACTORY:
            raise ValueError("wrong CP4A factory ZIP")
        stream.seek(0)
        with zipfile.ZipFile(stream) as outer:
            abl, _ = cp4a.factory_components(outer, library)
    return abl


def review(path, capture, library):
    evidence = json.loads((capture / "runtime.json").read_text())
    dt = capture / "handoff.dtb"
    if dt.stat().st_size > handoff_tree.MAX_DTB:
        raise ValueError("oversized capture")
    tree = inventory.Tree.standalone(library, inventory.checked(dt, evidence["dt_sha256"]))
    cp4a_runtime.compare(tree, evidence)
    cp4a_handover.ownership(tree)
    if cp4a_panel.sources(tree) != cp4a_panel.factory(library):
        raise ValueError("different DPP profile")
    return graphics(factory_abl(path, library), evidence["resources"], tree, dt.stat().st_size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--factory", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    print(json.dumps(review(args.factory, args.capture, args.libfdt), indent=2))
