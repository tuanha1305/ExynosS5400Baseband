# Ramoops on Stallion and QEMU

**Decision — keep the phone reservation untouched.** The [Linux ramoops driver](https://docs.kernel.org/admin-guide/ramoops.html) stores records in a reserved RAM region. Recovery depends on that RAM surviving a reset and remaining intact until the next kernel imports it. An Android mount cannot demonstrate either condition.

## CP4A pre-Linux output

The [Redmi Note 11 port](https://tuanha1305.github.io/project/2026/11/02/chay-ios-16-tren-redmi-note-11.html)
has several distinct logging paths. Its [shim](https://github.com/tuanha1305/ios-topaz/blob/spes/shim/console.c)
uses a device-specific display. The [XNU console patch](https://github.com/tuanha1305/ios-topaz/blob/spes/xnu/patches/0047-sweet-persistent-console-log.patch)
appends console bytes to a 4 MiB RAM ring. The worker needs a writable UFS partition.
The [reader](https://github.com/tuanha1305/ios-topaz/blob/spes/tools/sweet-log.py)
expects a 4 KiB header block followed by 1024 data blocks at the end of userdata.
The [panic hook](https://github.com/tuanha1305/ios-topaz/blob/spes/xnu/patches/0958-sweetlog-flush-on-panic.patch)
can attempt a final write only after the target has been set up.
An entry failure before XNU starts cannot reach these hooks. No corresponding
space has been set aside on Stallion. Writing there could corrupt Android.
This project does not use that partition or the Redmi recovery procedure.

The new test runs the ARM64 entry code in a disposable QEMU virt guest.
Use the private capture reviewed by `cp4a_runtime` and the matching factory
`gki.Image` in its parent directory. Run from the repository root on Linux.

```sh
python3 -m tools.cp4a_early --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

1. The fixture carries QEMU magic. A test-only assembly routine at the park point checks its VM load address, a register cookie, EL, translation and cache state, guard words and an empty header. Its destination is fixed by the VM fixture. No pointer from the phone tree selects the output area.
2. The routine publishes a single 41-byte line in the [Linux persistent RAM layout](https://github.com/torvalds/linux/blob/v6.1/fs/pstore/ram_core.c#L21-L36), writing the signature last. It records a random session token, EL, board and layout findings. The last field preserves the full board finding, including the pre-stack refusal. It does not stream a console.
3. Before reset the debugger checks registers and the host checks the entire reserved area and guards. Only after QMP reset does Linux run. The unmodified CP4A GKI receives a separate virt tree. PID 1 reads pstore without receiving the expected token.

All nine cases ran at both EL1 and EL2. The capture review, null x0 and wrong-board paths recovered six fresh records. The review stopped with layout errors as expected for VM addresses. Missing cookie, damaged guard, occupied header and a previous valid record refused writes. The collector saw the old token in both stale cases and the verifier rejected it. Removing the backend or clearing the header lost the record. The report is `build/cp4a/early/result.json`. None of these tests boot XNU or establish physical retention.

For an existing Android session the optional runtime mode of `tools.cp4a_console`
takes `--usb --baseline <stock-observation.json> --runtime <reviewed-folder> --init-boot <local-image>`.
Keep the matching review JSON beside the image. This mode compares two reads of
the same pstore file with the copy order, component sizes, padding, protected
ranges and initrd bounds. It checks the local image and tree digests. It cannot
prove a fresh boot, identify the loaded bytes or authorize any memory use.
The separate `--handoff` mode still requires the exact original stock transcript.

For wireless debugging over Tailscale, replace `--usb` with
`--wireless <IPv4>:<connect-port>` after connecting ADB. Use the endpoint
shown by `adb devices -l`. The pairing port is a separate service. The reader
requires a single online Stallion at the exact endpoint and pins its transport
ID for all device reads. A disconnect or transport change fails the check.
The reader cannot pair devices, initiate connections or switch to another
transport. Keep endpoints, pairing codes and raw logs out of the repository.

## CP4A pre-Linux pmsg

```sh
python3 -m tools.cp4a_early --pmsg --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

This separate QEMU build targets the second half of the virtual reservation.
The host fills the first 2 MiB with a nonzero pattern and compares the entire
reservation and both guards at the entry stop. The fixture refuses an occupied
pmsg header even if the console would be available. No phone address is used.

The ARM64 writer publishes one 60-byte payload inside a Linux persistent RAM
record. It follows the [packed Android log headers](https://android.googlesource.com/platform/system/logging/+/refs/heads/main/liblog/include/private/android_logger.h)
and [liblog writer](https://android.googlesource.com/platform/system/logging/+/refs/heads/main/liblog/pmsg_writer.cpp#125).
The VM record uses log ID MAIN, priority INFO, tag `UXNU-VME`, a fresh session
marker and zero synthetic identity and time fields. The guest test reader
requires exactly this packet in `pmsg-ramoops-0`. It cannot read the console
as a fallback. It has no token from the host.

The CP4A GKI imported eight fresh records across 22 EL1/EL2 cases. In the
additional console replacement case the host replaced the entire console
region with a synthetic record after checking the writer and before reset.
The marker survived at both levels. A one-byte length error with an intact
marker triggered explicit rejection at each level. The remaining controls
match the console matrix above. This models loss of the first half only.
A bootloader that clears both halves would lose both channels.

An independent host check used the isolated AOSP
[`PmsgRead` function](https://android.googlesource.com/platform/system/logging/+/refs/heads/main/liblog/pmsg_reader.cpp#36)
from source blob `72da5a8734cec1b7621a80a5578bb20390c5d45f`, with a Linux
file descriptor, minimal type definitions and the MAIN log selected. Six
synthetic packets decoded exactly. Six bad magic and six truncated packets
returned errors. The full Android log service and logcat were outside this test.
No physical pmsg write, reset persistence or Android access after reset has
been verified. Do not write to the phone's pstore regions.

## Reading an existing Android pmsg trial

The [readback tool](../tools/cp4a_pmsg.py) consumes an existing private trial
receipt after a separately authorized normal Android reboot. It cannot write
a marker or reboot the phone. It uses the previously granted privileged shell
for the boot identifier, mount, driver parameters and pstore file checks.
Keep the receipt and results outside Git. Use the existing session and avoid
another restart before collecting the evidence.

```sh
python3 -m tools.cp4a_pmsg --wireless <IPv4>:<connect-port> --trial <private-receipt.json>
```

With a cable, substitute `--usb` for the wireless option and endpoint. The
reader checks build, device, slot, changed boot identifier and transport.
It repeats both the pmsg and console observations. The binary filter runs
on Android and returns counts only. It checks the complete 60-byte frame.

| Status | Interpretation |
| --- | --- |
| `exact` | One complete matching Android record was readable after a boot change. |
| `different` | A readable pmsg file contained no exact match. |
| `absent` | The expected pstore mount and backend were present, but the pmsg file was missing. |
| Reader error | No conclusion. Check transport, boot completion, authorization and tool availability. |

Missing data cannot distinguish reset loss from later consumption or replacement.
Even a positive result covers only an Android writer and the observed reboot path.
It cannot establish early firmware ownership, XNU entry or retention after a hang.

## CP4A Android log history

Android's [BootReceiver](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/BootReceiver.java#250)
adds a kernel version header and can import several possible sources under
`SYSTEM_LAST_KMSG`. That header is independent of a timestamped Linux startup
line inside the saved console. A stored entry can consist of bootloader messages.

```sh
python3 -m tools.cp4a_history --usb --runtime <reviewed-folder> --init-boot <local-image>
```

Use `--wireless <IPv4>:<connect-port>` in place of `--usb` for an existing
wireless transport. The tool checks the current Android session, reads the
DropBox index before and after two filtered reads, and rejects ambiguous,
incomplete or changed histories. The on-device filter returns fixed event
names only. The report contains aggregate counts. No bugreport, raw DropBox
entries, timestamps, identifiers, addresses or free-form log text are saved.
Keep the summary private. A size classification cannot identify the image
contents, previous slot, boot reason or source of a console. Counting entries
does not establish the number of distinct resets. No matching banner means
only that the filter found none in the retained data.

## CP4A entry output

After the [December offline review](../FIRST_BOOT.md#december-cp4a261205008b4-review), keep the uncompressed GKI from the matching factory `boot.img` private. The VM runner checks its digest, the previously reviewed trees and the diagnostic image. Run on Linux with the review toolchain and QEMU.

```sh
python3 -m tools.cp4a_output --kernel build/private/cp4a/gki.Image --edk2 .work/mu-core --observation build/private/cp4a/observation.json
```

1. The debugger supplies the starting registers. A VM build of the ARM64 diagnostic inspects the selected MP tree as data. It replaces a fixed-size placeholder in a separate QEMU virt tree. The marker includes a fresh token, exception level, board findings, layout byte and guest timer sample. The harness checks the registers and the unchanged GKI, initramfs and MP tree before the Linux handoff.
2. Guest PID 1 checks the virt compatible string and reads the marker from the live device tree. It writes a single `UXNU-VM1` line to the guest kernel log. QMP resets the VM after the guest reports the node.
3. A reset stub enters the GKI directly with a fresh collector tree containing no marker. PID 1 looks for the previous line in `console-ramoops-0`. The host checks the order of the two Linux starts, backend registrations and messages. It compares the recovered value with the first entry and separately checks the parked diagnostic on the same MP bytes.

Each EL runs five cases. Reference, secure page table overlap and wrong board must return their own findings after reset. The no-backend case must emit the marker and recover no record. The direct GKI control must reject the placeholder before reset. The ten cases run 18 Linux boots. Inspect the ignored `build/cp4a/output/result.json` and per-case logs locally. These tests use a virtual RAM reservation and a guest-only initramfs. They do not run Pixel firmware, Mu firmware, Android userspace or XNU.

### Read an existing CP4A console

Use an already authorized USB connection to a fully booted Android system. The private baseline needs the original console SHA-256 in `source_sha256`. Omit `--baseline` if there is no prior capture.

```sh
python -m tools.cp4a_console --usb --baseline build/private/cp4a/observation.json
```

The reader checks the USB transport, build and slot around a root node listing and a bounded read of `/sys/fs/pstore/console-ramoops-0`. It emits only summary flags. Identical bytes mean the capture offers no new evidence. Changed bytes, a matching stock length or a bootloader notice about missing logs cannot identify a new kernel execution. A dummy buffer notice leaves persistence unproven. VM markers never count as hardware evidence. The offline image has no guest logger and stops before Linux. Do not write to a phone reservation or use this test as authorization to boot.

## Firmware and read-only Android checks

The [factory inspection](unixnu.md#inspect-android-17-boot-partitions) checks all four merged MP device trees. The pinned Android 17 build has one 4 MiB reservation. The [layout checker](../tools/ramoops.py) requires 2 MiB for console records and 2 MiB for userspace messages. This consumes the entire reservation. There is no dedicated dmesg crash record or spare diagnostic space. These sizes describe the reserved regions, including metadata.

On an already authorized USB connection, `python tools/phone_review.py --usb` checks the platform driver and DT link, property names, pstore mount type, directory read access and read access to three standard record paths. It uses permission tests without opening the records. A false result can mean the file is absent or inaccessible. A true result would still leave its contents and origin unknown. Keep this report local.

## Tensor debug reservations and ABL logs

The [debug checks](../tools/debug_logs.py) run on each of the four merged Stallion trees in the pinned Android 17 factory archive. They check the memory exclusions independently from Android's ability to export a log.

| Factory DT evidence | Interpretation |
| --- | --- |
| `bldr_log_reserved` (1 MiB) and `dss_log_reserved` (56 KiB) | Both have `no-map`. Neither has a standard `memory-region` consumer in the merged trees. Firmware may still use them. |
| `debug_kinfo_reserved` (4 KiB) | Both `/debug-kinfo` and `/dss-debug-kinfo` reference this same reservation. Count it once. |
| `/dss` | Nine ordered references include the header and kernel events. Four targets are disabled. All nine remain excluded. |

Google's [Zumapro reservations](https://android.googlesource.com/kernel/devices/google/zumapro/+/915d1f0ccf770fc1d9af1ae5223331c13029d51b/dts/zumapro-rmem.dtsi#74) and [debug nodes](https://android.googlesource.com/kernel/devices/google/zumapro/+/915d1f0ccf770fc1d9af1ae5223331c13029d51b/dts/zumapro-debug.dtsi) provide a comparison. Its [Debug Snapshot driver](https://android.googlesource.com/kernel/google-modules/soc/gs/+/3045cdcfebf91dc1d3bb3170967d23169d3b65af/drivers/soc/google/debug/debug-snapshot.c#378) resolves phandles and clears parts of the header and nonpersistent items at initialization. These references explain why the reservation name alone cannot establish a recoverable channel. The factory DT checks do not establish which kernel implementation runs on a particular phone.

Google's [dump_ramdump helper](https://android.googlesource.com/device/google/gs-common/+/755a64eca6e84e1dbcf9bc5b79d4e5e20ec6d331/ramdump_and_coredump/dump_ramdump.cpp#42) reads `/mnt/vendor/ramdump/abl.log`. The [package rules](https://android.googlesource.com/device/google/gs-common/+/755a64eca6e84e1dbcf9bc5b79d4e5e20ec6d331/ramdump_and_coredump/ramdump_and_coredump.mk) list the helper in the debug package set and the [access rules](https://android.googlesource.com/device/google/gs-common/+/755a64eca6e84e1dbcf9bc5b79d4e5e20ec6d331/ramdump_and_coredump/sepolicy/dump_ramdump.te) condition the ramdump file permissions on userdebug or eng builds. The source does not establish a mapping from a particular Stallion reservation to this file.

The USB review checks three platform bindings, the presence of reservation property names, the vendor helper directory, the mount visible to the shell and a read permission test on the fixed ABL path. It never invokes the helper or opens the file. A negative check cannot distinguish absence from restricted visibility. Even a readable file cannot prove which boot produced it or whether it includes any EFI or XNU output. Never use these regions as scratch space.

## Android previous-boot reports

Android 17's [BootReceiver](https://android.googlesource.com/platform/frameworks/base/+/94b4c163b7dfe5ce3607f7bb8456f9573f7de57d/services/core/java/com/android/server/BootReceiver.java#315) adds `SYSTEM_BOOT` separately from `SYSTEM_LAST_KMSG`. It tries the legacy last-kmsg file and two pstore console paths for the latter. The user-build limit is the last 64 KiB of the source, so an early marker can be lost. The [DropBox service](https://android.googlesource.com/platform/frameworks/base/+/94b4c163b7dfe5ce3607f7bb8456f9573f7de57d/services/core/java/com/android/server/DropBoxManagerService.java#805) can also retain a placeholder after dropping the contents.

The USB check queries only those two tag indexes using file metadata mode. It strips paths and dates on Android and saves counts only. An explicit empty result, denied query, unavailable entry and unrecognized response have different meanings. Even a retained entry could be from an earlier boot. This probe never requests a full report or prints a DropBox entry.

Android's [dumpstate](https://android.googlesource.com/platform/frameworks/native/+/ae266dcb706d083868578cfedce381ef44488a07/cmds/dumpstate/dumpstate.cpp#1038) has a separate `LAST KMSG` path that checks the pstore console files and falls back to `/proc/last_kmsg`. Its [LAST LOGCAT section](https://android.googlesource.com/platform/frameworks/native/+/ae266dcb706d083868578cfedce381ef44488a07/cmds/dumpstate/dumpstate.cpp#1098) uses Android's previous log buffers. The QEMU test's raw pmsg marker does not establish Android logcat compatibility. This AOSP code describes a possible collection path. Availability on this Pixel build remains unverified.

### Inspect an existing local ZIP

[Android bugreports](https://developer.android.com/studio/debug/bug-report) can contain sensitive logs. Only analyze an authorized local file. Keep it under the ignored `build/` directory. The following command runs entirely on the host.

```sh
python tools/boot_logs.py --archive build/bugreport-local.zip
```

Add `--board` to check the unique `dumpstate_board.txt` for the helper's ABL header after verifying the main report. The optional scan limits the board report to 256 MiB and each line to 1 MiB. It omits header values and payloads from the result and skips binary attachments. `board_report_absent` means the ZIP lacks this member. `absent` means the member contains no matching header or error. `read_failed` covers any helper read failure. A header alone cannot verify recovery.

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
