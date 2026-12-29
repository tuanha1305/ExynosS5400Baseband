# UniXNU board integration

This is an offline preparation and read-only diagnostic path. The [komodo status record](https://unixnu.com/devices/komodo) tracks native Tensor platform bring-up. No XNU kernel or boot image is built here. The Pixel 10a still needs its own board tree and host.

## Generate an Apple device tree

The [reference generator](https://github.com/Trijal08/UniXNU-komodo/blob/70c3ed2402575c5049cd354e51b803b848b5f9f4/scripts/make-komodo-adt.py) supplies a raw komodo tree. Generate a fresh output before packaging, signing or passing it to a bootloader. The tool refuses to overwrite an existing file.

```sh
python ../UniXNU-komodo/scripts/make-komodo-adt.py --output build/komodo.adt --owned-memory-size 0x100000000 --ipad-identity
python tools/adt.py --board komodo build/komodo.adt build/komodo-s5400.adt
python tools/build.py test --adt build/komodo-s5400.adt
```

For stallion, use a native stallion ADT with root compatibility strings `google,stallion` and `google,zumapro`. The generator rejects a komodo tree for this target. Neither the generated properties nor a matching model name prove which Android overlay the physical phone selected.

The new disabled node at `/arm-io/s5400` describes the diagnostic interface. Its `reg` entries are ELBI and DBI offsets relative to the 256 MiB bus at 0x10000000. The CFG0 window is outside that bus and uses a separate physical address and length. The tool leaves existing children, RAM ownership, interrupts and power policy unchanged. It adds no DMA reservations. Validate the final DarwinBoot memory placement independently before considering any active boot.

## Call from the PCIe host

The [XNU adapter](../include/S5400Xnu.h) expects a live board driver. Call `s5400_xnu_inspect_pages` only after the host has verified the overlay identity, acquired the powered channel, established a stable route and guaranteed fault-free Device memory reads. Supply the virtual mappings and their actual physical addresses and lengths. Each needs at least 4096 accessible bytes.

| Page | AP physical address | Read purpose |
| --- | --- | --- |
| ELBI | 0x12100000 | Confirm L0 before downstream reads |
| DBI | 0x12400000 | Root bus and PCIe link capabilities |
| iATU region 0 | 0x12700000 | Confirm the outbound CFG0 translation |
| CFG0 | 0x40ffe000 | Read vendor, device and class |

The function checks `s5400-probe=1`, matches the ADT using SecureDT, validates all four pages and passes the resulting read-only host to the existing PCIe inspector. It cannot catch a bus exception. Use a fault-reporting callback if the board cannot guarantee safe reads. The host retains ownership throughout. A successful report identifies a Samsung candidate. No power, training, firmware loading or DMA is requested.

## Verify the integration offline

Use unmodified Apple [device_tree.c](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/gen/device_tree.c) and [device_tree.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-10063.141.1/pexpert/pexpert/device_tree.h) from xnu-10063.141.1. The host runner checks both SHA-256 digests and supplies temporary host definitions for kernel dependencies. Use trusted, locally generated trees only. The test uses Apple's lookup code with simulated PCIe registers.

```sh
python tools/xnu_reader.py --source ../xnu/pexpert/gen/device_tree.c --header ../xnu/pexpert/pexpert/device_tree.h --board komodo build/komodo-s5400.adt
python tools/build.py arm64 --link-test
python tools/build.py arm64e --link-test
```

The optional link tests use clang++, Darwin LLD and the iOS 17 deployment target used by the komodo link stub builder. The check dylib links a C++ caller and stand-ins for four kernel symbols. Only the production archive belongs in a board build. Confirm the kernel exports PE_parse_boot_argn, kprintf, SecureDTLookupEntry and SecureDTGetProperty and verify the target ABI. The link test does not establish kernel compatibility.

## Factory archive

For the stock Pixel 10a Android 16 build CP1A.260505.005, [Google's factory image listing](https://developers.google.com/android/images#stallion) provides the archive checksum. The local checker expects the observed radio version `g5400i-251201-260127-B-14784805`. Keep the original ZIP outside the repository.

```sh
python tools/firmware.py /path/to/stallion-factory.zip
```

The tool hashes the full archive before reading its directory. It checks for one matching radio image and streams it for a digest. It writes no image files. The exact archive layout still needs confirmation with the original ZIP. Tests use generated data. The tool does not authenticate individual boot stages or produce images for the boot API. Board-specific signature checks, compatibility and rollback policy remain mandatory.
