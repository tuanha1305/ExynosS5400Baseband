"""Feed selected ADT properties into the host SecureDT test double."""
from adt import MAX_TREE, PROFILES, RANGES, describe, parse
import struct


def write_fixture(out, source=None):
    lines = []
    for board in ("komodo", "stallion"):
        props = describe(board)
        compat = b"google," + board.encode("ascii") + b"\0google,zumapro\0"
        bus = {b"ranges": RANGES, b"#address-cells": struct.pack("<I", 2),
               b"#size-cells": struct.pack("<I", 2)}
        if source:
            with source.open("rb") as stream:
                tree = parse(stream.read(MAX_TREE + 1))
            actual = tree.props.get(b"compatible")
            if actual == compat:
                io = tree.children[b"arm-io"]
                node = io.children.get(b"s5400")
                if not node or not props.keys() <= node.props.keys():
                    raise ValueError("regenerate the S5400 tree with tools/adt.py")
                props = {key: node.props[key] for key in props}
                bus = {key: io.props[key] for key in bus}
                print(f"Testing {board} properties from {source}")
            elif actual not in (b"google,komodo\0google,zumapro\0", b"google,stallion\0google,zumapro\0"):
                raise ValueError("unsupported test tree")
        ident = int(PROFILES[board]["dtbo_id"], 16)
        for index, group in enumerate(({b"compatible": compat}, bus, props)):
            for key, value in group.items():
                if not 0 < len(value) <= 32:
                    raise ValueError("unexpected fixture property length")
                data = ", ".join(str(n) for n in value)
                lines.append(f'{{ {ident}, {index}, "{key.decode()}", {len(value)}, {{ {data} }} }},')
    (out / "adt_fixture.h").write_text("\n".join(lines) + "\n", encoding="ascii")
