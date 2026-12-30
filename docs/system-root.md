# Original 21H461 APFS root on QEMU

Use `--system-data` to inspect the original restore image from a running local PID 1 on QEMU. The root stays on `md0`. XNU mounts the APFS volume read-only at `/dev/stallion` with no-exec, no-suid and no-device flags. The test reads the system version without running any program from the volume.

Direct boot from this particular restore image still fails root authentication. The runner now detects the unsealed volume with zero snapshots before launching the VM. It exits with status 2 for the three direct root probes unless you explicitly request `--diagnose`. It never changes the selected boot mode automatically.

## Reproduce

Use the [Linux workspace](linux.md) after building the [storage kernel](storage.md#reproduce). Refresh the repository sources in the container first. The following PowerShell commands use the existing UniXNU profile for iPad7,1. They download about 5.2 GB of OS data on a cache miss. The commands below use Linux and Python 3.11+ to stage the 5.2 GB compressed member in RAM. Allow about 6 GiB of extra memory plus space for the 6.08 GB expanded disk in the container. The compressed file is released when expansion finishes. Repeat runs verify and reuse the expanded disk.

```powershell
$name = "stallion-xnu-linux"
$inputs = "/work/out/ipsw/21H461"
$kernelDir = "/work/out/stallion/ipados-17.7.11-21H461/stallion_storage/kernel"
$kernel = "$kernelDir/kernel.macho"
docker exec $name apt-get update -qq
if ($LASTEXITCODE) { throw "Package index failed" }
docker exec $name apt-get install -y --no-install-recommends qemu-system-arm
if ($LASTEXITCODE) { throw "QEMU installation failed" }
docker exec $name python3 upstream/unixnu ipsw fetch SystemVolume -D /work/port/unixnu --out /work/out
if ($LASTEXITCODE) { throw "Restore member fetch failed" }
$profile = "upstream/profiles/os/ipados-17.7.11-21H461/profile.toml"
docker exec -e PYTHONPATH=/work/upstream/scripts $name python3 port/tools/system_root.py $inputs --ram-source $profile
if ($LASTEXITCODE) { throw "System image verification failed" }

# Build system-init and put it next to the storage kernel.
docker exec $name bash port/unixnu/linux/guest-init.sh apfs
if ($LASTEXITCODE) { throw "PID 1 build failed" }
docker exec $name cp /work/port/build/guest-init/system-init "$kernelDir/system-init"
if ($LASTEXITCODE) { throw "PID 1 copy failed" }
docker exec $name python3 port/tools/xnu_virt.py --kernel $kernel --system-data $inputs
if ($LASTEXITCODE) { throw "System data check failed" }
$report = docker exec $name cat /work/port/build/xnu-virt/system-data-checkpoint.json | ConvertFrom-Json
$report.root_device
$report.system_version
```

The development kernel checks `rd=md0`, the VirtIO bus address and the exact 11,870,275-sector capacity for `stallion-data=2`. The local test process reads `/dev/stallion/System/Library/CoreServices/SystemVersion.plist`. The host decodes the EL0 buffer and checks version 17.7.11, build 21H461, EOF and close. The observed file was 574 bytes. The runner also checks the APFS UUID, block count, mount flags and the original image checksum. The wrong-board run stops before mounting.

## Probe a separately installed system disk

`--installed-root IMAGE` accepts a local raw disk with a previously installed 21H461 System volume. It keeps the restore probes and their exact disk hash unchanged. Put the pinned `044-76040-038.dmg.root_hash` next to the image. Keep both local. The guest gets the original SystemVolume payload and the two original trust modules. This probe supplies no RAM root and stops before PID 1.

```powershell
# With an installed image already present in the Linux container
docker exec $name python3 port/tools/xnu_virt.py --kernel $kernel --installed-root "$inputs/Installed.raw"
```

The [metadata reader](../tools/apfs_snapshot.py) supports a single raw APFS container or one APFS partition on 512-byte GPT media, with 4 KiB APFS blocks. It requires a clean checkpoint, a contiguous descriptor area, a single System-role volume and single-leaf physical object-map and snapshot metadata trees. It checks the metadata checksums, volume UUID and snapshot superblock. If several snapshots have the sealed flag and an integrity metadata object, select one by its exact name with `--snapshot NAME`. Unsupported layouts and missing snapshots stop before QEMU even with `--diagnose`.

The runner matches the volume UUID, forwards the existing snapshot name in `/chosen/root-snapshot-name` and checks the guest's boot transaction ID. The recorded disk digest identifies the input. Only XNU can authenticate the root. The probe requires a successful root authentication return and the pre-userspace checkpoint. It does not provide personalized signing material or establish that an image from another device can start in QEMU. See Apple's [signed system volume security](https://support.apple.com/guide/security/signed-system-volume-security-secd698747c9/web) and [APFS snapshot metadata](https://developer.apple.com/support/downloads/Apple-File-System-Reference.pdf).

The available 21H461 restore disk was rejected with zero snapshots. The positive selection case has been tested only with synthetic metadata. An authenticated boot has not been demonstrated.

## Trace the direct root failure

These optional diagnostic runs intentionally let XNU attempt authentication and reach its panic. Run them after preparing the image above. They use only the original trust modules.

```powershell
# Each probe currently exits nonzero. Inspect its report before interpreting the exit code.
foreach ($mode in "system-media","system-root","system-uuid") {
    docker exec $name python3 port/tools/xnu_virt.py --kernel $kernel "--$mode" $inputs --diagnose
    $rc = $LASTEXITCODE
    $report = docker exec $name cat "/work/port/build/xnu-virt/$mode-diagnose.json" | ConvertFrom-Json
    $report.system_volume
    $report.prelink
    $report.root_auth
    $report.rootauth_errno
    if ($rc -ne 1 -or !$report.prelink.apfs_root_mount -or !$report.root_auth.authentication_rejected -or
        $report.rootauth_errno -ne 80) {
        throw "Unexpected result for $mode"
    }
}
```

For a lower RAM requirement, include `OS` before `SystemVolume` in the fetch command and omit `--ram-source $profile`. Allow 12 GiB of additional disk space for that workflow.

The [input checker](../tools/system_root.py) uses the OS and SystemVolume SHA-384 digests shared by the Erase and Update j120ap identities in the 21H461 BuildManifest. It expands the original UDIF with UniXNU's reader. On every run it checks the entire raw disk against a separate SHA-256 pin before using any build-specific offset. All modes attach the disk read-only. The direct probes supply no RAM disk or test program. The data mode adds the same VM-only trust entry for its pinned local executable as the [mockfs tests](prelink.md). Neither the restore members nor their expanded contents belong in Git.

## How this compares with UniXNU

UniXNU reports several distinct milestones. A passing upstream test can mean that the expected rejection occurred.

| Reference | What the evidence establishes |
| --- | --- |
| [Pixel 9 Pro XL (Komodo)](https://unixnu.com/devices/komodo) | Firmware and kernel entry probes ran on hardware. The device record still lists root integration as pending. |
| [Original 21H461 QEMU test](https://github.com/UniXNU/UniXNU/blob/8d507acef18c003e276199af3a72edecf27fa881/scripts/check-original-apfs-root-checkpoints.py) | The unsealed restore volume mounts after 167 reads. The test expects the kernel to reject that root before userspace. This matches Stallion. |
| [UniXNU VerifiedRoot](https://unixnu.com/drivers/verified-root) | A separate trust model checks a policy signed by the owner. A successful owner-policy check leaves Apple authentication of the original restore disk unproven. |
| [Xiaomi Pad 6S Pro (Sheng)](https://unixnu.com/devices/sheng#storage) | The device record lists its own storage and root integration. This evidence applies to Sheng. |

Stallion's [storage profile](../unixnu/configs/stallion_storage_defconfig) uses VirtIO on QEMU. The direct probes measure XNU's root authentication result. The RAM-root test establishes read access to the restore volume only.

## Findings

All three traces show a GPT partition at `disk0s1`, the selected APFS checkpoint at transaction 418 and a completed mount of `DawnUpdate21H461.J120J121J207J208OS`. The disk has 11,870,275 sectors. The guest recorded 167 VirtIO reads and zero read failures in each run.

| Probe | Device tree | APFS lookup result |
| --- | --- | --- |
| `--system-media` | `rd=disk1s1`, no SystemVolume property | Missing blob, snapshot lookup reported error 81 |
| `--system-root` | `rd=disk1s1` with original 208-byte payload from the pinned 229-byte IM4P in `/chosen/system-volume-auth-blob` | Missing-blob diagnostic disappeared, snapshot lookup reported error 2 |
| `--system-uuid` | The same payload with an IOMedia UUID selector in `/chosen/root-matching` and no `rd=` argument | Same volume and error 2 |

The UUID probe reads the UUID from the verified APFS superblock. The runner checks the IOKit wait message, the selected BSD device, the mounted volume UUID and the transaction. In a separate negative trial, an absent UUID left XNU waiting for media. It did not select the disk by name.

The volume superblock at byte offset `0x3e1c400` matches the mounted UUID and transaction. Its snapshot count is zero and its sealed-volume flag is clear. See Apple's [APFS volume structure](https://developer.apple.com/support/downloads/Apple-File-System-Reference.pdf) and the [apfsprogs field definitions](https://github.com/linux-apfs/apfsprogs/blob/b9c4cb404f88ffab6c4f260bbab29a8fb4784907/include/apfs/raw.h).

In every probe `vfs_mountroot` returned 0. After `IOSecureBSDRoot` the debugger observed `VNOP_IOCTL` on the root vnode with command `FSIOC_KERNEL_ROOTAUTH` (`0x80046833`). The return on the same stack was `EAUTH` (80). The report records this result in `rootauth_errno` separately from the earlier snapshot lookup. XNU reported `rootvp not authenticated after mounting`. The restore member contains an IM4P payload. It supplies no personalized IM4M. The host checks identify the original files. Only the guest determines whether the boot root authenticates. Testing a successful boot requires a matching installed system snapshot and authentication material accepted by the guest. The traces do not establish that any one missing input alone would resolve the failure.
