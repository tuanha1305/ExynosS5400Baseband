"""Synthetic DPP, DSC and VM screen evidence. No device or firmware used."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.test_cp4a_display import ROWS
from tools import cp4a_panel as panel, cp4a_scanout as scan, first_entry


def pipeline():
    rows = ROWS[:2] + [
        "[   1.000] [I] [DPP] dpp-0's attr is (0xdeadbeef)\r\n",
        "[   1.000] [I] [DPP] dpp(0) init resources.\r\n",
        "[   1.000] [I] [DPP] dpp_probe -: dpp0 is probed successfully\r\n",
    ] + ROWS[2:4] + [
        "[   1.000] [I] [decon0] d_path(0x1) DSCC DSC_ENC1 DSC_ENC0 OFIFO.0\r\n"
    ] + ROWS[4:]
    return "".join(rows).encode()


class Panel(unittest.TestCase):
    def test_dpp_does_not_establish_window_or_pixel_layout(self):
        for attr in (0xdeadbeef, 0x1234):
            report = panel.pipeline(pipeline(), attr)
            self.assertEqual(report["attr_numeric_match"], attr == 0xdeadbeef)
            self.assertTrue(report["dual_dsc_path_reported"])
            self.assertFalse(report["attr_semantics_verified"] or report["pixel_format_verified"]
                             or report["stride_verified"] or report["active_window_source_verified"])
            self.assertNotIn("deadbeef", str(report))

    def test_missing_ambiguous_and_out_of_order_events(self):
        trace = pipeline()
        for line in trace.splitlines(keepends=True):
            for replacement in (b"", line + line, line.replace(b"[I]", b"[E]")):
                with self.assertRaises(ValueError):
                    panel.pipeline(trace.replace(line, replacement), 0)
        for bad in (trace.replace(b"DSC_ENC1", b"DSC_ENC0"), trace.replace(b"dpp0", b"dpp1"),
                    trace.replace(b"0xdeadbeef", b"0x100000000"), trace.replace(b"dpp(0)", b"dpp(1)")):
            with self.assertRaises(ValueError):
                panel.pipeline(bad, 0)

    def test_advertised_modes_do_not_select_boot_refresh(self):
        text = "1080x2424x60@60\n1080x2424x120@120\n"
        self.assertFalse(panel.modes(text)["boot_refresh_verified"])
        for bad in ("", text * 2, text.replace("120", "90"), text.replace("1080", "1088")):
            with self.assertRaises(ValueError):
                panel.modes(bad)

    @patch.object(panel.display, "refresh_profile")
    @patch.object(panel.display, "route")
    def test_invalid_dpp_reference_port_or_memory_binding(self, *_):
        tree = Mock()
        tree.cells.return_value = list(range(1, 15))
        nodes = [panel.DPP] + [f"/source{i}" for i in range(1, 14)]
        tree.resolve.side_effect = lambda i: nodes[i-1]
        tree.text.return_value = "samsung,exynos-dpp"
        tree.prop.return_value = None
        def cell(node, name):
            if name == "max_win":
                return 14
            return {"dpp,id": nodes.index(node), "port": 0, "attr": 0x6d0867}[name]
        tree.cell.side_effect = cell
        self.assertEqual(len(panel.sources(tree)), 14)
        for bad in ([], [1]*14, list(range(14)), list(range(14, 0, -1))):
            with patch.object(tree, "cells", return_value=bad), self.assertRaises(ValueError):
                panel.sources(tree)
        for key in ("status", *panel.UNKNOWN):
            tree.prop.side_effect = lambda _, prop, optional: b"disabled\0" if prop == key else None
            with self.assertRaises(ValueError):
                panel.sources(tree)
        tree.prop.side_effect = None
        tree.cell.side_effect = lambda node, key: 1 if key == "port" else cell(node, key)
        with self.assertRaises(ValueError):
            panel.sources(tree)

    def test_qtest_never_attaches_to_a_normal_entry_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            image = path / "image"
            image.write_bytes(bytes(56) + b"ARM\x64")
            monitor = scan.Scanout(path, 1)
            with self.assertRaisesRegex(ValueError, "VM screen fixture"):
                first_entry.exercise(image, 0, path / "test", 0, False, 0,
                                     screen_ram=path / "ram", monitor=monitor)
            with patch.object(monitor, "pixels", return_value=b"wrong"), self.assertRaises(ValueError):
                monitor.after()
            monitor.expected = None
            with patch.object(monitor, "pixels", return_value=b"wrong"), self.assertRaises(ValueError):
                monitor.after()
