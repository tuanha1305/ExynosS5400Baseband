# Read-only APFS data disk on QEMU

The Stallion storage profile boots the [mockfs guest](prelink.md#mount-a-test-root-and-run-pid-1) on `md0` and attaches an empty 128 MiB APFS container via VirtIO. XNU recognizes the container. The local PID 1 sees `disk0`, `disk1` and `disk1s1` through devfs. **Mounting the APFS data volume currently fails with EPERM.** The kernel reports a System Policy denial for `file-read-data` on `/dev/disk1s1`.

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
foreach ($file in "apfs-init","data.img") {
    docker cp "${name}:/work/port/build/guest-init/$file" "$target/$file"
    if ($LASTEXITCODE) { throw "Copy failed for $file" }
}
python tools/xnu_virt.py --docker s5400-qemu:local --storage
```

The [image builder](../unixnu/linux/apfs.sh) fetches [apfsprogs b9c4cb4](https://github.com/linux-apfs/apfsprogs/tree/b9c4cb404f88ffab6c4f260bbab29a8fb4784907), builds `mkapfs` and `apfsck`, and formats a fresh regular file with the label `Stallion`. The older Ubuntu 24.04 package produced a checkpoint map whose order XNU rejected even though its own checker passed. Each fresh image has new identifiers. Docker binds the file read-only and QEMU exposes a read-only raw drive. No host disk, USB passthrough or network is available to the guest.

## Two separate results

- `--storage` stops at the entry to the mount syscall. The host requires live storage class metadata, VirtIO readiness, capacity of 262144 sectors, multiple reads, no read failures, a first-sector SHA-256 matching the image and an APFS stable checkpoint in the log. The test process uses `getdirentries64` on `/dev`. The runner reads its directory records at EL0 and checks all three block device names. Three runs each recorded 30 reads. The wrong-board run must still return `S5400_BOARD_MISMATCH`.
- `--apfs` continues to the mount return. Run this separately when investigating the permission failure. It exits nonzero on the current profile. Success would require a zero return, a read-only APFS volume at `/dev/stallion` from `/dev/disk1s1` with matching `statfs64` metadata, and a directory read. These last checks have only been tested with synthetic records. The random file read on `md0` remains a separate check.

```powershell
python tools/xnu_virt.py --docker s5400-qemu:local --apfs
Get-Content build/xnu-virt/apfs-checkpoint.log -Tail 10
```

The runner saves separate `storage-checkpoint` and `apfs-checkpoint` JSON and log files under `build/xnu-virt`. The latter records `mount_errno = 1` and `passed = false`. The name `launchd(1)` in the denial refers to our [static test executable](../boot/guest-init.S) at that path. The VM explicitly trusts only its pinned test executable in addition to the two original trust modules. The profile keeps the existing Image4, AMFI and sandbox policies. A permitted mount requires an authorized execution context with access to the volume.

## Scope of the bindings

The [storage configuration](../unixnu/configs/stallion_storage_defconfig) links SoftwareAES and VirtioMmioBlock against the original extensions. A build-local [platform patch](../unixnu/kernel/armdt-qemu.patch) publishes devices below `/qemu-io` while the board check still reads the Pixel `/arm-io` data. QEMU 8.2.2 bus 0 uses the 512-byte MMIO window at `0x0a000000`.

The [storage symbols](../unixnu/scripts/storage-bindings.S) apply only to 21H461 with the pinned prelink slide. They were measured against the diskless Stallion prelink using the static class and dispatch checks in [UniXNU's storage audit](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/scripts/audit-storage-interface.py) with LLVM DWARF tools and IOStorageFamily `e45fbe30`. The runner checks the live superclass link and class sizes (0x90 and 0x88). Requalify these addresses before changing OS builds. The guest has no Pixel UFS controller, persistent data, APFS root or modem operation.
