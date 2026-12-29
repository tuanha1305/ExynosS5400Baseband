# Tensor G4 platform services for the S5400

This is a PCIe channel 0 backend for the [Pixel adapter](boot.md#pixel-adapter). It covers the two production profiles. The board worker must explicitly request it. The test harness runs the XNU entry with Apple's SecureDT reader and simulated register, power and interrupt services. Physical power, MMIO and interrupt operation remain unverified.

## Board contract

Rebuild all callers with [S5400Pixel.h](../include/S5400Pixel.h) and [S5400Xnu.h](../include/S5400Xnu.h). Use a zeroed session and operations table. Keep the context, operations, images and platform services alive until shutdown completes. A null `ops.tensor` leaves power, GPIO and MSI services with the existing board callbacks.

| Stage | Board responsibility | Tensor backend |
| --- | --- | --- |
| Acquire | Confirm the board ID and revision, cold state and firmware policy. Reserve clocks, pins, controller, primary MSI bank, target vectors, RAM and an isolated DMA domain. | The XNU entry verifies the managed ADT before entering acquisition. |
| Power | Supply an atomic masked PMU update service, SPMI readiness, configured pins and serialized bank access. | Selects PHY power through the PMU service. Uses raw GPIO levels with mux and readback checks when both pin callbacks are null. |
| Link | Hold clocks and the HSI1 domain, supply calibrated analog settings and finish root host setup. | Requests the PHY control bit, sets DBI AxCACHE and HSI1 shareability for each link. |
| Attach | Assign BAR0. Program the endpoint for the allocated MSI group and address. Enable bus mastering only with DMA isolation active. | Arms the primary MSI receiver and binds a level-high handler before attachment. |
| Shutdown | Drain transfers, disable iATU and reset the exclusive controller. Keep SYSREG and PMU available through release. | Masks the receiver, drains the handler, then quiesces and unmaps DMA. Restores the saved shareability and PMU fields before release. |

If a drain, quiesce, unmap or restore operation fails, keep the session and owned resources alive and retry `s5400_pixel_stop`. Never free the interrupt target while a handler can run.

## Native XNU memory access

Use the native mapper only after kernel VM initialization, on a 4 KiB kernel and with a stable, fault-free controller. A volatile access cannot recover a bus exception. Use fault-reporting host operations on other configurations. The [Apple mapping implementation](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/osfmk/arm/io_map.c) has different early-boot behavior. The [ARM64 routines](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/osfmk/arm64/machine_routines.c) and [memory types](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/osfmk/arm/memory_types.h) define the private mapper ABI used here.

1. Embed a zeroed `struct s5400_xnu_bus` first in the host context. Use that context as `ops.rc.ctx` and assign `s5400_xnu_bus_read` and `s5400_xnu_bus_write`. The host supplies the delay function.
2. During acquisition call `s5400_xnu_bus_open` with the canonical profile, actual kernel page size and two distinct page-aligned coherent virtual addresses for the first IPC and MSI pages. The host owns both RAM mappings. The mapper validates the managed ADT, then maps 13 Device regions. Failed acquisition must unwind any additional host resources.
3. During each attach call `s5400_xnu_bus_bar` with the independently assigned BAR0 window. Only the notification word is accessible. The native bus exposes read-only downstream configuration access. Use the PCI host allocator for configuration writes. PMU, SysMMU and firmware staging require their own services.
4. After draining the initial link call `s5400_xnu_bus_bar(bus, NULL)` before retraining. Close the remaining Device mappings with `s5400_xnu_bus_close` during release. Serialize open, BAR changes and close with all users of those mappings.

## Register and interrupt policy

The [Zuma Pro pin bank table](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pinctrl/gs/pinctrl-gs.c) gives the bank offsets. The [Samsung GPIO code](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pinctrl/gs/pinctrl-samsung.c) describes CON and DAT. Native access requires the CP wake input in GPIO input mode and AP outputs in output mode. It preserves neighboring data bits. Supply both pin callbacks for an alternate mux or shared pin controller. The board restores the safe pin state on release.

The [Zuma PCIe controller](https://android.googlesource.com/kernel/google-modules/soc/gs/+/refs/tags/android-16.0.0_r0.10/drivers/pci/controller/dwc/pcie-exynos-rc.c) uses the PMU at 0x15460000 with channel offset 0x3ec4. The backend requests bits 0 and 10 through the host service. SYSREG shareability uses HSI1 offset 0x704. The stock Pixel 10a comparison confirms the controller resources and separated MSI mode.

The [CPIF controller](https://android.googlesource.com/kernel/google-modules/radio/samsung/s5400/+/refs/tags/android-16.0.0_r0.10/modem_ctrl_s5100.c) requests four aligned MSI vectors. Set `first_vector` from the actual allocation in bank zero. The backend enables the CP message and TX state vectors only. The receiver targets the production MSI page. The host binds SPI 416, the first separated line, through its GIC service. The callback takes the DT SPI number. Convert to the host interrupt namespace once in the board binding.

The handler acknowledges only pending control bits, then calls the nonblocking notification callback. Schedule deferred processing there. A notification alone cannot establish PHONE_START. The board still owns protocol validation, link-down handling, completion timeouts and packet queue interrupts.

## Verification

Run the [managed and diagnostic tests](unixnu.md#board-managed-cold-start) with regenerated trees. The mapping tests substitute XNU memory functions and cover every failed region acquisition, BAR lifecycle, alignment and excluded addresses. The Tensor fixture checks stale interrupt cleanup, unrelated pending bits, wrong mux, failed PMU updates, bind and drain failures, retry after release errors and individual I/O failures. These tests cannot validate a running XNU kernel or the handset's electrical state.
