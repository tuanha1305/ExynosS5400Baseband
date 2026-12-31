"""CP4A panel and DPP metadata. No pixel, register, panel control or DMA access."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess

from . import cp4a, cp4a_console as console, cp4a_display as display, display_evidence
from . import handoff_tree, inventory, phone_review

DPP = "/drmdpp@19900000"
MODES = "/sys/class/drm/card0-DSI-1/modes"
DEVICE = "/sys/bus/platform/devices/19900000.drmdpp"
UNKNOWN = ("memory-region", "iommu-addresses", "dma-ranges", "iommus", "iommu-map")


def sources(tree):
    display.route(tree)
    display.refresh_profile(tree)
    refs = tree.cells(display.DECON, "dpps")
    if (tree.cell(display.DECON, "max_win") != 14 or len(refs) != 14 or
            len(set(refs)) != 14 or {0, 0xffffffff}.intersection(refs)):
        raise ValueError("unexpected DECON source vector")
    signature = []
    for i, ref in enumerate(refs):
        node = tree.resolve(ref)
        if (tree.text(node, "compatible") != "samsung,exynos-dpp" or tree.cell(node, "dpp,id") != i
                or tree.prop(node, "status", optional=True) not in (None, b"okay\0", b"ok\0")
                or any(tree.prop(node, k, optional=True) is not None for k in UNKNOWN)):
            raise ValueError("unrecognized DPP or memory binding")
        signature.append((node, tree.cell(node, "port"), tree.cell(node, "attr")))
    if signature[0] != (DPP, 0, 0x6d0867):
        raise ValueError("unexpected DT DPP0")
    return tuple(signature)


def factory(library):
    folder = cp4a.OUT / "inputs"
    cp4a.validate_inputs(folder)
    profiles = [sources(inventory.Tree.standalone(library, inventory.checked(
        folder / f"mp-{i}.dtb", expected))) for i, expected in enumerate(cp4a.TREES)]
    if len(profiles) != 4 or len(set(profiles)) != 1:
        raise ValueError("different factory DPP profiles")
    return profiles[0]


def pipeline(raw, dt_attr):
    result = display.abl_route(raw)
    # A probe alone does not identify the source assigned to a particular window.
    sequence = (
        ("DSIM", "dsim_init -: set ", r"dsim_init -: set dsim0 driver as primary\."),
        ("DPP", "dpp-", r"dpp-0's attr is \((0x[0-9a-fA-F]{1,8})\)"),
        ("DPP", "dpp(", r"dpp\(0\) init resources\."),
        ("DPP", "dpp_probe -:", r"dpp_probe -: dpp0 is probed successfully"),
        ("DECON", "decon-int:", re.escape(display.EVENTS[2][2])),
        ("decon0", "d_path(", r"d_path\(0x[0-9a-fA-F]{1,8}\) DSCC DSC_ENC1 DSC_ENC0 OFIFO\.0"),
        ("decon0", "sel(", re.escape(display.EVENTS[4][2])),
    )
    step = 0
    for line in raw.decode("ascii", errors="replace").splitlines(keepends=True):
        for i, (tag, prefix, pattern) in enumerate(sequence):
            if "[" + tag + "] " + prefix not in line:
                continue
            matched = re.fullmatch(r"\[ *[0-9]+\.[0-9]+\] \[I\] \[" + tag + r"\] " + pattern + r"\r?\n", line)
            if not matched or step != i:
                raise ValueError("ambiguous DPP probe or encoder path")
            if i == 1:
                same = int(matched[1], 16) == dt_attr
            step += 1
    if step != len(sequence):
        raise ValueError("incomplete DPP probe or encoder path")
    return dict(result, dpp0_probed=True, dual_dsc_path_reported=True, attr_numeric_match=same,
                attr_semantics_verified=False, active_window_source_verified=False,
                pixel_format_verified=False, stride_verified=False)


def modes(text):
    rows = text.strip().splitlines()
    if sorted(rows) != ["1080x2424x120@120", "1080x2424x60@60"]:
        raise ValueError("unexpected panel modes")
    return dict(advertised_refresh_hz=[60, 120], boot_refresh_verified=False)


def resource_rows(text):
    """Keep the complete hierarchy for overlap rejection, including unknown child owners."""
    rows = []
    for line in text.splitlines():
        match = re.fullmatch(r" *([0-9a-f]{1,16})-([0-9a-f]{1,16}) : (.+)", line)
        if not match:
            raise ValueError("invalid Android resource row")
        lo, hi = int(match[1], 16), int(match[2], 16) + 1
        if lo >= hi or hi == 1:
            raise ValueError("masked or invalid resource")
        rows.append((match[3], lo, hi))
    if not any(r[0] == "System RAM" for r in rows):
        raise ValueError("missing System RAM")
    return rows


def observe(library, wireless=None, *, handover=False, surface_factory=None, marker_baseline=False,
            memory_sources=None):
    expected = factory(library)
    if surface_factory is not None:
        from . import cp4a_mapping, cp4a_surface, cp4a_trigger
        abl = cp4a_surface.factory_abl(surface_factory, library)
        handover = True

    def select():
        return console.wireless_target(wireless) if wireless is not None else phone_review.usb_target()

    target = select()
    read = phone_review.usb_reader(target)
    slot = console.identity(read)

    def privileged(cmd, limit=512):
        p = subprocess.run(["adb", *target, "shell", "-T", "su", "-c", shlex.quote(cmd)],
                           capture_output=True, timeout=20)
        if p.returncode or p.stderr or not 0 < len(p.stdout) <= limit:
            raise ValueError("privileged metadata unavailable")
        return p.stdout.decode("ascii").strip()

    raw = console.read_console(target)
    route = pipeline(raw, expected[0][2])
    # Binary FDT remains in memory. Never emit its boot configuration or seeds.
    limit = handoff_tree.MAX_DTB
    encoded = privileged(f"head -c {limit + 1} /sys/firmware/fdt | base64", 2*limit)
    data = base64.b64decode("".join(encoded.split()), validate=True)
    if (len(data) > limit or hashlib.sha256(data).hexdigest() !=
            privileged("sha256sum /sys/firmware/fdt").split()[0]):
        raise ValueError("changed runtime FDT")
    tree = inventory.Tree.standalone(library, data)
    if sources(tree) != expected or any(display_evidence.tree_links(tree)):
        raise ValueError("check live DPP bindings")
    if (read("readlink", "-f", DEVICE + "/driver") != "/sys/bus/platform/drivers/exynos-dpp" or
            read("readlink", "-f", DEVICE + "/of_node") != "/sys/firmware/devicetree/base" + DPP):
        raise ValueError("unexpected Android DPP0")
    panel = modes(privileged("cat " + MODES))
    evidence = {}
    if memory_sources is not None:
        from . import cp4a_memory_sources
        evidence["memory_sources"] = cp4a_memory_sources.observe(memory_sources, tree, privileged,
                                                                len(data), resource_rows)
        if privileged("sha256sum /sys/firmware/fdt").split()[0] != hashlib.sha256(data).hexdigest():
            raise ValueError("changed memory tree")
    if marker_baseline:
        listing = "ls -1p /proc/device-tree/"
        names = privileged(listing, 128 << 10).splitlines()
        evidence["marker_baseline"] = console.marker_baseline(tree, names)
        if (names != privileged(listing, 128 << 10).splitlines() or
                privileged("sha256sum /sys/firmware/fdt").split()[0] != hashlib.sha256(data).hexdigest()):
            raise ValueError("changed marker baseline")
    if handover:
        from . import cp4a_handover
        evidence["handover"] = cp4a_handover.audit(library, tree, read, privileged)
    if surface_factory is not None:
        evidence["trigger_log"] = cp4a_trigger.log_check(raw)
        rows = resource_rows(privileged("cat /proc/iomem", 128 << 10))
        evidence["surface"] = cp4a_surface.graphics(abl, rows, tree, len(data))
        evidence["android_kvm"] = cp4a_mapping.android_kvm(privileged)
        if (rows != resource_rows(privileged("cat /proc/iomem", 128 << 10)) or
                privileged("sha256sum /sys/firmware/fdt").split()[0] != hashlib.sha256(data).hexdigest()):
            raise ValueError("changed surface evidence")
    if (panel != modes(privileged("cat " + MODES)) or raw != console.read_console(target)
            or slot != console.identity(read) or target != select()):
        raise ValueError("changed Android observation")
    return dict(factory_mp_trees=4, same_runtime_dpps=True, source_count=len(expected),
                android_dpp0_bound=True, panel=panel, abl=route,
                physical_boot_ready=False, **evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--usb", action="store_true")
    group.add_argument("--wireless", metavar="IP:PORT")
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--memory-sources", type=Path, metavar="GKI",
                        help="check existing memory map interfaces against a pinned Google kernel")
    parser.add_argument("--marker-baseline", action="store_true",
                        help="require an unmarked raw FDT and matching root names in proc")
    parser.add_argument("--handover", action="store_true",
                        help="compare the local vendor kernel boot image with loaded module and heap metadata")
    parser.add_argument("--surface-factory", type=Path, metavar="ZIP",
                        help="include handover and compare graphics, startup mappings and live KVM metadata")
    args = parser.parse_args()
    try:
        print(json.dumps(observe(args.libfdt, args.wireless, handover=args.handover,
                                 surface_factory=args.surface_factory, marker_baseline=args.marker_baseline,
                                 memory_sources=args.memory_sources), indent=2))
    except (OSError, ValueError, TypeError, ImportError, struct.error, subprocess.SubprocessError):
        parser.exit(1, "Panel metadata unavailable or inconsistent. No scanout inference.\n")
