"""Test the pinned Google GKI in QEMU virt with a disposable RAM-only initrd."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/ramoops"
GKI = "64b06bf6d4425ac8fafb6a9389c5a68d6abefc05f8bf855b620a5b5751cc0e72"


def extract(archive):
    if __package__:
        from . import boot_layout, firmware, review_image, stock
    else:
        import boot_layout, firmware, review_image, stock
    prefix = "stallion-" + boot_layout.BUILD.lower()
    with archive.open("rb") as handle:
        if firmware.digest(handle) != review_image.FACTORY:
            raise ValueError("unexpected Android 17 factory SHA-256")
        handle.seek(0)
        with zipfile.ZipFile(handle) as outer:
            entry = stock.unique(outer, f"{prefix}/image-{prefix}.zip", 6 << 30)
            with outer.open(entry) as stream, zipfile.ZipFile(stream) as images:
                data = images.read(stock.unique(images, "boot.img", 64 << 20))
    if hashlib.sha256(data).hexdigest() != review_image.BOOT:
        raise ValueError("expected pinned Stallion boot.img")
    info = boot_layout.inspect("boot.img", data)
    kernel = boot_layout.unpack_legacy(data[4096:4096 + info["kernel"]])
    if hashlib.sha256(kernel).hexdigest() != GKI:
        raise ValueError("unexpected GKI image")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "gki.Image").write_bytes(kernel)
    print("Verified factory, boot.img and GKI SHA-256", GKI)


def initrd(elf, *, proc=False):
    # newc, with device metadata in memory only. No host mknod or root access.
    entries = [("dev", 0o40755, 0, 0, b""), ("sys", 0o40755, 0, 0, b""),
               ("store", 0o40755, 0, 0, b""), ("dev/console", 0o20600, 5, 1, b""),
               ("dev/kmsg", 0o20600, 1, 11, b""), ("dev/ttyAMA0", 0o20600, 204, 64, b""),
               ("init", 0o100755, 0, 0, elf), ("TRAILER!!!", 0, 0, 0, b"")]
    if proc:
        entries.insert(0, ("proc", 0o40755, 0, 0, b""))
    return newc(entries)


def newc(entries):
    archive = bytearray()
    for ino, (name, mode, major, minor, body) in enumerate(entries, 1):
        fields = [ino, mode, 0, 0, 1, 0, len(body), 0, 0, major, minor, len(name)+1, 0]
        archive.extend(("070701" + "".join(f"{x:08x}" for x in fields) + name + "\0").encode())
        archive.extend(bytes(-len(archive) % 4))
        archive.extend(body)
        archive.extend(bytes(-len(archive) % 4))
    return archive


def prepare(tmp, vm, token):
    def run(cmd):
        subprocess.run(cmd, cwd=tmp, check=True, timeout=30)

    run(["clang", "--target=aarch64-linux-gnu", "-fuse-ld=lld", "-static", "-nostdlib",
         "-ffreestanding", "-fno-stack-protector", "-mgeneral-regs-only", "-Os",
         "-Wall", "-Wextra", "-Werror", f'-DVM_TOKEN="{token}"',
         ROOT / "tests/ramoops_init.c", "-o", "init"])
    (tmp / "initrd").write_bytes(initrd((tmp / "init").read_bytes()))
    run([*vm, "-machine", "virt,gic-version=3,dumpdtb=empty.dtb"])
    run(["fdtput", "-ts", "empty.dtb", "/", "ramoops-test", token])
    (tmp / "vm.dtb").write_bytes((tmp / "empty.dtb").read_bytes())
    add_backend(tmp / "vm.dtb")
    (tmp / "partial.dtb").write_bytes((tmp / "vm.dtb").read_bytes())
    run(["fdtput", "partial.dtb", "/", "console-only-test"])


def add_backend(dtb):
    def run(cmd):
        subprocess.run(cmd, check=True, timeout=30)

    parent = "/reserved-memory"
    # Synthetic address in QEMU virt RAM. Never load a Pixel DTB here.
    region = parent + "/ramoops@5c000000"
    run(["fdtput", "-cp", dtb, region])
    for path, key, values in [
        (parent, "#address-cells", ["2"]), (parent, "#size-cells", ["2"]), (parent, "ranges", []),
        (region, "reg", ["0", "5c000000", "0", "400000"]),
        (region, "console-size", ["200000"]), (region, "pmsg-size", ["200000"]),
    ]:
        run(["fdtput", "-tx", dtb, path, key, *values])
    run(["fdtput", "-ts", dtb, region, "compatible", "ramoops"])


def validate(text, expected, stage, backend):
    events = [s.strip() for s in text.splitlines(keepends=True) if s.startswith("VM ") and s.endswith("\n")]
    if "Kernel panic" in text:
        raise RuntimeError("guest panic")
    if len(events) <= stage:
        return None
    count = stage + 1
    registrations = text.count("pstore: Registered ramoops as persistent store backend")
    if (events != expected[:count] or text.count("Linux version ") != count or
            registrations != (count if backend else 0)):
        raise RuntimeError(f"unexpected markers or backend state: {events}")
    return events


def exercise(tmp, cmd, token, case):
    serial = tmp / (case + ".log")
    tree, expected = {
        "absent": ("empty.dtb", ["VM NO BACKEND"]),
        "cold": ("vm.dtb", ["VM WRITTEN " + token]),
        "warm": ("vm.dtb", ["VM WRITTEN " + token, "VM RECOVERED " + token]),
        "partial": ("partial.dtb", ["VM CONSOLE ONLY " + token, "VM FAIL missing pmsg"]),
    }[case]
    with subprocess.Popen([*cmd, "-dtb", tree, "-serial", "file:" + str(serial), "-qmp", "stdio"],
                          cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
        def send(command):
            vm.stdin.write((json.dumps({"execute": command}) + "\n").encode())
            vm.stdin.flush()

        try:
            send("qmp_capabilities")
            for stage in range(len(expected)):
                deadline = time.monotonic() + 25
                while True:
                    text = serial.read_text(errors="replace") if serial.exists() else ""
                    events = validate(text, expected, stage, case != "absent")
                    if vm.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError(f"{case}: guest stopped or timed out, see {OUT / serial.name}")
                    if events:
                        break
                    time.sleep(0.05)
                if stage+1 < len(expected):
                    send("system_reset")
            send("quit")
            replies, _ = vm.communicate(timeout=5)
            records = [json.loads(line) for line in replies.splitlines()]
            if (vm.returncode or any("error" in x for x in records) or
                    sum("return" in x for x in records) != len(expected)+1 or
                    sum(x.get("event") == "RESET" for x in records) != len(expected)-1):
                raise RuntimeError(f"{case}: unexpected QMP reset or response")
            final = validate(serial.read_text(errors="replace"), expected, len(expected)-1, case != "absent")
            if final != expected:
                raise RuntimeError(f"{case}: incomplete final transcript")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()
            if serial.exists():
                serial.replace(OUT / serial.name)
    print(case, events)
    return events


def test():
    kernel = OUT / "gki.Image"
    if hashlib.sha256(kernel.read_bytes()).hexdigest() != GKI:
        raise ValueError("expected the unmodified extracted Stallion GKI")
    report_path = OUT / "vm.json"
    report_path.write_text(json.dumps({"passed": False}) + "\n")
    vm = ["qemu-system-aarch64", "-cpu", "max", "-m", "512M", "-nodefaults",
          "-display", "none", "-monitor", "none", "-nic", "none"]
    token = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        tmp = Path(folder)
        prepare(tmp, vm, token)
        cmd = [*vm, "-machine", "virt,gic-version=3", "-kernel", kernel, "-initrd", "initrd",
               "-append", "console=ttyAMA0 earlycon=pl011,mmio32,0x9000000 panic=0 pci=off"]
        results = {case: exercise(tmp, cmd, token, case) for case in ("warm", "cold", "absent", "partial")}
    report = {"passed": True, "kernel_sha256": GKI, "machine": "QEMU virt", "cases": results,
              "log_sha256": {case: hashlib.sha256((OUT / (case+".log")).read_bytes()).hexdigest()
                             for case in results},
              "physical_retention_verified": False, "xnu_boot_tested": False}
    report_path.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--extract", type=Path, help="extract a digest-pinned local Google kernel")
    mode.add_argument("--test", action="store_true", help="exercise virtual RAM only")
    args = cli.parse_args()
    if args.extract:
        extract(args.extract)
    else:
        test()
