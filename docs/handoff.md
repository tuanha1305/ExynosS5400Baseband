# Pixel 10a early boot diagnostic

For the native kernel see [XNU early boot](xnu-virt.md). This separate experiment runs an AArch64 ELF at EL1 on [QEMU virt](https://www.qemu.org/docs/master/system/arm/virt.html). It checks the transition to virtual addresses, the ARM64 XNU boot argument layout and the Stallion platform description. It includes the original Apple SecureDT reader, with header shims for kernel dependencies. The guest contains no XNU kernel, Android boot image, modem firmware or phone bootloader.

## Reproduce

Use Python 3.10+, Clang with AArch64 and Darwin targets, LLD and QEMU with AArch64 system emulation. Supply local copies of three unmodified files from Apple xnu-10063.141.1. The tool pins each SHA-256 value.

- [pexpert/gen/device_tree.c](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/gen/device_tree.c)
- [pexpert/pexpert/device_tree.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/pexpert/device_tree.h)
- [pexpert/pexpert/arm64/boot.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/pexpert/arm64/boot.h)

Run these commands from the repository root with the source tree at `../xnu`.

```sh
python tools/virt.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --boot-header ../xnu/pexpert/pexpert/arm64/boot.h --run
python tools/build.py arm64 --link-test --with-handoff
python tools/build.py arm64e --link-test --with-handoff
python -m unittest discover -s tests
```

Omit `--run` for build only. To use Docker, build the runner with `docker build -t s5400-qemu:local - < boot/Dockerfile` in a POSIX shell, or `Get-Content boot/Dockerfile | docker build -t s5400-qemu:local -` in PowerShell. Replace `--run` with `--docker s5400-qemu:local`. The runner receives just a read-only guest ELF and has networking disabled.

The successful run ends with `PASS: stallion diagnostic, modem disabled`. Seven negative runs reject a shifted ADT pointer, inconsistent memory metadata, an incorrect board name, a wrong virtual timer PPI, an unsupported UART access width, a mismatched loader overlay ID and an incorrect revision. Each prints its expected failure and the tool exits successfully only when every result matches.

## Memory evidence and limits

[The memory profile](../boards/stallion-memory.json) contains the initial 2 GiB bank, all 33 fixed reservations and sizes for 14 dynamically placed pools, including disabled nodes. The [factory verifier](unixnu.md#factory-archive) compares that profile against each of the four CP1A.260505.005 base trees merged with the production overlay. The checker refuses unexpected FDT reservation entries or address translation. It checks the dynamic sizes only. The actual placement of those pools, additional banks, bootloader reservations and loader ownership must come from a live platform handoff.

[The generator](../tools/handoff.py) checks bounds, alignment, overlap and the high virtual alias. It assumes an independently owned contiguous range. Only the QEMU fixture supplies one here. The guest uses a 256 MiB window starting at 0x80000000, with boot arguments at 0x80010000, the tree at 0x80020000, the entry at 0x80200000 and a kernel data limit at 0x80400000. These are fixture addresses. Never use this layout to place a payload on a phone.

The [guest](../boot/virt.c) runs on one virtual Cortex-A57. It uses 4 KiB pages and a PL011 console. It maps the diagnostic image, metadata and specific GIC and UART pages, enables translation, switches code, exception vectors and stack to the high alias, and removes the low RAM mapping. CPU translation probes check the read-only ADT, the guard page and absence of low mappings for the code, tree, modem IPC and MSI addresses. These checks say nothing about device DMA isolation. No Pixel registers are accessed.

## Interrupt and console tests

The [assembly IRQ entry](../boot/virt.S) saves general registers on the high stack and returns with `eret`. All guest C objects use `-mgeneral-regs-only`. Only the guest initializes the global distributor, CPU interface and exception vectors. It owns one CPU and a cold GICv3 with a single security state. These operations must stay out of a running phone kernel.

| Test | QEMU virt | Pixel 10a evidence |
| --- | --- | --- |
| GICv3 | Distributor at 0x08000000 and CPU0 redistributor at 0x080a0000 | Stock DT describes 0x10400000 and 0x10440000 |
| Generic timer | Read CNTFRQ_EL0 locally, take three Group 1 IRQs on INTID 27 | Stock timer clock 24,576,000 Hz and virtual PPI 11 |
| UART | PL011 at 0x09000000, transmit interrupt on SPI 1 / INTID 33 | Exynos at 0x10870000, 256 bytes, 32-bit accesses and SPI 641 |

The timer test rejects an incorrect clock, undersized mapping, zero interval, duplicate arm and wrong INTID. It cancels a timer and repeats cancellation after a masked expiry. On the next expiry it waits for CNTV_CTL_EL0.ISTATUS before unmasking IRQs. The handler disables the timer before EOI. After two more one-shot interrupts the guest checks the saved compare, control, priority, enable, pending and active state. The PL011 test writes a byte, checks the pending TX condition, takes a separate shared interrupt, clears the source and checks for complete teardown.

The [QEMU board](https://github.com/qemu/qemu/blob/v8.2.2/hw/arm/virt.c) and [PL011 implementation](https://github.com/qemu/qemu/blob/v8.2.2/hw/char/pl011.c) define the virtual routing and transmit behavior. The [ARM timer binding](https://github.com/torvalds/linux/blob/master/Documentation/devicetree/bindings/timer/arm,arch_timer.yaml) specifies the virtual timer in the third interrupt tuple. The [GICv3 definitions](https://github.com/torvalds/linux/blob/master/include/linux/irqchip/arm-gic-v3.h) and [Samsung serial definitions](https://github.com/torvalds/linux/blob/master/include/linux/serial_s3c.h) document the register fields used here.

The [early I/O API](../include/S5400Early.h) requires a platform-owned interrupt domain. Only use an exclusive, unused local virtual timer with IRQs masked on its owning CPU. The platform must prepare the redistributor and Group 1 route first. Use `S5400_STALLION_HZ` on the Pixel and stop on a clock mismatch. The platform handler acknowledges the interrupt, calls `s5400_early_timer_fire` for INTID 27 and completes the EOI and any required deactivation. Close before handing the timer to XNU. Never borrow a live scheduler timer.

The Exynos byte writer assumes the board already owns the powered UART with clocks, mux, baud rate and CPU transmit mode configured. It polls with a finite budget and leaves the configuration untouched. Only the simulated register tests exercise this code. No UART is selected as the physical Pixel console by this experiment.

## UniXNU integration point

The [Stallion device profile](kernel.md) patches the XNU call site. The guest runs the same C adapter with synthetic loader properties and an empty volatile CHRP bank. These guest inputs provide no physical board identification. The virtual guest does not run the XNU kernel or IOKit.

`build/virt/` contains the test ELF, `args.bin`, `stallion.adt` and a pair of Mach-O objects per architecture named `StallionBoot-<arch>.o` and `StallionEarly-<arch>.o`. The optional Darwin link test uses these objects with the matching baseband archive. The [early check](../boot/stallion.c) has no QEMU, UART or MMU initialization code. The check uses the pinned ARM64 ABI, generated fixed reservations and SecureDT. The shims and stand-ins are for compilation and testing. The [native Linux build](linux.md) checks the linked call in XNU separately.

For a board worker using this handoff format, call [s5400_stallion_boot_check](../include/S5400StallionBoot.h) immediately after [initial platform setup](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/osfmk/arm/arm_init.c) and before [the device tree slides](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/arm/pe_init.c). Pass the original physical BootArgs address separately because XNU may have copied the structure. Pass an independently established overlay ID and revision. The current contract expects BootArgs before DeviceTree, a single contiguous owned range and a trusted tree already initialized by platform code.

- `S5400_DISABLED` is the expected result for the diagnostic tree.
- `S5400_INVALID` indicates an unsupported layout or inconsistent memory metadata.
- `S5400_BOARD_MISMATCH` indicates inconsistent platform evidence.
- `S5400_OK` only admits a matching managed description. The check never starts hardware.

A real boot still requires a loader-owned memory map, a complete platform tree and kernel, a supported console and working Tensor services. The [board adapter](stallion.md) has separate acquisition and teardown requirements.
