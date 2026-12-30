# Original 21H461 APFS root on QEMU

The original restore image mounts as `disk1s1` on the Stallion storage kernel. XNU then rejects root authentication before PID 1. This is a diagnostic for the [storage profile](storage.md). The separate `--apfs-file` test still runs PID 1 on mockfs.

## Reproduce

Use the [Linux workspace](linux.md) after building the [storage kernel](storage.md#reproduce). Refresh the repository sources in the container first. The following PowerShell commands use the existing UniXNU profile for iPad7,1. They download about 5.2 GB of OS data on a cache miss. The commands below use Linux and Python 3.11+ to stage the 5.2 GB compressed member in RAM. Allow about 6 GiB of extra memory plus space for the 6.08 GB expanded disk in the container. The compressed file is released when expansion finishes. Repeat runs verify and reuse the expanded disk.

```powershell
$name = "stallion-xnu-linux"
$inputs = "/work/out/ipsw/21H461"
$kernel = "/work/out/stallion/ipados-17.7.11-21H461/stallion_storage/kernel/kernel.macho"
docker exec $name apt-get update -qq
if ($LASTEXITCODE) { throw "Package index failed" }
docker exec $name apt-get install -y --no-install-recommends qemu-system-arm
if ($LASTEXITCODE) { throw "QEMU installation failed" }
docker exec $name python3 upstream/unixnu ipsw fetch SystemVolume -D /work/port/unixnu --out /work/out
if ($LASTEXITCODE) { throw "Restore member fetch failed" }
$profile = "upstream/profiles/os/ipados-17.7.11-21H461/profile.toml"
docker exec -e PYTHONPATH=/work/upstream/scripts $name python3 port/tools/system_root.py $inputs --ram-source $profile
if ($LASTEXITCODE) { throw "System image verification failed" }

# Each probe currently exits nonzero. Inspect its report before interpreting the exit code.
foreach ($mode in "system-media","system-root","system-uuid") {
    docker exec $name python3 port/tools/xnu_virt.py --kernel $kernel "--$mode" $inputs
    $rc = $LASTEXITCODE
    $report = docker exec $name cat "/work/port/build/xnu-virt/$mode-checkpoint.json" | ConvertFrom-Json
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

The [input checker](../tools/system_root.py) uses the OS and SystemVolume SHA-384 digests shared by the Erase and Update j120ap identities in the 21H461 BuildManifest. It expands the original UDIF with UniXNU's reader. On every run it checks the entire raw disk against a separate SHA-256 pin before using any build-specific offset. The runner attaches that disk read-only, keeps both original trust modules and supplies no RAM disk or test program. Neither the restore members nor their expanded contents belong in Git.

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
