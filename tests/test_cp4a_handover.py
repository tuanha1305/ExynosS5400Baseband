"""Synthetic DECON release and allocation checks. No device or firmware."""
import struct
import unittest
from unittest.mock import Mock, patch

from tools import cp4a_handover as handover


class Handover(unittest.TestCase):
    def test_callback_pair_and_commit_order(self):
        check = handover.check_sequence
        calls = dict(handover.EXPECTED)
        pair = [(0, "rmem_device_init"), (8, "rmem_device_release")]
        ops = [275, 277]
        facts = check(calls, ops, pair, True)
        self.assertTrue(facts["callback_pair_matches"])
        self.assertIsNone(facts["registration_executed"])
        self.assertIsNone(facts["release_executed"])
        for key, targets in calls.items():
            for altered in (targets[:-1], targets + targets[:1]):
                with self.assertRaises(ValueError):
                    check({**calls, key: altered}, ops, pair, True)
        tail = list(calls[handover.COMMIT])
        tail[2], tail[3] = tail[3], tail[2]
        with self.assertRaises(ValueError):
            check({**calls, handover.COMMIT: tuple(tail)}, ops, pair, True)
        for args in ((ops, pair, False), (ops[:1], pair, True), (ops, pair[::-1], True),
                     (ops, [(0, pair[1][1]), (8, pair[0][1])], True), (ops, pair[:1], True)):
            with self.assertRaises(ValueError):
                check(calls, *args)

    def setUp(self):
        self.tree = Mock()
        self.tree.text.side_effect = lambda path, key: {
            (handover.POOL, "compatible"): "shared-dma-pool",
            (handover.HEAP, "compatible"): "samsung,dma-heap-chunk",
            (handover.HEAP, "dma-heap,name"): "vframe",
        }[path, key]
        self.tree.cell.return_value = 512 << 20
        self.tree.cells.return_value = [0, 65536]
        self.props = {"dma-heap,secure": b"", "reusable": b"",
                      "alloc-ranges": b"".join(struct.pack(">QI", a, handover.ram.BANK_BYTES)
                                               for a in handover.ram.BANKS)}
        self.tree.prop.side_effect = lambda path, key, optional=False: self.props.get(key)
        self.links = [(handover.HEAP, [handover.POOL])]
        self.decon = [False, False, False]
        self.frames = {"simple_framebuffer_nodes": 0}
        self.rsv = []

    def review(self):
        with patch.object(handover.display, "tree_links", return_value=self.decon), \
                patch.object(handover.uefi, "stock_display_handoff", return_value=self.frames), \
                patch.object(handover.handoff_tree, "reservations", return_value=self.rsv), \
                patch.object(handover.debug_logs, "regions", return_value=self.links):
            return handover.ownership(self.tree)

    def test_dynamic_pool_is_not_a_framebuffer(self):
        facts = self.review()
        self.assertTrue(facts["secure_video_heap_reference"])
        self.assertFalse(facts["fixed_vframe"] or facts["cpu_framebuffer_verified"])
        for key, val in (("reg", bytes(12)), ("dma-heap,secure", None), ("reusable", None),
                         ("alloc-ranges", bytes(48)), ("status", b"disabled\0")):
            with patch.dict(self.props, {key: val}), self.assertRaises(ValueError):
                self.review()

    def test_reject_changed_references(self):
        for owners in ([], [("/other", [handover.POOL])],
                       self.links + [("/decon", [handover.POOL])],
                       [(handover.HEAP, [handover.POOL, handover.POOL])]):
            self.links = owners
            with self.assertRaises(ValueError):
                self.review()

    def test_new_metadata_requires_separate_review(self):
        self.decon[0] = True
        with self.assertRaises(ValueError):
            self.review()
        self.decon[0] = False
        self.frames["simple_framebuffer_nodes"] = 1
        with self.assertRaises(ValueError):
            self.review()
        self.frames["simple_framebuffer_nodes"] = 0
        self.rsv.append((1, 2))
        with self.assertRaises(ValueError):
            self.review()
