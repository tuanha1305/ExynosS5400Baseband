# ExynosS5400Baseband

An experimental project to bring Samsung Exynos 5400 cellular support to UniXNU on Google Tensor G4 phones.

**Status** — Planning and hardware research. This repository contains no driver or flashable image yet. Follow [issue #1](https://github.com/tuanha1305/ExynosS5400Baseband/issues/1) for the implementation checklist and hardware test results.

| Device | Board | First check |
| --- | --- | --- |
| Google Pixel 10a | `stallion` | Verify the modem resources against the stock device tree. |
| Google Pixel 9 Pro XL | `komodo` | Trace the S5400 PCIe and SIT definitions in Google's device tree. |

The first hardware milestone is a read-only PCIe probe under XNU. Each board needs its own resource map and test results. Later work covers modem startup, SIM detection, network registration, mobile data and integration with CommCenter.

## References

- [UniXNU on komodo](https://unixnu.com/devices/komodo) documents progress on booting XNU on Tensor G4.
- [Google's caimito device tree](https://android.googlesource.com/kernel/devices/google/caimito/+/refs/tags/android-16.0.0_r0.9/dts/zumapro-caimito-common.dtsi) describes the Pixel 9 family's modem interfaces.
- [Google's S5400 kernel module](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/) provides a Linux reference for the modem interface.
- [QcomSdx70Baseband](https://github.com/UniXNU/QcomSdx70Baseband) provides a reference for the CommCenter bridge on Qualcomm hardware.
