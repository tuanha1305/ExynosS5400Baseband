# UniXNU board integration

This component provides offline preparation, a read-only diagnostic path and a board-managed cold-start entry. The [komodo status record](https://unixnu.com/devices/komodo) tracks native Tensor platform bring-up. The [kernel integration](kernel.md) links the diagnostic archive into a native ARM64 XNU executable. The [prelinked QEMU guest](prelink.md) reaches BSD root discovery. Phone boot image assembly and execution remain unverified. The [Pixel 10a board adapter](stallion.md) supplies the modem-related ADT subset and an [early boot diagnostic](handoff.md) exercises the ARM64 handoff on QEMU. It still needs a bootable platform tree and kernel services.

## Generate an Apple device tree

The [reference generator](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/scripts/make-komodo-adt.py) supplies a raw komodo tree. Generate a fresh output before packaging, signing or passing it to a bootloader. The tool refuses to overwrite an existing file.

```sh
python ../UniXNU-komodo/scripts/make-komodo-adt.py --output build/komodo.adt --owned-memory-size 0x100000000 --ipad-identity
python tools/adt.py --board komodo build/komodo.adt build/komodo-s5400.adt
python tools/build.py test --adt build/komodo-s5400.adt
```

For stallion host tests, run `python tools/stallion.py build/stallion-diag.adt`. For integration, use a native stallion ADT with root compatibility strings `google,stallion` and `google,zumapro`. The generator rejects a komodo tree for this target. Neither the generated properties nor a matching model name prove which Android overlay the physical phone selected.

The default disabled node at `/arm-io/s5400` describes the diagnostic interface. Its `reg` entries are ELBI and DBI offsets relative to the 256 MiB bus at 0x10000000. The CFG0 window is outside that bus and uses a separate physical address and length. The tool leaves existing children, RAM ownership, interrupts and power policy unchanged. It adds no DMA reservations. Validate the final DarwinBoot memory placement independently before considering any active boot.

## Call from the PCIe host

The [XNU adapter](../include/S5400Xnu.h) expects a live board driver. Call `s5400_xnu_inspect_pages` only after the host has verified the overlay identity, acquired the powered channel, established a stable route and guaranteed fault-free Device memory reads. Supply the virtual mappings and their actual physical addresses and lengths. Each needs at least 4096 accessible bytes.

| Page | AP physical address | Read purpose |
| --- | --- | --- |
| ELBI | 0x12100000 | Confirm L0 before downstream reads |
| DBI | 0x12400000 | Root bus and PCIe link capabilities |
| iATU region 0 | 0x12700000 | Confirm the outbound CFG0 translation |
| CFG0 | 0x40ffe000 | Read vendor, device and class |

The function checks `s5400-probe=1`, matches the ADT using SecureDT, validates all four pages and passes the resulting read-only host to the existing PCIe inspector. It cannot catch a bus exception. Use a fault-reporting callback if the board cannot guarantee safe reads. The host retains ownership throughout. A successful report identifies a Samsung candidate. No power, training, firmware loading or DMA is requested.

## Board-managed cold start

The default ADT keeps active startup disabled. A board worker may explicitly call `s5400_xnu_pixel_start` with a zeroed session and a verified [Pixel operations table](../include/S5400Pixel.h). This entry checks the production profile, ADT identity, controller ranges, PCIe aperture, SysMMU block and all six DMA windows before invoking any board callback. The node must have status `okay`. The diagnostic boot argument cannot trigger cold start.

The board must separately own and reserve those resources, confirm the endpoint ID and reset policy, and supply the services in the [cold boot contract](boot.md#pixel-adapter). A generated tree describes addresses only. Do not rely on it to allocate RAM or establish ownership. After success stop all clients and call `s5400_pixel_stop`. Retry stop after a cleanup failure.

Exercise the entry on the host with synthetic hardware and the generated komodo tree. Use a new output path. The following commands never start a physical modem.

```sh
python tools/adt.py --board komodo --board-managed build/komodo.adt build/komodo-managed.adt
python tools/build.py test --adt build/komodo-managed.adt
python tools/xnu_reader.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --board komodo --expect-managed build/komodo-managed.adt
```

See the [Tensor G4 backend](tensor.md) for native mappings, GPIO, PMU, coherency and interrupt integration. Regenerate older managed trees to include the required GPIO, PHY, PMU, SYSREG and SPI properties. No live board worker is installed in UniXNU-komodo. The board must still provide clocks, privileged PMU updates, analog tuning, BAR allocation, GIC registration, SysMMU services and signed image handling.

## Verify the integration offline

Use unmodified Apple [device_tree.c](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/gen/device_tree.c) and [device_tree.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/pexpert/device_tree.h) from xnu-10063.141.1. The host runner checks both SHA-256 digests and supplies temporary host definitions for kernel dependencies. Use trusted, locally generated trees only. The test uses Apple's lookup code with simulated PCIe registers.

```sh
python tools/xnu_reader.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --board komodo build/komodo-s5400.adt
python tools/build.py arm64 --link-test
python tools/build.py arm64e --link-test
```

The optional link tests use clang++, Darwin LLD and the iOS 17 deployment target used by the komodo link stub builder. The check dylib links a C++ caller and stand-ins for six kernel symbols. Only the production archive belongs in a board build. Confirm the kernel exports PE_parse_boot_argn, kprintf, SecureDTLookupEntry and SecureDTGetProperty. The optional native mapper also imports ml_io_map_unmappable and ml_io_unmap. Verify the target ABI. The link test does not establish kernel compatibility.

## Factory archive

The checker selects a Pixel 10a build and its expected radio version from the whole-file SHA-256 published in [Google's factory image listing](https://developers.google.com/android/images#stallion). Supported builds are Android 16 CP1A.260505.005 and Android 17 CP3A.261005.005. Keep the original ZIP outside version control.

```sh
python tools/firmware.py /path/to/stallion-factory.zip
```

The tool verifies the whole ZIP against Google's SHA-256 before opening the directory and hashing the radio image. For a full comparison supply [libfdt](boards.md#reproduce). Add `--device` to read six properties from the selected Android phone. Set ANDROID_SERIAL if multiple devices are connected. Without `--device` this runs offline.

```sh
python tools/firmware.py /path/to/stallion-factory.zip --libfdt libfdt.so.1 --device
```

The extended check matches the board and baseband requirements in android-info.txt. It uses the [Android DT table](https://source.android.com/docs/core/architecture/dto/partitions) and [vendor boot v4 layout](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions) in vendor_kernel_boot.img. Each concatenated base tree receives the MP overlay. Every field collected by tools/inventory.py must agree with boards/mp.json. The phone's reported overlay index must point at that exact ID and revision.

### Observed CP3A.261005.005 results

The Android 17 ZIP (4,475,372,209 bytes) matched SHA-256 `d1d2550268de9fd4bfdd4ff0910cc4471fec6ba361506278c25f34f312106675`. The attached Stallion MP1.0 reported the same build, radio `g5400i-260604-260807-B-16035863` and DTBO index 8. A separate read of `ro.bootloader` matched the archive requirement `stallion-17.0-15819938`.

All four packaged base trees with overlay ID `0x61306`, revision `0x10000`, matched the board profile. The overlay digest differs from Android 16. A separate check found the Stallion panel and touch geometry on every merged tree. Each tree describes one 2 GiB bank and has no `simple-framebuffer` node. The [runtime memory checks](uefi.md#check-stallion-ram) remain necessary.

### Inspect Android 17 boot partitions

Install Python lz4 for this optional step. With the local CP3A.261005.005 factory ZIP and libfdt, run the following.

```sh
python3 tools/firmware.py /path/to/stallion-cp3a.261005.005-factory-d1d25502.zip --libfdt libfdt.so.1 --boot-layout
```

The [layout reader](../tools/boot_layout.py) checks the pinned factory digest before opening nested images through the firmware checker. It reports SHA-256 and lengths, parses the [v4 boot header](https://source.android.com/docs/core/architecture/bootloader/boot-image-header), checks the [AVB footer](https://android.googlesource.com/platform/external/avb/+/refs/heads/main/libavb/avb_footer.h) and vbmeta extents, and decodes legacy LZ4. It also checks the bootloader requirement, overlay index and panel geometry on all four trees. Structural checks leave signature verification explicitly false.

| Partition | CP3A.261005.005 observation |
| --- | --- |
| boot | 64 MiB, 4096-byte pages, 1584-byte header, 16637222-byte kernel, empty ramdisk |
| init_boot | 8 MiB, no kernel, 2690142-byte compressed ramdisk |
| vendor_boot | 64 MiB, 2048-byte pages, two fragments, no DTB |
| vendor_kernel_boot | 64 MiB, one fragment, 1547478 bytes of concatenated DTBs |
| dtbo | 16 MiB, overlay table length 1153841 bytes |

The decompressed ARM64 kernel starts with a PE header and declares a zero text offset and 36306944 bytes of memory. Its Linux Image flags are 10. The boot header declares zero signature bytes, yet the stock boot image includes a separate 16384-byte region beginning with AVB metadata after the kernel and before the outer vbmeta. Never infer that a custom unsigned image will be accepted from that header field.

### Observed CP1A.260505.005 results

The original Google ZIP passed. The Pixel 10a reported MP1.0, matching build and radio version `g5400i-251201-260127-B-14784805`, and DTBO index 8. All four base trees matched. The phone did not report a base DTB index. This compares the packaged descriptions with the driver profile and does not read the live kernel tree.

| Object | Bytes | SHA-256 |
| --- | ---: | --- |
| Factory ZIP | 4237951126 | `bbf7096a916e34a53e226a90f10a37d84936e89ae7dd1d023a41b262f619a97f` |
| Outer radio image | 191426700 | `a9d1296f3079798ef91d2173b99e4d9bfe469a2cc596328b13e057107b407503` |
| Inner modem.img | 191426560 | `4f054206715985f9db03df547193bc2a44115f3c699a99a27bc5b69697e1b248` |

The two images have distinct digests. Neither is passed to the BL1 or loader callbacks. The checker writes no images and performs no signature validation. The boot API still needs board-specific authentication, compatibility and rollback checks.
