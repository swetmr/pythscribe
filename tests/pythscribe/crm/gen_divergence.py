"""#534 C2 (requirements §4.6, P-C5): the per-platform CPython divergence list over the frozen corpus.

    py -3.14 tests/pythscribe/crm/gen_divergence.py [--write | --check]

Run under the pinned PYTHS_ORACLE_PYTHON (3.14.7). A row is listed iff this CPython's outcome for the
Python expression differs from pythscribe's (the CR result composed with the raising cells), with
`kind` in {value, error-occurrence, error-kind}; NaN results compare by class. The list is EXACT:
`--check` recomputes it and is RED on any added or vanished row, and on a platform with no list.
"""
from __future__ import annotations

import gzip
import json
import platform
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import corpus_io  # noqa: E402
import py_outcomes as po  # noqa: E402

CORPUS = HERE / "corpus"
OUT_DIR = HERE / "cpython_divergence"
FUNCS = ["exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow"]


def platform_key() -> str:
    if sys.platform == "win32":
        libm = "win-ucrt"
    elif sys.platform == "darwin":
        libm = "macos-libm"
    else:
        # E2.3 (plan Q1 (b)): the list is exact for ONE C library build, so its version is in the key: another
        # glibc reports "no committed list" (loud) instead of comparing against a list it does not match
        name, ver = platform.libc_ver()
        libm = "linux-" + ((name or "libc") + ver)
    return f"{libm}-cpython{platform.python_version()}"


def fmt_out(o) -> str:
    return "%016x" % o[1] if o[0] == "value" else (o[1] if o[0] == "raise" else "complex")


def compute() -> list[dict]:
    rows = []
    for fn in FUNCS:
        c = corpus_io.read(CORPUS / f"{fn}.crmc.gz")
        for tier, trows in c["tiers"].items():
            for flags, args, cr in trows:
                for op in po.OPS[fn]:
                    cp = po.cpython_outcome(op, flags, args)
                    ref = po.cr_outcome(op, args, cr)
                    if not po.same(cp, ref):
                        rows.append({"op": op, "int_base": bool(flags & 1), "args": ["%016x" % a for a in args],
                                     "cpython": fmt_out(cp), "cr": fmt_out(ref), "kind": po.kind(cp, ref), "tier": tier})
    rows.sort(key=lambda r: (r["op"], r["args"], r["int_base"]))
    # a row key is (op, int_base, args); the same input in two tiers is one row
    out, seen = [], set()
    for r in rows:
        k = (r["op"], r["int_base"], tuple(r["args"]))
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


COLS = ("op", "int_base", "args", "cpython", "cr", "kind", "tier")


def encode(rows: list[dict]) -> bytes:
    """The committed list: gzip (mtime 0) of a header comment + one TSV line per row (176k rows on UCRT:
    a JSON document was 36 MB)."""
    head = ("# #534 CPython divergence list, platform " + platform_key() + ", python " + sys.version.split()[0] + "\n"
            "# rows where THIS CPython differs from pythscribe (the correctly rounded value composed with the raising\n"
            "# cells); every pythscribe backend returns the CR outcome here; the pip mode='python' / OD1 fallback\n"
            "# and the publish-gate fallback (crm-publish-gate-red) return this CPython's own value (U8).\n"
            "# EXACT OVER THE CORPUS only (P-C5): outside it, CR != this platform's libm is licensed in general --\n"
            "# an unlisted input can differ too, and pythscribe returns the CR value there. The raise / complex outcomes\n"
            "# (error-occurrence, error-kind) need #493a raising cells: until they land, pip returns the raw IEEE\n"
            "# value on those rows (ratchet_493a_error_occurrence.json, owner #493a). Columns: " + "\t".join(COLS) + "\n")
    lines = ["\t".join([r["op"], "1" if r["int_base"] else "0", ",".join(r["args"]), r["cpython"], r["cr"], r["kind"], r["tier"]])
             for r in rows]
    return gzip.compress((head + "\n".join(lines) + "\n").encode(), compresslevel=9, mtime=0)


def decode(data: bytes) -> list[dict]:
    out = []
    for ln in gzip.decompress(data).decode().splitlines():
        if not ln or ln.startswith("#"):
            continue
        op, ib, args, cp, cr, kind, tier = ln.split("\t")
        out.append({"op": op, "int_base": ib == "1", "args": args.split(","), "cpython": cp, "cr": cr, "kind": kind, "tier": tier})
    return out


def list_path(key: str | None = None) -> Path:
    return OUT_DIR / f"{key or platform_key()}.tsv.gz"


def row_key(r: dict) -> tuple:
    return (r["op"], r["int_base"], tuple(r["args"]), r["cpython"], r["cr"], r["kind"])


def check_rows(have: list[dict], rows: list[dict]) -> list[str]:
    a, b = {row_key(r) for r in have}, {row_key(r) for r in rows}
    out = [f"NEW {r}" for r in sorted(b - a)] + [f"VANISHED {r}" for r in sorted(a - b)]
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    rows = compute()
    path = list_path()
    if "--write" in argv:
        OUT_DIR.mkdir(exist_ok=True)
        path.write_bytes(encode(rows))
        print(f"gen_divergence: wrote {path.name}: {len(rows)} rows")
        return 0
    if not path.is_file():
        print(f"cpython-divergence: RED -- no committed list for platform {platform_key()}", file=sys.stderr)
        return 1
    bad = check_rows(decode(path.read_bytes()), rows)
    if bad:
        print(f"cpython-divergence: RED -- {len(bad)} row(s) differ from the committed list", file=sys.stderr)
        for x in bad[:20]:
            print("  " + x, file=sys.stderr)
        return 1
    print(f"cpython-divergence: OK -- {len(rows)} rows, exactly the committed list ({path.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
