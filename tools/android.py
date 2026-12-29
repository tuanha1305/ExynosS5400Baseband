"""Read the Android PCIe baseline over ADB without installing software."""
import json
from pathlib import Path
import re
import subprocess
import sys

PROFILES = json.loads((Path(__file__).resolve().parents[1] / "boards/mp.json").read_text())
BDF = r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]"
PCI = "/sys/bus/pci/devices"


def adb(*args):
    proc = subprocess.run(["adb", "shell", *args], capture_output=True, timeout=10)
    if proc.returncode:
        raise ValueError("ADB read failed for " + args[0] + ". Check device selection and sysfs access.")
    return proc.stdout.decode("ascii").strip()


def collect(read):
    name = read("getprop", "ro.product.device")
    if name not in PROFILES:
        raise ValueError("expected a Pixel 10a or Pixel 9 Pro XL")
    profile = PROFILES[name]
    model = read("cat", "/sys/firmware/devicetree/base/model").rstrip("\0")
    if model != profile["model"]:
        raise ValueError("production overlay model did not match")
    root = profile["pcie_windows"]["elbi"][0][2:] + ".pcie"
    candidates = []
    for address in read("ls", "-1", PCI).splitlines():
        if not re.fullmatch(BDF, address):
            continue
        node = PCI + "/" + address
        path = read("readlink", "-f", node)
        if re.search(r"/" + re.escape(root) + r"/pci[0-9a-f]{4}:[0-9a-f]{2}/" +
                     BDF + "/" + re.escape(address) + "$", path) and address.endswith(":00.0"):
            candidates.append(node)
    if len(candidates) != 1:
        raise ValueError("no unique direct function 0 under the expected CP root port")
    node, = candidates
    fields = {}
    for key, pattern in (("vendor", r"0x[0-9a-f]{4}"), ("device", r"0x[0-9a-f]{4}"),
                         ("class", r"0x[0-9a-f]{6}"), ("current_link_width", r"[12]"),
                         ("current_link_speed", r"[0-9]+(?:\.[0-9]+)? GT/s(?: PCIe)?")):
        value = read("cat", node + "/" + key)
        if not re.fullmatch(pattern, value):
            raise ValueError("missing or invalid " + key)
        fields[key] = value
    if fields["vendor"] != "0x144d":
        raise ValueError("unexpected PCI vendor on CP channel")
    return {"board": name, "source": "Android sysfs", "candidate": fields}


if __name__ == "__main__":
    try:
        print(json.dumps(collect(adb), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
