# Stallion QEMU boot with Apple extensions

The prelinked diagnostic reaches `bsd_init`, `IOKitBSDInit` and `IOFindBSDRoot` under QEMU 8.2.2. The default VM has no disk and waits for an `IOMedia` object with content type `Apple_HFS`. With `--ramdisk`, XNU mounts a temporary mockfs root and runs one local ARM64 test process as PID 1. Both configurations leave the modem disabled. Physical boot remains untested.

## Build and run

Prepare the container, sources and compiler using the [Linux instructions](linux.md). The explicit `prelink` stage uses the Apple restore URL in the pinned [21H461 profile](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/profiles/os/ipados-17.7.11-21H461/profile.toml). On a cache miss, UniXNU uses HTTP ranges to read the manifest, kernelcache and two trust cache members. Keep those files and the combined kernel local. Only this stage needs them.

From the repository root in PowerShell, with the container running and `llvm-nm` on PATH, run the following. For a retained workspace copy the current source directories first, as described in the Linux instructions.

```powershell
$name = "stallion-xnu-linux"
docker exec $name bash port/unixnu/linux/kernel.sh prelink
if ($LASTEXITCODE) { throw "Prelink failed" }
$work = "/work/out/stallion/ipados-17.7.11-21H461/stallion_prelink"
$target = "build/unixnu/stallion-prelink"
New-Item -ItemType Directory -Force $target | Out-Null
docker cp "${name}:$work/kernel/." $target
if ($LASTEXITCODE) { throw "Copy failed" }
python tools/prelink_inputs.py $target
Get-Content boot/Dockerfile | docker build -t s5400-qemu:local -
python tools/xnu_virt.py --docker s5400-qemu:local --prelink
```

The [runner](../tools/xnu_virt.py) checks the staged kernel against its local prelink report and verifies the SHA-256 of the trust bundle. The emitter checks the original kernelcache hash against the profile, selects 30 extensions and checks that their executable sections match the originals. It supplies the sparse header list and the original AMFI initializer to the two XnuPrelink patches. The profile uses the prelinked corecrypto provider. The [standalone configuration](xnu-virt.md) keeps its source provider and separate output directory.

## Default checks

- The main run checks 25 EL1 function entries. The initial diagnostic returns `S5400_DISABLED`. A second guest with a different overlay ID must return `S5400_BOARD_MISMATCH` before VM initialization.
- The kernel log must report successful corecrypto startup and POST, loading the Image4, AMFI and sandbox policies, and loading both original trust cache modules. The QEMU ADT declares the model `stallion-qemu`, the SHA-384 method and platform-only AMFI mode.
- Two seconds after reaching root discovery the runner interrupts the VM to inspect its log and counters. It requires a root media wait, one CPU, an initialized GIC and at least one timer interrupt. Add `--diagnose` to sample after five seconds and omit the wrong-ID run.
- Inspect `build/xnu-virt/prelink-checkpoint.json`, `prelink-checkpoint.log` and `prelink-wrong-id.json`. The final sample is a debugger stop, separate from the 25 function entries.

## Mount a test root and run PID 1

Complete the prelink build above, then run these commands from the repository root. They also refresh the two new files in a retained Linux container.

```powershell
$name = "stallion-xnu-linux"
$target = "build/unixnu/stallion-prelink"
docker cp boot/guest-init.S "${name}:/work/port/boot/guest-init.S"
if ($LASTEXITCODE) { throw "Assembly copy failed" }
docker cp unixnu/linux/guest-init.sh "${name}:/work/port/unixnu/linux/guest-init.sh"
if ($LASTEXITCODE) { throw "Build script copy failed" }
docker exec $name bash port/unixnu/linux/guest-init.sh
if ($LASTEXITCODE) { throw "Guest build failed" }
docker cp "${name}:/work/port/build/guest-init/guest-init" "$target/guest-init"
if ($LASTEXITCODE) { throw "Guest copy failed" }
python tools/xnu_virt.py --docker s5400-qemu:local --prelink --ramdisk
```

The [build script](../unixnu/linux/guest-init.sh) calls the Linux toolchain's ld64 ad-hoc signer. The [runner inputs](../tools/guest_init.py) pin the entire result by SHA-256. A different executable fails before QEMU starts. The runner verifies the original 21H461 trust bundle and copies its two modules byte for byte into a temporary bundle. It adds a third module for this one test binary, following the [UniXNU test profile](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/scripts/build-native-user-fixture.py). This is explicit trust by the VM owner. The executable has no Apple signature. The stored kernel and trust inputs remain unchanged.

The loader passes `rd=md0` and a 28 KiB `/chosen/memory-map/RAMDisk` at physical `0x84910000`. UniXNU's two-file mockfs format has a 4 KiB header, five pages for [guest-init](../boot/guest-init.S) at `/sbin/launchd`, and one page for `/probe.bin`. The latter contains 32 fresh random bytes. The filesystem lives only in the guest RAM image.

| Stage | Required evidence |
| --- | --- |
| Kernel | 35 ordered EL1 stops, including memory device registration, VFS and mockfs mount, block I/O, BSD task startup and the Mach-O loader |
| Root | BSD selects `md0`, the root vnode is non-null at `bsd_utaskbootstrap`, and the log records the attempt to load `/sbin/launchd` |
| User | Two EL0 stops at the test program's entry and completion. The program calls `getpid`, `open`, `read` and `close`. The host checks PID 1, the descriptor, byte count, close result and SHA-256 of the bytes on the user stack |

Inspect `build/xnu-virt/ramdisk-checkpoint.json` and `ramdisk-checkpoint.log`. The runner snapshots the kernel log at `exec_mach_imgact` while kernel mappings are visible. The JSON includes the later EL0 stops. A second VM checks the wrong overlay ID. Add `--diagnose` to omit that VM and extend the timeout for each mount and user step to five seconds.

The process loops at its completion marker until QEMU stops. This test covers one static executable on mockfs. It does not exercise APFS, persistent storage, Apple's launchd, an OS distribution or any Pixel hardware.

The separate [storage profile](storage.md) attaches a read-only VirtIO data disk and checks APFS discovery, the read-only boot mount and a file read from PID 1. The separate APFS root probe stops at root authentication.

## Memory and scope

The prelinked layout places the virtual base at `0xfffffff004000000` so extension segments fit below the kernel header at physical `0x83004000`. Arguments, ADT and the trust bundle reside at `0x84800000`, `0x84810000` and `0x84900000` respectively. The top of the handoff is `0x84a00000`. All addresses are QEMU-only.

The build-local [ArmCpu patch](../unixnu/kernel/armcpu-qemu.patch) reads the GIC from `/qemu-io/intc`. Its distributor and redistributor are at `0x08000000` and `0x080a0000`. The original `/arm-io` ranges remain available to the Stallion board check. The VM exposes one CPU and a 24.576 MHz counter.

The two- and five-second samples each recorded three timer interrupts. These samples establish initial delivery only. Sustained timer and scheduler progress during the wait is unverified.

The log also reports unavailable nonce data and missing platform manifest properties. The VM has no Apple boot chain or hardware-backed identity. A successful sample only establishes the measured QEMU behavior. UniXNU's emitter still marks the candidate experimental and its ABI and runtime unqualified.
