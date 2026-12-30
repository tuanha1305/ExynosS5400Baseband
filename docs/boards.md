# Tensor G4 production board evidence

The inventory comes from released GrapheneOS kernel artifacts. The base chosen for this comparison is `zumapro-a1-ipop.dtb` for both families. This choice exercises the MP overlays offline. The [stock archive check](unixnu.md#factory-archive) independently matched the stallion inventory for Google builds CP1A.260505.005 and CP3A.261005.005. The phone reported DTBO index 8. The corresponding entry has ID 0x61306 and revision 0x10000. All four packaged base trees yield the same modem profile. The exact base selected at boot, any bootloader changes and the komodo stock tree remain unverified.

| Input prefix | Kernel artifact tree | MP overlay ID | MP model |
| --- | --- | --- | --- |
| stallion | [04e1ce3](https://github.com/GrapheneOS/device_google_stallion-kernels_6.1/tree/04e1ce34ba8049a3000c77b7edeafbd8d170ff01/grapheneos) | 0x61306 | ZUMA PRO STALLION MP on ZUMA PRO |
| caimito | [ac3ebed](https://github.com/GrapheneOS/device_google_caimito-kernels_6.1/tree/ac3ebedfa1440e3b35ba1510ce39adb81ee54e8c/grapheneos) | 0x60806 | ZUMA PRO KOMODO MP board based on ZUMA PRO |

## Reproduce

Install a system libfdt with overlay support or supply its shared library path via `--libfdt`. The checked inventory used [dtc libfdt](https://github.com/dgibson/dtc/tree/81891f1efd3abd9b2eeba0d3ad6afc4424767351/libfdt). Run these commands in a POSIX shell from the repository root.

```sh
mkdir -p build/inputs
for family in stallion caimito; do
  case "$family" in
    stallion) rev=04e1ce34ba8049a3000c77b7edeafbd8d170ff01 ;;
    caimito) rev=ac3ebedfa1440e3b35ba1510ce39adb81ee54e8c ;;
  esac
  for file in zumapro-a1-ipop.dtb dtbo.img; do
    curl -fLsS "https://raw.githubusercontent.com/GrapheneOS/device_google_${family}-kernels_6.1/$rev/grapheneos/$file" \
      -o "build/inputs/$family-$file" || exit 1
  done
done
python tools/inventory.py build/inputs > build/mp.json
diff -u boards/mp.json build/mp.json
python tools/profiles.py
git diff --exit-code -- src/boards.inc
```

The extractor verifies all four input digests before using their respective overlays, selects by DT table ID and revision, applies each overlay with libfdt and resolves phandles in the merged tree. It emits [the inventory](../boards/mp.json) using decimal SPI numbers and hexadecimal address/length pairs. GPIO tuples contain the resolved controller path, pin and raw flags. The build checks the generated C profiles against that inventory.

## Findings

The selected modem resources agree across the two MP trees. The platform identities remain distinct. On komodo, Google's [production DTS](https://android.googlesource.com/kernel/devices/google/caimito/+/refs/tags/android-16.0.0_r0.9/dts/zumapro-komodo-mp.dts) includes the [caimito definitions](https://android.googlesource.com/kernel/devices/google/caimito/+/refs/tags/android-16.0.0_r0.9/dts/zumapro-caimito-common.dtsi) for S5400 SIT and PCIe.

| Resource | Observed value |
| --- | --- |
| CP interface | /cpif, s5400, protocol 1, PCIE, channel 0 |
| Root controller | /pcie@12100000, up to Gen3 x2 |
| DBI and config | 0x12400000 + 0x381000 and 0x40ffe000 + 0x2000 |
| Root port GIC SPIs | 414, 416, 417, 418, 419, 420 |
| PCIe_CH0 SysMMU | 0x12060000 + 0x10000, SPI 424 |
| IPC and MSI | 0xea400000 + 0x800000 and 0xf6200000 + 0x1000 |
| Packet downlink and uplink | 0xe8000000 + 0x1c00000 and 0xe9c00000 + 0x400000 |
| FMT RX head and tail | IPC offsets 0x10 and 0x14 |
| FMT TX and RX buffers | IPC offsets 0x1000 and 0x2000, each 4096 bytes |

These values describe Android's hardware layout. They do not establish XNU memory reservations, powered clocks, interrupt routing, active DMA translations or a configured PCIe outbound window. Channel 1 belongs to WLAN. Avoid using it for CP traffic.

## Check Android peripheral bindings

On an authorized production Stallion MP1.0 device, run these checks from the repository root. If multiple devices are attached, set `ANDROID_SERIAL` locally to select the phone. Both tools use read-only ADB shell commands. No APK, root access or reboot is needed.

```sh
python tools/peripherals.py
python tools/android.py --bindings-only
```

The [peripheral check](../tools/peripherals.py) compares ten device and driver links, checks module links where available, and follows the display and USB supplier relationships. It also checks the SPI input directory and reports the physical screen size separately from any Android resolution override. The modem check covers the CP interface and its PCIe and power dependencies.

The pinned MP trees above resolve `/aliases/spi20` to `/spi@111D0000` for both boards. In both trees `spi2` resolves to a different controller at `0x10890000`. The following values come from `/spi@111D0000/touchscreen@0` and `/gs-drm-connector/panel@0`.

| MP tree | Touch compatible | SPI maximum | Touch display resolution | Panel compatible |
| --- | --- | --- | --- | --- |
| Stallion | `focaltech,ts` | 20 MHz | 1080 × 2424 | `google,gs-staea` |
| Komodo | `synaptics,tcm-spi` | 10 MHz | 1344 × 2992 | `google,gs-km4` |

The clock values are limits from the reference trees. The ADB check cannot establish live SPI clock rates, GPIO polarity, register values or XNU driver support. The reported DTBO index is an array position. Only the [factory comparison](unixnu.md#factory-archive) checks the selected overlay against the matching archive. A build ID match alone does not verify a firmware image.

## Protocol references

- Google's [S5400 PCIe source](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/s51xx_pcie.c) uses a broad Samsung PCI match. The test ID 0x1234 is synthetic.
- The [link format](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/include/exynos_ipc.h) and [header construction](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_io_device.c) define a 12-byte header, little-endian length including header, and eight-byte wire alignment.
- The [legacy ring layout](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/link_device_memory_legacy.c) and [channel expansion](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_main.c) inform the FMT implementation. The [IPC transmitter](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/ipc_io_device.c) limits each link frame to 2 KiB and updates the fragment countdown after each send. Live queue selection and captures remain unverified.
