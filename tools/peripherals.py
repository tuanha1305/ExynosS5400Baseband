"""Read-only Android bindings for the production Pixel 10a. No device nodes are opened."""
import argparse
import json
import re
import subprocess
import sys

if __package__:
    from . import android, firmware
else:
    import android
    import firmware

# bus, device, driver, optional module, device-tree path relative to /.
BINDINGS = {
    "ufs": ("platform", "13200000.ufs", "exynos-ufs", "ufs_exynos_gs", "ufs@13200000"),
    "display": ("platform", "19470000.drmdecon", "exynos-decon", "exynos_drm", "drmdecon@19470000"),
    "dsi": ("platform", "19440000.drmdsim", "exynos-dsim", "exynos_drm", "drmdsim@19440000"),
    "dphy": ("platform", "dphy_m4s4_dsim0@19460000", "exynos-mipi-phy", "phy_exynos_mipi_dsim",
             "dphy_m4s4_dsim0@19460000"),
    "panel": ("mipi-dsi", "19440000.drmdsim.0", "panel-gs-staea", "panel_gs_staea",
              "gs-drm-connector/panel@0"),
    "spi": ("platform", "111d0000.spi", "s3c64xx-spi", "spi_s3c64xx", "spi@111D0000"),
    "touch": ("spi", "spi20.0", "focal_ts", "focal_touch", "spi@111D0000/touchscreen@0"),
    "usb": ("platform", "11210000.usb", "exynos-dwc3", "dwc3_exynos_usb", "usb@11210000"),
    "dwc3": ("platform", "11210000.dwc3", "dwc3", None, "usb@11210000/dwc3"),
    "usb_phy": ("platform", "11100000.phy", "phy_exynos_usbdrd", "phy_exynos_usbdrd_eusb_super", "phy@11100000"),
}

SUPPLIERS = {
    "dsi": ("display", "dphy"),
    "dwc3": ("usb_phy",),
    "usb": ("usb_phy",),
}


def checked_bindings(read, roles):
    result = {}
    for role in roles:
        bus, device, driver, module, node = BINDINGS[role]
        path = f"/sys/bus/{bus}/devices/{device}"
        expected = {"driver": f"/sys/bus/{bus}/drivers/{driver}",
                    "of_node": "/sys/firmware/devicetree/base/" + node}
        if module:
            expected["driver/module"] = "/sys/module/" + module
        for link, target in expected.items():
            if read("readlink", "-f", path + "/" + link) != target:
                raise ValueError(f"unexpected {role} {link} binding")
        if role in SUPPLIERS:
            links = read("ls", "-1", path).splitlines()
            for supplier in SUPPLIERS[role]:
                if "supplier:platform:" + BINDINGS[supplier][1] not in links:
                    raise ValueError(f"missing {supplier} supplier for {role}")
        result[role] = dict(bus=bus, device=device, driver=driver, node="/" + node)
        if module:
            result[role]["module"] = module
    return result


def display_handoff(read):
    # The panel family is public board metadata. Never record the panel suffix.
    checked_bindings(read, ("display", "dsi", "dphy", "panel"))
    panel = read("getprop", "ro.boot.primary_panel_drv")
    if not re.fullmatch(r"panel-google-staea(?:\.[0-9a-fA-F]+)?", panel):
        raise ValueError("unexpected boot panel family")
    props = set(read("ls", "-1", "/proc/device-tree/" + BINDINGS["display"][4]).splitlines())
    if not {"reg", "compatible", "decon,id"} <= props:
        raise ValueError("incomplete DECON property listing")
    return {"panel_family_matches": True, "display_bindings_match": True,
            "decon_memory_region_present": "memory-region" in props,
            "early_scanout_verified": False}


def collect(read):
    for key, value in (("ro.product.device", "stallion"), ("ro.board.platform", "zumapro"),
                       ("ro.boot.hardware.revision", "MP1.0"), ("ro.boot.boot_devices", "13200000.ufs")):
        if read("getprop", key) != value:
            raise ValueError("unexpected production board property " + key)
    build = read("getprop", "ro.build.id")
    index = read("getprop", "ro.boot.dtbo_idx")
    if not re.fullmatch(r"[A-Z0-9.]+", build) or not re.fullmatch(r"[0-9]+", index):
        raise ValueError("missing build or ambiguous DTBO selection")
    result = checked_bindings(read, BINDINGS)

    touch = read("ls", "-1", "/sys/bus/spi/devices/spi20.0/input")
    if not any(re.fullmatch(r"input[0-9]+", name) for name in touch.splitlines()):
        raise ValueError("no input device under the touch controller")
    size = re.search(r"^Physical size: ([0-9]+)x([0-9]+)$", read("wm", "size"), re.M)
    if not size:
        raise ValueError("missing physical display dimensions")
    return {
        "board": "stallion", "revision": "MP1.0", "build": build, "dtbo_index": int(index),
        "source": "Android sysfs links and public properties",
        "matches_reference_build_id": any(build == key for key, _ in firmware.FACTORIES.values()),
        "display_pixels": [int(n) for n in size.groups()],
        "bindings": result, "suppliers": SUPPLIERS,
        "unverified": ["factory image", "DTBO identity", "register contents", "XNU hardware support"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(json.dumps(collect(android.adb), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
