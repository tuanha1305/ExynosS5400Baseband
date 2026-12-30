# Build the Stallion kernel on Linux

This builds the [diagnostic profile](kernel.md) with UniXNU in a dedicated Ubuntu 24.04 container. It needs internet access to download the pinned public sources. The native kernel excludes prelinked extensions. No phone, Apple SDK, IPSW or Android factory archive is required. The installer writes to `/opt` and `/usr/bin` inside the container. Do not run the setup script on a shared host.

For the optional [prelinked QEMU profile](prelink.md), complete this setup first. That profile also reads selected components of the Apple restore archive.

## Create a workspace

Use Docker in Linux container mode. These PowerShell commands run from the repository root. They use 12 CPUs and up to 12 GiB of RAM plus 2 GiB of swap. Allow at least 20 GiB of free Docker storage. Use a fresh container name for a new build.

```powershell
$name = "stallion-xnu-linux"
docker build -t stallion-xnu-host unixnu/linux
docker run -d --name $name --cpus=12 --memory=12g --memory-swap=14g stallion-xnu-host
docker exec $name mkdir -p /work/port
foreach ($d in "src","include","boot","boards","tools","unixnu") {
    docker cp "$d/." "${name}:/work/port/$d"
    if ($LASTEXITCODE) { throw "Copy failed for $d" }
}
```

Only use a clean source tree for the copy. The build runs on the container filesystem because UniXNU uses case-sensitive paths and symbolic links. No host volume or USB device is mounted.

## Compile

```powershell
foreach ($stage in "fetch","setup","kernel") {
    docker exec $name bash port/unixnu/linux/kernel.sh $stage
    if ($LASTEXITCODE) { throw "$stage failed" }
}
```

- `fetch` selects UniXNU `8d507ace`, resolves the ArmCpu, ArmDTPlatform, SoftwareAES, VirtioMmioBlock and XnuPrelink submodules and the kernel feeds, and checks the board configuration.
- `setup` checks the host LLVM 20 tools and builds AArch64 Clang from LLVM `58c46bae` with UniXNU's XNU builtin patch. The compiler itself uses `-O1` and LLD to reduce build time. XNU keeps its own compiler flags. The upstream installer supplies the remaining Linux tools.
- `kernel` runs UniXNU with `--skip-prelink` and checks the staged file against the unstripped kernel, the initial translation granules, the ARM64 objects and the direct call to the Stallion entry in `arm_init`.

The LLVM source archive is verified against the SHA-256 in [build-clang.sh](../unixnu/linux/build-clang.sh). The source and Ninja build directory persist across runs. Resume an interrupted stage with e.g. `docker exec -e JOBS=4 $name bash port/unixnu/linux/kernel.sh setup`. Run the remaining stages in order. The default parallelism is ten Clang jobs and eight kernel jobs.

## Inspect the output

```powershell
$work = "/work/out/stallion/ipados-17.7.11-21H461/stallion"
docker exec $name ls -lt "$work/logs"
docker exec $name bash port/unixnu/linux/audit.sh
New-Item -ItemType Directory -Force build/unixnu/stallion-native | Out-Null
docker cp "${name}:$work/kernel/." build/unixnu/stallion-native
foreach ($f in "kernel-audit.json","object-audit.json") {
    docker cp "${name}:$work/tree/build/xnu/$f" build/unixnu/stallion-native
}
Get-FileHash build/unixnu/stallion-native/kernel.macho
docker stop $name
```

Restart the retained workspace with `docker start $name`. Copy changed sources before rebuilding. After changing the patch list or pinned inputs, start in a fresh workspace. The first bootstrap pass can report unresolved archive symbols while collecting compile records. Check the final exit status and `logs/kernel.log` before using any output left by an earlier run.

A new build can change the Mach-O UUID and embedded Darwin build timestamps. Compare each exported SHA-256 to that run's `kernel-audit.json`. The Linux linker warned about absent SDK platform and framework search directories. The final image passed the undefined symbol check.

The output is a development Mach-O for [QEMU early boot](xnu-virt.md). The audit compares the staged executable with the finalized source-provider image and its SHA-256 record. The earlier `.noctf` link output lacks that finalization. The generic upstream build directory name `DEVELOPMENT_ARM64_BCM2837` is shared across boards. The kernel has no Pixel boot image wrapper or verified hardware boot path.
