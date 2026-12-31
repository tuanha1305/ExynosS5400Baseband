"""Reproduce the two MP inventories from pinned, local GrapheneOS inputs."""
import argparse
import ctypes as c
import hashlib
import json
from pathlib import Path
import struct

BASE = "6c6b4afae6e6724fd6a6a039b6842364378155652ba4fd4d824cbb5a065153da"
# File prefix, overlay ID, SHA256 of the complete Android DT table.
TARGETS = {
    "stallion": ("stallion", 0x61306, "ffde82240d2e2a5a089eb7075e4113a3abc4473b6ba82b7056b2a7a0515f50cc"),
    "komodo": ("caimito", 0x60806, "2c219d6a445455bdee5638dcf00257138eaf9817562a018e810d166d4f316418"),
}


def checked(path, sha):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"unexpected SHA256 for {path}")
    return data


def select_overlay(image, board_id, *, expected_index=None):
    if len(image) < 32:
        raise ValueError("truncated Android DT table")
    magic, size, header, stride, count, start, _, version = struct.unpack_from(">8I", image)
    if (magic, size, header, stride, version) != (0xd7b7ab1e, len(image), 32, 32, 0):
        raise ValueError("unsupported Android DT table")
    end = start + count * stride
    if start < header or end > size:
        raise ValueError("invalid entry table")
    matches = []
    for pos in range(start, end, stride):
        length, offset, ident, rev = struct.unpack_from(">4I", image, pos)
        if ident == board_id and rev == 0x10000:
            if expected_index is not None and (pos - start) // stride != expected_index:
                raise ValueError("selected DTBO index does not match the production board")
            if offset < end or not length or offset + length > size:
                raise ValueError("invalid overlay bounds")
            matches.append(image[offset:offset + length])
    if len(matches) != 1:
        raise ValueError("expected a unique production overlay")
    return matches[0]


class Tree:
    @classmethod
    def standalone(cls, library, data):
        """Read a complete, unmodified DTB with no overlay or trailing data."""
        if len(data) < 40 or struct.unpack_from(">II", data) != (0xd00dfeed, len(data)):
            raise ValueError("invalid standalone DTB extent")
        tree = cls.__new__(cls)
        tree.lib = c.CDLL(library)
        tree.lib.fdt_getprop.restype = c.c_void_p
        tree.buf = c.create_string_buffer(data, len(data))
        if tree.lib.fdt_check_full(tree.buf, c.c_size_t(len(data))):
            raise ValueError("invalid standalone DTB")
        return tree

    def __init__(self, library, base, overlay):
        self.lib = c.CDLL(library)
        self.lib.fdt_getprop.restype = c.c_void_p
        self.buf = c.create_string_buffer(len(base) + 2 * len(overlay))
        if self.lib.fdt_open_into(base, self.buf, len(self.buf)):
            raise ValueError("invalid base DTB")
        if self.lib.fdt_overlay_apply(self.buf, c.create_string_buffer(overlay)):
            raise ValueError("failed to apply overlay")

    def children(self, path):
        self.lib.fdt_get_name.restype = c.c_char_p
        parent = self.lib.fdt_path_offset(self.buf, path.encode())
        if parent < 0:
            raise ValueError(f"missing {path}")
        off = self.lib.fdt_first_subnode(self.buf, parent)
        while off >= 0:
            name = self.lib.fdt_get_name(self.buf, off, None)
            if not name:
                raise ValueError(f"unnamed child of {path}")
            yield path.rstrip("/") + "/" + name.decode("ascii")
            off = self.lib.fdt_next_subnode(self.buf, off)
        if off != -1:
            raise ValueError(f"failed to enumerate {path}")

    def prop(self, path, key, *, optional=False):
        node = self.lib.fdt_path_offset(self.buf, path.encode())
        length = c.c_int()
        ptr = self.lib.fdt_getprop(self.buf, node, key.encode(), c.byref(length))
        if not ptr:
            if optional and length.value == -1:  # FDT_ERR_NOTFOUND
                return None
            raise ValueError(f"missing {path}:{key}")
        return c.string_at(ptr, length.value)

    def text(self, path, key):
        return self.prop(path, key).rstrip(b"\0").decode("ascii")

    def cells(self, path, key):
        return [v for v, in struct.iter_unpack(">I", self.prop(path, key))]

    def cell(self, path, key):
        value, = self.cells(path, key)
        return value

    def resolve(self, phandle):
        node = self.lib.fdt_node_offset_by_phandle(self.buf, c.c_uint(phandle))
        buf = c.create_string_buffer(512)
        if node < 0 or self.lib.fdt_get_path(self.buf, node, buf, len(buf)):
            raise ValueError("invalid phandle")
        return buf.value.decode()

    def windows(self, path):
        return [(hex(addr), hex(length)) for addr, length in
                struct.iter_unpack(">QI", self.prop(path, "reg"))]


def inventory(tree, board, ident):
    cp, rc, mmu = "/cpif", "/pcie@12100000", "/sysmmu@12060000"
    model = tree.text("/", "model")
    if not model.startswith(f"ZUMA PRO {board.upper()} MP "):
        raise ValueError("wrong board model")
    for path in ("/", "/reserved-memory"):
        if (tree.cell(path, "#address-cells"), tree.cell(path, "#size-cells")) != (2, 1):
            raise ValueError("unsupported address encoding")
    for path, key, expected in (
        (cp, "mif,name", "s5400"), (cp, "mif,link_name", "PCIE"),
        (rc, "status", "okay"), (rc, "use-sysmmu", "true"),
        (mmu, "port-name", "PCIe_CH0"), (mmu, "status", "okay"),
    ):
        if tree.text(path, key) != expected:
            raise ValueError(f"unexpected {path}:{key}")
    if (tree.cell(cp, "mif,protocol"), tree.cell(cp, "pci_ch_num"), tree.cell(rc, "ch-num")) != (1, 0, 0):
        raise ValueError("expected SIT on PCIe channel zero")

    def interrupts(path):
        result = []
        for kind, irq, flags, affinity in struct.iter_unpack(">4I", tree.prop(path, "interrupts")):
            if (kind, flags, affinity) != (0, 4, 0):
                raise ValueError("unexpected GIC interrupt")
            result.append(irq)
        return result

    memory = {}
    for index, handle in enumerate(tree.cells("/cp_shmem", "memory-region")):
        node = tree.resolve(handle)
        if tree.cell(node, "rmem_index") != index:
            raise ValueError("reserved memory index mismatch")
        window, = tree.windows(node)
        memory[index] = window

    regions = {}
    for name in ("ipc", "gnss_fw", "msi", "pktproc", "pktproc_ul", "vss_aoc"):
        path = "/cp_shmem/regions/" + name
        base, size = memory[tree.cell(path, "region,rmem")]
        offset, length = (tree.cell(path, "region," + k) for k in ("offset", "size"))
        if not length or offset + length > int(size, 16):
            raise ValueError(f"out of bounds {path}")
        regions[name] = (hex(int(base, 16) + offset), hex(length))

    signals = {}
    for key in ("ap2cp_cp_pwr_on", "ap2cp_nreset_n", "ap2cp_wake_up",
                "cp2ap_wake_up", "cp2ap_phone_active", "cp2ap_cp_ps_hold",
                "ap2cp_partial_rst_n", "ap2cp_cp_wrst_n", "ap2cp_pm_wrst_n",
                "cp2ap_cp_wrst_n", "ap2cp_pda_active", "ap2cp_dump_noti"):
        handle, pin, flags = tree.cells(cp, "gpio_" + key)
        signals[key] = [tree.resolve(handle), pin, flags]

    space, pci_hi, pci_lo, cpu_hi, cpu_lo, size_hi, size_lo = tree.cells(rc, "ranges")
    if (space != 0x82000000 or pci_hi or cpu_hi or size_hi or pci_lo != cpu_lo
            or tree.cell(rc, "#address-cells") != 3 or tree.cell(rc, "#size-cells") != 2):
        raise ValueError("expected one identity-mapped PCI memory range")
    phandle, number, flags = tree.cells(rc, "gpios")
    signals["perst_n"] = [tree.resolve(phandle), number, flags]
    pmu = tree.resolve(tree.cell(rc, "samsung,syscon-phandle"))
    pmu_window, = tree.windows(pmu)
    if (tree.text(pmu, "compatible").split("\0")[0] != "samsung,gs101-pmu" or
            tree.cell(rc, "separated-msi") != 1 or tree.text(rc, "use-msi") != "true" or
            tree.text(rc, "support-msi64-addressing") != "false" or
            tree.text(rc, "use-cache-coherency") != "true"):
        raise ValueError("unsupported Tensor power, coherency or MSI configuration")
    controllers = {}
    for bank, _, _ in signals.values():
        path = bank.rsplit("/", 1)[0]
        if tree.text(path, "compatible") != "google,zumapro-pinctrl":
            raise ValueError("unsupported pin controller")
        controllers[path], = tree.windows(path)
    spmi = {}
    for name, prop, compat in (("pmic", "google,cp-pmic-spmi", "google,cp-pmic-spmi"),
                               ("clock", "google,clk-buffer", "google,s5910-spmi")):
        node = tree.resolve(tree.cell(cp, prop))
        usid, kind = tree.cells(node, "reg")
        if kind or tree.text(node, "compatible") != compat:
            raise ValueError(f"unexpected SPMI peripheral {node}")
        spmi[name] = {"node": node, "usid": usid}
    for key in ("offset_cmsg_offset", "legacy_raw_qos_head_tail_offset"):
        if tree.prop(cp, key, optional=True) is not None:
            raise ValueError(f"unexpected alternate control layout: {key}")
    fmt = "/cpif/iodevs/io_device_0"
    if tree.text(fmt, "iod,name") != "umts_ipc":
        raise ValueError("unexpected formatted IPC device")
    return {
        "model": model, "dtbo_id": hex(ident), "dtbo_rev": "0x10000",
        "spmi": spmi, "hsi_block": tree.cell(mmu, "hsi-block-num"),
        "downlink_static_size": hex(tree.cell(cp, "pktproc_dl_buff_rgn_offset")),
        "modem": tree.text(cp, "mif,name"), "protocol": "SIT",
        "pcie_channel": tree.cell(rc, "ch-num"),
        "pinctrl": controllers,
        "pcie_pmu": pmu_window, "pcie_pmu_offset": hex(tree.cell(rc, "pmu-offset")),
        "pcie_separated_msi": True, "pcie_coherent": True,
        "pcie_ip": hex(tree.cell(rc, "ip-ver")),
        "pcie_memory": [hex(cpu_lo), hex(size_lo)],
        "fixed_doorbell": hex(tree.cell(cp, "pci_db_addr")),
        "perst_delay_us": tree.cell(rc, "perst-delay-us"),
        "link_attrs": hex(tree.cell(cp, "mif,link_attrs")),
        "raw_buffer_offset": hex(tree.cell(cp, "legacy_raw_buffer_offset")),
        "ap2cp_message": tree.cell(cp, "mif,int_ap2cp_msg"),
        "ap2cp_ctrl": tree.cells(cp, "ap2cp_msg"),
        "cp2ap_ctrl": tree.cells(cp, "cp2ap_msg"),
        "raw_indices": hex(tree.cell(cp, "legacy_raw_head_tail_offset")),
        "pcie_max_speed": tree.cell(rc, "max-link-speed"),
        "pcie_lanes": tree.cell(rc, "num-lanes"),
        "pcie_windows": dict(zip(tree.text(rc, "reg-names").split("\0"), tree.windows(rc), strict=True)),
        "pcie_spi": interrupts(rc), "sysmmu": tree.windows(mmu)[0],
        "sysmmu_spi": interrupts(mmu), "gpio": signals,
        "regions": regions, "fmt_first_channel": tree.cell(fmt, "iod,ch"),
        "fmt_channels": tree.cell(fmt, "iod,ch_count"),
        "fmt": {k: hex(tree.cell(cp, "legacy_fmt_" + k)) for k in
                ("head_tail_offset", "buffer_offset", "txq_size", "rxq_size")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    args = parser.parse_args()
    results = {}
    for name, (prefix, ident, sha) in TARGETS.items():
        base = checked(args.inputs / (prefix + "-zumapro-a1-ipop.dtb"), BASE)
        image = checked(args.inputs / (prefix + "-dtbo.img"), sha)
        tree = Tree(args.libfdt, base, select_overlay(image, ident))
        results[name] = inventory(tree, name, ident)
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
