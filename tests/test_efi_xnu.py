import tempfile
import unittest
from pathlib import Path

from tools import efi_xnu, handoff


class EfiXnuTest(unittest.TestCase):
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
        self.assertEqual(samples[layout.args], args)
        self.assertEqual(samples[layout.tree], tree)
        self.assertNotIn(layout.physical, samples)
        ram[a + 104:a + 108] = b"\xff" * 4
        with self.assertRaises(ValueError):
            efi_xnu.samples(layout, ram, entry)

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
