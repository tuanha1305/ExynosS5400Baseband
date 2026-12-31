"""Compare local observations with stock and offline artifacts. No USB access."""
import json
import re

if __package__:
    from . import boot_layout, bootloader, review_image
else:
    import boot_layout
    import bootloader
    import review_image


PARTITIONS = ("boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "dtbo")


def compare(values, android, stock, image_bytes):
    """Only accept the locked production baseline. Never infer boot support."""
    slot = values.get("current-slot")
    if slot not in ("a", "b"):
        raise ValueError("missing or invalid slot")
    if (android["board"] != "stallion" or android["build"] != boot_layout.BUILD or
            android["bootloader"] != boot_layout.BOOTLOADER or android["properties"] != {
                "slot_suffix": "_" + slot, "flash.locked": "1", "verifiedbootstate": "green"}):
        raise ValueError("Android baseline or slot mismatch")
    if (stock["factory_sha256"] != review_image.FACTORY or
            stock["bootloader"] != boot_layout.BOOTLOADER or
            stock["bootloader_package"]["image_sha256"] != bootloader.IMAGE_SHA or
            stock["boot_layout"]["boot.img"]["sha256"] != review_image.BOOT):
        raise ValueError("factory report mismatch")
    required = {
        "product": "stallion", "version-bootloader": boot_layout.BOOTLOADER,
        "is-userspace": "no", "secure": "yes", "unlocked": "no", "slot-count": "2",
        "has-slot:boot": "yes", f"slot-successful:{slot}": "yes", f"slot-unbootable:{slot}": "no",
    }
    sizes = {name: f"partition-size:{name}_{slot}" for name in PARTITIONS}
    keys = set(required) | set(sizes.values()) | {"current-slot", "get_unlock_ability", "max-download-size"}
    if (set(values) != keys or
            any(values.get(k) != v for k, v in required.items()) or
            values["get_unlock_ability"] not in ("0", "1")):
        raise ValueError("unexpected bootloader observation")

    def size(key):
        raw = values[key]
        if not isinstance(raw, str) or not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", raw) or not int(raw, 16):
            raise ValueError("invalid size")
        return int(raw, 16)

    for name, key in sizes.items():
        if size(key) != stock["boot_layout"][name + ".img"]["bytes"]:
            raise ValueError("active partition extent differs from factory file")
    if not 0 < image_bytes <= min(size("max-download-size"), size(sizes["boot"])):
        raise ValueError("diagnostic outside reported size limits")
    return {"matching_partition_sizes": len(sizes), "within_reported_size_limits": True,
            "temporary_boot": "unverified", "physical_boot_ready": False}


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def read_local():
    folder = review_image.OUT

    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)

    data = (folder / "OFFLINE-ONLY-stallion-v4.img").read_bytes()
    raw = (folder / "entry.Image").read_bytes()
    report = read("offline.json")
    if (report["physical_boot_ready"] is not False or report["sha256"] != review_image.sha(data) or
            report["bytes"] != len(data) or report["entry"]["sha256"] != review_image.sha(raw) or
            report["layout"] != review_image.check(data, raw)):
        raise ValueError("offline diagnostic mismatch")
    return compare(read("fastboot-observation.json"), read("usb-review.json"),
                   read("../uefi/stock-boot.json"), len(data))


if __name__ == "__main__":
    try:
        print(json.dumps(read_local(), indent=2))
    except (OSError, KeyError, TypeError, ValueError):
        raise SystemExit("Local evidence missing, invalid or inconsistent. Stop hardware review.") from None
