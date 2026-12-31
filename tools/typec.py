"""Inspect USB-C controller metadata. No I2C transfers, role changes or serial I/O."""
import argparse
import json
from pathlib import Path
import re

if __package__:
    from . import inventory
else:
    import inventory

CONTROLLER = "/hsi2c@108D0000/max77759tcpc@25"
DRIVER = "/sys/bus/i2c/drivers/max77759tcpc"
MODULE = "/sys/module/tcpci_max77759"
PARAMETER = MODULE + "/parameters/conf_sbu"
MODE = "dumpsys usb | grep -E '^[[:space:]]+current_mode='"


def profile(tree):
    node = CONTROLLER
    connector = node + "/connector"
    if (tree.text(node, "compatible") != "max77759tcpc" or tree.cell(node, "reg") != 0x25 or
            tree.text(node, "status") != "okay" or tree.resolve(tree.cell(node, "conn")) != connector or
            tree.text(connector, "compatible") != "usb-c-connector" or
            tree.text(connector, "data-role") != "dual" or tree.text(connector, "power-role") != "dual" or
            tree.cell(node, "svid") != 0xff01 or
            tree.cell(connector + "/altmodes/displayport", "svid") != 0xff01):
        raise ValueError("unexpected USB-C controller or connector")
    for path, prop in ((node, "mode-switch"), (node, "orientation-switch"), (connector, "usb-role-switch")):
        if tree.prop(path, prop) != b"":
            raise ValueError("unexpected USB-C switch metadata")
    for i in (0, 1):
        suffix = f"/ports/port@{i}"
        for src, dst in ((node, connector), (connector, node)):
            endpoint = src + suffix + "/endpoint"
            if (tree.cell(src + suffix, "reg") != i or
                    tree.resolve(tree.cell(endpoint, "remote-endpoint")) != dst + suffix + "/endpoint"):
                raise ValueError("USB-C endpoint graph mismatch")
    return {"compatible": "max77759tcpc", "dual_role": True, "displayport_described": True,
            "reciprocal_port_pairs": 2, "uart_routing_verified": False}


def android(read):
    # Bus numbering can change. Select by address within this driver, then
    # require the OF path and driver links to agree with the pinned tree.
    matches = [name for name in read("ls", "-1", DRIVER).splitlines()
               if re.fullmatch(r"[0-9]+-0025", name)]
    if len(matches) != 1:
        raise ValueError("expected a single bound Type-C controller")
    path = "/sys/bus/i2c/devices/" + matches[0]
    for name, expected in (("driver", DRIVER), ("driver/module", MODULE),
                           ("of_node", "/sys/firmware/devicetree/base" + CONTROLLER)):
        if read("readlink", "-f", path + "/" + name) != expected:
            raise ValueError("unexpected Type-C driver or DT binding")
    mode = read(MODE).strip()
    if mode not in ("current_mode=ufp", "current_mode=dfp", "current_mode=none",
                    "current_mode=debug_acc", "current_mode=audio_acc"):
        mode = "current_mode=unknown"
    try:
        flag = read("cat", PARAMETER)
    except PermissionError:
        flag = "unreadable"
    return {"bindings_match": True, "android_mode": mode.split("=")[1],
            "driver_conf_sbu": flag if flag in ("Y", "N", "0", "1", "unreadable") else "unknown",
            "uart_routing_verified": False, "signalling_voltage_verified": False,
            "external_capture_verified": False}


def references(folder, library):
    results = {}
    for board, (prefix, ident, sha) in inventory.TARGETS.items():
        base = inventory.checked(folder / (prefix + "-zumapro-a1-ipop.dtb"), inventory.BASE)
        table = inventory.checked(folder / (prefix + "-dtbo.img"), sha)
        tree = inventory.Tree(library, base, inventory.select_overlay(table, ident))
        results[board] = profile(tree)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    try:
        print(json.dumps(references(args.inputs, args.libfdt), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
