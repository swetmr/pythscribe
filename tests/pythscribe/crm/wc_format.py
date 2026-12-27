"""#534 C2: the parser of CORE-MATH's published worst-case files (`<f>.wc`) at the pin.

A row is one input (one-argument routines) or two comma-separated inputs (`pow`, `atan2`, `powf`), each a
C99 hex float or a special token (`+0`, `-0`, `+inf`, `-inf`, `+nan`, `-nan`, `+snan`, `-snan`, also
unsigned). `#` starts a comment; blank lines are skipped. Values are returned as raw bit patterns so a
signalling NaN or a signed zero is never normalised by a Python float conversion.
"""
from __future__ import annotations

import struct

_SPECIAL64 = {"0": 0x0, "inf": 0x7FF0000000000000, "nan": 0x7FF8000000000000, "snan": 0x7FF4000000000000}
_SPECIAL32 = {"0": 0x0, "inf": 0x7F800000, "nan": 0x7FC00000, "snan": 0x7FA00000}


def token_bits(tok: str, f32: bool = False) -> int:
    t = tok.strip()
    neg = t.startswith("-")
    body = t[1:] if t[:1] in "+-" else t
    sign = (1 << 31 if f32 else 1 << 63) if neg else 0
    table = _SPECIAL32 if f32 else _SPECIAL64
    if body.lower() in table:
        return table[body.lower()] | sign
    x = float.fromhex(t)
    if f32:
        # like the C harness's strtof: ONE round-to-nearest-even from the exact (double) value
        # (`0x1.fffffep-127` in powf.wc is a binary32 tie that rounds to 0x00800000)
        return struct.unpack("<I", struct.pack("<f", x))[0]
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def parse_wc(text: str, arity: int, f32: bool = False) -> list[tuple[int, ...]]:
    rows = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        toks = [x for x in line.replace(",", " ").split() if x]
        if len(toks) < arity:
            raise ValueError(f"malformed .wc row {line!r}")
        rows.append(tuple(token_bits(t, f32) for t in toks[:arity]))
    return rows
