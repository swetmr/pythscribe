#!/usr/bin/env python3
"""A NUMERIC engine module keeps its bytes: the str machinery (`__strFinish`, the str helpers, the per-row reset,
`str_layout`) joins only a str plan, and nothing else reaches these modules unseen.

    python tests/pythscribe/data_engine/a4e_engine_identity.py [--pyths BIN] [--mutant one-byte] [--print]

Compiles every (kernel, engine spec) pair below (`pyths compile --target wasm --engine <spec>`) and compares the module's
digest with its pin. The compiler version in the module's `pyths.abi` section is blanked first (`versionless_digest`), so
a version bump alone changes no pin. The claim is "unchanged since the pin was made", nothing older; an intended change of
the engine is re-pinned in the change that makes it (`--print` writes the table).

Paired control, `--mutant one-byte`: one byte of ONE module's code differs, and exactly that module must be reported. The
run also FAILS if fewer than the listed pairs were compared.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO), str(REPO / "tests" / "pythscribe")]
from _abi_helpers import _sections, versionless_digest  # noqa: E402

SRC = '''\
import math


def dbl(x: float) -> float:
    return x * 2.0


def kind(x: float | None) -> int:
    return 2 if x is None else (1 if x != x else 0)


def sq(x: int) -> int:
    return x * x


def g(x: int) -> int | None:
    return None if x < 0 else x


def scale(x: int, k: int) -> int:
    return x * k


def pos(x: float) -> bool:
    return x > 1.0


def flag(x: bool) -> int:
    return 1 if x else 0


def clean_row(row) -> float | None:
    price = row["price"]
    qty = row["qty"]
    if qty is None or math.isnan(price) or price < 0.0:
        return None
    if qty <= 0:
        return 0.0
    return price * qty


def two(row) -> bool:
    return row["a"] == row["b"]
'''

PINS = {
    'dbl:float': 'c34c2e8edfd00a8fb0e452d3bb3e72d0b9c6497ab0820f4314205d83f81a7a53',
    'kind:float | None': 'ac91a44719d4a58a6c4d5d5fc2f5ad66630ee71b414cb754935447411f16f3b2',
    'kind:float': '3ffecfb89980defbbaa4f74b363eda5e9ff86738ebc8d2993d8948b8491c89ad',
    'sq:int': '5aa5c57045e99928240eae10491e47264c9d895a0f188d70a38d4a132cc6d179',
    'g:int': '37a0b686b0bf3ce2c56c6522f1282c37b2f33313710ec35a524e8c8f8572467a',
    'g:int | None': '41b64d4efa66d3317a0326fa0dcb3e0d236089f609264242e28b6671717194af',
    'scale:int;int': '00c89b3253db652cba551fab73a36765d15552e7d6e47ffb159041281ff086c3',
    'pos:float': '79f591f80d54f3251854ea901b2aa16a8f18be66188b314a278aec654ba975d7',
    'flag:bool | NA': 'fdc3a22f463d1f9c25ce4ddc6e88ad5167ae9dbd0f234597784dfcd8f5c484b1',
    'clean_row@row:row["price"]: float;row["qty"]: int | None': '6615c6fde0f89f06ed03384917d5d9f43bd34822dc603a3138fa3f0859f4151e',
    'two@row:row["a"]: int | None;row["b"]: int | None': '3195cc27c381ddf4916a155d307951578686e7469772caca3f64da5b96611bbd',
}
MUTATED = next(iter(PINS))


def compile_one(pyths: Path, src: Path, spec: str, out: Path) -> bytes | None:
    r = subprocess.run([str(pyths), "compile", str(src), "--target", "wasm", "--engine", spec, "-o",
                        str(out / "k.js"), "--quiet"], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"[a4e-engine-identity] {pyths.name} refused {spec!r}: {r.stderr.strip()[:200]}")
        return None
    return (out / "k.wasm").read_bytes()


def one_byte(module: bytes) -> bytes:
    """`module` with one byte in the middle of its code section changed, its length and every other byte kept."""
    start, end = next((ps, end) for sid, _, ps, end in _sections(module) if sid == 10)
    at = start + (end - start) // 2
    return module[:at] + bytes([module[at] ^ 1]) + module[at + 1:]


def problems(modules: dict[str, bytes | None], pins: dict[str, str]) -> list[str]:
    bad = [f"{spec!r}: did not compile" for spec in pins if modules.get(spec) is None]
    for spec, pin in pins.items():
        m = modules.get(spec)
        if m is not None and versionless_digest(m) != pin:
            bad.append(f"{spec!r}: engine module differs from its pin ({versionless_digest(m)}, {len(m)} B)")
    return bad


def compile_all(pyths: Path) -> dict[str, bytes | None]:
    out = {}
    with tempfile.TemporaryDirectory(prefix="a4e_ident_") as d:
        src = Path(d) / "k.ps"
        src.write_bytes(SRC.encode("utf-8"))      # LF on every host: the module embeds the source it read
        for i, spec in enumerate(PINS):
            o = Path(d) / f"o{i}"
            o.mkdir()
            out[spec] = compile_one(pyths, src, spec, o)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", type=Path,
                    default=REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    ap.add_argument("--mutant", choices=["one-byte"])
    ap.add_argument("--print", action="store_true", help="write the table of pins this compiler gives, compare nothing")
    a = ap.parse_args()
    modules = compile_all(a.pyths)
    if a.print:
        for spec, m in modules.items():
            print(f"    {spec!r}: {versionless_digest(m) if m else None!r},")
        return 0 if all(modules.values()) else 1
    if a.mutant and modules[MUTATED]:
        modules[MUTATED] = one_byte(modules[MUTATED])
    bad = problems(modules, PINS)
    for p in bad:
        print(f"[a4e-engine-identity] RED {p}")
    print(f"[a4e-engine-identity] {'GREEN' if not bad else 'RED'}: {len(modules)} modules, {len(bad)} problem(s)")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
