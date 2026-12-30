# Stallion MP UEFI display

The [Mu DSC fragment](../boot/uefi/StallionDisplay.dsc.inc) supplies Pixel 10a SMBIOS identity and a candidate 1080 × 2424, 32-bit SimpleFb mode. It belongs in `[PcdsFixedAtBuild]` of a dedicated Stallion platform in place of the caimito SMBIOS and framebuffer sections. There is no phone firmware target or boot image here.

The [Komodo configuration](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/board.toml) selects caimito model 0. Its [DSC](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Platforms/Google/caimitoPkg/caimito.dsc) assumes a 16 GiB board and its [memory map](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Platforms/Google/caimitoPkg/Library/MemoryMapLib/MemoryMapLib.c) hardcodes a display reservation. The other caimito models with the same resolution as Stallion also inherit those assumptions. Do not select any of them for this device.

## Build on the host

Use Python 3, Clang and LLD with AArch64 COFF support. Set `CLANG` and `LLD` for versioned tools such as `clang-20` and `ld.lld-20`. The following source checkouts need no submodules or proprietary binaries.

```sh
git clone --filter=blob:none --no-checkout https://github.com/microsoft/mu_basecore.git .work/mu-core
git -C .work/mu-core sparse-checkout set MdePkg/Include MdeModulePkg/Include ArmPkg/Include
git -C .work/mu-core checkout --detach 3c9c7b2e211e62d2a954ad760a36fe05adc43aa3
git clone --filter=blob:none --no-checkout https://github.com/Trijal08/Mu-Silicium.git .work/mu-stallion
git -C .work/mu-stallion sparse-checkout set Silicon/Silicium/SiliciumPkg/Include Silicon/Silicium/SiliciumPkg/Drivers/SimpleFbDxe
git -C .work/mu-stallion checkout --detach 213bce45333d802c8e85f676e8f2b875f518897c
python3 tools/uefi.py --edk2 .work/mu-core --mu .work/mu-stallion
```

The default build with just `--edk2` produces `build/uefi/probe.efi`. It reads the active [GOP mode](https://uefi.org/sites/default/files/resources/UEFI_Spec_2_8_C_Jan_2021.pdf#page=560) on the console or a single separate GOP handle. It prints dimensions, pixel stride, format, base and size through the firmware text console. It never sets a graphics mode, accesses framebuffer memory directly or starts XNU.

A match requires BGRX8 as reported by [Mu SimpleFb](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Drivers/SimpleFbDxe/SimpleFb.c) at 32 bits, an aligned nonzero base and a non-wrapping range covering every scanline including padding. This checks what firmware advertises. SimpleFb itself assumes stride equals width, so a match cannot prove the display controller is reading that layout.

Two independent optional checks run before compilation.

- `--inputs .work` verifies the [pinned Stallion DTB and overlay](boards.md#reproduce) with libfdt. It checks the panel compatible string, touch controller and packed display dimensions. Use `--libfdt PATH` for a local shared library.
- `--device` runs the [read-only ADB checks](boards.md#check-android-peripheral-bindings) and compares the physical dimensions. This passed on MP1.0 running Android 17 CP3A.261005.005. The matching factory archive has not been checked. This flag never transfers an EFI file to the phone.

## Exercise the VM

On Ubuntu with `qemu-system-arm` and `qemu-efi-aarch64` installed, build with `--mu` above and run `sh tests/uefi.sh`. The script stages both applications separately in a temporary read-only virtual ESP. It expects the defaults from QEMU 8.2 and Ubuntu AAVMF 2024.02. Set `AAVMF` to override the firmware path.

| Test | Expected result |
| --- | --- |
| `fixture.efi` | The test supplies the DSC values and a VM allocation to Mu's actual `GetFrameBufferInfos` and `SetFrameBufferModeDetails`. The validator accepts tight and padded rows, rejects a short range, overflow, bad base, incompatible formats, incomplete mode and Komodo geometry. |
| `probe.efi` with ramfb | Reports 800 × 600, stride 800 and format 1, then rejects this geometry. |
| `probe.efi` without GPU | Reports no suitable GOP. |

The fixture substitutes the memory lookup and does not register the driver or drive a panel. The next physical milestone needs independent evidence for the bootloader's display reservation, pixel layout, DRAM banks and firmware carveouts. Android screen dimensions alone cannot supply them.
