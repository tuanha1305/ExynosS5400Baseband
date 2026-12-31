"""Compare CP4A display and console evidence. No MMIO, pixel writes or serial I/O."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import zipfile

from . import cp4a, cp4a_console as console, display_evidence as display, inventory
from . import phone_review, stallion, typec, uart, uefi

DSIM = "/drmdsim@19440000"
CONNECTOR = "/gs-drm-connector"
DECON = "/" + display.CONTROLLERS[0]
PINCTRL = "/pinctrl@10840000"
UNITS = ("/sysmmu@19840000", "/sysmmu@19C40000")


def refresh_profile(tree):
    """Check DT references without treating a GPIO or DMA address as CPU-accessible."""
    pins = [tree.resolve(tree.cell(DSIM, f"pinctrl-{i}")) for i in range(2)]
    bank, _, _ = tree.cells(DSIM, "te-gpio")
    gpio = tree.resolve(bank)
    units = tuple(tree.resolve(h) for h in tree.cells(DECON, "iommus"))
    group = tree.resolve(tree.cell(DECON, "samsung,iommu-group"))
    if (tree.prop(DSIM, "pinctrl-names") != b"hw_te_on\0hw_te_off\0" or
            pins != [PINCTRL + "/disp-te-pri-" + state for state in ("on", "off")] or
            tree.cell(DSIM, "te_from") != 0 or gpio != PINCTRL + "/gpp0" or
            tree.cell(gpio, "#gpio-cells") != 2 or tree.prop(gpio, "gpio-controller") != b"" or
            units != UNITS or group != "/iommu_group_dpu" or tree.text(group, "compatible") != "samsung,sysmmu-group"):
        raise ValueError("inconsistent CP4A TE or display domain references")
    for unit in units:
        if tree.text(unit, "compatible") != "samsung,sysmmu-v9" or tree.cell(unit, "#iommu-cells") != 0:
            raise ValueError("unexpected display SysMMU")
    for node in (PINCTRL, *pins, gpio, *units, group):
        if tree.prop(node, "status", optional=True) not in (None, b"okay\0", b"ok\0"):
            raise ValueError("inactive display supplier")
    return dict(primary_te_described=True, display_sysmmus=len(units),
                trigger_state_verified=False, dma_mapping_verified=False)


def refresh_bindings(read):
    """Only list public binding names and resolve links. Do not read panel attributes."""
    base = "/sys/bus/platform/devices/"
    root = "/sys/firmware/devicetree/base"
    decon, dsi = base + "19470000.drmdecon", base + "19440000.drmdsim"
    devices = [(decon, "19840000.sysmmu", UNITS[0], "samsung-sysmmu-v9"),
               (decon, "19c40000.sysmmu", UNITS[1], "samsung-sysmmu-v9"),
               (dsi, "10840000.pinctrl", PINCTRL, "samsung-pinctrl")]
    listings = {name: set(read("ls", "-1", name).splitlines()) for name in (decon, dsi)}
    if not {"iommu", "iommu_group"} <= listings[decon]:
        raise ValueError("incomplete DECON DMA links")
    for consumer, name, node, driver in devices:
        if ("supplier:platform:" + name not in listings[consumer] or
                read("readlink", "-f", base + name + "/driver") != "/sys/bus/platform/drivers/" + driver or
                read("readlink", "-f", base + name + "/of_node") != root + node):
            raise ValueError("display supplier mismatch")
    props = set(read("ls", "-1", "/proc/device-tree" + DSIM).splitlines())
    panel = "/sys/class/drm/card0-DSI-1/panel"
    if (not {"pinctrl-0", "pinctrl-1", "pinctrl-names", "te-gpio", "te_from"} <= props or
            read("readlink", "-f", panel + "/of_node") != root + CONNECTOR + "/panel@0"):
        raise ValueError("inconsistent live TE or panel metadata")
    attrs = set(read("ls", "-1", panel).splitlines())
    return dict(display_sysmmu_suppliers=2, te_properties_present=True,
                panel_timing_names_present={"te_rate_hz", "frame_interval_ns", "refresh_rate"} <= attrs,
                trigger_state_verified=False, dma_mapping_verified=False, early_refresh_observed=False)


def route(tree):
    src = DSIM + "/ports/port@0/endpoint"
    dst = CONNECTOR + "/port/endpoint"
    phy, index = tree.cells(DSIM, "phys")
    dphy = tree.resolve(phy)
    if (tree.text(DSIM, "compatible") != "samsung,exynos-dsim" or tree.cell(DSIM, "dsim,id") != 0 or
            tree.text(CONNECTOR, "compatible") != "google,drm_connector" or
            tree.cell(DSIM + "/ports/port@0", "reg") != 0 or index != 0 or
            dphy != "/dphy_m4s4_dsim0@19460000" or tree.cell(dphy, "#phy-cells") != 1 or
            tree.text(dphy, "compatible") != "samsung,mipi-phy-m4m4" or
            tree.resolve(tree.cell(src, "remote-endpoint")) != dst or
            tree.resolve(tree.cell(dst, "remote-endpoint")) != src):
        raise ValueError("inconsistent DSIM0 connector or PHY")
    for node in (DSIM, CONNECTOR, CONNECTOR + "/panel@0", dphy, src, dst, DSIM + "/ports",
                 DSIM + "/ports/port@0", CONNECTOR + "/port"):
        if tree.prop(node, "status", optional=True) not in (None, b"okay\0", b"ok\0"):
            raise ValueError("inactive factory display node")
    return dict(reciprocal_dsim0_connector=True, dphy0_link=True, dt_max_win=tree.cell(DECON, "max_win"))


def factory(path, library):
    trees, kernel, vendor, layout = cp4a.factory(path, library)
    result, release, notes = display.module_evidence(kernel, vendor, refresh=True)
    profile = uefi.display_profile()
    views = []
    for i, raw in enumerate(trees):
        tree = inventory.Tree.standalone(library, raw)
        stallion.validate(tree, i)
        uefi.check_tree(tree, profile)
        views.append(dict(route=route(tree), refresh=refresh_profile(tree), display=uefi.stock_display_handoff(tree),
                          controllers_have_region=display.tree_links(tree),
                          uart=uart.stock_tree(tree), typec=typec.profile(tree)))
    if len(views) != 4 or any(view != views[0] for view in views):
        raise ValueError("CP4A MP display or serial profiles disagree")
    args = {name: layout[name]["console_args"] for name in ("boot.img", *cp4a.ORDER)}
    return dict(mp_trees=len(views), common=views[0], boot_arguments=args, modules=result), release, notes


# Match one complete, ordered sequence in a known ABL capture. Do not save
# raw lines, panel IDs or text fragments from a device in the JSON report.
EVENTS = (
    ("DSIM", "use panel ", "use panel google-staea for dsim0"),
    ("DSIM", "dsim_init -: set ", "dsim_init -: set dsim0 driver as primary."),
    ("DECON", "decon-int:", "decon-int: max win6, command mode, hw trigger"),
    ("DECON", "single ", "single dsi mode"),
    ("decon0", "sel(", "sel(0x0) OFIFO.0 - dsim0 - google-staea"),
    ("DECON", "Display 1st window", None),
    ("DECON", "decon0 registered", "decon0 registered successfully"),
    ("AND", "console is ", "console is disabled"),
)
WINDOW = re.compile(r"Display 1st window\(([0-9]{1,2})\) xres\(([0-9]{1,5})\) yres\(([0-9]{1,5})\) "
                    r"win_start_pos\(([0-9a-f]{1,8})\) win_end_pos\(([0-9a-f]{1,8})\)")


def abl_route(raw):
    if not 0 < len(raw) <= console.LIMIT:
        raise ValueError("invalid console extent")
    width, height, _ = uefi.display_profile()
    step = 0
    for line in raw.decode("ascii", errors="replace").splitlines(keepends=True):
        for i, (tag, prefix, expected) in enumerate(EVENTS):
            key = "[" + tag + "] " + prefix
            if key not in line:
                continue
            match = re.fullmatch(r"\[ *[0-9]+\.[0-9]+\] \[I\] \[" + tag + r"\] (.+?)\r?\n", line)
            if i != step or not match or not match[1].startswith(prefix):
                raise ValueError("ambiguous or incomplete ABL display sequence")
            if expected is None:
                win = WINDOW.fullmatch(match[1])
                # Compare inclusive end coordinates. Neither field is an address.
                if (not win or int(win[1]) >= 6 or (int(win[2]), int(win[3])) != (width, height)
                        or int(win[4], 16) != 0 or int(win[5], 16) != ((height-1) << 16 | (width-1))):
                    raise ValueError("inconsistent ABL display rectangle")
            elif match[1] != expected:
                raise ValueError("unexpected ABL routing or console selection")
            step += 1
    if step != len(EVENTS):
        raise ValueError("incomplete ABL route")
    return dict(staea_via_dsim0=True, decon0_registration_reported=True, command_mode=True,
                hardware_trigger=True, full_window_matches_profile=True, console_disabled_notice=True,
                framebuffer_address_verified=False, early_scanout_verified=False)


def usb(previous, release, notes):
    target = phone_review.usb_target()
    read = phone_review.usb_reader(target)
    slot = console.identity(read)
    raw = console.read_console(target)
    summary = console.summarize(raw, read("ls", "-1", "/proc/device-tree").splitlines(), previous)
    if (summary["same_console_as_baseline"] is not True or summary["stock_length_matches"] is not True
            or summary["vm_node_present"] or summary["vm_console_marker_present"]):
        raise ValueError("unmatched CP4A baseline, review the new record separately")
    abl = abl_route(raw)
    modules = display.live_modules(read, lambda path: phone_review.reg(path, target), release, notes)
    modules["refresh"] = refresh_bindings(read)
    serial = uart.android(read)
    connector = typec.android(read)
    if (slot != console.identity(read) or console.read_console(target) != raw
            or target != phone_review.usb_target()):
        raise ValueError("changed USB session or record")
    return dict(existing_capture=abl, same_console_as_baseline=True, fresh_boot_proven=False,
                android_display=modules, android_uart=serial, android_typec=connector)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--usb", action="store_true")
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if args.usb != bool(args.baseline):
        parser.error("use --usb and --baseline together for a read-only comparison")
    try:
        factory_result, release, notes = factory(args.archive, args.libfdt)
        report = dict(factory=factory_result, early_scanout_verified=False,
                      external_uart_verified=False, physical_boot_ready=False)
        if args.usb:
            previous = json.loads(args.baseline.read_text(encoding="utf-8-sig"))
            report["comparison"] = usb(previous, release, notes)
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, ImportError, subprocess.SubprocessError, zipfile.BadZipFile):
        parser.exit(1, "CP4A output evidence unavailable or inconsistent. No boot authorized.\n")
