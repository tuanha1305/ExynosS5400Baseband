# UniXNU kernel configuration for Pixel 10a

[The device directory](../unixnu/) uses UniXNU schema 2 and a local Tensor G4 profile. It targets the ARM64, 4 KiB, XNU 10063.141.1 configuration. The upstream iPadOS 17 profile selects the kernel ABI. This directory supplies no IPSW, UFS layout, root image, phone firmware or flashing instructions.

## Verified scope

- UniXNU selects `stallion_defconfig`, resolves `zumapro` and finds the ArmDTPlatform, ArmCpu and SoftwareAES archive inputs in the Linux build tree.
- The checker applies 29 platform patches and the device hook to a temporary Git index at the pinned Apple revision. It verifies the order of the hook relative to the boot argument copy, platform initialization and VM initialization.
- The device recipe builds `libStallion.a`. The link check resolves its imports against Apple's pinned SecureDT implementation using a test caller and minimal runtime definitions. The caller, Apple reader and runtime stand-ins stay outside the archive.
- The [QEMU test](handoff.md) invokes the same entry after enabling translation. It exercises the C adapter independently of the patched XNU startup code.

The full XNU build stopped at the Linux toolchain check for `/opt/unixnu-linux/llvm/bin/clang`. The upstream installer also needs host LLVM development tools. The standalone link checks use stock Clang and Darwin LLD. A successful check does not establish that the complete kernel builds, that IOKit starts, or that the phone can boot.

## Reproduce the checks

Use clean local Git checkouts of [UniXNU at 8d507ace](https://github.com/UniXNU/UniXNU/tree/8d507acef18c003e276199af3a72edecf27fa881) and [Apple XNU at d8b80295](https://github.com/apple-oss-distributions/xnu/tree/d8b80295118ef25ac3a784134bcf95cd8e88109f). The script checks both revisions before importing the upstream driver. Use Python 3.11+, Git, Clang, llvm-ar and an LLD build with Darwin iOS support. Linux LLD 20 and the Windows Android NDK r29 LLVM tools passed the archive link check. Disable automatic CRLF conversion for XNU so the pinned Apple source hashes match.

Run from the baseband repository root. The following commands assume sibling checkouts.

```sh
git -C ../UniXNU submodule update --init --depth 1 -- drivers/ArmCpu drivers/ArmDTPlatform drivers/SoftwareAES
python3 ../UniXNU/unixnu defconfig stallion_defconfig -D unixnu --out build/unixnu
python3 ../UniXNU/unixnu release --no-deps --check -D unixnu --out build/unixnu
python3 tools/check_unixnu.py --unixnu ../UniXNU --xnu ../xnu
```

On Linux or macOS add `--preflight` to the last command to assemble the source symlinks and run UniXNU's kernel input checks. Use a dedicated output directory. The device archive appears at `build/unixnu/stallion/ipados-17.7.11-21H461/stallion/tree/build/stallion/libStallion.a`. UniXNU expands the same location from the defconfig's `CONFIG_XNU_EXTRA_LD_ARCHIVES` value. No IPSW or phone is needed for the checks.

A full kernel attempt needs the [upstream kernel toolchain](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/scripts/linux/setup-toolchain.py) or a supported macOS environment, and the other upstream source dependencies. In a prepared build environment, run the following kernel-only command.

```sh
python3 ../UniXNU/unixnu build kernel --skip-prelink -D unixnu --out build/unixnu --local-module refer:xnu=../xnu
```

## Handoff contract

[The patch](../unixnu/kernel/stallion-handoff.patch) retains the original boot argument pointer before XNU copies it. Immediately after `PE_init_platform(FALSE, args)`, the adapter derives the original physical address from its virtual offset. It checks the chosen node for two little-endian 32-bit properties, `loader-dtbo-id` and `loader-dtbo-rev`. A real trusted loader must supply these from the selected Android overlay. A board name or the modem node alone cannot provide independent identification.

The guest alone synthesizes these properties, the `/defaults` and `/options` nodes and an empty 8 KiB CHRP v1 bank for the platform checks. The bank lives in RAM. It never reads or writes persistent NVRAM. A real loader still needs to supply valid platform data and reserve its memory independently.

The adapter records its result in `s5400_stallion_boot_result` for a debugger or a later board worker. The expected diagnostic result is `S5400_DISABLED`. Missing or mismatched loader evidence yields `S5400_BOARD_MISMATCH`. Invalid placement yields `S5400_INVALID`. The hook only records a result. It does not halt XNU, claim the timer, write UART registers, configure PCIe or start the modem. The separate [board worker](stallion.md) still requires exclusive device ownership and functioning kernel services.
