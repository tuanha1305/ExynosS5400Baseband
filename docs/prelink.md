# Stallion QEMU boot with Apple extensions

The prelinked diagnostic reaches `bsd_init`, `IOKitBSDInit` and `IOFindBSDRoot` under QEMU 8.2.2. The kernel waits for an `IOMedia` object with content type `Apple_HFS`. This virtual machine has no disk. No root mount, user process, phone boot or modem activity was observed.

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

## What the test checks

- The main run checks 25 EL1 function entries. The initial diagnostic returns `S5400_DISABLED`. A second guest with a different overlay ID must return `S5400_BOARD_MISMATCH` before VM initialization.
- The kernel log must report successful corecrypto startup and POST, loading the Image4, AMFI and sandbox policies, and loading both original trust cache modules. The QEMU ADT declares the model `stallion-qemu`, the SHA-384 method and platform-only AMFI mode.
- Two seconds after reaching root discovery the runner interrupts the VM to inspect its log and counters. It requires a root media wait, one CPU, an initialized GIC and at least one timer interrupt. Add `--diagnose` to sample after five seconds and omit the wrong-ID run.
- Inspect `build/xnu-virt/prelink-checkpoint.json`, `prelink-checkpoint.log` and `prelink-wrong-id.json`. The final sample is a debugger stop, separate from the 25 function entries.

## Memory and scope

The prelinked layout places the virtual base at `0xfffffff004000000` so extension segments fit below the kernel header at physical `0x83004000`. Arguments, ADT and the trust bundle reside at `0x84800000`, `0x84810000` and `0x84900000` respectively. The top of the handoff is `0x84a00000`. All addresses are QEMU-only.

The build-local [ArmCpu patch](../unixnu/kernel/armcpu-qemu.patch) reads the GIC from `/qemu-io/intc`. Its distributor and redistributor are at `0x08000000` and `0x080a0000`. The original `/arm-io` ranges remain available to the Stallion board check. The VM exposes one CPU and a 24.576 MHz counter.

The two- and five-second samples each recorded three timer interrupts. These samples establish initial delivery only. Sustained timer and scheduler progress during the wait is unverified.

The log also reports unavailable nonce data and missing platform manifest properties. The VM has no Apple boot chain or hardware-backed identity. A successful sample only establishes the measured QEMU behavior. UniXNU's emitter still marks the candidate experimental and its ABI and runtime unqualified.
