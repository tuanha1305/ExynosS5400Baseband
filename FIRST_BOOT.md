# Pixel 10a first hardware boot review

**Decision — STOP before a custom hardware boot.** The earlier stock Android control covered CP3A only. No project-built image has been approved for the phone. The completed VM tests establish the EFI-to-XNU path on QEMU virt. The port still needs independent evidence of custom image entry, an observable diagnostic and a bootloader-provided memory map. Keep the Pixel running normal Android.

## Early boot logging

**QEMU only.** The [pre-Linux test](docs/ramoops.md#cp4a-pre-linux-output)
passed 18 cases including stale records and loss after reset. Six cases recovered
a fresh entry marker. The local report `build/cp4a/early/result.json` has SHA-256
`567b113f351a2ccccebc8499ea0e6b2ebf942a5cb10e2a959555ae1dfac5528c`.
The normal diagnostic still parks without a persistent write. The test writer
is excluded from hardware images. An ABL log, especially one reporting a dummy
buffer, cannot establish recovery of a shim marker. Do not write to the phone's
pstore reservation or the tail of userdata. No device recovery step is required
for these host tests.

The [XNU debugger logs](docs/efi-xnu.md#early-xnu-boot-logs) are separate from
the Linux recovery test. Six EFI guest profiles produced 24 verified snapshots.
An interrupted run retained its first log before the kernel bootstrap thread.
Neither test establishes that a physical Pixel can return a log after a hang.

The separate [QEMU pmsg run](docs/ramoops.md#cp4a-pre-linux-pmsg) passed all 22
cases, including console replacement before reset and corrupt packet lengths.
The report `build/cp4a/early/pmsg/result.json` has SHA-256
`49bd7b0098ee7eafaa94e1a3b54a155cbb4ca6d100540db4538e19fa19089380`.
The [Android history reader](docs/ramoops.md#cp4a-android-log-history) can
distinguish saved version headers from kernel banners. Neither a saved ABL
record nor the presence of a pmsg allocation establishes physical retention.
Leave the phone reservation untouched.

## December CP4A.261205.008.B4 review

**Offline only.** Build `stallion-17.0-16433847` uses a different GKI, vendor fragments and bootloader package from the October control. Keep the CP3A commands, digests and historical tests below separate. Never use the October control image for this build.

The December [review tool](tools/cp4a.py) checks the full Google archive, FBPK version, GCF, board and baseband requirements, split v4 layout, GKI digest and four merged MP trees. The GCF contains a 512 KiB exclusion at the page table base. The CP4A policy conservatively excludes 56 MiB from that base. The generated ARM64 and EFI tables retain all other exclusions. Inconsistent secure DRAM or page table descriptors produce `0x40`. No candidate range is assigned to firmware.

The local `build/cp4a/memory-map.json` records the GCF and runtime exclusions separately and leaves the usable list empty. The supplied initrd bounds apply to one observation only. They are replayed as metadata in a temporary tree. No recorded ramdisk pointer is compiled into the binaries. Keep the map, selected DTB index, logs, firmware, observation summaries and build output private.

| Local artifact under `build/cp4a/` | SHA-256 |
| --- | --- |
| `entry.Image` | `fee27fd31725a8056bbc7fddc25868ce68549d7a9b0b68a7c98c28a07df55b1b` |
| `OFFLINE-ONLY-cp4a-v4.img` | `4676ed9e7ea67bd720a2009b8e2d3566e1bea90e0f5684f48776a24b2014275c` |
| `uefi/StallionReview.efi` | `156d02714a6548c4bb2906d2e341008dd256d83e94f6cde1e4aca671e32ff169` |
| `uefi/STALLION_REVIEW.Fv` | `bb73df6bc933ad602ced9ab5c8b850b9d81aa83a3a9353a87d11c186577d96f0` |

The 20 KiB v4 wrapper contains a register-only diagnostic that parks. It lacks a Linux or XNU kernel, ramdisk, AVB footer, GKI signature area and phone-visible marker. The EFI application and FV require an existing UEFI host. They cannot initialize a Pixel on their own. The image and DTB load positions, available stack and heap, pKVM exclusion, working display or UART and supported custom transport remain unresolved. Keep the phone running Android.

### CP4A display and UART

The [display comparison](docs/uefi.md#december-cp4a-display-route) checks the panel route against the factory trees, packaged drivers and an optional private ABL capture. The ARM64 and EFI builds now require reciprocal DSIM0 endpoints and the primary PHY. The [refresh and DMA checks](docs/uefi.md#cp4a-refresh-and-dma) also require the primary synchronisation links and both display SysMMUs. Ten routing faults and fifteen synchronisation or address mapping faults were tested at each exception level in both the parked diagnostic and the guarded renderer. The diagnostic rejected each fault and the renderer left the entire allocation untouched.

A matching window provides geometry only. A display DMA address cannot establish a writable CPU mapping. Command-mode refresh also needs evidence that the panel receives a new frame after the handoff. Never use its packed end coordinates as an address. Before a hardware attempt, require evidence of writable memory, pitch, format, cache policy and an observable panel refresh, or an independently verified external console. Leave the USB role and serial configuration unchanged.

The [runtime screen replay](docs/uefi.md#cp4a-runtime-screen-replay) passed
112 QEMU cases across EL1 and EL2. The unmodified capture left the virtual
display unchanged. Four positive controls displayed a card. In the
[command panel controls](docs/uefi.md#cp4a-command-panel-updates), losing
the update left a blank screen. Losing only the completion left the card
visible. Both produced a bounded timeout. Stale and malformed completions
were rejected at both ELs.

| Report under `build/cp4a/runtime-screen/` | Cases | SHA-256 |
| --- | ---: | --- |
| `result.json` | 52 | `e0ba301bf7e65d56caecbb57e0f33a20507fe87414e8a02813b055212c36017e` |
| `packed/result.json` | 60 | `a7d2826ef4dd69f38c6c8efcbdc00d38f3a1a92e7314b077d653f4236f44a153` |

The display source checks do not authorize a boot or any memory access on a
phone. Do not substitute a Linux plane capability or an ABL window number for a
boot-time framebuffer descriptor.

The [handover audit](docs/uefi.md#cp4a-framebuffer-handover) checks the
reserved memory callback pair and possible release at DRM commit. A dynamic
video heap cannot supply a display descriptor. A missing DECON link rules out
using that DT reference to recover an address. It does not rule out an
independent bootloader allocation. The hardware test remains blocked without
a verified early output route and memory ownership.

**Stop before a hardware display test.** The [CP4A ABL review](docs/uefi.md#cp4a-graphics-surface)
found a preassigned graphics surface, packed 32-bit drawing and a separate
display update path. Treating the DPP word as a CPU physical address would
place the entire visible image in System RAM in the reviewed Android resource
map. Never use that conversion for a framebuffer, GOP, RAM reservation or
workspace. A fresh build reproduced the normal `entry.Image` digest above.
No screen fixture is part of that binary. Keep Android running. No recovery
action is needed for the offline replay or read-only metadata checks.

The ABL command-mode wait masks the trigger again on the inspected paths.
A single subscriber's final events skip its explicit display-off cases.
Neither observation proves the last hardware state. The late UFS shutdown
message cannot establish display shutdown. Before a physical display test,
require independent evidence of the CPU range and exclusive lifetime, a
supported update mechanism and a way to detect a missed frame. Never infer
successful entry from an unchanged splash or infer failure from a blank panel.

### CP4A diagnostic output

**QEMU only.** The [output test](docs/ramoops.md#cp4a-entry-output) carried all six expected diagnostic values through a warm reset at EL1 and EL2. Two runs without a persistent backend recovered nothing. Two direct Linux boots rejected the unchanged placeholder. The eight instrumented runs matched the corresponding registers of the unmodified `entry.Image` on identical input trees. The local report is `build/cp4a/output/result.json`. The earlier CP3A comparison covered 68 entry signal cases and four virtual ramoops controls.

The [ADB reader](tools/cp4a_console.py) checks an existing Android console against a private baseline over USB or an explicitly selected wireless transport. A matching ABL record alone cannot distinguish a failed custom entry from an entry that ran and stopped. The offline image still parks before Linux and produces no persistent marker. Require an independently verified early output channel and memory ownership before proposing a hardware test. Never boot the VM harness on a phone.

### CP4A ramdisk handoff

The [diskless December tests](docs/entry.md#december-cp4a-handoff) checked both vendor fragment tables and modeled the recorded copy order using synthetic LZ4 data. All 24 host tree audits, 48 stopped ARM64 cases and 20 virt cases passed. The Google GKI reached a test PID 1 only with QEMU hardware descriptions. The four original Stallion trees stopped before Linux. The private report is `build/cp4a/vm-handoff/handoff.json`.

Use the read-only `--handoff` comparison to distinguish copy events from final initrd bounds. Neither a staging pointer nor a length match establishes a kernel or DTB load address. The actual bootconfig, memory ownership and a physical early output channel remain unresolved. There is no new image for the phone.

### CP4A privileged visibility

**QEMU only.** The [native Linux loader experiment](docs/entry.md#cp4a-native-linux-loader) reached a UID 0 test init with the pinned Google kernel at EL1 and EL2, both directly and via the ARM64 relay. It read a raw FDT, initrd bounds, a synthetic bootconfig key and an unmasked kernel code range. In all four runs the code resource started 64 KiB after the GKI entry observed separately by the debugger. Do not apply this offset to a phone. None of the 38 Stallion tree cases entered Linux.

The local `build/cp4a/relay/OFFLINE-ONLY-relay.Image` is a raw QEMU input of 38,535,168 bytes. This run produced SHA-256 `aa1a66b2ef4dea745c09a019e73fe3f85a6a8b862151fa3ccf3679c989bc09f0`. A fresh marker changes the digest each build. Keep the image and logs private. There is no Android packaging, signature or hardware authorization for this input.

The ordinary CP4A ADB shell could list root DT nodes but was denied the raw FDT, initrd properties, iomem and bootconfig. A separate privileged capture enabled a comparison of boot-time exclusions. A modified Android boot does not establish custom loader entry. The input DTB pointer, original entry state, writable workspace and early failure channel still require independent evidence.

### Private CP4A runtime replay

The [runtime checker](tools/cp4a_runtime.py) uses an existing local snapshot and has no device transport. Keep the DTB and report private. Run on a trusted Linux host with the same pinned Mu source, libfdt, dtc, LLVM and QEMU as the other entry tests.

```sh
python3 -m tools.cp4a_runtime --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

The directory must contain `handoff.dtb` and `runtime.json` from the same boot. Check the binary against the source SHA-256 before use. Terminal line-ending translation can corrupt a raw DTB. Bind the tree to the report with `dt_sha256`. The report also records the build, privileged capture and modified Android boot indicators, bootconfig comparison booleans, the two chosen initrd values and filtered iomem records in half-open intervals. The tool checks consistency only. A saved JSON record cannot authenticate a device.

The original GCF check remains strict. For this replay the runtime ABL reservation must start at the GCF base and cover a larger, page-aligned extent corroborated by iomem. The review checks the pKVM binding, secure exclusions, RAM banks and initrd. It expands only a temporary stopped diagnostic's deny range. No addresses from the snapshot are shipped in the default builds.

Eight stopped QEMU cases covered EL1 and EL2. The default profile detected an ABL mismatch. The extended profile retained the missing-display finding. An understated ABL node was rejected, including when an initrd touched the last protected byte. The VM placements deliberately fall outside the board banks. No phone image, physical placement or usable memory follows from these tests.

### CP4A placement evidence

The [placement replay](docs/entry.md#cp4a-placement-replay) checks two kernel boundary calculations and an anonymous page reservation consistent with the FDT length. The window leaves multiple possible values of x0. The entry code must consume the supplied pointer. Never substitute a guessed address or use a Linux resource as a firmware allocation.

At EL1 and EL2 the stopped ARM64 relay accepted both ends of the modeled pointer range and rejected an initrd touching the last byte of its full memory footprint. Four separate diskless runs reached a test PID 1 using the pinned GKI with QEMU devices. The measured code, data and relevant page intervals agreed at both offsets. These experiments supply the input registers in QEMU. The bootloader's actual PC and x0, memory ownership, physical diagnostic output and custom entry remain unverified.

### CP4A transition review

The [startup comparison](docs/entry.md#cp4a-startup-translation-and-linux-entry)
agrees with the stock kernel boundaries and selects the start of the FDT
reservation for the reviewed ABL path. The primary surface lies inside
the initial normal RAM mapping. The reviewed cache maintenance interval
before Linux excludes the surface. The original registers, display lifetime
and final translation remain unobserved.

| Local report under `build/private/cp4a/runtime-magisk/` | VM cases | SHA-256 |
| --- | ---: | --- |
| `placement.json` | 10 | `6d2ebb4bc303e4571eee4b9dba2faf7a95622200b7b30e943e07403887da9767` |
| `transition.json` | 6 | `7edd66bd1bee521b2020b9206c7feeae00d42470a876546c23a535aec2327f17` |

Six diskless GKI runs reached the test PID 1, six stopped at the relay
review point and four rejected initrd collisions. The synthetic MMU and
HVC tests run on QEMU only. **Keep the hardware decision at STOP.** A
stock placement match provides no writable workspace, safe display update
or proof of custom entry. Keep Android running. These checks need no
partition changes or recovery procedure.

### CP4A marker review

**QEMU only.** The [MMU and marker test](docs/entry.md#cp4a-marker-after-the-mmu-transition)
passed 12 cases across EL1 and EL2. Two direct controls and four relayed
boots reached a Linux test PID 1. Both tree views agreed. Six stale input
cases parked before Linux, and both previous logs failed the fresh token
check. The local summary `build/cp4a/marker/result.json` has SHA-256
`146cc363b4c5b62f3befc8050bf7b8c1e96578c86b1fd6f023e972bd52a7c419`.
This run exercises the pinned Google GKI with virtual hardware.

**Running Android, read only.** The CP4A baseline matched the raw root
nodes to the proc directories and found neither marker family. No custom
code ran on the phone in this test. Reading a marker requires a functioning
kernel and access to the same boot's trees. A reset can lose that evidence.
**STOP** pending a supported custom transport, verified memory ownership
and diagnostics for a hang before Android starts. No phone image was
created by this test and no recovery action is needed.

### CP4A memory map visibility

The [read-only source check](docs/entry.md#cp4a-memory-sources-on-running-android)
matched the running kernel configuration to the pinned GKI. It enables
memblock retention and debugfs. The Android session exposed neither native
UEFI map fields under `/chosen` nor a readable sysfs firmware map. Neither
the privileged shell nor init saw a debugfs mount in the baseline.

**Running Android.** A separately authorized, isolated read-only mount
provided a [matching pair of memblock snapshots](docs/entry.md#cp4a-byte-level-dtb-placement).
The mount was removed. One byte-exact DTB reservation selects the start
of the page window and agrees with the reviewed stock ABL path. This
narrows the stock placement hypothesis without observing the original x0.
Neither the projected initial surface nor the proposed image extension
had a retained reservation. Keep both out of the writable map.

The local report `build/private/cp4a/runtime-magisk/isolated-memory/result.json`
has SHA-256 `172a461b3e093a0e6fe13d3fe64263f1044782fda6573b1ad4ee72efad3fa5ea`.
The 28 placement, transition and marker VM cases passed with the extra
checks, including 12 diskless GKI boots. **STOP** before custom boot.
Firmware ownership and physical early output remain unverified. No
boot image, partition or recovery change was needed.

### CP4A diagnostic access review

**QEMU only.** The [host memory trace](docs/entry.md#cp4a-diagnostic-memory-trace)
passed 46 diagnostic runs and two restored-byte controls across EL1 and EL2.
The [pre-stack checks](docs/entry.md#cp4a-checks-before-the-first-stack-store)
rejected 38 cases with zero stores and unchanged SP. A one-byte initrd
collision at the end of the combined image previously reached the stack.
It now stops before the first write. The adjacent interval passed.
The deepest store on accepted inputs remained 1,040 bytes below the top
of the 16 KiB stack. Only the successful stopped relay also wrote to its
embedded DTB workspace. The local summary
`build/cp4a/access/result.json` has SHA-256
`8a5e56ed4b27b65c5e9fa7c425e9fa9fdf0e40e961b9fcd3710e7c106d18016b`.

**STOP** before a hardware attempt. Only QEMU builds include the
new filter. The bootloader must already have reserved the
whole image before loading it. Dynamic reservations remain unresolved.
The host trace cannot record a hang on the phone. This test requires no
hardware action or Android recovery.

### Guarded Linux marker review

**QEMU only.** The [combined handoff](docs/entry.md#guarded-cp4a-handoff-to-virtual-linux)
passed 28 cases across EL1 and EL2. Two direct boots and four relayed
boots reached the Linux test PID 1. For all four relays the host decoded
an in-memory 20,570,112-byte Android v4 test frame and checked every byte
before loading the decoded payload into QEMU. Twelve invalid layouts stopped
without stores, four incompatible roots stopped before reading the GKI
header, and six stale inputs stopped without writing the tree copy.
The deepest prefix stack store observed was 992 bytes. A separate
interruption at GKI entry preserved the handoff record without reporting
PID 1. Local reports under `build/cp4a/marker/guarded/` are private.

| File | SHA-256 |
| --- | --- |
| `result.json` | `b23c9b6ebac38bcdc7d1e4f86cf3cf188746ca7bdb8cf1a40efc4b1d5eb29325` |
| `interrupted.json` | `f2952f7250c475b4e6dae10097457d0ad09a13207fff8696190a23d527d94fc2` |

The kernel here is Google's GKI with virtual hardware. Physical marker
delivery, XNU entry on the phone, custom transport, firmware memory
ownership and early failure output remain unverified. Keep Android
running. No hardware recovery step is needed for this review.

### December boot image checks

**Offline only.** The [CP4A verifier](docs/entry.md#cp4a-stock-boot-verification)
checked five signed VBMeta blocks and five partition payloads from the pinned
factory files. The kernel memory size of 36,438,016 bytes fits the 192 MiB
comparison in the reviewed ARM64 loader path. The Fastboot download limit
on this build remains unknown. The 20 KiB diagnostic passes the size check
only. It remains unsigned and must stay on the host.

The report `build/cp4a/envelope/result.json` has SHA-256
`ab731289a15489dc300dd2175b570d84149c8b3b550a52eb6fee47ccd4ea8668`.
All 343 host tests passed. The 141 Linux tests covering CP4A and the
handoff are a subset. No device command or partition change was required.

### December external initrd with XNU

**QEMU only.** The [CP4A EFI run](docs/efi-xnu.md#cp4a-external-initrd)
booted the native and prelinked XNU kernels through a clean Mu firmware
build. The md0 profile reached EL0 PID 1 and verified the probe read.
Three wrong-board controls stopped at `arm_vm_init`. All 16 comparisons
of the synthetic external initrd matched. The phone's address and bytes
were never supplied to QEMU. The private archive of 30 files under
`build/private/cp4a/xnu-efi/` includes 12 early XNU logs. The SHA-256
of its `SHA256SUMS` file is
`60f896400f9d145ffcf1055f25b15e0e16dce33042f8fc9213c7a814e563212d`.
All 346 host tests, 12 previous EFI runs and 18 EFI rejection cases passed.
Custom transport and physical observability remain open.

**Additional QEMU store tracing.** Six [traced runs](docs/efi-xnu.md#watching-transient-initrd-writes)
recorded 255,921,348 CPU store callbacks in total, with no unknown stores
or observed writes into the external initrd. The separate write-and-restore
control caught six overlapping stores even though the snapshots matched.
The SHA-256 of `build/private/cp4a/xnu-stores/SHA256SUMS` is
`a2c99339ea735ebd82a9db04f1e9f82bb86c2060dfb74f76088018fa59dd752a`.
All 349 Python tests passed on both Windows and Linux. These callbacks
cannot prove absence of DMA or assign physical RAM to the boot shim.

### December transport review

Run `python -m tools.cp4a_transport` offline. It checks the eight recovery
files and leaves the download limit and fit unknown. The October locked
baseline cannot supply those values. Two stable simulated passes and the
one-byte-over-limit control passed. **No CP4A Fastboot session has been
verified by this tool.**

The [optional USB reader](tools/cp4a_transport.py) requires separate
approval for the Android-to-bootloader transition and read-only queries.
Keep the phone running Android until that review. The tool cannot switch
modes. The user can cancel before Fastboot by leaving the prompt empty.
If already in Fastboot after an approved review, choose **Start** manually
to return to Android. Never infer permission to boot an image from a size
match. See the [observation limits](docs/entry.md#cp4a-usb-size-observation).

### December stock recovery files

Use the [stock file checker](tools/cp4a_recovery.py) before reviewing any change to the installed Android system. It extracts only eight pinned factory images under the ignored `build/private/cp4a/recovery/` directory. It never replaces an existing file. Keep the original ZIP and a separate backup of personal data.

```sh
python -m tools.cp4a_recovery --archive .work/stallion-cp4a.261205.008.b4-factory-1286adac.zip
python -m tools.cp4a_recovery
python -m tools.cp4a_recovery --usb
```

The first two commands run offline. The optional USB check requires an already authorized, fully booted device with the expected unlocked baseline. It compares the reported VBMeta digest with the result of AOSP avbtool on the pinned factory chain. It rejects a changed transport or slot during the check. A match cannot establish installed partition contents or successful recovery. Never use a previous slot observation to select a write target.

The generic ramdisk is in the 8 MiB `init_boot.img` with SHA-256 `3707cab1ac9509e4a90d894f3876b31efbbed1bb13f5bd264ebc9315369fc550`. The kernel resides in `boot.img`. Separate offline checks using AOSP avbtool verified both embedded signatures and their payload hashes. The Python checker compares the original files by digest. A modified copy failed the clean extraction test's subsequent readback.

If a later authorized test changes only the generic ramdisk partition, record the exact build and affected slot before the change. Stop on failed startup. Reconfirm product, bootloader, affected slot and the original image digest before seeking separate approval for a targeted restore. Do not switch slots, relock, change verification settings or run a full factory restore as part of this check. Recovery on the phone remains untested.

### Reproduce the offline checks

Use the pinned [Mu toolchain](docs/uefi.md#build-the-stallion-review-volume) with Python LZ4, device-tree-compiler, libfdt, QEMU and AAVMF. Run from the repository root. The preparation step can run on a separate host with `--libfdt` pointing to its local library. Copy only the ignored `build/cp4a/inputs/` directory and the private observation summary to the local build environment.

```sh
python3 -m tools.cp4a --archive .work/stallion-cp4a.261205.008.b4-factory-1286adac.zip
python3 -m tools.cp4a --edk2 .work/mu-core --mu .work/mu-stallion --observation build/private/cp4a/observation.json
```

The private JSON input comes from an independent ABL observation checked against the same build. It includes `soc_dtb_index`, `dtbo_matched`, `compressed_kernel_length_match`, `copy_lengths_match`, `copy_order`, `padding`, `copy_total`, `remaining`, `secure` and `initrd`. Secure DRAM and secure page tables appear in that order as half-open integer pairs. Use the same encoding for the initrd. The checks establish consistency only. Without an authentic observation stop after input preparation.

All 232 Python tests passed. QEMU checked 200 ARM64 entries, four partial tree replays and 80 guarded framebuffer cases. Both EL1 and EL2 rejected a single byte crossing the secure boundary. All 76 negative screen controls preserved the buffer. Both the direct and dedicated-owner fixtures reproduced the reviewed scanlines at EL1 and EL2. Four generic EFI cases passed, including rejection of a missing board tree. The two builds matched byte for byte for the entry diagnostic, EFI application and FV. The legacy CP3A build reproduced the previous three digests and passed its 132 entry and 22 screen cases.

## October CP3A evidence by environment

| Environment | Confirmed | Remaining boundary |
| --- | --- | --- |
| Android read-only checks | The USB checker requires the pinned Stallion MP1.0, Tensor G4, 8 GiB, CP3A.261005.005, DTBO index 8 and bootloader stallion-17.0-15819938. | Keep the current lock state, slot and observations local. Recheck after any software change. |
| [Offline Google ZIP](docs/unixnu.md#inspect-android-17-boot-partitions) | Whole-file SHA-256 matched. Four merged DTBs matched the MP overlay 0x61306 revision 0x10000 and panel profile. Header, bounds, LZ4 and AVB structure checked. | Signature acceptance and actual load addresses remain untested. |
| [Factory display lifetime](docs/uefi.md#checking-display-memory-lifetime) | The packaged driver contains reserved-memory registration and release calls. All three DECON nodes lack `memory-region` in all four factory trees. | The bootloader may edit the DTB. Later Android allocations cannot establish the boot-time address or its lifetime. |
| [QEMU EFI](docs/efi-xnu.md) | Native XNU passed 20 checkpoints. Prelinked XNU reached root discovery. The md0 guest reached 37 checkpoints, including an EL0 PID 1 that read a fresh 32-byte test file. | The runtime used virtual GICv3, timer and ramfb devices. It did not boot Android hardware or production Apple userspace. |
| [QEMU text console](docs/efi-xnu.md#gop-to-xnu-text-console) | XNU mapped the EFI framebuffer, preserved its padded stride and rendered recognizable kernel text in all three profiles. Three wrong-board controls preserved the EFI card. | This does not establish an address, pixel layout, display routing or cache policy on the Pixel. |
| [Stallion review FV](docs/uefi.md#build-the-stallion-review-volume) | Dedicated DSC/FDF, ARM64 application, board and GOP checks. The generic QEMU EFI host was rejected for missing suitable DTB evidence. | This application needs existing Boot Services. No phone SEC, DXE or framebuffer startup is established. |
| [ARM64 status card](docs/entry.md#qemu-status-card) | The QEMU-only renderer produced distinct EL1 and EL2 images in guest RAM. Twenty rejection cases preserved the entire guarded surface. | The test has no scanout device. The offline Android diagnostic has no renderer. |
| [ARM64 entry](docs/entry.md) | 132 QEMU cases including framebuffer routing and bootloader memory conflicts. All four merged Android 17 DTBs reported 0xe0 on both EL1 and EL2. The additional layout check caught both out-of-bank VM placements with unmodified trees. | The sample parks with results in CPU registers. There is no verified on-phone way to observe those registers. |
| [QEMU entry marker](docs/entry.md#single-input-tree-and-bootconfig) | At EL1 and EL2 the diagnostic passed a virtual tree to the original Google kernel at two placements. Test PID 1 verified the marker, synthetic command line and bootconfig. The [large ramdisk tests](docs/entry.md#ramdisk-size-and-fragment-checks) used four synthetic LZ4 archives with factory-matched compressed lengths. | The VM owns the image and kernel placements. The live DTB size, vendor fragment selection, Android ramdisk handoff, marker visibility and custom entry remain unverified on Pixel. |
| [QEMU Linux ramoops](docs/ramoops.md) | The original Google kernel recovered console and pmsg markers across a virtual reset in three independent trials. | The virtual machine used a synthetic DTB and test initramfs. Pixel RAM retention and an authorized way to recover early firmware logs remain unverified. |
| [Combined handoff](docs/entry.md#contiguous-diagnostic-and-kernel) | One contiguous diagnostic and GKI block reached PID 1 with a virt tree. A separate stopped build accepted only augmented synthetic Stallion layouts. | All four unchanged factory trees failed review. The stopped build cannot enter the GKI. The offline v4 wrapper has QEMU magic and lacks authentication metadata. |

The physical modem, PCIe link, DMA, radio and storage are outside the entry diagnostic. The EFI and Android samples are separate. The Android v4 file contains a DTB reader only. It cannot launch EFI or XNU.

## Stock Android control

A separately authorized Stallion trial used only the complete Google CP3A.261005.005 `boot.img` from the checked factory archive. Fastboot acknowledged both the transfer and the boot request. Android reached its setup screen according to the operator. USB disappearance alone would have been inconclusive. No partition flash or slot change was requested.

The stock kernel matches the installed build. The observed screen cannot distinguish execution of the downloaded bytes from a fallback to storage. It does not demonstrate acceptance of a custom image, any specific load address, or entry into EFI or XNU. A custom trial still needs a unique observable marker, a reviewed recovery plan and separate authorization.

For offline verification only, run `python tools/review_image.py --check-stock build/first-entry/stock-cp3a.261005.005-boot.img`. This checks the entire 64 MiB file against the pinned digest before inspecting the v4 layout, kernel and embedded metadata. It has no device transport. Keep raw observations and all binaries local.

## What blocks a first custom attempt

The [vendor header check](docs/entry.md#bootloader-memory-evidence) rejects the address fields in both Google vendor images. They match packaging defaults, fall outside the inferred RAM and imply overlaps. The bootloader's actual choices must be established independently. The offline image size and matching stock partition extents cannot resolve this.

1. **Transport and trust.** The [AOSP fastboot protocol](https://android.googlesource.com/platform/system/core/+/main/fastboot/README.md) describes a RAM boot command. The stock control confirms command acceptance for that file only. The [Android device state rules](https://source.android.com/docs/security/features/verifiedboot/device-state) require a trusted signature when locked. The offline sample has no GKI signature, AVB footer or PE stub. Never use it as a transport test. A lock-state change can erase user data under the [Android unlock flow](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking) and is outside this review.
2. **Memory ownership.** Stock DTBs show only the low 2 GiB bank. Earlier Android observations imply 8 GiB in four banks, with holes. The [factory GCF](docs/entry.md#bootloader-memory-evidence) describes a 4 MiB ABL candidate. The reviewer excludes it even when absent from the input tree. The live extents of ABL, pKVM guest firmware, secure DRAM and secure page tables are unknown. Dynamic pool placement, the bootloader's image and DTB placement, initrd and the active framebuffer must be accounted for before assigning the firmware, stack, heap or XNU memory. No address from QEMU or Komodo is a substitute.
3. **Observation.** The [Komodo board](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/board.toml) uses a [caimito platform description](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Platforms/Google/caimitoPkg/caimito.dsc) with a different RAM assumption and display geometry. Matching the Stallion 1080 x 2424 panel, Exynos UART, GICv3 and 24.576 MHz timer descriptions alone does not confirm early access. Establish an authorized debug capture or verified bootloader display handoff first. An unchanging logo, black screen, USB disconnect or watchdog reset is inconclusive.
4. **Recovery.** Confirm a current backup, supported recovery path and matching official software before any future test. Recovery after a failed custom boot remains untested.

The [ABL text review](docs/entry.md#bootloader-tree-diagnostics) found no evidence that `dtbdump` is a readable Fastboot variable or that it returns the tree passed to the kernel. Keep the phone in Android. The next useful input is an authorized post-fixup DTB with known provenance and independent evidence of image placement and early output.

## Repeatable Android observation

With Android already running and an authorized USB cable, run the following on the host. Keep any saved report under the ignored `build/` directory.

```sh
python tools/phone_review.py --usb
```

The command pins the USB transport, even if wireless ADB is active. It checks Android boot completion, a locked green boot, the slot, firmware identity, bank topology and no-map names. An access denial on one of the eight targeted memory descriptors yields a null range. Unexpected lengths, disconnects or a changed baseline fail the check. The separate `--device` mode remains available for selected ADB observations without the USB baseline requirements.

The display size, DSI connector and DT node names only describe Android. They cannot establish a framebuffer address, early console access, interrupt delivery or safe RAM ownership. A bootloader report of `get_unlock_ability=1` concerns permission to unlock. It establishes neither an unlocked state nor RAM boot support. A changed build requires a new matching [Google release](https://developers.google.com/android/images#stallion) and a new offline review.

The [USB-C review](docs/uefi.md#usb-c-and-uart-capture) keeps the boot arguments, controller binding, USB mode and driver parameter separate. Even a matching controller and enabled serial driver cannot establish that UART is routed to an external connector. Leave debug adapters disconnected until the exact board routing and signalling voltage are confirmed.

Stop after reporting the observations. Any change of device state requires a new explicit owner decision. If a later review needs bootloader evidence, specify exactly which read-only observations are needed and request permission before leaving Android. There is no automated boot, flash or unlock step.

The [Android previous-boot check](docs/ramoops.md#android-previous-boot-reports) compares DropBox tag metadata without reading entries. Android can provide a separate bugreport path. The USB check never triggers collection. Generating a report on the phone requires separate authorization because it creates files and collects sensitive diagnostic data.

## Android after setup

For an already unlocked Pixel that has finished Android setup, use `python tools/phone_review.py --usb-after-setup` with an authorized USB connection. This separate read-only check requires the pinned board, build and bootloader, a completed Android boot, completed user setup, a stable slot and consistent [unlocked boot state](https://source.android.com/docs/security/features/verifiedboot/boot-flow). Keep its output local and separate from the locked `usb-review.json`. Compare the slot with the earlier private observation. Stop on any discrepancy.

This observation cannot identify the boot source, prove that a downloaded image executed or establish readiness for a custom boot. The original `--usb` mode still requires a locked green baseline.

### Check handoff evidence over USB

Use the existing private post-setup record containing the `setup` object. Do not replace it with a simulated report or a fresh observation from a different build or slot. From the host with Android already running and USB debugging authorized, run

```sh
python tools/phone_review.py --usb-handoff build/first-entry/usb-after-setup.json
```

The command pins one USB transport, compares the saved setup and slot, checks the MP overlay, reads the bank and exclusion descriptors and checks the two chosen initrd properties. It repeats the setup observation before returning a summary without addresses, serial numbers, slot names or device-tree contents. The VM prefix is only a presence check. A zero process exit means the observation completed. It grants no boot authorization.

Unreadable bounds or incomplete bank and exclusion evidence leave the placement review open. When both initrd endpoints are readable, the checker requires one inferred bank and rejects overlap with the reference exclusions, GCF or additional readable reservations. Even full visibility after Linux boots cannot establish who owned the kernel, DTB, stack or framebuffer at firmware entry.

To retire this blocker, obtain a board- and build-matched bootloader handoff description or an authorized early trace covering the loaded image extent, input DTB, initrd, firmware reservations, framebuffer and their lifetimes. Review a supported authenticated transport and an independent observation channel before considering a device attempt. Keep Android running in the meantime.

The [ABL diagnostic inventory](docs/entry.md#bootloader-tree-diagnostics) identifies a possible DTB export facility. Mode changes, retrieval, snapshot timing and retail device support remain unverified. A separately approved Fastboot variable query could establish whether the device exposes a status variable. An unknown variable is inconclusive. Stop there without trying an OEM command, changing flags or fetching staged data. Returning to Android also needs an agreed action.

## Offline comparison with bootloader observations

The [comparison tool](tools/fastboot_review.py) has no device transport. It accepts observations from a separately authorized read-only bootloader session. Keep the USB baseline, slot, OEM setting and all device results local. The host cannot establish that two saved observations came from the same phone. Verify USB identity across the transition and repeat the observation after any update or slot change.

Use the [offline image and stock reports](docs/entry.md#host-reproduction) together with `build/first-entry/usb-review.json` from the same Android baseline. Keep only the following fields in the ignored `build/first-entry/fastboot-observation.json`. Use a single JSON object with string values. Replace `S` with the observed active slot letter.

- Record `product`, `version-bootloader`, `secure`, `unlocked`, `is-userspace`, `current-slot`, `slot-count`, `slot-successful:S`, `slot-unbootable:S` and `has-slot:boot`.
- Record `max-download-size` and `partition-size:NAME_S` as hexadecimal strings with the `0x` prefix for `boot`, `init_boot`, `vendor_boot`, `vendor_kernel_boot` and `dtbo`.
- Record `get_unlock_ability` as a string. Either setting leaves the locked baseline intact. A value of `1` only indicates OEM unlock eligibility. An actual unlock requires a separate owner decision and a verified backup because [Android's unlock procedure](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking) resets user data.

Run `python tools/fastboot_review.py` on the host. The comparison requires the production bootloader, a locked green Android baseline, the same successful bootable slot and five partition sizes equal to the pinned factory files. It rechecks the local v4 sample and its reported size limits. It cannot verify partition contents, RAM placement, temporary boot support or signature acceptance. Both OEM settings leave `physical_boot_ready` false. Never use a download or a boot request to test this check.

## Acceptance and recovery for a future approved run

The entire Stallion ramoops reservation belongs to Android. Leave it excluded from firmware and XNU allocations. The local USB report tests access without reading log contents. An absent or unreadable file gives no evidence of retention or boot success.

The [Tensor debug review](docs/ramoops.md#tensor-debug-reservations-and-abl-logs) also leaves the bootloader, Debug Snapshot and kernel information reservations untouched. None of the four pinned factory trees connects `/dss` to `bldr_log_reserved` or `dss_log_reserved`. Neither the driver bindings nor an Android bootloader log header can satisfy the observation requirement.

- Confirm model, exact firmware and slot, authorization, verified image provenance, supported temporary transport, image load ranges, observable output and an agreed stop condition. Review the actual candidate digest again. Keep device drivers and DMA disabled during first entry.
- For the first diagnostic, require an independently observed entry marker and a coherent Stallion DTB report. An EFI milestone additionally requires verified memory ownership and a successful handoff. XNU success requires a distinct kernel checkpoint such as `arm_init`. Never infer these from a host screenshot.
- Stop on any mismatch, unexpected prompt, missing output or exception. Do not retry automatically or change partitions, slots or verification settings. A diagnostic can park indefinitely. Preserve the visible state and report it to the owner.
- If a separately authorized future attempt leaves the phone frozen with the display on, [Google's frozen Pixel instructions](https://support.google.com/pixelphone/answer/6377386?hl=en) describe a power-button restart. That would require separate owner approval here. A RAM-only test must leave stock storage intact. Check that normal Android starts on the recorded slot and matches the prior build before calling recovery successful.
- If Android cannot start, stop and consult Google support. [Google's full OTA recovery packages](https://developers.google.com/android/ota#stallion) provide a stock recovery option for compatible devices. Verify the exact supported build and update restrictions first. An OTA writes software and requires separate authorization. Factory reset, a downgrade and a factory-image flash are outside this plan.

## Local artifacts and SHA-256

Paths are relative to the checkout. These values describe the reviewed local build. Recheck the digest after every rebuild. The generated files, firmware, kernels and logs stay outside Git.

| Local path | SHA-256 |
| --- | --- |
| `build/first-entry/stock-cp3a.261005.005-boot.img` | `111d6dc158fc2f8fe81124ccb1f54b1da9246b314a54cc0d790b06de3efaeccf` |
| `build/ramoops/gki.Image` | `64b06bf6d4425ac8fafb6a9389c5a68d6abefc05f8bf855b620a5b5751cc0e72` |
| `build/first-entry/entry.Image` | `f40d9f92ce6108295e40adefb12f57f0b4b70fd9471b4926d0d2333679148f42` |
| `build/first-entry/OFFLINE-ONLY-stallion-v4.img` | `bbf13b360ccc2588f92dae36f4419148b999d280f54674323cf466fa9b08e853` |
| `build/uefi/StallionReview.efi` | `c661eb1bc47684497c2a7c34adb7563fc59a7ef469de1d972aeeda9277a8ad58` |
| `build/uefi/STALLION_REVIEW.Fv` | `d01f8cb4629d5632d49ca74c5e2effce4d6d53f4767247689e28d2418a32cecd` |
| `build/bootshim/xnu.Image` | `db0a5663dfde47b24e57e957510f98e64825e10351a98025f568868fa61e9b45` |
| `build/bootshim/xnu.dtb` | `5ca294348517eb0af898508ded634c187b1af7f8dc0a8104fdc40f2b4cb31de0` |
| `build/bootshim/XnuLoader.efi` | `ff76b1e21bfd86d89a9449b341955f76b67dfc03b17b30bb86144e0b480f694c` |
| `build/unixnu/stallion-native/kernel.macho` | `1e6b70803c56551df05d864346a0252cc3b7d7b1e33e51044e74415f3c66f4ac` |
| `build/unixnu/stallion-prelink/kernel.macho` | `78248989d4507b8897c96c331a1d468e6111ad42ef30b3f480ad0c45b7d02b20` |
| `build/first-entry/vm-screen/entry-el1.png` | `d58905358c31a257c01a2dc578ea9cdcd1f21da9a11ecb874acbc4b16ce62f52` |
| `build/first-entry/vm-screen/entry-el2.png` | `c05da39ef4904270e54de6b772a59445291a15d5a850f8d64f1bdd069113a744` |

## Test record

All 206 Python tests passed. The seven BootShim modes passed 196 QEMU cases, including 32 new initrd cases. In the old capture build, a ramdisk at the DXE heap base reached HOB construction. SEC now rejects this case before writing the first HOB at both EL1 and EL2. The copy performed by BootShim and the initial stack still precede this check. Neither placement has been proven on the phone.

[External initrd preservation](docs/efi-xnu.md#external-initrd-preservation) passed with native, prelinked and md0 EFI guests and all three wrong-board controls. Each run used a fresh synthetic 50,164,992-byte ramdisk. QMP readbacks at SEC and XNU entry matched every byte. The same three profiles without an external initrd and their controls passed. Both sets reached 20, 26 and 37 checkpoints respectively on the matching board. Only md0 reached the test PID 1. All 18 malformed EFI inputs stopped before exit. The clean firmware rebuild reproduced `xnu.Image`, `xnu.dtb` and `XnuLoader.efi` with existing kernel binaries. All 13 table digests were rechecked.

### Stallion metadata review

The 204-test run checked 24 DTBs offline across the four MP inputs. The reader identified four unchanged trees, accepted eight modeled descriptions and rejected twelve ABL mismatches. QEMU ran 48 Stallion handoff cases. Ten modeled layouts reached `review_stop` and 38 stopped earlier, including all six wrong ABL cases at EL1 and EL2. No Stallion case entered the kernel.

The 132 ARM64 diagnostic cases, 22 display checks, four virtual ramoops cases and four generic EFI tests passed. All 68 virtual marker logs matched their hashes. Fresh builds reproduced the diagnostic, Stallion EFI application and review FV byte for byte. Generic QEMU firmware still lacks the required Stallion metadata.

The local `build/first-entry/vm-handoff/OFFLINE-ONLY-review.v4` roundtrip produced 20,520,960 bytes with SHA-256 `d46531279c8d09ff81a5687a679e264664289bd1b86401250e1d932fadd96af6`. The digest identifies this VM run only. A new fixture token changes it. The image is unsuitable for any physical transport test. The separate regular diagnostic was rebuilt for the ABL checks. The original stock control remains unchanged.

### Earlier runs

All 200 Python tests passed. The factory reader verified both vendor v4 headers and the ABL diagnostic text against the pinned ZIP. The offline DTB reader saw a single bank and no initrd properties in all four unchanged MP trees. Four temporary augmented copies exercised the four-bank and additional reservation checks. One synthetic FDT reservation intersected the ramdisk and was flagged. No capture from a running bootloader was used.

The USB observation tests bring the Python total to 193. They cover access denial, mixed cell widths, bank crossings, reservations, a changed session, a stale baseline and a marker-shaped directory. The generated exclusion header and 13 artifact digests in the table are unchanged. Keep device-specific results local.

The combined VM block passed at two placements and both exception levels. All 68 marker cases matched their log digests. The separate Stallion review ran 42 cases, with ten synthetic stops at the handoff boundary and 32 rejections. The pinned kernel never executed with a Stallion tree. The 190 Python tests, 132 ARM64 diagnostic runs, 22 screen cases and four virtual ramoops cases passed.

The latest 62 entry marker runs yielded 14 matching markers, two direct controls, six expected PID 1 errors and 40 stops. The six additional cases exercised the 50,164,992-byte synthetic ramdisk, a wrong fragment and a reservation on the last page. All log digests matched. The pinned Android 17 ZIP passed the offline fragment check. All 185 Python tests, 132 ARM64 entry cases, 22 display cases and four virtual ramoops cases passed. The ordinary entry image and offline v4 digest are unchanged.

The relocated kernel, input tree and ramdisk passed at EL1 and EL2. The 56 marker cases produced 12 matches, two direct controls, four expected PID 1 errors and 38 stops. The checks include three conflicts beyond the last kernel file byte and a successful adjacent ramdisk. All 56 log digests, 181 Python tests, 132 ARM64 diagnostic cases, 22 screen cases, four virtual ramoops cases and 13 artifact digests passed. The relative GKI placement belongs to QEMU only.

The embedded buffer passed both placements and the exact capacity boundary at EL1 and EL2. The 40 marker runs yielded ten node matches, two direct controls, four expected PID 1 errors and 24 stops before Linux. All 40 transcript digests matched. All 178 Python tests, 132 ARM64 diagnostic cases, 22 display cases and four virtual ramoops cases passed. All 13 artifact digests above matched. The local report is `build/first-entry/vm-signal/signal.json`.

The single-input experiment added 20 cases to the 12 marker controls. Two recovered the marker, four produced the expected PID 1 errors and 14 parked before Linux. All 32 logs matched their digests. All 176 Python tests, 132 ARM64 diagnostic runs, 22 screen cases and four virtual ramoops cases passed. All 13 artifacts in the table above retained their recorded digests. The VM-only image stays outside the offline v4 packer.

The VM entry marker passed 12 cases. Four transferred reference or wrong-board findings, two direct kernel controls retained the placeholder and six invalid inputs stopped before Linux. All 172 Python tests, the 132 ARM64 diagnostic runs, 22 screen cases and the four virtual ramoops cases passed. The ordinary entry binary retained its SHA-256. Test logs and run identifiers stay local.

The display memory lifetime reader passed the 167-test Python suite and a full factory ZIP check. Negative cases cover misplaced ELF references, conflicting GKI banners, incomplete DECON inventories, stale device links, a changed USB session and mismatched module identifiers. A module with an unreadable ID remains unverified.

The ARM64 card change passed 161 Python tests and 22 additional QEMU runs. Both positive runs matched their full RGB scanline digests, including the EL digit. The 20 other runs left the test buffer unchanged. The ordinary 132 entry runs passed again. The regular ARM64 diagnostic and offline v4 package retained their previous digests.

The [display link checks](docs/uefi.md#checking-stallion-display-ownership) passed 132 ARM64 entry runs, four generic EFI checks, the native metadata test and 158 Python tests. The 22 new QEMU runs cover the controller, optional panel and connector at EL1 and EL2. All four stock trees still lack sufficient evidence of a bootloader framebuffer. No custom image ran on the phone.

The post-setup reader passed the 158-test Python suite. Synthetic tests reject missing boot properties, an incomplete setup and a slot change during observation. The locked baseline still rejects an unlocked session.

The stock control verifier matched the factory layout report. All 156 Python tests passed, including rejection of a diagnostic-sized file, truncated and oversized files and a same-size substitute.

The offline bootloader comparison passed the 155-test Python suite. Synthetic controls cover both OEM settings, a different board or firmware, userspace fastboot, slot and lock conflicts, missing or duplicate fields, malformed sizes and a one-byte limit violation. No hardware results are stored in the repository.

The factory bootloader review passed 151 Python tests, the EFI C checks, fresh ARM64 and Mu review builds, four generic EFI checks and 110 ARM64 entry runs. The 16 additional runs cover initrd and display ranges around firmware reservations at EL1 and EL2. A one-byte initrd overlap with ABL raised the conflict bit. Exact adjacency passed. The offline packer checked the updated report against the pinned Android 17 ZIP and verified the v4 round trip. These tests exercise the diagnostic only.

The EFI console change passed 146 Python tests, the C suite, ARM64 and ARM64e link checks, the separate ARM64 handoff diagnostic and 164 QEMU cases across seven BootShim modes. A clean firmware build used the existing native and prelinked kernel binaries. The three EFI runs reached 20, 26 and 37 checkpoints. Each passed the debugger mapping checks and the independent QMP kernel text check. All 18 malformed EFI inputs were rejected before exit. Keep the screen captures local alongside the debug reports.

The [Stallion display review](docs/uefi.md#checking-stallion-display-ownership) passed 143 Python tests, a fresh Mu review volume build, four generic EFI checks and 94 ARM64 entry cases. The new 24 runs check framebuffer metadata only. The pinned factory ramdisk contains the expected handover markers. All four original merged trees still lack both a DECON buffer reference and a chosen simple framebuffer. The updated offline diagnostic cannot display a result on the phone.

The host suite passed 141 Python tests after adding the Tensor debug checks. Coverage includes changed phandles, malformed reservations, ambiguous permissions, duplicate ABL headers, long unrelated lines and failed logcat commands. Twelve temporary report fixtures containing existing QEMU serial traces previously passed the offline scanner. These synthetic ZIPs exercise parsing only. Keep actual reports and device-specific results local.

The [ramoops experiment](docs/ramoops.md) passed 129 host tests and three rounds of four QEMU cases, spanning 18 Linux guest starts. Each round used a fresh token. The positive run recovered both channels. New VM, absent backend and missing pmsg controls behaved as expected. This experiment used the Google kernel with a test PID 1. It did not exercise XNU or change the EFI firmware.

The USB-C update passed 124 host Python tests, the two pinned Type-C reference checks and the offline factory comparison across four merged trees. This update changed host tools only. The prior QEMU results below cover the existing firmware binaries.

The [UART0 review](docs/uefi.md#uart0-and-console-evidence) passed 119 host Python tests, 70 ARM64 entry boots and the generic EFI host suite. Eight modified DTB runs raised the expected UART mismatch on QEMU. The updated review application and entry image inspect metadata only. No physical serial transmission was attempted.

The [display handover update](docs/uefi.md#where-the-display-address-comes-from) passed 114 host Python tests, 62 ARM64 entry runs and 164 QEMU cases across seven BootShim modes. The SEC tests include two accepted framebuffer references and nine rejected descriptions. The rebuilt EFI chain reached 20, 26 and 37 checkpoints respectively in native, prelinked and RAM disk mode, using the existing kernel builds. All three wrong-board controls and twelve malformed EFI inputs behaved as expected. The host repacked the offline diagnostic after checking the updated placement evidence.

The previous host review also ran C and C++ checks, ARM64 and ARM64e link checks, the SecureDT reader and the standalone interrupt diagnostic. Clean Linux build directories were used for the Mu firmware and review volume. The Android entry tests and the generic EFI host tests were separate.

The independent storage profiles still mount APFS read-only as data, verify the 8193-byte file and read SystemVersion.plist from the 21H461 restore volume. The direct userspace mount remains denied. Root authentication still returns EAUTH (80) on the available APFS root probes. See [storage results](docs/storage.md) and [system root limits](docs/system-root.md). An accepted installed snapshot and corresponding authentication material remain unverified. No authentication policy was changed.
