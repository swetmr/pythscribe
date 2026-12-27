#!/usr/bin/env python3
"""MU3 3.1 / 3.2 differential (spec 25-09-26-lib-full-unicode-strings, V-U11, V-U12). Run by the pinned oracle:

    py -3.14 tests/pythscribe/strings/_mu3.py --pyths <test-faults pyths> [--fault F] [--seed N] [--scale K] [--poison]
        [--wasmtime-from <dir holding the wasmtime package>]

The interpreter running this file IS the oracle (CPython 3.14.7, exec of the kernels' own source). Each kernel is
compiled by `pyths --test-fault ucd_arms_live compile --emit-placeholders` (the arms sit behind the ONE switch
`str_binder::UCD_ARMS_LIVE` until 3.3 + 3.5 land), the module runs on wasmtime, and every `pythscribe:crm.ucd_<entry>`
placeholder forwards to the REAL committed `ucd` unit instantiated on the kernel's own memory. That forwarding stands
in for the splice (plan 3.3, out of this milestone); the code and the memory are the shipped ones.

Output: one JSON object on stdout {verdict, rows, kernels, mismatches, by_kernel}. Exit 0 GREEN, 1 RED, 2 a
prerequisite is missing. INTEGRITY: rows generated == rows compared.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BLOB = REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "blob" / "ucd.wasm"
EXPECTED_ORACLE = (3, 14, 7)

PREDICATES = ("isalpha", "isdigit", "isdecimal", "isnumeric", "isalnum", "isspace", "isupper", "islower", "istitle",
              "isprintable", "isidentifier")
CASES = ("lower", "upper", "casefold", "title", "capitalize", "swapcase")


def kernels() -> list[tuple[str, str, str, str]]:
    """(name, params, return type, body): valid `.ps` and valid Python; no name is an HTML tag."""
    out = [(f"k_{m}", "word: str", "bool", f"return word.{m}()") for m in PREDICATES]
    out += [(f"k_{m}", "word: str", "str", f"return word.{m}()") for m in CASES]
    out += [(f"k_{m}", "word: str", "str", f"return word.{m}()") for m in ("strip", "lstrip", "rstrip")]
    out += [
        ("k_strip_none", "word: str", "str", "return word.strip(None)"),
        ("k_split", "word: str", "str", 'return "|".join(word.split())'),
        ("k_split_none", "word: str", "str", 'return "|".join(word.split(None))'),
        ("k_split_m", "word: str, cnt: int", "str", 'return "|".join(word.split(None, cnt))'),
        ("k_split_kw", "word: str, cnt: int", "str", 'return "|".join(word.split(maxsplit=cnt))'),
        ("k_rsplit", "word: str", "str", 'return "|".join(word.rsplit())'),
        ("k_rsplit_m", "word: str, cnt: int", "str", 'return "|".join(word.rsplit(None, cnt))'),
        ("k_split_len", "word: str", "int", "return len(word.split())"),
        ("k_lines", "word: str", "str", 'return "|".join(word.splitlines())'),
        ("k_lines_keep", "word: str", "str", 'return "|".join(word.splitlines(True))'),
        ("k_lines_kw", "word: str, cnt: int", "str", 'return "|".join(word.splitlines(keepends=cnt))'),
        ("k_repr", "word: str", "str", "return repr(word)"),
        ("k_frepr", "word: str", "str", 'return f"<{word!r}>"'),
        ("k_tr_dict", "word: str", "str", "return word.translate(str.maketrans({'é': 'xyz', 'a': None, 98: 'B'}))"),
        ("k_tr_two", "word: str", "str", "return word.translate(str.maketrans('ab', 'éb', 'x'))"),
        ("k_tr_astral", "word: str", "str", "return word.translate(str.maketrans({'😀': 'é', 'é': '😀😀'}))"),
        ("k_tr_empty", "word: str", "str", "return word.translate(str.maketrans({}))"),
        # V-U12's witnesses (R-U-W4): the flag across producing ops, literals, the ABI split
        ("k_tr_upper", "word: str", "str", "return word.translate(str.maketrans({'a': 'é'})).upper()"),
        ("k_cat_alpha", "word: str", "bool", "return (word + 'é').isalpha()"),
        ("k_two_call", "word: str, cnt: int", "str", "return (word.lower() if cnt else word.replace('x', 'y')).upper()"),
        ("k_lit", "cnt: int", "str", "return 'é'.upper() if cnt else 'a'.upper()"),
        ("k_callee", "word: str", "str", "return word.upper()"),
        ("k_caller", "word: str", "str", "return k_callee(word.lower())"),
        ("k_local", "word: str", "str", "low = word.lower()\n    return low.upper()"),
        ("k_loop", "word: str, cnt: int", "str",
         "cur = word\n    idx = 0\n    while idx < cnt:\n        cur = cur.lower()\n        idx += 1\n    return cur.upper()"),
        ("k_list_load", "word: str", "str", "parts = [word.lower(), word.replace('x', 'y')]\n    return parts[1].upper()"),
        ("k_loop_var", "word: str", "str",
         "out = word\n    for piece in [word.replace('x', 'y')]:\n        out = piece.upper()\n    return out"),
        ("k_flagship", "raw: str", "str", 'return "".join(c for c in raw.strip() if c.isdigit())'),
    ]
    return out


def source() -> str:
    return "\n".join(f"@wasm\ndef {n}({p}) -> {r}:\n    {b}\n" for n, p, r, b in kernels())


CURATED = (
    "", " ", "a", "A", "é", "É", "aé", "Aé", "ß", "ﬁ", "ŉ", "İ", "ı", "Σ", "ς", "σ", "ΑΣ", "ΑΣ Β", "Σ Σ", "ǅ", "ǆ", "Ǆ",
    "𝔸", "😀", "aÉb😀", "٠١٢", "١٢٣", "½", "Ⅷ", "²", "一", "　", "  x ", "\x85", " ", "a b",
    "a\r\nb\x0bc ", "\n", "\r\n", "\r", "a\n", "\x1c\x1d\x1e\x1f", "\x1cx\x1f", "x\x00y", "it's", 'say "hi"', "it's \"x\"",
    "\\", "\t\n\r", "\x7f", "\xad", "͸", "\U000e0001", "\U0010ffff", "﻿", "ͅ", "ʼn", "ﬃ", "Ǆx ǅy ǆz",
    "hello wORLD", "they're bill's", "a1b2", "  lead", "trail  ", "  a  b  c  ", "　a　b　", "x", "xé", "aa",
    "Ab Cd", "AB", "a_b", "_a", "1a", "a①", "é1", "٣", "µ", "ẞ", "Dž", "Σa", "aΣ", "aΣ b",
)


def inputs(seed: int, scale: int) -> list[str]:
    rng = random.Random(seed)
    out = list(CURATED)
    for c in range(128):  # V-U12: every ASCII code point, alone and inside a mostly-ASCII value
        ch = chr(c)
        out += [ch, f"ab{ch}cd", f"{ch}a", f"a{ch}"]
    out += [chr(c) for c in range(0x80, 0x600)]
    out += [chr(c) for c in range(0x600, 0x110000, 257 // max(scale, 1) or 1) if not 0xD800 <= c <= 0xDFFF]
    alphabet = ["a", "A", "z", " ", "\n", "1", "'", '"', "\\", "é", "É", "ß", "Σ", "σ", "ς", "　", " ", "٣", "😀", "𝔸", "İ", "ı"]
    for _ in range(1500 * scale):
        out.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12))))
    return out


def oracle_module() -> dict:
    ns: dict = {"wasm": lambda f: f}
    exec(compile(source(), "<mu3 kernels>", "exec"), ns)  # noqa: S102 - our own kernel source
    return ns


class Kernel:
    """One module on wasmtime, its UCD placeholders forwarded to the real blob on the same memory."""

    def __init__(self, wasm: bytes):
        import wasmtime as W

        self.engine = W.Engine()
        self.store = W.Store(self.engine)
        module = W.Module(self.engine, wasm)
        forward: dict = {}
        imports = []
        for imp in module.imports:
            if imp.module != "pythscribe:crm" or not imp.name.startswith("ucd_"):
                raise SystemExit(f"an unexpected import {imp.module}.{imp.name}")
            name = imp.name

            def tramp(*a, _n=name):
                return forward[_n](self.store, *a)

            imports.append(W.Func(self.store, imp.type, tramp))
        self.inst = W.Instance(self.store, module, imports)
        self.x = self.inst.exports(self.store)
        self.mem = self.x["memory"]
        linker = W.Linker(self.engine)
        linker.define(self.store, "env", "memory", self.mem)
        unit = linker.instantiate(self.store, W.Module.from_file(self.engine, str(BLOB)))
        ux = unit.exports(self.store)
        for imp in module.imports:
            forward[imp.name] = ux[imp.name]
        self.heap = self.x["__heap_ptr"]

    def poison(self) -> None:
        start = (self.heap.value(self.store) + 7) & ~7
        words = min(64 * 1024, self.mem.data_len(self.store) - start) // 4  # up to the end of the memory
        self.mem.write(self.store, b"\x01\x00\x00\x00" * words, start)

    def _record(self, p: int) -> str:
        n = int.from_bytes(bytes(self.mem.read(self.store, p, p + 4)), "little")
        return bytes(self.mem.read(self.store, p + 4, p + 4 + n)).decode("utf-8")

    def call(self, name: str, args: tuple, ret: str, poison: bool = False):
        mark = self.heap.value(self.store)
        if poison:
            self.poison()
        vals = []
        for a in args:
            if isinstance(a, str):
                b = a.encode("utf-8")
                p = self.x["__alloc"](self.store, len(b) + 4)
                self.mem.write(self.store, len(b).to_bytes(4, "little") + b, p)
                vals.append(p)
            else:
                vals.append(a)
        try:
            r = self.x[name](self.store, *vals)
            code = self.x["__err_code"].value(self.store)
            if code:
                self.x["__err_code"].set_value(self.store, 0)
                return ("raise", code)
            if ret == "str":
                return ("ok", self._record(r))
            return ("ok", bool(r) if ret == "bool" else r)
        except Exception as e:  # a trap is a mismatch, reported, never swallowed
            return ("trap", str(e).splitlines()[0][:120])
        finally:
            self.heap.set_value(self.store, mark)


def compile_module(pyths: str, fault: str, work: Path) -> bytes:
    ps = work / "mu3kernels.ps"
    ps.write_bytes(source().encode("utf-8"))
    env = os.environ | dict(PYTHS_WASM_OPT=str(work / "no-such-wasm-opt"))
    cmd = [pyths, "--test-fault", fault, "compile", str(ps), "--target", "js+wasm", "-o", str(work / "mu3kernels.js"),
           "--no-dts", "--quiet", "--emit-placeholders"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=str(work), env=env, check=False, timeout=120)
    if r.returncode != 0:
        print(json.dumps({"verdict": "COMPILE", "stderr": (r.stderr or r.stdout)[-1500:]}))
        raise SystemExit(1)
    return (work / "mu3kernels.wasm").read_bytes()


def argsets(name: str, params: str, word: str, seq: list) -> list[tuple]:
    if name == "k_lit":
        return [(0,), (1,)]
    if "cnt" not in params:
        return [(word,)]
    if name == "k_two_call":
        return [(word, 0), (word, 1)]
    if name == "k_lines_kw":
        return [(word, 0), (word, 1)]
    if name == "k_loop":
        return [(word, 2)]
    return [(word, m) for m in seq]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--fault", default="ucd_arms_live")
    ap.add_argument("--seed", type=int, default=20261030)
    ap.add_argument("--scale", type=int, default=1)
    ap.add_argument("--poison", action="store_true", help="fill the free heap with i32 1 before every call")
    ap.add_argument("--curated-only", action="store_true")
    ap.add_argument("--wasmtime-from", default=None,
                    help="a directory holding the `wasmtime` package (the gate venv's site-packages), APPENDED to "
                         "sys.path: the provisioned bare oracle has no wasmtime (C7 B15), and appending keeps the "
                         "oracle's own stdlib first")
    a = ap.parse_args()
    if sys.version_info[:3] != EXPECTED_ORACLE:
        print(json.dumps({"verdict": "PREREQ", "why": f"the oracle must be CPython 3.14.7, not {sys.version_info[:3]}"}))
        return 2
    if a.wasmtime_from:
        sys.path.append(a.wasmtime_from)
    try:
        import wasmtime  # noqa: F401
    except ImportError as e:
        print(json.dumps({"verdict": "PREREQ", "why": f"wasmtime is not importable by the oracle ({e})"}))
        return 2
    oracle = oracle_module()
    words = list(CURATED) if a.curated_only else inputs(a.seed, a.scale)
    seq = [-1, 0, 1, 2, 5]
    with tempfile.TemporaryDirectory(prefix="mu3_") as td:
        wasm = compile_module(a.pyths, a.fault, Path(td))
    k = Kernel(wasm)
    rows = compared = 0
    bad: list[dict] = []
    by_kernel: dict[str, int] = {}
    for name, params, ret, _ in kernels():
        f = oracle[name]
        for word in (words if "word" in params or "raw" in params else [""]):
            for args in argsets(name, params, word, seq):
                rows += 1
                want = ("ok", f(*args))
                got = k.call(name, args, ret, poison=a.poison)
                compared += 1
                if got != want:
                    by_kernel[name] = by_kernel.get(name, 0) + 1
                    if len(bad) < 40:
                        bad.append({"kernel": name, "args": ascii(args), "want": ascii(want), "got": ascii(got)})
    # the ASCII flag on the empty string and across a two-call instance (V-U12): the natural reuse of one heap address
    for args, want in ((("aa", 1), "AA"), (("é", 0), "É")):
        rows += 1
        compared += 1
        got = k.call("k_two_call", args, "str")
        if got != ("ok", want):
            by_kernel["two_call_seq"] = by_kernel.get("two_call_seq", 0) + 1
            bad.append({"kernel": "two_call_seq", "args": ascii(args), "want": ascii(want), "got": ascii(got)})
    verdict = "GREEN" if not by_kernel and rows == compared and rows > 0 else "RED"
    print(json.dumps({"verdict": verdict, "rows": rows, "compared": compared, "kernels": len(kernels()), "words": len(words),
                      "by_kernel": by_kernel, "mismatches": bad[:12], "fault": a.fault}, ensure_ascii=True))
    return 0 if verdict == "GREEN" else 1


if __name__ == "__main__":
    sys.exit(main())
