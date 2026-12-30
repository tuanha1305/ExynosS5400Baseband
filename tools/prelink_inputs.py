"""Validate the pinned UniXNU 21H461 prelink report and its local output pair."""
import hashlib
import json
from pathlib import Path
import sys

ORIGINAL_SHA = "f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7"
TRUST_SHA = "7416ca4f8377146626bb284e2133c76bee6cb4e3ee0af5d648b186235a7323a7"
AMFI = "com.apple.driver.AppleMobileFileIntegrity"
REQUIRED = {AMFI, "com.apple.security.AppleImage4", "com.apple.kec.corecrypto",
            "com.apple.kext.CoreTrust", "com.apple.security.sandbox"}


def validate(record, data, trust):
    if hashlib.sha256(trust).hexdigest() != TRUST_SHA:
        raise ValueError("wrong 21H461 trust bundle")
    return validate_report(record, data)


def validate_report(record, data):
    if record.get("original_sha256") != ORIGINAL_SHA or record.get("page_size") != 4096:
        raise ValueError("unexpected kernelcache or page size")
    if (record.get("candidate_sha256") != hashlib.sha256(data).hexdigest()
            or record.get("candidate_bytes") != len(data)):
        raise ValueError("kernel does not match its prelink report")
    components = set(record["components"])
    if (not REQUIRED <= components or components != set(record["original_executable_sha256"])
            or record.get("images_modified") is not False or record.get("source_inputs_modified") is not False
            or len(record["sparse_index"]["headers"]) != len(components)):
        raise ValueError("missing component or inconsistent prelink provenance")
    if (record["slide"] != -0x1000000 or
            record["early_security_initializers"].get(AMFI) != 0xfffffff005ab4ae0 + record["slide"]):
        raise ValueError("expected the pinned 21H461 AMFI initializer")
    return len(components)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    count = validate(json.loads((folder / "kernel.json").read_bytes()),
                     (folder / "kernel.macho").read_bytes(), (folder / "TrustCache").read_bytes())
    print(f"Validated {count} components and the 21H461 trust bundle for QEMU")
