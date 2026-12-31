import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import handoff_tree as tree, ram


def reg(addr, size):
    return struct.pack(">QI", addr, size)


class HandoffTreeTest(unittest.TestCase):
    def setUp(self):
        self.nodes = {"/": ["chosen", "reserved-memory", "timer", "uvm-private"],
                      tree.RESERVED: [], "/chosen": []}
        self.props = {
            ("/", "compatible"): b"google,ZUMA PRO STALLION\0google,ZUMA PRO\0",
            ("/", "model"): b"ZUMA PRO STALLION MP on ZUMA PRO\0",
            (tree.RESERVED, "ranges"): b"",
            ("/chosen", "linux,initrd-start"): struct.pack(">Q", 0x84000000),
            ("/chosen", "linux,initrd-end"): struct.pack(">Q", 0x84100000),
        }
        for base in ram.BANKS:
            name = f"memory@{base:x}"
            self.nodes["/"].append(name)
            self.props["/" + name, "device_type"] = b"memory\0"
            self.props["/" + name, "reg"] = reg(base, ram.BANK_BYTES)
        for i, name in enumerate(sorted(ram.EXTRA)):
            self.nodes[tree.RESERVED].append(name)
            path = tree.RESERVED + "/" + name
            self.props[path, "reg"] = (reg(0xf8800000, 4 << 20) if name.startswith("abl@")
                                       else reg(0x900000000 + i * 0x2000, 4096))
            self.props[path, "no-map"] = b""
        self.mock = Mock()
        self.mock.text.side_effect = lambda p, k: {"compatible": "samsung,exynos-decon",
                                                  "label": "google-staea"}[k]
        self.mock.children.side_effect = lambda p: [p.rstrip("/") + "/" + n for n in self.nodes[p]]
        self.mock.cell.side_effect = lambda p, k: {"#address-cells": 2, "#size-cells": 1}[k]
        self.mock.prop.side_effect = lambda p, k, optional=False: self.props.get((p, k))
        self.mock.lib.fdt_num_mem_rsv.return_value = 0

    def result(self):
        with patch.object(tree.uefi, "check_tree"):
            return tree.inspect_tree(self.mock)

    def test_sanitized_summary_never_confirms_boot(self):
        report = self.result()
        self.assertEqual(report["reported_banks"], 4)
        self.assertEqual(report["extra_no_map"], 4)
        self.assertEqual(report["initrd_bounds"], "within_inferred_bank")
        self.assertTrue(report["vm_marker_present"])
        self.assertNotIn("private", json.dumps(report))
        for key in ("provenance_verified", "kernel_placement_verified", "post_fixup_verified",
                    "ownership_verified", "physical_boot_ready"):
            self.assertFalse(report[key])

    def test_grouped_reg_and_duplicate_across_nodes(self):
        first = ("/memory@80000000", "reg")
        rows = [reg(base, ram.BANK_BYTES) for base in ram.BANKS]
        grouped = b"".join(rows)
        self.props[first] = grouped
        with self.assertRaisesRegex(ValueError, "memory bank"):
            self.result()
        self.nodes["/"] = [n for n in self.nodes["/"] if not n.startswith("memory@") or n == first[0][1:]]
        report = self.result()
        self.assertEqual(report["reported_banks"], 4)
        self.assertFalse(report["ownership_verified"])
        self.assertFalse(report["physical_boot_ready"])
        for raw in (grouped[:-1], rows[0] * 2, rows[1] + rows[0], grouped + rows[0],
                    rows[0] + reg(ram.BANKS[1], 4096), rows[0] + reg(0, ram.BANK_BYTES)):
            with self.subTest(raw=raw), patch.dict(self.props, {first: raw}):
                with self.assertRaisesRegex(ValueError, "memory bank"):
                    self.result()

    def test_table_conflict_and_missing_bounds(self):
        with patch.object(tree, "reservations", return_value=[(0x84000000, 0x84001000)]):
            self.assertEqual(self.result()["initrd_bounds"], "reservation_intersection_needs_review")
        del self.props["/chosen", "linux,initrd-start"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.result()
        del self.props["/chosen", "linux,initrd-end"]
        self.assertEqual(self.result()["initrd_bounds"], "absent")

    def test_wrong_board_disabled_bank_and_invalid_reservations(self):
        for node, key, data in (("/", "model", b"OTHER\0"), ("/memory@80000000", "status", b"disabled\0"),
                                ("/memory@80000000", "reg", b""), (tree.RESERVED, "ranges", b"x"),
                                (tree.RESERVED + "/sec_pt", "no-map", None),
                                (tree.RESERVED + "/abl@f8800000", "reg", reg(0xf8800000, 4096)),
                                (tree.RESERVED + "/sec_dram", "reg", reg(0x900006000, 4096))):
            with self.subTest(node=node), patch.dict(self.props, {(node, key): data}), self.assertRaises(ValueError):
                self.result()
        self.nodes["/"].append("chosen")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.result()

    def test_abl_unit_address_must_match(self):
        for name in ("abl", "abl@f8700000"):
            with self.subTest(name=name), patch.dict(self.nodes, {tree.RESERVED: [name]}):
                with self.assertRaisesRegex(ValueError, "ABL unit"):
                    self.result()

    def test_file_boundaries_rejected_before_libfdt(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input"
            for data in (b"", bytes(tree.MAX_DTB + 1), struct.pack(">II", 0xd00dfeed, 40) + bytes(33)):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    tree.inspect(path, "no-library")
