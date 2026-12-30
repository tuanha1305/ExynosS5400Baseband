# XNU early boot on QEMU virt

The [runner](../tools/xnu_virt.py) boots the native Stallion Mach-O from the [Linux build](linux.md) under QEMU. It checks 20 function entries at EL1 and reads XNU's own message buffer. The [standalone guest](handoff.md) remains a separate test of the UART, GICv3 and timer.

For the profile that loads Apple extensions and reaches BSD root discovery, see [Prelinked QEMU](prelink.md).

## Standalone kernel boundary

The native kernel reached `trust_cache_runtime_init` on one QEMU 8.2.2 virtual CPU. Continuing reached `panic` with `image4 interface not available` in `bsd/kern/kern_trustcache.c`. The kernel has no prelinked Image4 provider. The trust cache checks remain enabled. No BSD startup, root filesystem, user space or physical boot was observed.

| Checkpoint | Evidence |
| --- | --- |
| Physical entry and MMU transition | XNU receives the physical boot argument pointer in x0 and enters `arm_init` with its high virtual alias. |
| Platform identification | `SecureDTInit` receives the ADT pointer. The linked Stallion result changes from `S5400_NOT_READY` (13) to `S5400_DISABLED` (12) before `arm_vm_init`. A separate guest with the wrong overlay ID returns `S5400_BOARD_MISMATCH` (2). |
| VM and scheduler | Execution reaches `pmap_bootstrap`, `kernel_bootstrap` and `kernel_bootstrap_thread`. |
| Early IOKit | Execution reaches `PE_init_iokit` and `OSlibkernInit`. IONVRAM parses the volatile CHRP bank. |
| Source provider | The kernel log reports successful corecrypto startup and POST. The next measured boundary is entry to the trust cache runtime. |

The ADT describes the Stallion platform. QEMU virt supplies different peripheral hardware. The native log reports missing interrupt-controller and CPU debug interface nodes during platform initialization. This trace does not demonstrate interrupt delivery, display output, PCIe or modem access on the phone.

## Reproduce

From the repository root, place the exported kernel at `build/unixnu/stallion-native/kernel.macho` and put `llvm-nm` on PATH. Use Python 3.10+ and a local `qemu-system-aarch64`, or build the Docker runner with the commands below in PowerShell.

```powershell
Get-Content boot/Dockerfile | docker build -t s5400-qemu:local -
python tools/xnu_virt.py --docker s5400-qemu:local
python -m unittest discover -s tests
```

The default command stops before executing the trust cache initializer, then runs the wrong-ID case up to `arm_vm_init`. It returns success only when both cases match. To continue the first guest to the current panic, run the following command. A panic yields a nonzero exit code and a diagnostic report. Omit `--docker s5400-qemu:local` for local QEMU. Use `--kernel PATH` to select another unstripped build of this profile.

```powershell
python tools/xnu_virt.py --docker s5400-qemu:local --diagnose
```

Inspect `build/xnu-virt/checkpoint.json`, `wrong-id.json` and `diagnose.json` for the input SHA-256, PC, exception level, board results and final status. The corresponding `.log` files contain the kernel message buffer when execution reaches the bootstrap thread. The diagnostic JSON records the panic format string separately because QEMU stops on entry to `panic`.

## Loader contract

- A temporary RAM image contains a two-instruction entry stub, the loadable Mach-O segments at their virtual offsets, zero-filled tails and the handoff metadata. The loader checks file bounds, segment overlap, the header location and the executable entry in `LC_UNIXTHREAD`.
- The guest owns 256 MiB at physical `0x80000000`. The virtual base is `0xfffffff007000000`. The header starts at `0x80004000`, boot arguments at `0x81400000` and the ADT at `0x81410000`. XNU builds its own page tables. These addresses apply only to this VM.
- Each run supplies fresh random seed bytes, a synthetic MP overlay selection, an in-memory 8 KiB NVRAM bank with its Adler checksum and the boot arguments `-v cpus=1 kt_fixed_zones=120`. The small zone budget keeps this 256 MiB diagnostic within the fixed allocator's per-size capacity. The allocator assertions remain active.
- The runner uses QEMU's GDB protocol over pipes for breakpoints, register reads and memory reads. It never writes kernel instructions or changes registers via the debugger. Docker receives a temporary read-only RAM file with networking disabled. No USB device, phone data or persistent NVRAM is attached.
