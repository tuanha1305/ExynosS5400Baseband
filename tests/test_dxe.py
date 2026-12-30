"""Synthetic CLANGPDB section layout. No firmware files required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from struct import pack_into, unpack_from
from uuid import UUID
import unittest

from tools import dxe, handoff


class LoaderTest(unittest.TestCase):
    def test_staged_virt_handoff(self):
        self.assertEqual(dxe.ram_size("bds"), 512 << 20)
        self.assertEqual(0x40000000 + dxe.ram_size("loader"), handoff.VIRT.physical + handoff.VIRT.size)
        with TemporaryDirectory() as temp:
            dxe.stage_handoff(Path(temp))
            header = (Path(temp) / "LoaderData.h").read_text(encoding="ascii")
        args, tree = handoff.prepare(handoff.VIRT, guest=True)
        for name, expected in (("loader_args", args), ("loader_tree", tree)):
            data = header.split(name + "[] = {", 1)[1].split("}", 1)[0]
            self.assertEqual(bytes(int(n) for n in data.split(",") if n.strip()), expected)


class DxeLayoutTest(unittest.TestCase):
    def setUp(self):
        self.pe = bytearray(0xc00)
        self.pe[:2] = b"MZ"
        pack_into("<I", self.pe, 60, 0x80)
        pack_into("<4sHH", self.pe, 0x80, b"PE\0\0", 0xaa64, 4)
        pack_into("<H", self.pe, 0x94, 240)
        opt = self.opt = 0x98
        pack_into("<H", self.pe, opt, 0x20b)
        pack_into("<IIQI", self.pe, opt + 16, 0x1004, 0x1000, dxe.BASE, 4096)
        pack_into("<II", self.pe, opt + 56, 0x5000, 0x400)
        self.sections = opt + 240
        for i, name in enumerate((b".text", b".data", b".pdata", b".reloc")):
            raw = 0x400 + i * 512
            flags = (0x60000000, 0xc0000000, 0, 0)[i]
            pack_into("<8sIIII12xI", self.pe, self.sections + i * 40, name,
                      0x300, 4096 * (i + 1), 512, raw, flags)
            self.pe[raw:raw + 512] = bytes([i + 1]) * 512

    def test_mapping_and_zero_fill(self):
        image, data, entry = dxe.layout(self.pe)
        self.assertEqual((len(image), data, entry), (0x5000, 0x2000, 0x1004))
        self.assertEqual(image[:0x400], self.pe[:0x400])
        self.assertEqual(image[entry], 1)
        self.assertEqual(image[data:data + 0x300], b"\2" * 512 + bytes(256))

    def test_truncated(self):
        for n in (0, 63, 0x98, self.sections, len(self.pe) - 1):
            with self.subTest(n=n), self.assertRaises(ValueError):
                dxe.layout(self.pe[:n])

    def test_wrong_target_entry_overlap_and_permissions(self):
        for field, value in ((0x84, 0x48664), (self.opt + 24, 0), (self.opt + 56, dxe.LIMIT + 4096),
                             (self.opt + 16, 0x1001), (self.opt + 16, 0x2000),
                             (self.sections + 52, 0x1000), (self.sections + 60, 0x400),
                             (self.sections + 36, 0xe0000000), (self.sections + 76, 0xe0000000)):
            pe = self.pe.copy()
            pack_into("<I", pe, field, value)
            with self.subTest(offset=field, value=value), self.assertRaises(ValueError):
                dxe.layout(pe)


class DriverVolumeTest(unittest.TestCase):
    def setUp(self):
        self.consumer = b"MZ01"
        self.provider = b"MZ02"
        header = bytearray(72)
        pack_into("<Q4sIH", header, 32, dxe.FV_SIZE, b"_FVH", 0, len(header))
        pack_into("<H", header, 50, -sum(unpack_from("<36H", header)) & 0xffff)
        guid = UUID("30b32fc0-639b-4474-8c32-047107ab6463").bytes_le
        self.first = self.file("5325db66-304c-4add-ba14-f0fdc69b55bc",
                               b"\x02" + guid + b"\x08", self.consumer)
        self.second = self.file("e2481cbb-20c7-4900-bd29-c8aa60f7624c", b"\x06\x08", self.provider)
        self.header = header

    @staticmethod
    def file(guid, dependency, image):
        sections = bytes([4 + len(dependency), 0, 0, 0x13]) + dependency + bytes(2)
        sections += bytes([4 + len(image), 0, 0, 0x10]) + image
        header = UUID(guid).bytes_le + bytes([0, 0xaa, 7, 0, 24 + len(sections), 0, 0, 0xf8])
        return header + sections + b"\xff" * (-len(sections) % 8)

    def check(self, files):
        volume = (self.header + files).ljust(dxe.FV_SIZE, b"\xff")
        dxe.check_volume(volume, self.consumer, self.provider)

    def test_consumer_first(self):
        self.check(self.first + self.second)

    def test_explicit_storage_driver_without_depex(self):
        guid = "961578fe-b6b7-44c3-af35-6bc705cd2b1f"
        header = UUID(guid).bytes_le + bytes([0, 0xaa, 7, 0, 32, 0, 0, 0xf8])
        file = header + bytes([8, 0, 0, 0x10]) + self.provider
        volume = (self.header + file).ljust(dxe.FV_SIZE, b"\xff")
        dxe.check_files(volume, [(guid, None, self.provider)])
        with self.assertRaisesRegex(ValueError, "unexpected section"):
            dxe.check_files(volume, [(guid, b"\x06\x08", self.provider)])

    def test_missing_reordered_or_duplicate(self):
        for files in (self.first, self.second + self.first, self.first + self.second * 2):
            with self.subTest(size=len(files)), self.assertRaises(ValueError):
                self.check(files)

    def test_duplicate_pe_section(self):
        # Keep the original file header and extend its length by one section.
        first = bytearray(self.first)
        size = first[20]
        first[20] += 8
        first[size:size] = first[size - 8:size]
        with self.assertRaisesRegex(ValueError, "extra sections"):
            self.check(first + self.second)

    def test_modified_dependency_image_or_header(self):
        for pos in (28, 53):
            first = bytearray(self.first)
            first[pos] ^= 1
            with self.assertRaisesRegex(ValueError, "unexpected section"):
                self.check(first + self.second)
        self.header[50] ^= 1
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.check(self.first + self.second)
