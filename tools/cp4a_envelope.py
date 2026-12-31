"""Offline CP4A boot file and ABL size checks. Never issues device commands."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
from types import SimpleNamespace

from . import boot_layout, cp4a, cp4a_placement, cp4a_recovery, cp4a_surface
from . import inventory, review_image

AVBTOOL = "e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b"
CHAINS = {"boot": 2, "init_boot": 4}
DIRECT = ("vendor_boot", "vendor_kernel_boot", "dtbo")


def load_avbtool(path):
    """Use the reviewed upstream AOSP implementation, never an arbitrary local module."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1 << 20:
        raise ValueError("invalid AOSP tool")
    source = inventory.checked(path, AVBTOOL)
    with tempfile.TemporaryDirectory() as tmp:
        verified = Path(tmp) / "avbtool.py"
        verified.write_bytes(source)
        return SimpleNamespace(**runpy.run_path(str(verified)))


def unique(items):
    if len(items) != 1:
        raise ValueError("missing or duplicate AVB descriptor")
    return items[0]


def metadata(avb, data, start, end, *, signed=True):
    if not 0 <= start <= end - 256 or end > len(data) or data[start:start+4] != b"AVB0":
        raise ValueError("invalid VBMeta extent")
    h = avb.AvbVBMetaHeader(data[start:start+256])
    aux = start + 256 + h.authentication_data_block_size
    stop = aux + h.auxiliary_data_block_size
    if (stop > end or aux % 64 or stop % 64 or h.flags or h.algorithm_type != (2 if signed else 0) or
            h.descriptors_offset + h.descriptors_size > h.auxiliary_data_block_size or
            h.public_key_offset + h.public_key_size > h.auxiliary_data_block_size):
        raise ValueError("inconsistent CP4A VBMeta header")
    if signed and not avb.verify_vbmeta_signature(h, data[start:stop]):
        raise ValueError("invalid stock VBMeta signature")
    key = data[aux + h.public_key_offset:aux + h.public_key_offset + h.public_key_size]
    if bool(key) != signed:
        raise ValueError("unexpected VBMeta key")
    pos = aux + h.descriptors_offset
    return stop, key, avb.parse_descriptors(data[pos:pos + h.descriptors_size])


def payload(desc, name, data):
    if (desc.partition_name != name or desc.image_size != len(data) or desc.flags or
            desc.hash_algorithm != "sha256" or len(desc.digest) != 32):
        raise ValueError("wrong AVB hash scope")
    digest = hashlib.sha256(desc.salt)
    digest.update(data)
    if digest.digest() != desc.digest:
        raise ValueError("stock payload digest mismatch")


def signed_parts(avb, boot, fields):
    """Walk the two independent GKI certificates inside the outer boot hash."""
    offset = fields["end"]
    end = fields["original_bytes"]
    if (fields["signature"] or end != offset + 16384 or fields["ramdisk"] or
            boot_layout.PAGE + fields["kernel"] > offset or any(boot[4096+fields["kernel"]:offset])):
        raise ValueError("unexpected split boot envelope")
    scopes = {"boot": boot[:offset], "generic_kernel": boot[4096:4096+fields["kernel"]]}
    for name, covered in scopes.items():
        offset, _, items = metadata(avb, boot, offset, end)
        descriptor = unique([d for d in items if isinstance(d, avb.AvbHashDescriptor)])
        payload(descriptor, name, covered)
    if any(boot[offset:end]):
        raise ValueError("unexpected GKI certificate trailer")
    return {name: len(data) for name, data in scopes.items()}


def partition(avb, root, name, data, original):
    before, start, size = struct.unpack_from(">QQQ", data, len(data) - 52)
    if (before != original or start != boot_layout.align(original) or
            start+size > len(data)-64 or any(data[original:start]) or any(data[start+size:-64])):
        raise ValueError("inconsistent partition padding")
    end, key, items = metadata(avb, data, start, start+size, signed=name in CHAINS)
    if end != start + size:
        raise ValueError("VBMeta size differs from footer")
    desc = unique([d for d in items if isinstance(d, avb.AvbHashDescriptor)])
    if name in CHAINS:
        link = unique([d for d in root if isinstance(d, avb.AvbChainPartitionDescriptor)
                       and d.partition_name == name])
        if link.public_key != key or link.rollback_index_location != CHAINS[name]:
            raise ValueError("stock partition differs from chain descriptor")
    else:
        top = unique([d for d in root if isinstance(d, avb.AvbHashDescriptor) and d.partition_name == name])
        if top.encode() != desc.encode():
            raise ValueError("partition descriptor differs from signed root")
    payload(desc, name, memoryview(data)[:original])


def stock(folder, avb):
    def read(name):
        file = folder / (name + ".img")
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 64 << 20:
            raise ValueError("invalid stock input")
        return inventory.checked(file, cp4a_recovery.IMAGES[file.name])

    data = read("vbmeta")
    end, _, root = metadata(avb, data, 0, len(data))
    if any(data[end:]):
        raise ValueError("unexpected root padding")
    sizes = {}
    for name in (*CHAINS, *DIRECT):
        data = read(name)
        fields = boot_layout.inspect(name + ".img", data)
        sizes[name] = fields["original_bytes"]
        partition(avb, root, name, data, sizes[name])
        if name == "boot":
            scopes = signed_parts(avb, data, fields)
            raw = boot_layout.unpack_legacy(data[4096:4096 + fields["kernel"]])
            cp4a_placement.image_layout(raw)
            boot = fields
    return dict(gki_signed_bytes=scopes, avb_covered_bytes=sizes, signed_vbmeta_blocks=1+len(CHAINS)+len(scopes),
                direct_root_hashes=len(DIRECT), factory_partition_bytes=boot["bytes"],
                decoded_bytes=boot["image_bytes"], memory_bytes=boot["memory_bytes"])


def kernel_limit(abl):
    """Bound only the nonzero, zero-text-offset ARM64 Image path of this ABL."""
    op, imm, wide, mem = cp4a_surface.decoder_for(abl)
    limit = wide(0xf0804, 0xf0808) - 1
    if (mem(0xf07ec, "ldr") != 56 or wide(0xf07f0, 0xf07f4) != int.from_bytes(b"ARM\x64", "little")
            or op(0xf07f8, "cmp").op_str != "w8, w9" or imm(0xf07fc, "b.ne") != 0xf0828
            or mem(0xf0800, "ldr") != 16 or op(0xf080c, "cmp").op_str != "x8, x9"
            or imm(0xf0810, "b.lo") != 0xf0870 or imm(0xf0870, "cbz") != 0xf08a4
            or mem(0xf0874, "ldr") != 8 or imm(0xf087c, "cbz") != 0xf090c
            or limit != imm(0xf08b0, "mov") or limit != 192 << 20):
        raise ValueError("different ARM64 Image size check")
    return limit


def fits(decoded, declared, limit):
    return all(type(n) is int for n in (decoded, declared, limit)) and 64 <= decoded <= declared <= limit


def offline_sample(folder):
    def bounded(name):
        path = folder / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 1 << 20:
            raise ValueError("invalid offline sample")
        return path

    record = json.loads(bounded("review.json").read_bytes())
    flags = ("signed", "kernel_included", "physical_boot_ready", "device_transport", "placement_verified")
    if record.get("build") != cp4a.BUILD or any(record.get(k) is not False for k in flags):
        raise ValueError("different offline review profile")
    digests = record["sha256"]
    name = "OFFLINE-ONLY-cp4a-v4.img"
    raw = inventory.checked(bounded("entry.Image"), digests["entry.Image"])
    data = inventory.checked(bounded(name), digests[name])
    if record["entry"]["sha256"] != digests["entry.Image"] or review_image.check(data, raw) != record["layout"]:
        raise ValueError("offline sample differs from review")
    return raw, data


def review(archive, library, folder, avbtool, sample):
    limit = kernel_limit(cp4a_surface.factory_abl(archive, library))
    result = stock(folder, load_avbtool(avbtool))
    if not fits(result["decoded_bytes"], result["memory_bytes"], limit):
        raise ValueError("stock Image outside reviewed bound")
    raw, data = offline_sample(sample)
    info = boot_layout.arm64(raw)
    if not fits(len(raw), info["memory_bytes"], limit) or len(data) > result["factory_partition_bytes"]:
        raise ValueError("offline size comparison failed")
    return dict(build=cp4a.BUILD, passed=True, stock=result, arm64_image_limit=limit,
                offline_sample_bytes=len(data), offline_sample_sha256=review_image.sha(data),
                offline_sample_signed=False, offline_sample_size_only=True, device_download_limit=None,
                custom_transport_verified=False, writable_memory_verified=False, physical_boot_ready=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--libfdt", default="libfdt.so.1")
    parser.add_argument("--recovery", type=Path, default=cp4a_recovery.OUT)
    parser.add_argument("--avbtool", type=Path, required=True)
    args = parser.parse_args()
    output = cp4a.OUT / "envelope" / "result.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b'{"passed": false, "physical_boot_ready": false}\n')
    result = review(args.archive, args.libfdt, args.recovery, args.avbtool, cp4a.OUT)
    output.write_bytes((json.dumps(result, indent=2) + "\n").encode())
    print(json.dumps(result, indent=2))
