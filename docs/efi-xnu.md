# Boot Stallion XNU through Mu EFI in QEMU

The [EFI application](../tests/dxe/Loader.c) reads the original local Mach-O and a separate metadata file through Mu FAT. This exercises BootShim, SEC, DXE, BDS, the loader and XNU together. All addresses and device mappings below belong to QEMU virt. The VM disk is a trusted local input. These tests neither authenticate arbitrary EFI or kernel files nor produce a phone image.

## Reproduce

Use the [Mu build environment](uefi.md#exit-boot-services-and-check-the-arm64-handoff) on x86-64 Linux, including mtools, LLVM 20 and QEMU 8.2.2. Prepare the [native kernel](linux.md) and, for the last two profiles, the [prelinked kernel, TrustCache and guest-init](prelink.md). Run inside the Linux environment with local QEMU and llvm-nm on PATH.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --xnu
python3 tools/xnu_virt.py --efi
python3 -m tests.efi_reject
python3 tools/xnu_virt.py --efi --prelink
python3 tools/xnu_virt.py --efi --prelink --ramdisk
```

The first command builds `xnu.Image`, `xnu.dtb` and `XnuLoader.efi` in `build/bootshim`. Each execution creates a fresh 64 MiB FAT12 volume with 32 KiB clusters. The host checks every file after copying. Only this disk is preloaded at `0x60000000`. The kernel and the direct runner's trampoline are never preloaded into the XNU window. QEMU starts the shim with a single virtual CPU, GICv3, a 24.576 MHz counter and LPA2 disabled to match the SEC translation setup. The VM uses a dedicated 8 MiB heap and a read-only disk mapping.

## External initrd preservation

Use the same Linux workspace with `fdtget` installed. The optional test adds a Linux initrd to QEMU separately from the virtual FAT disk and XNU's md0.

```sh
python3 tools/xnu_virt.py --efi --external-initrd
python3 tools/xnu_virt.py --efi --external-initrd --prelink
python3 tools/xnu_virt.py --efi --external-initrd --prelink --ramdisk
```

The host generates four synthetic LZ4 fragments using the [factory length profile](entry.md#ramdisk-size-and-fragment-checks), a fresh marker and a synthetic bootconfig trailer. The combined size is 50,164,992 bytes. These bytes are never executed. At the first SEC instruction, GDB reads the actual DTB via x0 and the harness checks the initrd endpoints supplied by QEMU. With the guest paused, QMP saves that physical interval for a full comparison with the source. The test repeats the comparison at the physical Mach-O entry after ExitBootServices. The two readbacks check the endpoints of the experiment. They cannot detect an intervening write restored before the second stop.

The debugger reports under `build/xnu-virt/external-efi-*.json` include the source digest, byte counts and virtual machine address. The standard runs keep their existing output names. Both positive and wrong-board runs require both comparisons. Only the prelinked `--ramdisk` profile mounts the independent md0 and exercises the local PID 1. This test supplies no evidence of physical Stallion placement or bootloader fragment selection.

### CP4A external initrd

The December test uses the private [CP4A observation](../FIRST_BOOT.md#reproduce-the-offline-checks)
to validate partition order, padding and the total extent. Run from the repository root.

```sh
obs=build/private/cp4a/observation.json
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs"
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs" --prelink
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs" --prelink --ramdisk
```

Only the length from the private record is used to generate the fixture.
The four synthetic LZ4 fragments use December lengths. The two vendor_boot
fragments stay contiguous. The partition copies include 19 and 9 bytes
of alignment padding. Their combined 51,182,691 bytes leave 32,769 bytes
for zero fill and a synthetic bootconfig in this observation. QEMU supplies
its own address. The external data is independent of the XNU md0 fixture.

The three matching-board runs and three wrong-board controls passed.
All six compared the full 51,215,460 bytes at SEC and physical XNU entry.
The matching-board runs repeated the readback at `kernel_bootstrap`.
The ramdisk profile checked it again at the final EL0 breakpoint, where
PID 1 had read the 32-byte probe. This gives 16 complete comparisons.
An incorrect board ID stopped each control at `arm_vm_init` before console
creation. Inspect the private `build/xnu-virt/cp4a-efi-*` reports for
the checkpoints, logs and screens. The checks use the QEMU memory map
and cannot establish physical RAM ownership on Stallion.

### Watching transient initrd writes

Equal snapshots can miss data that was overwritten and restored. On the
single-vCPU Linux host setup, use the [QEMU 8.2.2 plugin header](https://github.com/qemu/qemu/blob/v8.2.2/include/qemu/qemu-plugin.h)
already pinned in `tools/cp4a_access.py`. This requires TCG plugin support,
cc, Clang and llvm-objcopy. The header stays outside version control.

```sh
header=.work/qemu-plugin.h
obs=build/private/cp4a/observation.json
python3 -m tests.efi_stores --header "$header"
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs" --store-header "$header"
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs" --store-header "$header" --prelink
python3 -m tools.xnu_virt --efi --cp4a-initrd "$obs" --store-header "$header" --prelink --ramdisk
```

The [observer](../tests/efi_stores.c) starts with QEMU and classifies each
reported CPU store using the [plugin memory API](https://github.com/qemu/qemu/blob/v8.2.2/plugins/api.c#L252).
It checks overlap by physical address and access width. SEC's actual x0
tree must independently agree with the watched interval. The EFI drawing
operations in virtual ramfb serve as a positive control. The debugger reads
the counters with the guest stopped at physical XNU entry and again at the
final stop. The second total must advance. Unknown stores, an overlap,
changed bounds or a silent observer fail the run.

The separate control writes and restores the first and last bytes and a
word spanning the end. The two memory snapshots match, but the observer
must reject six overlapping writes. Three outside writes are excluded.
The control runs in a separate VM without the boot disk or XNU.

The six traced runs produced `cp4a-stores-efi-*` reports. No reported CPU
store intersected the external initrd. Counts vary with timing. Coverage
is limited to QEMU's CPU memory callbacks, using the reported first physical
address and width. It excludes DMA, host writes and any accesses omitted
by the emulator. It cannot establish behavior on the physical Pixel.

## Handoff and evidence

The [reader](../tests/dxe/Kernel.h) checks the command table and thread state, bounds file and memory extents, rejects overlaps and permits entry only in file-backed executable code. It copies each segment, zeroes the remainder and protects read-only segments. Kernel memory stays execute-never under EFI. The upper 2 MiB contains boot arguments, the ADT and any selected guest fixtures. The loader verifies the EFI memory map before installation, reacquires it after changing mappings and checks it again after exit. The physical entry path requires EL1, masks interrupts, synchronizes caches and disables EFI translation before branching. XNU establishes its own mappings.

The [debugger](../tools/xnu_virt.py) checks the entry PC, x0, x1 through x3, SP and DAIF. It compares the first 4096 image bytes, 64 entry bytes, the entire argument block and ADT to an independent reference. That reference uses the direct runner's bytes with the six expected VM video fields filled in separately. It checks execution through high virtual addresses in `arm_init`, `SecureDTInit`, `arm_vm_init` and `kernel_bootstrap`. The board probe must return disabled. The wrong-ID control also invalidates the EFI map key once and must report a board mismatch.

| Clean EFI run | Entry PC | x0 | Checkpoints | Last observed result |
| --- | --- | --- | ---: | --- |
| Native | `0x80424488` | `0x81400000` | 20 | Stopped at trust cache initialization |
| Prelinked | `0x83414488` | `0x84800000` | 26 | Sampled root discovery wait |
| Prelinked with md0 | `0x83414488` | `0x84800000` | 37 | EL0 PID 1 read the expected fresh 32-byte probe and closed it |

The RAM disk profile retains the two pinned original trust caches and the existing VM-only trust entry for the locally built test program. It verifies Image4, policy state, timer interrupts and the mockfs mount. It makes no claim about a production APFS root, an Apple userspace boot or phone peripherals. All [18 malformed input checks](../tests/efi_reject.py) must stop inside EFI before exit. Six of these supply a nonzero field in the disk's video block.

## Early XNU boot logs

The EFI runs of `tools/xnu_virt.py` save the guest's XNU message ring while
the debugger has the CPU stopped. The host writes each snapshot before
resuming. Read `early_logs` in the matching JSON report for byte counts,
SHA-256 digests and marker checks. The private files follow the pattern
`build/xnu-virt/<profile>.<symbol>.log`. The final `<profile>.log` remains
separate. Each snapshot contains the available ring up to that point, so
concatenating them would duplicate lines.

| Breakpoint | Observed in the pinned EFI guests |
| --- | --- |
| `_PE_create_console` | First 197 bytes, including `kprintf initialized` |
| `_PE_init_cpu` | Screen setup and early platform warnings |
| `_kernel_bootstrap` | Same 587 bytes as at CPU initialization |
| `_kernel_bootstrap_thread` | BANK initialization and additional messages |

The early platform code reported missing interrupt-controller and CPU debug
interfaces. The separate prelinked GIC driver later counted timer interrupts.
These observations apply only to QEMU. A panic or debugger breakpoint at EL1
also triggers a best-effort read. An uninitialized ring can yield no log.
The snapshot captures messages available at function entry. It does not
include a subsequent panic backtrace or provide retention on the phone.

All six EFI profiles (native, prelinked and ramdisk, each with and without
external initrd) produced four snapshots each. All six wrong-board controls
stopped before console creation. In a separate host interruption test, raising
an exception immediately after the first save left a failed report, the
verified first snapshot and no final log. No panic was induced.

## GOP to XNU text console

The QEMU firmware publishes its own 11 MiB ramfb as a reserved resource. The VM's sample DTB contains a separate synthetic framebuffer used for SEC parser tests. The actual GOP base is `0x4c000000` on this VM. Never use either address on a Pixel. The EFI map must cover the whole ramfb reservation in one non-runtime reserved descriptor, including when retrying a stale map key. SEC still checks the RAM bounds and all incoming DTB exclusions.

The [mode check](../tests/dxe/BootVideo.h) uses the active GOP that passed the EFI color readback. In this mode each 1080-pixel row occupies 1088 pixels in memory. The loader passes 4352 bytes per row, 2424 rows and 32-bit BGR pixels. The disk must leave the [ARM64 video fields](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/pexpert/arm64/boot.h#L31) zeroed. Only the loader fills them before exit. It selects text mode for the verbose VM. In a graphics-mode control the kernel received the same geometry but the EFI card stayed visible at the final checkpoint.

The checks separate passing metadata from rendering output.

1. At kernel entry, QMP captures the EFI card and checks its title, EL1 indicator, edges and color bars. The debugger separately checks the argument bytes.
2. At [PE_create_console](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/arm/pe_init.c#L489), the debugger checks the translated platform video structure, including pixel order, scale and rotation.
3. At `kernel_bootstrap`, the debugger checks the saved argument block and the [console mapping](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/osfmk/console/video_console.c#L2683). It reads all six EFI color bars through the kernel's high virtual address using the padded row pitch.
4. At the last stop, [the host](../tools/efi_xnu.py) matches the Darwin version label and the screen initialization line with the expected VM base, pixel by pixel, using the running kernel's 8 × 16 ASCII glyphs. The three wrong-board controls stop before console creation and must preserve the original EFI frame byte for byte.

Use local Linux QEMU with QMP, PNG and ramfb support. The runner uses a private Unix socket in its temporary directory. Successful runs keep the last frame as `efi-checkpoint.png`, `efi-prelink-checkpoint.png` and `efi-ramdisk-checkpoint.png` in `build/xnu-virt`. The images establish a working kernel text console on QEMU. The PID 1 result comes from the debugger and file readback.

Inspect the private `efi-*.json`, `efi-*.uart` and `efi-*.log` files under `build/xnu-virt`. The JSON includes the kernel digest and register evidence. The UART trace covers firmware and the log comes from the XNU message buffer. Keep these and the build artifacts local.
