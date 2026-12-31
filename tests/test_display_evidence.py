"""Synthetic relocation and USB cases. No factory files or device required."""
import unittest
from unittest.mock import Mock, patch

from tools import display_evidence as display


class DisplayEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.ranges = {name: (64 * i, 64 * (i + 1)) for i, name in enumerate(display.CALLS)}
        self.refs = [(self.ranges[name][0] + 4 * i, display.CALL26, target, None)
                     for name, targets in display.CALLS.items()
                     for i, target in enumerate(sorted(targets))]
        self.refs.extend([(96, display.PAGE_HI21, "", 44), (100, display.ADD_LO12, "", 44)])

    def test_required_links_are_location_specific(self):
        self.assertTrue(all(display.check_links(self.ranges, self.refs).values()))
        for i, (pos, kind, name, literal) in enumerate(self.refs):
            for replacement in ((pos + 256, kind, name, literal), (pos, 0, name, literal),
                                (pos + 1, kind, name, literal)):
                refs = self.refs.copy()
                refs[i] = replacement
                with self.subTest(i=i, replacement=replacement), self.assertRaises(ValueError):
                    display.check_links(self.ranges, refs)
        self.refs[-1] = (100, display.ADD_LO12, "", 45)
        with self.assertRaises(ValueError):
            display.check_links(self.ranges, self.refs)

    def test_invalid_ranges(self):
        for bounds in ((0, 0), (1, 64), (0, 68), (0, 63), (-4, 64)):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                display.check_links(self.ranges | {"decon_probe": bounds}, self.refs)
        del self.ranges["decon_probe"]
        with self.assertRaises(ValueError):
            display.check_links(self.ranges, self.refs)

    def test_refresh_requires_every_call_in_its_own_function(self):
        refs = self.refs.copy()
        for name, targets in display.REFRESH_CALLS.items():
            start = len(self.ranges)*64
            self.ranges[name] = (start, start+64)
            refs.extend((start+4*i, display.CALL26, target, None)
                        for i, target in enumerate(sorted(targets)))
        self.assertTrue(all(display.check_links(self.ranges, refs, refresh=True).values()))
        for i in range(len(self.refs), len(refs)):
            with self.assertRaises(ValueError):
                display.check_links(self.ranges, refs[:i]+refs[i+1:], refresh=True)
            misplaced = refs.copy()
            misplaced[i] = (48, *refs[i][1:])
            with self.assertRaises(ValueError):
                display.check_links(self.ranges, misplaced, refresh=True)

    def test_kernel_banner(self):
        banner = b"Linux version 6.1.1-android14 example\0"
        self.assertEqual(display.kernel_release(banner * 2), b"6.1.1-android14")
        for bad in (b"", banner + b"Linux version 6.1.2 test"):
            with self.assertRaises(ValueError):
                display.kernel_release(bad)

    def test_controller_topology_and_unexpected_secondary_region(self):
        root = "/proc/device-tree"
        first, second, third = display.CONTROLLERS
        props = "reg\ncompatible\ndecon,id\nstatus"
        responses = {
            ("ls", "-1", root): "\n".join((third, first, second)),
            ("ls", "-1", "/sys/bus/platform/drivers/exynos-decon"): "19470000.drmdecon\n19471000.drmdecon",
        }
        for name in display.CONTROLLERS:
            responses["ls", "-1", root + "/" + name] = props
            link = "/sys/bus/platform/devices/" + name.split("@")[1] + ".drmdecon/of_node"
            responses["readlink", "-f", link] = "/sys/firmware/devicetree/base/" + name
        responses["ls", "-1", root + "/" + second] += "\nmemory-region"
        result = display.usb_links(lambda *k: responses[k])
        self.assertEqual([c["memory_region_present"] for c in result], [False, True, False])
        self.assertEqual([c["driver_bound"] for c in result], [True, True, False])
        for key in (("ls", "-1", root), ("ls", "-1", root + "/" + third),
                    ("readlink", "-f", "/sys/bus/platform/devices/19471000.drmdecon/of_node")):
            with patch.dict(responses, {key: "unexpected"}), self.assertRaises(ValueError):
                display.usb_links(lambda *k: responses[k])

    def test_factory_controller_identity(self):
        tree = Mock()
        names = ["/" + n for n in display.CONTROLLERS]
        tree.children.return_value = list(reversed(names))
        props = {name: {"compatible": b"samsung,exynos-decon\0", "decon,id": i.to_bytes(4, "big"),
                        "status": b"okay\0" if i != 2 else b"disabled\0"} for i, name in enumerate(names)}
        tree.prop.side_effect = lambda name, prop, **kw: props[name].get(prop)
        self.assertEqual(display.tree_links(tree), [False, False, False])
        props[names[2]]["memory-region"] = b""
        self.assertEqual(display.tree_links(tree), [False, False, True])
        props[names[1]]["decon,id"] = bytes(4)
        with self.assertRaises(ValueError):
            display.tree_links(tree)

    @patch("tools.display_evidence.usb_links", return_value=[dict(driver_bound=True, memory_region_present=False)])
    @patch("tools.display_evidence.peripherals.display_handoff",
           return_value={"early_scanout_verified": False, "decon_memory_region_present": False})
    @patch("tools.display_evidence.phone_review.setup_observation", return_value={"slot_suffix": "_a"})
    def test_live_notes_are_optional_but_mismatch_stops(self, setup, handoff, links):
        notes = dict.fromkeys(display.MODULES, b"expected")
        binary = Mock(return_value=b"expected")

        def live(state, version="gki", page="4096"):
            read = Mock(side_effect=[version, page, state, state])
            return display.live(read, binary, "gki", notes)

        result = live("no")
        binary.assert_not_called()
        self.assertEqual(result["module_build_id_matches"], dict.fromkeys(notes, None))
        self.assertEqual(live("yes")["module_build_id_matches"], dict.fromkeys(notes, True))
        self.assertFalse(result["early_scanout_verified"])
        binary.return_value = None
        self.assertEqual(live("yes")["module_build_id_matches"], dict.fromkeys(notes, None))
        binary.return_value = b"wrong"
        for args in (("yes",), ("unknown",), ("no", "other"), ("no", "gki", "16384")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                live(*args)
        setup.side_effect = [{"slot_suffix": "_a"}, {"slot_suffix": "_b"}]
        with self.assertRaisesRegex(ValueError, "changed"):
            live("no")
