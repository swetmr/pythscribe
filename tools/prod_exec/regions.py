#!/usr/bin/env python3
"""regions — the COMPILER-DERIVED region set of the WASM emitter (spec 29-09-26, P1).

The evidence unit of the WASM production gate is a source region of the emitter's
lowering code, as the compiler itself delineates it: the LLVM source-based coverage
mapping (`-C instrument-coverage`) of the `pyths` binary. No hand-written list.

This module

* locates the llvm tools of the active toolchain (`llvm-cov`, `llvm-profdata`);
* exports the region table of the lowering scope from an instrumented `pyths`
  (`regions_from_export`): every Code region of every function in SCOPE, with a STABLE key
  `<fn>|<file>|<sha1(normalised text)[:12]>|<local>` (function path + text hash:
  unrelated edits do not move it; a region whose text changed counts as NEW; `<fn>` is
  crate-hash AND impl-index free, `stable_v0`; `<local>` is `0` for a text unique in the
  function, else a LOCAL anchor + ordinal / group size; scheme `KEY_SCHEME`, see `regions_from_export`);
* folds the per-tag `.profraw` dumps (`prod_exec::profile_checkpoint`: one per emitted
  FUNCTION, plus the `__module_*__` / `__alloc__` / `__internal__` / `__tail__` phases)
  into one sparse `<tag>.profdata` each (`fold_profraw`), and counts a SELECTION of them
  with one merge + one export (`merged_counts`) — channel B of P4.

Scope (`SCOPE`): the emitter and its `#[path]` children, the op table, the type
lowering, the ABI contract and the codegen driver. EXCLUDED, and why: `bridge.rs`
(JS glue text, not WASM lowering), `optimize.rs` (wasm-opt driver), `cert.rs`
(certificate), `test_faults.rs` and the `*_controls*.rs` modules (`cfg(test)` /
feature-gated mutants that never ship), `prod_exec.rs` (this instrumentation).
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CRATE = "crates/pyths_codegen_wasm"
SCOPE = [
    f"{CRATE}/src/emit.rs",
    f"{CRATE}/src/numrepr.rs",
    # #493b Mb1a: the NumPy element cells (the lowering of every `Np` / `NpAgree` operand)
    f"{CRATE}/src/numrepr_np.rs",
    # #493a A-M3b: THE scalar op table (each scalar operator's result repr + lowering is decided
    # there; the data twin of `opcells.rs`) and the emitter's `#[path]` child that lowers its cells
    # (the D5p / C.19 / D5b / C.11 guards: the probe sites the reach run maps).
    f"{CRATE}/src/numrepr_table.rs",
    f"{CRATE}/src/numrepr_cells.rs",
    f"{CRATE}/src/fdivmod.rs",
    f"{CRATE}/src/abi.rs",
    f"{CRATE}/src/opcells.rs",
    f"{CRATE}/src/types.rs",
    f"{CRATE}/src/lib.rs",
    # spine M3: the engine module's lowering (the batch entry, the Optional slot, the stubs), the emitter's
    # `#[path]` child that walks the engine op table, and the table itself
    f"{CRATE}/src/engine.rs",
    f"{CRATE}/src/engine_check.rs",
    f"{CRATE}/src/engine_ops.rs",
    # A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-2/R-A4-3): the sealed str-view constructors and
    # the emitted `__strFinish` (lowering code on the ONE instruction sink)
    f"{CRATE}/src/str_view.rs",
    f"{CRATE}/src/str_lower.rs",
    # A.4 A4-O: the structural string lowerings and their out-of-line helpers
    f"{CRATE}/src/str_ops.rs",
    # A.4 A4-F: the formatting lowerings (the codec requests, the piece concatenation)
    f"{CRATE}/src/str_format.rs",
    # MU3 3.2: the UCD arms and the in-kernel ASCII helpers (behind `str_binder::UCD_ARMS_LIVE`)
    f"{CRATE}/src/str_ucd.rs",
]
EXCLUDED = {
    f"{CRATE}/src/bridge.rs": "JS glue text generator, not WASM lowering",
    f"{CRATE}/src/optimize.rs": "wasm-opt driver (post-codegen)",
    f"{CRATE}/src/cert.rs": "admission certificate (checked by its own tests)",
    f"{CRATE}/src/test_faults.rs": "feature-gated mutants, never shipped",
    f"{CRATE}/src/numrepr_controls.rs": "cfg(test) controls",
    f"{CRATE}/src/numrepr_controls_m3.rs": "cfg(test) controls",
    f"{CRATE}/src/err_propagation_controls.rs": "cfg(test) controls",
    f"{CRATE}/src/numrepr_controls_m3b.rs": "cfg(test) controls (#493a A-M3b paired mutants)",
    f"{CRATE}/src/g3_m1_controls.rs": "cfg(test) controls",
    f"{CRATE}/src/prod_exec.rs": "the instrumentation itself",
    f"{CRATE}/src/optable_dump.rs": "G2 derivation dump of the opcells table (`pyths op-table`); reads the table, lowers nothing",
}
# Function-level exclusions inside a SCOPE file: code that never runs during a compile (a dump / self-check
# helper reached only from a `pyths` diagnostic subcommand, a cfg(test) control or a test), the per-function twin
# of `EXCLUDED` (cf. `optable_dump.rs`). Each was checked against the call graph (callers listed), and none was
# evidenced by the full 2026-10-22 corpus run. The assumption is CHECKED every run (`exclusion_problems`): an entry
# that matches no function, or whose regions have a positive count in the merge of every profile of the run (the
# function executed during some compile), is a failure.
EXCLUDED_FNS = {
    f"{CRATE}/src/numrepr_table.rs": {
        "completeness_problems": "NC8 admission<->table self-check; called only by the cfg(test) numrepr_controls_m3b",
        "table_json": "the `pyths numrepr-table --format json` dump (cli main.rs) and its unit test",
        "table_text": "the `pyths numrepr-table --format text` dump (cli main.rs) and its unit test",
        "loud_rows_json": "the `pyths numrepr-table --format loud-rows` dump (cli main.rs) and its unit test",
        "esc": "JSON string escaping of the dumps (table_json / loud_rows_json)",
        "jlist": "JSON list formatting of the dumps (table_json / loud_rows_json)",
        "live_entries": "the entry list the three dumps walk; no compile-time caller",
        "holding_kinds": "the `pyths numrepr-table --format loud-eval` cross-copy differential (cli main.rs) and tests",
        "loud_pred": "the loud-kind predicate of holding_kinds (the loud-eval differential) and its tests",
        "int_of": "the integer view of loud_pred's arguments",
        "Cell::channels": "the channel list of a cell, printed only by table_json",
        "LoudKind::channel": "the channel of a loud kind, read only by Cell::channels and loud_rows_json",
    },
}
CODE_REGION = 0
# the unit-key scheme (`regions_from_export`); a baseline keyed otherwise must be migrated (`migrate_keys.py`)
KEY_SCHEME = "stable-3"
HOST = "x86_64-pc-windows-msvc" if sys.platform == "win32" else None


@functools.lru_cache(maxsize=None)
def llvm_tool(name: str) -> str:
    sysroot = subprocess.run(["rustc", "--print", "sysroot"], capture_output=True, text=True, check=True).stdout.strip()
    host = HOST or subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout.split("host: ")[1].split()[0]
    exe = ".exe" if sys.platform == "win32" else ""
    p = Path(sysroot) / "lib" / "rustlib" / host / "bin" / f"{name}{exe}"
    if not p.exists():
        raise SystemExit(f"[regions] {name} not found at {p} (rustup component add llvm-tools)")
    return str(p)


# ----------------------------------------------------------------------------- demangle

_SPECIAL = {"$SP$": "@", "$BP$": "*", "$RF$": "&", "$LT$": "<", "$GT$": ">", "$LP$": "(", "$RP$": ")",
            "$C$": ",", "$u20$": " ", "$u27$": "'", "$u5b$": "[", "$u5d$": "]", "$u7b$": "{", "$u7d$": "}",
            "$u3b$": ";", "$u2b$": "+", "$u22$": '"'}


def demangle(sym: str) -> str:
    """The STABLE function name of a region key. Rust v0 mangling (`_R...`, the toolchain default):
    `canonical_v0` -- the crate-hash disambiguators dropped and the back-references expanded, so a
    Cargo-metadata change of the crate (a feature, a dependency, the toolchain) does not re-key every
    unit while a real change of the function path still does. Rust LEGACY mangling
    (`_ZN<len><seg>...<17h hash>E`): the hash segment is dropped so monomorphisations of one function
    share a name. Unknown shapes pass through."""
    s = sym
    if s.startswith("_R"):
        return canonical_v0(s)
    if s.startswith("__ZN"):
        s = s[1:]
    if not s.startswith("_ZN"):
        return sym
    i, segs = 3, []
    while i < len(s) and s[i] != "E":
        m = re.match(r"\d+", s[i:])
        if not m:
            return sym
        n = int(m.group(0))
        i += len(m.group(0))
        seg = s[i:i + n]
        i += n
        if re.fullmatch(r"h[0-9a-f]{16}", seg):
            continue
        for k, v in _SPECIAL.items():
            seg = seg.replace(k, v)
        seg = re.sub(r"\$u([0-9a-f]{2,4})\$", lambda m: chr(int(m.group(1), 16)), seg)
        seg = seg.replace("..", "::")
        if seg.startswith("_$"):
            seg = seg[2:]
        if seg.startswith("$"):
            seg = seg[1:]
        segs.append(seg)
    return "::".join(segs)


# ----------------------------------------------------------------------------- v0 crate-hash canonicalisation

_B62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_V0_PATH = set("CMXYNIB")


class _V0Error(ValueError):
    pass


class _V0:
    """A Rust v0 symbol (`_R...`, RFC 2603) re-printed in a CANONICAL mangled form: the crate-root
    disambiguators (`C s<hash>_ <name>`: the StableCrateId hash, which moves with the crate's Cargo
    metadata -- features, dependencies, the toolchain) are dropped, and every back-reference
    (`B<offset>_`, a byte offset that shifts when a hash before it changes length) is expanded in place.
    Every other disambiguator (closures `{closure#N}`, impls, shims) is a source-order index and is KEPT,
    so two different functions never collapse. A shape this printer does not know raises (the caller
    then keeps the raw symbol: never a silent wrong key)."""

    def __init__(self, sym: str, drop_impl: bool = False, drop_generics: bool = False):
        self.s = sym
        self.steps = 0
        self.drop_generics = drop_generics
        # `drop_impl` (the STABLE key, `stable_v0`): the impl-path disambiguator of an `M` (inherent) / `X` (trait)
        # impl path is dropped too. It is the impl block's source-order index (`Ms1_` vs `Ms2_`), which moves when
        # an impl block is added or removed ABOVE it in the module, re-keying every method of every later block.
        # It is not identity: the impl path keeps the parent module, the SELF TYPE (with its generic arguments)
        # and, for a trait impl, the TRAIT PATH, and rustc rejects two inherent methods of one name on one type
        # (E0592) and two impls of one trait for one type (E0119). A collapse is still detected, not assumed
        # (`regions_from_export` keeps the legacy name for any colliding group).
        self.drop_impl = drop_impl

    def _ch(self, pos: int) -> str:
        if pos >= len(self.s):
            raise _V0Error("truncated")
        return self.s[pos]

    def _b62(self, pos: int) -> tuple[int, int]:
        if self._ch(pos) == "_":
            return 0, pos + 1
        v = 0
        while self._ch(pos) != "_":
            c = self._ch(pos)
            if c not in _B62:
                raise _V0Error(f"bad base-62 digit {c!r}")
            v = v * 62 + _B62.index(c)
            pos += 1
        return v + 1, pos + 1

    def _back(self, pos: int, parse) -> tuple[str, int]:
        off, end = self._b62(pos + 1)
        target = 2 + off
        if target >= pos:
            raise _V0Error("forward back-reference")
        text, _ = parse(target)
        return text, end

    def _guard(self) -> None:
        self.steps += 1
        if self.steps > 20000:
            raise _V0Error("symbol too deep")

    def _undis_ident(self, pos: int) -> tuple[str, int]:
        start = pos
        if self._ch(pos) == "u":
            pos += 1
        d = pos
        if self._ch(pos) == "0":  # a decimal number has no leading zero: "0" is the whole number
            pos += 1
        else:
            while self._ch(pos).isdigit():
                pos += 1
        if pos == d:
            raise _V0Error("identifier without a length")
        n = int(self.s[d:pos])
        if pos < len(self.s) and self.s[pos] == "_":
            pos += 1
        if pos + n > len(self.s):
            raise _V0Error("identifier overruns the symbol")
        pos += n
        return self.s[start:pos], pos

    def _dis(self, pos: int) -> tuple[str, int]:
        if pos < len(self.s) and self.s[pos] == "s":
            _, end = self._b62(pos + 1)
            return self.s[pos:end], end
        return "", pos

    def _ident(self, pos: int) -> tuple[str, int]:
        dis, pos = self._dis(pos)
        name, pos = self._undis_ident(pos)
        return dis + name, pos

    def path(self, pos: int) -> tuple[str, int]:
        self._guard()
        c = self._ch(pos)
        if c == "C":  # crate root: the hash disambiguator is DROPPED
            _, p = self._dis(pos + 1)
            name, p = self._undis_ident(p)
            return "C" + name, p
        if c == "M":
            dis, p = self._dis(pos + 1)
            ip, p = self.path(p)
            t, p = self.type(p)
            return "M" + ("" if self.drop_impl else dis) + ip + t, p
        if c == "X":
            dis, p = self._dis(pos + 1)
            ip, p = self.path(p)
            t, p = self.type(p)
            tp, p = self.path(p)
            return "X" + ("" if self.drop_impl else dis) + ip + t + tp, p
        if c == "Y":
            t, p = self.type(pos + 1)
            tp, p = self.path(p)
            return "Y" + t + tp, p
        if c == "N":
            ns = self._ch(pos + 1)
            if not ns.isalpha():
                raise _V0Error(f"bad namespace {ns!r}")
            inner, p = self.path(pos + 2)
            ident, p = self._ident(p)
            return "N" + ns + inner + ident, p
        if c == "I":
            inner, p = self.path(pos + 1)
            out = ["I", inner]
            while self._ch(p) != "E":
                a, p = self._generic_arg(p)
                out.append(a)
            if self.drop_generics:  # `fn_path`: the function's own path, never a generic argument's
                return inner, p + 1
            return "".join(out) + "E", p + 1
        if c == "B":
            return self._back(pos, self.path)
        raise _V0Error(f"bad path tag {c!r}")

    def _lifetime(self, pos: int) -> tuple[str, int]:
        _, end = self._b62(pos + 1)
        return self.s[pos:end], end

    def _binder(self, pos: int) -> tuple[str, int]:
        if pos < len(self.s) and self.s[pos] == "G":
            _, end = self._b62(pos + 1)
            return self.s[pos:end], end
        return "", pos

    def _generic_arg(self, pos: int) -> tuple[str, int]:
        c = self._ch(pos)
        if c == "L":
            return self._lifetime(pos)
        if c == "K":
            k, p = self.const(pos + 1)
            return "K" + k, p
        return self.type(pos)

    def type(self, pos: int) -> tuple[str, int]:
        self._guard()
        c = self._ch(pos)
        if "a" <= c <= "z":
            return c, pos + 1
        if c == "A":
            t, p = self.type(pos + 1)
            k, p = self.const(p)
            return "A" + t + k, p
        if c == "S":
            t, p = self.type(pos + 1)
            return "S" + t, p
        if c == "T":
            out, p = ["T"], pos + 1
            while self._ch(p) != "E":
                t, p = self.type(p)
                out.append(t)
            return "".join(out) + "E", p + 1
        if c in "RQ":
            lt, p = "", pos + 1
            if self._ch(p) == "L":
                lt, p = self._lifetime(p)
            t, p = self.type(p)
            return c + lt + t, p
        if c in "PO":
            t, p = self.type(pos + 1)
            return c + t, p
        if c == "F":
            b, p = self._binder(pos + 1)
            out = ["F", b]
            if self._ch(p) == "U":
                out.append("U")
                p += 1
            if self._ch(p) == "K":
                if self._ch(p + 1) == "C":
                    out.append("KC")
                    p += 2
                else:
                    abi, p = self._undis_ident(p + 1)
                    out.append("K" + abi)
            while self._ch(p) != "E":
                t, p = self.type(p)
                out.append(t)
            r, p = self.type(p + 1)
            return "".join(out) + "E" + r, p
        if c == "D":
            b, p = self._binder(pos + 1)
            out = ["D", b]
            while self._ch(p) != "E":
                tp, p = self.path(p)
                out.append(tp)
                while self._ch(p) == "p":
                    name, p = self._undis_ident(p + 1)
                    t, p = self.type(p)
                    out.append("p" + name + t)
            lt, p = self._lifetime(p + 1)
            return "".join(out) + "E" + lt, p
        if c == "B":
            return self._back(pos, self.type)
        if c in _V0_PATH:
            return self.path(pos)
        raise _V0Error(f"bad type tag {c!r}")

    def const(self, pos: int) -> tuple[str, int]:
        self._guard()
        c = self._ch(pos)
        if c == "p":
            return "p", pos + 1
        if c == "B":
            return self._back(pos, self.const)
        if "a" <= c <= "z":  # a scalar const: <basic type> ["n"] {hex} "_"
            p = pos + 1
            if self._ch(p) == "n":
                p += 1
            while self._ch(p) != "_":
                if self._ch(p) not in "0123456789abcdef":
                    raise _V0Error("bad const data")
                p += 1
            return self.s[pos:p + 1], p + 1
        raise _V0Error(f"unsupported const tag {c!r}")

    def symbol(self) -> str:
        s = self.s
        if not s.startswith("_R"):
            raise _V0Error("not a v0 symbol")
        pos = 2
        while pos < len(s) and s[pos].isdigit():  # the encoding version (absent = 0)
            pos += 1
        if pos != 2:
            raise _V0Error("unsupported v0 encoding version")
        text, pos = self.path(pos)
        if pos < len(s) and s[pos] in _V0_PATH:  # the instantiating crate
            inst, pos = self.path(pos)
            text += inst
        rest = s[pos:]
        if rest and not rest.startswith((".", "$")):
            raise _V0Error(f"trailing bytes {rest[:16]!r}")
        if rest.startswith(".llvm."):  # an LTO-internalisation suffix: a hash, not identity
            rest = ""
        return "_R" + text + rest


@functools.lru_cache(maxsize=None)
def _v0_print(sym: str, drop_impl: bool = False, drop_generics: bool = False) -> str:
    """The cached `_V0` re-print (a symbol is printed once per run, not once per export); an unparseable shape is
    returned unchanged."""
    try:
        return _V0(sym, drop_impl=drop_impl, drop_generics=drop_generics).symbol()
    except (_V0Error, IndexError, RecursionError):
        return sym


def canonical_v0(sym: str) -> str:
    """`sym` with its crate-hash disambiguators removed and back-references expanded (see `_V0`); a
    non-v0 symbol, or a v0 shape `_V0` cannot parse, is returned unchanged. This is the JOIN name of the
    span index and the function name of a LEGACY key (`legacy`, the one-time baseline migration)."""
    return _v0_print(sym) if sym.startswith("_R") else sym


def stable_v0(sym: str) -> str:
    """`canonical_v0` with the impl-path disambiguators (`M s<n>_` / `X s<n>_`) dropped as well: the function
    name of a STABLE key. `sym` may be raw or already canonical (canonicalisation is idempotent). Unknown
    shapes pass through unchanged, exactly like `canonical_v0`."""
    return _v0_print(sym, True) if sym.startswith("_R") else sym


def fn_path(sym: str) -> str:
    """The function's OWN path (impl index and every generic argument dropped): what a function-level
    exclusion (`EXCLUDED_FNS`) matches, so a generic argument that names an excluded function (a closure type)
    never excludes the function it instantiates."""
    return _v0_print(sym, True, True) if sym.startswith("_R") else sym


def _fn_fragment(file: str, qual: str) -> str:
    """The v0 path fragment of `<module of file>::<qual>` (`qual` = `fn` or `Type::method`): length-prefixed
    identifiers, so `table_json` never matches `table_json_x`."""
    parts = [Path(file).stem, *qual.split("::")]
    return "".join(f"{len(p)}{p}" for p in parts)


def excluded_fn(name: str, file: str) -> str | None:
    """The `EXCLUDED_FNS` entry (its qualified name) that `name` (a coverage function name) belongs to -- the
    function itself or a closure inside it -- else None."""
    rules = EXCLUDED_FNS.get(file)
    if not rules:
        return None
    path = fn_path(name)
    for qual in rules:
        # length-prefixed identifiers: the fragment of `table_json` is not inside `12table_json_x`; what may follow
        # it is a closure / nested item of that function (`0`, `s<n>_0`, ...) or the instantiating crate
        if _fn_fragment(file, qual) in path:
            return qual
    return None


def exclusion_problems(table: "RegionTable") -> list[str]:
    """The REACHABILITY check of `EXCLUDED_FNS`, over the region table of an export of the merge of EVERY profile of
    the run (`prod_exec.analyse`): an entry no coverage function matches is stale (renamed / deleted: re-scope it), and
    an entry whose regions have a positive count EXECUTED during some compile, so its regions are lowering code the
    ratchet would silently drop. Both fail the run."""
    seen = getattr(table, "excluded_seen", set())
    hits = getattr(table, "excluded_hits", {})
    out = []
    for file, rules in sorted(EXCLUDED_FNS.items()):
        for qual in sorted(rules):
            if (file, qual) not in seen:
                out.append(f"EXCLUSION — EXCLUDED_FNS entry matches no function: {file}::{qual} "
                           "(renamed or deleted: re-scope or remove the exclusion)")
            elif (file, qual) in hits:
                n, span = hits[(file, qual)]
                out.append(f"EXCLUSION — excluded fn now executed: {file}::{qual} ({n} region count(s) > 0, e.g. "
                           f"line {span[0]}): re-scope or remove the exclusion")
    return out


# ----------------------------------------------------------------------------- regions

@dataclass(frozen=True)
class Region:
    key: str
    fn: str
    file: str          # workspace-relative, forward slashes
    ls: int
    cs: int
    le: int
    ce: int
    legacy: str = ""   # the PRE-stable-key key of the same region (`legacy_key`): the one-time migration only

    def contains(self, line: int, col: int) -> bool:
        if (line, col) < (self.ls, self.cs):
            return False
        return (line, col) < (self.le, self.ce)

    def span(self) -> tuple:
        return (self.ls, self.cs, self.le, self.ce)


def _rel(path: str) -> str:
    p = path.replace("\\", "/")
    i = p.find("crates/")
    return p[i:] if i >= 0 else p


def _text(lines: list[str], ls: int, cs: int, le: int, ce: int) -> str:
    if ls == le:
        return lines[ls - 1][cs - 1:ce - 1]
    parts = [lines[ls - 1][cs - 1:]]
    parts += lines[ls:le - 1]
    parts.append(lines[le - 1][:ce - 1])
    return "\n".join(parts)


# The checkout the instrumented binary was BUILT in: its coverage mapping names the sources by that path, and
# `llvm-cov export` filters on it (a path that matches nothing exports the whole binary: correct -- the scope is
# re-applied by `_rel` -- but ~3x slower). Only `replay.py` (profiles of another checkout) changes it.
FILTER_ROOT = ROOT


def export_json(pyths: str, profdata: str, extra: list[str] | None = None) -> dict:
    """`llvm-cov export` of the instrumented `pyths` restricted to the SCOPE files."""
    cmd = [llvm_tool("llvm-cov"), "export", "-format=text", "-skip-expansions",
           f"-instr-profile={profdata}", pyths, *(extra or []), *[str(FILTER_ROOT / f) for f in SCOPE]]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"[regions] llvm-cov export failed: {r.stderr[:2000]}")
    return json.loads(r.stdout)


def merge_profraw(files: list[str], out: str) -> None:
    # the input list goes through a file: a corpus-wide merge has ~1500 inputs (WinError 206)
    lst = Path(out).with_suffix(".inputs.txt")
    lst.write_text("\n".join(files) + "\n", encoding="utf-8")
    r = subprocess.run([llvm_tool("llvm-profdata"), "merge", "-sparse", "-o", out, "-f", str(lst)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"[regions] llvm-profdata merge failed: {r.stderr[:2000]}")


class RegionTable:
    """All Code regions of the scope, keyed stably; plus lookup by position."""

    def __init__(self, regions: list[Region]):
        self.regions = regions
        self.by_key = {r.key: r for r in regions}
        self.by_file: dict[str, list[Region]] = {}
        for r in regions:
            self.by_file.setdefault(r.file, []).append(r)
        for lst in self.by_file.values():
            lst.sort(key=lambda r: (r.ls, r.cs, -r.le, -r.ce))

    def enclosing(self, file: str, line: int, col: int) -> list[Region]:
        """Every region containing (line, col) in `file`, innermost LAST."""
        hits = [r for r in self.by_file.get(file, []) if r.contains(line, col)]
        hits.sort(key=lambda r: (r.le - r.ls, r.ce - r.cs), reverse=True)
        return hits

    def innermost(self, file: str, line: int, col: int) -> Region | None:
        h = self.enclosing(file, line, col)
        return h[-1] if h else None


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _anchor(lines: list[str], ls: int, cs: int) -> str:
    """The LOCAL anchor of a region: the normalised source text in front of it on its own line plus the nearest
    non-blank line above it. It moves only when the code right at the region moves, never with an edit elsewhere
    in the function (the old whole-function ordinal did)."""
    before = lines[ls - 1][:cs - 1] if ls - 1 < len(lines) else ""
    k = ls - 2
    while k >= 0 and not lines[k].strip():
        k -= 1
    prev = lines[k] if k >= 0 else ""
    return hashlib.sha1((_norm(prev) + "\n" + _norm(before)).encode("utf-8")).hexdigest()[:8]


def _parents(spans: list[tuple]) -> dict[tuple, tuple | None]:
    """The innermost STRICTLY enclosing span of each span of one function's file (a containment stack over the
    spans in (start asc, end desc) order; a non-nesting overlap simply pops)."""
    out: dict[tuple, tuple | None] = {}
    stack: list[tuple] = []
    for s in sorted(spans, key=lambda s: (s[0], s[1], -s[2], -s[3])):
        while stack and not ((stack[-1][0], stack[-1][1]) <= (s[0], s[1]) and (s[2], s[3]) <= (stack[-1][2], stack[-1][3])):
            stack.pop()
        out[s] = stack[-1] if stack else None
        stack.append(s)
    return out


def _stable_names(names: set[str]) -> tuple[dict[str, str], list[str]]:
    """{demangle name: key function name}: `stable_v0`, except that a group of DISTINCT symbols sharing one stable
    name (an impl-index collision; rustc's E0592 / E0119 make it impossible for real code) keeps the demangle names,
    so two functions are never attributed to one name. Returns (the map, the colliding stable names)."""
    stable_of: dict[str, str] = {}
    by_stable: dict[str, set[str]] = {}
    for name in names:
        s = stable_v0(name)
        stable_of[name] = s
        by_stable.setdefault(s, set()).add(name)
    collisions = sorted(s for s, group in by_stable.items() if len(group) > 1)
    for s in collisions:
        for name in by_stable[s]:
            stable_of[name] = name
    return stable_of, collisions


def regions_from_export(data: dict, source_cache: dict[str, list[str]] | None = None,
                        source_root: Path | None = None) -> tuple[RegionTable, dict[tuple, str]]:
    """Build the region table from one export. Returns (table, span_index) where span_index
    maps (join name, file, ls, cs, le, ce) -> key, for joining further exports (`counts_from_export`) to the same
    keys; the join name is `demangle` of the coverage name (crate-hash free, impl index KEPT: exact per symbol).

    THE KEY (stable-keys fix, 2026-10-23): `<fn>|<file>|<h>|<local>`
      fn     `stable_v0`: crate hashes AND impl-block indices dropped (`Ms1_`/`Ms2_` re-keyed 6849 of 6890 units
             in the 2026-10-22 run). A group of distinct symbols that would collapse onto one stable name keeps
             its `demangle` name instead (`table.collisions`), so two functions never share a key.
      h      sha1 of the region's whitespace-normalised source text (a changed region is a NEW unit).
      local  `0` when `h` is unique within (fn, file) -- the common case, immune to every edit elsewhere; for a
             text that repeats inside the function: `<anchor><parent anchor>.<k>/<n>`, the region's local anchor
             (`_anchor`), the anchor of its innermost enclosing region, the source-order ordinal among the `n`
             regions that share all of these, and `n` itself (stable-3: such twins are indistinguishable but for
             their order, so a twin added or deleted re-keys the group instead of handing one twin's pinned key to
             another; a pure REORDER of twins is not detectable by any text key, README "What the key can and cannot
             tell apart"). The old ordinal counted identical text across the WHOLE function,
             so one new `Ok(())` above re-keyed every later one (790 spurious re-keys between 5ca7f88a and
             d457c846; this key: 164; a stale old key naming a DIFFERENT region: 739 -> 27).
    `Region.legacy` is the pre-fix key of the same region (demangle name + whole-function ordinal), read only by
    the one-time baseline migration (`migrate_keys.py`)."""
    cache = source_cache if source_cache is not None else {}
    root = Path(source_root) if source_root is not None else ROOT
    seen: dict[tuple, dict] = {}
    excluded_seen: set[tuple[str, str]] = set()
    excluded_hits: dict[tuple[str, str], list] = {}
    for fn in data["data"][0]["functions"]:
        name = demangle(fn["name"])
        files = [_rel(f) for f in fn["filenames"]]
        for reg in fn["regions"]:
            ls, cs, le, ce, count, fid, _efid, kind = reg
            if kind != CODE_REGION:
                continue
            file = files[fid]
            if file not in SCOPE:
                continue
            qual = excluded_fn(fn["name"], file)
            if qual:
                # dropped from the unit set, but its reachability assumption is recorded (`exclusion_problems`)
                excluded_seen.add((file, qual))
                if count > 0:
                    hit = excluded_hits.setdefault((file, qual), [0, (ls, cs, le, ce)])
                    hit[0] += 1
                continue
            span = (name, file, ls, cs, le, ce)
            seen.setdefault(span, {"fn": name, "file": file, "span": (ls, cs, le, ce)})
    stable_of, collisions = _stable_names({i["fn"] for i in seen.values()})
    # text hashes
    info_h: dict[tuple, str] = {}
    for span, info in seen.items():
        file = info["file"]
        if file not in cache:
            cache[file] = (root / file).read_text(encoding="utf-8").split("\n")
        info_h[span] = hashlib.sha1(_norm(_text(cache[file], *info["span"])).encode("utf-8")).hexdigest()[:12]
    # legacy keys: demangle name | file | h | ordinal among identical text in the whole function
    legacy_groups: dict[tuple, list[tuple]] = {}
    for span in seen:
        legacy_groups.setdefault((span[0], span[1], info_h[span]), []).append(span)
    legacy: dict[tuple, str] = {}
    for (name, file, h), spans in legacy_groups.items():
        spans.sort(key=lambda s: s[2:])
        for i, span in enumerate(spans):
            legacy[span] = f"{name}|{file}|{h}|{i}"
    # stable keys
    per_fn: dict[tuple, list[tuple]] = {}
    for span in seen:
        per_fn.setdefault((stable_of[span[0]], span[1]), []).append(span)
    regions: list[Region] = []
    span_index: dict[tuple, str] = {}
    for (fn, file), spans in per_fn.items():
        lines = cache[file]
        count: dict[str, int] = {}
        for span in spans:
            count[info_h[span]] = count.get(info_h[span], 0) + 1
        parent = _parents([s[2:] for s in spans])
        local_groups: dict[tuple, list[tuple]] = {}
        for span in spans:
            h = info_h[span]
            if count[h] == 1:
                local_groups[(h, "0")] = [span]
                continue
            p = parent[span[2:]]
            anchor = _anchor(lines, span[2], span[3]) + (_anchor(lines, p[0], p[1]) if p else "-")
            local_groups.setdefault((h, anchor), []).append(span)
        for (h, anchor), group in local_groups.items():
            group.sort(key=lambda s: s[2:])
            for k, span in enumerate(group):
                # `/<n>`: the members of a context-identical group differ ONLY by source order, so a change of the
                # group's SIZE (a twin added or deleted) re-keys the whole group: the old keys go GONE and the new
                # ones are REGRESSION, never one twin silently inheriting another's pinned key (stable-3)
                local = "0" if anchor == "0" else f"{anchor}.{k}/{len(group)}"
                key = f"{fn}|{file}|{h}|{local}"
                regions.append(Region(key, fn, file, *span[2:], legacy=legacy[span]))
                span_index[span] = key
    table = RegionTable(regions)
    table.collisions = collisions
    table.excluded_seen = excluded_seen
    table.excluded_hits = {k: (v[0], v[1]) for k, v in excluded_hits.items()}
    return table, span_index


def counts_from_export(data: dict, span_index: dict[tuple, str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for fn in data["data"][0]["functions"]:
        name = demangle(fn["name"])
        files = [_rel(f) for f in fn["filenames"]]
        for reg in fn["regions"]:
            ls, cs, le, ce, count, fid, _efid, kind = reg
            if kind != CODE_REGION or count <= 0:
                continue
            key = span_index.get((name, files[fid], ls, cs, le, ce))
            if key is not None:
                out[key] = out.get(key, 0) + count
    return out


def merged_counts(pyths: str, profiles: list[str], out_profdata: Path, span_index: dict[tuple, str]) -> dict[str, int]:
    """Channel B, the fast path: ONE `llvm-profdata merge` of the selected per-tag profiles and ONE `llvm-cov
    export` of the merge, `{key: count}` (only count > 0). A merge SUMS each counter over its inputs, so a region
    has a positive merged count iff the region executed in the union of the selected tags -- the same evidenced
    set as one export per tag (the old `counts_by_tag`, ~8.5 h for the corpus), except at a checkpoint boundary:
    a region whose count is a counter EXPRESSION (e.g. entry - taken) over counters that fell into two different
    tags gets a spurious positive in a single-tag export, while the sum is exact. The merge is therefore the
    conservative side of the two (see `prod_exec.channel_b`). No profile = no evidence ({})."""
    if not profiles:
        return {}
    out_profdata.parent.mkdir(parents=True, exist_ok=True)
    merge_profraw(sorted(profiles), str(out_profdata))
    return counts_from_export(export_json(pyths, str(out_profdata)), span_index)


def fold_profraw(profraw_dir: Path) -> list[Path]:
    """Fold the `<seq>.<tag>.profraw` dumps of ONE module compile into one SPARSE
    `<tag>.profdata` per tag and delete the raw dumps (a raw dump is the whole binary's
    counter array, ~2 MB; the drain loop writes ~100 per module — 11 GB for the corpus —
    while the sparse merge keeps only the functions that ran)."""
    groups: dict[str, list[str]] = {}
    for f in sorted(profraw_dir.glob("*.profraw")):
        tag = f.name.split(".", 1)[1].rsplit(".profraw", 1)[0]
        groups.setdefault(tag, []).append(str(f))
    out = []
    for tag, files in groups.items():
        pd = profraw_dir / f"{tag}.profdata"
        merge_profraw(files, str(pd))
        for f in files:
            os.remove(f)
        out.append(pd)
    return out


def per_profile_union(pyths: str, profiles: list[str], span_index: dict[tuple, str],
                      jobs: int = 4, progress=None) -> dict[str, str]:
    """ONE export per profile, folded as it streams into `{key: the first profile with a positive count}`: the OLD
    channel-B path (`counts_by_tag`, one export per tag of every module, ~8.5 h for the corpus), kept only as the
    cross-check of `merged_counts` (`replay.py --per-tag`). Streaming: no per-profile dict is kept (5118 of them
    for the corpus). `jobs` <= 4 (the subprocess fan-out cap); `progress(i, n)` is called every 100 profiles."""
    def one(pd):
        return pd, counts_from_export(export_json(pyths, pd), span_index)

    out: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(4, max(1, jobs))) as ex:
        for i, (pd, counts) in enumerate(ex.map(one, profiles), 1):
            for k in counts:
                out.setdefault(k, pd)
            if progress and i % 100 == 0:
                progress(i, len(profiles))
    return out


if __name__ == "__main__":
    # smoke: print the demangler on a few shapes
    for s in ["_ZN18pyths_codegen_wasm4emit11WasmEmitter9emit_expr17h0123456789abcdefE",
              "_ZN18pyths_codegen_wasm4emit11WasmEmitter9emit_expr28_$u7b$$u7b$closure$u7d$$u7d$17h0123456789abcdefE"]:
        print(demangle(s))
