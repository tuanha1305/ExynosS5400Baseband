"""Add a board-specific S5400 node to an unsigned UniXNU Apple device tree."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
PROFILES = json.loads((ROOT / "boards/mp.json").read_text())
IO_BASE, IO_SIZE = 0x10000000, 0x10000000
RANGES = struct.pack("<QQQ", 0, IO_BASE, IO_SIZE)
MAX_TREE = 16 << 20


@dataclass
class Entry:
    start: int
    end: int
    props: dict
    children: dict


def parse(data):
    """Parse the unflagged little-endian format emitted by make-komodo-adt."""
    def entry(pos, depth):
        if depth > 32 or pos + 8 > len(data):
            raise ValueError("truncated or excessively nested ADT")
        start = pos
        count, children = struct.unpack_from("<II", data, pos)
        pos += 8
        props = {}
        for _ in range(count):
            if pos + 36 > len(data):
                raise ValueError("truncated property")
            name, size = struct.unpack_from("<32sI", data, pos)
            pos += 36
            key, nul, padding = name.partition(b"\0")
            if not key or not nul or any(padding) or key in props or pos + size > len(data):
                raise ValueError("unsupported ADT property")
            props[key] = data[pos:pos + size]
            pos += (size + 3) & ~3
        name = props.get(b"name", b"")
        if len(name) < 2 or name[-1:] != b"\0" or b"\0" in name[:-1]:
            raise ValueError("missing or ambiguous node name")
        result = Entry(start, pos, props, {})
        for _ in range(children):
            child_name, child = entry(result.end, depth + 1)
            if child_name in result.children:
                raise ValueError("duplicate ADT node")
            result.children[child_name] = child
            result.end = child.end
        return name[:-1], result

    if len(data) > MAX_TREE:
        raise ValueError("tree too large")
    name, root = entry(0, 0)
    if name != b"device-tree" or root.end != len(data):
        raise ValueError("expected a raw UniXNU ADT")
    return root


def describe(board, *, managed=False):
    b = PROFILES[board]
    windows = b["pcie_windows"]

    def pair(key):
        return tuple(int(v, 16) for v in windows[key])

    reg = bytearray()
    for key in ("elbi", "dbi"):
        addr, size = pair(key)
        if not IO_BASE <= addr < addr + size <= IO_BASE + IO_SIZE:
            raise ValueError("resource outside arm-io bus")
        reg.extend(struct.pack("<QQ", addr - IO_BASE, size))
    pins = ("ap2cp_cp_pwr_on", "ap2cp_partial_rst_n", "cp2ap_wake_up", "perst_n")
    gpio_pages = [int(b["pinctrl"][b["gpio"][k][0].rsplit("/", 1)[0]][0], 16) for k in pins]
    props = {
        b"name": b"s5400\0", b"compatible": b"google,zumapro-s5400\0",
        b"status": b"okay\0" if managed else b"disabled\0",
        b"dtbo-id": struct.pack("<I", int(b["dtbo_id"], 16)),
        b"dtbo-rev": struct.pack("<I", int(b["dtbo_rev"], 16)),
        b"pcie-channel": struct.pack("<I", b["pcie_channel"]),
        b"gpio-pages": struct.pack("<4Q", *gpio_pages),
        b"msi-spi": struct.pack("<I", b["pcie_spi"][1]),
        b"pmu-offset": struct.pack("<I", int(b["pcie_pmu_offset"], 16)),
        b"reg": bytes(reg),
        # The PCI aperture is outside arm-io. Keep its AP physical address.
        b"cfg0-physical": struct.pack("<QQ", *pair("config")),
    }
    for name, region in (("pmu", b["pcie_pmu"]), ("sysreg", windows["sysreg"]),
                       ("phy", windows["phy"]), ("pcs", windows["pcs"]),
                       ("soc", windows["soc"]), ("udbg", windows["udbg"]),
                       ("pcie-memory", b["pcie_memory"]), ("sysmmu", b["sysmmu"]),
                       ("ipc", b["regions"]["ipc"]), ("msi", b["regions"]["msi"]),
                       ("uplink", b["regions"]["pktproc_ul"]), ("voice", b["regions"]["vss_aoc"]),
                       ("gnss", b["regions"]["gnss_fw"]),
                       ("dl-control", [b["regions"]["pktproc"][0], b["downlink_static_size"]])):
        props[name.encode() + b"-physical"] = struct.pack("<QQ", *(int(v, 16) for v in region))
    return props


def encode(props, children=()):
    node = bytearray(struct.pack("<II", len(props), len(children)))
    for key, value in props.items():
        node.extend(struct.pack("<32sI", key, len(value)))
        node.extend(value)
        node.extend(bytes(-len(value) % 4))
    return bytes(node) + b"".join(children)


def augment(data, board, *, managed=False):
    root = parse(data)
    expected = b"google," + board.encode("ascii") + b"\0google,zumapro\0"
    if root.props.get(b"compatible") != expected:
        raise ValueError("board and source ADT disagree")
    bus = root.children.get(b"arm-io")
    if (not bus or bus.props.get(b"ranges") != RANGES or
            any(bus.props.get(prop) != struct.pack("<I", 2)
                for prop in (b"#address-cells", b"#size-cells"))):
        raise ValueError("unexpected arm-io layout")
    props = describe(board, managed=managed)
    if b"s5400" in bus.children:
        raise ValueError("S5400 already described")
    for child in bus.children.values():
        regs = child.props.get(b"reg", b"")
        if len(regs) % 16:
            raise ValueError("malformed arm-io resource")
        for a, size in struct.iter_unpack("<QQ", regs):
            if not size or a + size > IO_SIZE:
                raise ValueError("invalid arm-io resource")
            for lo, length in struct.iter_unpack("<QQ", props[b"reg"]):
                if a < lo + length and a + size > lo:
                    raise ValueError("another arm-io device owns this range")
    result = bytearray(data)
    struct.pack_into("<I", result, bus.start + 4, len(bus.children) + 1)
    result[bus.end:bus.end] = encode(props)
    output = bytes(result)
    if parse(output).children[b"arm-io"].children[b"s5400"].props != props:
        raise ValueError("failed ADT readback")
    return output


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--board", choices=PROFILES.keys(), required=True)
    cli.add_argument("--board-managed", action="store_true",
                     help="enable the explicit board entry for a host with reserved CP resources")
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    try:
        with args.source.open("rb") as src:
            result = augment(src.read(MAX_TREE + 1), args.board, managed=args.board_managed)
        with args.output.open("xb") as dst:
            dst.write(result)
        status = "okay" if args.board_managed else "disabled"
        print(f"{args.board} /arm-io/s5400 {status}, {len(result)} bytes")
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
