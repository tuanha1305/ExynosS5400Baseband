"""Offline controls for the stopped Stallion review path."""
import struct
import unittest
from unittest.mock import patch

from tools import entry_handoff, entry_signal, first_entry, handoff_image, handoff_tree, review_image

try:
    import lz4.block
except ImportError:
    lz4 = None


def fixture():
    probe = bytearray(32768)
    struct.pack_into("<Q", probe, 16, len(probe))
    probe[56:60] = b"QEMU"
    return bytes(probe)


class HandoffTest(unittest.TestCase):
    def test_review_is_not_an_ordinary_build(self):
        with patch("tools.first_entry.subprocess.check_output") as revision:
            for opts in (dict(vm_review=True), dict(vm_contiguous=True),
                         dict(vm_review=True, vm_lz4=True, vm_initrd_bytes=1024),
                         dict(vm_review=True, signal_token="0123456789ab", vm_initrd_bytes=1024)):
                with self.assertRaises(ValueError):
                    first_entry.build(first_entry.ROOT, **opts)
            revision.assert_not_called()

    def test_bundle_rejects_bad_diagnostic_or_kernel(self):
        raw = fixture()
        for bad in (raw[:-1], raw[:-1] + b"X", raw.replace(b"QEMU", b"ARM\x64")):
            with self.assertRaisesRegex(ValueError, "diagnostic"):
                entry_signal.bundle(bad, bytes(64))
        with self.assertRaisesRegex(ValueError, "unmodified GKI"):
            entry_signal.bundle(raw, bytes(64))
        with self.assertRaises(ValueError):
            review_image.pack(raw)

    def test_all_factory_trees_reject_and_all_synthetic_trees_stop(self):
        results = handoff_image.expected_results()
        self.assertEqual(len(results), 48)
        for case in ("abl-base", "abl-length", "abl-node"):
            for el in (1, 2):
                self.assertEqual(results[f"mp-0-{case}-el{el}"],
                                 dict(board=0x40, layout=0, checkpoint="parked"))
        for i in range(4):
            for el in (1, 2):
                original = results[f"mp-{i}-stock-el{el}"]
                self.assertEqual(original, dict(board=0xe0, layout=0, checkpoint="parked"))
                synthetic = results[f"mp-{i}-synthetic-el{el}"]
                self.assertEqual(synthetic, dict(board=0, layout=0, checkpoint="review_stop"))

    def test_audit_rejects_unrelated_errors_and_false_positives(self):
        self.assertEqual(len(handoff_image.expected_audits()), 24)
        with patch.object(handoff_tree, "inspect") as inspect:
            inspect.side_effect = ValueError("wrong board")
            with self.assertRaisesRegex(ValueError, "wrong board"):
                entry_handoff.audit(None, "abl-node", None)
            inspect.side_effect = handoff_tree.AblMismatch("ABL")
            self.assertEqual(entry_handoff.audit(None, "abl-node", None), "rejected-abl")
            with self.assertRaises(handoff_tree.AblMismatch):
                entry_handoff.audit(None, "synthetic", None)
            inspect.side_effect = None
            inspect.return_value = dict(reported_banks=4, extra_no_map=4, simple_framebuffers=1,
                                        initrd_bounds="within_inferred_bank", missing_reference_nodes=0,
                                        additional_unclassified=0, ownership_verified=False, physical_boot_ready=False)
            self.assertEqual(entry_handoff.audit(None, "moved", None), "modeled")
            for case in ("stock", "abl-length"):
                with self.assertRaises(ValueError):
                    entry_handoff.audit(None, case, None)
            inspect.return_value["physical_boot_ready"] = True
            with self.assertRaises(ValueError):
                entry_handoff.audit(None, "synthetic", None)

    def test_stale_or_missing_evidence_rejected(self):
        probe, image = fixture(), b"fixture"
        trees = list("abcd")
        report = dict(passed=True, cases=handoff_image.expected_results(), stock_inputs=trees,
                      host_tree_audit=handoff_image.expected_audits(),
                      kernel_entered=False, physical_boot_ready=False, fixture_bytes=len(image),
                      kernel_sha256=entry_signal.ramoops_vm.GKI, probe_sha256=review_image.sha(probe),
                      fixture_sha256=review_image.sha(image))
        handoff_image.validate(report, probe, image, trees)
        for key, value in (("passed", False), ("physical_boot_ready", True), ("kernel_entered", True),
                           ("probe_sha256", ""), ("fixture_sha256", ""), ("stock_inputs", trees[::-1]),
                           ("cases", {}), ("host_tree_audit", {}), ("kernel_sha256", ""), ("fixture_bytes", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                handoff_image.validate({**report, key: value}, probe, image, trees)

    @unittest.skipIf(lz4 is None, "optional python-lz4 required for v4 roundtrip")
    def test_multi_block_legacy_framing(self):
        raw = fixture() + bytes(8 << 20)
        data = handoff_image.encode(raw)
        fields, decoded = handoff_image.decode_vm(data, raw)
        self.assertEqual(decoded, raw)
        self.assertEqual(handoff_image.check(data, raw), fields)
        for invalid in (data[:-1], data + bytes(4096)):
            with self.assertRaises(ValueError):
                handoff_image.decode_vm(invalid, raw)
        self.assertEqual(fields["end"], len(data))
        self.assertEqual(fields["ramdisk"], 0)
        self.assertEqual(fields["signature"], 0)
        for index in (0, 12, 16, 40, 1580, 4095, 4096, 4100, len(data) - 1):
            changed = bytearray(data)
            changed[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ValueError):
                handoff_image.check(changed, raw)
        for invalid in (raw.replace(b"QEMU", b"ARM\x64"), raw[:-1] + b"x"):
            with self.assertRaises(ValueError):
                handoff_image.check(data, invalid)
        with self.assertRaises(ValueError):
            handoff_image.encode(raw.replace(b"QEMU", b"ARM\x64"))
