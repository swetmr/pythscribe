#!/usr/bin/env python3
"""The iterator-close scan: a Python loop's exit never changes an iterator the program can still reach.

    python3.14 tests/linc/iter_close_scan.py                 the scan of the tree (exit 1 when RED)
    python3.14 tests/linc/iter_close_scan.py --controls      the scan, then each planted violation (each must be RED)
    python3.14 tests/linc/iter_close_scan.py --out FILE      also write the report there

CPython: a loop's exit pops its iterator (Python/bytecodes.c POP_ITER; Python/codegen.c::codegen_unwind_fblock
FOR_LOOP) and nothing else; an iterator is finalised only when its last reference goes (Objects/genobject.c::
gen_dealloc -> gen_close; Objects/dictobject.c::dictiter_dealloc). The JS construct that differs: for…of calls the
iterator's `return()` on every abrupt exit (IteratorClose), and `yield*` calls the delegate's `throw()` / `return()`.

The scan parses (tests/linc/iter_close_scan.mjs, the pinned TypeScript parser) every file of BOTH runtime copies
(`runtime/src`, the vendored `pythscribe/_runtime/pyths-runtime/src`) and compiles a probe of every loop form through
the shipped emitter. It LISTS every `return()` / `throw()` definition, every for…of site of the runtime and of the
probe, and FAILS (RED) when:
  R1  a `return()` changes state (a member write, a write to a CAPTURED variable -- an identifier the closer does not
      declare itself: module or closure state --, or a call in its body) and is not a declared close port below (a
      declared dealloc arrangement may only record and register its finalizer);
  R2  a declared Python-visible close port is not its own iterator with a `next`, or a declared port no longer exists;
  R3  a delegation adapter (a close port reached only through `yield*`) is constructed outside its delegation helpers;
  R4  the loop authority is missing: `pyForIter` (every emitted loop's iterator) and `__pyEagerIter` (a generator
      expression's source) must hand a standard-library iterator (`__pyIsLibIter`: `__lincGenOf`) to the loop through
      `__pyNoClose`, whose iterator has no `return`;
  R5  an emitted loop (a `for`, a comprehension's loop, a generator expression's loop) over a value of unknown type
      does not take its iterator from the authority (`pyForIter(x)` / `__pyEagerIter(x)`), or drains it (`pySeq`);
  R6  the two runtime copies differ;
  R7  a closer-producing form the scan cannot resolve (fail closed): a class / object-literal member whose computed
      name is not a literal, a well-known `Symbol.x` or a `const` the binder resolves to a string or a symbol (and
      whose value is not a literal); a `x.return = v` / `x["return"] = v` / `Object.defineProperty(x, "return", d)`
      whose value is not a function or accessor the scan can analyse.
Closers are discovered by the KEY they define, not by spelling: `return()`, `"return"()`, `["return"]()`,
`[`return`]()`, `get return()` / `set return()` accessors (the getter's body and every function it returns are walked),
`x.return = function`, `Object.defineProperty(x, "return", {value | get})`. This is a bounded proxy (the threat model
is an accidental edit of the runtime): a key computed at run time by an installer (`Object.defineProperty(P, name,
...)`, `Object.assign`, a spread) is out of its reach and listed as a backlog entry.
Generators and coroutine wrappers keep main's loop exit (the loop closes them: the declared `visible` ports and the
JS generator's own `return()`); a retained generator is a documented limitation (docs/known-limitations.md).
A `throw()` is listed and never judged a loop-exit closer: for…of never calls it (only `yield*` does, the delegation
CPython's `gen_throw` performs too).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
COPIES = (REPO / "runtime" / "src", REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src")

# The declared close ports: a `return()` that changes state, with the CPython code it ports and how a loop reaches it.
CLOSE_PORTS = {
    # Python-visible: the object is a value the program holds; a loop's exit reaches its return() (main's close)
    # the dict iterator's return(): its release AT COLLECTION arranged (Objects/dictobject.c::dictiter_dealloc); it
    # may write only its finalizer record and call only the registry's register (R1 otherwise)
    "__PyDictLiveIter.return": ("dealloc", "Objects/dictobject.c::dictiter_dealloc (the watch released when the "
                                "iterator is collected; position and watch unchanged)"),
    # a Python generator's close at a loop exit (the JS generator protocol's return() re-defined on the generator
    # prototype by __pyGenDef so the running frame is tracked): main's loop exit, documented in known-limitations
    "defineProperty in __pyGenDef.return": ("generator", "Objects/genobject.c::gen_close (a generator closed by the "
                                            "loop exit: main's behaviour; a retained generator is documented)"),
    "__PyCoroWrapper.return": ("visible", "Objects/genobject.c::coro_wrapper_close (the wrapper's close(); "
                               "gen_close_iter closes a delegate through it)"),
    # delegation adapters: the operand of a `yield*` only; their return() runs when the DELEGATING generator is closed
    "__PyYfAdapter.return": ("delegation", "Objects/genobject.c::gen_close_iter (the `yield from` delegate closed "
                             "with its generator)"),
    "__PyCoroAwait.return": ("delegation", "Objects/genobject.c::gen_close_iter (the awaited coroutine closed with "
                             "the awaiting one)"),
    "__PyHostAwait.return": ("delegation", "no CPython counterpart: the suspension flag of a host await (glue)"),
    # `async for` in an activation: the for-await IteratorClose forwarded to the async iterator (out of this scan's
    # sync scope: an async generator's aclose at a loop exit is the async twin of the residual)
    "object literal in __pyExcAsyncIter.return": ("async", "async for (for-await IteratorClose; out of scope)"),
}
DELEGATION_HELPERS = {"__pyYieldFrom", "__pyAwaitableIter"}

PROBE = """def loops(mk):
    g = mk()
    h = mk()
    out = []
    for x in g:
        out.append(x)
        break
    for x in g:
        for y in h:
            break
        break
    r = [x for x in g]
    s = {x for x in g}
    m = {x: 1 for x in g}
    e = (x for x in g)
    n = [y for x in g for y in h]
    w = list(x for x in g if x)
    a = any(x for x in h)
    for x in iter(g):
        break
    return out, r, s, m, e, n, w, a
"""


def runtime_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.js") if ".test." not in p.name and "fixtures" not in p.parts)


def ast_facts(files: list[Path]) -> dict:
    r = subprocess.run(["node", str(HERE / "iter_close_scan.mjs"), *map(str, files)], capture_output=True, text=True,
                       cwd=REPO)
    if r.returncode != 0:
        raise SystemExit(f"[iter-close-scan] RED: the parser failed: {r.stderr[-400:]}")
    return json.loads(r.stdout)


def emitted_probe(binary: Path) -> tuple[str, list[str]]:
    with tempfile.TemporaryDirectory(prefix="ics-") as td:
        src = Path(td) / "probe.py"
        src.write_text(PROBE, encoding="utf-8")
        r = subprocess.run([str(binary), "compile", str(src), "-o", str(Path(td) / "probe.js")], capture_output=True,
                           text=True)
        if r.returncode != 0:
            return "", [f"R5 the probe did not compile: {r.stderr[-300:]}"]
        js = (Path(td) / "probe.js").read_text(encoding="utf-8")
    body = js[js.index("function loops"):]
    head = body.index("h = mk()") + 8  # (past the two bindings)
    bad = []
    # every occurrence of the names `g` / `h` after the parameter list, with the wrapper it sits in
    for m in re.finditer(r"\b([gh])\b", body[head:]):
        i, j, n = head + m.start(), head + m.end(), m.group(1)
        if body[i - 1:i] == '"' and body[j:j + 1] == '"':
            continue  # (a name in a string: the parameter metadata)
        if body[max(0, i - 10):i] == "pyForIter(" and body[j:j + 1] == ")":
            continue
        if body[max(0, i - 17):i] == "pyForIter(pyIter(" and body[j:j + 2] == "))":
            continue  # (`iter(name)`: the builtin's iterator, then the authority)
        if body[max(0, i - 14):i] == "__pyEagerIter(" and body[j:j + 1] == ")":
            continue
        bad.append(f"R5 an emitted loop takes `{n}` without the authority: ...{body[max(0, i - 24):j + 8]}...")
    if "pyForIterHeld" in body:
        bad.append("R5 the emitted probe uses the removed held-name lowering (pyForIterHeld)")
    return body, bad


def judge(facts: dict, root: Path) -> tuple[list[str], list[str]]:
    """(report lines, failures) for one runtime copy."""
    lines, bad = [], []
    owners = {}
    news = {}
    for f, rec in facts.items():
        owners.update(rec["owners"])
        for cls, fns in rec["news"].items():
            news.setdefault(cls, []).extend(fns)
    seen_ports = set()
    for f, rec in sorted(facts.items()):
        rel = Path(f).resolve().relative_to(REPO).as_posix()
        for c in rec["closers"]:
            key = f"{c['owner']}.{c['name']}"
            changes = bool(c["writes"] or c["calls"])
            if c["name"] == "throw":
                verdict = "listed (throw: for…of never calls it; yield* delegation)"
            elif not changes:
                verdict = "state-free"
            elif key in CLOSE_PORTS:
                kind, why = CLOSE_PORTS[key]
                seen_ports.add(key)
                verdict = f"close port ({kind}): {why}"
                if kind == "visible":
                    o = owners.get(c["owner"], {})
                    if not (o.get("selfIterator") and o.get("next")):
                        bad.append(f"R2 {rel}:{c['line']} {key}: a Python-visible close port that is not its own "
                                   "iterator with a next: the loop authority cannot recognise it")
                if kind == "dealloc" and (set(c["writes"]) - {"this.fin"} or set(c["calls"]) - {"__PY_DICTITER_FINAL.register"}):
                    bad.append(f"R1 {rel}:{c['line']} {key}: a dealloc arrangement that changes iterator state: "
                               f"writes {c['writes']} calls {c['calls'][:4]}")
                if kind == "delegation":
                    outside = sorted(set(news.get(c["owner"], [])) - DELEGATION_HELPERS)
                    if outside:
                        bad.append(f"R3 {rel}:{c['line']} {key}: a delegation adapter constructed outside the "
                                   f"delegation helpers: {outside}")
            else:
                verdict = "STATE-CHANGING (not a declared close port)"
                bad.append(f"R1 {rel}:{c['line']} {key} changes state on a loop exit: writes {c['writes']} calls "
                           f"{c['calls'][:4]} | {c['body'][:120]}")
            lines.append(f"  {rel}:{c['line']} {key}: {verdict}; writes {c['writes'] or '-'}; calls {c['calls'][:3] or '-'}")
    for key in sorted(set(CLOSE_PORTS) - seen_ports):
        bad.append(f"R2 the declared close port {key} was not found in {root.relative_to(REPO).as_posix()}")
    auth = {}
    for rec in facts.values():
        auth.update(rec["authorities"])
    for need in ("pyForIter", "__pyIsLibIter", "__pyNoClose", "__pyEagerIter"):
        if need not in auth:
            bad.append(f"R4 the loop authority {need} is missing")
    nc = auth.get("__pyNoClose", "")
    if re.search(r"\breturn\s*[:(]", nc.replace("return {", "")):
        bad.append(f"R4 __pyNoClose hands the loop an iterator with a return(): {nc.strip()[:160]}")
    if "__pyIsLibIter" in auth and "__lincGenOf" not in auth["__pyIsLibIter"]:
        bad.append("R4 __pyIsLibIter no longer recognises a standard-library iterator by its registry (__lincGenOf)")
    for f in ("pyForIter", "__pyEagerIter"):
        if f in auth and not ("__pyIsLibIter" in auth[f] and "__pyNoClose" in auth[f]):
            bad.append(f"R4 {f} does not hand a standard-library iterator to the loop through __pyNoClose")
    for f, rec in sorted(facts.items()):
        rel = Path(f).resolve().relative_to(REPO).as_posix()
        for u in rec.get("unresolved", []):
            bad.append(f"R7 {rel}:{u['line']} a {u['form']} the scan cannot resolve (it could define a closer): {u['text'][:120]}")
    nfor = sum(len(r["forOf"]) for r in facts.values())
    nfn = len({(f, x["fn"]) for f, r in facts.items() for x in r["forOf"]})
    lines.append(f"  for…of sites (implicit IteratorClose): {nfor} in {nfn} functions; each reaches only the closers "
                 "above, or a JS generator's own return() (a consumer's exit over a value: the residual, the pinned "
                 "rows of tests/linc/iter_lifetime.py)")
    return lines, bad


def scan(binary: Path | None = None) -> tuple[list[str], list[str]]:
    binary = binary or REPO / "target" / "release" / "pyths"
    report, bad = [], []
    for root in COPIES:
        files = runtime_files(root)
        if not files:
            bad.append(f"R6 no runtime files under {root}")
            continue
        report.append(f"{root.relative_to(REPO).as_posix()} ({len(files)} files):")
        lines, b = judge(ast_facts(files), root)
        report += lines
        bad += b
    a, b = (runtime_files(c) for c in COPIES)
    ra = {p.relative_to(COPIES[0]).as_posix(): p.read_bytes() for p in a}
    rb = {p.relative_to(COPIES[1]).as_posix(): p.read_bytes() for p in b}
    differ = sorted(k for k in set(ra) | set(rb) if ra.get(k) != rb.get(k))
    report.append(f"runtime copies: {len(ra)} / {len(rb)} files, {len(differ)} differ")
    if differ:
        bad.append(f"R6 the runtime copies differ: {differ[:5]}")
    body, b = emitted_probe(binary)
    loops = re.findall(r"for \((?:const |let )?[\w$]+ of ((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)", body)
    report.append(f"emitted probe ({binary.name}): {len(loops)} for…of loops: " + "; ".join(sorted(set(loops)))[:600])
    report.append("emitted probe arguments: " + "; ".join(sorted(set(re.findall(r"__pyEagerIter\([^)]*\)|pySeq\([gh]\)", body)))))
    bad += b
    return report, bad


# Planted violations: (id, file, anchor, replacement, needs a compiler build)
_RT = REPO / "runtime" / "src" / "runtime.js"
_VRT = COPIES[1] / "runtime.js"
PLANTS = [
    ("iterbase_return_changes_state", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n    return(v) { this._sv = undefined; return { value: v, done: true }; }",
     False, "R1"),
    # linc6's mechanism: the dict iterator's return() releasing its watch unless marked kept
    ("dictiter_kept_return", _RT, "    __drain() {\n        const out = __PY_STAMP.fresh([]);\n        for (let v = __pyFnCall(__pyExcHost(this._n), this); v !== __PY_END; v = __pyFnCall(__pyExcHost(this._n), this)) out.push(v);\n        return out;\n    }\n    // dictiter_len",
     "    return(v) { if (!this.kept && this.w !== null) this._unwatch(); return { value: v, done: true }; }\n"
     "    __drain() {\n        const out = __PY_STAMP.fresh([]);\n        for (let v = __pyFnCall(__pyExcHost(this._n), this); v !== __PY_END; v = __pyFnCall(__pyExcHost(this._n), this)) out.push(v);\n        return out;\n    }\n    // dictiter_len",
     False, "R1"),
    # a closer whose return() writes a CAPTURED variable (module state), not a member: R1 must see it
    ("captured_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v) { __plantClosed = true; return { value: v, done: true }; }",
     False, "R1"),
    # the same captured write behind a block-scoped shadow in a dead block, and through destructuring patterns: the
    # scan resolves each written name to its lexical binding and walks every target of a pattern
    ("scoped_shadow_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v) { if (false) { let __plantClosed; } __plantClosed = true; return { value: v, done: true }; }",
     False, "R1"),
    ("destructuring_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v) { [__plantClosed] = [true]; return { value: v, done: true }; }",
     False, "R1"),
    ("nested_object_default_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v) { const __plantLocal = 0; ({ a: [{ __plantClosed } = {}] } = { a: [{ __plantClosed: true }] }); return { value: v, done: true }; }",
     False, "R1"),
    # the closer's NON-BODY parts: a parameter default, a nested binding-pattern initialiser, a
    # local `const` destructuring default inside the body, and a computed key in a parameter pattern: each a
    # captured write the scan must see through the same scope-resolved analysis
    ("param_default_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v = (__plantClosed = true)) { return { value: v, done: true }; }",
     False, "R1"),
    ("param_pattern_default_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return({ a: [b = (__plantClosed = true)] = [] } = {}) { return { value: b, done: true }; }",
     False, "R1"),
    ("binding_initialiser_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return(v) { const { k = (__plantClosed = true) } = {}; return { value: k, done: true }; }",
     False, "R1"),
    ("param_computed_key_write_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = 0;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    return({ [__plantClosed++]: v } = {}) { return { value: v, done: true }; }",
     False, "R1"),
    ("property_closer_initialiser_write", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport const __plantObj = { return: (__plantClosed = true, (v) => ({ value: v, done: true })) };\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R1"),
    # linc11: closers discovered by the KEY they define (the review's computed-literal form, a template name, accessors),
    # and the fail-closed forms
    ("computed_literal_return_default_write", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport const __plantIt = {\n    [Symbol.iterator]() { return this; },\n"
     "    next() { return { done: __plantClosed, value: 1 }; },\n"
     "    [\"return\"](v = (__plantClosed = true)) { return { done: true }; }\n};\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R1"),
    ("computed_template_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    [`return`](v) { __plantClosed = true; return { value: v, done: true }; }",
     False, "R1"),
    ("getter_return_captured_write", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    get return() { __plantClosed = true; return (v) => ({ value: v, done: true }); }",
     False, "R1"),
    ("getter_returned_fn_write", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    get [\"return\"]() { return (v) => { __plantClosed = true; return { value: v, done: true }; }; }",
     False, "R1"),
    ("unresolved_computed_name", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "const __plantKey = [\"re\", \"turn\"].join(\"\");\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    [__plantKey](v) { return { value: v, done: true }; }",
     False, "R7"),
    # a concatenated key whose literal head a closer name starts with is still unresolved (the "w" + k resolution's pair)
    ("computed_prefix_could_be_closer", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantTail = \"turn\";\nexport class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n"
     "    [\"re\" + __plantTail](v) { return { value: v, done: true }; }",
     False, "R7"),
    ("member_assign_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport const __plantIt2 = { next() { return { done: true }; } };\n"
     "__plantIt2.return = function (v) { __plantClosed = true; return { value: v, done: true }; };\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R1"),
    ("member_assign_return_opaque", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "export const __plantIt3 = { next() { return { done: true }; } };\n__plantIt3[\"return\"] = __PyIterBase;\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R7"),
    ("define_property_return", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "let __plantClosed = false;\nexport const __plantIt4 = { next() { return { done: true }; } };\n"
     "Object.defineProperty(__plantIt4, \"return\", { value: function (v) { __plantClosed = true; return { value: v, done: true }; } });\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R1"),
    ("define_property_return_opaque", _RT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "export const __plantIt5 = { next() { return { done: true }; } };\n"
     "Object.defineProperty(__plantIt5, \"return\", __plantIt5);\n"
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     False, "R7"),
    ("noclose_forwards_return", _RT, "    next(v) { return __pyFnCall(__pyExcHost(this.it.next), this.it, v); }\n    [Symbol.iterator]() { return this; }",
     "    next(v) { return __pyFnCall(__pyExcHost(this.it.next), this.it, v); }\n    return(v) { return this.it.return(v); }\n    [Symbol.iterator]() { return this; }",
     False, "R1"),
    ("wrapper_not_self_iterator", _RT,
     "    [Symbol.iterator]() { return this; }\n    __iter__() { return this; }\n    __next__() { return __pyFnCall(__pyExcHost(this._c.send), this._c, null); }",
     "    [Symbol.iterator]() { return new __PyCoroWrapper(this._c); }\n    __iter__() { return this; }\n    __next__() { return __pyFnCall(__pyExcHost(this._c.send), this._c, null); }",
     False, "R2"),
    ("vendored_copy_only", _VRT, "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }",
     "export class __PyIterBase {\n    #pymade = __PY_STAMP.fresh(this); // the creation stamp of a Python value (runtime.js `__pyMade`)\n    [Symbol.iterator]() { return this; }\n    return(v) { this._sv = undefined; return { value: v, done: true }; }",
     False, "R1"),
    ("libiter_closed_by_loop", _RT,
     "        return __pyIsLibIter(x) ? __pyNoClose(x) : x;",
     "        return x;", False, "R4"),
    ("emitter_loop_unrouted", REPO / "crates" / "pyths_codegen_js" / "src" / "emit.rs",
     "                self.need_runtime(\"pyForIter\");\n                self.write(\"pyForIter\");\n                self.write(\"(\");",
     "                self.write(\"(\");", True, "R5"),
]


def controls() -> int:
    rc = 0
    only = os.environ.get("ICS_CONTROL_ONLY")
    for pid, f, old, new, build, rule in PLANTS:
        if only and pid not in only.split(","):
            continue
        orig = f.read_bytes()
        binary = None
        try:
            text = orig.decode("utf-8")
            assert text.count(old) == 1, f"{pid}: anchor not unique ({text.count(old)})"
            f.write_bytes(text.replace(old, new, 1).encode("utf-8"))
            if build:
                tgt = os.environ.get("VESC_CONTROL_TARGET", str(REPO / "target" / "view-escape-controls"))
                subprocess.run(["cargo", "build", "--release", "-p", "pyths_cli"], cwd=REPO, check=True,
                               capture_output=True, env=dict(os.environ, CARGO_TARGET_DIR=tgt))
                binary = Path(tgt) / "release" / "pyths"
            _, bad = scan(binary)
        finally:
            f.write_bytes(orig)
        hit = [b for b in bad if b.startswith(rule)]
        print(f"[iter-close-scan-control] {pid}: {'RED' if hit else 'NOT RED (control FAILED)'} "
              f"({len(bad)} failures, {len(hit)} of rule {rule}{': ' + hit[0][:150] if hit else ''})")
        rc |= 0 if hit else 1
    return rc


def gate(binary: str | None = None) -> int:
    report, bad = scan(Path(binary) if binary else None)
    for ln in report:
        print("[iter-close-scan] " + ln)
    for b in bad:
        print("[iter-close-scan] RED " + b)
    print("[iter-close-scan] " + ("RED" if bad else "GREEN: no runtime iterator without a Python finalizer is changed by a loop exit"))
    return (1 if bad else 0) + controls()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--controls", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--pyths")
    a = ap.parse_args(argv)
    report, bad = scan(Path(a.pyths) if a.pyths else None)
    text = "\n".join(["[iter-close-scan] " + ln for ln in report] + ["[iter-close-scan] RED " + b for b in bad]
                     + ["[iter-close-scan] " + ("RED" if bad else "GREEN: no runtime iterator without a Python finalizer is changed by a loop exit")])
    print(text)
    rc = 1 if bad else 0
    if a.controls:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            crc = controls()
        print(buf.getvalue(), end="")
        text += "\n" + buf.getvalue().rstrip("\n")
        rc |= crc
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.exit(main())
