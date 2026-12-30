"""Check the QEMU display independently of the guest's GOP readback."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

READY = "GOP 1080x2424 pitch 4352 verified"


def check_screen(ppm, el2, application=False, exited=False, payload=False):
    header = b"P6\n1080 2424\n255\n"
    if not ppm.startswith(header) or len(ppm) != len(header) + 1080 * 2424 * 3:
        raise ValueError("unexpected QEMU screen dimensions or format")
    pixels = memoryview(ppm)[len(header):]

    def check(x, y, color):
        offset = (1080 * y + x) * 3
        if pixels[offset:offset + 3].hex() != color:
            raise ValueError(f"unexpected scanout pixel at {x},{y}")

    check(88, 120, "61efd0")       # header
    if payload:
        check(190, 1336, "eaf5ff")  # second row of the M in MACH-O VM
        check(540, 1368, "eaf5ff")  # hyphen
        check(322, 1482, "61efd0")  # A in ARM64 RUNNING
        check(927, 1503, "09131f")
    elif exited:
        check(180, 1324, "eaf5ff")  # UEFI EXIT written after ExitBootServices
        check(927, 1503, "61efd0")  # end of the direct scanout indicator
        check(927, 1504, "09131f")
    elif application:
        check(180, 1324, "09131f")  # no driver title
        check(258, 1324, "eaf5ff")  # EFI APP
    check(976, 1734, "eaf5ff")    # EL digit
    check(966, 1734, "eaf5ff" if el2 else "09131f")
    check(1079, 2423, "09131f")
    for i, color in enumerate(("61efd0", "44bafa", "8b93ff", "e385bf", "ff8875", "ffd477")):
        check(84 + 152 * i, 2220, color)
        check(235 + 152 * i, 2283, color)


def capture(cmd, out, el2, *, ready=READY, guest="platform"):
    """Use a private QMP pipe and a fresh output directory on every boot."""
    with tempfile.TemporaryDirectory(dir=out) as folder:
        serial = Path(folder) / "serial"
        serial.touch()
        serial_arg = cmd.index("-serial") + 1
        args = [*cmd[:serial_arg], f"file:{serial}", *cmd[serial_arg + 1:], "-qmp", "stdio"]
        with subprocess.Popen(args, cwd=out, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            try:
                deadline = time.monotonic() + 6
                while ready.encode() not in serial.read_bytes():
                    if vm.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(f"screen did not start: {serial.read_bytes()!r}")
                    time.sleep(0.04)
                commands = [{"execute": "qmp_capabilities"}]
                for fmt in ("ppm", "png"):
                    commands.append({"execute": "screendump", "arguments": {
                        "filename": str(Path(folder) / f"screen.{fmt}"), "format": fmt}})
                commands.append({"execute": "quit"})
                request = "".join(json.dumps(c) + "\n" for c in commands).encode()
                responses, _ = vm.communicate(request, timeout=5)
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait()
        replies = [json.loads(line) for line in responses.splitlines()]
        if vm.returncode or sum("return" in reply for reply in replies) != len(commands):
            raise RuntimeError(f"QMP capture failed: {replies}")
        check_screen((Path(folder) / "screen.ppm").read_bytes(), el2,
                     application=guest == "bds", exited=guest == "loader", payload=guest == "payload")
        name = f"{guest}-el{2 if el2 else 1}.png"
        (Path(folder) / "screen.png").replace(out / name)
        return serial.read_bytes()
