"""Compare the pinned display module's ELF references with optional USB evidence."""
import argparse
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import zipfile

if __package__:
    from . import boot_layout, display_module as dm, firmware, peripherals, phone_review, ramoops_vm, review_image, stock
else:
    import boot_layout
    import display_module as dm
    import firmware
    import peripherals
    import phone_review
    import ramoops_vm
    import review_image
    import stock


MODULES = {"exynos_drm": dm.DRM, "panel_gs_staea": dm.PANEL}
CONTROLLERS = ("drmdecon@19470000", "drmdecon@19471000", "drmdecon@19472000")
CALLS = {
    "decon_probe": {"exynos_rmem_register"},
    "exynos_rmem_register": {"__of_parse_phandle_with_args", "of_reserved_mem_lookup",
                             "of_reserved_mem_device_init_by_idx"},
    "exynos_atomic_commit_tail": {"of_reserved_mem_device_release"},
    "rmem_device_release": {"__free_pages", "adjust_managed_page_count"},
}
REFRESH_CALLS = {
    "dpp_convert_plane_state_to_config": {"exynos_drm_fb_dma_addr"},
    "decon_request_te_irq": {"gpiod_to_irq", "devm_request_threaded_irq"},
    "decon_atomic_begin": {"decon_reg_wait_update_done_and_mask"},
    "decon_atomic_flush": {"decon_reg_all_win_shadow_update_req", "decon_reg_start"},
    "decon_reg_start": {"decon_reg_update_req_global", "decon_reg_set_trigger"},
    "decon_wait_for_flip_done": {"wait_for_completion_timeout", "decon_reg_set_trigger"},
}
CALL26, PAGE_HI21, ADD_LO12 = 283, 275, 277


def check_links(functions, references, *, refresh=False):
    """Attribute each relevant relocation to one bounded function in .text."""
    required = {**CALLS, **REFRESH_CALLS} if refresh else CALLS
    if set(functions) != set(required):
        raise ValueError("missing display function")
    bounds = sorted((lo, hi, key) for key, (lo, hi) in functions.items())
    end = 0
    for lo, hi, key in bounds:
        if lo < end or hi <= lo or lo % 4 or hi % 4:
            raise ValueError("invalid display function ranges")
        end = hi
    calls = {name: set() for name in required}
    property_refs = {}
    for offset, kind, name, literal in references:
        for lo, hi, caller in bounds:
            if not lo <= offset < hi:
                continue
            if offset % 4:
                raise ValueError("misaligned display relocation")
            if kind == CALL26 and name in required[caller]:
                calls[caller].add(name)
            if caller == "exynos_rmem_register" and literal is not None:
                property_refs.setdefault(literal, set()).add(kind)
    if calls != required or {PAGE_HI21, ADD_LO12} not in property_refs.values():
        raise ValueError("missing display call or property references")
    result = dict(registration_calls=True, memory_region_referenced=True,
                  commit_release_call=True, page_release_calls=True)
    if refresh:
        result.update(dpp_dma_address_call=True, te_irq_calls=True, shadow_update_calls=True,
                      hardware_trigger_api_referenced=True, flip_wait_calls=True)
    return result


def links(elf, *, refresh=False):
    code = elf.get_section_by_name(".text")
    rela = elf.get_section_by_name(".rela.text")
    if (not code or not rela or rela["sh_type"] != "SHT_RELA" or
            rela["sh_info"] != elf.get_section_index(".text")):
        raise ValueError("missing display text relocations")
    symbols = list(elf.get_section(rela["sh_link"]).iter_symbols())
    functions = {}
    required = {**CALLS, **REFRESH_CALLS} if refresh else CALLS
    for sym in symbols:
        if sym.name in required and sym["st_info"]["type"] == "STT_FUNC":
            lo = sym["st_value"]
            hi = lo + sym["st_size"]
            if sym.name in functions or sym["st_shndx"] != rela["sh_info"] or hi > code.data_size:
                raise ValueError("ambiguous display function")
            functions[sym.name] = (lo, hi)
    ro = elf.get_section_index(".rodata")
    strings = elf.get_section(ro).data()

    def refs():
        for rel in rela.iter_relocations():
            kind = rel["r_info_type"]
            if kind not in (CALL26, PAGE_HI21, ADD_LO12):
                continue
            sym = symbols[rel["r_info_sym"]]
            literal = None
            if kind in (PAGE_HI21, ADD_LO12) and sym["st_shndx"] == ro:
                start = sym["st_value"] + rel["r_addend"]
                if start >= 0 and strings.startswith(b"memory-region\0", start):
                    literal = start
            if literal is not None or (kind == CALL26 and rel["r_addend"] == 0):
                yield rel["r_offset"], kind, sym.name, literal

    return check_links(functions, refs(), refresh=refresh)


def kernel_release(kernel):
    # The pinned GKI includes two identical copies of the banner.
    releases = set(re.findall(rb"Linux version ([a-z0-9.+-]+) ", kernel))
    if len(releases) != 1:
        raise ValueError("missing or conflicting kernel releases")
    return releases.pop()


def tree_links(tree):
    nodes = sorted(n[1:] for n in tree.children("/") if n.startswith("/drmdecon@"))
    if nodes != list(CONTROLLERS):
        raise ValueError("unexpected factory DECON topology")
    result = []
    for i, name in enumerate(nodes):
        node = "/" + name
        if (tree.prop(node, "compatible") != b"samsung,exynos-decon\0" or
                tree.prop(node, "decon,id") != struct.pack(">I", i) or
                tree.prop(node, "status") != (b"disabled\0" if i == 2 else b"okay\0")):
            raise ValueError("unexpected factory controller metadata")
        result.append(tree.prop(node, "memory-region", optional=True) is not None)
    return result


def usb_links(read):
    root = "/proc/device-tree"
    nodes = sorted(n for n in read("ls", "-1", root).splitlines() if n.startswith("drmdecon@"))
    if nodes != list(CONTROLLERS):
        raise ValueError("incomplete Android DECON topology")
    devices = set(read("ls", "-1", "/sys/bus/platform/drivers/exynos-decon").splitlines())
    result = []
    for name in nodes:
        props = set(read("ls", "-1", root + "/" + name).splitlines())
        if not {"reg", "compatible", "decon,id", "status"} <= props:
            raise ValueError("incomplete Android DECON property names")
        device = name.split("@")[1] + ".drmdecon"
        if device in devices:
            path = "/sys/bus/platform/devices/" + device + "/of_node"
            if read("readlink", "-f", path) != "/sys/firmware/devicetree/base/" + name:
                raise ValueError("unexpected DECON device link")
        result.append(dict(driver_bound=device in devices, memory_region_present="memory-region" in props))
    return result


def factory(path, library):
    prefix = "stallion-" + boot_layout.BUILD.lower()
    with path.open("rb") as handle:
        if firmware.digest(handle) != review_image.FACTORY:
            raise ValueError("wrong factory archive")
        handle.seek(0)
        with zipfile.ZipFile(handle) as outer:
            entry = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            with outer.open(entry) as stream, zipfile.ZipFile(stream) as images:
                boot, vendor = (images.read(stock.unique(images, name, 64 << 20))
                                for name in ("boot.img", "vendor_kernel_boot.img"))
                dtbo = images.read(stock.unique(images, "dtbo.img", 32 << 20))
    info = boot_layout.inspect("boot.img", boot)
    kernel = boot_layout.unpack_legacy(boot[4096:4096 + info["kernel"]])
    if review_image.sha(boot) != review_image.BOOT or review_image.sha(kernel) != ramoops_vm.GKI:
        raise ValueError("unexpected GKI")
    result, release, notes = module_evidence(kernel, vendor)
    table_size = boot_layout.inspect("dtbo.img", dtbo)["original_bytes"]
    overlay = stock.select_overlay(dtbo[:table_size], 0x61306, expected_index=8)
    trees = [tree_links(stock.Tree(library, base, overlay)) for base in stock.dtbs(vendor)]
    if len(trees) != 4:
        raise ValueError("incomplete factory tree inventory")
    result["decon_memory_region_by_tree"] = trees
    return result, release, notes


def module_evidence(kernel, vendor, *, refresh=False):
    from elftools.elf.elffile import ELFFile

    release = kernel_release(kernel)
    files = dm.platform_files(vendor, boot_layout.inspect("vendor_kernel_boot.img", vendor))
    notes, versions = {}, set()
    for name, member in MODULES.items():
        elf = ELFFile(io.BytesIO(files[member]))
        meta = elf.get_section_by_name(".modinfo").data().split(b"\0")
        if meta.count(b"name=" + name.encode()) != 1:
            raise ValueError("wrong display module")
        version, = [v.split()[0][9:] for v in meta if v.startswith(b"vermagic=")]
        versions.add(version)
        note = elf.get_section_by_name(".note.gnu.build-id").data()
        if len(note) != 36 or note[:16] != struct.pack("<III4s", 4, 20, 3, b"GNU\0"):
            raise ValueError("unexpected GNU build ID format")
        notes[name] = note
        if name == "exynos_drm":
            result = links(elf, refresh=refresh)
    if len(versions) != 1:
        raise ValueError("panel and DRM module releases differ")
    result["module_release_matches_gki_exactly"] = release in versions
    return result, release.decode("ascii"), notes


def live(read, binary, release, notes):
    before = phone_review.setup_observation(read)
    result = live_modules(read, binary, release, notes)
    if phone_review.setup_observation(read) != before:
        raise ValueError("device changed during display review")
    return result


def live_modules(read, binary, release, notes):
    if read("uname", "-r") != release or read("getconf", "PAGE_SIZE") != "4096":
        raise ValueError("live GKI release or page size changed")
    result = peripherals.display_handoff(read)
    result["controllers"] = usb_links(read)
    if (not result["controllers"][0]["driver_bound"] or
            result["controllers"][0]["memory_region_present"] != result["decon_memory_region_present"]):
        raise ValueError("inconsistent primary DECON observation")
    matches = {}
    for name in MODULES:
        path = f"/sys/module/{name}/notes/.note.gnu.build-id"
        state = read(f"if test -r {path}; then echo yes; else echo no; fi")
        if state not in ("yes", "no"):
            raise ValueError("unknown build ID access")
        note = binary(path) if state == "yes" else None
        if note is not None and note != notes[name]:
            raise ValueError("live display module build ID mismatch")
        matches[name] = True if note is not None else None
    return dict(result, gki_release_matches=True, module_build_id_matches=matches)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--libfdt", default="libfdt.so.1")
    cli.add_argument("--usb", action="store_true", help="also check an authorized post-setup USB session")
    args = cli.parse_args()
    try:
        result, release, notes = factory(args.archive, args.libfdt)
        report = dict(factory=result, runtime_handover_verified=False, early_scanout_verified=False,
                      physical_boot_ready=False)
        if args.usb:
            target = phone_review.usb_target()
            report["android"] = live(phone_review.usb_reader(target), lambda p: phone_review.reg(p, target),
                                     release, notes)
        print(json.dumps(report, indent=2))
    except ImportError:
        cli.exit(1, "Install pyelftools and lz4 for the offline module check.\n")
    except (ValueError, OSError, subprocess.TimeoutExpired, zipfile.BadZipFile):
        cli.exit(1, "Display evidence unavailable or inconsistent. No boot authorized.\n")
