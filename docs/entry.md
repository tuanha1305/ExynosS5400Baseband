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

Register x22 reports [placement checks](../boot/entry/Entry.c) separately. All bits set means the entry or board check stopped before placement review.

| Bit | Finding |
| --- | --- |
| 0x01 | Image including its private stack conflicts with the supplied layout |
| 0x02 | DTB conflicts with the supplied layout |
| 0x04 | Incomplete, inconsistent or non-increasing initrd bounds in `/chosen` |
| 0x08 | Initrd conflicts with the layout, image or DTB |
| 0x10 | Initrd and image cannot fit together in a 1 GiB aligned 32 GiB window |

The reviewer requires each interval to fit within one unambiguous bank below the 48-bit limit. It checks the FDT reservation table, fixed reserved-memory nodes and any parsed simple framebuffer. It treats even a reservation for the DTB itself as a conflict for manual review. Initrd endpoints may both be 32-bit or both be 64-bit. The end is exclusive. The diagnostic never dereferences the initrd. Its absence is valid for this sample.

The CPU has already entered the image and used the private stack when x22 becomes available. This retrospective check cannot prevent a loader from placing them incorrectly. Zero indicates metadata consistency only. Dynamic pools without addresses, physical RAM ownership, peripheral behavior and temporary boot support remain unverified.

## Host reproduction

Use the same Linux environment as the [EFI tests](efi-xnu.md), Python 3.10+, Python lz4, dtc, fdtput, libfdt and the [pinned MP inputs](uefi.md). The commands below assume the local factory ZIP and reference DT files are in `.work`. Supply a different libfdt path when needed. The Android ZIP must match the pinned digest before either tool uses any members.

```sh
zip=.work/stallion-cp3a.261005.005-factory-d1d25502.zip
mkdir -p build/uefi
python3 tools/firmware.py "$zip" --libfdt libfdt.so.1 --boot-layout > build/uefi/stock-boot.json
python3 tools/review_image.py --trees "$zip"
python3 tools/first_entry.py --edk2 .work/mu-core --inputs .work --stock build/first-entry/inputs
python3 tools/review_image.py --package build/uefi/stock-boot.json
```

The 94 QEMU boots include 17 synthetic layouts and 12 display descriptions at both exception levels, 12 baseline and invalid-input checks, eight UART controls and 16 boots with the four merged stock DTBs. The layout cases exercise stack, DTB, framebuffer and reservation conflicts, invalid initrd properties, exact adjacency and the ARM64 window boundary. The display tests also require `fdtget`.

The [display checks](uefi.md#checking-stallion-display-ownership) use temporary copies of a reference tree. Direct padded rows, a dedicated reservation and a matching DECON reference each yield `0x60`. That result still flags incomplete memory evidence. The other nine descriptions yield `0xe0`, including unaligned pixels, a missing fixed exclusion, competing references and incorrect panel or controller data. The virtual CPU never accesses the proposed framebuffer. The offline packer rejects old test records missing these 24 runs.

The UART controls change the status, alias, baud or debug-channel flag in separate temporary DTBs. Each case returns x21 = `0xe4` at both EL1 and EL2. Bit `0x04` records a metadata mismatch. This diagnostic never opens a serial port or reads UART registers. See [console evidence](uefi.md#uart0-and-console-evidence).

All four stock inputs returned x21 = `0xe0` on both paths. With an unmodified tree, the QEMU image and DTB land outside the described stock bank, so x22 = `3`. With QEMU's Linux loader updating the memory description, x22 = `0` applies only to the VM. QEMU's generic board returned x21 = `0x02` and skipped placement review.

The packer checks the local test record and the four input hashes, emits a single legacy LZ4 block, checks v4 bounds and zero padding, then decompresses and compares every byte with the tested image. The compressed payload and full file lengths appear in `build/first-entry/offline.json`. The raw diagnostic has no PE stub. The wrapper omits the stock GKI metadata and AVB footer. Neither is a replacement for stock boot. Keep merged trees, all binary outputs, private logs and factory data outside version control.
