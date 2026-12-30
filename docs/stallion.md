# Pixel 10a MP board adapter

The [Stallion entry](../include/S5400Stallion.h) connects the [Tensor G4 backend](tensor.md) to board services supplied by a UniXNU kernel. Host tests exercise this entry with Apple's SecureDT reader and a simulated PCIe endpoint. There is no installed kernel worker or hardware boot result.

The [early handoff test](handoff.md) adds memory metadata for a QEMU-owned window and exercises this description after enabling the ARM64 MMU.

## Reproduce the board description

Use a local Google factory ZIP for CP1A.260505.005 or CP3A.261005.005 and the [factory checker](unixnu.md#factory-archive) to verify provenance. The ADT generator uses checked-in constants so development and testing can run offline without the ZIP. The checker compares those constants and the [modem inventory](../boards/mp.json) against every merged base tree. The optional device check also verifies the Android build, radio, board revision and selected overlay index.

```sh
python tools/firmware.py /path/to/stallion-factory.zip --libfdt libfdt.so.1
python tools/build.py test
python tools/stallion.py build/stallion-mp-diag.adt
python tools/stallion.py --board-managed build/stallion-mp-managed.adt
python tools/build.py test --adt build/stallion-mp-managed.adt
```

The generator refuses to overwrite existing files. Both outputs are unsigned ADT subsets for host integration. They omit bootloader memory ownership, the kernel handoff, console and other platform devices. They cannot boot a phone.

| Resource | Stock MP data and ADT representation |
| --- | --- |
| Board | DTBO ID `0x61306`, revision `0x10000`, normalized compatibility strings `google,stallion` and `google,zumapro` |
| CPUs | Eight MPIDRs from `0x0` to `0x700` in steps of `0x100`, ARMv9.2, 24,576,000 Hz timer |
| PSCI | 1.0, SMC |
| Architectural timer | Virtual PPI 11, INTID 27 |
| Exynos UART0 | `0x10870000` with 256 bytes, 32-bit accesses, SPI 641 |
| GICv3 | Distributor at `0x10400000` with 64 KiB, redistributors at `0x10440000` with 2 MiB |
| PCIe SysMMU | HSI1 at `0x12060000` with 64 KiB, fault SPI 424 |
| PCIe primary MSI | Level-high SPI 416, GIC INTID 448 |

The generator uses offsets from `0x10000000` for arm-io registers. It assumes CPU0 is running for the fixture. The bootloader must determine actual CPU state and reserve physical memory. The [GICv3 translation](https://github.com/torvalds/linux/blob/master/drivers/irqchip/irq-gic-v3.c) adds 32 to the DT SPI number. Only the primary MSI interrupt passes through this adapter. The domain owner must service SysMMU faults separately.

## Board worker contract

1. Start with a zeroed `struct s5400_stallion`. Fill `host.ops` according to [the Pixel contract](../include/S5400Pixel.h). Obtain the canonical board through independent identification. The adapter sets the context to the host and installs its own tensor, identity and quiesce callbacks. The first member supports the optional native XNU bus.
2. Supply persistent services for masked PMU updates, level-high binding and synchronous removal by absolute INTID, deferred event handling, DMA quiescence and atomic HSI1 page changes. The board retains responsibility for exclusive acquisition, verified image handling, clocks, PHY tuning, BAR setup, DMA isolation and release. Keep the session and service table alive and serialize start and stop.
3. Call `s5400_stallion_start(&host, &services, &report)` from the board worker. A diagnostic node returns `S5400_DISABLED`. A managed node must match the modem resources, GIC, SysMMU, PSCI and boot CPU timer before any service runs. The [generic entry](unixnu.md) does not perform these extra checks.
4. On success or `report.cleanup_failed`, call `s5400_pixel_stop(&host.session)`. While it returns false, retain the entire host and its ownership. Retry stop before reuse. A failed interrupt drain blocks all DMA teardown.

Only six fixed identity windows reach the page service. IPC, MSI, downlink control, uplink, GNSS and voice use 2,048, 1, 256, 1,024, 1,024 and 3 pages respectively. A failed addition stops setup. After quiescence the adapter removes the live prefix of the unfinished window and then each complete window in reverse order. A failed removal preserves the exact remaining prefix for retry. The provider must complete translation invalidation before reporting success.

## Test the XNU reader

Use the unmodified `xnu-10063.141.1` files listed in [the integration notes](unixnu.md).

```sh
python tools/xnu_reader.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --board stallion build/stallion-mp-diag.adt
python tools/xnu_reader.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --board stallion --expect-managed build/stallion-mp-managed.adt
```

The [service fixture](../tests/stallion.inc) checks all 4,356 page addresses, incorrect INTIDs, interrupt draining, failures within and between mapping windows, and retry after partial teardown. Real PMU calls, GIC delivery, SysMMU translations and modem readiness remain unverified.
