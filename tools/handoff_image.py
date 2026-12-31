"""Local v4 size/roundtrip check for the stopped QEMU fixture. No device transport."""
import json
import struct

if __package__:
    from . import boot_layout, entry_handoff, entry_signal, first_entry, ramoops_vm, review_image
else:
    import boot_layout
    import entry_handoff
    import entry_signal
    import first_entry
    import ramoops_vm
    import review_image


def expected_results():
    results = {}
    for index in range(4):
        for case in (entry_handoff.CASES if index == 0 else ("stock", "synthetic")):
            board, layout = entry_handoff.CASES[case]
            stop = "review_stop" if case in ("synthetic", "moved") else "parked"
            for el in (1, 2):
                results[f"mp-{index}-{case}-el{el}"] = dict(checkpoint=stop, board=board, layout=layout)
    return results


def expected_audits():
    outcomes = {"stock": "stock", "synthetic": "modeled", "moved": "modeled",
                "abl-base": "rejected-abl", "abl-length": "rejected-abl", "abl-node": "rejected-abl"}
    return {f"mp-{i}-{case}": result for i in range(4) for case, result in outcomes.items()}


def validate(report, probe, image, trees):
    if (report.get("passed") is not True or report.get("kernel_entered") is not False or
            report.get("physical_boot_ready") is not False or report.get("cases") != expected_results() or
            report.get("host_tree_audit") != expected_audits() or
            report.get("kernel_sha256") != ramoops_vm.GKI or report.get("stock_inputs") != trees or
            len(set(trees)) != 4 or report.get("fixture_bytes") != len(image) or
            report.get("probe_sha256") != review_image.sha(probe) or
            report.get("fixture_sha256") != review_image.sha(image)):
        raise ValueError("missing or inconsistent stopped handoff evidence")


def encode(image):
    import lz4.block
    if image[56:60] != b"QEMU" or not 64 <= len(image) <= 64 << 20:
        raise ValueError("offline QEMU payload required")
    compressed = bytearray(boot_layout.LZ4_LEGACY)
    for offset in range(0, len(image), 8 << 20):
        block = lz4.block.compress(image[offset:offset + (8 << 20)], store_size=False)
        compressed.extend(struct.pack("<I", len(block)))
        compressed.extend(block)
    header = struct.pack("<8s4I16xI", b"ANDROID!", len(compressed), 0, 0, boot_layout.HEADER, 4)
    return header.ljust(boot_layout.PAGE, b"\0") + compressed.ljust(boot_layout.align(len(compressed)), b"\0")


def decode_vm(data, image):
    """Return the bytes decoded from the unsigned, QEMU-tagged v4 fixture."""
    fields = boot_layout.header(data)
    end = boot_layout.PAGE + fields["kernel"]
    if (len(data) != fields["end"] or len(data) > 64 << 20 or not 64 <= len(image) <= 64 << 20 or
            fields["ramdisk"] or fields["signature"] or
            any(data[12:20]) or any(data[44:boot_layout.PAGE]) or any(data[end:]) or
            image[56:60] != b"QEMU"):
        raise ValueError("invalid VM v4 framing")
    decoded = boot_layout.unpack_legacy(data[boot_layout.PAGE:end], len(image))
    if decoded != image:
        raise ValueError("invalid VM v4 roundtrip")
    return fields, decoded


def check(data, image):
    return decode_vm(data, image)[0]


def package():
    folder = entry_handoff.OUT
    record = folder / "format.json"
    record.write_text('{"passed":false,"physical_boot_ready":false}\n')
    report = json.loads((folder / "handoff.json").read_text())
    probe = (folder / "review-probe.bin").read_bytes()
    image = entry_signal.bundle(probe, (ramoops_vm.OUT / "gki.Image").read_bytes())
    trees = [review_image.sha((first_entry.OUT / f"inputs/mp-{i}.dtb").read_bytes()) for i in range(4)]
    validate(report, probe, image, trees)
    control = first_entry.OUT / ("stock-" + boot_layout.BUILD.lower() + "-boot.img")
    stock = review_image.check_stock(control)
    data = encode(image)
    if len(data) > stock["bytes"]:
        raise ValueError("larger than pinned stock boot partition")
    fields = check(data, image)
    path = folder / "OFFLINE-ONLY-review.v4"
    path.write_bytes(data)
    if path.read_bytes() != data:
        raise ValueError("VM v4 readback failed")
    result = dict(passed=True, name=path.name, sha256=review_image.sha(data), bytes=len(data),
                  fixture_sha256=report["fixture_sha256"], layout=fields, stock_bytes=stock["bytes"],
                  qemu_only=True, kernel_entered=False, physical_boot_ready=False,
                  absent=["Linux Image magic on diagnostic", "AVB footer", "GKI signature region"])
    record.write_text(json.dumps(result, indent=2) + "\n")
    print("Offline QEMU format only", len(data), result["sha256"])


if __name__ == "__main__":
    package()
