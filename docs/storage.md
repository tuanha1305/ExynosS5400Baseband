# Read-only APFS data disk on QEMU

The Stallion storage profile boots the [mockfs guest](prelink.md#mount-a-test-root-and-run-pid-1) on `md0` and attaches a 128 MiB APFS container via VirtIO. With `--apfs`, XNU mounts `/dev/disk1s1` on `/dev/stallion` read-only during boot. The local test program runs as PID 1, lists devfs and reads the mounted root directory. The `--apfs-file` variant also verifies a file on the volume. Both use mockfs as the boot root. The separate `--apfs-root` diagnostic reaches root authentication and stops before PID 1.

## Reproduce

Use the [Linux workspace and toolchain](linux.md) and the [21H461 inputs and QEMU image](prelink.md). Refresh the source directories in an existing container before building. Run from the repository root with `llvm-nm` on PATH.

```powershell
$name = "stallion-xnu-linux"
foreach ($stage in "kernel.sh storage","guest-init.sh apfs","apfs.sh") {
    $parts = $stage.Split(" ")
    $parts[0] = "port/unixnu/linux/" + $parts[0]
    docker exec $name bash @parts
    if ($LASTEXITCODE) { throw "Failed $stage" }
}
$target = "build/unixnu/stallion-storage"
New-Item -ItemType Directory -Force $target | Out-Null
$work = "/work/out/stallion/ipados-17.7.11-21H461/stallion_storage"
docker cp "${name}:$work/kernel/." $target
if ($LASTEXITCODE) { throw "Kernel copy failed" }
foreach ($file in "apfs-init","volume-init","data.img") {
    docker cp "${name}:/work/port/build/guest-init/$file" "$target/$file"
    if ($LASTEXITCODE) { throw "Copy failed for $file" }
}
python tools/xnu_virt.py --docker s5400-qemu:local --apfs
```

The [image builder](../unixnu/linux/apfs.sh) fetches [apfsprogs b9c4cb4](https://github.com/linux-apfs/apfsprogs/tree/b9c4cb404f88ffab6c4f260bbab29a8fb4784907), builds `mkapfs` and `apfsck`, and formats a fresh regular file with the label `Stallion`. The older Ubuntu 24.04 package produced a checkpoint map whose order XNU rejected even though its own checker passed. Each fresh image has new identifiers. Docker binds the file read-only and QEMU exposes a read-only raw drive. No host disk, USB passthrough or network is available to the guest.

## Boot mount and controls

- `--storage` stops at the entry to the mount syscall. The host requires live storage class metadata, VirtIO readiness, capacity of 262144 sectors, multiple reads, no read failures, a first-sector SHA-256 matching the image and an APFS stable checkpoint in the log. The test process uses `getdirentries64` on `/dev`. The runner reads its directory records at EL0 and checks all three block device names. Three runs each recorded 30 reads. The wrong-board run must still return `S5400_BOARD_MISMATCH`.
- `--apfs` selects the [boot mount](../unixnu/kernel/stallion-data.patch) and the pinned `volume-init` program. The storage kernel waits for the fixed device with bounded retries, creates the mount point and uses XNU's normal mount request during init setup. It checks the RAM root, VirtIO bus address and capacity. The request uses the current process credentials and requires read-only, no-exec, no-suid and no-device flags. The runner requires a successful mount return before exec, followed by `statfs64` and a directory read from EL0. Three runs on a fresh image each showed 54 reads without errors, 32768 blocks of 4096 bytes, and the entries `.` and `..`. The image hash stayed unchanged.
- `--apfs-direct` keeps the original request as a separate control. The `apfs-init` process attempts to mount the block device after exec. System Policy still denies `file-read-data` with `EPERM`. This diagnostic exits nonzero and writes a separate failure report. It is never used as a fallback.

```powershell
Get-Content build/xnu-virt/apfs-checkpoint.json -Raw | ConvertFrom-Json | Select-Object passed,mount_errno,volume
python tools/xnu_virt.py --docker s5400-qemu:local --storage
# Expected denial
python tools/xnu_virt.py --docker s5400-qemu:local --apfs-direct
Get-Content build/xnu-virt/direct-checkpoint.log -Tail 10
```

The boot mount follows the lifecycle of UniXNU's [data volume initialization](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/patches/xnu/offline-owner-systemos-mount.patch). Only the storage development kernel compiles this code, and both `--apfs` and `--apfs-file` set `stallion-data=1`. The [static test program](../boot/guest-init.S) uses filesystem calls. Each mockfs VM trusts the pinned build of its own test program in addition to the two original trust modules. The runner requires the Image4, AMFI and sandbox policy logs. The separate 32-byte read from `/probe.bin` checks mockfs.

## Verify a file across three APFS blocks

After building the storage kernel above, install the optional writer dependencies in the x86-64 Ubuntu 24.04 build container. The extra kernel image and modules are extracted for QEMU only. This step needs access to the Ubuntu package archive and GitHub.

```powershell
docker exec $name apt-get update -qq
if ($LASTEXITCODE) { throw "Package index failed" }
docker exec $name apt-get install -y --no-install-recommends qemu-system-x86 busybox-static zstd kmod linux-headers-6.8.0-31-generic gcc-13
if ($LASTEXITCODE) { throw "Writer prerequisites failed" }
docker exec $name bash port/unixnu/linux/apfs.sh --files
if ($LASTEXITCODE) { throw "APFS writer failed" }
foreach ($file in "files.img","stallion.bin","file-init") {
    docker cp "${name}:/work/port/build/guest-init/$file" "$target/$file"
    if ($LASTEXITCODE) { throw "Copy failed for $file" }
}
$before = (Get-FileHash "$target/files.img").Hash
python tools/xnu_virt.py --docker s5400-qemu:local --apfs-file
if ($LASTEXITCODE) { throw "File test failed" }
if ((Get-FileHash "$target/files.img").Hash -ne $before) { throw "APFS image changed" }
$report = Get-Content build/xnu-virt/apfs-file-checkpoint.json -Raw | ConvertFrom-Json
$report.apfs_file
```

The [writer](../unixnu/linux/apfs-writer.sh) builds [linux-apfs-rw at 84d02be](https://github.com/linux-apfs/linux-apfs-rw/tree/84d02be3d0d9cbbd38cbd1b71866dd275c1427a4) and loads it only in a temporary Linux QEMU VM with no network. Its only writable disk is a copy of a freshly formatted image. It creates an empty `/dev` directory and a random 8193-byte `/stallion.bin`, unmounts, remounts read-only and compares the bytes. The builder runs `apfsck` offline before publishing the pair. Keep `files.img` and its reference `stallion.bin` from the same run. The empty `data.img` stays separate.

The ARM64 XNU VM receives only the read-only disk and its normal boot inputs. PID 1 opens `/dev/stallion/stallion.bin`, reads two 4096-byte blocks plus one byte, requests a further byte at EOF and closes the descriptor. The runner compares the EL0 buffer byte for byte with the host reference and records both SHA-256 values. It also requires a single directory entry for the file, the exact read length and zero returns for the EOF read and close. Changing one bit in the last byte of a **copy** of the reference made the test fail as expected.

## Probe the boot root separately

```powershell
# Expected to exit nonzero with the generated data volume
python tools/xnu_virt.py --docker s5400-qemu:local --apfs-root
Get-Content build/xnu-virt/apfs-root-checkpoint.json -Raw | ConvertFrom-Json | Select-Object root_device,mount_errno,panic,prelink
Get-Content build/xnu-virt/apfs-root-checkpoint.log -Tail 16
```

This diagnostic selects `rd=disk1s1` with the two original trust modules and no RAM disk, test executable or boot data mount. XNU selects the volume and `vfs_mountroot` returns 0. The APFS log confirms the mount and reports that root hash authentication is required. The generated data volume lacks an authenticated system snapshot. XNU panics with `rootvp not authenticated after mounting` before PID 1. The report distinguishes `root_selected`, `apfs_root_mount`, `root_authenticated` and `root_ready`. Only the first two are true. The diagnostic retains the normal authentication checks and would stop at `bsd_utaskbootstrap` on success.

Use [the 21H461 system data test](system-root.md) to read SystemVersion.plist on the original GPT disk from PID 1. The separate direct root probes require `--diagnose` to reproduce the authentication failure.

## Scope of the bindings

The [storage configuration](../unixnu/configs/stallion_storage_defconfig) links SoftwareAES and VirtioMmioBlock against the original extensions. A build-local [platform patch](../unixnu/kernel/armdt-qemu.patch) publishes devices below `/qemu-io` while the board check still reads the Pixel `/arm-io` data. QEMU 8.2.2 bus 0 uses the 512-byte MMIO window at `0x0a000000`.

The [storage symbols](../unixnu/scripts/storage-bindings.S) apply only to 21H461 with the pinned prelink slide. They were measured against the diskless Stallion prelink using the static class and dispatch checks in [UniXNU's storage audit](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/scripts/audit-storage-interface.py) with LLVM DWARF tools and IOStorageFamily `e45fbe30`. The runner checks the live superclass link and class sizes (0x90 and 0x88). Requalify these addresses before changing OS builds. Pixel UFS, writable persistent storage under XNU, a fully booted APFS root and modem operation remain untested.
