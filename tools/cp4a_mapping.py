"""Compare CP4A startup translations and Linux argument construction with Android evidence."""
import re
import struct

from . import bootloader, cp4a, cp4a_placement as placement, handoff_tree, inventory, ram

PAGE = 4096
U64 = 1 << 64
TOP = U64 - (1 << 48)


def maps(data, start):
    """Require unambiguous virtual ranges and no alias of the normal RAM bank."""
    rows = []
    for i in range(6):
        pos = start + i * 40
        if start < 0 or start % 8 or pos + 40 > len(data):
            raise ValueError("invalid initial mapping table")
        pa, va, length, flags, _ = struct.unpack_from("<5Q", data, pos)
        if i == 5:
            if any(data[pos:pos+40]):
                raise ValueError("unterminated initial mappings")
            return rows
        if (not length or (pa | va | length) % PAGE or pa + length > 1 << 48 or
                va < TOP or va + length > U64 or flags != (0, 4, 2, 2, 2)[i]):
            raise ValueError("unexpected initial mapping")
        # Peripheral PA windows overlap some SRAM aliases. They are outside
        # normal RAM and never used to resolve any of the addresses here.
        for j, (p, v, size) in enumerate(rows):
            if ((j == 0 and placement.overlap((p, p + size), (pa, pa + length))) or
                    placement.overlap((v, v + size), (va, va + length))):
                raise ValueError("ambiguous initial mapping")
        rows.append((pa, va, length))


def normal_offset(row, virtual, length):
    """Return an offset in the initial RAM record. Never use a pointer truncation."""
    _, va, span = row
    if not 0 < length <= span or not va <= virtual <= va + span - length:
        raise ValueError("surface crosses initial RAM boundary")
    return virtual - va


def check_layout(layout, kernel, fdt, extent, limit, surface, exclusions):
    if (layout.image != (kernel, kernel + extent) or fdt != layout.tree_window[0] or
            fdt % PAGE or kernel % placement.BLOCK or not 0 < extent <= limit or
            layout.tree_window[1] - fdt != (layout.tree_size + PAGE - 1) // PAGE * PAGE):
        raise ValueError("stock header or placement differs")
    if surface[0] >= surface[1] or any(placement.overlap(surface, span) for span in
                                      [layout.image, layout.tree_window, layout.initrd, *exclusions]):
        raise ValueError("display collides with another input")
    return dict(stock_image_start_matches_resources=True, stock_fdt_at_window_start=True,
                window_candidates_from_size_alone=len(layout.offsets),
                stock_entry_observed=False, original_x0_observed=False, custom_placement_verified=False)


def android_kvm(privileged):
    """Check registration without opening KVM or returning command-line data."""
    dev = privileged("cat /sys/class/misc/kvm/dev")
    misc = privileged("grep -E '^[ ]*[0-9]+ kvm$' /proc/misc")
    mode = privileged("grep -Eo '(^| )kvm-arm[.]mode=[^ ]+' /proc/cmdline")
    match = re.fullmatch(r"10:([0-9]{1,5})", dev)
    if (not match or misc.strip() != match[1] + " kvm" or mode.strip() != "kvm-arm.mode=protected" or
            privileged("readlink -f /sys/class/misc/kvm") != "/sys/devices/virtual/misc/kvm" or
            privileged("test -c /dev/kvm && echo present") != "present"):
        raise ValueError("inconsistent Android KVM metadata")
    return dict(kvm_registered=True, protected_mode_requested=True, actual_entry_el_verified=False)


def compare(abl, decode, surface, clear, tree, tree_size, rows, kernel_file, *, memblock=None):
    """No firmware execution. Cross-check specific operands in the SHA-pinned ABL."""
    op, imm, wide, mem = decode

    def literal(pc):
        return struct.unpack_from("<Q", abl, imm(pc, "ldr"))[0]

    table = imm(0x10cc, "adrp") + imm(0x10d0, "add")
    if (imm(0x11f8, "add") != 40 or mem(0x10d4, "ldp") != 0 or
            mem(0x10d8, "ldp") != 16 or imm(0x10dc, "tbz", 1) != 3 or
            imm(0x10f8, "tbz", 1) != 1 or imm(0x1104, "tbz", 1) != 2 or
            imm(0x1184, "eor") & (U64 - 1) != TOP or
            op(0x11d0, "orr").op_str != "x9, x9, x24" or
            op(0x12f8, "msr").op_str != "ttbr1_el1, x21"):
        raise ValueError("changed LK startup mapping loop")
    normal = maps(abl, table)[0]
    pa, va, span = normal
    if (pa, span) != (ram.BANKS[0], ram.BANK_BYTES) or va != TOP + pa:
        raise ValueError("unexpected initial RAM map")
    offset = normal_offset(normal, surface, clear)
    projected = pa + offset
    # The last section boundary is exactly the first pixel. The remainder
    # of this record selects the default normal-memory descriptor again.
    cuts = [literal(pc) for pc in (0x1114, 0x1124, 0x1134, 0x1144)]
    attr, mair = literal(0x1150), literal(0x12e0)
    if (not va < cuts[0] < cuts[1] < cuts[2] < cuts[3] == surface or
            literal(0x1154) != surface or literal(0x1110) != attr or attr != 0x60000000000708 or
            (mair >> (8 * ((attr >> 2) & 7))) & 255 != 255 or
            any((literal(pc) >> 16 & 63, literal(pc) >> 30 & 3) != (16, 2)
                for pc in (0x12e8, 0x1324))):
        raise ValueError("unexpected initial surface attributes")
    # This maintenance span is distinct from the pixel flush. Its exclusive
    # end is the surface base, so it cannot establish a final screen refresh.
    clean_start = wide(0xee3d4, 0xee3dc)
    if (clean_start + imm(0xee3e0, "mov") != surface or
            imm(0xee3e4, "bl") != 0x1750c or op(0x17514, "dc").op_str.split(",")[0] != "civac"):
        raise ValueError("unexpected handoff cache range")

    # The source of the compressed kernel is distinct from the destination.
    # Only the pinned nonempty Image with zero text_offset follows this path.
    raw = inventory.checked(kernel_file, cp4a.GKI)
    sections = placement.image_layout(raw)
    text_offset, size = struct.unpack_from("<QQ", raw, 8)
    limit = wide(0xf0804, 0xf0808) - 1
    kernel = imm(0xf0750, "mov") & 0xffffffff
    fdt = imm(0xf0484, "mov") & 0xffffffff
    if (text_offset or size != sections[1] or limit != imm(0xf08b0, "mov") or
            imm(0xf0754, "bl") != 0xeb75c or imm(0xef194, "bl") != 0xeb75c or
            imm(0xef190, "mov") & 0xffffffff != fdt or
            mem(0xf07ec, "ldr") != 56 or wide(0xf07f0, 0xf07f4) != int.from_bytes(raw[56:60], "little") or
            mem(0xf0800, "ldr") != 16 or mem(0xf0874, "ldr") != 8 or
            imm(0xf087c, "cbz") != 0xf090c or
            imm(0xf090c, "adrp") + mem(0xf0918, "str") != imm(0xf0478, "adrp") + mem(0xf047c, "ldr") or
            imm(0xf0480, "bl") != 0xeb800 or imm(0xf0488, "bl") != 0xee388):
        raise ValueError("unexpected kernel or DTB argument construction")

    # The startup EL selects the direct or HVC vector path. Do not infer
    # which one actually ran from the final Android state.
    if (op(0x1000, "mrs").op_str != "x28, currentel" or
            op(0x173f8, "msr").op_str != "vbar_el2, x0" or
            imm(0x1088, "adrp") + mem(0x108c, "str") != imm(0x18008, "adrp") + mem(0x18014, "ldr") or
            imm(0x18024, "cmp") != 7 or op(0x18028, "cset").op_str != "w0, hi" or
            imm(0xee3f8, "adr") != 0xee338 or imm(0xee33c, "bl") != 0x17ff8 or
            op(0xee39c, "mov").op_str != "x19, x1" or op(0xee3a0, "mov").op_str != "x20, x0" or
            op(0xee404, "mov").op_str != "x0, x19" or op(0xee408, "mov").op_str != "x1, x20" or
            not op(0xee344, "ldp").op_str.startswith("x0, x7, [sp]") or
            imm(0xee34c, "mov") != -6 or op(0xee354, "msr").op_str != "sctlr_el1, x2" or
            imm(0xee368, "msr") != 15 or
            any(op(0xee368 + 4*i, "mov").op_str != f"x{i}, xzr" for i in (1, 2, 3)) or
            imm(0xee378, "cbnz") != 0xee380 or op(0xee37c, "br").op_str != "x7" or
            imm(0xee380, "bl") != 0x17498 or imm(0x17498, "hvc") != 0 or
            imm(imm(0x173f4, "adr") + 0x400, "b") != 0x174a0 or
            op(0x174a4, "blr").op_str != "x7"):
        raise ValueError("unexpected Linux entry path")

    _, end = handoff_tree.interval(tree.prop(f"/reserved-memory/abl@{bootloader.ABL[0]:x}", "reg"))
    exclusions = placement.excluded_ranges(tree, end)
    initrd = [tree.prop("/chosen", "linux,initrd-" + key) for key in ("start", "end")]
    record = dict(initrd=[struct.unpack(">Q", v)[0] for v in initrd], resources=rows)
    layout = placement.resources(record, tree_size, sections, exclusions)
    result = check_layout(layout, kernel, fdt, size, limit, (projected, projected + clear), exclusions)
    if memblock is not None:
        from . import cp4a_memory_sources as sources
        memory, reserved = memblock
        if layout.tree_window[0] + sources.fdt_offset(layout, memory, reserved) != fdt:
            raise ValueError("retained FDT placement differs from stock path")
        placement.check_extension(layout, rows, exclusions)
        result["exact_fdt_matches_stock_path"] = True
        result["linux_coverage"] = sources.compare(layout, memory, reserved,
                                                   initial_surface=(projected, projected + clear))
    return dict(result, initial_normal_ram_mapping=True, initial_writeback=True,
                initial_translation_matches_dpp_word=projected == surface & 0xffffffff,
                final_abl_clean_includes_pixels=False, direct_and_hvc_paths=True,
                actual_entry_el_verified=False, handoff_translation_verified=False,
                usable_ranges=[], physical_boot_ready=False)
