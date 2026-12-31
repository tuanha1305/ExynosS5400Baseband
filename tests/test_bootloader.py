"""Synthetic package and memory records. No proprietary build inputs required."""
import hashlib
import struct
import unittest
from unittest.mock import Mock, patch

from tools import boot_layout, bootloader


def package():
    image = bytearray(2048 + 16 * 512 + 4)
    struct.pack_into("<4sIII16s68sIII", image, 0, b"FBPK", 2, 112, 104, b"ripcurrentpro",
                     boot_layout.BOOTLOADER.encode(), 512, 17, len(image))
    for i in range(17):
        name = {9: b"abl", 15: b"gcf", 16: b"ufsfwupdate"}.get(i, b"fixture")
        start = 2048 + 512 * i
        struct.pack_into("<I76sQQ", image, 112 + i * 104, 2 if i == 16 else 1, name, start, 4)
        struct.pack_into("<I", image, start, i)
    return bytes(image)


class BootloaderTest(unittest.TestCase):
    def test_diagnostic_text_cannot_authorize_commands(self):
        raw = b"\0".join([b"", b"dtbdump", b"INFOdtbdump %s", b"FAILdtbdump [enable|disable]",
                          b'INFO"fastboot get_staged dtbdump.bin"', b"/memory@%llx",
                          b"linux,initrd-start", b"linux,initrd-end", b""])
        fields = bootloader.tree_diagnostics(raw)
        for label in ("dtb_label", "status_text", "mode_change_text", "staging_hint",
                      "memory_node_text", "initrd_field_text"):
            self.assertTrue(fields[label])
        for label in ("device_support_verified", "read_only_operation_verified", "post_fixup_tree_verified"):
            self.assertFalse(fields[label])
        self.assertFalse(bootloader.tree_diagnostics(b"\0Xdtbdump\0")["dtb_label"])
        self.assertFalse(bootloader.tree_diagnostics(raw[:-1])["initrd_field_text"])

    def test_table_bounds_and_identity(self):
        image = package()
        self.assertEqual(bootloader.components(image), (struct.pack("<I", 9), struct.pack("<I", 15)))
        with self.assertRaisesRegex(ValueError, "digest"):
            bootloader.inspect(image, None)
        for offset in (0, 4, 8, 12, 16, 32, 100, 104, 108, 112, 112 + 80, 112 + 88 + 7,
                       112 + 9 * 104 + 4, 112 + 15 * 104 + 80, 112 + 16 * 104 + 88):
            bad = bytearray(image)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bootloader.components(bad)
        bad = bytearray(image)
        struct.pack_into("<76s", bad, 112 + 4, b"abl")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            bootloader.components(bad)
        for bad in (image[:100], image[:-1], image + bytes(4)):
            with self.assertRaises(ValueError):
                bootloader.components(bad)

    def test_registry_boundaries(self):
        with self.assertRaisesRegex(ValueError, "GCF component"):
            bootloader.memory_profile(bytes(8192), None)
        registry = Mock()
        memory = Mock()
        for offset, size, extra in ((40, 40, 0), (39, 40, 0), (41, 40, 0),
                                    (40, 39, 0), (40, 8192, 0), (40, 40, 1)):
            raw = bytearray(8192)
            struct.pack_into(">II", raw, 4120, 0xd00dfeed, 40)
            struct.pack_into(">II", raw, 4160, 0xd00dfeed, size)
            raw[-1] = extra
            registry.prop.side_effect = [b"gc, zuma\0", struct.pack(">I", offset)]
            with patch.object(bootloader, "GCF_SHA", hashlib.sha256(raw).hexdigest()), \
                    patch.object(bootloader.Tree, "standalone", side_effect=[registry, memory]), \
                    patch.object(bootloader, "carveouts", return_value="checked") as check:
                if (offset, size, extra) == (40, 40, 0):
                    self.assertEqual(bootloader.memory_profile(raw, None), "checked")
                    check.assert_called_once_with(memory)
                else:
                    with self.assertRaises(ValueError):
                        bootloader.memory_profile(raw, None)
                    check.assert_not_called()

    def test_merge_and_abl_identity(self):
        tree = Mock()
        # Four runs, with a nested first interval and eight adjacent pieces.
        a, b, c, d = bootloader.EXCLUSIONS
        step = (b[1] - b[0]) // 8
        parts = [a, (a[0], a[0] + 4096), c] + [
            (b[0] + i * step, b[0] + (i + 1) * step) for i in range(8)]
        records = {f"/mem-co/n{i}": pair for i, pair in enumerate(reversed(parts))}
        records["/mem-co/ABL"] = d
        records["/mem-co/low"] = (0, 0)
        tree.children.side_effect = lambda _: list(records)

        def prop(node, field):
            if field == "compatible":
                return b"gc, zuma\0"
            lo, hi = records[node]
            return struct.pack(">I", lo if field == "base" else hi - lo)

        tree.prop.side_effect = prop
        result = bootloader.carveouts(tree)
        self.assertEqual(result["excluded_bytes"], 172494848)
        self.assertEqual(result["abl_candidate_bytes"], 4 << 20)
        self.assertFalse(result["live_ownership_verified"])
        for pair in ((0xfffff000, 0x100001000), (0x7ffff000, 0x80001000), (d[0], d[0]),
                     (d[0], d[1] - 1), (d[0] + 1, d[1])):
            with patch.dict(records, {"/mem-co/ABL": pair}), self.assertRaises(ValueError):
                bootloader.carveouts(tree)
        # Same union with ABL and another stage swapped must still fail.
        with patch.dict(records, {"/mem-co/ABL": records["/mem-co/n0"], "/mem-co/n0": d}):
            with self.assertRaises(ValueError):
                bootloader.carveouts(tree)

    def test_labels_do_not_authorize_boot(self):
        raw = b"fixture"
        abl = b"\0getvar:\0download:\0max-download-size\0boot\0"
        with patch.object(bootloader, "IMAGE_SHA", hashlib.sha256(raw).hexdigest()), \
                patch.object(bootloader, "components", return_value=(abl, b"")), \
                patch.object(bootloader, "memory_profile", return_value=bootloader.expected_profile()):
            report = bootloader.inspect(raw, None)
        self.assertTrue(report["abl_protocol_labels"] and report["abl_boot_label"])
        self.assertEqual(report["temporary_boot"], "unverified")
        self.assertFalse(report["early_scanout_verified"])
