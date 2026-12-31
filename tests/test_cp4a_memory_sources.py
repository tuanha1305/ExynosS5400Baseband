import gzip
import hashlib
import unittest
from unittest.mock import Mock, patch

from tools import cp4a_memory_sources as sources


class MemorySourcesTests(unittest.TestCase):
    config = (b"CONFIG_IKCONFIG_PROC=y\nCONFIG_EFI=y\nCONFIG_ARCH_KEEP_MEMBLOCK=y\n"
              b"CONFIG_DEBUG_FS=y\n# CONFIG_FIRMWARE_MEMMAP is not set\n")
    blob = gzip.compress(config)
    image = b"headIKCFG_ST" + blob + b"IKCFG_EDtail"
    digest = hashlib.sha256(blob).hexdigest()
    unavailable = digest + "  /proc/config.gz\n0\n0\n0\n0\n0\n0"

    def setUp(self):
        self.tree = Mock()
        self.tree.prop.return_value = None

    def test_unique_config_and_required_options(self):
        self.assertEqual(sources.config_digest(self.image), self.digest)
        for config in (self.config.replace(b"DEBUG_FS=y", b"DEBUG_FS=m"),
                       self.config + b"CONFIG_FIRMWARE_MEMMAP=y\n", self.config * 2):
            with self.assertRaises(ValueError):
                sources.config_digest(b"IKCFG_ST" + gzip.compress(config) + b"IKCFG_ED")
        for image in (b"", self.image * 2, b"IKCFG_EDIKCFG_ST"):
            with self.assertRaises(ValueError):
                sources.config_digest(image)

    def test_retention_does_not_imply_visibility(self):
        report = sources.classify(self.tree, self.digest, self.unavailable)
        self.assertTrue(report["memblock_retained_by_config"])
        self.assertFalse(report["memblock_reserved_readable"])
        self.assertFalse(report["native_uefi_fields_present"])
        self.assertEqual(report["usable_ranges"], [])
        self.assertNotIn(self.digest, str(report))

    def test_metadata_never_grants_memory(self):
        self.tree.prop.return_value = bytes(8)
        info = self.unavailable.replace("\n0", "\n1")
        report = sources.classify(self.tree, self.digest, info)
        self.assertTrue(report["native_uefi_fields_present"])
        self.assertTrue(report["memblock_memory_readable"])
        self.assertFalse(report["ownership_verified"])
        self.assertEqual(report["usable_ranges"], [])

    def test_memblock_ranges_and_boundaries(self):
        first = "   0: 0x0000000000001000..0x0000000000001fff"
        second = "   1: 0x0000000000002000..0x0000000000002fff"
        ranges = sources.intervals(first + "\n" + second)
        self.assertEqual(ranges, [(4096, 8192), (8192, 12288)])
        for bad in ("", second, first + "\n" + first, first.replace("1fff", "0fff"),
                    first + "\n" + second.replace("2000", "1fff"), first[:-1]):
            with self.assertRaises(ValueError):
                sources.intervals(bad)
        layout = sources.placement.Layout((4096, 12288), (0x400000, 0x401000), (0x300000, 0x301000), 4096)
        coverage = sources.compare(layout, ranges, [(12287, 12289), layout.tree_window])
        self.assertEqual(coverage["kernel"], dict(memory="full", reserved="partial"))
        self.assertEqual(coverage["simulated_extension"]["reserved"], "partial")
        self.assertEqual(coverage["fdt_window"]["reserved"], "full")
        self.assertEqual(coverage["initrd"]["reserved"], "none")

    def test_optional_tables_are_rechecked(self):
        available = self.unavailable.replace("\n0", "\n1")
        memory = "0: 0x0000000080000000..0x000000008fffffff"
        reserved = "0: 0x0000000089000000..0x0000000089001fff"
        rows = [("System RAM", 0x80000000, 0x90000000), ("Kernel code", 0x84010000, 0x84500000),
                ("reserved", 0x84500000, 0x84600000), ("Kernel data", 0x84600000, 0x84800000),
                ("reserved", 0x88000000, 0x88003000), ("reserved", 0x89000000, 0x89002000)]
        self.tree.prop.side_effect = lambda path, key, **kw: {
            "linux,initrd-start": (0x88000000).to_bytes(8, "big"),
            "linux,initrd-end": (0x88002703).to_bytes(8, "big")}.get(key)
        reads = [available, memory, reserved, "iomem", memory, reserved, "iomem", available]
        with patch.object(sources.inventory, "checked", return_value=self.image), \
                patch.object(sources.placement, "image_layout", return_value=(65536, 8 << 20)):
            def check():
                return sources.observe("kernel", self.tree, Mock(side_effect=reads), 0x1fed, lambda _: rows)
            report = check()
            self.assertEqual(report["linux_coverage"]["fdt_window"]["reserved"], "full")
            self.assertEqual(report["usable_ranges"], [])
            reads[5] = reserved.replace("1fff", "1ffe")
            with self.assertRaisesRegex(ValueError, "changed"):
                check()

    def test_partial_and_changed_inputs(self):
        for bad in (self.unavailable[1:], self.unavailable[:-2], self.unavailable + "\n0",
                    self.unavailable[:-1] + "2", self.unavailable.replace("/proc", "/tmp")):
            with self.assertRaises(ValueError):
                sources.classify(self.tree, self.digest, bad)
        with patch.object(sources.inventory, "checked", return_value=self.image) as checked:
            reader = Mock(side_effect=[self.unavailable, self.unavailable.replace("\n0", "\n1")])
            with self.assertRaisesRegex(ValueError, "changed"):
                sources.observe("kernel", self.tree, reader, 0, None)
            checked.assert_called_once_with("kernel", sources.cp4a.GKI)
        self.tree.prop.side_effect = [bytes(8), None, None, None, None]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            sources.classify(self.tree, self.digest, self.unavailable)
