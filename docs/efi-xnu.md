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

## Handoff and evidence

The [reader](../tests/dxe/Kernel.h) checks the command table and thread state, bounds file and memory extents, rejects overlaps and permits entry only in file-backed executable code. It copies each segment, zeroes the remainder and protects read-only segments. Kernel memory stays execute-never under EFI. The upper 2 MiB contains boot arguments, the ADT and any selected guest fixtures. The loader verifies the EFI memory map before installation, reacquires it after changing mappings and checks it again after exit. The physical entry path requires EL1, masks interrupts, synchronizes caches and disables EFI translation before branching. XNU establishes its own mappings.

The [debugger](../tools/xnu_virt.py) checks the entry PC, x0, x1 through x3, SP and DAIF. It compares the first 4096 image bytes, 64 entry bytes, the entire argument block and ADT to the independent direct runner. It checks execution through high virtual addresses in `arm_init`, `SecureDTInit`, `arm_vm_init` and `kernel_bootstrap`. The board probe must return disabled. The wrong-ID control also invalidates the EFI map key once and must report a board mismatch.

| Clean EFI run | Entry PC | x0 | Checkpoints | Last observed result |
| --- | --- | --- | ---: | --- |
| Native | `0x80424488` | `0x81400000` | 20 | Stopped at trust cache initialization |
| Prelinked | `0x83414488` | `0x84800000` | 26 | Sampled root discovery wait |
| Prelinked with md0 | `0x83414488` | `0x84800000` | 37 | EL0 PID 1 read the expected fresh 32-byte probe and closed it |

The RAM disk profile retains the two pinned original trust caches and the existing VM-only trust entry for the locally built test program. It verifies Image4, policy state, timer interrupts and the mockfs mount. It makes no claim about a production APFS root, an Apple userspace boot or phone peripherals. The [twelve malformed input checks](../tests/efi_reject.py) must all stop inside EFI before exit.

Inspect the private `efi-*.json`, `efi-*.uart` and `efi-*.log` files under `build/xnu-virt`. The JSON includes the kernel digest and register evidence. The UART trace covers firmware and the log comes from the XNU message buffer. Keep these and the build artifacts local.
