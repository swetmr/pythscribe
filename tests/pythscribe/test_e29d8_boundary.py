"""The aliasing boundary's reviewer families (round 8): every datum of a call that views the called kernel's own
linear memory is refused by key, `arg-aliases-linear-memory`, BEFORE ANYTHING IS ALLOCATED, and the proof says what ran
before the refusal. The same cases run on every host AND under the browser condition (the modules loaded with
`process.getBuiltinModule` removed): one code path, one result.

Families (each case observed on head's shim and on the base's (`_old_shims.BASE`), per host, through DIFFKIT's raw records;
non-aliasing values against CPython 3.14.7 through `sweep_judge.observe`):

- N (nested in a scalar list, the review's 108): `[1, X]` / `[X, 1, 2]` as `list[float]`, `list[int]`, `list[bool]`,
  X a view of this memory at byte 8192 at depth 1, 2 or 4, six view kinds: keyed, 0 allocations, 0 hooks.
- N2: the same views inside a 2-D row, a 1-D Array argument and a scalar argument (54): keyed, 0 allocations, 0 hooks.
- B (an earlier element, the review's): `[one, E, one, X]`, E an accessor element (1 hook: its own read) or `"bad"`
  (0 hooks), X at depth 1, 3 or 7, three view kinds, three list types: keyed, 0 allocations.
- G (getter order in a 2-D argument): row g an accessor, row a a stored view: keyed, 0 allocations; hooks before the
  refusal = the accessor rows read before row a in the marshal's order (CPython's argument order; 1 when g < a, else 0).
- P (provenance, 36) and I (the intrinsic getter: a buffer obtained through
  `WebAssembly.Memory.prototype`'s `buffer` getter between two growths): keyed; I's JS-buffer twin (a transferred
  buffer) equals main.
- D (depth): `x` nested 32 / 1,024 / 8,192 / 16,384 deep, to a `float` parameter or as `[1, x]` to `list[float]`;
  innermost a number (equals main exactly), a JS-heap view (equals main), a view of this memory (keyed).
- Q (calls nested in caller code during the read phase, non-aliasing): equal main and CPython.
- H: caller code calling the module's raw `__alloc` during the read phase without releasing it: equals main and
  CPython (round 9: the read phase reserves each block as it is laid out; the round-8 `heap-moved-under-marshal`
  refusal is gone).
- W (round 9, the r8 review's witnesses and their axes): a getter that allocates through the module's `__alloc`, fills
  the allocation and restores the heap pointer (in a `list[float]` / `list[int]` / `list[bool]` element at several
  positions, a 2-D row, the second argument of `lt`), that grows memory doing so, that calls an OLDER shim copy (main's)
  on the same instance, that calls the kernel's export directly, and an unreleased allocation filled by a LATER hook:
  equal to main (whole observation, the pointers the kernel receives and the heap pointer at the kernel call) and to
  CPython.
- U (round 10, the r9 review's 1): the heap pointer set around 2 GiB and 4 GiB before the call (`fs`, `isum`, `bc`,
  `t1`, `t2`, `lt` whose two blocks straddle 2 GiB, the in-place `sc1` / `sc2`), the memory grown to cover it first or
  left to the commit's growth: equal to main (whole observation, the kernel's pointers, the arrays written back) and
  to CPython; a block whose end passes #625's limit is MemoryError on both.
- V (round 10, the r9 review's 2): a row getter (or a `list[float]` element getter) that grows the memory (five ways)
  and returns a view of the NEW buffer, or of the buffer it had before the growth, reached three ways, four view
  kinds: THE keyed refusal at that read (0 `__alloc` calls, no kernel call, the pointer back; the growth is the
  caller's); its twin returning a JS-heap row equals main or CPython.
- R (receivers of `grow` and `buffer`): head equals main (native semantics).
- E: the arms of the changed functions the families above do not take.

Every aliasing row (hooks before included) is judged: the keyed refusal, no `__alloc` call, no growth, no kernel call,
the heap pointer back where it was. Every non-aliasing row differing from main is a regression unless CPython's
value says main is the wrong one (`fixed`, `main-reads-row-again`); there is no residual class.

Every observation is written to `$E29D8_OBS_DIR` (default `plans/e29d10_observations/`) with `E29D8_RECORD=1`; the
evidence headline is printed by `plans/e29d10_headline.py` from those files alone.
"""
from __future__ import annotations

import gzip
import json
import os
import subprocess
from pathlib import Path

import pytest

import _e29d6_judge as JD
from conftest import gate, gate_node
from _old_shims import BASE, BEFORE_E29D, ffi_shim, shims_at
from test_e29d_growth import ROOT, SHIMS, chunk_path, export_names

J = JD.J
BASE_HOSTS = [*SHIMS, "gradio-chunk"]
# every host again under the browser condition (`process.getBuiltinModule` removed before the module loads)
HOSTS = [*BASE_HOSTS, *(h + "+browser" for h in BASE_HOSTS)]
OBS_DIR = Path(os.environ.get("E29D8_OBS_DIR") or ROOT / "plans" / "e29d10_observations")
OBSERVER = ROOT / "tests" / "sweep_judge" / "v8_observe.mjs"
KEY = JD.KEY

KERNELS = '''from pythscribe import wasm, Array, float64


@wasm
def fs(xs: list[float]) -> float:
    s = 0.0
    for i in range(len(xs)):
        s = s + xs[i]
    return s


@wasm
def isum(xs: list[int]) -> int:
    s = 0
    for i in range(len(xs)):
        s = s + xs[i]
    return s


@wasm
def bc(xs: list[bool]) -> int:
    s = 0
    for i in range(len(xs)):
        if xs[i]:
            s = s + 1
    return s


@wasm
def t1(a: Array[float64]) -> float:
    s = 0.0
    for i in range(len(a)):
        s = s + a[i]
    return s


@wasm
def t2(a: Array[float64, 2]) -> float:
    s = 0.0
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s


@wasm
def lt(xs: list[float], a: Array[float64, 2]) -> float:
    s = xs[0]
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s


@wasm
def fx(x: float) -> float:
    return x + 1.0


@wasm
def sc1(a: Array[float64]) -> None:
    for i in range(len(a)):
        a[i] = a[i] * 1.5


@wasm
def sc2(a: Array[float64, 2]) -> None:
    for i in range(len(a)):
        for j in range(a.shape[1]):
            a[i, j] = a[i, j] * 1.5


@wasm
def gl(n: int, xs: list[float]) -> int:
    ys = [0.5] * n
    return len(ys) + len(xs)
'''

VIEWS = ["f64", "f32", "i32", "u8", "bi64", "dv"]
DEPTHS = [1, 2, 4]
LISTS = {"fs": ("list[float]", "1"), "isum": ("list[int]", "1"), "bc": ("list[bool]", "true")}
TYPES = {"fs": ["list[float]"], "isum": ["list[int]"], "bc": ["list[bool]"], "t1": ["Array[float64]"],
         "t2": ["Array[float64, 2]"], "lt": ["list[float]", "Array[float64, 2]"], "fx": ["float"], "gl": ["int", "list[float]"],
         "sc1": ["Array[float64]"], "sc2": ["Array[float64, 2]"]}
RT = {"fs": "float", "isum": "int", "bc": "int", "t1": "float", "t2": "float", "lt": "float", "fx": "float", "gl": "int", "sc1": "None", "sc2": "None"}
GROWS = ["export", "proto", "method", "shim"]
WHEN = ["before", "between", "after"]


def _wrap(path: str, depth: int) -> str:
    """The element path inside the refused element: `X` at depth 1, `[X]` at depth 2, ..."""
    return "".join("[0]" for _ in range(depth - 1))


def plan() -> list[dict]:
    out = []
    # N: nested in a scalar list (the reviewer's 108)
    for fn, (_t, one) in LISTS.items():
        for pos in (1, 0):
            for depth in DEPTHS:
                for view in VIEWS:
                    for mem in ("this", "js"):
                        k = pos
                        out.append({"fam": "N", "fn": fn, "pos": pos, "depth": depth, "view": view, "mem": mem,
                                    "one": one, "alias": mem == "this", "hooks_before": 0,
                                    "where": f"param 0[{k}]{_wrap('', depth)}"})
    # N2: the same views elsewhere (pre-pass)
    for ctx in ("row", "arr1", "scalar"):
        for depth in DEPTHS:
            for view in VIEWS:
                for mem in ("this", "js"):
                    fn = {"row": "t2", "arr1": "t1", "scalar": "fx"}[ctx]
                    where = {"row": "param 0 row 1", "arr1": "param 0[0]", "scalar": "param 0"}[ctx]
                    if ctx == "row":
                        where += _wrap("", depth + 1) if depth > 0 else ""
                        where = "param 0 row 1" + "".join("[0]" for _ in range(depth))
                    elif ctx == "arr1":
                        where = "param 0" + "".join("[0]" for _ in range(depth))
                    else:
                        where = "param 0" + "".join("[0]" for _ in range(depth - 1))
                    out.append({"fam": "N2", "fn": fn, "ctx": ctx, "depth": depth, "view": view, "mem": mem,
                                "alias": mem == "this", "hooks_before": 0, "where": where})
    # G: getter order in a 2-D argument (four rows of three)
    for g in range(4):
        for a in range(4):
            if a != g:
                out.append({"fam": "G", "fn": "t2", "g": g, "a": a, "produced": False, "alias": True,
                            "hooks_before": 1 if g < a else 0, "where": f"param 0 row {a}"})
        out.append({"fam": "G", "fn": "t2", "g": g, "a": None, "produced": False, "alias": False})
        out.append({"fam": "G", "fn": "t2", "g": g, "a": None, "produced": True, "alias": True,
                    "hooks_before": 1, "where": f"param 0 row {g}"})
        for a in range(g + 1, 4):
            # the accessor REPLACES a later stored row (checked by the pre-pass on the JS heap) with a view of this
            # memory: the marshal reads a new object there and tests it at its read
            out.append({"fam": "G", "fn": "t2", "g": g, "a": None, "swap": a, "produced": False, "alias": True,
                        "hooks_before": 1, "where": f"param 0 row {a}"})
    for a in range(4):
        out.append({"fam": "G", "fn": "lt", "g": None, "a": a, "produced": False, "alias": True,
                    "hooks_before": 0, "where": f"param 1 row {a}"})
    out.append({"fam": "G", "fn": "lt", "g": None, "a": None, "produced": False, "alias": False})
    # P: provenance (36)
    for grow in GROWS:
        for when in WHEN:
            for view in ("f64", "u8", "dv"):
                out.append({"fam": "P", "fn": "gl", "grow": grow, "when": when, "view": view, "alias": True,
                            "hooks_before": 0, "where": "param 1"})
    # B: an earlier element (an accessor, or "bad"), then the view (the review's)
    for fn, (_t, one) in LISTS.items():
        for early in ("getter", "bad", "getter-view"):
            for depth in (1, 3, 7):
                for view in ("f64", "u8", "dv"):
                    for mem in ("this", "js"):
                        out.append({"fam": "B", "fn": fn, "early": early, "depth": depth, "view": view, "mem": mem,
                                    "one": one, "alias": mem == "this", "hooks_before": 0 if early == "bad" else 1,
                                    "where": ("param 0[1]" if early == "getter-view" else "param 0[3]")
                                    + "".join("[0]" for _ in range(depth - 1))})
    # I: the intrinsic getter between two growths (and its JS twin: a transferred buffer, main's detached text)
    for grow in GROWS:
        for how in ("descriptor", "reflect"):
            for view in ("f64", "u8", "dv"):
                out.append({"fam": "I", "fn": "gl", "grow": grow, "how": how, "view": view, "alias": True,
                            "hooks_before": 0, "where": "param 1"})
    out.append({"fam": "I", "fn": "gl", "grow": "none", "how": "transferred", "view": "f64", "alias": False,
                "pinned": "detached"})
    # D: depth (iterative scan: main's exact error; the key for a view of this memory)
    for depth in (32, 1024, 8192, 16384):
        for ctx in ("scalar", "list"):
            for inner in ("number", "js", "this"):
                where = ("param 0" if ctx == "scalar" else "param 0[1]") + "".join("[0]" for _ in range(depth - 1))
                out.append({"fam": "D", "fn": "fx" if ctx == "scalar" else "fs", "ctx": ctx, "depth": depth,
                            "inner": inner, "alias": inner == "this", "hooks_before": 0, "where": where})
    # Q: calls nested in caller code during the read phase (non-aliasing)
    for q in ("list-nested-list", "list-nested-grow", "row-nested-list", "list-then-row-nested", "long-list-nested",
              "nested-nested", "row-foreign-new-buffer"):
        out.append({"fam": "Q", "fn": "lt" if q == "list-then-row-nested" else "t2" if q in ("row-nested-list", "row-foreign-new-buffer") else "fs",
                    "q": q, "alias": False})
    # S: a SHARED memory (its buffers never detach): a row over the buffer it had before a growth, or over its current one
    for which in ("old", "current"):
        for row in (0, 1, 2):
            out.append({"fam": "S", "fn": "t2", "which": which, "row": row, "alias": True, "hooks_before": 0,
                        "where": f"param 0 row {row}"})
    # H: a raw allocation by caller code under the read phase, never released (equal main)
    for fn in ("fs", "t2"):
        out.append({"fam": "H", "fn": fn, "alias": False})
    # W: the r8 review's witnesses (a getter that allocates, fills and restores; an older shim copy; ...) and their axes
    for fn in ("fs", "isum", "bc"):
        for at in (0, 1, 2):
            out.append({"fam": "W", "fn": fn, "w": "restore", "at": at, "n": 3, "alias": False})
    for at in (5, 31, 32, 40, 63):
        out.append({"fam": "W", "fn": "fs", "w": "restore", "at": at, "n": 64, "alias": False})
    for w in ("restore-grow", "older", "older-grow", "export", "export-keep", "nested-older-restore"):
        out.append({"fam": "W", "fn": "fs", "w": w, "at": 1, "n": 3, "alias": False})
    for w in ("restore", "restore-grow", "older", "export-keep"):
        for at in (0, 1):
            out.append({"fam": "W", "fn": "t2", "w": w, "at": at, "alias": False})
    for w in ("restore", "older", "keep-then-fill", "reset-to-start"):
        out.append({"fam": "W", "fn": "lt", "w": w, "at": 1, "alias": False})
    # U: unsigned offsets around 2 GiB and 4 GiB (the r9 review's 1)
    for fn in ("fs", "isum", "bc", "t1", "t2", "lt", "sc1", "sc2"):
        for at in U_AT:
            for pre in ("grown", "commit"):
                if at >= 2 ** 32 - 64 and pre == "commit" and fn not in ("fs", "t2"):
                    continue
                out.append({"fam": "U", "fn": fn, "at": at, "pre": pre, "alias": False, "limit": u_over(fn, at)})
    # V: a getter that grows the memory and returns a view of its new (or old) buffer (the r9 review's 2)
    for fn, gs in (("t2", (0, 1)), ("lt", (1,)), ("fs", (1,))):
        for g in gs:
            for how in V_HOW:
                for view in (("f64", "u8", "dv", "nested") if fn != "fs" else ("f64", "u8", "dv")):
                    for which in ("new", "old"):
                        for get in (("prop", "reflect", "descriptor") if which == "new" and view == "f64" else ("prop",)):
                            pi = 1 if fn == "lt" else 0
                            where = f"param {pi} row {g}" if fn != "fs" else f"param 0[{g}]"
                            out.append({"fam": "V", "fn": fn, "g": g, "how": how, "view": view, "which": which,
                                        "get": get, "alias": True, "hooks_before": 1,
                                        "where": where + ("[0]" if view == "nested" else ""), "grows": how != "grow0"})
                if fn != "fs":
                    out.append({"fam": "V", "fn": fn, "g": g, "how": how, "view": "js", "which": "new", "get": "prop",
                                "alias": False})
    # R: receivers
    for r in ("grow-other", "grow-invalid", "grow-self", "grow-other-shim", "buffer-other", "buffer-invalid",
              "buffer-self", "grow-then-call"):
        out.append({"fam": "R", "fn": "fs", "rcv": r, "alias": False})
    out += plan_edges()
    for i, c in enumerate(out):
        c["id"] = i
    return out


U_AT = [2 ** 31 - 16, 2 ** 31 - 8, 2 ** 31 - 4, 2 ** 31, 2 ** 31 + 4, 2 ** 31 + 8,
        2 ** 32 - 64, 2 ** 32 - 40, 2 ** 32 - 32, 2 ** 32 - 16]
V_HOW = ["grow1", "grow0", "proto", "shim", "export"]
HEAP_LIMIT = 2 ** 32 - 8


def u_blocks(fn: str) -> list[int]:
    """The block sizes a U case lays out, in parameter order (header + elements, each rounded up to 8)."""
    r8 = lambda b: b + (8 - b % 8) % 8  # noqa: E731
    return {"fs": [r8(8 + 2 * 8)], "isum": [r8(8 + 2 * 8)], "bc": [r8(8 + 3 * 4)], "t1": [r8(16 + 2 * 8)],
            "t2": [r8(16 + 4 * 8)], "lt": [r8(8 + 3 * 8), r8(16 + 4 * 8)], "sc1": [r8(16 + 2 * 8)],
            "sc2": [r8(16 + 4 * 8)]}[fn]


def u_over(fn: str, at: int) -> bool:
    """Whether a U case's blocks, laid out from the aligned `at`, end past #625's limit (CPython's MemoryError)."""
    p = at + (8 - at % 8) % 8
    for b in u_blocks(fn):
        p = p + b
        if p > HEAP_LIMIT:
            return True
        p = p + (8 - p % 8) % 8
    return False


def _seq(n: int) -> list[float]:
    return [0.25 + 0.5 * k for k in range(n)]


def plan_edges() -> list[dict]:
    """Family E: the arms of the changed functions the families above do not take, each judged against main's exact
    record (`expect` "main"), CPython's value (`expect` "cp": the value is computed here), or a pinned record."""
    out = []
    E = lambda name, fn, expect, **kw: out.append({"fam": "E", "name": name, "fn": fn, "expect": expect, "alias": False, **kw})  # noqa: E731
    for j in range(32):
        E(f"f64-bad-{j}", "fs", "main", j=j)
    for j in range(1, 32):
        xs = _seq(64)
        xs[j - 1] = 2.5
        xs[j] = 1.5
        E(f"f64-live-{j}", "fs", "cp", j=j, value=sum(xs))
    xs = _seq(64)
    xs[5] = 2.5
    E("f64-block-redo", "fs", "cp", value=sum(xs))
    E("f64-slow-box", "fs", "cp", value=1.5 + 2.75)
    E("f64-slow-redo", "fs", "cp", value=1.5 + 2.5 + 3.25)
    for j in range(8):
        E(f"i64-bad-{j}", "isum", "main", j=j)
        E(f"bool-bad-{j}", "bc", "main", j=j)
    for name, fn in (("i64-range", "isum"), ("i64-unsafe", "isum"), ("rb-bool-plain", "bc"), ("rb-int-bi64", "isum"),
                     ("rb-int-i32", "isum"), ("rb-f32", "fs"), ("wb-drift", "fs"), ("aw1-ok", "sc1"), ("aw1-tag", "sc1"),
                     ("aw1-ndim", "sc1"), ("aw1-len", "sc1"), ("aw2-rowcount", "sc2"),
                     ("aw2-len", "sc2"), ("scan-cycle", "fx"), ("row-ragged", "t2"), ("elem-nonintrinsic-hole", "t2"),
                     ("elem-nested-accessor", "fx"), ("elem-nested-nonintrinsic", "fx"), ("scan-proxy", "fx"),
                     # round 8: the refusal scan's arms (a revoked Proxy, a Proxy whose descriptor trap breaks an
                     # invariant), a list too long for the heap (refused before any element is read)
                     ("scan-revoked", "fx"), ("scan-proxy-length", "fx"), ("scan-gopd-throws", "fx"), ("list-too-long", "fs"),
                     # round 10: the argument record's arms (`snapshotArgs`, the record keys past the precomputed 64)
                     ("args-record", "fx"), ("args-not-array", "fx"), ("args-record-bad-n", "fx"), ("args-count", "fx"),
                     ("args-wide", "fx")):
        E(name, fn, "main")
    # an allocator that places blocks elsewhere than the bump layout predicts: the blocks are moved to their offsets
    E("alloc-elsewhere", "fs", "cp", value=1.5 + 2.25 + 3.0)
    # row 0 detached by row 1's getter AFTER row 0 was read: it crossed at its read (CPython evaluated it), so the
    # kernel sums its values (round 7 refused the call: it copied the rows after the last row's read)
    E("row-detached-mid", "t2", "cp", value=1.5 + 2.5 + 0.0 + 0.0)
    E("alloc-elsewhere-2d", "t2", "cp", value=0.5 + 1.0 + 1.5 + 2.0)
    # round 10: two blocks under that allocator (the second block is placed after the first was moved)
    E("alloc-elsewhere-two", "lt", "cp", value=1.5 + 0.5 + 1.0 + 1.5 + 2.0)
    # head's own contract where main differs (main reads a spoofed view at the wrong width, or a detached row as empty)
    for name, fn, msg in (
            ("a1-tagspoof", "t1", "pythscribe ffi: t1 param 0: Array[float64] expects a Float64Array buffer (dtype/width "
                                  "match); got a view that is not one — refused (never read at the wrong width)"),
            ("row-detached-before", "t2", "pythscribe ffi: t2 param 0: Array[float64, 2] row 0's buffer is detached (its "
                                          "storage is gone: a memory growth or a transfer) — refused, never read as empty"),
            # main calls the caller's row's own `set` (a plain Array has none: a TypeError of the harness's object)
            ("aw2-notta", "sc2", "pythscribe ffi: sc2 param 0: 2-D array out-parameter row 0 is not a Float64Array buffer "
                                 "— refused"),
            ("aw2-dv-other", "sc2", "pythscribe ffi: sc2 param 0: 2-D array out-parameter row 0 is not a Float64Array "
                                    "buffer — refused")):
        E(name, fn, "raw", want={"js": "error", "name": "Error" if fn == "sc2" else "RangeError", "message": msg, "args": None})
    for name, fn, where in (("scan-memory", "fx", "param 0"), ("scan-buffer", "fx", "param 0"),
                            ("scan-sparse", "fx", "param 0[0][1500000]"),
                            ("aw2-dv-alias", "sc2", "param 0 row 0")):
        E(name, fn, "raw", key=True, want={"js": "error", "name": "RangeError", "message": JD.refusal_message(fn, where),
                                           "args": None})
    return out


# ------------------------------------------------------------------------------------------- the runner
RUNNER = r'''
import { readFileSync } from "node:fs";
import { observe, observeError, emit } from "__OBSERVER__";
if (process.env.E29D8_BROWSER === "1") delete process.getBuiltinModule; // the browser condition: no Node probe
// coverage conditions: a realm whose WebAssembly.Memory.prototype is frozen (its getter cannot be replaced), and a
// realm where another pythscribe module loaded first (the shared registry is reused)
if (process.env.E29D8_FROZEN === "1") Object.freeze(WebAssembly.Memory.prototype);
if (process.env.E29D8_SECOND === "1") await import(process.argv[2] + "?first-module");
const mod = await import(process.argv[2]);
const call = mod[process.argv[4]], instantiate = mod[process.argv[5]];
// an OLDER shim copy (origin/main's, of the same host) loaded beside the one under test: W's getters call it
const older = process.env.E29D9_OLDER ? await import(process.env.E29D9_OLDER) : null;
const olderCall = older === null ? null : older[process.env.E29D9_OLDER_CALL];
const art = process.argv[3];
const cases = JSON.parse(readFileSync(process.argv[6], "utf-8"));
const TYPES = __TYPES__, RT = __RT__;
const wasmOf = (fn) => readFileSync(`${art}/${fn}/${fn}.wasm`);
const BUF = Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get;
const live = (m) => Reflect.apply(BUF, m, []);
function mkView(kind, buf, off) {
  switch (kind) {
    case "f64": return new Float64Array(buf, off, 2);
    case "f32": return new Float32Array(buf, off, 4);
    case "i32": return new Int32Array(buf, off, 4);
    case "u8": return new Uint8Array(buf, off, 16);
    case "bi64": return new BigInt64Array(buf, off, 2);
    default: return new DataView(buf, off, 16);
  }
}
function viewBuf(v) { return ArrayBuffer.isView(v) ? v.buffer : null; }
function bytesOf(v) {
  const b = viewBuf(v);
  if (b === null || b.byteLength === 0) return null;
  return Array.from(new Uint8Array(b, v.byteOffset, v.byteLength)).join(",");
}
const nest = (x, depth) => { let v = x; for (let d = 1; d < depth; d++) v = [v]; return v; };
async function kernelOf(fn, st) {
  const k = await instantiate(wasmOf(fn));
  const real = k.exports;
  const ex = {};
  for (const n of Object.keys(real)) ex[n] = real[n];
  const ra = real.__alloc;
  ex.__alloc = (n) => { st.allocs++; return ra(n); };
  const rf = real[fn];
  ex[fn] = (...a) => { st.kcalls++; st.kargs = a.map((x) => (typeof x === "bigint" ? String(x) : x)); st.hpAtCall = real.__heap_ptr ? real.__heap_ptr.value : null; return rf(...a); };
  return { k: { ...k, exports: ex }, real, mem: real.memory };
}
class Box extends Number { #pyFloatBrand; static __pyIsBox(o) { return #pyFloatBrand in o; } }
{ const __pyFloatBoxRegistry = globalThis[Symbol.for("pythscribe.float-box-checkers/2")]; if (typeof __pyFloatBoxRegistry === "function") __pyFloatBoxRegistry(Box.__pyIsBox); }
const seq = (n) => { const a = new Array(n); for (let k = 0; k < n; k++) a[k] = 0.25 + 0.5 * k; return a; };
const obsList = (a) => { const o = []; for (let k = 0; k < a.length; k++) o.push(observe(a[k])); return o; };
async function edge(c, k, real, mem, st) {
  const T = TYPES[c.fn], O = { returnType: RT[c.fn] };
  const grow = () => call(k, "fs", ["list[float]"], [new Array(300000).fill(0.5)], { returnType: "float" });
  const getter = (a, j, v, act) => Object.defineProperty(a, j, { get() { st.hooks++; if (act) act(); return v; }, enumerable: true, configurable: true });
  const wrap = (f) => { const e = {}; for (const n of Object.keys(k.exports)) e[n] = k.exports[n]; e[c.fn] = f; return { ...k, exports: e }; };
  const rf = real[c.fn];
  let args, kk = k, opts = O, after = null, types = T;
  const n = c.name;
  if (n.startsWith("f64-bad-")) { args = [seq(64)]; args[0][c.j] = "x"; }
  else if (n.startsWith("f64-live-")) { const a = seq(64); a[c.j] = new Box(1.5); getter(a, c.j - 1, 2.5, grow); args = [a]; }
  else if (n === "f64-block-redo") { const a = seq(64); getter(a, 5, 2.5, grow); args = [a]; }
  else if (n === "f64-slow-box") { args = [[new Box(1.5), 2.75]]; }
  else if (n === "f64-slow-redo") { const a = [new Box(1.5), 0, 3.25]; getter(a, 1, 2.5, grow); args = [a]; }
  else if (n.startsWith("i64-bad-")) { args = [Array.from({ length: 16 }, (_, q) => q)]; args[0][c.j] = true; }
  else if (n.startsWith("bool-bad-")) { args = [Array.from({ length: 16 }, (_, q) => q % 2 === 0)]; args[0][c.j] = 1; }
  else if (n === "i64-range") args = [[1, 2n ** 64n]];
  else if (n === "i64-unsafe") args = [[1, 2 ** 53]];
  else if (n === "rb-bool-plain") { args = [[true, false, true]]; opts = { ...O, readBack: [0] }; after = args[0]; }
  else if (n === "rb-int-bi64") { args = [BigInt64Array.from([1n, 2n])]; opts = { ...O, readBack: [0] }; after = args[0]; }
  else if (n === "rb-int-i32") { args = [Int32Array.from([3, 4])]; opts = { ...O, readBack: [0] }; after = args[0]; }
  else if (n === "rb-f32") { args = [Float32Array.from([1.5, 2.5])]; opts = { ...O, readBack: [0] }; after = args[0]; }
  else if (n === "wb-drift") { kk = wrap((p) => { const r = rf(p); new DataView(mem.buffer).setInt32(Number(p), 3, true); return r; }); args = [[1.5, 2.5]]; opts = { ...O, readBack: [0] }; }
  else if (n === "aw1-ok") { args = [Float64Array.from([1.5, 2.5])]; after = args[0]; }
  else if (n === "aw1-tag" || n === "aw1-ndim" || n === "aw1-len") {
    const at = n === "aw1-tag" ? 0 : n === "aw1-ndim" ? 4 : 8;
    kk = wrap((p) => { const r = rf(p); new DataView(mem.buffer).setInt32(Number(p) + at, 7, true); return r; }); args = [Float64Array.from([1.5, 2.5])];
  } else if (n.startsWith("aw2-")) {
    const arr = [Float64Array.from([1.5, 2.5]), Float64Array.from([3.5, 4.5])];
    const act = n === "aw2-rowcount" ? () => arr.push(new Float64Array(2)) : n === "aw2-notta" ? () => { arr[0] = [1, 2]; }
      : n === "aw2-len" ? () => { arr[0] = new Float64Array(5); } : n === "aw2-dv-other" ? () => { arr[0] = new DataView(new ArrayBuffer(16)); }
      : () => { arr[0] = new DataView(mem.buffer, 8192, 16); };
    kk = wrap((p) => { const r = rf(p); act(); return r; }); args = [arr];
  } else if (n === "row-ragged") args = [[new Float64Array(2), new Float64Array(3)]];
  else if (n === "elem-nonintrinsic-hole") { const a = [new Float64Array(2), , new Float64Array(2)]; Object.setPrototypeOf(a, Object.create(Array.prototype)); args = [a]; }
  else if (n === "elem-nested-accessor") { const a = [0]; getter(a, 0, 1.5); args = [a]; }
  else if (n === "elem-nested-nonintrinsic") { const a = [1.5, , 2]; Object.setPrototypeOf(a, Object.create(Array.prototype)); args = [a]; }
  else if (n === "scan-proxy") args = [new Proxy([1.5], {})];
  else if (n === "scan-cycle") { const a = [1.5, [2.5]]; a[1].push(a); a.push(a); args = [a]; }
  else if (n === "scan-memory") args = [mem];
  else if (n === "scan-revoked") { const p = Proxy.revocable([1.5], {}); p.revoke(); args = [[p.proxy]]; }
  else if (n === "scan-proxy-length") {
    args = [[new Proxy([1.5], { getOwnPropertyDescriptor(t, key) { return key === "length" ? { value: "x", writable: true, enumerable: false, configurable: false } : Reflect.getOwnPropertyDescriptor(t, key); } })]];
  }
  else if (n === "scan-gopd-throws") args = [[new Proxy([1.5], { getOwnPropertyDescriptor() { throw new Error("trap"); } })]];
  else if (n === "list-too-long") args = [new Array(600000000)];
  else if (n === "args-record") args = { n: 1, a0: 2.5 };
  else if (n === "args-not-array") args = 5;
  else if (n === "args-record-bad-n") args = { n: -1 };
  else if (n === "args-count") args = [1.5, 2.5];
  else if (n === "args-wide") { types = Array.from({ length: 70 }, () => "float"); args = Array.from({ length: 70 }, (_, q) => q + 0.5); }
  else if (n === "scan-sparse") { const a = []; a.length = 2000000; a[1500000] = new Float64Array(mem.buffer, 8192, 2); args = [[a]]; }
  else if (n === "alloc-elsewhere" || n === "alloc-elsewhere-2d" || n === "alloc-elsewhere-two") {
    const e = {}; for (const q of Object.keys(k.exports)) e[q] = k.exports[q];
    const ra = real.__alloc;
    e.__alloc = (sz) => ra(sz + 64) + 64; // 64 bytes past the bump pointer (still 8-aligned)
    kk = { ...k, exports: e };
    args = n === "alloc-elsewhere" ? [[1.5, 2.25, 3.0]] : n === "alloc-elsewhere-two" ? [[1.5, 2.25], [Float64Array.from([0.5, 1.0]), Float64Array.from([1.5, 2.0])]]
      : [[Float64Array.from([0.5, 1.0]), Float64Array.from([1.5, 2.0])]];
  }
  else if (n === "scan-buffer") args = [mem.buffer];
  else if (n === "a1-tagspoof") { const a = BigInt64Array.from([1n, 2n]); Object.defineProperty(a, "constructor", { value: Float64Array }); args = [a]; }
  else if (n === "row-detached-before") { const r0 = new Float64Array(2); r0.buffer.transfer(); args = [[r0, new Float64Array(2)]]; }
  else if (n === "row-detached-mid") { const r0 = Float64Array.from([1.5, 2.5]); const a = [r0, new Float64Array(2)]; getter(a, 1, new Float64Array(2), () => r0.buffer.transfer()); args = [a]; }
  else throw new Error("no edge " + n);
  const res = { extra: { hooks: 0 } };
  st.kcalls = 0; st.allocs = 0; st.hooks = 0;
  try { const r = call(kk, c.fn, types, args, opts); res.raw = observe(r.value); }
  catch (e) { res.raw = observeError(e); if (e && typeof e === "object") { res.key = typeof e.key === "string" ? e.key : null; res.finding = typeof e.finding === "string" ? e.finding : null; } }
  res.extra = { hooks: st.hooks, after: after === null ? null : obsList(after) };
  return res;
}
const out = [];
for (const c of cases) {
  const st = { allocs: 0, kcalls: 0, hooks: 0 };
  const rec = { id: c.id };
  let target = null, args, fn = c.fn;
  try {
    let { k, real, mem } = await kernelOf(fn, st); // eslint-disable-line prefer-const
    const js = new ArrayBuffer(65536);
    const bufFor = (m) => (m === "this" ? mem.buffer : js);
    if (c.fam === "N") {
      target = mkView(c.view, bufFor(c.mem), 8192);
      const one = c.fn === "bc" ? true : c.fn === "isum" ? 1 : 1.5;
      const x = nest(target, c.depth);
      args = [c.pos === 1 ? [one, x] : [x, one, one]];
    } else if (c.fam === "N2") {
      target = mkView(c.view, bufFor(c.mem), 8192);
      if (c.ctx === "row") args = [[Float64Array.from([1, 2, 3]), nest(target, c.depth + 1)]];
      else if (c.ctx === "arr1") args = [nest(target, c.depth + 1)];
      else args = [nest(target, c.depth)];
    } else if (c.fam === "G") {
      const rows = [0, 1, 2, 3].map((r) => Float64Array.from([r + 0.3, r + 1.5, r + 2.5]));
      if (c.a !== null) { target = new Float64Array(mem.buffer, 8192, 3); target.set([7, 8, 9]); rows[c.a] = target; }
      const arr = rows.slice();
      if (c.g !== null) {
        const keep = rows[c.g];
        let made = null;
        Object.defineProperty(arr, c.g, { get() {
          st.hooks++;
          if (c.swap !== undefined) { target = new Float64Array(mem.buffer, 8192, 3); arr[c.swap] = target; return keep; }
          if (!c.produced) return keep; made = new Float64Array(mem.buffer, 8192, 3); target = made; return made;
        }, enumerable: true, configurable: true });
      }
      args = c.fn === "lt" ? [[0.25, 1, 2], arr] : [arr];
    } else if (c.fam === "P") {
      const growOnce = async () => {
        if (c.grow === "export") { const p = real.__alloc(16); new Int32Array(live(mem), p, 2).fill(0); real.gl(300000n, p); }
        else if (c.grow === "proto") WebAssembly.Memory.prototype.grow.call(mem, 8);
        else if (c.grow === "method") mem.grow(8);
        else call(k, "gl", ["int", "list[float]"], [300000, []], { returnType: "int" });
      };
      if (c.when === "before") target = mkView(c.view, mem.buffer, 8192);
      await growOnce();
      if (c.when === "between") target = mkView(c.view, mem.buffer, 8192);
      await growOnce();
      if (c.when === "after") target = mkView(c.view, mem.buffer, 8192);
      args = [1, target];
    } else if (c.fam === "B") {
      target = mkView(c.view, bufFor(c.mem), 8192);
      const one = c.fn === "bc" ? true : c.fn === "isum" ? 1 : 1.5;
      const a = [one, one, one, nest(target, c.depth)];
      if (c.early === "getter") Object.defineProperty(a, 1, { get() { st.hooks++; return one; }, enumerable: true, configurable: true });
      else if (c.early === "getter-view") {
        // the element's accessor RETURNS the view (at depth): read only by the walk, decided at that read
        const v = nest(target, c.depth);
        a[3] = one;
        Object.defineProperty(a, 1, { get() { st.hooks++; return v; }, enumerable: true, configurable: true });
      } else a[1] = "bad";
      args = [a];
    } else if (c.fam === "I") {
      const growOnce = () => {
        if (c.grow === "export") { const p = real.__alloc(16); new Int32Array(live(mem), p, 2).fill(0); real.gl(300000n, p); }
        else if (c.grow === "proto") WebAssembly.Memory.prototype.grow.call(mem, 8);
        else if (c.grow === "method") mem.grow(8);
        else call(k, "gl", ["int", "list[float]"], [300000, []], { returnType: "int" });
      };
      if (c.how === "transferred") {
        const ab = new ArrayBuffer(64);
        target = mkView(c.view, ab, 0);
        ab.transfer();
      } else {
        growOnce();
        // the buffer between the growths, through the realm's intrinsic getter as the caller reaches it
        const b = c.how === "descriptor" ? Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get.call(mem)
          : Reflect.get(WebAssembly.Memory.prototype, "buffer", mem);
        target = mkView(c.view, b, 8192);
        growOnce();
      }
      args = [1, target];
    } else if (c.fam === "D") {
      const inner = c.inner === "number" ? 1 : (target = new Float64Array(c.inner === "this" ? mem.buffer : new ArrayBuffer(64), c.inner === "this" ? 8192 : 0, 2));
      const x = nest(inner, c.depth);
      args = c.ctx === "scalar" ? [x] : [[1.5, x]];
    } else if (c.fam === "Q") {
      const getter = (a, j, act) => { const v = a[j]; Object.defineProperty(a, j, { get() { st.hooks++; return act(v); }, enumerable: true, configurable: true }); };
      // a nested call of THIS kernel worth 2.5, and one that grows its memory
      const two = () => [Float64Array.from([0.25, 0.5]), Float64Array.from([0.75, 1])];
      const nested = (v) => v + (c.fn === "fs" ? call(k, "fs", ["list[float]"], [[0.25, 0.5, 0.75, 1]], { returnType: "float" })
        : c.fn === "t2" ? call(k, "t2", ["Array[float64, 2]"], [two()], { returnType: "float" })
          : call(k, "lt", ["list[float]", "Array[float64, 2]"], [[0.25], [Float64Array.from([0.5, 0.75, 1])]], { returnType: "float" })).value;
      const big = () => { c.fn === "lt" ? call(k, "lt", ["list[float]", "Array[float64, 2]"], [new Array(300000).fill(0.5), [new Float64Array(1)]], { returnType: "float" })
        : c.fn === "t2" ? call(k, "t2", ["Array[float64, 2]"], [[new Float64Array(300000)]], { returnType: "float" })
          : call(k, "fs", ["list[float]"], [new Array(300000).fill(0.5)], { returnType: "float" }); };
      const rows = () => [0, 1, 2].map((r) => Float64Array.from([r + 0.5, r + 1.25, r + 2]));
      if (c.q === "list-nested-list") { const a = [0.5, 1.5, 2.5, 3.5]; getter(a, 1, nested); args = [a]; }
      else if (c.q === "list-nested-grow") { const a = Array.from({ length: 40 }, (_, j) => j + 0.5); getter(a, 7, (v) => { big(); return v; }); args = [a]; }
      else if (c.q === "row-nested-list") { const a = rows(); getter(a, 1, (v) => { nested(0); return v; }); args = [a]; }
      else if (c.q === "list-then-row-nested") { const a = rows(); getter(a, 2, (v) => { nested(0); big(); return v; }); args = [Array.from({ length: 70 }, (_, j) => j * 0.25), a]; }
      else if (c.q === "long-list-nested") { const a = Array.from({ length: 200 }, (_, j) => j + 0.125); getter(a, 150, nested); args = [a]; }
      else if (c.q === "row-foreign-new-buffer") {
        // row 1's getter grows ANOTHER instance's memory, makes row 2 a view of its NEW buffer where that instance's
        // next list will land, holding [7, 8, 9]; row 3's getter makes that list ([1, 1, 1]). CPython reads row 2 when
        // it is evaluated: [7, 8, 9]
        const k2 = await instantiate(wasmOf("fs"));
        const a = [0, 1, 2, 3].map((r) => Float64Array.from([r + 0.5, r + 1.25, r + 2]));
        getter(a, 1, (v) => {
          call(k2, "fs", ["list[float]"], [new Array(300000).fill(0.5)], { returnType: "float" });
          const x = (k2.exports.__heap_ptr.value + 7) & ~7;
          const w = new Float64Array(k2.exports.memory.buffer, x + 8, 3);
          w.set([7, 8, 9]);
          a[2] = w;
          return v;
        });
        getter(a, 3, (v) => { call(k2, "fs", ["list[float]"], [[1, 1, 1]], { returnType: "float" }); return v; });
        args = [a];
      }
      else { const a = [0.5, 1.5, 2.5]; getter(a, 1, (v) => v + call(k, "fs", ["list[float]"], [(() => { const b = [1, 2, 3]; getter(b, 2, nested); return b; })()], { returnType: "float" }).value); args = [a]; }
    } else if (c.fam === "S") {
      // the kernel's memory replaced by a shared one (its buffer handed out, then the memory grown: the old
      // SharedArrayBuffer stays readable and still views the memory): refused by key before anything is allocated
      const sm = new WebAssembly.Memory({ initial: 1, maximum: 4, shared: true });
      const old = sm.buffer;
      sm.grow(1);
      const buf = c.which === "old" ? old : sm.buffer;
      target = new Float64Array(buf, 8192, 3);
      const rows = [0, 1, 2].map((r) => Float64Array.from([r + 0.5, r + 1, r + 2]));
      rows[c.row] = target;
      args = [rows];
      k = { ...k, exports: { ...k.exports, memory: sm } };
    } else if (c.fam === "H") {
      if (c.fn === "fs") {
        const a = [0.5, 1.5, 2.5];
        Object.defineProperty(a, 1, { get() { st.hooks++; real.__alloc(64); return 1.5; }, enumerable: true, configurable: true });
        args = [a];
      } else {
        const a = [0, 1].map((r) => Float64Array.from([r + 0.5, r + 2]));
        const keep = a[1];
        Object.defineProperty(a, 1, { get() { st.hooks++; real.__alloc(64); return keep; }, enumerable: true, configurable: true });
        args = [a];
      }
    } else if (c.fam === "W") {
      // a getter on element / row `at` returning the value it replaced, after caller code that allocates
      const hp = real.__heap_ptr;
      const hp0w = hp.value;
      const fill = (p, n) => { const q = (p + 7) & ~7; const m = Math.floor((p + n - q) / 8); if (m > 0) new Float64Array(live(mem), q, m).fill(999); };
      const junk = (big) => {
        const L = big ? new Array(300000).fill(99) : [99, 1, 2, 3];
        if (c.fn === "fs") return [L];
        if (c.fn === "isum") return [L.map((x) => x + 1)];
        if (c.fn === "bc") return [L.map((x) => x > 1)];
        if (c.fn === "t2") return [[Float64Array.from(big ? L : [99, 1]), Float64Array.from(big ? L : [2, 3])]];
        return [[99], [Float64Array.from(big ? L : [99, 1])]];
      };
      const viaOlder = (big, inner) => {
        const a = junk(big);
        if (inner) Object.defineProperty(a[0], 1, { get() { st.hooks++; const sp = hp.value; fill(real.__alloc(32), 32); hp.value = sp; return 1; }, enumerable: true, configurable: true });
        olderCall(k, c.fn, TYPES[c.fn], a, { returnType: RT[c.fn] });
      };
      let saved = null;
      const act = {
        restore: () => { const sp = hp.value; fill(real.__alloc(32), 32); hp.value = sp; },
        "restore-grow": () => { const sp = hp.value; fill(real.__alloc(4000000), 4000000); hp.value = sp; },
        older: () => viaOlder(false, false),
        "older-grow": () => viaOlder(true, false),
        "nested-older-restore": () => viaOlder(false, true),
        export: () => {
          const sp = hp.value; const p = real.__alloc(40);
          new Int32Array(live(mem), p, 2).fill(4); new Float64Array(live(mem), p + 8, 4).fill(999);
          real.fs(p); hp.value = sp;
        },
        "export-keep": () => {
          if (c.fn === "fs") { const p = real.__alloc(40); new Int32Array(live(mem), p, 2).fill(4); new Float64Array(live(mem), p + 8, 4).fill(999); real.fs(p); }
          else fill(real.__alloc(64), 64);
        },
        "keep-then-fill": () => { saved = real.__alloc(60); }, // an unaligned end: the next block is aligned above it
        // caller code that resets the heap pointer to where it was before the call (a stale arena reset): the next
        // block is still laid out above the blocks already laid out
        "reset-to-start": () => { hp.value = hp0w; },
      }[c.w];
      if (c.fn === "fs" || c.fn === "isum" || c.fn === "bc") {
        const n = c.n;
        const a = c.fn === "fs" ? Array.from({ length: n }, (_, q) => 0.5 + q) : c.fn === "isum" ? Array.from({ length: n }, (_, q) => q + 1)
          : Array.from({ length: n }, (_, q) => q % 2 === 0);
        const v = a[c.at];
        Object.defineProperty(a, c.at, { get() { st.hooks++; act(); return v; }, enumerable: true, configurable: true });
        args = [a];
      } else if (c.fn === "t2") {
        const a = [Float64Array.from([0.5, 2]), Float64Array.from([1.5, 3])];
        const v = a[c.at];
        Object.defineProperty(a, c.at, { get() { st.hooks++; act(); return v; }, enumerable: true, configurable: true });
        args = [a];
      } else {
        const xs = [0.25, 1, 2];
        const rows = [Float64Array.from([0.5, 1]), Float64Array.from([1.5, 2])];
        const v = rows[c.at];
        if (c.w === "keep-then-fill" || c.w === "reset-to-start") {
          const x1 = xs[1];
          Object.defineProperty(xs, 1, { get() { st.hooks++; act(); return x1; }, enumerable: true, configurable: true });
          if (c.w === "keep-then-fill") Object.defineProperty(rows, c.at, { get() { st.hooks++; fill(saved, 60); return v; }, enumerable: true, configurable: true });
        } else Object.defineProperty(rows, c.at, { get() { st.hooks++; act(); return v; }, enumerable: true, configurable: true });
        args = [xs, rows];
      }
    } else if (c.fam === "U") {
      // the heap pointer at an address around 2 GiB / 4 GiB; the memory grown to cover it first ("grown"), or left for
      // the commit's own growth ("commit")
      if (c.pre === "grown") {
        const pages = Math.min(65536, Math.ceil((c.at + 65536) / 65536));
        const have = live(mem).byteLength / 65536;
        if (pages > have) mem.grow(pages - have);
      }
      const f64 = (...x) => Float64Array.from(x);
      args = { fs: () => [[1.5, 2.25]], isum: () => [[1, 2 ** 40]], bc: () => [[true, false, true]], t1: () => [f64(1.5, 2.5)],
               t2: () => [[f64(0.5, 2), f64(1.5, 3)]], lt: () => [[0.25, 1, 2], [f64(0.5, 1), f64(1.5, 2)]],
               sc1: () => [f64(1.5, 2.5)], sc2: () => [[f64(0.5, 2), f64(1.5, 3)]] }[c.fn]();
      real.__heap_ptr.value = c.at | 0;
      rec.after = () => (c.fn === "sc1" ? obsList(args[0]) : c.fn === "sc2" ? args[0].map(obsList) : null);
    } else if (c.fam === "V") {
      // a getter (row g of a 2-D argument, or element g of a list[float]) that grows the memory, then returns a view
      // of its NEW buffer (reached `c.get`'s way) or one made over the buffer it had before the growth
      const reach = { prop: () => mem.buffer, reflect: () => Reflect.get(mem, "buffer"),
                      descriptor: () => Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get.call(mem) }[c.get];
      const raw = { ...k, exports: real }; // a nested call is caller code: its allocations are not the call's
      const grow = {
        grow1: () => mem.grow(1), grow0: () => mem.grow(0), proto: () => WebAssembly.Memory.prototype.grow.call(mem, 1),
        // a nested call of this kernel's own export, whose argument grows the memory
        shim: () => (c.fn === "fs" ? call(raw, "fs", ["list[float]"], [new Array(300000).fill(0.5)], { returnType: "float" })
          : c.fn === "t2" ? call(raw, "t2", ["Array[float64, 2]"], [[new Float64Array(300000)]], { returnType: "float" })
            : call(raw, "lt", ["list[float]", "Array[float64, 2]"], [[0.5], [new Float64Array(300000)]], { returnType: "float" })),
        export: () => { const sp = real.__heap_ptr.value; real.__alloc(4000000); real.__heap_ptr.value = sp; },
      }[c.how];
      const mkv = (buf) => {
        const v = c.view === "u8" ? new Uint8Array(buf, 8192, 16) : c.view === "dv" ? new DataView(buf, 8192, 16)
          : new Float64Array(buf, 8192, 2);
        if (c.view === "f64" || c.view === "nested") v.set([1.5, 3]);
        return v;
      };
      const make = () => {
        if (c.view === "js") { grow(); return Float64Array.from([1.5, 3]); }
        if (c.which === "old") { const v = mkv(reach()); grow(); target = v; return c.view === "nested" ? [v] : v; }
        grow();
        const v = mkv(reach());
        target = v;
        return c.view === "nested" ? [v] : v;
      };
      if (c.fn === "fs") {
        const a = [0.5, 1.5, 2.5];
        Object.defineProperty(a, c.g, { get() { st.hooks++; return make(); }, enumerable: true, configurable: true });
        args = [a];
      } else {
        const rows = [Float64Array.of(0.5, 2), Float64Array.of(1.5, 3)];
        Object.defineProperty(rows, c.g, { get() { st.hooks++; return make(); }, enumerable: true, configurable: true });
        args = c.fn === "lt" ? [[0.25, 1, 2], rows] : [rows];
      }
    } else if (c.fam === "E") {
      const r = await edge(c, k, real, mem, st);
      rec.raw = r.raw; rec.extra = r.extra;
      if (r.key !== undefined) { rec.key = r.key; rec.finding = r.finding; }
      out.push(rec);
      continue;
    } else if (c.fam === "R") {
      const other = new WebAssembly.Memory({ initial: 2 });
      const k2 = await instantiate(wasmOf("fx"));
      const r = {};
      const before = live(mem).byteLength;
      const ob = () => ({ self: live(mem).byteLength, other: live(other).byteLength });
      try {
        if (c.rcv === "grow-other") r.v = observe(mem.grow.call(other, 1));
        else if (c.rcv === "grow-invalid") r.v = observe(mem.grow.call({}, 1));
        else if (c.rcv === "grow-self") r.v = observe(mem.grow(1));
        else if (c.rcv === "grow-other-shim") r.v = observe(mem.grow.call(k2.exports.memory, 1));
        else if (c.rcv === "buffer-other") r.v = observe(Reflect.get(mem, "buffer", other).byteLength);
        else if (c.rcv === "buffer-invalid") r.v = observe(Reflect.get(mem, "buffer", {}).byteLength);
        else if (c.rcv === "buffer-self") r.v = observe(mem.buffer === live(mem));
        else { mem.grow(2); r.v = observe(call(k, "fs", ["list[float]"], [[1.5, 2.25]], { returnType: "float" }).value); }
      } catch (e) { r.v = observeError(e); }
      Object.assign(r, ob(), { selfBefore: before, shimMem: live(k2.exports.memory).byteLength });
      rec.raw = r.v; rec.extra = { self: r.self, other: r.other, selfBefore: r.selfBefore, shimMem: r.shimMem };
      out.push(rec);
      continue;
    }
    const sizeBefore = live(mem).byteLength;
    const bytesBefore = target ? bytesOf(target) : null;
    st.allocs = 0; st.kcalls = 0; st.kargs = null; st.hpAtCall = null;
    const hp0 = real.__heap_ptr ? real.__heap_ptr.value : null;
    const hooksAt0 = st.hooks;
    let hooksAtErr = null;
    try {
      const r = call(k, fn, TYPES[fn], args, { returnType: RT[fn] });
      rec.raw = observe(r.value);
    } catch (e) {
      hooksAtErr = st.hooks;
      rec.raw = observeError(e);
      if (e && typeof e === "object") { rec.key = typeof e.key === "string" ? e.key : null; rec.finding = typeof e.finding === "string" ? e.finding : null; }
    }
    rec.proof = { allocs: st.allocs, kcalls: st.kcalls, hooksBefore: (hooksAtErr === null ? st.hooks : hooksAtErr) - hooksAt0,
                  bytesSame: target ? bytesOf(target) === bytesBefore : true, grew: live(mem).byteLength !== sizeBefore, hp0,
                  hpAfter: real.__heap_ptr ? real.__heap_ptr.value : null };
    // W / H: what the kernel received (its pointers) and the heap pointer at its call, compared with main's
    if (c.fam === "W" || c.fam === "H" || c.fam === "U") { rec.proof.kargs = st.kargs; rec.proof.hpAtCall = st.hpAtCall; }
    rec.extra = { hooks: st.hooks };
    if (typeof rec.after === "function") { rec.extra.after = rec.after(); delete rec.after; }
  } catch (e) {
    rec.raw = observeError(e); rec.harness = true;
  }
  out.push(rec);
}
emit(out);
'''


def _base(host: str) -> str:
    return host.split("+", 1)[0]


def _env(host: str) -> dict:
    env = os.environ.copy()
    for k in ("E29D8_BROWSER", "E29D8_FROZEN", "E29D8_SECOND"):
        env.pop(k, None)
    if host.endswith("+browser"):
        env["E29D8_BROWSER"] = "1"
    return env


def _module(host: str) -> Path:
    return chunk_path() if _base(host) == "gradio-chunk" else SHIMS[_base(host)]


def _older_default(d: Path) -> Path:
    """The base's ffi shim (`_old_shims.BASE`), the OLDER copy W's getters call where the caller names none."""
    p = d / "older_main_ffi.mjs"
    return p if p.exists() else ffi_shim(BASE, p)


def run8(node: str, d: Path, module: Path, cases: list[dict], tag: str, env=None, older: Path | None = None) -> list[dict]:
    names = export_names(module)
    older = older or _older_default(d)
    env = (os.environ if env is None else env) | dict(E29D9_OLDER=older.as_uri(), E29D9_OLDER_CALL=export_names(older)["call"])
    runner = d / f"run8_{tag}.mjs"
    runner.write_text(RUNNER.replace("__OBSERVER__", OBSERVER.as_uri()).replace("__TYPES__", json.dumps(TYPES))
                      .replace("__RT__", json.dumps(RT)), encoding="utf-8")
    spec = d / f"cases8_{tag}.json"
    spec.write_text(json.dumps(cases), encoding="utf-8")
    r = subprocess.run([node, str(runner), module.as_uri(), str(d / "__pythscribe__"), names["call"],
                        names["instantiate"], str(spec)], capture_output=True, text=True, timeout=1800, env=env)
    gate(r.returncode == 0, f"the e29d8 runner failed ({tag}): {r.stderr[-2000:]}")
    got = json.loads(r.stdout)
    assert [g["id"] for g in got] == [c["id"] for c in cases]
    return got


def _w_args(c: dict):
    """The values a W / H case passes (the getter returns the element / row it replaced), as CPython lists."""
    if c["fn"] in ("fs", "isum", "bc"):
        n = c.get("n", 3)
        if c["fn"] == "fs":
            return [[0.5 + k for k in range(n)]]
        if c["fn"] == "isum":
            return [[k + 1 for k in range(n)]]
        return [[k % 2 == 0 for k in range(n)]]
    rows = [[0.5, 2.0], [1.5, 3.0]]
    if c["fn"] == "t2":
        return [rows]
    return [[0.25, 1.0, 2.0], [[0.5, 1.0], [1.5, 2.0]]]


def cpython_w(c: dict) -> dict:
    """CPython runs the kernels' bodies (`KERNELS`) on the values: the getters' allocations are not Python values."""
    import numpy as np
    ns: dict = {}
    exec(KERNELS.replace("from pythscribe import wasm, Array, float64", "wasm = lambda f: f\nArray = {}\nfloat64 = float")
         .replace("Array[float64, 2]", "object").replace("Array[float64]", "object"), ns)
    args = _w_args(c)
    if c["fn"] in ("t2", "lt"):
        args[-1] = np.array(args[-1], dtype=np.float64)
    v = ns[c["fn"]](*args)
    return {"declared": RT[c["fn"]], "value": float(v) if RT[c["fn"]] == "float" else int(v)}


U_ARGS = {"fs": [[1.5, 2.25]], "isum": [[1, 2 ** 40]], "bc": [[True, False, True]], "t1": [[1.5, 2.5]],
          "t2": [[[0.5, 2.0], [1.5, 3.0]]], "lt": [[0.25, 1.0, 2.0], [[0.5, 1.0], [1.5, 2.0]]],
          "sc1": [[1.5, 2.5]], "sc2": [[[0.5, 2.0], [1.5, 3.0]]]}


def _kernel_ns() -> dict:
    ns: dict = {}
    exec(KERNELS.replace("from pythscribe import wasm, Array, float64", "wasm = lambda f: f\nArray = {}\nfloat64 = float")
         .replace("Array[float64, 2]", "object").replace("Array[float64]", "object"), ns)
    return ns


def cpython_u(c: dict) -> dict | None:
    """CPython runs the kernel body on U's values (the heap address is not a Python value); the in-place kernels'
    result is the arrays they leave. None past #625's limit (the MemoryError contract, judged equal to main)."""
    import numpy as np
    if c["limit"]:
        return None
    args = json.loads(json.dumps(U_ARGS[c["fn"]]))
    if c["fn"] in ("t1", "t2", "lt", "sc1", "sc2"):
        args[-1] = np.array(args[-1], dtype=np.float64)
    v = _kernel_ns()[c["fn"]](*args)
    if c["fn"] in ("sc1", "sc2"):
        return {"declared": "None", "value": None, "after": args[-1].tolist()}
    return {"declared": RT[c["fn"]], "value": float(v) if RT[c["fn"]] == "float" else int(v)}


def cpython(c: dict) -> dict | None:
    """CPython's observation of a non-aliasing value case (None where the case is a refusal on every side)."""
    if c["fam"] in ("W", "H"):
        return cpython_w(c)
    if c["fam"] == "U":
        return cpython_u(c)
    if c["fam"] == "V":
        # the getter returns the row [1.5, 3] (a JS-heap view) in place of row g, after its growth
        rows = [[0.5, 2.0], [1.5, 3.0]]
        rows[c["g"]] = [1.5, 3.0]
        s = 0.25 if c["fn"] == "lt" else 0.0
        for row in rows:
            for x in row:
                s = s + x
        return {"declared": "float", "value": s}
    if c["fam"] == "G" and not c["alias"]:
        rows = [[r + 0.3, r + 1.5, r + 2.5] for r in range(4)]
        s = 0.25 if c["fn"] == "lt" else 0.0
        for row in rows:
            for x in row:
                s = s + x
        return J.observe(s)
    if c["fam"] == "Q":
        nested = 0.25 + 0.5 + 0.75 + 1.0
        rows = [[r + 0.5, r + 1.25, r + 2.0] for r in range(3)]
        q = c["q"]
        if q == "list-nested-list":
            xs = [0.5, 1.5 + nested, 2.5, 3.5]
        elif q == "list-nested-grow":
            xs = [j + 0.5 for j in range(40)]
        elif q == "long-list-nested":
            xs = [j + 0.125 for j in range(200)]
            xs[150] += nested
        elif q == "nested-nested":
            inner = 0.0
            for x in [1.0, 2.0, 3.0 + nested]:
                inner = inner + x
            xs = [0.5, 1.5 + inner, 2.5]
        elif q == "row-foreign-new-buffer":
            rows4 = [[r + 0.5, r + 1.25, r + 2.0] for r in range(4)]
            rows4[2] = [7.0, 8.0, 9.0]
            s = 0.0
            for row in rows4:
                for x in row:
                    s = s + x
            return {"declared": "float", "value": s}
        else:
            xs = None
        s = 0.0
        if xs is not None:
            for x in xs:
                s = s + x
            return {"declared": "float", "value": s}
        for row in rows:
            for x in row:
                s = s + x
        return {"declared": "float", "value": s}
    return None


DETACHED = {
    "f64": {"js": "error", "name": "TypeError", "message": "pythscribe ffi: gl param 1: the list's buffer is detached (its storage is gone: a memory growth or a transfer); refused, never read as empty", "args": None},
}


def cp_ok(cp: dict, raw: dict, extra: dict | None = None) -> bool:
    """CPython's value against a raw record: through the declared return type where the case pins one (a JS Number
    that is integral is a float here), else DIFFKIT's whole comparison. An in-place case (`after`) also compares the
    arrays the kernel left, element by element and bit for bit."""
    if cp.get("declared") == "None":
        got = (extra or {}).get("after")
        if not JD.matches_declared("None", None, raw) or got is None:
            return False
        flat = lambda xs: [x for r in xs for x in (r if isinstance(r, list) else [r])]  # noqa: E731
        g, w = flat(got), flat(cp["after"])
        return len(g) == len(w) and all(JD.matches_declared("float", y, x) for x, y in zip(g, w))
    if "declared" in cp:
        return JD.matches_declared(cp["declared"], cp["value"], raw)
    return J.compare(cp, J.decode_v8(raw)) == []


@pytest.fixture(scope="module")
def built8(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d8")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


@pytest.fixture(scope="module")
def main8(tmp_path_factory) -> dict:
    return shims_at(tmp_path_factory.mktemp("e29d8main"), BASE)


@pytest.fixture(scope="module")
def observed8(built8, main8) -> dict:
    node, d = built8
    cases = plan()
    res = {}
    for host in HOSTS:
        older = main8[_base(host)]
        head = run8(node, d, _module(host), cases, f"head_{host}", env=_env(host), older=older)
        main = run8(node, d, main8[_base(host)], cases, f"main_{host}", env=_env(host), older=older)
        res[host] = [{**c, "host": host, "cp": cpython(c), "main": m, "head": h} for c, m, h in zip(cases, main, head)]
    if os.environ.get("E29D8_RECORD") == "1":
        OBS_DIR.mkdir(parents=True, exist_ok=True)
        for host, rows in res.items():
            text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
            (OBS_DIR / f"{host}.jsonl.gz").write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0))
    return res


# ------------------------------------------------------------------------------------------- the judge
def want_refusal(c: dict) -> dict:
    return {"js": "error", "name": "RangeError", "message": JD.refusal_message(c["fn"], c["where"]), "args": None}


def judge8(rows: list[dict]) -> dict:
    """aliasing (EVERY aliasing row, the ones with a hook before the datum included): head's raw record is THE keyed
    refusal naming the datum, key / finding set, no kernel call, no `__alloc` call, no growth, the heap pointer back
    where it was, hooks before the refusal exactly the plan's (the accessors read before the datum in argument order),
    the viewed bytes unchanged; non-aliasing: head's whole observation equals main's (W / H: also the pointers the
    kernel received and the heap pointer at its call), and equals CPython where the plan has a value. A non-aliasing
    row that differs from main is wrong unless CPython's value says main is (`fixed`, `main_rereads`): no residual
    class."""
    r = {"cases": len(rows), "aliasing": 0, "refused": [], "wrong": [], "non_aliasing": 0, "equal_main": 0,
         "cp_right": 0, "fixed": [], "main_rereads": [], "edges": 0, "by_fam": {}, "hooked_aliasing": 0}
    for c in rows:
        h, m = c["head"], c["main"]
        fam = r["by_fam"].setdefault(c["fam"], {"aliasing": 0, "refused": 0, "non_aliasing": 0, "equal_main": 0})
        if h.get("harness") or m.get("harness"):
            r["wrong"].append((c["id"], "HARNESS", h, m))
            continue
        if c["fam"] == "E":
            fam["non_aliasing"] += 1
            r["edges"] += 1
            if c["expect"] == "main":
                ok = h["raw"] == m["raw"] and h["extra"] == m["extra"]
            elif c["expect"] == "cp":
                ok = JD.matches_declared(RT[c["fn"]], c["value"], h["raw"])
            else:
                ok = h["raw"] == c["want"] and (not c.get("key") or (h.get("key") == KEY and h.get("finding") == KEY))
            if ok:
                fam["equal_main"] += 1
            else:
                r["wrong"].append((c["id"], "EDGE", c["name"], h, m))
            continue
        if c["alias"]:
            r["aliasing"] += 1
            fam["aliasing"] += 1
            p = h.get("proof") or {}
            bad = []
            if h["raw"] != want_refusal(c):
                bad.append(("raw", h["raw"], want_refusal(c)))
            if h.get("key") != KEY or h.get("finding") != KEY:
                bad.append("key")
            if p.get("kcalls") != 0:
                bad.append(f"kcalls={p.get('kcalls')}")
            if p.get("hooksBefore") != c["hooks_before"]:
                bad.append(f"hooksBefore={p.get('hooksBefore')}")
            if p.get("bytesSame") is not True and not (c["fam"] == "G" and (c.get("produced") or "swap" in c)) \
                    and c["fam"] != "V":
                bad.append("bytes")
            # V: the growth is the caller's own (its getter grows the memory; `grow(0)` replaces the buffer only)
            if p.get("grew") is not c.get("grows", False):
                bad.append("grew")
            if p.get("allocs") != 0:
                bad.append(f"allocs={p.get('allocs')}")
            if p.get("hpAfter") != p.get("hp0") or "hpAfter" not in p:
                bad.append(f"heap pointer {p.get('hp0')} -> {p.get('hpAfter')}")
            if bad:
                r["wrong"].append((c["id"], "NOT-REFUSED-AS-PLANNED", bad))
            else:
                r["refused"].append(c["id"])
                fam["refused"] += 1
                if c["hooks_before"]:
                    r["hooked_aliasing"] += 1
            continue
        r["non_aliasing"] += 1
        fam["non_aliasing"] += 1
        if c.get("pinned") == "detached":
            # a view of a transferred (detached) JS buffer: head's detached refusal (unkeyed: not this memory's)
            want = DETACHED.get(c["view"])
            if h["raw"] == want and h.get("key") is None:
                r["equal_main"] += 1
                fam["equal_main"] += 1
            else:
                r["wrong"].append((c["id"], "NOT-AS-PINNED", h, want))
            continue
        same = h["raw"] == m["raw"] and h.get("extra") == m.get("extra")
        if c["fam"] in ("N", "N2", "G", "B", "D", "I", "Q", "W", "H", "U", "V"):
            same = same and {k: v for k, v in (h.get("proof") or {}).items() if k != "allocs"} == \
                {k: v for k, v in (m.get("proof") or {}).items() if k != "allocs"}
        if not same and c["fam"] in ("G", "Q", "W", "H", "V") and h["raw"] == m["raw"] and h["extra"]["hooks"] >= 1 \
                and m["extra"]["hooks"] > h["extra"]["hooks"] and h["proof"]["hooksBefore"] == h["extra"]["hooks"] \
                and (c["cp"] is None or cp_ok(c["cp"], h["raw"])):
            # main reads the accessor row more than once; head reads it once (CPython evaluates it once): listed
            r["main_rereads"].append(c["id"])
            same = True
        if not same and c["cp"] is not None and cp_ok(c["cp"], h["raw"], h.get("extra")) and not cp_ok(c["cp"], m["raw"], m.get("extra")):
            # main computes a wrong value (a store dropped after a growth, the round-1 class); head CPython's: fixed
            r["fixed"].append(c["id"])
            r["cp_right"] += 1
            continue
        if not same:
            r["wrong"].append((c["id"], "NOT-EQUAL-MAIN", h, m))
            continue
        r["equal_main"] += 1
        fam["equal_main"] += 1
        if c["cp"] is not None:
            if not cp_ok(c["cp"], h["raw"], h.get("extra")):
                r["wrong"].append((c["id"], "NOT-CPYTHON", c["cp"], h["raw"]))
            else:
                r["cp_right"] += 1
    return r


def line8(r: dict, host: str) -> str:
    fams = " ".join(f"{k}={v['refused']}/{v['aliasing']},{v['equal_main']}/{v['non_aliasing']}"
                    for k, v in sorted(r["by_fam"].items()))
    return (f"E29D8 host={host} cases={r['cases']} aliasing={r['aliasing']} refused-by-key={len(r['refused'])} "
            f"non-aliasing={r['non_aliasing']} equal-main={r['equal_main']} cpython-right={r['cp_right']} "
            f"wrong={len(r['wrong'])} hooked-aliasing={r['hooked_aliasing']} main-reads-row-again={len(r['main_rereads'])} fixed-vs-main={len(r['fixed'])} [{fams}]")


@pytest.mark.parametrize("host", HOSTS)
def test_e29d8_reviewer_families(observed8, host):
    r = judge8(observed8[host])
    print(line8(r, host))
    if os.environ.get("E29D8_DUMP"):
        Path(os.environ["E29D8_DUMP"]).write_text(json.dumps([[w[0], w[1], observed8[host][w[0]]] for w in r["wrong"]], indent=1, default=str))
    assert r["aliasing"] > 0 and r["non_aliasing"] > 0
    assert r["wrong"] == [], [(w[0], w[1], observed8[host][w[0]]["fam"], observed8[host][w[0]].get("q"), observed8[host][w[0]]["head"]["raw"], observed8[host][w[0]]["main"]["raw"], observed8[host][w[0]]["cp"]) for w in r["wrong"]][:12]
    assert len(r["refused"]) == r["aliasing"]
    n = r["by_fam"]
    assert n["N"]["aliasing"] == 108 and n["P"]["aliasing"] == 36
    # W / H: every row computes CPython's value, and main's wherever main computes CPython's (a 2-D getter main reads
    # more than once: `main_rereads`; a growth under a getter, where main drops the stores made before it: `fixed`)
    for f in ("W", "H"):
        ws = [c for c in observed8[host] if c["fam"] == f]
        assert len(ws) > 0 and n[f]["non_aliasing"] == len(ws)
        assert n[f]["equal_main"] + len([c for c in ws if c["id"] in r["fixed"]]) == len(ws)
        assert all(cp_ok(c["cp"], c["head"]["raw"]) for c in ws)
        assert all(c["head"]["raw"] == c["main"]["raw"] for c in ws if cp_ok(c["cp"], c["main"]["raw"]))
    # U (round 10): every boundary row equals main; CPython's value wherever the blocks fit (#625's MemoryError past it)
    us = [c for c in observed8[host] if c["fam"] == "U"]
    assert len(us) >= 136 and n["U"]["equal_main"] == n["U"]["non_aliasing"] == len(us)
    assert all(cp_ok(c["cp"], c["head"]["raw"], c["head"].get("extra")) for c in us if c["cp"] is not None)
    assert all(c["head"]["raw"]["name"] == "MemoryError" for c in us if c["limit"])
    assert any(c["at"] == 2 ** 31 and c["fn"] == "fs" and c["head"]["raw"]["js"] == "number" for c in us)
    # V (round 10): every getter-grown view refused at its read; the review's witness among them
    vs = [c for c in observed8[host] if c["fam"] == "V" and c["alias"]]
    assert len(vs) >= 190 and n["V"]["refused"] == n["V"]["aliasing"] == len(vs)
    wit = next(c for c in vs if c["fn"] == "t2" and c["g"] == 1 and c["how"] == "grow1" and c["view"] == "f64"
               and c["which"] == "new" and c["get"] == "prop")
    assert wit["head"]["proof"]["allocs"] == 0 and wit["head"]["proof"]["kcalls"] == 0


def test_e29d8_judge_controls(observed8, built8, main8):
    """Paired controls: main's shim judged as head (its aliasing rows are not refused by key) is RED; a refusal with one
    hook before it, an allocation where the pre-pass reaches the datum, a changed message suffix, and a receiver row
    whose value is the str of it each turn the judge RED."""
    rows = observed8["ffi"]
    # (main carries the e29d refusals since `Merge cloud/e29d` 23e663d9c: its shim passes now. The control reads the
    # aliasing rows through main's ffi shim as it was BEFORE that merge, frozen -- sweep18b A53)
    node, d = built8
    pre = ffi_shim(BEFORE_E29D, d / "list_buffer_pre_e29d.mjs")
    alias = [c for c in rows if c["alias"]]
    assert alias
    got = run8(node, d, pre, [{k: v for k, v in c.items() if k not in ("host", "cp", "main", "head")} for c in alias],
               "pre_e29d_ffi", env=_env("ffi"), older=main8[_base("ffi")])
    as_head = [{**c, "head": g} for c, g in zip(alias, got)]
    assert judge8(as_head)["wrong"], "main's (pre-e29d) shim must not pass the aliasing families"
    ali = next(c for c in rows if c["alias"] and c["fam"] == "G" and not c["produced"] and c["hooks_before"] == 0)
    for plant in ("hook", "alloc", "suffix"):
        h = json.loads(json.dumps(ali["head"]))
        if plant == "hook":
            h["proof"]["hooksBefore"] = 1
        elif plant == "alloc":
            h["proof"]["allocs"] = 1
        else:
            h["raw"]["message"] = h["raw"]["message"][:-1] + "!"
        assert judge8([{**ali, "head": h}])["wrong"], plant
    # round 9: the reviewer's silent value (1003 for 4.5), round 8's heap-moved refusal of H, a heap pointer not
    # restored after a refusal, a pointer the kernel receives that is not main's: each RED
    w = next(c for c in rows if c["fam"] == "W" and c["w"] == "restore" and c["fn"] == "fs")
    h = json.loads(json.dumps(w["head"]))
    h["raw"]["v"] = 1003
    assert judge8([{**w, "head": h}])["wrong"], "silent value plant"
    h = json.loads(json.dumps(w["head"]))
    h["proof"]["kargs"] = [h["proof"]["kargs"][0] + 8]
    assert judge8([{**w, "head": h}])["wrong"], "pointer plant"
    hh = next(c for c in rows if c["fam"] == "H")
    h = json.loads(json.dumps(hh["head"]))
    h["raw"] = {"js": "error", "name": "RangeError", "args": None, "message": "pythscribe ffi: fs: heap-moved-under-marshal: ..."}
    assert judge8([{**hh, "head": h}])["wrong"], "heap-moved plant"
    h = json.loads(json.dumps(ali["head"]))
    h["proof"]["hpAfter"] = h["proof"]["hp0"] + 16
    assert judge8([{**ali, "head": h}])["wrong"], "pointer-not-restored plant"
    # round 10: round 9's outputs planted as head: a boundary row's negative-offset RangeError, a getter-grown view
    # computed (7, one allocation, one kernel call): each RED
    u = next(c for c in rows if c["fam"] == "U" and c["at"] == 2 ** 31 and c["fn"] == "fs" and c["pre"] == "grown")
    h = json.loads(json.dumps(u["head"]))
    h["raw"] = {"js": "error", "name": "RangeError", "args": None, "message": "Start offset -2147483640 is outside the bounds of the buffer"}
    assert judge8([{**u, "head": h}])["wrong"], "negative-offset plant"
    v = next(c for c in rows if c["fam"] == "V" and c["alias"] and c["fn"] == "t2" and c["how"] == "grow1" and c["g"] == 1)
    h = json.loads(json.dumps(v["head"]))
    h["raw"] = {"js": "number", "boxed": False, "bits": "401c000000000000"}
    h.pop("key", None)
    h.pop("finding", None)
    h["proof"].update(allocs=1, kcalls=1)
    assert judge8([{**v, "head": h}])["wrong"], "grow-in-getter plant"
    h = json.loads(json.dumps(v["head"]))
    h["proof"]["grew"] = False
    assert judge8([{**v, "head": h}])["wrong"], "growth-not-observed plant"
    rc = next(c for c in rows if c["fam"] == "R" and c["head"]["raw"]["js"] == "number")
    h = json.loads(json.dumps(rc["head"]))
    h["raw"] = {"js": "string", "v": "x"}
    assert judge8([{**rc, "head": h}])["wrong"], "type plant"


# ------------------------------------------------------------------------------------------- mutants
# THE round-8 mutants of the changed lines: (anchor, replacement, the generators that must kill it). The alias
# generator (`test_e29d6_alias.py`) runs the ones naming "e29d6"; the growth / order generators keep their own tables.
MUTANTS8 = {
    # every argument itself not decided before the read phase (a top-level view reaches the walk and is copied)
    "no-top-check": ("      if (typeof v === \"object\" && v !== null && !__pyIsArray(v) && __pyAliasDatum(ex, bufs, live0, v)) throw __pyAliasRefusal(`${fn} param ${i}`);\n",
                     "", ("e29d8", "e29d6")),
    # a buffer handed out by the realm's getter not recorded (the intrinsic-getter provenance lost)
    "provenance-not-recorded": ("        const b = intrinsic(this);\n        note(this, b);\n", "        const b = intrinsic(this);\n", ("e29d8",)),
    # the read phase's refusal scan dropped (an aliasing datum after a refused element is never decided)
    "no-refusal-scan": ("        const w = __pyScanAll(st, arraySpecs, nArgs);\n        if (w !== null) throw __pyAliasRefusal(w);\n", "", ("e29d8",)),
    # the deep decision does not descend below the first level
    "scan-shallow": ("    __pySetAdd(seen, x);\n    open(x, p, false);", "    __pySetAdd(seen, x);", ("e29d8",)),
    # the memory object / one of its buffers passed as an argument not refused
    "memory-object-not-refused": ("  if (v === ex.memory) return true;\n", "  if (v === ex.memory) return false;\n", ("e29d8",)),
    # something allocated in the read phase (before a refusal)
    "alloc-in-read-phase": ("  const fits = st.layEnd <= __pyBufLength(__pyMemBuffer0(st.mem));", "  __pyAlloc8(ex, 0);\n  const fits = st.layEnd <= __pyBufLength(__pyMemBuffer0(st.mem));", ("e29d8", "e29d6")),
    # round 9: the block not reserved as it is laid out (caller code's allocations land on the arguments read so far)
    "no-reservation": ("  __pyGSet(ex.__heap_ptr, st.layEnd | 0); // the reservation\n", "", ("e29d8",)),
    # a block laid out over an allocation caller code made earlier in the read phase and did not release
    "layout-ignores-caller-alloc": ("  const at = st.layEnd > hp ? st.layEnd : hp;", "  const at = st.layEnd;", ("e29d8",)),
    # the commit allocates from where the reservations end, not at each block's offset (every block moved)
    "commit-not-at-offset": ("          __pyGSet(ex.__heap_ptr, b.p | 0);\n", "", ("e29d8",)),
    # the pointer left at the last block's end, under an allocation caller code made in the read phase
    "pointer-not-left-above": ("      if ((hp > st.layEnd || moved) && (__pyGGet(ex.__heap_ptr) >>> 0) < hp) __pyGSet(ex.__heap_ptr, hp | 0);\n", "", ("e29d8",)),
    # the reservation's offset not aligned to 8
    "reservation-unaligned": ("  const p = at + ((8 - (at % 8)) % 8);", "  const p = at;", ("e29d8",)),
    # the key dropped from the refusal
    "no-key": ("  e.finding = ALIAS_KEY;\n", "", ("e29d8", "e29d6")),
    # the write-back's re-read row not tested
    "no-writeback-test": ("      if (__pyAliasOf(ex, bufs, row)) throw __pyAliasRefusal(`${where} row ${r}`);\n      if (!__pyIsTA(row)", "      if (!__pyIsTA(row)", ("e29d6",)),
    # a 2-D row's aliasing test at its read dropped
    "no-row-test": ("      if (__pyOwnsBuffer(mem, bufs, live, b)) throw __pyAliasRefusal(`${where} row ${r}`);\n", "", ("e29d8", "e29d6")),
    # a shared memory's buffer from before a growth (it never detaches) not refused
    "shared-old-buffer-not-refused": ("      if (__pyOwnsBuffer(mem, bufs, live, b)) throw", "      if (b === live) throw", ("e29d8",)),
    # a later row's length not checked (a ragged row read past / short)
    "length-probe-skipped": ("    } else if (row[ncols] !== undefined || row[ncols - 1] === undefined) __pyRagged(row, ncols, dtype, where, r);", "    }", ("e29d8",)),
    # the destination view kept after caller code grew the memory (stores into a detached view dropped)
    # round 10 (the r9 review): the layout's alignment narrowed to int32 again (an address at or above 2 GiB goes
    # negative)
    "signed-alignment": ("  const p = at + ((8 - (at % 8)) % 8);", "  const p = (at + 7) & ~7;", ("e29d8",)),
    # the row test against the snapshot and a shared memory only (round 9's): a getter's view of the NEW buffer passes
    "row-test-shared-only": ("      if (__pyOwnsBuffer(mem, bufs, live, b)) throw", "      if (b === live || (__pyMemShared(mem) && __pyOwnsBuffer(mem, bufs, live, b))) throw", ("e29d8",)),
    # the accepted-row cache seeded with the memory's buffer (a row over it never tested)
    "row-cache-seeded-live": ("  let okBuf = null, okBuf2 = null;\n", "  let okBuf = live, okBuf2 = null;\n", ("e29d8",)),
    # the registry cache keyed on nothing (another memory's set returned)
    "registry-cache-any-memory": ("  if (mem === __pyLastMem && b === __pyLastBuf) return __pyLastBufs;", "  if (__pyLastBufs !== null) return __pyLastBufs;", ("e29d8",)),
    # the top-level skip widened from arrays to views (a view argument is never decided at the top)
    "top-skip-views": ("&& !__pyIsArray(v) && __pyAliasDatum(", "&& !ArrayBuffer.isView(v) && __pyAliasDatum(", ("e29d8",)),
    # the commit's pointer read-back skipped when caller code left it above the reservations
    "commit-readback-skipped": ("      if ((hp > st.layEnd || moved) && (__pyGGet", "      if ((moved) && (__pyGGet", ("e29d8",)),
    "dest-not-rederived": ("    if (dest[0] === undefined) dest = mk(d.ctor, n); // the view died: caller code grew the memory\n", "", ("e29d8",)),

}


def _mutants8() -> dict:
    return {k: (o, n) for k, (o, n, _kill) in MUTANTS8.items()}


@pytest.mark.parametrize("mutant", sorted(_mutants8()))
def test_e29d8_mutants_are_red(built8, observed8, main8, tmp_path, mutant):
    node, d = built8
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    old, new = _mutants8()[mutant]
    assert src.count(old) == 1, f"mutant {mutant}: anchor not found once"
    p = tmp_path / f"m8_{mutant}.mjs"
    p.write_text(src.replace(old, new), encoding="utf-8")
    cases = plan()
    head = run8(node, d, p, cases, f"mut8_{mutant}", older=main8["ffi"])
    rows = [{**c, "head": h} for c, h in zip(observed8["ffi"], head)]
    killed = len(judge8(rows)["wrong"])
    print(f"E29D8-MUTANT {mutant} killed={killed}")
    rec = os.environ.get("E29D8_MUTANT_LOG")
    if rec:
        with open(rec, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"mutant": mutant, "generator": "e29d8", "killed": killed,
                                 "anchor": MUTANTS8[mutant][0].strip()[:90]}) + "\n")
    if "e29d8" in MUTANTS8[mutant][2]:
        assert killed, f"mutant {mutant} survived the reviewer families"
