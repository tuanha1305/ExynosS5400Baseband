"""Compare UART0 descriptions without opening a serial device or logging boot arguments."""
import re

NODE = "/uart@10870000"
PLATFORM = "/sys/bus/platform/devices/10870000.uart"
TTY = "ttySAC0"
EARLY = "exynos4210,mmio32,0x10870000"


def arguments(text):
    """Keep only known console settings, in order, including duplicates."""
    allowed = {"earlycon": (EARLY, "exynos4210,0x10870000"),
               "console": ("ttySAC0,115200n8", "ttySAC0,115200", TTY, "ttynull", "null"),
               "androidboot.console": (TTY,), "tcpci_max77759.conf_sbu": ("0", "1", "Y", "N")}
    result = {key: [] for key in allowed}
    for token in text.split():
        if token == "--":
            break
        key, _, value = token.partition("=")
        if key in allowed:
            result[key].append(value if value in allowed[key] else "other")
    return result


def stock_tree(tree):
    # stallion.validate has already checked MMIO, access width, status and SPI.
    if (tree.text("/aliases", "uart0") != NODE or
            tree.prop(NODE, "samsung,dbg-uart-ch") != b"" or
            tree.cell(NODE, "samsung,dbg-uart-baud") != 115200 or
            tree.cell(NODE, "samsung,dbg-word-len") != 8 or
            tree.cell(NODE, "samsung,fifo-size") != 256):
        raise ValueError("unexpected Stallion UART0 debug profile")
    args = arguments(tree.text("/chosen", "bootargs"))
    if args["earlycon"] != [EARLY] or args["console"] != ["ttySAC0,115200n8"]:
        raise ValueError("unexpected stock DT console selection")
    return dict(baud=115200, data_bits=8, fifo_bytes=256, bootargs=args)


def android(read):
    links = {
        PLATFORM + "/of_node": "/sys/firmware/devicetree/base" + NODE,
        PLATFORM + "/driver": "/sys/bus/platform/drivers/exynos-uart",
        PLATFORM + "/driver/module": "/sys/module/exynos_tty",
        "/sys/class/tty/" + TTY + "/device": "/sys/devices/platform/10870000.uart",
    }
    for path, expected in links.items():
        if read("readlink", "-f", path) != expected:
            raise ValueError("unexpected UART0 binding")
    if read("ls", "-1", PLATFORM + "/tty").splitlines() != [TTY]:
        raise ValueError("ambiguous UART0 TTY")
    flag = read("getprop", "ro.boot.serialconsole")
    args = arguments(read("cat", "/proc/cmdline"))
    consoles = []
    for line in read("cat", "/proc/consoles").splitlines():
        # Consoles without a character device omit the major:minor pair.
        match = re.fullmatch(r"(\S+)\s+[R-][W-][U-]\s+\(([^)]*)\)(?:\s+\d+:\d+)?", line.rstrip())
        if not match:
            raise ValueError("unrecognized kernel console record")
        if "E" in match[2]:
            consoles.append(match[1] if match[1] in (TTY, "ttynull0") else "other")
    return {"tty": TTY, "bindings_match": True, "bootargs": args,
            "serialconsole": flag if flag in ("0", "1") else "unknown",
            "enabled_consoles": consoles,
            "tty_enabled": TTY in consoles if consoles else None,
            "external_capture_verified": False}
