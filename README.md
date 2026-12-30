# ExynosS5400Baseband

Experimental Samsung Exynos 5400 support for UniXNU on the Google Pixel 10a and Pixel 9 Pro XL. Follow [issue #1](https://github.com/tuanha1305/ExynosS5400Baseband/issues/1) for hardware checkpoints.

**Status** — The port includes Pixel cold-start sequencing, a Tensor G4 PCIe controller implementation, the two-stage S5400 ROM boot sequence, CPIF queues and SIT fragmentation. The Android driver binding check ran on a stock Pixel 10a. PCIe training, boot and transport have only run with simulated hardware. Board integration is incomplete. No bootable image, SIM registration, data service or calling support is available.

| Target | Production DTBO ID | Revision | Evidence |
| --- | --- | --- | --- |
| Pixel 10a (`stallion`) | `0x61306` | `0x10000` | [Merged GrapheneOS device tree](boards/mp.json) |
| Pixel 9 Pro XL (`komodo`) | `0x60806` | `0x10000` | [Merged GrapheneOS device tree](boards/mp.json) |

Only these MP profiles are accepted. [Board evidence and reproduction](docs/boards.md) describes the selected kernel artifacts, CPIF memory layout, PCIe interrupts, GPIOs and SysMMU. Stock firmware and other hardware revisions require independent checks.

Read [the first hardware boot review](FIRST_BOOT.md) before considering a device test. Physical boot is blocked. All generated images are for host inspection or QEMU.

## Build and test

Use Python 3.10 or newer with GCC and G++ for host checks. Use Clang with the Apple ARM target and llvm-ar for the freestanding archives. The scripts honor CC, CXX and AR.

```sh
python tools/build.py test
python -m unittest discover -s tests -v
python tools/build.py arm64
python tools/build.py arm64e
```

The host build links C11 objects against both C11 and C++17 tests. The ARM builds produce `build/<target>/libExynosS5400Baseband.a`. These are Mach-O object archives. Final linking and ABI checks belong to the target XNU build.

For Linux sanitizer checks, run

```sh
python tools/build.py test
clang -std=c11 -Iinclude -Ibuild/test -Wall -Wextra -Werror -O1 -g \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  src/*.c tests/test.c -o build/check
./build/check
```

## Android emulator tests

Start a disposable Android Virtual Device (API 28+) and check its serial with `adb devices`. With Android platform-tools on PATH and the Android NDK installed, run

```sh
python tools/avd_test.py --serial emulator-5554 --ndk /path/to/android-ndk
```

The runner checks for QEMU, compiles the C fixture suite with undefined-behavior traps, and runs it on each advertised 64-bit ABI supported by the runner. It removes its temporary executables from the emulator. The Google APIs API 35 x86_64 image tested here also runs arm64-v8a through libndk_translation. Some other images only support native executables.

Both board profiles run against synthetic PCIe configuration space and copied CPIF ring data. Android's virtual modem is independent of these fixtures. This does not test the XNU kernel, physical modem, DMA, SIM or carrier services.

## Android baseline

On stock Android with USB debugging authorized, run `python tools/android.py --bindings-only`. This mode checks the MP1.0 revision, PCIe path, driver and module links, SysMMU, CPIF, shared memory, SPMI power and clock drivers, pin controller dependencies, and the names of the boot and FMT device nodes. It only lists queue interfaces and counts rmnet interfaces. It never opens a modem device or requires root.

On a Pixel 10a, two runs confirmed the direct downstream endpoint at `0000:01:00.0` on `12100000.pcie` bound to `s51xx` in module `cpif`. The Android kernel exposed the legacy, pktproc and pktproc_ul interfaces. This check cannot verify the stock DTBO ID, PCI IDs, live link speed, memory contents or XNU operation.

For the full PCI check on a build that exposes those attributes, run `python tools/android.py`. The helper reads the device codename, production DT model and PCI sysfs entries. It filters out the Wi-Fi controller and reports only the candidate vendor, device, class, speed and lane count. It does not install an app or change device state. Set ANDROID_SERIAL locally if multiple devices are connected.

A permission error, different sysfs layout or unavailable endpoint leaves the result unknown. Android evidence alone cannot establish that the XNU host works.

## UniXNU kernel profile

The [Stallion kernel profile](docs/kernel.md) includes a 4 KiB ARM64 defconfig, an early XNU board check and a separate diagnostic archive. The [Linux build](docs/linux.md) links a native XNU 10063.141.1 kernel and verifies the call from `arm_init` in the executable. The [prelinked QEMU run](docs/prelink.md) loads Image4, AMFI and both original trust caches. Its [optional RAM disk](docs/prelink.md#mount-a-test-root-and-run-pid-1) mounts mockfs on `/` and adds explicit VM trust for one locally built PID 1. That ARM64 process runs at EL0 and reads a fresh test file. The [standalone kernel](docs/xnu-virt.md) remains a separate early-boot test. The [VirtIO storage test](docs/storage.md) mounts APFS read-only and verifies an 8193-byte file read by PID 1. The [21H461 system data test](docs/system-root.md) boots from RAM and reads SystemVersion.plist on the original APFS restore volume. Direct root authentication still fails on this unsealed image. Physical boot and modem operation remain untested.

## ARM64 boot diagnostic

The [Stallion handoff test](docs/handoff.md) runs a freestanding guest in QEMU. It enters high virtual memory, drops the low RAM mapping and checks the boot arguments and ADT with Apple's SecureDT reader. The guest handles GICv3 timer and PL011 transmit interrupts with the modem disabled. The Exynos UART uses simulated registers. The early board and I/O objects link with both Darwin archives.

## UniXNU integration

The [Stallion UEFI display profile and GOP probe](docs/uefi.md) use the Pixel 10a panel geometry. QEMU tests cover Mu SimpleFb mode setup and the [Device Tree handoff from SEC to MemoryPeim](docs/uefi.md#preserve-the-bootloader-dtb-through-sec), including [MMU activation at EL1 and EL2](docs/uefi.md#stallion-sec-memory-map-and-mmu). The [Mu DXE Core test](docs/uefi.md#enter-mu-dxe-core-in-qemu) verifies the relocated HOB list and UEFI page allocation at both levels. A [firmware volume test](docs/uefi.md#dispatch-drivers-from-a-firmware-volume) boots two ARM64 drivers in dependency order. The [QEMU platform test](docs/uefi.md#run-the-arm-platform-and-graphics-test) runs Mu's CPU, GICv2 and timer drivers and renders a 1080 x 2424 test card through GOP at EL1 and EL2. The [BDS test](docs/uefi.md#boot-an-efi-application-from-fat) mounts a read-only FAT12 disk, loads `\EFI\BOOT\BOOTAA64.EFI` and checks that the application returns to the boot manager. The [EFI loader test](docs/uefi.md#exit-boot-services-and-check-the-arm64-handoff) exits Boot Services and verifies ARM64 boot arguments and the Stallion Apple Device Tree on a new stack in QEMU. A separate [Mach-O boot test](docs/uefi.md#run-a-standalone-arm64-mach-o-in-qemu) loads a freestanding ARM64 program from FAT, exits UEFI and checks that the program receives the Stallion configuration. The [XNU EFI path](docs/efi-xnu.md) reaches the native kernel's trust cache initialization and runs a local EL0 PID 1 with the prelinked RAM disk in QEMU. Physical display startup remains unverified.

[ADT generation and verification](docs/unixnu.md) describes the default diagnostic node, the four-page [XNU probe and explicit board entry](include/S5400Xnu.h) and the host test using Apple's SecureDT reader. The [Pixel 10a board adapter](docs/stallion.md) has its own ADT generator, a GIC interrupt bridge and retryable HSI1 page management. Both diagnostic and managed trees passed the host SecureDT tests.

The [local factory archive check](docs/unixnu.md#factory-archive) matched Pixel 10a builds CP1A.260505.005 and CP3A.261005.005, including the radio version and bootloader overlay index. All four packaged base trees matched the modem and platform profiles after applying the production overlay. No images are written or distributed.

## Tensor G4 platform

The [Tensor backend](docs/tensor.md) adds a native 4 KiB XNU register mapper, GPIO operations, PHY power sequencing, HSI1 coherency and primary MSI handling. The tests use simulated devices, interrupt delivery and XNU mapping calls. The default diagnostic tree keeps this path disabled.

## Pixel power and DMA

The [Pixel adapter](include/S5400Pixel.h) sequences cold reset, channel 0 PHY initialization, outbound PCIe routing, BAR0 notifications and six static SysMMU mappings for both MP boards. It requires board services for device access, calibration, image verification and interrupt handling. See [integration and failure recovery](docs/boot.md#pixel-adapter) before calling it.

## PCIe and ROM boot

See [board integration and boot requirements](docs/boot.md) and [S5400Boot.h](include/S5400Boot.h). The read-only `s5400_xnu_rc_inspect` checks the channel 0 link and outbound configuration before reading the endpoint. The active `s5400_boot` entry requires a separate explicit board call. It cannot run from the Android inventory tool or the diagnostic boot argument.

## XNU integration

The public API is in [S5400.h](include/S5400.h). Link the matching archive or build all eleven C files with the board. Call `s5400_xnu_probe` once after the Tensor PCIe driver has powered and trained channel 0 and established a safe route to its downstream function. The current [komodo boot record](https://unixnu.com/devices/komodo) still lists platform work. This repository does not install the call site in that tree.

```c
/* Populate these fields from the board handoff and the PCIe host, not guesses. */
struct s5400_host host = {
    .overlay_id = dtbo_id, .revision = dtbo_revision, .channel = controller,
    .dbi = dbi_resource, .config = config_resource,
    .context = pcie_host, .read32 = board_config_read32
};
enum s5400_result rc = s5400_xnu_probe(&host);
```

- Without `s5400-probe=1` the diagnostic entry returns `S5400_DISABLED` before any config access.
- The callback must report failed reads, serialize access and provide the root port and direct downstream function 0 on the selected host. Physical ranges are identity checks only. The probe never powers a controller, programs iATU, maps memory or enables DMA.
- A board with stable, fault-free DBI and CFG0 mappings can separately call `s5400_probe_mapped`. This lower-level API has no boot argument gate. A raw MMIO read cannot recover a bus fault.
- The XNU entry logs the result code, link status, speed, width and PCI identity through kprintf. Zero indicates a Samsung candidate. Capture an independent device ID and verify CPIF binding before treating it as a modem.

## CPIF and SIT

`s5400_fmt_encode` creates one unfragmented FMT frame for channel 245 or 246. `s5400_fmt_peek` reads a stable copy of the first 12 KiB of the IPC region, checks the circular queue and returns one frame plus a proposed next tail. It preserves fragment metadata and leaves all shared memory untouched.

- `s5400_fmt_send` and `s5400_fmt_receive` transfer one frame each through board-supplied IPC callbacks. The board must hold an online session across the call, serialize AP access, handle cache synchronization and signal the peer after a successful commit. Sending requires completed modem initialization. IPC magic and access words alone cannot establish readiness.
- The producer keeps one byte free, handles wraparound and rechecks IPC state and the AP-owned cursor before publishing. Failed copies can leave unpublished bytes in the TX ring. Retry a full frame after backpressure. Discard RX output after errors.
- `s5400_fmt_part` splits one message into up to 256 frames with 2,036 bytes of payload each. `s5400_fmt_join` checks the packet ID, channel, remaining fragment count and channel sequence. Keep independent contexts per channel and packet ID. Clear them on timeout, link reset or malformed input.
- Tests loop a 5,001-byte message through synthetic TX and RX rings, including wrapping headers, sequence rollover, backpressure and failed cursor publication. The test peer copies memory and never transmits to the phone.

The board still needs PMIC access, analog tuning, verified IPC and SysMMU services, signed image delivery, interrupt handling and telephony command translation.

The [Qualcomm CommCenter bridge](https://github.com/UniXNU/QcomSdx70Baseband/tree/main/commcenter) is a future host interface reference. This component has no dependency on Qualcomm MPSS, IPA, QMI or QRTR.
