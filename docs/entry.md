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
| 0x40 | Missing, overlapping or out-of-bank no-map regions, or ABL identity or extent mismatch |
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

Both CP3A.261005.005 vendor v4 headers contain the same four [address fields](https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/include/bootimg/bootimg.h). All four equal the base plus the default offsets from [AOSP mkbootimg](https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/mkbootimg.py). The kernel, ramdisk, tags and DTB fields are respectively `0x10008000`, `0x11000000`, `0x10000100` and `0x11f00000`. All are below the inferred first bank. Applying the [ARM64 Image memory size](https://docs.kernel.org/arch/arm64/booting.html) at that kernel field would also put both the ramdisk and DTB starts inside the kernel. These values are rejected as placement evidence. Do not relocate them by guessing a different base.

The offline reader checks this contradiction in both images and records `vendor_placement`. Recreate the stock report when using an older checkout's results. A changed or missing profile stops the offline diagnostic packer for review. Agreement between two headers never establishes an actual bootloader address.

For CP3A.261005.005, [the offline reader](../tools/bootloader.py) checks the bootloader image digest, the 17-member FBPK v2 table and the GCF digest. It validates the two embedded trees with libfdt and follows the registry reference to `/mem-co`. The 12 low-bank records merge into four half-open intervals totaling 172,494,848 bytes. These intervals may overlap existing Android reservations. The total cannot be subtracted from the Android memory map to infer usable RAM.

The ARM64 placement and EFI display reviewers reject intersections with these intervals even if the incoming tree omits them. The GCF entry for ABL spans `[0xf8800000, 0xf8c00000)`. The USB review compares the actual `reg` property when readable. An inaccessible property leaves `abl_reg_matches_gcf` null. A matching node name alone supplies no length. Even a match leaves the boot-time owner and the lifetime of each reservation unresolved.

The shared ARM64 and EFI board review now requires the active `abl@f8800000` no-map node and a matching 4 MiB extent. This is a consistency check against the pinned GCF. The older positive VM fixture put a small dummy ABL node in a high bank. That placement could pass the old board test despite contradicting the offline evidence. The corrected fixture models the GCF range as metadata only. At EL1 and EL2 each of three independent changes to the node name, base and length must produce `0x40` and park before copying the tree.

ABL contains splash labels for multiple resolutions as well as `boot` and fastboot protocol strings. These labels establish neither the active scanout nor the availability or authorization of a temporary boot command. The offline packer requires the pinned bootloader report and the complete test record. All extracted components stay local.

### Bootloader tree diagnostics

The digest-pinned Stallion ABL contains a `dtbdump` label, status and mode-change messages, a staged-file hint, and strings for memory and initrd properties. The [bootloader reader](../tools/bootloader.py) checks for exact string boundaries and records the results under `bootloader_package.tree_diagnostics`. These are independent observations. They establish neither an available OEM command on retail hardware nor when a tree would be captured. The [AOSP Fastboot protocol](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fastboot/README.md) describes reads of client variables and transfers of previously staged data. The [host implementation](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fastboot/fastboot.cpp) does not establish support for any Stallion-specific variable.

Treat the enable and disable references as a potential state change. A status message cannot establish that calling an OEM command without arguments is read-only. No device command, mode transition or staged-file transfer is part of the offline review. Never request unspecified staged data.

The public protocol defines a generic variable read. No reviewed source establishes a Stallion variable named `dtbdump`. The standalone string in ABL gives no binding to the variable service. Do not infer that a status query would capture or return a DTB.

For an independently supplied, authorized raw DTB, store it only under ignored local storage. The [offline reader](../tools/handoff_tree.py) accepts a single complete DTB up to 2 MiB. The input can contain sensitive device data. Never attach it to an issue, upload it to CI or commit it. To reproduce the factory control with a local libfdt installation, run

```sh
python tools/handoff_tree.py build/first-entry/inputs/mp-0.dtb --libfdt libfdt.so.1
```

The report describes board identity, banks, extra no-map regions, missing reference reservations, the FDT reservation table, initrd bounds and display indicators. An intersection with an FDT reservation needs review because the table may reserve the ramdisk itself. Unexpected wrappers, malformed descriptors or incompatible layouts stop the check. The reader prints neither addresses nor property contents. A matching tree could still be synthetic, stale or from an earlier boot stage. Provenance, the physical address of the input tree itself, the actual kernel placement and ownership lifetimes require independent evidence.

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

## QEMU entry marker

This experiment tests whether an ARM64 finding can reach Linux userspace without early display, early serial output or a persistent log. The early stage uses the virtual counter and RAM only. The later Linux test process prints what it observed to the VM serial port for the host harness. The experiment requires Linux to start and cannot report a hang before that point.

Use the ordinary [entry build](#host-reproduction) and the [GKI extraction](ramoops.md#reproduction) first. From the Linux build environment run

```sh
python3 tools/entry_signal.py --edk2 .work/mu-core
```

The original controls in the [runner](../tools/entry_signal.py) use two separate trees. The regular ARM64 reviewer inspects the local MP tree as data. It records findings even if the board or placement is wrong. The virtual machine uses a second tree generated by QEMU for its own hardware. Only the VM tree can reach the original digest-pinned Google kernel. An empty, fixed-length root child is reserved in that tree before startup.

The [VM-only function](../tests/entry_signal.c) renames that child with a fresh 12-hex-digit run identifier, EL, board and placement bytes, and the low 24 bits of CNTVCT. The layout byte `ff` denotes a skipped placement review. The counter wraps and is only a cross-check against x23. Neither the time nor a USB disconnect identifies a boot. This test provides correlation only, with no authentication claim.

At the kernel entry breakpoint the host checks x0 through x3, the MP tree bytes, the GKI bytes in guest RAM and the exact change to the VM tree. It compares the resulting node name with x20 through x23. The [test PID 1](../tests/entry_signal_init.c) receives no expected identifier. It enumerates [Linux's /proc/device-tree interface](https://github.com/torvalds/linux/blob/v6.1/Documentation/ABI/testing/sysfs-firmware-ofw) and reports the one matching directory name. The host checks the complete record and rejects stale or repeated results.

| Case at EL1 and EL2 | Expected observation |
| --- | --- |
| Reference MP tree | `e0-03` reaches PID 1. The tree lacks RAM, exclusions and a display description. The VM image and tree placements lie outside its bank. |
| Wrong model | `02-ff` reaches PID 1. This reports rejection of the test input. |
| Direct GKI without the diagnostic | Only the original placeholder appears. |
| Missing placeholder, competing node or populated placeholder | Park before Linux. Both trees remain unchanged. |

The temporary binary uses the `QEMU` tag instead of Linux Image magic. All fixed placements belong to QEMU virt. Output and transcript digests are kept under `build/first-entry/vm-signal/`. The regular entry diagnostic still parks. It cannot modify a phone tree or continue into Android.

### Single input tree and bootconfig

The second experiment supplies just the QEMU virt tree in x0. It needs no placeholder. The Stallion reviewer still returns `02-ff` because virt is the wrong board. A separate VM-only check requires the expected RAM bank, compatible string, initrd extent and disjoint reservations. It copies the input to a guarded VM buffer and adds one empty root child. The host builds the expected tree independently with `fdtput -c` and compares every byte at the GKI entry breakpoint. The packed tree grows by 40 bytes. The source tree, kernel, complete initramfs and guard pages must remain unchanged.

The VM diagnostic carries its own 896 KiB buffer between two 4 KiB guards, ahead of the private stack. This keeps the image below the linker's 1 MiB limit. The host checks the raw bytes against the ELF symbol before launch and the relocated pointer in x0 at GKI entry. The second placement moves the diagnostic and kernel by 32 MiB, changes the source tree and initramfs addresses and reserves the first page of the old external buffer. The harness checks that page for writes.

In single-tree tests QEMU loads the digest-pinned kernel separately, 2 MiB above the diagnostic. The diagnostic derives this address from its own PC. The harness checks x24 and the actual kernel entry PC. The source tree arrives in x0 and its 64-bit chosen properties supply the ramdisk bounds. VM checks require four non-overlapping extents in the virtual bank with no fixed reservations. They cover the entire diagnostic, kernel memory, source tree and synthetic ramdisk. The 4 KiB initrd alignment, exact test size, newc or legacy LZ4 header and bootconfig trailer are specific to this fixture. Header checks do not authenticate the images.

The pinned GKI file contains 35,637,760 bytes. Its ARM64 header declares 36,306,944 bytes of memory. A DTB, ramdisk or reservation within the extra 669,184 bytes must stop the diagnostic even when the kernel file digest matches. A ramdisk beginning exactly at the exclusive upper bound reaches PID 1. An absent kernel, an empty or out-of-bank ramdisk location and a reservation on the source tree must also stop before handoff. The VM placement record is local. No phone bootloader contract for these placements has been established.

The runner checks the digests and sizes of all four merged factory trees. The largest is 615,378 bytes. A 512 KiB buffer would fail this check for all four. Factory files cannot bound the size of a live tree after bootloader changes. The runner uses `dtc` to grow a virtual tree to 917,464 bytes with a real property. Adding the marker fills the buffer exactly. One more input byte must cause rejection.

The VM also rejects reservations covering the relocated buffer or stack. The latter check runs after the first stack use. It can stop handoff but cannot establish that the initial image was safe to load. The caller must already own writable memory for the entire image.

The test initramfs carries a synthetic key in a [Linux bootconfig trailer](https://docs.kernel.org/admin-guide/bootconfig.html) following the [Android bootconfig layout](https://source.android.com/docs/core/architecture/bootloader/implementing-bootconfig). Its size and checksum cover the padded configuration. PID 1 requires an exact command-line field and bootconfig line in `/proc/cmdline` and `/proc/bootconfig` before reporting the node. It uses no production Android keys, ramdisk or userspace.

At EL1 and EL2 the node must match the entry registers for both placements and the full buffer. Changing the command-line value or supplying a different bootconfig value with a valid checksum must produce the corresponding PID 1 error. A pre-existing marker, incompatible tree, short or aliased ramdisk, or a reservation covering the output, GKI or ramdisk must park with an untouched output buffer before Linux. A device would still need independently established load addresses, memory ownership and visibility after Android starts. A Linux failure before PID 1 leaves this route silent.

### Ramdisk size and fragment checks

With Python LZ4 available, verify the [vendor v4 tables](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions) against the local factory ZIP. The [reader](../tools/ramdisk_vm.py) checks the whole archive digest, partition layouts, offsets, types, board identifiers, LZ4 signatures, total coverage and bootconfig lengths. It exports no image data.

```sh
python tools/ramdisk_vm.py --factory .work/stallion-cp3a.261005.005-factory-d1d25502.zip
```

| CP3A.261005.005 input | Compressed bytes | Bootconfig bytes on disk |
| --- | ---: | ---: |
| vendor_boot, two fragments | 23,970,643 + 16,863,133 | 38 |
| vendor_kernel_boot, one fragment | 6,641,020 | 0 |
| init_boot, generic ramdisk | 2,690,142 | Separate from generic ramdisk |

The standard VM runner includes all four lengths in the listed order to exercise the combined size. It creates independent [newc archives](https://docs.kernel.org/driver-api/early-userspace/buffer-format.html) with trailing zeros and LZ4 literal blocks. Each of the first three archives contributes a test file. The fourth supplies PID 1. Adding a synthetic bootconfig and trailer to the 50,164,938 compressed bytes yields a 50,164,992-byte test initrd. PID 1 must read all three files and the expected configuration before it reports the entry node.

At each exception level a wrong file in the second archive must produce a fragment error. A reservation intersecting the last page must stop before the kernel. These tests cover compressed offsets, decompression and handoff. Actual vendor selection, runtime bootconfig, decompressed sizes and Android startup remain unknown. No vendor code runs in these fixtures.

### December CP4A handoff

Keep the CP3A tests below separate. The [CP4A runner](../tools/cp4a_handoff.py) uses the December GKI digest and a `0x22c0000` memory extent, including the zero-filled tail. The earlier GKI uses `0x22a0000`. The additional 128 KiB matters for overlap checks. The combined image exists only in a temporary VM directory. It has a QEMU tag, an embedded DTB workspace, a private stack, padding to the 2 MiB guest offset and the unchanged Linux image.

Use the [December factory preparation](../FIRST_BOOT.md#reproduce-the-offline-checks) and the matching private uncompressed GKI. The [factory reader](../tools/cp4a.py) verifies both vendor v4 fragment tables, including contiguous offsets, types, board identifiers and LZ4 prefixes. The [Android vendor boot format](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions) describes the on-disk tables and generic concatenation rules. The additional padding in this experiment models a particular copy trace. It does not establish which bytes the bootloader ultimately presented to Linux.

| Factory input in modeled copy order | Compressed bytes | Disk bootconfig bytes |
| --- | ---: | ---: |
| vendor_kernel_boot | 6,643,117 | 0 |
| vendor_boot | 24,693,550 + 16,871,433 | 38 |
| init_boot | 2,974,563 | Separate generic ramdisk |

On an already authorized USB connection, compare a previously reviewed local summary to its original console. The reader requires the same digest, two stable reads, a matching transport, build and slot, ordered copy events, consistent hexadecimal and decimal lengths, correct padding, DTBO selection, secure ranges and final initrd bounds. It reports comparisons only. The copy destination and the final initrd start are checked separately. Even a numerical match would establish neither address translation nor ownership. The logged compressed kernel pointer cannot establish a decompressed entry address. A changed record requires independent review.

```sh
python -m tools.cp4a_console --usb --handoff --baseline build/private/cp4a/observation.json
```

On the Linux host run the diskless test separately. No phone connection is used.

```sh
python3 -m tools.cp4a_handoff --edk2 .work/mu-core --kernel build/private/cp4a/gki.Image --observation build/private/cp4a/observation.json
```

The harness uses only the difference between the privately recorded bounds for the initrd length. It constructs four independent LZ4 streams with test files and a minimal PID 1. It models the recorded partition copy boundaries at 32-byte alignment and keeps both vendor_boot fragments adjacent. The unknown tail is filled with zeros and a [synthetic bootconfig trailer](https://source.android.com/docs/core/architecture/bootloader/implementing-bootconfig) with a checked length and checksum. No device ramdisk code or actual runtime bootconfig is used.

* **MP inputs.** Twenty-four host audits and 48 debugger runs cover all four reference trees, modeled handoffs and faults. The VM checks the kernel, private stack, DTB, copied output, guards, arguments and interrupt masks. The branch into Linux is absent in this build. Unmodified MP trees stop with incomplete metadata. Even the modeled success cases stop at `review_stop`.
* **QEMU virt.** Twenty tests use a separate VM build with one virt tree. At both EL1 and EL2 the original Google kernel reaches the synthetic PID 1 at two guest placements. PID 1 verifies all three test files, command line and bootconfig before reporting the marker. Six controls reject a wrong file or configuration. Ten controls stop before Linux for a short initrd, conflicting final pages, a reserved gap or a stale marker.

Keep `build/cp4a/vm-handoff/handoff.json` and the serial transcripts private. No Android userspace or XNU runs in this suite. The hardware diagnostic remains unchanged.

### Contiguous diagnostic and kernel

The combined VM cases load one 38,404,096-byte block. The block contains a QEMU-tagged diagnostic, zero padding to 2 MiB, the pinned GKI and its zero-filled tail. The assembly checks DTB overlap against this entire block before switching stacks. The [shared checks](../boot/entry/Handoff.c) verify the kernel header and the synthetic bootconfig size and additive checksum before inserting a marker into a private DTB copy. Integrity checks on a trailer cannot authenticate a boot chain.

Two paths exercise the block.

* With the virt tree, `entry_signal.py` reaches Linux PID 1 at both placements and exception levels. A reservation in the alignment gap must stop before Linux.
* With the Stallion trees, [entry_handoff.py](../tools/entry_handoff.py) compiles a separate diagnostic that ends in a wait loop at `review_stop`. It contains no branch to the GKI. The debugger checks x0 through x4, interrupt masks, stack, findings, guard pages, original inputs, GKI and padding. The input trees are loaded as data. The harness never starts Linux with simulated Pixel resources.

After preparing the stock trees and GKI, run the following in the Linux build environment.

```sh
python3 tools/entry_handoff.py --edk2 .work/mu-core
```

Before packaging, the harness requires 24 host checks using libfdt. For each of the four MP inputs it checks the original, two augmented versions and three malformed ABL versions. The normal synthetic case uses separate memory nodes following the names observed in Android. The relocated case puts four descriptors in one `reg` property. Both layouts use modeled sizes. The reader checks the first unit address, tuple boundaries, allowed banks and uniqueness across all memory nodes. A reserved region still requires a single descriptor. An unrelated parse error fails the ABL test.

The four unchanged trees return `0xe0` at both levels. Only copies with modeled banks, exclusions, display metadata and initrd bounds reach `review_stop`. The extra tests cover wrong board, stale marker, absent or short ramdisk, invalid checksums and lengths, and conflicts at the source DTB, gap, kernel tail and last ramdisk page. A DTB inside the alignment gap must leave the stack untouched. This test says nothing about whether a phone bootloader can safely place the block in the first place.

For the optional v4 roundtrip, keep `handoff.json` and `review-probe.bin` together in `build/first-entry/vm-handoff/`. On the host with Python LZ4, the same four trees, stock control and GKI, run

```sh
python tools/handoff_image.py
```

This checks the complete case set and reconstructs the exact stopped fixture from its digest. It compares the compressed v4 size to the pinned stock partition and checks the header, 4 KiB padding, LZ4 decode and readback. The separate synthetic ramdisk is a VM input. No vendor partitions or signature metadata are packaged. The diagnostic retains the `QEMU` tag. A fresh test token changes the digest on rebuild. Keep the entire folder private and never send the resulting file to a device.

### Read-only visibility check

On a separately authorized USB connection to an already configured, unlocked Android session, `python tools/entry_signal.py --usb-check` checks whether the root listing exposes known entries. It reports only booleans. An existing VM prefix remains inconclusive. No command creates a marker on the device. The phone has no verified GKI handoff layout or confirmed path for carrying a diagnostic across Android boot. A physical attempt would require independent verification of those conditions and separate owner approval.

### CP4A native Linux loader

Run the following on the Linux build host with the checked December MP inputs and local uncompressed GKI. The command has no USB or partition operations.

```sh
python3 -m tools.cp4a_relay --edk2 .work/mu-core --kernel build/private/cp4a/gki.Image
```

The ARM64 header covers the entire relay, alignment gap and GKI memory extent. The local builder verifies the kernel digest before including it unchanged. The relay derives the target from its own PC and uses the incoming x0. It checks the MMU, data cache, alignment, overlap and declared memory restrictions before copying the tree. Only a single-bank virt tree with the exact QEMU compatible string can take the kernel branch. This is a test guard, not authentication. On Stallion even a fully modeled layout stops before the branch. The code relies on a loader that already owns the image extent and supplies readable data at x0. It cannot establish those prerequisites itself.

For each exception level the test compares a direct GKI boot and a relay boot. The debugger observes entry and kernel arguments without supplying x0. Separate QEMU runs use the native Linux loader with no debugger. The diskless init gets no expected token. It verifies a synthetic command line and bootconfig key, checks the raw FDT header and bounds, and reads the initrd endpoints and kernel code resource. Only the relay run may contain the fresh `uxr-` node. Its last three bits encode whether the original tree follows the image, the initrd follows the image and the initrd follows the tree. No absolute pointer goes in the node. The report and VM logs stay in `build/cp4a/relay/`.

The separate stopped tests supply x0 in a virtual machine and compare the full copied tree against host dtc, including the headless case. The four unchanged MP trees park without producing an output. The tests also check guard pages, stale markers, a missing initrd, invalid board identity, conflicting reservations and the GKI tail.

Android enforces [SELinux policy](https://source.android.com/docs/security/features/selinux) for privileged processes. Linux 6.1 [checks capabilities for iomem](https://github.com/torvalds/linux/blob/v6.1/kernel/resource.c#L105-L120) and [conditionally exports the FDT](https://github.com/torvalds/linux/blob/v6.1/drivers/of/fdt.c#L1284-L1308). The diskless tests do not run Android userspace. A readable DTB would give its contents without the original x0 value. If an authorized private capture becomes available, run `python3 -m tools.handoff_tree path/to/private.dtb` offline. Keep the raw tree private because it may contain boot parameters and unique identifiers.

### CP4A placement replay

Run on a local Linux build host with the [private runtime capture](../FIRST_BOOT.md#private-cp4a-runtime-replay) and its adjacent pinned `gki.Image`. Keep the capture, paths, emulator command lines and generated files on the trusted host. The test has no device transport.

```sh
python3 -m tools.cp4a_placement --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

For this exact GKI, the [arm64 PE header](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kernel/efi-header.S#L42-L92) and [linker layout](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kernel/vmlinux.lds.S#L140-L153) give a candidate text offset. The checker subtracts it from the code start and separately subtracts the complete Image memory size from the exclusive data end. It requires agreement, alignment, RAM coverage, an exact intervening reservation, matching initrd pages and no conflicting exclusions. These comparisons concern one running Linux image. Relocation or a different boot path can change the entry conditions.

Linux [rounds memblock reservations to page boundaries](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kernel/setup.c#L211-L267). An anonymous reservation of the rounded FDT length is a hypothesis. Other allocations can have the same size, and real reservations may merge. The checker rejects missing or duplicate matches. It models a single isolated window using the [arm64 DTB alignment rule](https://docs.kernel.org/arch/arm64/booting.html). The first and last possible offsets are tested at each exception level.

* With the captured tree, a QEMU-only build omits the branch to Linux. It validates the incoming pointer, checks the full prefix and kernel extent, and stops with the proposed arguments. Host dtc independently reconstructs the expected tree with one marker. A negative control moves a synthetic initrd into the very last byte of the extended image.
* A separate VM starts the original GKI directly with a padded virt tree and a synthetic initramfs matching the observed lengths. The debugger supplies x0 and checks initial registers. Guest PID 1 reports Linux resources for comparison. No Pixel tree is passed to a running Linux guest.

Both experiments use temporary files. No inferred physical address is embedded in the entry code. Agreement at two offsets demonstrates why the original pointer cannot be recovered from the matching page extents alone. The status remains stopped for hardware.

### CP4A startup translation and Linux entry

Run the [surface comparison](uefi.md#cp4a-graphics-surface) with the pinned
`build/private/cp4a/gki.Image` present. It now includes the
[startup checks](../tools/cp4a_mapping.py). All instruction locations in
this check are file offsets in a digest-checked component. The output
withholds pointers and never assigns usable memory.

* The [LK startup code](https://github.com/littlekernel/lk/blob/master/arch/arm64/start.S)
  illustrates the initial mapping loop. The CP4A check independently follows
  its table reference, entry size, flags, section boundaries, descriptor
  selection and MAIR index. The entire initialization span fits the initial
  normal RAM mapping. The calculated translation agrees numerically with
  the DPP word. The initial descriptor selects write-back memory. A separate
  range clean and invalidate before Linux ends at the start of the surface.
  These observations neither establish the last translation nor transfer
  ownership to a later CPU or display driver.
* The pinned GKI has a nonzero Image size and zero text offset. The reviewed
  ABL branch uses its output buffer directly. The start matches the one
  reconstructed from the PE sections and Android resources. The FDT
  destination and the argument passed to the final trampoline agree with
  the beginning of the matching page reservation. This narrows the stock
  hypothesis beyond the placement replay alone. Consume the incoming x0
  at runtime. Never apply the inferred pointers to another image.
* ABL saves the original exception level. The reviewed trampoline clears
  EL1 translation and data caching, masks interrupts and clears x1 through
  x3. The direct branch and the lower-level synchronous exception vector
  both converge on the saved entry target. The [arm64 boot protocol](https://docs.kernel.org/arch/arm64/booting.html)
  describes the required entry state and how Linux may reuse unreserved RAM.

Repeat the placement test with the synthetic [transition fixture](../tests/virt_transition.S).

```sh
python3 -m tools.cp4a_placement --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk --transition
```

The VM starts in a separate virt RAM bank. Its own scratch page table maps
the test code at low and high virtual addresses. The fixture enables the
EL1 MMU and data cache, runs through the upper alias, samples a translation
with `AT S1E1R`, then returns to the identity alias and disables both.
The EL2 case first enters EL1 and uses a synthetic HVC vector to return to
EL2. GDB verifies the translation result, control bits, exception level,
interrupt mask, PC, x0, zeroed x1 through x3 and FDT header before the first
payload instruction. No original ABL code, Pixel page table or panel device
is executed or emulated.

Each level gets one stopped handoff, one rejected collision and one diskless
GKI boot. The guest CPU message, KVM initialization message and PID 1's
`/proc/misc` check must agree. EL1 reported no hypervisor support and no KVM
registration. EL2 reported protected nVHE initialization and registered KVM.
The optional Android comparison checks only KVM registration metadata and
the requested mode. Linux [checks hypervisor availability](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kvm/arm.c#L2055)
and has [special handling for protected KVM](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/include/asm/virt.h#L76).
This comparison is indirect evidence. Only a trace at entry could establish
the actual registers for a custom image.

### CP4A marker after the MMU transition

On the Linux build host, use the private capture and adjacent `gki.Image`
from the placement replay. The [marker test](../tools/cp4a_marker.py) has
no device transport. It checks the capture and uses the measured layout
to construct a new virtual machine. Only the virt device tree, synthetic
command line and synthetic initramfs reach Linux. A padding property keeps
the original byte count through DTB packing. The initramfs includes a test
key and preserves its measured total length using the
[Linux bootconfig padding rule](https://github.com/torvalds/linux/blob/v6.1/init/main.c#L268).

```sh
python3 -m tools.cp4a_marker --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

At each EL, the direct GKI control reaches a test PID 1 with no marker.
Two independent relay builds then add different empty `uxr-` children.
The debugger checks the transition, stack, arguments, original source,
workspace guards and copied tree before allowing Linux to start. Host
`fdtput` reconstructs the expected bytes. PID 1 compares the raw structure
block in `/sys/firmware/fdt` with directory entries in `/proc/device-tree`.
The host requires the exact token and EL and checks the kernel sections
shifted by 2 MiB, the new tree reservation, command line and bootconfig
sentinels. Linux [conditionally exports the raw FDT](https://github.com/torvalds/linux/blob/v6.1/drivers/of/fdt.c#L1293).
An unavailable view fails the test.

The first log must fail against the second token. Replaying the first
marked tree, adding a stale `uxr-` child or adding a stale `uvm-` child
must each park before GKI entry with the entire copy workspace untouched.
The token correlates observations from one run. It provides no authentication.

For a separate read-only baseline on a running, already authorized CP4A
Android system with privileged shell access and local panel inputs, run

```sh
python -m tools.cp4a_panel --wireless "$ADB_ENDPOINT" --marker-baseline
```

Use `--usb` in place of `--wireless "$ADB_ENDPOINT"` for an authorized cable
connection. The check compares direct children of the raw root with proc
directories, rejects names from either marker family, then rechecks the
listing and raw digest. Keep output local. The baseline establishes only
that both views are readable and unmarked during this Android session.
It cannot recover an early hang or prove delivery of a future marker.

### CP4A memory sources on running Android

The [memory evidence check](../tools/cp4a_memory_sources.py) requires the same
authorized session and panel inputs. Give it the uncompressed, pinned Google
kernel. The command does not mount debugfs or change the device.

```sh
python -m tools.cp4a_panel --wireless "$ADB_ENDPOINT" --memory-sources build/private/cp4a/gki.Image
```

The reader compares the compressed kernel configuration embedded in the
local Image to a digest of `/proc/config.gz`. This match identifies build
options only. It looks for the five native [Linux UEFI parameters](https://github.com/torvalds/linux/blob/v6.1/drivers/firmware/efi/fdtparams.c#L44-L51)
under `/chosen`, checks sysfs map visibility and counts debugfs mounts
visible to the shell and init. It reports availability without exporting
the contents of either mount table, boot parameters or addresses.

If both [Linux memblock tables](https://github.com/torvalds/linux/blob/v6.1/mm/memblock.c#L2006-L2041)
are already readable at the standard debugfs paths, the reader checks row
order, converts inclusive endpoints and repeats the snapshot with
`/proc/iomem`. It compares coverage of the stock kernel, initrd, candidate
FDT window and the simulated relay extension. Linux may have released or
reserved memory since entry. Even full coverage provides no authorization
to allocate at handoff.

### CP4A byte-level DTB placement

One separately approved Android observation used a temporary read-only
debugfs mount. The child mount namespace had a private sysfs mount before
the read. Two copies of each memblock table matched. The raw FDT digest
and Linux resources remained stable across the observation. The mount was
removed and neither the parent shell nor init showed a debugfs mount
afterward. No live mount operation is part of the offline review.

The private snapshot contains `memory.txt`, `reserved.txt`, `iomem.txt`,
`bounds.json`, `fdt.sha256` and a matching `handoff.dtb`. Keep these together.
The earlier parent directory contains a different DTB with the same size
and initrd bounds. The offline command rejected that substitution. The
comparison also needs the pinned GKI and panel inputs from the surface
review. Never upload the snapshot or raw logs.

```sh
snap=build/private/cp4a/runtime-magisk/isolated-memory
python -m tools.cp4a_memory_sources --snapshot "$snap" --dtb "$snap/handoff.dtb" \
    --factory .work/stallion-cp4a.261205.008.b4-factory-1286adac.zip
```

Linux arm64 [reserves the DTB by its physical start and size](https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kernel/setup.c#L174-L183).
The comparison requires a unique reservation of the raw byte length,
8-byte alignment, containment in the memory table and exclusive agreement
with the page window. It then compares the candidate with the independently
decoded stock ABL path. Ambiguous, merged and truncated spans fail closed.
The initial surface comparison covers the full projected clear interval.
Neither that interval nor the simulated image extension had a retained
reservation. An absent reservation does not imply unused RAM. In particular,
Linux can [release the initrd after unpacking](https://github.com/torvalds/linux/blob/v6.1/init/initramfs.c#L678-L688).

**QEMU only.** The placement, transition and marker suites now read both
tables in the diskless virt guest and compare the inferred DTB offset
with x0 captured at GKI entry. Both ends of the admissible offset range
matched at EL1 and EL2. Marked guests matched the relocated copy. Neither
the recorded phone DTB nor the Android tables are supplied to running Linux.

### CP4A diagnostic memory trace

Run the [access review](../tools/cp4a_access.py) on a little-endian Linux
host with plugin-enabled QEMU 8.2.2, a host C compiler, LLVM, dtc, libfdt
and the pinned Mu checkout. Use the exact upstream
[QEMU v8.2.2 plugin header](https://raw.githubusercontent.com/qemu/qemu/v8.2.2/include/qemu/qemu-plugin.h).
The tool verifies its SHA-256 before compilation. It uses the private
snapshot above. Only local test artifacts are produced.

```sh
python3 -m tools.cp4a_access --edk2 .work/mu-core \
    --snapshot build/private/cp4a/runtime-magisk/isolated-memory \
    --kernel build/private/cp4a/gki.Image --header .work/qemu-plugin.h
```

The [host plugin](../tests/entry_trace.c) observes completed guest data
accesses with QEMU TCG in single-vCPU mode. It tracks executed entry
points in order and counts reads, writes and the deepest stack store.
The host supplies the initial PC and x0 from the stock placement model.
The diagnostic uses its own image and input DTB. The stopped relay may
also read the first 64 bytes of the bundled GKI. The only permitted stores
are to the embedded 16 KiB stack and, in the relay, the DTB workspace.
MMIO, address translation discrepancies, accesses outside those limits
and execution outside the prefix fail the check. No captured tree reaches
a running guest kernel.

| Case at both EL1 and EL2 | Required observation |
| --- | --- |
| Short DTB header | Entry only, no stack or workspace stores |
| Diagnostic | Tree inspection, stack stores only |
| Interrupted relay | Stop before relay measurement, recover prior checkpoints after QEMU exits |
| Last-byte initrd collision | Reject before setting SP, reading the GKI or copying the tree |
| Adjacent initrd | Allow exact adjacency to the diagnostic, then run the full tree checks |
| Conflicting placement and invalid tree cases | Reject with the expected register code and zero stores |
| Stopped relay | Reach copy, compare the resulting DTB against the host reconstruction |
| Synthetic negative control | Detect both stores to a disallowed byte even though its final value matches the original |

The map in the temporary directory contains private bounds. The host
retains only aggregate counters and checkpoint names. On a caught guest
failure the report stays failed even if it has a partial trace. Abrupt
termination of the host process can still lose that trace. This cannot
capture physical bootloader activity, DMA, or an access that faults before
the callback. The observed stack depth is specific to these binaries and
inputs. Keep the full stack allocation.

### CP4A checks before the first stack store

The access review and stopped placement relay compile
[Preflight.c](../boot/entry/Preflight.c) with the captured CP4A exclusion
profile. Both guarded binaries carry the QEMU tag. The historical runtime
controls, plain offline diagnostic, display tests and original Linux-launching
virt relay remain separate builds. No new image is intended for the phone.

After checking the supplied header and excluding direct image/DTB overlap,
[Entry.S](../boot/entry/Entry.S) calls a read-only leaf before assigning SP.
The input DTB and image still have to be readable and stable. This pass
checks the complete image interval, including the alignment gap and GKI
extent in the stopped relay. It accepts the observed version 17
[FDT block layout](https://devicetree-specification.readthedocs.io/en/stable/flattened-format.html),
with two address cells, one size cell, empty reserved-memory ranges and
64-bit initrd bounds. Fixed child reservations, the FDT reservation map
and generated firmware exclusions can veto the image. One declared
memory range must cover the image. The ordinary libfdt review still runs
after a pass.

On a preflight rejection x21 is `0x101` and x22 holds the reason below.
The earlier entry checks retain their original `0x100` rejection. The
debugger checks the incoming SP at rejection. The TCG plugin independently
requires zero stack and workspace stores, even temporary ones.

| x22 | Rejection |
| ---: | --- |
| 1 | Image outside the modeled low DRAM bank |
| 2 | Fixed or firmware exclusion |
| 3 | Unsupported or malformed tree metadata |
| 4 | Conflicting or invalid reservation map tuple |
| 5 | Overlapping reserved-memory reg tuple |
| 6 | Invalid ramdisk bounds or overlap with image or DTB |
| 7 | Missing, disabled, partial or ambiguous memory coverage |

The tested compiler was Clang 20.1.2 targeting bare-metal AArch64.
Clang documents [preserve_none](https://clang.llvm.org/docs/AttributeReference.html#preserve-none)
as an unstable calling convention. The current stub passes x20 through
x23 and receives a pointer and packed size/reason in x0 and x1. The build
checks the complete leaf disassembly against a limited instruction set
and rejects stack use, stores, calls and branches outside the function.
Run the full register and access tests again after toolchain changes.

The check can only reject conflicts described by its inputs. It cannot
recover data overwritten while loading the image or establish the
placement of dynamic pools, active DMA, display ownership or firmware
allocations absent from the tree. A pass does not grant writable RAM.

### Guarded CP4A handoff to virtual Linux

The [guarded marker run](../tools/cp4a_marker.py) combines the pre-stack
filter, virtual MMU transition, TCG monitoring and the pinned Google GKI.
Use the snapshot, host dependencies and QEMU plugin header described
above. The older `--capture` test remains available as a control.

```sh
python3 -m tools.cp4a_marker --edk2 .work/mu-core \
    --snapshot build/private/cp4a/runtime-magisk/isolated-memory \
    --kernel build/private/cp4a/gki.Image --header .work/qemu-plugin.h
```

The host checks the same-snapshot DTB, Linux memory records, initrd
bounds, page-start hypothesis and exclusions before starting QEMU.
The captured tree stays on the host. The guest prefix uses the CP4A
factory exclusion profile. Only the stopped review uses the extended
runtime ABL bound in the binary. The running guest receives QEMU devices,
synthetic boot parameters and a synthetic initramfs.

Each freshly built guarded relay is wrapped in an unsigned Android v4
frame in host memory. The decoder requires a QEMU tag, zero padding, no
ramdisk or signature, a bounded legacy LZ4 stream and exact payload equality.
The VM receives the decoded bytes. The frame is never saved. The two direct
GKI boots remain independent controls. This checks host framing and handoff
without exercising a Pixel bootloader or the USB transport.

The virtual root bus keeps two address cells and narrows the size field
of each direct child's reg tuples from two cells to one. The runner
decodes every converted tuple and requires the original address and
length. It rejects truncation. It adds an empty reserved-memory node
with the same cell widths and restores the measured total byte count.
Only a single exact `linux,dummy-virt` compatible string can reach the
GKI branch in this QEMU-tagged build. The stopped Stallion relay retains
its unconditional stop.

At each exception level the debugger checks the preflight arguments
and the GKI entry registers after the MMU transition. The plugin counts
the prefix's accesses between these stops. The virtual transition stub
and subsequent Linux accesses are outside that measurement. Six layout
faults must stop before a store. Two incompatible roots must stop before
any GKI header read. Three stale trees must leave the workspace untouched.
The direct boot and two fresh relay boots must reach the test PID 1 and
agree on the raw and unpacked device trees.

The runner atomically replaces `build/cp4a/marker/guarded/result.json`
at each marked boot checkpoint. It records `gki_entry` while stopped
before the first kernel instruction and adds `pid1` only after the guest
log and resources pass verification. An interrupted run retains the last
marked boot state with `passed` false. The complete suite replaces this
record with its aggregate report. These host checkpoints cannot survive
a hang on a phone that has no attached debugger.

## CP4A stock boot verification

Use the [December stock inputs](../FIRST_BOOT.md#december-stock-recovery-files)
and the matching local `build/cp4a/review.json`, entry and offline wrapper.
Install OpenSSL on PATH, Python LZ4, Capstone and libfdt. Save the raw
[AOSP avbtool.py](https://android.googlesource.com/platform/external/avb/+/761178607206f4cb2af79ed9eec52d8cbd814adb/avbtool.py)
under the ignored recovery directory. The checker accepts SHA-256
`e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b`
and runs a private copy of those checked bytes.

```sh
python3 -m tools.cp4a_envelope \
    --archive .work/stallion-cp4a.261205.008.b4-factory-1286adac.zip \
    --avbtool build/private/cp4a/recovery/avbtool.py
```

The root of this offline comparison is the pinned Google factory set. The
checker verifies the signature on `vbmeta`, checks the two [AVB chain
descriptors](https://android.googlesource.com/platform/external/avb/+/761178607206f4cb2af79ed9eec52d8cbd814adb/README.md)
against the signing keys and rollback index locations for `boot` and
`init_boot`, and verifies both child signatures. The hash descriptors for
`vendor_boot`, `vendor_kernel_boot` and `dtbo` must match the signed root.
Each of the five payload digests includes its descriptor salt. The test does
not cover dynamic partitions, device trust anchors or stored rollback values.

The [v4 header](https://source.android.com/docs/core/architecture/bootloader/boot-image-header)
of this stock boot image declares zero signature bytes. Two more signed
VBMeta blocks occupy part of the next 16 KiB after the aligned kernel.
The verifier checks their individual scopes and the remaining zero padding.

| Covered data in stock boot | Bytes |
| --- | ---: |
| GKI generic kernel, exact legacy LZ4 stream | 16,669,483 |
| GKI boot, header page and padded kernel | 16,674,816 |
| Outer boot hash, including the certificate area | 16,691,200 |
| Whole factory file checked separately by SHA-256 | 67,108,864 |

The decoded kernel has 35,772,928 bytes. Its [ARM64 Image header](https://docs.kernel.org/arch/arm64/booting.html)
requests 36,438,016 bytes in memory. In the pinned ABL the reviewed
zero-offset, nonzero-size path compares this field with 192 MiB plus one
using an unsigned lower-than branch. The checker separately enforces the
repository's smaller input bounds. Neither the memory comparison nor the
factory file length establishes a transfer limit. The [AOSP Fastboot
client](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fastboot/fastboot.cpp#2514)
requests download and boot separately. Earlier CP3A observations cannot
establish either outcome for CP4A. No test here contacts the device.

## CP4A USB size observation

The default `python -m tools.cp4a_transport` checks the verified file
lengths offline. The optional `--usb-review` mode is for a separately
authorized, supervised session beginning in Android over one USB cable.
It compares the Android build, bootloader, slot and reported VBMeta
properties twice. The earlier locked CP3A reader remains unchanged.

The reader pauses for manual confirmation. Only after an independently
approved manual transition to bootloader Fastboot can the operator
enter `READ`. The tool requires exactly one matching device before,
between and after the two passes. It pins each [getvar](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fastboot/README.md)
query to that device. It compares product, bootloader version, mode,
lock state, active slot health, five partition lengths and the reported
download limit. Missing, duplicate or unexpected output stops the review.
No full variable dump, image download, mode change or write is implemented.
The tool keeps identifiers in process memory and omits them from its report.

The comparison uses the complete pinned 64 MiB stock boot file. A limit
one byte smaller yields `stock_file_fits=false`. A larger value still leaves
temporary boot, custom entry and hardware readiness unverified. Device
properties alone cannot establish partition contents or ownership of RAM.
