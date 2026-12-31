# Stallion MP UEFI display

The [Mu DSC fragment](../boot/uefi/StallionDisplay.dsc.inc) supplies Pixel 10a SMBIOS identity and a candidate 1080 × 2424, 32-bit SimpleFb mode. It belongs in `[PcdsFixedAtBuild]` of a dedicated Stallion platform in place of the caimito SMBIOS and framebuffer sections. There is no phone firmware target or boot image here.

The [Komodo configuration](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/board.toml) selects caimito model 0. Its [DSC](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Platforms/Google/caimitoPkg/caimito.dsc) assumes a 16 GiB board and its [memory map](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Platforms/Google/caimitoPkg/Library/MemoryMapLib/MemoryMapLib.c) hardcodes a display reservation. The other caimito models with the same resolution as Stallion also inherit those assumptions. Do not select any of them for this device.

## Where the display address comes from

Komodo's [SimpleFb driver](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Drivers/SimpleFbDxe/SimpleFb.c) looks up a named display reservation and sets the pixel stride to the configured width. Model 0 specifies 1344 × 2992. The [legacy display build](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/scripts/build-gop-legacy-display.py) operates on a prelinked kernel candidate. Neither supplies a runtime scanout address for Stallion.

Google's [Caimito 6.1 Exynos driver](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_fb.c#551) looks up the display controller's first `memory-region` phandle during handover. This is a comparison with another board and kernel release. For the pinned Android 17 Stallion archive, the [offline inspection](unixnu.md#inspect-android-17-boot-partitions) now records the DECON property and counts simple framebuffers under `/chosen` separately for each merged DTB. None of the four trees supplied either description. A bootloader can modify the tree before entry.

The [USB check](../FIRST_BOOT.md#repeatable-android-observation) compares the boot panel family with the expected active DSI driver and panel node, checks the DECON, DSI and PHY bindings and records only whether DECON lists `memory-region`. The Android panel and its physical dimensions do not establish the pixel layout used by the bootloader. An unreadable live `/chosen` leaves runtime handover unknown.

The [shared DTB reader](../boot/uefi/boot_fdt.c) follows the [simple-framebuffer binding](https://github.com/torvalds/linux/blob/master/Documentation/devicetree/bindings/display/simple-framebuffer.yaml) when a `memory-region` reference is present. It requires one active, fixed, non-reusable reservation. The review also rejects a contradictory `reg`, a protected reservation, another overlapping reservation or a reservation-table conflict. This conservative check may reject a legitimate redundant description. The framebuffer remains excluded from firmware allocation even when the description passes.

### December CP4A display route

Run the [CP4A checker](../tools/cp4a_display.py) with Python LZ4, pyelftools and libfdt. The first command verifies the Google archive in memory. The second compares a previously reviewed private ABL record with an authorized Android USB session. Use `--libfdt .work/fdt.dll` on Windows when using the local library. Keep the output private.

```sh
zip=.work/stallion-cp4a.261205.008.b4-factory-1286adac.zip
python3 -m tools.cp4a_display --archive "$zip"
python3 -m tools.cp4a_display --archive "$zip" --usb --baseline build/private/cp4a/observation.json
```

The four merged MP trees agree on the DSIM0 host, the reciprocal link to the connector and the primary PHY with a single zero argument. Several panels are described. A panel label on its own cannot establish the selected output. None of the twelve DECON descriptions references a memory region. The factory trees contain no simple framebuffer under `/chosen`. The packaged DRM module has the registration and release calls described below. Full kernel and module version strings differ. The runtime check compares the GKI release and each accessible module build ID separately.

The [ARM64 and EFI reviewer](../boot/uefi/StallionPkg/Review.c) now requires the primary link in the CP4A profile in addition to the existing board and framebuffer checks. It rejects disabled components, mismatched endpoints, duplicate handles and incorrect PHY arguments. These are metadata checks. They do not configure a display or authorize a memory access.

The optional USB comparison requires the same console digest as the baseline. It checks transport, slot, build and console stability, and rejects reordered or repeated events. A changed record requires separate review. The parser checks the panel selection, primary DSIM, command mode, hardware trigger, output route, full window, DECON registration and console notice. This only describes the recorded configuration. It cannot show whether an update was transferred to the panel. Keep bootloader window limits separate from Linux `max_win`.

Google's [DECON window code](https://android.googlesource.com/kernel/google-modules/display/samsung/+/7c85852984eab7b41d30f004d555a18a75d36d5f/exynos_drm_decon.c) uses inclusive end coordinates. The [reference bit fields](https://android.googlesource.com/kernel/google-modules/display/+/661047c0c1c4939aa81fcc822bb21dc5a484f913/samsung/cal_9845/regs-decon.h) put Y above X. The checker compares the reported end word with `((height - 1) << 16) | (width - 1)`. These sources explain a consistency check only. They supply no Stallion register addresses or evidence of a linear framebuffer. The word must never be interpreted as a RAM address. Format, pitch, allocation extent, cache attributes, ownership and an observable refresh remain unresolved.

The report separates factory boot arguments, a bootloader console notice, the running Linux console list and the Type-C driver parameter. An unavailable parameter or build ID stays unknown. This test cannot establish electrical routing, voltage or reception of a byte before Android.

### CP4A refresh and DMA

The four CP4A MP trees describe a primary tearing effect (TE) synchronisation signal with two pin states. They also link DECON0 to two SysMMU v9 instances and a display IOMMU group. The optional USB comparison checks the suppliers, driver and DT links, the presence of the TE properties and the DSI panel link. It lists the names of timing attributes without opening them. It neither probes pins nor queries device registers. A listed attribute does not measure the refresh rate or the state of the trigger.

The [module checker](../tools/display_evidence.py) attributes AArch64 call relocations to bounded functions in the factory DRM module. It checks for DMA address lookup during plane conversion, TE interrupt registration, shadow updates, trigger control and waiting for flip completion. Google's [DECON code](https://android.googlesource.com/kernel/google-modules/display/samsung/+/7c85852984eab7b41d30f004d555a18a75d36d5f/exynos_drm_decon.c) and [DSIM code](https://android.googlesource.com/kernel/google-modules/display/samsung/+/7c85852984eab7b41d30f004d555a18a75d36d5f/exynos_drm_dsim.c) illustrate command-mode operation. The references do not establish which calls executed on the Pixel, whether the bootloader left a trigger armed or whether the next frame will reach the glass.

The [Linux DMA guide](https://docs.kernel.org/core-api/dma-api-howto.html) distinguishes the address used by a device from the physical address used by the CPU. Even a plausible in-bank address and a matching display window cannot prove that those addresses coincide. The CP4A ARM64 and EFI checks reject extra mapping properties on `/chosen`, the framebuffer or its dedicated owner. This deliberately excludes mappings the reader cannot validate. An ordinary DECON `iommus` list is expected. The checker never walks device page tables or assumes an identity mapping.

The VM negative controls include missing, duplicated or disabled SysMMUs, a different DMA group, an invalid specifier, contradictory TE metadata and unverified address translations. A dedicated framebuffer owner succeeds with the synthetic physical region alone. Adding an `iommu-addresses` property with the same numeric base makes the review fail and leaves the guarded surface unchanged. These tests run in guest RAM with no physical refresh. Hardware review still needs a boot-time CPU address and ownership record, the exact pixel layout and cache policy, and an independent observation of frame transfer.

### CP4A runtime screen replay

Run the [panel reader](../tools/cp4a_panel.py) against a previously authorized
Android shell with privileged read access, the matching factory inputs in
`build/cp4a/inputs` and libfdt. Use either `--usb` or an already connected
`--wireless <IPv4>:<connect-port>`. Keep the resulting report private.

```sh
python3 -m tools.cp4a_panel --usb --libfdt .work/fdt.dll
```

The reader compares the ordered DPP source nodes, ports and attributes in the
four factory MP trees with the running FDT in memory. It checks the DPP0 driver
link, advertised connector modes and ABL messages about the DPP0 probe and
the two DSC encoders. Google's [DECON driver](https://android.googlesource.com/kernel/google-modules/display/samsung/+/7c85852984eab7b41d30f004d555a18a75d36d5f/exynos_drm_decon.c#2359)
walks the `dpps` references. The [DPP driver](https://android.googlesource.com/kernel/google-modules/display/samsung/+/7c85852984eab7b41d30f004d555a18a75d36d5f/exynos_drm_dpp.c#1226)
reads `dpp,id`, `attr` and `port`. The ABL attribute comparison is numerical
only. The reader cannot establish a shared bit definition between ABL and
Linux, select a window source, infer boot refresh from DRM modes or recover
a CPU framebuffer address from these values.

On Linux, run the [ARM64 screen replay](../tools/cp4a_scanout.py) with the
existing private runtime capture. This step has no ADB transport.

```sh
python3 -m tools.cp4a_scanout --edk2 .work/mu-core --capture build/private/cp4a/runtime-magisk
```

The host configures QEMU virt ramfb through its private
[QTest socket](https://www.qemu.org/docs/master/devel/testing/qtest.html) and
[fw_cfg](https://www.qemu.org/docs/master/specs/fw_cfg.html) before releasing
the CPU. All device accesses here use the virtual platform. The VM-only test
header, scratch descriptor and screen layout are independent of phone addresses.
QMP reads the display before entry and at the park breakpoint. A separate
shared RAM comparison checks both guards, row padding and unused storage.

The captured tree alone must leave the display unchanged. For the positive
control the host adds a synthetic simple framebuffer and dedicated owner to a
temporary copy. Only this build enables the extra source checks and renderer.
The normal offline entry binary remains unchanged. In the default replay each EL has one displayed
card and 25 unchanged controls including the missing owner, malformed DPP
references, allocator-managed memory, DECON release, unknown mappings, wrong
format and an unsupported pitch. The
exported PNGs come from the same RGB rows independently verified via QMP.
The display is virtual and no XNU kernel is started in this experiment.

### CP4A graphics surface

The [offline comparison](../tools/cp4a_surface.py) requires Capstone 5
(tested with 5.0.7), the handover dependencies below, the original CP4A
factory ZIP, prepared MP inputs, pinned `build/private/cp4a/gki.Image` and
a private runtime capture. It checks
the whole ZIP, FBPK, GCF and ABL digest before decoding any instructions.
The instruction locations are offsets into this single ABL file. A different
build requires a new review. Keep all output local.

```sh
python3 -m tools.cp4a_surface --factory "$FACTORY_ZIP" --capture build/private/cp4a/runtime-magisk
```

For an already authorized CP4A Android session, the panel reader can repeat
the comparison against the current tree and two reads of the entire resource
hierarchy. It includes the module and handover checks and the
[startup comparison](entry.md#cp4a-startup-translation-and-linux-entry).
It reads KVM registration metadata and filters the kernel command line
on-device for the KVM mode only. It never opens KVM. Use a single USB target
or the explicit wireless transport below. The reader never opens physical
memory, captures display pixels or executes a bootloader command.

```sh
python3 -m tools.cp4a_panel --wireless "$ADB_ENDPOINT" --surface-factory "$FACTORY_ZIP"
```

* **ABL drawing.** The primary descriptor supplies a fixed non-null pointer.
  The graphics constructor can allocate a surface object while reusing the
  supplied pixels. Its fill loop advances by four bytes per pixel and uses
  the LCD width as the row length. At 1080 by 2424 this is 4,320 bytes per
  row and 10,471,680 bytes of visible data. The earlier 17,971,200-byte
  initialization span cannot establish allocation size or ownership.
* **Color.** The named fill inputs use `0x00RRGGBB`. The DPP0 probe uses
  the same pointer via a separate table and passes a 32-bit word into its
  configuration. The static format branch selects code zero. Filtering the
  packaged driver's `dpu_formats_list` to unpadded 32-bit formats yields
  `BA24` for that code. The indexed C8 entry also has zero. See Google's
  [format table](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_format.c)
  and Linux [fourcc definitions](https://github.com/torvalds/linux/blob/master/include/uapi/drm/drm_fourcc.h).
  These are different interfaces. Neither proves the active window's byte
  order at kernel entry.
* **Update.** The fill path cleans the surface to the point of coherency,
  issues a barrier and invokes a callback. The active primary path requests
  a DECON update and waits with a timeout. A cache clean alone cannot prove
  that new pixels will reach this command-mode panel.
* **Lifetime.** The tool checks the initial CPU translation separately from
  the conflict that would result from reusing the DPP word as a pointer.
  A CPU virtual pointer and a device word cannot establish a physical
  translation. See the [Linux DMA address model](https://docs.kernel.org/core-api/dma-api-howto.html).
  The Android resource check covers the entire visible extent and rejects
  changed coverage or additional owners. Later System RAM classification
  cannot tell when ABL relinquished the region. Require a documented CPU
  mapping, exclusive handoff lifetime, memory attributes and an observed
  update mechanism before any physical use.

### CP4A command panel updates

The [trigger check](../tools/cp4a_trigger.py) runs with the surface
comparison above. The reviewed ABL preset for the primary command panel
uses the hardware trigger. The initial window and the later graphics flush
request a shadow update, enable the trigger and wait for completion. The
wait paths converge on the same mask operation after success or timeout.
That sequence can leave an illuminated panel showing an old frame.

The packaged DRM module independently calls the trigger helper with
opposite arguments at start and after waiting. Compare Google's
[start path](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/cal_9865/decon_reg.c#1979),
[trigger and wait functions](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/cal_9865/decon_reg.c#2124)
and [field definitions](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/cal_9865/regs-decon.h#95).
The reference code explains the field roles. Its register addresses and
mode enum values are never imported into the guest. The Android driver's
[handover selection](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_decon.c#2730)
also depends on a reserved memory reference.

In the checked ABL subscriber, events 0 and 1 enter the same display-off
helper. The final events 3 and 4 before the Linux trampoline select other
cases. This covers one dispatch table. Other subscribers and indirect calls
remain possible. The live check requires a late **UFS** shutdown message
after DECON registration and rejects known display failures. That message
concerns storage. Absence of an error in the saved log cannot prove panel
power, successful refresh or trigger state at kernel entry.

Run the screen replay with `--packed` to exercise the VM-only wait protocol
at both ELs. The fixture cleans its synthetic surface, posts a byte count
in its own image and arms one request. GDB stops at the wait function.
The host checks the request and blank front buffer before independently
controlling the ramfb switch and completion word. At the park breakpoint
the monitor checks the display, poll count, result and disarmed state.

| Virtual event | QMP display | Guest result |
| --- | --- | --- |
| Request and completion | Verified card | Completed |
| Missing update | Blank | Timed out |
| Missing completion after update | Verified card | Timed out |
| Invalid completion | Blank | Rejected |
| Stale completion before arming | Blank | Rejected without polling |

In all five cases the host verifies the rendered bytes and both guards
separately. A cap of 64 polls tests bounded execution only. No physical
timing, DECON, DSC, TE pulses or DMA translations are modeled. Both builds
reject the other pitch. Their normal EL1 and EL2 PNGs match byte for byte.

### CP4A framebuffer handover

Use the previously reviewed local factory inputs, the matching
`build/private/cp4a/recovery/vendor_kernel_boot.img`, pyelftools, LZ4 and libfdt.
The optional [handover audit](../tools/cp4a_handover.py) extends the read-only
panel check. Keep all artifacts and observations private.

```sh
python3 -m tools.cp4a_panel --usb --handover --libfdt .work/fdt.dll
```

Substitute `--wireless <IPv4>:<connect-port>` for `--usb` on a connected ADB
transport. The audit compares the GNU build ID notes of both loaded modules
with the ones in the digest-checked vendor kernel boot image. It reads DT and
sysfs metadata. It never opens a heap device, captures pixels or reads registers.

1. Google's [reserved memory registration](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_fb.c#551)
   takes the first `memory-region` on the DECON device. A missing reference
   exits that path. The reference driver obtains a physical base and extent
   through the reserved memory initialization callback.
2. [Window handover](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_decon.c#617)
   also depends on the plane update state and active window channel. The
   reference code distinguishes an attached DPP from a list of possible sources.
3. The [commit path](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_fb.c#902)
   can release the handover buffer after flip waits. In the pinned ELF the
   audit checks references to the operations table, both callback targets,
   the window lookup in the atomic check and the order of call sites in
   the commit function. Static call sites cannot show which branches ran.

The expected headless profile has no DECON memory link, chosen simple
framebuffer or FDT reservation table entries. The audit checks for a single
consumer of the reusable `vframe` pool and the secure video heap binding.
The pool's `alloc-ranges` describe possible allocation windows across the
RAM banks. They cannot identify a boot screen address. Any changed ownership
metadata requires a separate review.

The runtime screen fixture accepts its own fixed region only. It rejects a
DECON-only reference, a region also referenced by DECON, a dynamic video pool,
an alias from the video heap, allocator flags and allocation range hints.
These checks apply to the QEMU fixture. The regular offline entry code remains
parked without touching pixels.

### Checking Stallion display ownership

The [module check](../tools/display_module.py) runs inside the pinned factory inspection with `--boot-layout`. It reads the single platform fragment of `vendor_kernel_boot.img` in memory, keeping the other vendor image's 16 KiB variant separate. It checks that the module list names both the Staea panel and Exynos DRM, validates their AArch64 ELF identification and checks the DRM module for the DECON handover, memory-region and reserved-memory lookup markers. The report includes a digest for comparison. These are static strings. They cannot show whether a particular boot ran the handover path.

Google's [reference DECON check](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_decon.c#617) also checks active windows and the display preprocessor that owns them. The Stallion reviewer never reads these registers. It limits its decision to the supplied DTB and, in the EFI application, the GOP and EFI memory descriptors.

The [Stallion reviewer](../boot/uefi/StallionPkg/Review.c) requires the expected active DECON 0 and Staea panel descriptions. For this profile the reviewer treats DECON 0 as the candidate primary controller. Under the [simple-framebuffer binding](https://github.com/torvalds/linux/blob/master/Documentation/devicetree/bindings/display/simple-framebuffer.yaml), the framebuffer must identify its primary display hardware when that hardware is described. The reviewer requires `display` to resolve uniquely to DECON 0 and any optional `panel` reference to resolve uniquely to the Staea panel. It rejects a disabled parent connector and conflicting `linux,phandle` values. These checks establish metadata consistency only. The actual bootloader route remains unknown.

A DECON link without a simple framebuffer supplies insufficient pixel metadata. When DECON declares a memory region, it must reference the same single reservation as the framebuffer. Another DT client referencing that buffer, even a disabled one, blocks acceptance. Without a DECON link the reviewer can check a direct range or a dedicated framebuffer reservation. Each path requires aligned pixels, the expected BGR layout, a complete byte pitch and a range within one declared RAM bank.

The [fixed exclusions](../boot/uefi/display_ranges.h) are generated from the Stallion profile and [factory bootloader memory records](entry.md#bootloader-memory-evidence) for both ARM64 and EFI builds. They continue to block known reservations even if the input DTB omits one. A matching description leaves actual display ownership, live IOMMU mappings, cache policy and scanout unverified. Neither diagnostic writes pixels. A bootloader-provided description and independent observation of output are still required.

### Checking display memory lifetime

Use the [display evidence reader](../tools/display_evidence.py) with the same pinned Android 17 factory ZIP, libfdt, Python lz4 and pyelftools (tested with 0.33). The first command is offline. The second additionally requires a separately authorized USB connection to an already unlocked and configured Android session. Omit it when offline. Keep device observations local.

```sh
zip=.work/stallion-cp3a.261005.005-factory-d1d25502.zip
python3 tools/display_evidence.py "$zip" --libfdt libfdt.so.1
python3 tools/display_evidence.py "$zip" --libfdt libfdt.so.1 --usb
```

In the pinned ZIP each of the four merged trees describes DECON 0 and 1 as enabled and DECON 2 as disabled. None of the twelve controller descriptions has a `memory-region` property. The USB reader separately checks property names for all three controllers and follows the device-tree links for bound devices. A disabled or unbound controller still appears in the inventory. Array indices are DECON IDs. A present property would require further validation of its target, ownership and lifetime.

The factory module check goes beyond a string search. It matches [AArch64 ELF relocations](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst) to function ranges in the packaged `exynos-drm.ko`.

| Static evidence | Limit |
| --- | --- |
| `decon_probe` calls `exynos_rmem_register`. The latter references `memory-region`, a phandle parser, reserved-memory lookup and initialization. | The code can exist without receiving a usable reference from firmware. |
| `exynos_atomic_commit_tail` references the release API. The module's reserved-memory release callback contains calls to free and account for pages. | The actual control flow and time of release on a phone remain unknown. |

For comparison, Google's [reference registration code](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_fb.c#551) uses the first memory-region entry on the DECON device. The [commit path](https://android.googlesource.com/kernel/google-modules/display/samsung/+/b7ce8097a8ec334143f2ec6397c5c72e62557b27/exynos_drm_fb.c#917) can release this handover memory after a display update. An exact source match for the shipped module remains unverified. A later Android framebuffer address cannot establish the earlier allocation or show that the bootloader left it writable.

The factory GKI and the two packaged modules have different full release strings in this ZIP. The two modules agree with each other. Compare Android's running release with the GKI banner and each readable module build ID with its own GNU note. An unavailable ID remains `null`. A mismatch stops the comparison. No build ID, kernel command line or pixel contents are exported. Even a complete match cannot establish early scanout, and the reader grants no permission to boot or access display memory.

### Reusing the display across EFI exit

Komodo's [legacy display code](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/package/LegacyDisplayProbe.cpp#L463) queries the console that XNU already knows about. It checks depth, rotation, dimensions and row bytes before using that mapping. This is downstream of firmware discovery. It cannot recover a missing physical address from the panel model. Copying the caimito memory map would introduce an unverified address, and assuming tightly packed pixels would discard row padding.

The [QEMU text console](efi-xnu.md#gop-to-xnu-text-console) now exercises the handoff with a known GOP, independent EFI reservation and real XNU. The reusable part is the sequence of ownership, mode, mapping and pixel checks. The virtual ramfb driver and its addresses remain confined to the guest. The phone review still has no pixel writes.

## UART0 and console evidence

The [Google Zuma Pro DTS](https://android.googlesource.com/kernel/devices/google/zumapro/+/915d1f0ccf770fc1d9af1ae5223331c13029d51b/dts/zumapro.dtsi#226) names a debug UART. Google's [Exynos driver](https://android.googlesource.com/kernel/google-modules/soc/gs/+/3045cdcfebf91dc1d3bb3170967d23169d3b65af/drivers/tty/serial/exynos_tty.c#2633) uses the UART alias to select a port number. Those sources are Caimito references. The [Mu Samsung serial library](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Samsung/S5P9875Pkg/Library/SerialPortLib/SerialPortLib.c) polls the controller directly and assumes it is configured. The Stallion entry diagnostic keeps serial I/O disabled.

The [factory check](unixnu.md#inspect-android-17-boot-partitions) records separate inputs for the pinned Stallion Android 17 archive.

| Input | UART0 description |
| --- | --- |
| Four merged device trees | `uart0` identifies the Exynos debug channel, 115200 baud, eight data bits and a 256-byte FIFO. The DT boot arguments request `earlycon=exynos4210,mmio32,0x10870000` and `console=ttySAC0,115200n8`. |
| Vendor boot v4 command line | `earlycon=exynos4210,0x10870000`, `console=ttySAC0,115200` and `androidboot.console=ttySAC0`. |

The loader can change these arguments. Run `python tools/phone_review.py --usb` on an already authorized connection to check the kernel's actual selection. The [reader](../tools/uart.py) compares driver and DT links with the TTY parent, preserves the order of recognized console arguments and checks enabled entries in [Linux /proc/consoles](https://docs.kernel.org/filesystems/proc.html#proc-consoles). It omits the raw command line and substitutes `other` for unrecognized values. The report keeps the serial boot property separate from the list of enabled consoles. A missing list leaves the TTY status unknown.

An Android TTY binding cannot prove a pre-Android clock, pin route or external receiver. No verified Stallion connector mapping or passive early capture is available here. Do not treat a USB ADB connection as a UART receiver. Keep the board's UART access disabled pending independent routing and ownership evidence.

## USB-C and UART capture

[Komodo's README](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/README.md) reports firmware UART0 logging. Its [Mu serial library](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Samsung/S5P9875Pkg/Library/SerialPortLib/SerialPortLib.c) polls the transmit registers. Neither establishes the connector wiring on a production Stallion.

Run `python tools/typec.py --inputs .work --libfdt libfdt.so.1` with the [pinned reference inputs](boards.md#reproduce). The reader checks the MAX77759-compatible Type-C controller node, connector phandle, dual roles, switch declarations, DisplayPort SVID and both directions of two endpoint pairs. Both reference trees and all four merged Stallion Android 17 trees pass. A compatible string identifies a driver interface. The graph links the connector and controller only. It gives no UART net assignment or signalling voltage.

The [Caimito driver](https://android.googlesource.com/kernel/google-modules/soc/gs/+/3045cdcfebf91dc1d3bb3170967d23169d3b65af/drivers/usb/typec/tcpm/google/tcpci_max77759.c#3720) disables the SBU switch at probe when `conf_sbu` is false. Its [DisplayPort handling](https://android.googlesource.com/kernel/google-modules/soc/gs/+/3045cdcfebf91dc1d3bb3170967d23169d3b65af/drivers/usb/typec/tcpm/google/tcpci_max77759.c#602) also consults that parameter when choosing whether to return to the UART path. This comparison describes Linux on a related device. Bootloader behaviour remains unknown.

The offline firmware report preserves the `tcpci_max77759.conf_sbu` argument separately in each command line. No such argument was present in the four pinned DT boot arguments or the four boot image command-line fields. The [USB review](../FIRST_BOOT.md#repeatable-android-observation) checks the bound controller's driver, module and DT path. It reports the running command-line flag under `uart.bootargs` and the USB role and module parameter under `typec`. A denied parameter read yields `unreadable`. An absent argument gives an empty list. Neither means zero. An Android USB device role or an attached debug accessory cannot establish external UART output before Android.

**Hardware stop condition.** [Google's USB-Cereal guide](https://github.com/google/usb-cereal/blob/main/README.md) describes an adapter for targets with UART on SBU. The adapter requires a known signal level and correct orientation. Google warns of permanent damage if the wrong level is selected. Obtain Stallion-specific wiring, voltage and supported accessory evidence before considering a connection. No adapter setting, role change, serial transmission or hardware test is part of this review.

## Build on the host

Use Python 3, Clang and LLD with AArch64 COFF support. Set `CLANG` and `LLD` for versioned tools such as `clang-20` and `ld.lld-20`. The following source checkouts need no submodules or proprietary binaries.

```sh
git clone --filter=blob:none --no-checkout https://github.com/microsoft/mu_basecore.git .work/mu-core
git -C .work/mu-core sparse-checkout set MdePkg/Include MdeModulePkg/Include ArmPkg/Include
git -C .work/mu-core checkout --detach 3c9c7b2e211e62d2a954ad760a36fe05adc43aa3
git clone --filter=blob:none --no-checkout https://github.com/Trijal08/Mu-Silicium.git .work/mu-stallion
git -C .work/mu-stallion sparse-checkout set Silicon/Silicium/SiliciumPkg/Include Silicon/Silicium/SiliciumPkg/Drivers/SimpleFbDxe
git -C .work/mu-stallion checkout --detach 213bce45333d802c8e85f676e8f2b875f518897c
python3 tools/uefi.py --edk2 .work/mu-core --mu .work/mu-stallion
```

The default build with just `--edk2` produces `build/uefi/probe.efi`. It reads the active [GOP mode](https://uefi.org/sites/default/files/resources/UEFI_Spec_2_8_C_Jan_2021.pdf#page=560) on the console or a single separate GOP handle. It prints dimensions, pixel stride, format, base and size through the firmware text console. It never sets a graphics mode, accesses framebuffer memory directly or starts XNU.

A mode match requires BGRX8 as reported by [Mu SimpleFb](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Drivers/SimpleFbDxe/SimpleFb.c) at 32 bits, an aligned nonzero base and a non-wrapping range covering every scanline including padding. This checks what firmware advertises. SimpleFb itself assumes stride equals width, so a match cannot prove the display controller is reading that layout.

After a mode match, the [probe](../boot/uefi/probe.c) checks the entire GOP allocation against the inferred Stallion address ranges and exclusions from both the [reference tree](../boards/stallion-memory.json) and the factory GCF. It calls `GetMemoryMap` and requires one `EfiReservedMemoryType` descriptor covering the allocation, with no overlapping descriptor. This matches the reservation type expected by the Mu port. A reserved descriptor alone cannot identify the owner. The probe never authorizes a write.

Two independent optional checks run before compilation.

- `--inputs .work` verifies the [pinned Stallion DTB and overlay](boards.md#reproduce) with libfdt. It checks the panel compatible string, touch controller and packed display dimensions. Use `--libfdt PATH` for a local shared library.
- `--device` runs the [read-only ADB checks](boards.md#check-android-peripheral-bindings) and compares the physical dimensions and [RAM topology](#check-stallion-ram). This passed on MP1.0 running Android 17 CP3A.261005.005. The [matching factory archive](unixnu.md#observed-cp3a261005005-results) also passed the offline comparison. This flag never transfers an EFI file to the phone.

## Build the Stallion review volume

The standalone [Stallion DSC](../boot/uefi/StallionPkg/Stallion.dsc) and [FDF](../boot/uefi/StallionPkg/Stallion.fdf) build one AArch64 UEFI application in a relocatable firmware volume. It needs an existing UEFI environment. It has no FD address, SEC stack, DXE heap, storage drivers, physical interrupt-controller initialization or automatic boot path. The caimito addresses and QEMU mappings are excluded.

Use the same pinned Linux Mu Basecore environment as the [DXE build](#enter-mu-dxe-core-in-qemu). The optional inputs are the pinned local DTB and DTBO from the inventory test.

```sh
python3 tools/review_fv.py --edk2 .work/mu-core --inputs .work
```

The builder checks the embedded application against `build/uefi/StallionReview.efi`. The volume is `build/uefi/STALLION_REVIEW.Fv`. With the GOP fixtures built, `sh tests/uefi.sh` also checks that QEMU's generic EFI host cannot pass as a Stallion.

[Review.c](../boot/uefi/StallionPkg/Review.c) checks the production model, UART layout, GICv3 topology, timer PPIs, RAM banks, four bootloader reservations and the 1080 x 2424 display description. The EFI app additionally compares the active GOP with the DTB and requires a reserved EFI descriptor. It never programs a device register or draws into a physical framebuffer. A match only confirms consistent descriptions. Dynamic pools, actual ownership and visible scanout still need separate evidence.

The pinned production DTB passed the peripheral checks and reported incomplete RAM, missing bootloader reservations and missing scanout. The native test also rejects a Komodo model, a truncated DTB, a changed UART access width, incorrect timer frequency or interrupts and a changed GIC parent.

## Check Stallion RAM

Run `python3 tools/ram.py` with an authorized MP1.0 device. The script only reads properties, page counts and directory listings. On the tested Android 17 build, `ro.boot.ddr_size` reported 8 GiB. The Normal zone contained 2,097,152 present pages of 4 KiB each. Its first PFN was 524,288, and its span was 9,961,472 pages. The [Linux zone definitions](https://github.com/torvalds/linux/blob/v6.1/include/linux/mmzone.h#L703-L718) distinguish physical pages from the span including holes and the subset managed by the allocator.

| Live DT unit addresses | Linux memory block IDs | Inferred address range, end exclusive |
| --- | --- | --- |
| `80000000` | 16?31 | `[0x80000000, 0x100000000)` (2 GiB) |
| `880000000`, `900000000`, `980000000` | 272?319 | `[0x880000000, 0xa00000000)` (6 GiB) |

Android denied reads of the [block size attribute](https://docs.kernel.org/6.1/admin-guide/mm/memory-hotplug.html#sysfs-files-of-system-memory) and DT `reg` values. The first and last block IDs and zone endpoints imply 128 MiB per block. The tool checks all 64 IDs and the total present bytes. The 30 GiB gap agrees with the [Samsung RamManagerLib](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Samsung/SamsungPkg/Library/RamManagerLib/RamManager.c) logic. With that logic the caimito memory size PCD would put the end at `0xbe0000000`, beyond Stallion RAM.

All 47 reservation names from the pinned MP tree were visible. Four additional nodes exposed `reg` and `no-map` filenames under `/proc/device-tree/reserved-memory`, namely `abl@f8800000`, `pkvm_guest_firmware`, `sec_dram` and `sec_pt`. Their full extents remain unknown. The generated checks leave those extents and dynamic pool locations unspecified. The tool does not set a firmware memory size PCD, expose the inferred intervals as allocatable RAM or reuse the caimito display address. A bootloader-provided map is still needed to resolve these reservations and the display buffer.

## Preserve the bootloader DTB through SEC

The [Linux AArch64 boot protocol](https://docs.kernel.org/arch/arm64/booting.html) passes the DTB physical address in `x0`. The pinned [Mu BootShim](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/BootShim/BootShim.S) leaves that register alone while copying the payload. The [SEC assembly](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Sec/AArch64/ModuleEntryPoint.S) reuses it for exception level selection, stack setup and finally the address of `SecEntry`. Upstream C takes no argument.

[The test builder](../tools/bootshim.py) checks the pinned BootShim, entry assembly, SEC and memory PEIM sources and stages modified copies under `build/bootshim`. It saves the incoming pointer in `x19` before the first call, restores it to `x0` and calls C through `x16`. Both test images use the original BootShim, S5P9875 assembly hook, SEC exception setup and Mu ArmLib helpers. A flat diagnostic payload replaces the firmware volume. The control build uses a minimal C entry. The capture build runs the modified [Mu SEC](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Sec/Sec.c) and [MemoryPeim](https://github.com/Trijal08/Mu-Silicium/blob/213bce45333d802c8e85f676e8f2b875f518897c/Silicon/Silicium/SiliciumPkg/Library/MemoryInitPeiLib/MemoryInitPei.c). Both images are only for QEMU virt.

The [SEC changes](../tools/mu_sec.py) pass the DTB address from `SecEntry` through `SecMain` to `InitializeMemory`. The S5P9875 platform hook writes to the display controller and the debug banner can clear the framebuffer. The VM harness runs before both calls and skips them.

1. Before `HobConstructor` writes to the DXE heap, [the handoff code](../boot/uefi/sec_fdt.c) checks the DTB against a separately supplied guest RAM window. Each RAM mapping for firmware, stack or heap must fit inside a single bank and avoid the DTB, incoming initrd, framebuffer, fixed reservations and FDT reservation table. The UART page must fall outside RAM. Size-only pools have no fixed placement to check.
2. Mu Basecore constructs the handoff block (HOB) list. SEC copies a 256-byte snapshot into a private GUID HOB. The snapshot contains no pointers into the original tree.
3. `MemoryPeim` retrieves the HOB, checks its size and validates the heap again before building its resource descriptors. The [VM harness](../tests/bootshim.c) verifies the heap resource HOB, allocation records and active CPU mappings after `ArmConfigureMmu` returns. A second invocation with a heap outside guest RAM must fail.

The builder also compiles ARM64 COFF objects for the memory map, both modified modules and the two readers without the VM stop hook. Those objects use test configuration values. They are compile checks only.

On Linux, start with the two pinned source checkouts above. Add Clang, LLD, llvm-objcopy, QEMU AArch64 and the device tree compiler. Set `CLANG`, `LLD` and `OBJCOPY` if they have versioned names.

```sh
git -C .work/mu-stallion sparse-checkout add BootShim Silicon/Silicium/SiliciumPkg/Sec Silicon/Samsung/S5P9875Pkg/Library/PlatformSecLib
git -C .work/mu-stallion sparse-checkout add Silicon/Silicium/SiliciumPkg/Library/MemoryInitPeiLib Silicon/Silicium/SiliciumPkg/Library/MemoryMapHelperLib
git -C .work/mu-core sparse-checkout add MdePkg/Library/ArmLib MdePkg/Library/BaseFdtLib
git -C .work/mu-core sparse-checkout add EmbeddedPkg/Include EmbeddedPkg/Library/PrePiHobLib ArmPlatformPkg/Include ArmPlatformPkg/Library/PrePiHobListPointerLib UefiCpuPkg/Include
git -C .work/mu-core sparse-checkout add MdePkg/Library/BaseLib MdeModulePkg/Library/BaseSortLib UefiCpuPkg/Library/ArmMmuLib
git -C .work/mu-core sparse-checkout add EmbeddedPkg/Library/PrePiMemoryAllocationLib ArmPkg/Library/ArmCacheMaintenanceLib
git -C .work/mu-core submodule update --init --depth 1 MdePkg/Library/BaseFdtLib/libfdt
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core
```

Add `--inputs .work` with the [pinned Stallion inputs](boards.md#reproduce) and host libfdt to run a native test before QEMU rewrites the memory node. The merged tree has one 2 GiB bank and no active simple framebuffer. The test adds three synthetic high banks to an in-memory copy and checks that all 64-bit addresses survive. The original files remain unchanged.

| QEMU case | Observed C input or result |
| --- | --- |
| Unmodified SEC assembly | `x0` equals the C entry address |
| Generated SEC with the default virt DTB | 512 MiB guest RAM, no simple framebuffer |
| Synthetic panel at EL1 and EL2 | Four named exclusions, 1080 x 2424, 4352-byte pitch |
| Disabled framebuffer | No active framebuffer |
| Short allocation, short 32-bit pitch or missing `no-map` on a selected reservation | Rejected |
| DXE heap overlaps the framebuffer, a named exclusion, another fixed reservation or an FDT header reservation | All four cases rejected before HOB construction |
| A fixed reservation overlaps the stack or firmware | Both cases rejected before HOB construction |

The [reader](../boot/uefi/boot_fdt.c) uses libfdt to capture up to eight memory tuples, the four named exclusions above and an optional [simple framebuffer](https://github.com/torvalds/linux/blob/v6.1/Documentation/devicetree/bindings/display/simple-framebuffer.yaml) under `/chosen`. It records observations only. It neither constructs an allocation map nor assumes that the Pixel bootloader supplies a display node. Missing ranges have zero size.

## Stallion SEC memory map and MMU

The [MemoryMapLib instance](../boot/uefi/StallionPkg/Library/MemoryMapLib/MemoryMapLib.c) maps four regions in the default build. The [Stallion DSC fragment](../boot/uefi/StallionMemory.dsc.inc) selects this instance and UART0 at `0x10870000`. The [package](../boot/uefi/StallionPkg/StallionPkg.dec) leaves the physical heap settings unset. Zero, overlapping, unaligned or overflowing placements fail compilation. The builder exercises these checks and a synthetic heap above 4 GiB.

| Region | QEMU virt address only | Size | Requested attributes |
| --- | --- | ---: | --- |
| PL011 | `0x09000000` | 4 KiB | Device |
| Firmware | `0x42000000` | 1 MiB | Read-only, executable |
| SEC stack | `0x43000000` | 64 KiB | Read/write, execute-never |
| DXE heap | `0x44000000` | 1 MiB | Read/write, execute-never |

The capture suite also exercises 16 initrd cases at each of EL1 and EL2. For a VM with no external initrd, both `/chosen` properties may be absent. If supplied, `linux,initrd-start` and `linux,initrd-end` must form one matching pair of 32-bit or 64-bit addresses. The end is exclusive. The entire range must fit in one RAM bank and avoid the tree, display, reservations and SEC map. No initrd content is read by SEC. The snapshot ABI remains 256 bytes.

In the regression fixture, a ramdisk at the start of the DXE heap used to reach HOB construction. SEC now returns `EFI_ACCESS_DENIED` for that description and for a single byte of overlap. The exact adjacent range passes. A separate test covers a non-page-aligned end. Six malformed pairs at each level return `EFI_COMPROMISED_DATA`. The [end-to-end check](efi-xnu.md#external-initrd-preservation) uses actual bytes and QEMU's runtime tree.

This guard runs before `HobConstructor`. BootShim has already copied firmware and the entry assembly has already selected the stack. A device port still needs independent proof of those placements before the first write.

The capture image links Mu Basecore's [ArmMmuLib](https://github.com/microsoft/mu_basecore/blob/3c9c7b2e211e62d2a954ad760a36fe05adc43aa3/UefiCpuPkg/Library/ArmMmuLib/AArch64/ArmMmuLibCore.c), PrePi page allocator, cache maintenance and sorting code. The allocator takes pages from the top of the heap and records each allocation in the HOB list. SEC emits the stack allocation once.

At both EL1 and EL2 the test checks the MMU enable bit and the active translation table base. It asks the CPU to translate reads and writes for each region, checks the firmware write is denied, and confirms that heap guard pages, the synthetic framebuffer and named exclusions have no mappings. It allocates a fresh 4 KiB page, writes a pattern to every word and reads it back. The test uses address translation instructions for forbidden pages and never writes to them.

The default diagnostic uses a test exception vector and stops before DXE. The optional DXE test below uses the same vector. Neither path initializes GOP. The SEC checks run after BootShim copies the payload and the SEC assembly initializes its stack. They cannot protect those earlier writes. Phone integration still needs independently confirmed FD, stack, heap and DTB placement, a display reservation and a full platform build. The guest addresses above are unsuitable for the phone.

## Enter Mu DXE Core in QEMU

Start with the Linux BootShim setup above. DXE also requires the full pinned Mu Basecore checkout, its native BaseTools, a C/C++ build toolchain, uuid-dev and LLVM with clang, lld-link and llvm-lib. These commands use LLVM 20 on Ubuntu.

```sh
git -C .work/mu-core sparse-checkout disable
git -C .work/mu-core submodule update --init --depth 1 \
    BaseTools/Source/C/BrotliCompress/brotli MdeModulePkg/Library/BrotliCustomDecompressLib/brotli \
    MdePkg/Library/MipiSysTLib/mipisyst MdePkg/Library/BaseFdtLib/libfdt
make -C .work/mu-core/BaseTools/Source/C -j6
export CLANG_BIN=/usr/lib/llvm-20/bin/
export PATH="$CLANG_BIN:$PATH"
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --dxe
```

The [builder](../tools/dxe.py) stages a BaseTools workspace under `build/bootshim` and records its build in `dxe.log`. It links the pinned [DXE Core](https://github.com/microsoft/mu_basecore/blob/3c9c7b2e211e62d2a954ad760a36fe05adc43aa3/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c) at a fixed guest address. The host checks the ARM64 PE32+ headers, bounds, section layout and entry point before embedding the mapped image in `dxe.Image`.

The first 512 KiB of the firmware window hold SEC. DXE begins at `0x42080000`. SEC maps the image up to the data section read-only and executable, and the remainder writable and execute-never. Only the page-aligned image extent is mapped in the second half. Two extra DTB tests put a fixed exclusion over each mapping in turn. Both must fail before heap initialization.

Mu's [GCD initialization](https://github.com/microsoft/mu_basecore/blob/3c9c7b2e211e62d2a954ad760a36fe05adc43aa3/MdeModulePkg/Core/Dxe/Gcd/Gcd.c) requires a tested system memory resource containing the free HOB range. The heap resource advertises protection capabilities. The page tables enforce execute-never. The harness reads live translation descriptors to check the stack, heap, translation root, firmware and DXE permissions. It creates CPU and module HOBs and calls the DXE entry with the HOB list.

A [VM debug agent](../tests/dxe/Probe.c) runs at `DEBUG_AGENT_INIT_DXE_CORE_LATE`, after Mu initializes event services. It checks the loaded image handle, the relocated HOB list in the UEFI system table, guest RAM and optional panel metadata. It allocates one page through Boot Services, queries its memory type through DXE Services, verifies a write/read cycle and frees the page. The serial test requires all three final lines for a synthetic panel at both EL1 and EL2.

```text
DXE Core late init
DXE HOB panel
DXE Boot Services verified
```

The default virt tree and the disabled panel produce `DXE HOB no panel` on the middle line. With `--dxe` alone the agent deliberately stops here. All addresses and the flat payload are specific to QEMU virt.

## Dispatch drivers from a firmware volume

Use the same checkouts, BaseTools and LLVM environment as in the DXE test.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --fv
```

This mode includes the DXE checks and builds `build/bootshim/fv.Image` in a separate workspace. The build log is `build/bootshim/fv.log`. Mu BaseTools packages two ARM64 drivers in the [64 KiB volume](../tests/dxe/Stallion.fdf) at guest address `0x42040000`. The host checks the FV header checksum, file order, dependency expressions and exact PE bytes. It rejects duplicate sections. SEC publishes the read-only volume in a firmware volume HOB. A conflicting DTB reservation must stop SEC before it creates the HOB list.

The late debug agent returns to Mu when the volume exists. The core discovers the volume and runs its standard dispatcher. The [consumer](../tests/dxe/Consumer.c) comes first on disk and needs a private test protocol. The [provider](../tests/dxe/Provider.c) has a TRUE dependency and publishes its loaded image through that protocol. The consumer checks that the two images are distinct, share a firmware volume handle and see the same system table. It also reads the display snapshot via the DXE driver HOB library. Both drivers check an absolute pointer fixed up by the loader.

The two-driver fixture has no CPU architectural driver. A [QEMU-only PE/COFF library](../tests/dxe/Permissions.c) uses ArmMmuLib to make each driver's page-aligned code read-only and executable after relocation. The rest of the heap stays execute-never. Both entry points ask the CPU to verify that their code denies writes and their data accepts them. The panel runs at EL1 and EL2 must end with these lines in order.

```text
FV provider installed
FV consumer panel
DXE dispatch verified
```

The absent and disabled panel cases require `FV consumer no panel`. The consumer stops in its entry point after printing the result. The test ends before boot device selection, GOP initialization or XNU startup. It exercises QEMU virt with a fixed-address core and two diagnostic drivers. The volume and payload are unsuitable for a Pixel boot partition.

## Run the ARM platform and graphics test

Start with the DXE build environment above and QEMU 8.2 with ramfb and PNG support. The test uses its own Mu core and a separate volume of five drivers. It does not require AAVMF or a phone.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --platform
```

The [platform configuration](../tests/dxe/Platform.dsc.inc) selects the pinned Mu ARM CPU, GICv2 and architectural timer drivers. DXE loads them before the [ramfb GOP](../tests/dxe/Ramfb.c) and [display test](../tests/dxe/Screen.c). The first driver still needs the VM PE/COFF permissions hook. The CPU driver installs the exception handlers. The test checks that interrupts are enabled, reads the configured 10 ms timer period and waits for at least three callbacks from a periodic UEFI event before drawing.

| QEMU virt resource | Guest address | Extent |
| --- | --- | --- |
| GICv2 distributor and CPU interface | `0x08000000`, `0x08010000` | 64 KiB each |
| DMA-coherent fw_cfg | `0x09020000` | 4 KiB mapping |
| Reserved ramfb scanout | `0x4c000000` | 11 MiB, writable and execute-never |

The GOP uses the `etc/ramfb` fw_cfg file to configure one 1080 x 2424 XRGB8888 mode. Each row occupies 4352 bytes with 32 bytes of padding. SEC checks the fixed reservation against the input tree. The incoming framebuffer, if present, stays unmapped. The disabled panel case still displays a test card on the independent QEMU device. Omitting the device must produce `ramfb unavailable`. An exclusion over the scanout must produce `map rejected`.

The guest queries the mode, rejects an unsupported mode and an out-of-range read, draws through GOP and reads back six colors. The [host check](../tools/ramfb.py) takes screenshots over a private QMP pipe and verifies dimensions, color bar boundaries, the last pixel and the EL digit. Inspect `build/bootshim/platform-el1.png` and `platform-el2.png`. Build output goes to `build/bootshim/platform.log`.

To view the EL1 test card interactively on a desktop with QEMU, run the following from the repository root after building. Close QEMU to exit. The display driver deliberately leaves the test card on screen.

```sh
qemu-system-aarch64 -machine virt,gic-version=2 -cpu cortex-a72 -m 512M \
    -nodefaults -display gtk -serial stdio -device ramfb -no-reboot \
    -kernel build/bootshim/platform.Image -dtb build/bootshim/panel.dtb
```

This is a VM driver test. It stops before boot device selection and XNU, and exercises no Tensor display controller, panel power sequence or physical Pixel memory placement.

## Boot an EFI application from FAT

Add `mtools` (`mformat`, `mmd`, `mcopy`) to the platform test environment. Run from the repository root.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --bds
```

This mode packages a [minimal BDS architectural protocol](../tests/dxe/Bds.c) in the firmware volume. The unmodified Mu DXE core invokes its entry point after driver dispatch. The policy targets a single read-only QEMU device. It starts Mu's English collation, Disk I/O and FAT drivers from the firmware volume, connects the block device, then uses UEFI `LoadImage` with a file device path and `StartImage` to invoke `\EFI\BOOT\BOOTAA64.EFI`.

The [host builder](../tools/bds.py) formats a 1440 KiB FAT12 image inside the build directory and verifies the file contents after copying. The [application](../tests/dxe/App.c) is a separate ARM64 EFI executable on that disk. It checks the parent BDS handle, filesystem protocol, file path and image type. It then exercises timer callbacks and GOP, draws the EFI APP test card and returns to BDS. The harness waits for the return marker before capturing the EL1 and EL2 screens.

The BDS fixture reserves a 192 KiB firmware volume at `0x42040000` and a 1.5 MiB heap at `0x44000000` to accommodate the FAT cache. QEMU preloads the disk at `0x4e000000` before SEC runs. SEC checks the placement and makes the disk pages read-only and execute-never before DXE. The block protocol rejects writes. These addresses belong to the VM only.

| Test input | Required outcome |
| --- | --- |
| Normal FAT image at EL1 and EL2 | `BDS application returned` and a verified QEMU screenshot |
| No disk image | `BDS no filesystem` |
| Application present under a different name | `BDS boot file missing` |
| Non-PE file at the boot path | `BDS boot file rejected` |
| Driver at the application path | `BDS wrong image` before starting it |
| Missing ramfb | `BDS no display` |
| Disk overlaps a DTB reservation | SEC rejects the map |

Inspect `build/bootshim/bds-el1.png`, `bds-el2.png` and `bds.log`. The generated `BOOTAA64.EFI` is also available separately in that directory. To see the VM on a desktop, run the following after the build.

```sh
qemu-system-aarch64 -machine virt,gic-version=2 -cpu cortex-a72 -m 512M \
    -nodefaults -display gtk -serial stdio -device ramfb -no-reboot \
    -kernel build/bootshim/bds.Image -dtb build/bootshim/panel.dtb \
    -device loader,file=build/bootshim/bds-boot.img,addr=0x4e000000,force-raw=on
```

The VM stays on the test card until closed. This RELEASE fixture implements a fixed boot policy and only a subset of UEFI architectural protocols. It has no persistent boot variables, physical storage integration or full platform boot manager. The application returns with Boot Services active. It does not start XNU. Keep all generated images on the host.

## Exit Boot Services and check the ARM64 handoff

Use the pinned Mu checkouts and tools from the BDS test above, with Python 3.10+ on x86-64 Linux. The build also runs a [native descriptor test](../tests/loader_map.c) against Mu's X64 headers. Select this mode separately from `--bds`.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --loader
```

The [EFI loader](../tests/dxe/Loader.c) boots from the FAT disk and runs the application checks. The VM has 1280 MiB of RAM starting at `0x40000000`. SEC checks the DTB reservations and assigns the last 256 MiB, from `0x80000000` up to but excluding `0x90000000`, to an identity-mapped, writable, execute-never handoff region. These addresses apply only to QEMU.

1. The build embeds the synthetic ARM64 `boot_args` and Stallion Apple Device Tree (ADT) from [the existing guest generator](../tools/handoff.py). The loader allocates space for the EFI memory map and walks it using the reported descriptor stride. It requires a single non-runtime `EfiLoaderData` owner for each of the handoff region and the map buffer before copying the data.
2. Normally the loader uses the latest map key immediately. On `loader-retry.img`, the presence of `STALE.KEY` triggers an extra page allocation to invalidate the first key. The test requires a rejected key and a fresh map at both EL1 and EL2. The loader allows three exit attempts in total.
3. After `ExitBootServices()` succeeds, the loader checks that the exit event fired once and the Boot Services pointer was cleared. It masks interrupts, sets SP to `0x80400000` and branches to a local probe with the physical address of the 0x480-byte argument block (`0x80010000`) in x0. The VM passes private map state in x1.
4. The probe checks the stack, IRQ mask, final map and argument fields. It converts the ADT pointer `0xffffff8000020000` to `0x80020000` by arithmetic and checks every tree byte. It draws **UEFI EXIT** and **HANDOFF TEST** directly into the framebuffer, writes `Post-exit handoff verified` to the serial console and parks. The harness checks the live scanout through QMP.

The probe retains the incoming exception level and identity mapping. It does not install high virtual mappings or load or start XNU. Keep the generated files in `build/bootshim/` on the host. Inspect `loader-el1.png`, `loader-el2.png`, the build log `loader.log` and the standalone application `loader/BOOTAA64.EFI`. To replay the normal case interactively, run the following.

```sh
qemu-system-aarch64 -machine virt,gic-version=2 -cpu cortex-a72 -m 1280M \
    -nodefaults -display gtk -serial stdio -device ramfb -no-reboot \
    -kernel build/bootshim/loader.Image -dtb build/bootshim/panel.dtb \
    -device loader,file=build/bootshim/loader-boot.img,addr=0x4e000000,force-raw=on
```

Replace `loader-boot.img` with `loader-retry.img` to see `Refreshing stale map key` before exit. Add `,virtualization=on` to the machine options for EL2.

## Run a standalone ARM64 Mach-O in QEMU

Use the same host tools and checkouts as the EFI loader test. Run this mode on its own.

```sh
python3 tools/bootshim.py --mu .work/mu-stallion --edk2 .work/mu-core --payload
```

The [builder](../tools/payload.py) compiles [a freestanding program](../tests/dxe/Payload.c) with Clang and LLD. It wraps the code in a minimal ARM64 Mach-O executable with two segment commands and an `LC_UNIXTHREAD` entry point. The build copies `STALLION.MAC` to the root of the FAT12 disk and compares the bytes read back with the original. The program lives outside both the EFI application and the firmware volume.

The [EFI reader](../tests/dxe/Payload.h) accepts only this fixed layout on a trusted, locally generated VM disk. It checks the file length, header, segment ranges, permissions and thread entry before installing anything. It does not authenticate the image contents. Do not use this test with untrusted disks or on a phone.

| QEMU physical address | Contents | Access after loading |
| --- | --- | --- |
| `0x80200000` | Mach-O header and load commands | Read and execute |
| `0x80201000` | ARM64 entry and constants | Read and execute |
| `0x80202000` | Eight initialized bytes and 4088 zero-filled bytes | Read and write |

After verifying ownership, the loader copies the segments, synchronizes caches and updates the identity mapping. It obtains a new memory map before exiting Boot Services. The post-exit probe validates the ADT and branches to the physical entry with x0 pointing to `boot_args`, x1 through x3 cleared, SP reset to `0x80400000` and interrupts masked. The machine stays at the incoming exception level.

The program checks its actual PC, registers, stack, code write protection, initialized data, zero fill, writable data and the root ADT compatibility string. It draws **MACH-O VM** and **ARM64 RUNNING** through the framebuffer and prints `Stallion payload verified at EL1` or `Stallion payload verified at EL2`. QMP checks the resulting screen. This exercises a diagnostic entry point. Booting XNU through this EFI path still requires support for its segment layout and CPU entry requirements.

The harness also retries stale map keys at both levels. Eight negative disks cover a missing image, truncation, excess bytes, wrong CPU, malformed command, overlapping segments, writable code and an invalid entry. All must stop before exit. A ninth disk changes the data sentinel and must reach the program's own `Payload data mismatch` check.

Inspect `build/bootshim/payload-el1.png`, `payload-el2.png`, `payload.log`, `payload/BOOTAA64.EFI` and `stallion.macho`. To replay the test, use the interactive loader command above with `payload.Image` and `payload-boot.img` in place of `loader.Image` and `loader-boot.img`.

## Exercise the VM

On Ubuntu with `qemu-system-arm` and `qemu-efi-aarch64` installed, build with `--mu` above and run `sh tests/uefi.sh`. The script stages both applications separately in a temporary read-only virtual ESP. It expects the defaults from QEMU 8.2 and Ubuntu AAVMF 2024.02. Set `AAVMF` to override the firmware path.

| Test | Expected result |
| --- | --- |
| `fixture.efi` | The test supplies the DSC values and a VM allocation to Mu's actual `GetFrameBufferInfos` and `SetFrameBufferModeDetails`. The validator accepts tight and padded rows, rejects a short range, overflow, bad base, incompatible formats, incomplete mode and Komodo geometry. |
| `probe.efi` with ramfb | Reports 800 × 600, stride 800 and format 1, then rejects this geometry. |
| `probe.efi` without GPU | Reports no suitable GOP. |

The fixture also verifies that a live QEMU loader allocation fails the EFI reservation check. Synthetic descriptors exercise full coverage, truncation, missing entries and overlaps. Separate address tests cover the DRAM hole, the upper boundary and CP exclusions.

The fixture substitutes the memory lookup and does not register the driver or drive a panel. The next physical milestone needs independent evidence for the bootloader's display reservation, pixel layout, DRAM banks and firmware carveouts. Android screen dimensions alone cannot supply them.
