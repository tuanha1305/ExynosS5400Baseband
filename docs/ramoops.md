# Ramoops on Stallion and QEMU

**Decision — keep the phone reservation untouched.** The [Linux ramoops driver](https://docs.kernel.org/admin-guide/ramoops.html) stores records in a reserved RAM region. Recovery depends on that RAM surviving a reset and remaining intact until the next kernel imports it. An Android mount cannot demonstrate either condition.

## Firmware and read-only Android checks

The [factory inspection](unixnu.md#inspect-android-17-boot-partitions) checks all four merged MP device trees. The pinned Android 17 build has one 4 MiB reservation. The [layout checker](../tools/ramoops.py) requires 2 MiB for console records and 2 MiB for userspace messages. This consumes the entire reservation. There is no dedicated dmesg crash record or spare diagnostic space. These sizes describe the reserved regions, including metadata.

On an already authorized USB connection, `python tools/phone_review.py --usb` checks the platform driver and DT link, property names, pstore mount type, directory read access and read access to three standard record paths. It uses permission tests without opening the records. A false result can mean the file is absent or inaccessible. A true result would still leave its contents and origin unknown. Keep this report local.

## Android previous-boot reports

Android 17's [BootReceiver](https://android.googlesource.com/platform/frameworks/base/+/94b4c163b7dfe5ce3607f7bb8456f9573f7de57d/services/core/java/com/android/server/BootReceiver.java#315) adds `SYSTEM_BOOT` separately from `SYSTEM_LAST_KMSG`. It tries the legacy last-kmsg file and two pstore console paths for the latter. The user-build limit is the last 64 KiB of the source, so an early marker can be lost. The [DropBox service](https://android.googlesource.com/platform/frameworks/base/+/94b4c163b7dfe5ce3607f7bb8456f9573f7de57d/services/core/java/com/android/server/DropBoxManagerService.java#805) can also retain a placeholder after dropping the contents.

The USB check queries only those two tag indexes using file metadata mode. It strips paths and dates on Android and saves counts only. An explicit empty result, denied query, unavailable entry and unrecognized response have different meanings. Even a retained entry could be from an earlier boot. This probe never requests a full report or prints a DropBox entry.

Android's [dumpstate](https://android.googlesource.com/platform/frameworks/native/+/ae266dcb706d083868578cfedce381ef44488a07/cmds/dumpstate/dumpstate.cpp#1038) has a separate `LAST KMSG` path that checks the pstore console files and falls back to `/proc/last_kmsg`. Its [LAST LOGCAT section](https://android.googlesource.com/platform/frameworks/native/+/ae266dcb706d083868578cfedce381ef44488a07/cmds/dumpstate/dumpstate.cpp#1098) uses Android's previous log buffers. The QEMU test's raw pmsg marker does not establish Android logcat compatibility. This AOSP code describes a possible collection path. Availability on this Pixel build remains unverified.

### Inspect an existing local ZIP

[Android bugreports](https://developer.android.com/studio/debug/bug-report) can contain sensitive logs. Only analyze an authorized local file. Keep it under the ignored `build/` directory. The following command runs entirely on the host.

```sh
python tools/boot_logs.py --archive build/bugreport-local.zip
```

The [scanner](../tools/boot_logs.py) follows the ZIP's unique `main_entry.txt`, requires a matching Stallion Android 17 user-build fingerprint, and streams the main report without extracting it. The main entry is limited to 256 MiB. Identity, header and target section lines remain limited to 1 MiB. The scanner discards longer unrelated lines in bounded chunks and counts their bytes against the total limit.

The output contains section classifications and verification flags only. A `source_missing` error refers to the file dumpstate tried to open. It cannot distinguish missing pstore data from a failed lookup of another candidate. An `access_denied` error identifies a permission failure. A `nonzero_exit` means the previous-logcat command failed. An unfamiliar format can produce `unrecognized` or `absent`. A `records` result means the text resembles kernel or logcat records. It cannot identify the originating kernel or prove a particular boot reached a checkpoint.

## QEMU experiment

The guest runs the original ARM64 Google kernel extracted from the pinned `boot.img`. A temporary initramfs contains [a local test PID 1](../tests/ramoops_init.c). The [runner](../tools/ramoops_vm.py) uses QEMU virt with GICv3, 512 MiB of RAM, no disk and no network. It builds a virtual DTB with the same reservation sizes at a synthetic VM address. No Pixel addresses or device trees are supplied to QEMU.

PID 1 checks the VM compatible string and a fresh token before testing pstore. It writes distinct markers through the guest kernel's kmsg and pmsg interfaces. QMP issues a single virtual system reset in each two-boot case. The second PID 1 reads the previous records from the guest pstore mount. The host checks kernel starts, backend registrations, QMP responses, reset counts and the ordered serial markers.

| Case | Required result |
| --- | --- |
| Warm reset | Both fresh markers appear in their respective files on the second boot. |
| Cold launch | A new VM using the same token and initramfs starts with both files absent. |
| Absent reservation | The guest finds no pmsg backend and the host sees no ramoops registration. |
| Console only | The second boot reports `VM FAIL missing pmsg`. This is the required rejection for this control. |

The kernel printed `Invalid compression size for deflate: 0` in the ramoops runs. This is consistent with the lack of dmesg record space. See the [Linux 6.1 ramoops buffer allocation](https://github.com/torvalds/linux/blob/v6.1/fs/pstore/ram.c#L765) and [pstore compression setup](https://github.com/torvalds/linux/blob/v6.1/fs/pstore/platform.c#L288). The console and pmsg assertions passed independently. No panic dump was tested.

## Reproduction

Use the verified local archive, Python 3.10+ and Python lz4 for extraction. The extractor checks the entire archive, boot partition and uncompressed kernel digests. Run the second command in the Linux build environment with QEMU 8.2, Clang and LLD 20 and fdtput. Only the ignored `build/ramoops/gki.Image` needs to move between hosts.

```sh
python3 tools/ramoops_vm.py --extract .work/stallion-cp3a.261005.005-factory-d1d25502.zip
python3 tools/ramoops_vm.py --test
```

The test writes `build/ramoops/vm.json` and four serial transcripts with recorded SHA-256 digests. Keep all binaries and logs outside Git. The result applies to a Linux guest on virtual hardware. It leaves physical reset retention, Android access after reset, bootloader handling and the ability of EFI or XNU to produce compatible records unverified. The current firmware and XNU do not write to the phone reservation.
