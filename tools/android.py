"""Read the Android PCIe baseline over ADB without installing software."""
import argparse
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


def collect(read, bindings_only=False):
    name = read("getprop", "ro.product.device")
    if name not in PROFILES:
        raise ValueError("expected a Pixel 10a or Pixel 9 Pro XL")
    profile = PROFILES[name]
    if bindings_only:
        if (read("getprop", "ro.board.platform") != "zumapro" or
                read("getprop", "ro.boot.hardware.revision") != "MP1.0"):
            raise ValueError("expected a zumapro production board (MP1.0)")
    else:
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
    if bindings_only:
        return bindings(read, name, node, root, profile)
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


def bindings(read, name, endpoint, root, profile):
    """Match public symlinks on production builds that restrict PCI attributes."""
    mmu = profile["sysmmu"][0][2:] + ".sysmmu"
    platform = "/sys/bus/platform/devices/"
    expected = {
        endpoint + "/driver": "/sys/bus/pci/drivers/s51xx",
        endpoint + "/driver/module": "/sys/module/cpif",
        platform + root + "/driver": "/sys/bus/platform/drivers/exynos-pcie-rc",
        platform + mmu + "/driver": "/sys/bus/platform/drivers/pcie-sysmmu",
        platform + "cpif/driver": "/sys/bus/platform/drivers/cp_interface",
        platform + "cp_shmem/driver": "/sys/bus/platform/drivers/cp_shmem",
    }
    expected[platform + root + "/driver/module"] = "/sys/module/pcie_exynos_gs"
    expected[platform + mmu + "/driver/module"] = "/sys/module/exynos_pcie_iommu"
    suppliers = {"cpif": set(), root: set()}
    for role, driver, module in (("pmic", "cp_pmic_driver", "cp_pmic"),
                                  ("clock", "s5910_spmi_driver", "s5910")):
        unit = f'0-{profile["spmi"][role]["usid"]:02x}'
        path = "/sys/bus/spmi/devices/" + unit + "/driver"
        expected[path] = "/sys/bus/spmi/drivers/" + driver
        expected[path + "/module"] = "/sys/module/" + module
        suppliers["cpif"].add("supplier:spmi:" + unit)
    for key, (bank, _, _) in profile["gpio"].items():
        addr = bank.split("@")[1].split("/")[0].lower()
        suppliers[root if key == "perst_n" else "cpif"].add(f"supplier:platform:{addr}.pinctrl")
    for device, links in suppliers.items():
        if not links.issubset(read("ls", "-1", platform + device).splitlines()):
            raise ValueError("missing supplier for " + device)
    for path, target in expected.items():
        if read("readlink", "-f", path) != target:
            raise ValueError("unexpected binding at " + path)
    ports = ["/dev/umts_boot0"] + [f"/dev/umts_ipc{i}" for i in range(profile["fmt_channels"])]
    if sorted(read("ls", "-1", *ports).splitlines()) != sorted(ports):
        raise ValueError("incomplete CPIF device list")
    queues = []
    for queue in ("legacy", "pktproc", "pktproc_ul"):
        attrs = read("ls", "-1", platform + "cpif/" + queue).splitlines()
        if {"region", "status"}.issubset(attrs):
            queues.append(queue)
    net = read("ls", "-1", "/sys/class/net").splitlines()
    return {
        "source": "Android driver bindings only",
        "board": name, "revision": "MP1.0", "endpoint": endpoint.split("/")[-1],
        "suppliers": {k: sorted(v) for k, v in suppliers.items()},
        "bindings": expected, "ports": ports, "queue_interfaces": queues,
        "rmnet_count": sum(bool(re.fullmatch(r"rmnet[0-9]+", n)) for n in net),
        "unverified": ["DTBO identity", "PCI IDs and link", "IPC contents", "XNU"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings-only", action="store_true",
                        help="verify sysfs driver links without reading DT or PCI attributes")
    try:
        print(json.dumps(collect(adb, parser.parse_args().bindings_only), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
