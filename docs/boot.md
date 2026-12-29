# Tensor G4 PCIe and S5400 startup

The [board API](../include/S5400Boot.h) is freestanding C. It supports the two-image PCIe ROM path from the public Google driver. Whether the installed Pixel firmware uses this path still needs confirmation. The simulator supplies register values, events and image lengths. The repository contains no modem firmware or live board callbacks.

## Read-only check

Use `s5400_xnu_rc_inspect` with the existing `s5400-probe=1` boot argument after the board has exclusive access to an already powered host. Provide a canonical profile from `s5400_board_lookup` and a fault-reporting, ordered read callback. The callback receives physical addresses. A DTBO selection index is not a DTBO ID.

The check requires channel 0 in L0, the root bus set to 0 with secondary bus 1, and outbound region zero routed to 01:00.0. It accepts either a single 4 KiB configuration page or the full configuration window. It checks the root PCIe capability and checks L0 again before each endpoint read. A sleeping or recovering link may fail this check. No wake or retraining is attempted. A successful probe establishes a Samsung candidate only.

## Pixel adapter

Use [s5400_pixel_start](../include/S5400Pixel.h) from a serialized board worker with a zeroed session. See the [fixture](../tests/pixel.inc) for a complete synthetic caller. Replace every fixture callback with a verified board implementation. The adapter has no Android entry point or automatic boot hook.

1. Select the reset policy explicitly from the target kernel configuration. The normal path toggles WAKE and the CP and PM reset lines. The CP_WRESET_WA path uses a 50 microsecond gap between power transitions. An unknown policy fails preflight. Confirm the PCI device ID independently. The [s51xx driver](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/s51xx_pcie.c) matches any Samsung device ID.
2. Supply immutable signed BL1 and loader buffers. The board verifies both images before hardware acquisition, including their roles and compatibility. The publish callback copies each image to the reserved IPC staging slot and synchronizes it for DMA. Main firmware delivery and verification remain board responsibilities.
3. Acquire a cold, isolated modem and a dedicated SysMMU domain. Confirm the CP PMIC at SPMI USID 0 and the S5910 clock buffer at USID 5. The adapter uses raw GPIO levels, delaying only after a change. It clears both IPC control words. Warm reset and S5910 reactivation are outside this path.
4. Keep the six [static identity mappings](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/link_device_pcie_iommu.c) on HSI block 1 across both links. These cover IPC, MSI, the first 1 MiB of packet downlink, packet uplink, GNSS firmware and VSS/AOC. Reserve every window before use. Dynamic RX pages require separate mapping and lifetime management.
5. Enable clocks with LTSSM off and PERST low. The adapter sets the external PLL path, pulses PMA reset and calls the board for validated two-lane analog and PCS tuning. It polls external PLL, internal PLL, clock recovery and offset completion for up to 100 ms each. The board must perform privileged PMU and root host setup before PERST release. Both links use the same two physical lanes during calibration. The ROM link trains at Gen1 x1.
6. On success retain the session until clients have stopped. Call `s5400_pixel_stop` then, or after a failed start with `cleanup_failed`. A quiesce failure retains every mapping. Unmap failures preserve the failed entry and remaining entries for reverse-order retry. Release runs after the final unmap. Retain session storage and callbacks until stop succeeds.

The stock Android check confirms kernel bindings and pin controller dependencies. It cannot verify electrical levels, selected reset policy, firmware compatibility, PCI device ID, PLL status or active DMA translations.

## PCIe routing and notifications

The two stock-compatible MP profiles describe PCIe IP 0x987500, a 1:1 non-prefetchable memory aperture at 0x40000000 of size 0xff0000 and no fixed doorbell address. The root driver prepares L1 exit, link-down reset selection, clock gating and completion timeout before enabling LTSSM. It reserves outbound iATU 0 for CFG0 and iATU 1 for the first 2 MiB of the aperture. Both must be idle before training. Each programmed route is read back before the first endpoint access. The passive inspector still needs only CFG0.

The [Pixel callback interface](../include/S5400Pixel.h) has changed. Rebuild board callers. On each link, `attach` returns the independently allocated BAR0 address and length. The host owns bridge setup, assignment, device mappings, MSI, coherency and enabling bus mastering after DMA isolation. The driver supports an aligned, non-prefetchable memory BAR of at least 4 KiB that fits inside region 1. Both 32-bit and 64-bit BARs must fit below 4 GiB.

The Pixel adapter replaces its doorbell callback with `sync_for_device`. After synchronization it checks link, route, identity, memory decoding, bus mastering and BAR0 again, then uses the ordered I/O callbacks for a single 32-bit notification and a readback. If delivery is uncertain it aborts the session. The generic boot API retains its own doorbell callback. The board must drain traffic and disable both outbound routes during link shutdown or error recovery, including partially programmed routes.

## Cold boot contract

The board can call `s5400_boot` directly or through the Pixel adapter. Use a sleepable worker, serialize against other users and supply a separately established PCI device ID. The ID in the fixture is synthetic. The stock Android binding report cannot supply this ID.

| Phase | Library action | Required board work |
| --- | --- | --- |
| Preflight | Check the profile, callbacks, ID and image sizes | Verify the exact board, image provenance and exclusive ownership. Reserve IPC and MSI RAM and ensure the modem is held offline before returning from acquire. |
| Power | Clear stage fields, request power and wait 200 ms | Establish GPIO, PMIC, reference clocks, reserved memory and reset sequencing for the correct board revision. Clear stale mailbox state. |
| ROM link | Apply the DT PERST delay, select Gen1 x1, enable LTSSM and program CFG0 and MEM | Prepare the power domain, calibrated PHY, root complex, bus numbers and PERST. Leave LTSSM disabled and outbound regions 0 and 1 free. |
| Endpoint | Check the Samsung vendor and expected device ID | Set up BAR0, MSI, restricted SysMMU mappings and cache synchronization. |
| BL1 and loader | Publish the staged address and size, ring the doorbell and await stage 0x3fff then 0xffff | Stage each verified image only in the approved IPC window. Implement the ordered doorbell operation on the assigned BAR. |
| Wake | Clear stage, request link shutdown and wait for CP2AP wake | Quiesce interrupt and DMA activity, release the initial link and preserve modem power. |
| Runtime link | Request Gen3 x2, repeat link checks and endpoint validation | Prepare and attach the runtime link. A lower negotiated speed is reported. |
| IPC initialization | Check PHONE_START, reset legacy queue indices, publish magic and access, verify readback and send INIT_END | Complete the main firmware handoff and capability negotiation. Report a fresh PHONE_START interrupt for this session only once AP clients are ready. Hold the command stable until acknowledgement. |

The read and write callbacks must support ordered 32-bit device accesses, coherent shared memory and failure reporting. On an acquired session every error invokes shutdown once. The board must unwind any partial state, including pending transactions, interrupt sources, shared mappings and power votes. On success it retains ownership until shutdown. The report preserves the last phase, PCIe identities, ROM stage, error word and cleanup failure.

Polling is bounded to 4,800 link samples, 100 samples per iATU region, 200 samples per ROM stage and wake, and 750 samples for IPC initialization. The ROM and event polling interval is 20 ms. Board callback duration is additional. These are implementation limits, not measurements from either phone.

## Evidence and verification

- Google's [Zuma PCIe driver](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-rc.c) and [register definitions](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-rc.h) describe link training and the two outbound routes. The [S51xx endpoint driver](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/s51xx_pcie.c) uses BAR0 when the fixed address is zero. The board still requires [Zuma PHY calibration](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-zuma-rc-cal.c).
- The [modem controller](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_ctrl_s5100.c) and [MSI layout](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_ctrl.h) document the ROM stages. The [link driver](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/link_device.c) supplies the staging alignment and IPC initialization reference.
- [Host fixtures](../tests/boot.inc) exercise both board profiles, dropped register accesses, busy controllers, bad CFG0 routing, lost links, image rejection, stale completion, timeouts, unexpected commands and failed cleanup. Run the [host and emulator checks](../README.md#build-and-test) before integration. No Android binding check or simulated result establishes a working XNU boot.
