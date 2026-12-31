"""Bind the pinned display driver's reserved-memory callbacks to DT evidence."""
import base64
import io
import struct

from . import boot_layout, cp4a, cp4a_recovery, debug_logs, display_evidence as display
from . import display_module, handoff_tree, inventory, ram, uefi

POOL = "/reserved-memory/vframe"
HEAP = "/trusty/video_frame_dma_heap"
REGISTER = "exynos_rmem_register"
CHECK = "decon_atomic_check"
COMMIT = "exynos_atomic_commit_tail"
CALLBACKS = ("rmem_device_init", "rmem_device_release")
EXPECTED = {
    REGISTER: ("__of_parse_phandle_with_args", "of_reserved_mem_lookup",
               "of_reserved_mem_device_init_by_idx"),
    CHECK: ("decon_reg_get_win_ch",),
    COMMIT: ("drm_atomic_helper_commit_planes", "exynos_crtc_wait_for_flip_done",
             "drm_atomic_helper_wait_for_flip_done", "of_reserved_mem_device_release",
             "drm_atomic_helper_commit_hw_done", "drm_atomic_helper_cleanup_planes"),
}


def ownership(tree):
    """Validate the expected absence of a display allocation. Never return addresses."""
    info = uefi.stock_display_handoff(tree)
    if (any(display.tree_links(tree)) or info["simple_framebuffer_nodes"] or
            handoff_tree.reservations(tree)):
        raise ValueError("new handover metadata needs separate review")
    if (tree.text(POOL, "compatible") != "shared-dma-pool" or
            tree.prop(POOL, "reg", optional=True) is not None or
            tree.prop(POOL, "reusable") != b"" or tree.cell(POOL, "size") != 512 << 20 or
            tree.cells(POOL, "alignment") != [0, 65536] or
            tree.text(HEAP, "compatible") != "samsung,dma-heap-chunk" or
            tree.text(HEAP, "dma-heap,name") != "vframe" or tree.prop(HEAP, "dma-heap,secure") != b""):
        raise ValueError("unexpected video pool or consumer")
    for node in (POOL, HEAP, "/trusty"):
        if tree.prop(node, "status", optional=True) not in (None, b"ok\0", b"okay\0"):
            raise ValueError("inactive video heap or reservation")
    # alloc-ranges constrains an allocator. Even a range the exact size of
    # a screen would not identify the CPU backing store of the boot window.
    ranges = list(struct.iter_unpack(">QI", tree.prop(POOL, "alloc-ranges")))
    if len(ranges) != len(ram.BANKS) or set(ranges) != {(a, ram.BANK_BYTES) for a in ram.BANKS}:
        raise ValueError("unexpected dynamic allocation ranges")
    users = [(path, refs) for path, refs in debug_logs.regions(tree) if POOL in refs]
    if users != [(HEAP, [POOL])]:
        raise ValueError("unexpected consumer of the video heap")
    return dict(decon_memory_links=0, chosen_framebuffers=0, fixed_vframe=False,
                secure_video_heap_reference=True, cpu_framebuffer_verified=False)


def check_sequence(calls, ops, callbacks, label):
    if (calls != EXPECTED or ops != [display.PAGE_HI21, display.ADD_LO12] or
            callbacks != [(0, CALLBACKS[0]), (8, CALLBACKS[1])] or not label):
        raise ValueError("unexpected DRM handover references")
    return dict(register_references_ops=True, callback_pair_matches=True,
                window_channel_lookup=True, release_after_flip_wait_in_text=True,
                registration_executed=None, release_executed=None)


def driver(elf):
    """Relocation order in the pinned ELF is static evidence only."""
    display.links(elf, refresh=True)
    text = elf.get_section_index(".text")
    ro = elf.get_section_index(".rodata")
    code = elf.get_section_by_name(".rela.text")
    table = elf.get_section_by_name(".rela.rodata")
    if (not table or table["sh_type"] != "SHT_RELA" or table["sh_info"] != ro or
            table["sh_link"] != code["sh_link"]):
        raise ValueError("missing reserved-memory callback relocations")
    symbols = list(elf.get_section(code["sh_link"]).iter_symbols())

    def bounds(name, section, kind):
        sym, = [s for s in symbols if s.name == name]
        lo = sym["st_value"]
        hi = lo + sym["st_size"]
        if (sym["st_shndx"] != section or sym["st_info"]["type"] != kind or
                lo % 4 or hi % 4 or hi <= lo or hi > elf.get_section(section).data_size):
            raise ValueError("invalid DRM symbol extent")
        return lo, hi

    start, end = bounds("rmem_ops", ro, "STT_OBJECT")
    if end - start != 16 or start % 8:
        raise ValueError("unexpected reserved-memory operations table")
    funcs = {k: bounds(k, text, "STT_FUNC") for k in (*EXPECTED, *CALLBACKS)}
    regions = sorted(funcs.values())
    if any(a[1] > b[0] for a, b in zip(regions, regions[1:])):
        raise ValueError("overlapping DRM functions")
    callbacks = []
    for rel in table.iter_relocations():
        pos = rel["r_offset"]
        if not start <= pos < end:
            continue
        sym = symbols[rel["r_info_sym"]]
        if rel["r_info_type"] != 257 or sym["st_shndx"] != text:  # R_AARCH64_ABS64
            raise ValueError("bad reserved-memory callback target")
        target = sym["st_value"] + rel["r_addend"]
        name, = [k for k in CALLBACKS if funcs[k][0] == target]
        callbacks.append((pos-start, name))

    data = elf.get_section(ro).data()
    ops, label = [], False
    calls = {k: [] for k in EXPECTED}
    for rel in code.iter_relocations():
        pos, kind = rel["r_offset"], rel["r_info_type"]
        sym = symbols[rel["r_info_sym"]]
        for name in EXPECTED:
            if not funcs[name][0] <= pos < funcs[name][1]:
                continue
            if kind == display.CALL26 and sym.name in EXPECTED[name]:
                if rel["r_addend"] or pos % 4:
                    raise ValueError("invalid handover call")
                calls[name].append((pos, sym.name))
            if kind in (display.PAGE_HI21, display.ADD_LO12) and sym["st_shndx"] == ro:
                offset = sym["st_value"] + rel["r_addend"]
                if name == REGISTER and offset == start:
                    ops.append((pos, kind))
                if name == CHECK and offset >= 0 and data.startswith(b"_decon_handover_check\0", offset):
                    label = True
    ordered = {name: tuple(target for _, target in sorted(rows)) for name, rows in calls.items()}
    return check_sequence(ordered, [kind for _, kind in sorted(ops)], sorted(callbacks), label)


def audit(library, tree, read, privileged):
    from elftools.elf.elffile import ELFFile

    folder = cp4a.OUT / "inputs"
    facts = ownership(tree)
    for i, digest in enumerate(cp4a.TREES):
        factory = inventory.Tree.standalone(library, inventory.checked(folder / f"mp-{i}.dtb", digest))
        if ownership(factory) != facts:
            raise ValueError("different factory handover evidence")
    filename = "vendor_kernel_boot.img"
    vendor = inventory.checked(cp4a_recovery.OUT / filename, cp4a_recovery.IMAGES[filename])
    files = display_module.platform_files(vendor, boot_layout.inspect(filename, vendor))
    for module, member in display.MODULES.items():
        elf = ELFFile(io.BytesIO(files[member]))
        note = elf.get_section_by_name(".note.gnu.build-id")
        if not note or note.data_size != 36:
            raise ValueError("missing display module note")
        path = f"/sys/module/{module}/notes/.note.gnu.build-id"
        live = base64.b64decode("".join(privileged("base64 " + path).split()), validate=True)
        if live != note.data():
            raise ValueError("loaded display module build ID differs")
        if module == "exynos_drm":
            facts.update(driver(elf))
    devices = display.usb_links(read)
    if not devices[0]["driver_bound"] or any(info["memory_region_present"] for info in devices):
        raise ValueError("different live DECON links")
    if privileged("test -d /sys/class/dma_heap/vframe-secure && echo present") != "present":
        raise ValueError("missing secure video heap")
    return dict(facts, module_notes_match=True, live_decon0_bound=True, physical_boot_ready=False)
