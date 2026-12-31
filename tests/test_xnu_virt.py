import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tools import adt, handoff, xnu_virt

RAM = handoff.NATIVE
BASE = RAM.virtual + RAM.image - RAM.physical


def fixture():
    """Tiny executable with BSS, a gap and a non-identity file offset."""
    data = bytearray(0x1100)
    struct.pack_into("<8I", data, 0, 0xfeedfacf, 0x100000c, 0, 2, 3, 432, 0, 0)
    for at, name, va, off, n, prot in ((32, b"__TEXT", BASE, 0, 0x1000, 1),
                                       (104, b"__TEXT_EXEC", BASE + 0x3000, 0x1000, 0x100, 5)):
        struct.pack_into("<II16s4Q4I", data, at, 25, 72, name, va, 4096, off, n, prot, prot, 0, 0)
    struct.pack_into("<4I", data, 176, 5, 288, 6, 68)
    struct.pack_into("<Q", data, 448, BASE + 0x3004)
    data[0x1000:] = b"x" * 256
    return data


class NativeBootTest(unittest.TestCase):
    def test_segment_mapping_and_physical_entry(self):
        image = fixture()
        ram, entry = xnu_virt.load_kernel(image)
        self.assertEqual(entry, RAM.image + 0x3004)
        self.assertEqual(ram[0x4000:0x5000], image[:4096])
        self.assertEqual(ram[0x5000:0x7000], bytes(8192))
        self.assertEqual(ram[0x7000:0x7100], image[4096:])
        self.assertEqual(ram[0x7100:0x8000], bytes(0xf00))
        load, branch, literal = struct.unpack_from("<IIQ", ram)
        self.assertEqual((load, literal), (0x58000040, RAM.args))
        self.assertEqual(branch >> 26, 5)
        self.assertEqual(RAM.physical + 4 + (branch & 0x3ffffff) * 4, entry)

    def test_invalid_images(self):
        for off, fmt, value in ((0, "I", 0), (8, "I", 2), (20, "I", 0xffffffff),
                                (36, "I", 16), (128, "Q", BASE), (128, "Q", BASE - 4096),
                                (128, "Q", RAM.virtual + RAM.args - RAM.physical),
                                (144, "Q", 0x1001), (152, "Q", 4097),
                                (164, "I", 1), (176, "I", 1), (184, "I", 1),
                                (448, "Q", BASE + 0x3100), (448, "Q", BASE + 0x3001)):
            with self.subTest(offset=off, value=value), self.assertRaises(ValueError):
                bad = fixture()
                struct.pack_into("<" + fmt, bad, off, value)
                xnu_virt.load_kernel(bad)
        for n in (0, 20, 32, 420, 4096):
            with self.assertRaises(ValueError):
                xnu_virt.load_kernel(fixture()[:n])

    def test_ring_log(self):
        def read_ring(buf, pos, magic=0x63061):
            memory = struct.pack("<4IQ", magic, len(buf), pos, 0, 24) + buf

            def ask(command):
                addr, length = (int(x, 16) for x in command[1:].split(","))
                self.assertLessEqual(length, 1024)
                return memory[addr:addr + length].hex()

            return xnu_virt.messages(ask, {"_msgbuf": 0})

        self.assertEqual(read_ring(b"efabcd", 2), "abcdef")
        self.assertEqual(read_ring(b"a" * 2049 + bytes(9), 2049), "a" * 2049)
        with self.assertRaises(RuntimeError):
            read_ring(bytes(4), 4)
        with self.assertRaises(RuntimeError):
            read_ring(bytes(4), 0, magic=0)

    def test_early_log_is_raw_and_available_before_resume(self):
        data = b"\xffkprintf initialized\ninitialize_screen: test\n"
        syms = {"_msgbuf": 0}
        report = {"prefix": "efi-test"}
        with tempfile.TemporaryDirectory() as folder, patch.object(xnu_virt, "OUT", Path(folder)):
            with patch.object(xnu_virt, "message_bytes", return_value=data):
                xnu_virt.capture_early(None, syms, report, "_kernel_bootstrap")
            saved = Path(folder) / "efi-test._kernel_bootstrap.log"
            self.assertEqual(saved.read_bytes(), data)
            meta = report["early_logs"]["_kernel_bootstrap"]
            self.assertEqual(meta["sha256"], hashlib.sha256(data).hexdigest())
            self.assertTrue(meta["kprintf"] and meta["screen"] and not meta["bank"])
            for missing in (lambda _: "E14", lambda _: bytes(24).hex()):
                xnu_virt.capture_early(missing, syms, report, "_panic")
                self.assertEqual(report["early_logs"]["_panic"], {"available": False})
                self.assertFalse((Path(folder) / "efi-test._panic.log").exists())
            self.assertEqual(saved.read_bytes(), data)
            with self.assertRaises(ValueError):
                xnu_virt.capture_early(None, syms, report, "bad")

    def test_bad_id_only_changes_loader_evidence(self):
        ram, _ = xnu_virt.boot_image(fixture(), True)
        length = struct.unpack_from("<I", ram, RAM.args - RAM.physical + 104)[0]
        off = RAM.tree - RAM.physical
        root = adt.parse(bytes(ram[off:off + length]))
        props = root.children[b"chosen"].props
        self.assertEqual(struct.unpack("<I", props[b"loader-dtbo-id"]), (0x60806,))
        self.assertEqual(struct.unpack("<I", props[b"loader-dtbo-rev"]), (0x10000,))
        self.assertEqual(root.children[b"arm-io"].children[b"s5400"].props[b"status"], b"disabled\0")

    def test_guest_metadata(self):
        args, raw = handoff.prepare(RAM, guest=True)
        root = adt.parse(raw)
        self.assertEqual(root.children[b"arm-io"].props[b"device_type"], b"zumapro\0")
        props = root.children[b"chosen"].props
        self.assertEqual(len(props[b"random-seed"]), 64)
        self.assertIn(b"cpus=1", args[108:1132])
        self.assertEqual(struct.unpack_from("<QI", args, 96),
                         (RAM.tree - RAM.physical + RAM.virtual, len(raw)))
        self.assertLess(RAM.image, RAM.args)
        self.assertLess(RAM.tree + len(raw), RAM.top)
        plain = adt.parse(handoff.prepare(RAM)[1])
        self.assertNotIn(b"random-seed", plain.children[b"chosen"].props)
