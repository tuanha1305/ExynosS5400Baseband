# Tensor G4 PCIe and S5400 startup

The [board API](../include/S5400Boot.h) is freestanding C. It supports the two-image PCIe ROM path from the public Google driver. Whether the installed Pixel firmware uses this path still needs confirmation. The simulator supplies register values, events and image lengths. The repository contains no modem firmware or live board callbacks.

## Read-only check

Use `s5400_xnu_rc_inspect` with the existing `s5400-probe=1` boot argument after the board has exclusive access to an already powered host. Provide a canonical profile from `s5400_board_lookup` and a fault-reporting, ordered read callback. The callback receives physical addresses. A DTBO selection index is not a DTBO ID.

The check requires channel 0 in L0, the root bus set to 0 with secondary bus 1, and outbound region zero routed to 01:00.0. It accepts either a single 4 KiB configuration page or the full configuration window. It checks the root PCIe capability and checks L0 again before each endpoint read. A sleeping or recovering link may fail this check. No wake or retraining is attempted. A successful probe establishes a Samsung candidate only.

## Cold boot contract

Only the board calls `s5400_boot`. Use a sleepable worker, serialize against other users and supply a separately established PCI device ID. The ID in the fixture is synthetic. The stock Android binding report cannot supply this ID.

| Phase | Library action | Required board work |
| --- | --- | --- |
| Preflight | Check the profile, callbacks, ID and image sizes | Verify the exact board, image provenance and exclusive ownership. Reserve IPC and MSI RAM and ensure the modem is held offline before returning from acquire. |
| Power | Clear stage fields, request power and wait 200 ms | Establish GPIO, PMIC, reference clocks, reserved memory and reset sequencing for the correct board revision. Clear stale mailbox state. |
| ROM link | Apply the DT PERST delay, select Gen1 x1, enable LTSSM and program CFG0 | Prepare the power domain, calibrated PHY, root complex, bus numbers and PERST. Leave LTSSM disabled and outbound region zero free. |
| Endpoint | Check the Samsung vendor and expected device ID | Set up BAR0, MSI, restricted SysMMU mappings and cache synchronization. |
| BL1 and loader | Publish the staged address and size, ring the doorbell and await stage 0x3fff then 0xffff | Stage each verified image only in the approved IPC window. Implement the ordered doorbell operation on the assigned BAR. |
| Wake | Clear stage, request link shutdown and wait for CP2AP wake | Quiesce interrupt and DMA activity, release the initial link and preserve modem power. |
| Runtime link | Request Gen3 x2, repeat link checks and endpoint validation | Prepare and attach the runtime link. A lower negotiated speed is reported. |
| IPC initialization | Check PHONE_START, reset legacy queue indices, publish magic and access, verify readback and send INIT_END | Complete the main firmware handoff and capability negotiation. Report a fresh PHONE_START interrupt for this session only once AP clients are ready. Hold the command stable until acknowledgement. |

The read and write callbacks must support ordered 32-bit device accesses, coherent shared memory and failure reporting. On an acquired session every error invokes shutdown once. The board must unwind any partial state, including pending transactions, interrupt sources, shared mappings and power votes. On success it retains ownership until shutdown. The report preserves the last phase, PCIe identities, ROM stage, error word and cleanup failure.

Polling is bounded to 4,800 link samples, 100 iATU samples, 200 samples per ROM stage and wake, and 750 samples for IPC initialization. The ROM and event polling interval is 20 ms. Board callback duration is additional. These are implementation limits, not measurements from either phone.

## Evidence and verification

- Google's [Zuma PCIe driver](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-rc.c) and [register definitions](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-rc.h) describe link training and outbound region zero. The board still requires [Zuma PHY calibration](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-zuma-rc-cal.c).
- The [modem controller](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_ctrl_s5100.c) and [MSI layout](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_ctrl.h) document the ROM stages. The [link driver](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/link_device.c) supplies the staging alignment and IPC initialization reference.
- [Host fixtures](../tests/boot.inc) exercise both board profiles, dropped register accesses, busy controllers, bad CFG0 routing, lost links, image rejection, stale completion, timeouts, unexpected commands and failed cleanup. Run the [host and emulator checks](../README.md#build-and-test) before integration. No Android binding check or simulated result establishes a working XNU boot.
