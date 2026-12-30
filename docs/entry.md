# Stallion ARM64 entry diagnostic

This is a local boot-format and DTB test. The only executable in the Android v4 sample is a register-reporting diagnostic. It never starts XNU, calls EFI, touches device registers, initializes the modem, PCIe, DMA or storage, or resets the system. It masks exceptions and parks indefinitely. **Do not send it to a phone.** See [the hardware review](../FIRST_BOOT.md).

## Contract

[Entry.S](../boot/entry/Entry.S) follows the [ARM64 Image entry convention](https://docs.kernel.org/arch/arm64/booting.html). The caller must supply an accessible FDT in x0, zero x1 through x3, a writable loaded image and disabled address translation at EL1 or EL2. A valid physical pointer cannot be established by checking numeric bounds alone. The entry rejects obvious header errors, misalignment, wrapping and DTB overlap with the image. The private stack occupies the last 16 KiB of the image. No other RAM range is selected from the boot DTB.

The [shared reviewer](../boot/uefi/StallionPkg/Review.c) parses the bounded tree and compares board and peripheral descriptions. Register x19 preserves the DTB pointer and x20 records CurrentEL. Inspect x21 at the `parked` symbol in QEMU.

| Bit | Finding |
| --- | --- |
| 0x01 | Invalid FDT or malformed memory descriptions |
| 0x02 | Wrong board |
| 0x04 / 0x08 / 0x10 | UART, GIC or timer mismatch respectively |
| 0x20 | Missing or unexpected RAM banks |
| 0x40 | Missing, overlapping or out-of-bank no-map regions |
| 0x80 | Missing or incompatible display description |
| 0x100 | Invalid initial state, pointer, header or placement |

Zero indicates metadata consistency only. This probe cannot establish physical RAM ownership, peripheral behavior or temporary boot support.

## Host reproduction

Use the same Linux environment as the [EFI tests](efi-xnu.md), Python 3.10+, Python lz4, libfdt and the [pinned MP inputs](uefi.md). The commands below assume the local factory ZIP and reference DT files are in `.work`. Supply a different libfdt path when needed. The Android ZIP must match the pinned digest before either tool uses any members.

```sh
zip=.work/stallion-cp3a.261005.005-factory-d1d25502.zip
mkdir -p build/uefi
python3 tools/firmware.py "$zip" --libfdt libfdt.so.1 --boot-layout > build/uefi/stock-boot.json
python3 tools/review_image.py --trees "$zip"
python3 tools/first_entry.py --edk2 .work/mu-core --inputs .work --stock build/first-entry/inputs
python3 tools/review_image.py --package build/uefi/stock-boot.json
```

The 28 QEMU boots include two placements, both exception levels, invalid inputs and all four merged stock DTBs. The Linux loader cases let QEMU supply the registers and potentially update the DTB. The direct cases use the GDB stub to supply unmodified input trees. Both paths returned `0xe0` for all four stock trees. QEMU's own generic board returned `0x02`.

The packer checks the local test record and the four input hashes, emits a single legacy LZ4 block, checks v4 bounds and zero padding, then decompresses and compares every byte with the tested image. The compressed payload and full file lengths appear in `build/first-entry/offline.json`. The raw diagnostic has no PE stub. The wrapper omits the stock GKI metadata and AVB footer. Neither is a replacement for stock boot. Keep merged trees, all binary outputs, private logs and factory data outside version control.
