"""Build the unsigned Pixel 10a MP board subset used by the XNU S5400 worker."""
import argparse
import ctypes
from pathlib import Path
import struct
import sys

if __package__:
    from . import adt
else:
    import adt

CPU_REGS = tuple(range(0, 0x800, 0x100))
TIMER_HZ = 24576000
GIC = [(0x10400000, 0x10000), (0x10440000, 0x200000)]
PROFILE = adt.PROFILES["stallion"]


def validate(tree, seq):
    """Check every platform constant against the same merged DT as the modem."""
    def require(value, expected, label):
        if value != expected:
            raise ValueError(f"stock DTB {seq} differs from stallion in {label}")

    require(tree.text("/", "compatible"), "google,ZUMA PRO STALLION\0google,ZUMA PRO", "board")
    require(tree.cell("/cpus", "#address-cells"), 2, "CPU address width")
    require(tree.cell("/cpus", "#size-cells"), 0, "CPU size width")
    lib = tree.lib
    lib.fdt_get_name.restype = ctypes.c_char_p
    off = lib.fdt_first_subnode(tree.buf, lib.fdt_path_offset(tree.buf, b"/cpus"))
    regs = []
    while off >= 0:
        name = lib.fdt_get_name(tree.buf, off, None)
        if not name:
            raise ValueError(f"stock DTB {seq} contains an unnamed CPU child")
        path = "/cpus/" + name.decode("ascii")
        if tree.prop(path, "device_type", optional=True) == b"cpu\0":
            require(tree.text(path, "compatible"), "arm,armv9.2", path)
            require(tree.text(path, "enable-method"), "psci", path)
            reg = tree.prop(path, "reg")
            require(len(reg), 8, path)
            regs.append(int.from_bytes(reg, "big"))
        off = lib.fdt_next_subnode(tree.buf, off)
    require(off, -1, "CPU enumeration")
    require(tuple(sorted(regs)), CPU_REGS, "MPIDRs")
    require(tree.text("/psci", "compatible"), "arm,psci-1.0", "PSCI")
    require(tree.text("/psci", "method"), "smc", "PSCI method")
    require(tree.cell("/timer", "clock-frequency"), TIMER_HZ, "timer")
    parent = tree.cell("/", "interrupt-parent")
    gic = tree.resolve(parent)
    require(tree.text(gic, "compatible"), "arm,gic-v3", "GIC")
    require(tree.cell(gic, "#interrupt-cells"), 4, "GIC interrupt format")
    require(tree.windows(gic), [(hex(a), hex(n)) for a, n in GIC], "GIC ranges")
    for path in ("/pcie@12100000", "/sysmmu@12060000"):
        override = tree.prop(path, "interrupt-parent", optional=True)
        if override is not None:
            require(override, struct.pack(">I", parent), path)
    require(tree.text("/sysmmu@12060000", "compatible"), "samsung,pcie-sysmmu", "SysMMU")


def build(*, managed=False):
    def word(value):
        return struct.pack("<I", value)

    def node(name, props, children=()):
        return adt.encode({b"name": name + b"\0", **props}, children)

    def reg(windows):
        return b"".join(struct.pack("<QQ", base - adt.IO_BASE, size) for base, size in windows)

    cpus = [node(f"cpu{i}".encode(), {
        b"device_type": b"cpu\0", b"compatible": b"arm,armv9.2\0",
        b"state": b"waiting\0" if i else b"running\0",
        b"reg": word(mpidr), b"timebase-frequency": word(TIMER_HZ),
    }) for i, mpidr in enumerate(CPU_REGS)]
    intc = node(b"intc", {b"compatible": b"arm,gic-v3\0", b"reg": reg(GIC)})
    mmu = node(b"pcie-sysmmu", {
        b"compatible": b"samsung,pcie-sysmmu\0",
        b"reg": reg([tuple(int(x, 16) for x in PROFILE["sysmmu"])]),
        b"hsi-block": word(PROFILE["hsi_block"]),
        b"fault-spi": word(PROFILE["sysmmu_spi"][0]),
    })
    bus = node(b"arm-io", {b"ranges": adt.RANGES, b"#address-cells": word(2),
                           b"#size-cells": word(2)}, [intc, mmu])
    raw = node(b"device-tree", {b"compatible": b"google,stallion\0google,zumapro\0"}, [
        node(b"cpus", {}, cpus),
        node(b"psci", {b"compatible": b"arm,psci-1.0\0", b"method": b"smc\0"}),
        bus,
    ])
    return adt.augment(raw, "stallion", managed=managed)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--board-managed", action="store_true", help="enable explicit board startup")
    args = cli.parse_args()
    try:
        data = build(managed=args.board_managed)
        with args.output.open("xb") as stream:
            stream.write(data)
        print(f"{args.output} ({len(data)} bytes, managed={args.board_managed})")
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
