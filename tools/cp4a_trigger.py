"""Static evidence for the CP4A command panel. No register or physical memory access."""
import re
import struct

from . import display_evidence


def log_check(raw):
    """Only called after panel.pipeline has validated the complete ABL route."""
    failures = (b"wait_for_update_timeout", b"timeout of updating decon registers",
                b"failed to change running status of DECON", b"failed to get framebuffer",
                b"display_drv_init() failed", b"INFOdisplay OFF")
    if any(tag in raw for tag in failures):
        raise ValueError("display failure or off event in ABL console")
    end = re.findall(rb"(?m)^\[ *[0-9]+\.[0-9]+\] \[I\] \[UFS\] shutdown complete\r?\n", raw)
    if (len(end) != 1 or raw.count(b"[UFS] shutdown") != 1 or
            not 0 <= raw.find(b"decon0 registered successfully") < raw.find(end[0])):
        raise ValueError("missing or ambiguous late boot evidence")
    return dict(late_storage_shutdown_reported=True, display_error_seen=False,
                display_shutdown_verified=False, final_frame_observed=False)


def command_path(profiles, open_bits, close_bits):
    # ABL uses a different command-mode enum from Linux. Require the
    # command/hardware pair in the preset selected by the primary path.
    if (profiles != [(0, 1), (0, 1), (2, 0)] or open_bits != (1, 0) or close_bits != (0, 1)):
        raise ValueError("inconsistent command trigger selection")
    return dict(command_preset=True, update_request_before_trigger=True,
                mask_after_completion=True, mask_after_timeout=True,
                trigger_at_kernel_entry_verified=False, panel_power_at_entry_verified=False)


def abl_path(abl, decode):
    """The caller pins the whole component before constructing the decoder."""
    op, imm, wide, mem = decode

    def label(pc, name):
        return abl.startswith(name + b"\0", imm(pc, "adrp") + imm(pc+4, "add"))

    # The preset supplies both the log arguments and the stored mode pair.
    if (imm(0x81d50, "bl") != 0x81da4 or op(0x81d4c, "mov").op_str != "w0, wzr" or
            not label(0x81e74, b"command") or not label(0x81e7c, b"video") or
            not label(0x81eb8, b"sw") or not label(0x81ec0, b"hw") or
            op(0x81ec8, "csel").op_str != "x4, x14, x12, eq" or
            op(0x81ed8, "csel").op_str != "x5, x10, x9, eq" or
            op(0x81e94, "ldp").op_str != "w13, w15, [x8]" or
            op(0x81f18, "stp").op_str != "w13, w15, [x24]" or
            imm(0x81fa4, "bl") != 0x817a0):
        raise ValueError("unexpected DECON preset selection")
    presets = [struct.unpack_from("<II", abl, imm(pc, "adr")) for pc in (0x81e58, 0x81e60, 0x81e2c)]
    # Initial window and subsequent graphics flush take the same three steps.
    for sites in ((0x818d0, 0x81910, 0x81934), (0x7fc3c, 0x7fc48, 0x7fc5c)):
        if tuple(imm(pc, "bl") for pc in sites) != (0x82ed8, 0x82da0, 0x83178):
            raise ValueError("different window update path")
    if (mem(0x82efc, "str") != mem(0x82de4, "str") or mem(0x82efc, "str") != mem(0x831a4, "ldr") or
            mem(0x831d4, "ldr") != mem(0x831a4, "ldr") or
            wide(0x81924, 0x81930) != wide(0x7fc4c, 0x7fc58) or
            imm(0x831c0, "b.eq") != 0x831e8 or imm(0x831dc, "b") != 0x83208 or
            imm(0x83204, "b") != 0x8320c or imm(0x83200, "mov") != -16 or
            op(0x83208, "mov").op_str != "w0, wzr" or
            not label(0x831f4, b"decon%d timeout of updating decon registers\n")):
        raise ValueError("unexpected shadow update wait")
    # Verify that success and timeout converge on the same conditional mask.
    if (imm(0x82e58, "cmp") != 2 or imm(0x83210, "cmp") != 2 or
            imm(0x82e64, "cmp") != 1 or imm(0x8322c, "cmp") != 1 or
            mem(0x82ea8, "str") != mem(0x83244, "str") or
            op(0x83234, "cset").op_str != "w12, ne" or
            op(0x83238, "csel").op_str != "w10, w11, w10, eq"):
        raise ValueError("unexpected trigger control")
    mask = wide(0x82e7c, 0x82e80)
    if mask ^ wide(0x8321c, 0x83224) != 0xffffffff:
        raise ValueError("inconsistent trigger fields")
    field = op(0x83240, "orr").operands[2].shift.value
    if field != 4 or mask & 17 != 17:
        raise ValueError("unexpected trigger bit position")
    enable = imm(0x82e84, "mov")
    close = int(presets[-1][1] != imm(0x8322c, "cmp")) << field
    result = command_path(presets, (enable & 1, (enable >> field) & 1), (close & 1, (close >> field) & 1))

    # Follow the registered callback's jump table. Limit the claim to this
    # callback's direct cases. Other subscribers and indirect calls can exist.
    link = struct.unpack_from("<Q", abl, imm(0x1114, "ldr"))[0]
    subscriber = imm(0xf650, "adrp") + imm(0xf654, "add")
    dispatch = imm(0xfcc0, "adrp") + imm(0xfcc4, "add")
    targets = [imm(0xfccc, "adr") + 4 * abl[dispatch + i] for i in range(5)]
    if (imm(0xf658, "bl") != 0x5c3c0 or
            struct.unpack_from("<Q", abl, subscriber + 16)[0] - link + 4096 != 0xfc88 or
            mem(0x5c4a0, "ldp") != 16 or op(0x5c4ac, "blr").op_str != "x8" or
            [imm(pc, "bl") for pc in (0xf0438, 0xf0450)] != [0x5c41c]*2 or
            [imm(pc, "mov") for pc in (0xf0430, 0xf0448)] != [3, 4] or
            targets != [0xfcdc, 0xfd00, 0xff14, 0xfd28, 0xff14] or
            any(imm(pc, "bl") != 0x8b8c for pc in targets[:2]) or
            imm(0x92318, "bl") != 0x8fb0 or not label(0x9231c, b"INFOdisplay OFF") or
            imm(0x8fc8, "tbz") != 0x8ff4 or
            imm(0x8bc0, "b") != 0x82000 or imm(0x9010, "b") != 0x82000 or
            imm(0x82028, "bl") != 0x872c4 or not label(0xfd2c, b"charger")):
        raise ValueError("unexpected display callback dispatch")
    return dict(result, final_events_select_display_off_case=False, all_subscribers_resolved=False)


def driver_path(elf):
    """Compare the exact packaged DRM's calls and arguments, without loading the module."""
    import capstone

    text = elf.get_section_index(".text")
    data = elf.get_section(text).data()
    rel = elf.get_section_by_name(".rela.text")
    if rel["sh_info"] != text:
        raise ValueError("wrong DRM relocation section")
    symbols = list(elf.get_section(rel["sh_link"]).iter_symbols())
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    expected = {
        "decon_reg_start": ("decon_reg_update_req_global", "decon_reg_set_trigger"),
        "decon_reg_wait_update_done_and_mask": ("decon_reg_wait_update_done_timeout", "decon_reg_set_trigger"),
    }
    for name, wanted in expected.items():
        fn, = [s for s in symbols if s.name == name and s["st_info"]["type"] == "STT_FUNC"]
        start, length = fn["st_value"], fn["st_size"]
        if fn["st_shndx"] != text or start % 4 or not 0 < length <= len(data) - start:
            raise ValueError("invalid trigger function bounds")
        sites = []
        for item in rel.iter_relocations():
            pc = item["r_offset"]
            if start <= pc < start + length and item["r_info_type"] == display_evidence.CALL26:
                callee = symbols[item["r_info_sym"]].name
                if callee in wanted:
                    if item["r_addend"] or pc % 4 or pc < start + 4:
                        raise ValueError("unexpected trigger relocation")
                    sites.append((pc, callee))
        sites.sort()
        if tuple(k for _, k in sites) != wanted:
            raise ValueError("unexpected DRM trigger sequence")
        pc = sites[1][0]
        arg, call = decoder.disasm(data[pc-4:pc+4], pc-4)
        value = "w2, #1" if name == "decon_reg_start" else "w2, wzr"
        if arg.mnemonic != "mov" or arg.op_str != value or call.mnemonic != "bl":
            raise ValueError("unexpected DRM trigger argument")
    return dict(driver_start_unmasks=True, driver_wait_masks=True, driver_path_executed=None)
