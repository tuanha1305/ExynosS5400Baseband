"""Run the synthetic S5400 fixture suite on an already running Android emulator."""
import argparse
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

from adt_fixture import write_fixture
from profiles import ROOT, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="ADB emulator serial, e.g. emulator-5554")
    parser.add_argument("--ndk", type=Path, default=os.environ.get("ANDROID_NDK_HOME"),
                        help="Android NDK directory (default ANDROID_NDK_HOME)")
    parser.add_argument("--adt", type=Path, help="test an augmented UniXNU tree")
    args = parser.parse_args()
    if not re.fullmatch(r"emulator-[0-9]+", args.serial):
        parser.error("use an emulator serial, not a physical device")
    if not args.ndk:
        parser.error("pass --ndk or set ANDROID_NDK_HOME")
    exe = "clang.exe" if os.name == "nt" else "clang"
    compilers = list((args.ndk / "toolchains/llvm/prebuilt").glob("*/bin/" + exe))
    if len(compilers) != 1:
        parser.error("expected one host Clang in the NDK")
    if (ROOT / "src/boards.inc").read_text() != render():
        sys.exit("stale board profiles")

    def adb(*command):
        result = subprocess.run(["adb", "-s", args.serial, *command], check=True,
                                stdout=subprocess.PIPE, text=True, timeout=45)
        return result.stdout.strip()

    def prop(name):
        return adb("shell", "getprop", name)

    if prop("ro.kernel.qemu") != "1":
        sys.exit("refusing to run outside an Android emulator")
    api = prop("ro.build.version.sdk")
    if not api.isdecimal() or int(api) < 28:
        sys.exit("Android API 28 or newer required")
    abis = prop("ro.product.cpu.abilist").split(",")
    print(f"AVD {prop('ro.product.device')} API {api}, supported ABIs {abis}")
    targets = {"x86_64": "x86_64", "arm64-v8a": "aarch64"}
    if not targets.keys() & set(abis):
        sys.exit("requires an x86_64 or arm64-v8a AVD")
    out = ROOT / "build/avd"
    out.mkdir(parents=True, exist_ok=True)
    write_fixture(out, args.adt)
    for abi, arch in targets.items():
        if abi not in abis:
            continue
        binary = out / ("s5400-" + abi)
        subprocess.run([str(compilers[0].resolve()), f"--target={arch}-linux-android28",
                        "-std=c11", "-Wall", "-Wextra", "-Wconversion", "-Werror",
                        "-O2", "-fsanitize=undefined", "-fsanitize-trap=undefined",
                        "-Iinclude", "-I", str(out), "src/boards.c", "src/probe.c", "src/fmt.c", "src/message.c",
                        "src/xnu.c", "src/rc.c", "src/boot.c", "src/pixel.c", "src/phy.c",
                        "src/adt.c", "src/tensor.c", "src/xnu_bus.c", "src/stallion.c", "tests/test.c",
                        "-o", binary], cwd=ROOT, check=True)
        remote = "/data/local/tmp/s5400-" + secrets.token_hex(8)
        print(f"Testing {abi} with synthetic PCIe and IPC fixtures")
        try:
            adb("push", str(binary), remote)
            adb("shell", "chmod", "700", remote)
            result = adb("shell", remote)
            print(result)
            for board in ("komodo", "stallion"):
                if not any(line.startswith(board + ":") and line.endswith("passed")
                           for line in result.splitlines()):
                    sys.exit("missing test result for " + board)
        finally:
            adb("shell", "rm", "-f", remote)


if __name__ == "__main__":
    main()
