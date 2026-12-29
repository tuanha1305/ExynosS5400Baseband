# ExynosS5400Baseband

Experimental Samsung Exynos 5400 support for UniXNU on the Google Pixel 10a and Pixel 9 Pro XL. Follow [issue #1](https://github.com/tuanha1305/ExynosS5400Baseband/issues/1) for hardware checkpoints.

**Status** — The first port includes production board profiles, a read-only PCIe probe and a Samsung SIT link-frame codec. Tests use host fixtures. Neither board has been tested on hardware. There is no bootable image, modem startup, SIM registration, data service or calling support yet.

| Target | Production DTBO ID | Revision | Evidence |
| --- | --- | --- | --- |
| Pixel 10a (`stallion`) | `0x61306` | `0x10000` | [Merged GrapheneOS device tree](boards/mp.json) |
| Pixel 9 Pro XL (`komodo`) | `0x60806` | `0x10000` | [Merged GrapheneOS device tree](boards/mp.json) |

Only these MP profiles are accepted. [Board evidence and reproduction](docs/boards.md) describes the selected kernel artifacts, CPIF memory layout, PCIe interrupts, GPIOs and SysMMU. Stock firmware and other hardware revisions require independent checks.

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
clang -std=c11 -Iinclude -Wall -Wextra -Werror -O1 -g \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  src/probe.c src/fmt.c src/xnu.c tests/test.c -o build/check
./build/check
```

## Android baseline

On a matching Android device with ADB access, run `python tools/android.py`. The helper reads the device codename, production DT model and PCI sysfs entries. It filters out the Wi-Fi controller and reports only the candidate vendor, device, class, speed and lane count. It does not install an app or change device state. Set ANDROID_SERIAL locally if multiple devices are connected.

A permission error, different sysfs layout or unavailable endpoint leaves the result unknown. Android evidence alone cannot establish that the XNU host works.

## XNU integration

The public API is in [S5400.h](include/S5400.h). Link the matching archive or build the three C files with the board. Call `s5400_xnu_probe` once after the Tensor PCIe driver has powered and trained channel 0 and established a safe route to its downstream function. The current [komodo boot record](https://unixnu.com/devices/komodo) still lists platform work. This repository does not install the call site in that tree.

```c
/* Populate these fields from the board handoff and the PCIe host, not guesses. */
struct s5400_host host = {
    .overlay_id = dtbo_id, .revision = dtbo_revision, .channel = controller,
    .dbi = dbi_resource, .config = config_resource,
    .context = pcie_host, .read32 = board_config_read32
};
enum s5400_result rc = s5400_xnu_probe(&host);
```

- Without `s5400-probe=1` the XNU entry returns `S5400_DISABLED` before any config access.
- The callback must report failed reads, serialize access and provide the root port and direct downstream function 0 on the selected host. Physical ranges are identity checks only. The probe never powers a controller, programs iATU, maps memory or enables DMA.
- A board with stable, fault-free DBI and CFG0 mappings can separately call `s5400_probe_mapped`. This lower-level API has no boot argument gate. A raw MMIO read cannot recover a bus fault.
- The XNU entry logs the result code, link status, speed, width and PCI identity through kprintf. Zero indicates a Samsung candidate. Capture an independent device ID and verify CPIF binding before treating it as a modem.

## CPIF and SIT

`s5400_fmt_encode` creates one unfragmented FMT frame for channel 245 or 246. `s5400_fmt_peek` reads a stable copy of the first 12 KiB of the IPC region, checks the circular queue and returns one frame plus a proposed next tail. It preserves fragment metadata and leaves all shared memory untouched. There is no live ring producer, acknowledgement, fragment reassembly or telephony command translation yet.

The [Qualcomm CommCenter bridge](https://github.com/UniXNU/QcomSdx70Baseband/tree/main/commcenter) is a future host interface reference. This component has no dependency on Qualcomm MPSS, IPA, QMI or QRTR.
