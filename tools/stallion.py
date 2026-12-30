"""Build the unsigned Pixel 10a MP board subset used by the XNU S5400 worker."""
import argparse
import json
from pathlib import Path
import struct
import sys

if __package__:
    from . import adt
else:
    import adt

CPU_REGS = tuple(range(0, 0x800, 0x100))
TIMER_HZ = 24576000
VIRTUAL_PPI = 11
UART = (0x10870000, 0x100)
UART_SPI = 641
GIC = [(0x10400000, 0x10000), (0x10440000, 0x200000)]
PROFILE = adt.PROFILES["stallion"]
MEMORY = adt.ROOT / "boards/stallion-memory.json"


def memory_profile(tree):
    """Retain fixed exclusions even for disabled nodes. Never assign dynamic pools."""
    if tree.lib.fdt_num_mem_rsv(tree.buf) != 0 or tree.prop("/reserved-memory", "ranges"):
        raise ValueError("unexpected FDT reservations or address translation")
    banks = [path for path in tree.children("/") if path.startswith("/memory@")]
    if banks != ["/memory@80000000"] or tree.text(banks[0], "device_type") != "memory":
        raise ValueError("unexpected memory nodes")
    fixed, dynamic = {}, {}
    for path in tree.children("/reserved-memory"):
        name = path.split("/")[-1]
        if name in fixed or name in dynamic:
            raise ValueError("duplicate memory reservation")
        if tree.prop(path, "reg", optional=True) is not None:
            pair, = tree.windows(path)
            fixed[name] = list(pair)
        else:
            dynamic[name] = hex(tree.cell(path, "size"))
    bank, = tree.windows(banks[0])
    return {"bank": list(bank), "fixed": fixed, "dynamic_sizes": dynamic}


def validate(tree, seq):
    """Check every platform constant against the same merged DT as the modem."""
    def require(value, expected, label):
        if value != expected:
            raise ValueError(f"stock DTB {seq} differs from stallion in {label}")

    require(memory_profile(tree), json.loads(MEMORY.read_text()), "DRAM and reservations")
    require(tree.text("/", "compatible"), "google,ZUMA PRO STALLION\0google,ZUMA PRO", "board")
    require(tree.cell("/cpus", "#address-cells"), 2, "CPU address width")
    require(tree.cell("/cpus", "#size-cells"), 0, "CPU size width")
    regs = []
    for path in tree.children("/cpus"):
        if tree.prop(path, "device_type", optional=True) == b"cpu\0":
            require(tree.text(path, "compatible"), "arm,armv9.2", path)
            require(tree.text(path, "enable-method"), "psci", path)
            reg = tree.prop(path, "reg")
            require(len(reg), 8, path)
            regs.append(int.from_bytes(reg, "big"))
    require(tuple(sorted(regs)), CPU_REGS, "MPIDRs")
    require(tree.text("/psci", "compatible"), "arm,psci-1.0", "PSCI")
    require(tree.text("/psci", "method"), "smc", "PSCI method")
    require(tree.cell("/timer", "clock-frequency"), TIMER_HZ, "timer")
    require(tree.text("/timer", "compatible"), "arm,armv8-timer", "timer type")
    require(tree.cells("/timer", "interrupts"),
            [v for ppi in (13, 14, VIRTUAL_PPI, 10) for v in (1, ppi, 0xff08, 0)],
            "architectural timer PPIs")
    uart = "/uart@10870000"
    require(tree.text(uart, "compatible"), "samsung,exynos-uart", uart)
    require(tree.text(uart, "status"), "okay", uart)
    require(tree.windows(uart), [(hex(UART[0]), hex(UART[1]))], "UART range")
    require(tree.cell(uart, "reg-io-width"), 4, "UART access width")
    require(tree.cells(uart, "interrupts"), [0, UART_SPI, 4, 0], "UART interrupt")
    parent = tree.cell("/", "interrupt-parent")
    gic = tree.resolve(parent)
    require(tree.text(gic, "compatible"), "arm,gic-v3", "GIC")
    require(tree.cell(gic, "#interrupt-cells"), 4, "GIC interrupt format")
    require(tree.windows(gic), [(hex(a), hex(n)) for a, n in GIC], "GIC ranges")
    for path in ("/pcie@12100000", "/sysmmu@12060000", "/timer", uart):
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
    uart = node(b"uart0", {
        b"compatible": b"samsung,exynos-uart\0", b"reg": reg([UART]),
        b"reg-io-width": word(4), b"uart-spi": word(UART_SPI),
    })
    timer = node(b"timer", {
        b"compatible": b"arm,armv8-timer\0", b"clock-frequency": word(TIMER_HZ),
        b"virtual-ppi": word(VIRTUAL_PPI),
    })
    bus = node(b"arm-io", {b"device_type": b"zumapro\0", b"ranges": adt.RANGES,
                           b"#address-cells": word(2),
                           b"#size-cells": word(2)}, [intc, mmu, uart])
    raw = node(b"device-tree", {b"compatible": b"google,stallion\0google,zumapro\0"}, [
        node(b"cpus", {}, cpus),
        node(b"psci", {b"compatible": b"arm,psci-1.0\0", b"method": b"smc\0"}),
        timer, bus,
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
