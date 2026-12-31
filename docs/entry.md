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

The CPU has already entered the image and used the private stack when x22 becomes available. This retrospective check cannot prevent a loader from placing them incorrectly. Zero indicates metadata consistency only. Dynamic pools without addresses, physical RAM ownership, peripheral behavior and temporary execution of the diagnostic remain unverified. See the [stock Android control](../FIRST_BOOT.md#stock-android-control) for the limits of the separate transport check.

## Bootloader memory evidence

For CP3A.261005.005, [the offline reader](../tools/bootloader.py) checks the bootloader image digest, the 17-member FBPK v2 table and the GCF digest. It validates the two embedded trees with libfdt and follows the registry reference to `/mem-co`. The 12 low-bank records merge into four half-open intervals totaling 172,494,848 bytes. These intervals may overlap existing Android reservations. The total cannot be subtracted from the Android memory map to infer usable RAM.

The ARM64 placement and EFI display reviewers reject intersections with these intervals even if the incoming tree omits them. The GCF entry for ABL spans `[0xf8800000, 0xf8c00000)`. The USB review compares the actual `reg` property when readable. An inaccessible property leaves `abl_reg_matches_gcf` null. A matching node name alone supplies no length. Even a match leaves the boot-time owner and the lifetime of each reservation unresolved.

ABL contains splash labels for multiple resolutions as well as `boot` and fastboot protocol strings. These labels establish neither the active scanout nor the availability or authorization of a temporary boot command. The offline packer requires the pinned bootloader report and the complete test record. All extracted components stay local.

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

The 132 QEMU boots include 23 synthetic layouts and 25 display descriptions at both exception levels, 12 baseline and invalid-input checks, eight UART controls and 16 boots with the four merged stock DTBs. The layout cases exercise stack, DTB, framebuffer and reservation conflicts, invalid initrd properties, exact adjacency and the ARM64 window boundary. The display tests also require `fdtget`.

The [display checks](uefi.md#checking-stallion-display-ownership) use temporary copies of a reference tree. Five descriptions yield `0x60`. They include a DECON link without the optional panel link, direct padded rows with both links, a dedicated reservation, matching DECON memory and an allocation ending at the ABL boundary. The result still flags incomplete memory evidence. The other 20 descriptions yield `0xe0`, including missing, conflicting or ambiguous display links, a disabled connector, a one-page ABL overlap, unaligned pixels, a missing fixed exclusion, competing references and incorrect panel or controller data. The virtual CPU never accesses the proposed framebuffer. The offline packer rejects old test records missing these 50 display runs.

The UART controls change the status, alias, baud or debug-channel flag in separate temporary DTBs. Each case returns x21 = `0xe4` at both EL1 and EL2. Bit `0x04` records a metadata mismatch. This diagnostic never opens a serial port or reads UART registers. See [console evidence](uefi.md#uart0-and-console-evidence).

All four stock inputs returned x21 = `0xe0` on both paths. With an unmodified tree, the QEMU image and DTB land outside the described stock bank, so x22 = `3`. With QEMU's Linux loader updating the memory description, x22 = `0` applies only to the VM. QEMU's generic board returned x21 = `0x02` and skipped placement review.

The packer checks the local test record and the four input hashes, emits a single legacy LZ4 block, checks v4 bounds and zero padding, then decompresses and compares every byte with the tested image. The compressed payload and full file lengths appear in `build/first-entry/offline.json`. The raw diagnostic has no PE stub. The wrapper omits the stock GKI metadata and AVB footer. Neither is a replacement for stock boot. Keep merged trees, all binary outputs, private logs and factory data outside version control.

## QEMU status card

After the host reproduction steps, run the following in the Linux build environment.

```sh
python3 tools/entry_screen.py --edk2 .work/mu-core
```

The [test runner](../tools/entry_screen.py) builds a temporary ARM64 fixture. It replaces the four-byte Linux Image magic with `QEMU` at assembly time and verifies that the offline packer rejects it. QEMU loads the raw bytes in a guest with 1152 MiB of file-backed RAM. The [test wrapper](../tests/entry_screen.c) calls the regular entry checks and requires both the board and placement results to be zero. The debugger independently checks x21, x22, the exception level, interrupt mask and the stop at `parked`.

The positive tree starts with a local copy of the first merged MP input. The harness supplies synthetic bank and reservation metadata, a direct XRGB8888 surface, DECON and panel links. Only the low slice used for execution and the surface is backed by guest RAM. The test surface occupies 11 MiB at a fixed VM address. A second check requires the exact VM base, extent, 1080 by 2424 dimensions and 4352-byte pitch. The wrapper writes only to its fixed VM buffer. It never uses a DTB address as a pointer.

The output in `build/first-entry/vm-screen/` includes `entry-el1.png`, `entry-el2.png` and `screen.json`. The host reads the guest buffer after the stop, checks the 32 unused bytes on every row, the unused tail and both 4 KiB guards, and compares all visible RGB scanlines with reviewed digests. The images show a simulation label and the exception level. The test exercises CPU rendering in ordinary guest RAM. It uses no DMA, MMIO, display controller, EFI or XNU.

At each exception level the unmodified stock tree, wrong controller link, disabled panel, short row, different pitch, different base, different extent, wrong board, image conflict and initrd conflict must all preserve every byte of the guarded allocation. The ordinary `entry.Image` and the v4 sample still park without touching display memory. On Stallion, a validated address, ownership, pixel format, pitch and cache policy plus independent observation of scanout remain necessary.
