"""Synthetic CP4A route and stale capture tests. No ADB or firmware required."""
import hashlib
import json
import unittest
from unittest.mock import Mock, patch

from tests.test_cp4a import record
from tools import cp4a_display as review

RECT = "Display 1st window(1) xres(1080) yres(2424) win_start_pos(0) win_end_pos(9770437)"
ROWS = [f"[   1.000] [I] [{tag}] {event or RECT}\r\n" for tag, _, event in review.EVENTS]
TRACE = "".join(ROWS).encode()
KERNEL = b"[  2.000] [I] [AND] kernel: addr:0xabcdef, size:fe5b2b\r\n"
ROOT = "timer\nchosen\nreserved-memory\nmemory@80000000"


class DisplayRouteTest(unittest.TestCase):
    def test_full_rectangle_is_never_a_memory_descriptor(self):
        for data in (TRACE, TRACE.replace(b"\r\n", b"\n")):
            facts = review.abl_route(data)
            self.assertTrue(facts["full_window_matches_profile"])
            self.assertFalse(facts["framebuffer_address_verified"])
            self.assertFalse(facts["early_scanout_verified"])
            self.assertNotIn("9770437", json.dumps(facts))

    def test_reject_bad_rectangle_or_wrong_route(self):
        for old, new in ((b"window(1)", b"window(6)"), (b"start_pos(0)", b"start_pos(1)"),
                         (b"9770437", b"9780438"), (b"9770437", b"4370977"),
                         (b"9770437", b"9770437f"), (b"xres(1080)", b"xres(1088)"),
                         (b"dsim0", b"dsim1"), (b"google-staea", b"other-panel"),
                         (b"disabled", b"enabled"), (b"command mode", b"video mode")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                review.abl_route(TRACE.replace(old, new))

    def test_no_partial_mixed_or_duplicate_capture(self):
        for row in ROWS:
            for new in ("", row + row, row.replace("[I]", "[E]")):
                with self.assertRaises(ValueError):
                    review.abl_route(TRACE.replace(row.encode(), new.encode()))
        for data in (b"", TRACE.rstrip(), TRACE*2, "".join(reversed(ROWS)).encode()):
            with self.assertRaises(ValueError):
                review.abl_route(data)

    def test_host_requires_reciprocal_endpoints_and_one_phy_argument(self):
        tree = Mock()
        src = review.DSIM + "/ports/port@0/endpoint"
        dst = review.CONNECTOR + "/port/endpoint"
        phy = "/dphy_m4s4_dsim0@19460000"
        links = {1: phy, 2: dst, 3: src}
        tree.resolve.side_effect = links.get
        tree.cells.return_value = (1, 0)
        tree.cell.side_effect = lambda path, prop: {src: 2, dst: 3, phy: 1}.get(path, 0)
        tree.text.side_effect = lambda path, prop: {review.DSIM: "samsung,exynos-dsim",
                                                  review.CONNECTOR: "google,drm_connector",
                                                  phy: "samsung,mipi-phy-m4m4"}[path]
        tree.prop.return_value = None
        self.assertTrue(review.route(tree)["reciprocal_dsim0_connector"])
        tree.prop.return_value = b"disabled\0"
        with self.assertRaises(ValueError):
            review.route(tree)
        tree.prop.return_value = None
        for change in ((1,), (1, 1), (2, 0), (1, 0, 0)):
            tree.cells.return_value = change
            with self.assertRaises(ValueError):
                review.route(tree)
        tree.cells.return_value = (1, 0)
        for key in (2, 3):
            with patch.dict(links, {key: phy}), self.assertRaises(ValueError):
                review.route(tree)

    def test_existing_record_never_counts_as_a_new_boot(self):
        raw = TRACE + KERNEL
        baseline = dict(record(), source_sha256=hashlib.sha256(raw).hexdigest())
        target = ("-t", "123")
        with patch.object(review.phone_review, "usb_target", return_value=target) as transport, \
                patch.object(review.phone_review, "usb_reader", return_value=lambda *_: ROOT), \
                patch.object(review.console, "identity", return_value="_a") as identity, \
                patch.object(review.console, "read_console", return_value=raw) as capture, \
                patch.object(review.display, "live_modules", return_value={}), \
                patch.object(review.uart, "android", return_value={}), \
                patch.object(review.typec, "android", return_value={}):
            result = review.usb(baseline, "test", {})
            self.assertTrue(result["same_console_as_baseline"])
            self.assertFalse(result["fresh_boot_proven"])
            self.assertNotIn("abcdef", json.dumps(result))
            with self.assertRaises(ValueError):
                review.usb(dict(baseline, source_sha256="0"*64), "test", {})
            for mock, values in ((identity, ["_a", "_b"]), (capture, [raw, raw+b"x"]),
                                 (transport, [target, ("-t", "456")])):
                mock.side_effect = values
                with self.assertRaises(ValueError):
                    review.usb(baseline, "test", {})
                mock.side_effect = None
