"""#534 C2: the frozen corpus file format (`corpus/<f>.crmc.gz`) -- columnar, little-endian, gzip.

    gzip( b"CRMC1\\n" + header_json + b"\\n" + per tier: flags[n] (u8) + arg_0[n] ... + expected[n] )

`header_json` = {"f": routine, "w": 64|32, "arity": k, "tiers": [[name, n], ...]}; every value is a raw
bit pattern (u64 for binary64, u32 for binary32), so signed zeros and NaN payloads round-trip exactly.
`flags` bit 0: the first argument is a Python `int` at the Python level (the D5p `2 ** -1075.0` rows).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import struct
from pathlib import Path

MAGIC = b"CRMC1\n"


def write(path: Path, f: str, w: int, arity: int, tiers: dict[str, list[tuple[int, tuple[int, ...], int]]]) -> None:
    """tiers: {name: [(flags, args, expected), ...]} in tier order."""
    code = "<Q" if w == 64 else "<I"
    hdr = {"f": f, "w": w, "arity": arity, "tiers": [[k, len(v)] for k, v in tiers.items()]}
    out = [MAGIC, json.dumps(hdr, separators=(",", ":")).encode(), b"\n"]
    for rows in tiers.values():
        out.append(bytes(r[0] for r in rows))
        for a in range(arity):
            out.append(b"".join(struct.pack(code, r[1][a]) for r in rows))
        out.append(b"".join(struct.pack(code, r[2]) for r in rows))
    raw = b"".join(out)
    # mtime=0 and no file name: the gzip bytes are a pure function of the content (reproducible)
    path.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))


def read(path: Path) -> dict:
    raw = gzip.decompress(Path(path).read_bytes())
    if not raw.startswith(MAGIC):
        raise ValueError(f"{path}: not a CRMC1 corpus file")
    nl = raw.index(b"\n", len(MAGIC))
    hdr = json.loads(raw[len(MAGIC):nl])
    w, arity = hdr["w"], hdr["arity"]
    sz = 8 if w == 64 else 4
    code = "<Q" if w == 64 else "<I"
    pos = nl + 1
    tiers = {}
    for name, n in hdr["tiers"]:
        flags = list(raw[pos:pos + n])
        pos += n
        cols = []
        for _ in range(arity + 1):
            cols.append([x[0] for x in struct.iter_unpack(code, raw[pos:pos + n * sz])])
            pos += n * sz
        tiers[name] = [(flags[i], tuple(c[i] for c in cols[:arity]), cols[arity][i]) for i in range(n)]
    if pos != len(raw):
        raise ValueError(f"{path}: {len(raw) - pos} trailing bytes")
    return {"f": hdr["f"], "w": w, "arity": arity, "tiers": tiers}


def result_digest(results, w: int) -> str:
    """sha256 of the result bits in corpus order (the `.wc` digest of plan C2)."""
    code = "<Q" if w == 64 else "<I"
    h = hashlib.sha256()
    for r in results:
        h.update(struct.pack(code, r))
    return h.hexdigest()
