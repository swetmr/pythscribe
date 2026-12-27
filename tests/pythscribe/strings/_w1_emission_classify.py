"""W1 (plans/PLAN_W1.md, "Emission impact"): classify EVERY emission change of the V-A4-15 numeric corpus between a
base compiler and head, so the golden re-record (`a4_identical_emission.py --record`) is a reviewed change.

    python3.14 -c "import sys; sys.path.insert(0, 'tests/pythscribe/strings'); import _w1_emission_classify as c; raise SystemExit(c.main())" \
        --base-pyths <main pyths> [--head-pyths <head pyths>]
(a review helper with no __main__ guard: it is run by hand for a re-record, never by a gate)

Each pinned module is compiled by both compilers (the gate's own `compile_raw`: js+wasm, cache off, wasm-opt off).
A changed file is EXPLAINED only when it is one of W1's two intended classes, checked exactly:
  * `.glue.js`: equal once the embedded settle body (`<settleCall:begin>..<settleCall:end>`, the one source
    `settle_call.js`), the `__gIsFloat` definition (now `__pyHostIsFloat`), the list / array allocation lines
    (now `__pyAlloc8`) and (r10) the float-box registry block and `__PyFloatW`'s base are masked on both sides;
  * `.wasm`: equal once the initial value of the exported `__heap_ptr` global is masked, and head's value is
    base's rounded up to 8.
Anything else (a `.js` change, a different glue or wasm byte, a status change) is UNEXPLAINED and exits 1.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))
import a4_identical_emission as G  # noqa: E402

_GLUE_MASKS = [
    (re.compile(r"// <settleCall:begin>.*?// <settleCall:end>", re.S), "<SETTLE>"),
    (re.compile(r"const __gIsFloat = \(x\) => [^\n]*\n"), "<HOSTFLOAT>\n"),
    (re.compile(r"  const ptr = __wasm\.__alloc\(8 \+ n \* esize\);\n"), "<LISTALLOC>\n"),
    (re.compile(r"(?:    // W1 [^\n]*\n)?(?:    // [^\n]*\n)*  const ptr = __pyAlloc8\(__wasm, 8 \+ n \* esize\);\n"), "<LISTALLOC>\n"),
    (re.compile(r"  const allocSize = \(\(16 \+ n \* d\.esize \+ 7\) & ~7\) \+ 8;\n  const raw = __wasm\.__alloc\(allocSize\);\n"
                r"  const ptr = \(raw \+ 7\) & ~7;\n"), "<ARRALLOC>\n"),
    (re.compile(r"  const ptr = __pyAlloc8\(__wasm, 16 \+ n \* d\.esize\);\n"), "<ARRALLOC>\n"),
    # W1 r10/r11 (plans/RCA_W1.md sections 9, 10): THE float-box registry block (`float_box_registry.js`, verbatim)
    # before the glue's box class; r11: the class declares its private brand and checker, then registers it once
    (re.compile(r"// <pyths-float-box-registry:begin>\n.*?// <pyths-float-box-registry:end>\n", re.S), ""),
    (re.compile(r"class __PyFloatW extends Number \{ #pyFloatBrand; static __pyIsBox\(o\) \{ return #pyFloatBrand in o; \} "
                r"get __pyfloat__\(\) \{ return true; \} \}\n__pyFloatBoxRegistry\(__PyFloatW\.__pyIsBox\);\n"), "<PYFLOATW>\n"),
    (re.compile(r"class __PyFloatW extends (?:Number|__pyFloatBoxBase) \{ get __pyfloat__\(\) \{ return true; \} \}\n"),
     "<PYFLOATW>\n"),
]


def _mask_glue(t: str) -> str:
    for rx, rep in _GLUE_MASKS:
        t = rx.sub(rep, t)
    return t


def _leb_u32(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        s += 7
        if not x & 0x80:
            return r, i


def _heap_init(b: bytes) -> tuple[int, int, int] | None:
    """(value, start, end) of the i32.const initialising the exported `__heap_ptr` global, or None."""
    i, globals_, export_idx = 8, [], None
    while i < len(b):
        sid = b[i]
        size, j = _leb_u32(b, i + 1)
        body_end = j + size
        if sid == 6:  # global section
            n, k = _leb_u32(b, j)
            for _ in range(n):
                k += 2  # valtype + mut
                if b[k] == 0x41:  # i32.const <sleb>
                    st = k + 1
                    v = sh = 0
                    while True:
                        x = b[k + 1]
                        k += 1
                        v |= (x & 0x7F) << sh
                        sh += 7
                        if not x & 0x80:
                            if x & 0x40:
                                v -= 1 << sh
                            break
                    globals_.append((v, st, k + 1))
                    k += 2  # past the last LEB byte and `end`
                else:
                    globals_.append(None)
                    while b[k] != 0x0B:
                        k += 1
                    k += 1
        elif sid == 7:  # export section
            n, k = _leb_u32(b, j)
            for _ in range(n):
                ln, k = _leb_u32(b, k)
                name = b[k:k + ln].decode()
                k += ln
                kind = b[k]
                idx, k = _leb_u32(b, k + 1)
                if name == "__heap_ptr" and kind == 3:
                    export_idx = idx
        i = body_end
    if export_idx is None or export_idx >= len(globals_) or globals_[export_idx] is None:
        return None
    return globals_[export_idx]


def classify(base_files: dict, head_files: dict) -> list[str]:
    """[] when every difference is explained; else the reasons."""
    bad = []
    if set(base_files) != set(head_files):
        return [f"file set {sorted(base_files)} -> {sorted(head_files)}"]
    for suf in sorted(base_files):
        a, h = base_files[suf], head_files[suf]
        if a == h:
            continue
        if suf == ".glue.js":
            if _mask_glue(a.decode()) != _mask_glue(h.decode()):
                bad.append(".glue.js differs outside the settle body / host-float / allocation lines")
        elif suf == ".wasm":
            ha, hh = _heap_init(a), _heap_init(h)
            if ha is None or hh is None:
                bad.append(".wasm differs and has no exported __heap_ptr init")
                continue
            if a[:ha[1]] + a[ha[2]:] != h[:hh[1]] + h[hh[2]:] and len(a) == len(h):
                bad.append(".wasm differs outside the __heap_ptr init")
            elif a[:ha[1]] + a[ha[2]:] != h[:hh[1]] + h[hh[2]:]:
                bad.append(f".wasm differs outside the __heap_ptr init (size {len(a)} -> {len(h)})")
            elif hh[0] != (ha[0] + 7) // 8 * 8:
                bad.append(f".wasm heap base {ha[0]} -> {hh[0]} is not align8")
        else:
            bad.append(f"{suf} changed")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-pyths", required=True)
    ap.add_argument("--head-pyths", default=str(HERE.parents[2] / "target" / "release" / "pyths"))
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    mods = G.corpus()
    golden = G.load_golden()
    pinned = {m: mods[m] for m in golden["modules"] if m in mods}
    with tempfile.TemporaryDirectory(prefix="w1emit") as d:
        base = G.compile_raw(a.base_pyths, pinned, Path(d) / "base")
        head = G.compile_raw(a.head_pyths, pinned, Path(d) / "head")
    counts = {"unchanged": 0, "glue-only": 0, "glue+wasm-heap-base": 0, "wasm-heap-base-only": 0}
    bases = {}
    unexplained = []
    for m in sorted(pinned):
        b, h = base[m], head[m]
        if (b["rc"], sorted(b["files"])) != (h["rc"], sorted(h["files"])):
            unexplained.append((m, f"status/file set {b['rc']} {sorted(b['files'])} -> {h['rc']} {sorted(h['files'])}"))
            continue
        why = classify(b["files"], h["files"])
        if why:
            unexplained.append((m, "; ".join(why)))
            continue
        g = b["files"].get(".glue.js") != h["files"].get(".glue.js")
        w = b["files"].get(".wasm") != h["files"].get(".wasm")
        if w:
            bases[m] = (_heap_init(b["files"][".wasm"])[0], _heap_init(h["files"][".wasm"])[0])
        counts["unchanged" if not (g or w) else "glue+wasm-heap-base" if g and w else "glue-only" if g else
               "wasm-heap-base-only"] += 1
    print(f"[w1-emission] pinned modules: {len(pinned)}")
    for k, v in counts.items():
        print(f"[w1-emission]   {k}: {v}")
    for m, (x, y) in sorted(bases.items()):
        print(f"[w1-emission]   heap base {m}: {x} -> {y}")
    for m, why in unexplained:
        print(f"[w1-emission] UNEXPLAINED {m}: {why}")
    print(f"[w1-emission] unexplained: {len(unexplained)}")
    return 1 if unexplained else 0

