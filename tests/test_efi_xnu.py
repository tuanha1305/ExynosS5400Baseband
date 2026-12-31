import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_cp4a import record
from tools import efi_xnu, handoff


class EfiXnuTest(unittest.TestCase):
    def test_store_trace_rejects_unknown_overlap_or_wrong_bounds(self):
        rd = dict(start=1000, size=500)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "stores.map"
            counters = [1000, 1500, 400, 0, 0, 100]
            path.write_bytes(efi_xnu.STORES.pack(*counters))
            entry = efi_xnu.store_counts(folder, rd)
            self.assertEqual(entry["initrd"], 0)
            for index, value in ((0, 999), (1, 1501), (2, 0), (3, 1), (4, 1), (5, 0), (5, 401)):
                damaged = counters.copy()
                damaged[index] = value
                path.write_bytes(efi_xnu.STORES.pack(*damaged))
                with self.subTest(index=index), self.assertRaises(RuntimeError):
                    efi_xnu.store_counts(folder, rd)

    def test_store_trace_requires_progress(self):
        rd = dict(start=1000, size=500)
        entry = dict(stores=400, framebuffer=100)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for total, frame in ((401, 99), (400, 100), (399, 100), (401, 100)):
                (folder / "stores.map").write_bytes(efi_xnu.STORES.pack(1000, 1500, total, 0, 0, frame))
                if (total, frame) == (401, 100):
                    self.assertEqual(efi_xnu.store_counts(folder, rd, entry)["stores"], 401)
                else:
                    with self.assertRaises(RuntimeError):
                        efi_xnu.store_counts(folder, rd, entry)

    def test_unpinned_header_never_reaches_compiler(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            header = folder / "untrusted.h"
            header.write_bytes(b"wrong header")
            with patch.object(efi_xnu.subprocess, "run") as run, self.assertRaises(ValueError):
                efi_xnu.store_plugin(folder, header, 4096)
            run.assert_not_called()

    def test_cp4a_extent_uses_validated_lengths_only(self):
        sample = record()
        start, _ = sample["initrd"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.json"
            for spare in (1, 32, 4096, 4097, 32769):
                extent = sample["copy_total"] + spare
                path.write_text(json.dumps(dict(sample, remaining=spare, initrd=[start, start + extent])))
                if spare in (4097, 32769):
                    self.assertEqual(efi_xnu.cp4a_extent(path), extent)
                else:
                    with self.assertRaises(ValueError):
                        efi_xnu.cp4a_extent(path)
            for bad in ([], dict(sample, copy_total=0), dict(sample, padding=[0, 0, 0])):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    efi_xnu.cp4a_extent(path)

    def test_cp4a_fixture_rejects_size_change(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "incoming.initrd"
            with patch.object(efi_xnu.ramdisk_vm, "december_initrd", return_value=b"short"):
                with self.assertRaisesRegex(ValueError, "extent changed"):
                    efi_xnu.external_initrd(path, december_bytes=51215460)
            self.assertFalse(path.exists())

    def test_cp4a_requires_each_reached_stage(self):
        for wrong, pid1, count in ((True, True, 2), (False, False, 3), (False, True, 4)):
            def check(evidence):
                efi_xnu.require_readbacks(evidence, december=True, wrong_board=wrong, pid1=pid1)

            keys = [stage + "_bytes_checked" for stage in ("sec", "xnu", "bootstrap", "pid1")]
            expected = dict(size=64, **dict.fromkeys(keys[:count], 64))
            check(expected)
            for key in keys:
                with self.subTest(key=key, count=count), self.assertRaises(RuntimeError):
                    check({**expected, key: 63 if key in expected else 64})
            with self.assertRaises(RuntimeError):
                check({key: value for key, value in expected.items() if key != keys[count - 1]})

    def test_incoming_bounds_use_the_virt_dtb(self):
        tree = struct.pack(">II", 0xd00dfeed, 40) + bytes(32)
        with tempfile.TemporaryDirectory() as folder:
            def check(start=b"0 48000000", stop=b"0 48001001", base=0x48200000, blob=tree):
                with patch.object(efi_xnu.subprocess, "check_output", side_effect=[start, stop]):
                    return efi_xnu.incoming_tree(Path(folder), base, lambda a, n: blob[:n], 4097)

            self.assertEqual(check(), 0x48000000)
            for bad in (dict(stop=b"0 48001000"), dict(start=b"1 48000000"),
                        dict(start=b"48000000"), dict(base=0x48001000), dict(base=0x48200001),
                        dict(base=0x90000000), dict(blob=bytes(40)),
                        dict(blob=struct.pack(">II", 0xd00dfeed, (2 << 20) + 1))):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    check(**bad)

    def test_external_ramdisk_fresh_complete_readback(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            original = b"intact"
            evidence = dict(size=len(original), start=0x48000000, sha256=hashlib.sha256(original).hexdigest())
            (folder / "incoming.initrd").write_bytes(original)
            target = folder / "ramdisk.readback"
            with patch.object(efi_xnu, "qmp") as capture:
                capture.side_effect = lambda *_: target.write_bytes(original)
                self.assertEqual(efi_xnu.verify_external(folder, evidence), len(original))
                capture.side_effect = None
                with self.assertRaises(FileNotFoundError):
                    efi_xnu.verify_external(folder, evidence)
                for data in (original[:-1], b"intac!", original + b"!"):
                    capture.side_effect = lambda *_: target.write_bytes(data)
                    with self.assertRaisesRegex(RuntimeError, "changed"):
                        efi_xnu.verify_external(folder, evidence)

    def test_media_bounds(self):
        for kernel, meta in ((bytes(31), bytes(2 << 20)), (bytes(32), bytes(8))):
            with self.assertRaises(ValueError):
                efi_xnu.make_disk(None, kernel, meta)

    def test_efi_only_boot_path(self):
        cmd = efi_xnu.command(Path("test.img"), Path("trace"))
        self.assertEqual(cmd[cmd.index("-kernel") + 1].name, "xnu.Image")
        self.assertEqual([s for s in cmd if str(s).startswith("loader,")],
                         ["loader,file=test.img,addr=0x60000000,force-raw=on"])
        self.assertLessEqual(efi_xnu.ADDRESS + efi_xnu.MEDIA, handoff.NATIVE.physical)

    def test_entry_oracle(self):
        layout = handoff.NATIVE
        ram = bytearray(layout.top - layout.physical)
        a = layout.args - layout.physical
        t = layout.tree - layout.physical
        args, tree = handoff.prepare(layout, guest=True)
        ram[a:a + len(args)] = args
        ram[t:t + len(tree)] = tree
        entry = layout.image + 0x4000
        samples = efi_xnu.samples(layout, ram, entry)
        video = struct.pack("<6Q", 0x4c000000, 0, 4352, 1080, 2424, 32)
        self.assertEqual(samples[layout.args], args[:40] + video + args[88:])
        self.assertEqual(ram[a:a + len(args)], args)
        for offset in range(40, 88, 8):
            ram[a + offset] = 1
            with self.assertRaisesRegex(ValueError, "boot video"):
                efi_xnu.samples(layout, ram, entry)
            ram[a + offset] = 0
        self.assertEqual(samples[layout.tree], tree)
        self.assertNotIn(layout.physical, samples)
        ram[a + 104:a + 108] = b"\xff" * 4
        with self.assertRaises(ValueError):
            efi_xnu.samples(layout, ram, entry)

    def test_platform_expert_video(self):
        data = bytearray(138)
        struct.pack_into("<I4x6Q", data, 0, 1, 0x4c000000, 4352, 1080, 2424, 32, 0)
        data[56:81] = b"BBBBBBBBGGGGGGGGRRRRRRRR\0"
        data[137] = 1
        self.assertEqual(efi_xnu.check_pe_video(data)["pitch"], 4352)
        for offset in (0, 8, 16, 24, 32, 40, 48, 56, 80, 136, 137):
            data[offset] ^= 1
            with self.assertRaises(RuntimeError):
                efi_xnu.check_pe_video(data)
            data[offset] ^= 1

    def test_virtual_mapping_and_padded_row(self):
        virt = 0xfffffff001000000
        info = bytearray(struct.pack("<4IQ40xQ", 2424, 1080, 32, 4352, virt, 0x4c000000))
        bars = ("61efd0", "44bafa", "8b93ff", "e385bf", "ff8875", "ffd477")
        pixels = {virt + 2252 * 4352 + 4 * (160 + 152 * i): bytes.fromhex(color)[::-1]
                  for i, color in enumerate(bars)}

        def read(addr, size):
            return pixels.get(addr, b"")[:size]

        self.assertEqual(efi_xnu.check_console(info, read)["color_bars"], 6)
        for offset in (0, 4, 8, 12, 16, 64):
            info[offset] ^= 1
            with self.assertRaisesRegex(RuntimeError, "mapping"):
                efi_xnu.check_console(info, read)
            info[offset] ^= 1
        pixels.popitem()
        with self.assertRaisesRegex(RuntimeError, "pixel mismatch"):
            efi_xnu.check_console(info, read)

    def test_guest_raster_requires_both_markers_at_character_boundaries(self):
        font = bytearray(128 * 16)
        # Synthetic glyphs with seven independently positioned bits.
        for c in range(128):
            font[16 * c + 2] = c
        rgb = bytearray(1080 * 2424 * 3)
        for row, text in enumerate((b"Darwin Kernel Version", b"initialize_screen: b=4C000000")):
            start = ((16 * row + 2) * 1080 + 8) * 3
            for i, c in enumerate(text):
                for x in range(8):
                    off = start + (8 * i + x) * 3
                    if c & (1 << x):
                        rgb[off:off + 3] = b"\xff" * 3
        self.assertEqual(efi_xnu.console_markers(rgb, font), {"darwin": True, "screen": True})
        with self.assertRaisesRegex(RuntimeError, "darwin"):
            efi_xnu.console_markers(rgb[3:] + bytes(3), font)
        rgb[start] ^= 1
        with self.assertRaisesRegex(RuntimeError, "screen"):
            efi_xnu.console_markers(rgb, font)
        with self.assertRaises(ValueError):
            efi_xnu.console_markers(rgb, bytes(len(font)))

    def test_firmware_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            uart = Path(folder) / "uart"
            lines = list(efi_xnu.MARKERS)
            uart.write_text("\n".join(lines))
            self.assertEqual(efi_xnu.check_serial(uart, False), lines)
            with self.assertRaises(RuntimeError):
                efi_xnu.check_serial(uart, True)
            lines.insert(-2, "Refreshing stale map key")
            uart.write_text("\n".join(lines))
            self.assertEqual(efi_xnu.check_serial(uart, True), lines)
            lines.remove("ExitBootServices complete")
            uart.write_text("\n".join(lines))
            with self.assertRaises(RuntimeError):
                efi_xnu.check_serial(uart, True)
