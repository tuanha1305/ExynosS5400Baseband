import json
import unittest
from unittest.mock import patch

from tools import ram


class RamTest(unittest.TestCase):
    def setUp(self):
        self.zones = """Node 0, zone DMA32
  spanned 0
  present 0
Node 0, zone   Normal
  spanned 9961472
  present 2097152
  managed 1880114
  start_pfn: 524288
Node 0, zone Movable
  spanned 0
  present 0"""
        blocks = list(range(16, 32)) + list(range(272, 320))
        self.blocks = "\n".join(["block_size_bytes"] + [f"memory{i}" for i in reversed(blocks)])
        self.nodes = ["memory@80000000", "memory@880000000", "memory@900000000", "memory@980000000"]
        profile = json.loads(ram.stallion.MEMORY.read_text())
        names = [*profile["fixed"], *profile["dynamic_sizes"], "abl@f8800000",
                 "pkvm_guest_firmware", "sec_dram", "sec_pt", "#size-cells", "ranges"]
        self.reads = {
            ("getprop", "ro.product.device"): "stallion",
            ("getprop", "ro.board.platform"): "zumapro",
            ("getprop", "ro.boot.hardware.revision"): "MP1.0",
            ("getprop", "ro.boot.ddr_size"): "8GiB",
            ("getprop", "ro.build.id"): "CP3A.261005.005",
            ("getconf", "PAGE_SIZE"): "4096",
            ("cat", "/proc/zoneinfo"): self.zones,
            ("ls", "-1", "/sys/devices/system/memory"): self.blocks,
            ("ls", "-1", ram.DT): "\n".join(["cpus", *self.nodes]),
            ("ls", "-1", ram.RESERVED): "\n".join(names),
        }
        for node in self.nodes:
            self.reads["ls", "-1", ram.DT + "/" + node] = "device_type\nname\nreg"
        for node in ram.EXTRA:
            self.reads["ls", "-1", ram.RESERVED + "/" + node] = "name\nno-map\nreg"

    def test_present_pages_are_distinct_from_span_and_managed(self):
        report = ram.collect(lambda *key: self.reads[key])
        self.assertEqual(report["present_bytes"], 8 << 30)
        self.assertEqual(report["inferred_block_bytes"], 128 << 20)
        self.assertEqual(report["inferred_ranges_end_exclusive"],
                         [["0x80000000", "0x100000000"], ["0x880000000", "0xa00000000"]])
        self.assertIn("boot framebuffer", report["unverified"])

    def test_disagreeing_evidence(self):
        for key, value in (
                (("getprop", "ro.boot.ddr_size"), "16GiB"),
                (("getprop", "ro.product.device"), "komodo"),
                (("getconf", "PAGE_SIZE"), "16384"),
                (("ls", "-1", ram.DT), "\n".join(self.nodes[:-1])),
                (("ls", "-1", ram.RESERVED), self.reads["ls", "-1", ram.RESERVED] + "\nnew-region"),
                (("ls", "-1", ram.RESERVED + "/sec_pt"), "name\nreg")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                ram.collect(lambda *args: value if args == key else self.reads[args])

    def test_bad_zone_or_block_counts(self):
        for zones in ("", self.zones * 2, self.zones.replace("2097152", "1880114"),
                      self.zones.replace("9961472", "2097152"), self.zones.replace("524288", "0")):
            with self.assertRaises(ValueError):
                ram.check_zones(zones, 4096)
        for blocks in ("", self.blocks.replace("memory310", "memory311"),
                       self.blocks.replace("memory310", "memory156"), self.blocks + "\nmemory320"):
            with self.assertRaises(ValueError):
                ram.check_blocks(blocks, 8 << 30)

    def test_header_does_not_assign_unknown_ranges(self):
        header = ram.header()
        self.assertIn("{0x880000000ULL, 0xa00000000ULL}", header)
        self.assertIn("{0xea400000ULL, 0xeb000000ULL}", header)
        self.assertNotIn("0xfac00000", header)
        fixed, firmware = header.split("firmware_exclusions")
        self.assertNotIn("0xf8800000", fixed)
        self.assertIn("{0xf8800000ULL, 0xf8c00000ULL}", firmware)
        self.assertIn('#define STALLION_ABL_NODE "/reserved-memory/abl@f8800000"', firmware)
        self.assertIn("#define STALLION_ABL_START 0xf8800000ULL", firmware)
        self.assertIn("#define STALLION_ABL_BYTES 0x400000ULL", firmware)

    def test_generation_rejects_divergent_abl_profiles(self):
        for key, bad in (("ABL", (0xf8800000, 0xf8801000)), ("EXCLUSIONS", ())):
            with patch.object(ram.bootloader, key, bad), self.assertRaisesRegex(ValueError, "ABL"):
                ram.header()
