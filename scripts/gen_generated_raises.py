#!/usr/bin/env python3
"""THE generated-raise table's lane copies (issue #565), generated from ONE source.

Source: `verification/message-table.json`, section `generated_raises` (each entry: `code`, `id`, `class`, a
`templates` key or null, optional `errno`). A raise the WASM compiler GENERATES sets the entry's own `__err_code`;
every lane that turns a code into an exception decodes it through a copy generated here:

  crates/pyths_hir/src/generated_raises.rs          the `GenRaise` enum the emitter's sites name (codes, class, str)
  pythscribe/runtime/generated_raises.py            the pip lanes (`status.py`: server + batch arms)
  crates/pyths_codegen_wasm/src/generated_raises.js the JS lanes: `include_str!`d into the npm glue by bridge.rs and
                                                    synced verbatim (markers) into the three `list_buffer.mjs` copies
                                                    by `scripts/sync_settle_call.py`; the built Gradio chunk carries it
                                                    as build output (checked by value here)

The Lean `MessageData.generatedRaise` table is generated from the same section by `verification/gen-message-data.py`.

  python scripts/gen_generated_raises.py            # (re)write the three generated copies
  python scripts/gen_generated_raises.py --check    # exit 1 if any copy (incl. the shim regions + chunk) drifted
  python scripts/gen_generated_raises.py --lanes    # every host code->exception lane decodes through the table
                                                    # (its planted lanes must each turn it RED); which codes the
                                                    # EMITTER writes is decided on the emitted module
                                                    # (scripts/err_channel_gate.py)
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "verification" / "message-table.json"
RS_OUT = REPO / "crates" / "pyths_hir" / "src" / "generated_raises.rs"
PY_OUT = REPO / "pythscribe" / "runtime" / "generated_raises.py"
JS_OUT = REPO / "crates" / "pyths_codegen_wasm" / "src" / "generated_raises.js"
JS_BEGIN = "// <pyths-generated-raises:begin>"
JS_END = "// <pyths-generated-raises:end>"
SHIMS = [
    REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
]
CHUNK_DIR = REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
CODE_MIN, CODE_MAX = 32, 99  # below the custom-class range (100+); above every class code (1..10)
CLASS_CODES = {"ValueError": 1, "TypeError": 2, "IndexError": 3, "KeyError": 4, "ZeroDivisionError": 5,
               "AssertionError": 6, "RuntimeError": 7, "Exception": 8, "OverflowError": 9, "AttributeError": 10}
JS_NAME = "__PY_GENERATED_RAISES"
# the Lean exception-propagation model's copy (verification/ExcPropagation.lean, between these markers): the codes the
# shipped sites set, the handler match and both host decodes are stated over THIS region (#565 lock revision 5)
LEAN_EXC = REPO / "verification" / "ExcPropagation.lean"
LEAN_BEGIN = "-- <pyths-generated-raises:begin>"
LEAN_END = "-- <pyths-generated-raises:end>"


def camel(s: str) -> str:
    return "".join(p.capitalize() for p in s.split("_"))


def load(path: Path = TABLE) -> list[dict]:
    t = json.loads(path.read_text(encoding="utf-8"))
    templates, rows = t["templates"], t["generated_raises"]
    out, seen_code, seen_id = [], set(), set()
    for r in rows:
        code, rid, cls, tk = r["code"], r["id"], r["class"], r["template"]
        if not (CODE_MIN <= code <= CODE_MAX) or code in seen_code:
            raise SystemExit(f"generated_raises: code {code} ({rid}) outside {CODE_MIN}..{CODE_MAX} or duplicated")
        if rid in seen_id or not re.fullmatch(r"[a-z][a-z0-9_]*", rid):
            raise SystemExit(f"generated_raises: id {rid!r} invalid or duplicated")
        if cls not in CLASS_CODES:
            raise SystemExit(f"generated_raises: {rid}: class {cls!r} has no WASM class code")
        if tk is not None and (tk not in templates or "{" in templates[tk]):
            raise SystemExit(f"generated_raises: {rid}: template {tk!r} missing or parameterised")
        seen_code.add(code)
        seen_id.add(rid)
        if tk is None:
            args = None
        else:
            args = ((r["errno"],) if "errno" in r else ()) + (templates[tk],)
        out.append({"code": code, "id": rid, "class": cls, "template": tk, "args": args,
                    "str": None if args is None else exc_str(args), "errno": r.get("errno")})
    return out


def exc_str(args: tuple) -> str:
    """`Objects/exceptions.c:BaseException_str`: '' for no args, str(args[0]) for one, repr(args) otherwise."""
    if len(args) == 0:
        return ""
    if len(args) == 1:
        return str(args[0])
    return repr(tuple(args))


def rust_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def gen_rust(rows: list[dict]) -> str:
    L = ["// GENERATED FILE -- do not edit by hand. Source: verification/message-table.json `generated_raises`,",
         "// generator: scripts/gen_generated_raises.py (`--check` is the drift gate, `--lanes` the lane gate).",
         "//! #565: the generated-raise table. A raise the WASM compiler GENERATES sets its entry's own `__err_code`",
         "//! (32..99); a user `raise X` keeps X's class code (`exception_code`). Every lane decodes a code through a",
         "//! copy generated from the same table, so the message CPython gives travels with the code.",
         "",
         "/// One generated-raise site kind (one CPython deciding function).",
         "#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]",
         "pub enum GenRaise {"]
    for r in rows:
        L.append(f"    /// `{r['class']}` {('`' + r['str'] + '`') if r['str'] is not None else '(value-dependent message)'}")
        L.append(f"    {camel(r['id'])},")
    L.append("}")
    L.append("")
    L.append("impl GenRaise {")
    L.append("    /// Every entry, in table order.")
    L.append("    pub const ALL: &'static [GenRaise] = &[")
    for r in rows:
        L.append(f"        GenRaise::{camel(r['id'])},")
    L.append("    ];")
    for fname, ty, key in (("code", "i32", "code"), ("class", "&'static str", "class"), ("id", "&'static str", "id")):
        L.append("")
        L.append(f"    pub const fn {fname}(self) -> {ty} {{")
        L.append("        match self {")
        for r in rows:
            v = r[key] if key == "code" else rust_str(r[key])
            L.append(f"            GenRaise::{camel(r['id'])} => {v},")
        L.append("        }")
        L.append("    }")
    L.append("")
    L.append("    /// CPython's `str(e)` for this site (`None`: the message is value-dependent).")
    L.append("    pub const fn message(self) -> Option<&'static str> {")
    L.append("        match self {")
    for r in rows:
        v = "None" if r["str"] is None else f"Some({rust_str(r['str'])})"
        L.append(f"            GenRaise::{camel(r['id'])} => {v},")
    L.append("        }")
    L.append("    }")
    L.append("")
    L.append("    /// The entry a generated code stands for.")
    L.append("    pub fn of_code(code: i32) -> Option<GenRaise> {")
    L.append("        GenRaise::ALL.iter().copied().find(|g| g.code() == code)")
    L.append("    }")
    L.append("}")
    L.append("")
    return "\n".join(L)


def gen_py(rows: list[dict]) -> str:
    L = ['"""GENERATED FILE -- do not edit by hand. Source: verification/message-table.json `generated_raises`;',
         "generator: scripts/gen_generated_raises.py.",
         "",
         "#565: code -> (CPython class name, CPython args) of every raise the WASM compiler GENERATES. `args` is None",
         "where CPython's message is value-dependent: the class is raised with the kernel's pooled message, if any.",
         '"""',
         "from __future__ import annotations",
         "",
         "GENERATED_RAISES: dict[int, tuple[str, tuple | None]] = {"]
    for r in rows:
        L.append(f"    {r['code']}: ({r['class']!r}, {r['args']!r}),  # {r['id']}")
    L.append("}")
    L.append("")
    return "\n".join(L)


# #565 round 9: an errno entry's text is the HOST C library's `strerror(errno)` (`Objects/floatobject.c:float_pow` ->
# `Python/errors.c:PyErr_SetFromErrno`: args `(errno, strerror(errno))`), so the JS lanes pick it from the host
# platform (Node / Deno / Bun `process.platform`): glibc's text on `linux`, the Windows CRT's / macOS's / the BSDs'
# on every other platform, and the latter where the platform is unknown (a browser; docs/known-limitations.md).
# The pip lanes call `os.strerror`. Keys: errno -> (glibc text, other text).
STRERROR = {34: ("Numerical result out of range", "Result too large")}
STRERROR_NAME = "__PY_STRERROR"
ERRNO_FN = "__pyErrnoStr"


def errno_token(n: int) -> str:
    """The parsed value of an errno entry's message (`__pyErrnoStr(n)`): platform-dependent, compared by form."""
    return f"<strerror {n}>"


def gen_js(rows: list[dict]) -> str:
    L = [JS_BEGIN,
         "// GENERATED -- do not edit by hand. Source: verification/message-table.json `generated_raises`; generator:",
         "// scripts/gen_generated_raises.py. #565: code -> [CPython class, CPython `str(e)` (null: value-dependent)] of",
         "// every raise the WASM compiler GENERATES; a user `raise X` keeps X's class code and its own message.",
         "// An errno entry (`PyErr_SetFromErrno`: `(errno, strerror(errno))`) carries the HOST C library's text,",
         "// decided from `process.platform` when this table is built: glibc's on linux, the Windows / macOS / BSD text",
         "// elsewhere and where the platform is unknown (a browser).",
         f"const {STRERROR_NAME} = {{"]
    for n, (glibc, other) in sorted(STRERROR.items()):
        assert "'" not in glibc + other and "\\" not in glibc + other
        L.append(f"  {n}: [{json.dumps(glibc)}, {json.dumps(other)}],")
    L += ["};",
          f"function {ERRNO_FN}(n) {{",
          '  const p = typeof process === "object" && process !== null ? process.platform : undefined;',
          f"  const t = {STRERROR_NAME}[n];",
          '  return `(${n}, \'${p === "linux" ? t[0] : t[1]}\')`;',
          "}",
          f"const {JS_NAME} = {{"]
    for r in rows:
        if r["str"] is not None and r.get("errno") is not None:
            n = r["errno"]
            if n not in STRERROR or r["str"] != repr((n, STRERROR[n][0])):
                raise SystemExit(f"generated_raises: {r['id']}: errno {n} has no STRERROR row matching {r['str']!r}")
            msg = f"{ERRNO_FN}({n})"
        else:
            msg = "null" if r["str"] is None else json.dumps(r["str"], ensure_ascii=False)
        L.append(f"  {r['code']}: [{json.dumps(r['class'])}, {msg}],")
    L.append("};")
    L.append(JS_END)
    return "\n".join(L) + "\n"


def lean_ctor(cls: str) -> str:
    return "." + cls[0].lower() + cls[1:]


def gen_lean(rows: list[dict]) -> str:
    L = [LEAN_BEGIN,
         "-- GENERATED -- do not edit by hand. Source: verification/message-table.json `generated_raises`; generator:",
         "-- scripts/gen_generated_raises.py (`--check` is the drift gate). code -> CPython class of every raise the WASM",
         "-- compiler GENERATES (the codegen `GenRaise` table, the glue / shim `__PY_GENERATED_RAISES` and `status.py`",
         "-- `GENERATED_RAISES` are generated from the same rows).",
         "def genRaiseRows : List (Nat × Cls) :=",
         "  [" + ",\n   ".join(f"({r['code']}, {lean_ctor(r['class'])})" for r in rows) + "]"]
    for r in rows:
        L.append(f"def gen{camel(r['id'])} : Nat := {r['code']}")
    L.append(LEAN_END)
    return "\n".join(L) + "\n"


def lean_region(text: str) -> str | None:
    i, j = text.find(LEAN_BEGIN), text.find(LEAN_END)
    if i < 0 or j < i:
        return None
    return text[i: j + len(LEAN_END)] + "\n"


def write_lean(rows: list[dict]) -> None:
    text = LEAN_EXC.read_text(encoding="utf-8")
    cur = lean_region(text)
    assert cur is not None, "ExcPropagation.lean has no generated-raises region"
    LEAN_EXC.write_text(text.replace(cur, gen_lean(rows)), encoding="utf-8", newline="\n")


def js_region(text: str) -> str | None:
    text = text.replace("\r\n", "\n")
    if JS_BEGIN not in text or JS_END not in text:
        return None
    return text[text.index(JS_BEGIN): text.index(JS_END) + len(JS_END)] + "\n"


def parse_js_table(text: str) -> dict[int, tuple[str, str | None]] | None:
    """The `__PY_GENERATED_RAISES` object literal of any JS text (a shim, the glue, the built chunk: `const` or
    `var`), parsed by value (rows `N: ["Class", "msg" | null]`)."""
    m = re.search(rf"\b(?:const|var|let)\s+{JS_NAME}\s*=\s*\{{(.*?)\n\}};", text, re.S)
    if not m:
        return None
    out = {}
    for rm in re.finditer(r'(\d+)\s*:\s*\[\s*("(?:[^"\\]|\\.)*")\s*,\s*(null|"(?:[^"\\]|\\.)*"|'
                          + ERRNO_FN + r'\(\s*(\d+)\s*\))\s*\]', m.group(1)):
        v = rm.group(3)
        out[int(rm.group(1))] = (json.loads(rm.group(2)), None if v == "null" else errno_token(int(rm.group(4)))
                                 if rm.group(4) else json.loads(v))
    return out


def parse_js_strerror(text: str) -> dict[int, tuple[str, str]] | None:
    """The `__PY_STRERROR` literal of any JS text (`N: ["glibc", "other"]`)."""
    m = re.search(rf"\b(?:const|var|let)\s+{STRERROR_NAME}\s*=\s*\{{(.*?)\}};", text, re.S)
    if not m:
        return None
    return {int(a): (json.loads(b), json.loads(c)) for a, b, c in
            re.findall(r'(\d+)\s*:\s*\[\s*("(?:[^"\\]|\\.)*")\s*,\s*("(?:[^"\\]|\\.)*")\s*\]', m.group(1))}


def parse_js_errno_fn(text: str) -> str | None:
    """The body of the `__pyErrnoStr` helper of any JS text, normalized for the bundler's rewrites only (whitespace,
    `void 0` for `undefined`): its platform conditional is compared token for token, not merely found by name."""
    m = re.search(rf"function\s+{ERRNO_FN}\s*\(\s*n\s*\)\s*\{{(.*?)\n\}}", text, re.S)
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(1).replace("void 0", "undefined")).strip()


def want_js_table(rows) -> dict[int, tuple[str, str | None]]:
    return {r["code"]: (r["class"], errno_token(r["errno"]) if r["str"] is not None and r.get("errno") is not None
                        else r["str"]) for r in rows}


def lean_guard_table(path: Path) -> dict[int, tuple[str, str | None]]:
    out = {}
    for m in re.finditer(r'^#guard generatedRaise (\d+) = some \(("(?:[^"\\]|\\.)*"), (none|some ("(?:[^"\\]|\\.)*"))\)$',
                         path.read_text(encoding="utf-8"), re.M):
        out[int(m.group(1))] = (json.loads(m.group(2)), None if m.group(3) == "none" else json.loads(m.group(4)))
    return out


def shipped_py_table() -> dict[int, tuple[str, str | None]]:
    ns: dict = {}
    exec(compile(PY_OUT.read_text(encoding="utf-8"), str(PY_OUT), "exec"), ns)
    return {c: (cls, None if args is None else exc_str(args)) for c, (cls, args) in ns["GENERATED_RAISES"].items()}


def chunk_files() -> list[Path]:
    return sorted(CHUNK_DIR.glob("list_buffer-*.js"))


def check(rows) -> list[str]:
    bad = []
    for path, text in ((RS_OUT, gen_rust(rows)), (PY_OUT, gen_py(rows)), (JS_OUT, gen_js(rows))):
        cur = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.exists() else ""
        if cur != text:
            bad.append(f"{path.relative_to(REPO)} is stale (run scripts/gen_generated_raises.py)")
    if lean_region(LEAN_EXC.read_text(encoding="utf-8")) != gen_lean(rows):
        bad.append(f"{LEAN_EXC.relative_to(REPO)}: the generated-raises region drifted (run scripts/gen_generated_raises.py)")
    want = gen_js(rows)
    for s in SHIMS:
        if js_region(s.read_text(encoding="utf-8")) != want:
            bad.append(f"{s.relative_to(REPO)}: the generated-raise region drifted (run scripts/sync_settle_call.py)")
    # the Lean message layer states the SAME rows (`#guard generatedRaise N = ...` in MessageData.lean, generated by
    # verification/gen-message-data.py): compared with the SHIPPED pip module's values, not with the JSON
    lean = lean_guard_table(REPO / "verification" / "MessageData.lean")
    shipped = shipped_py_table()
    if lean != shipped:
        bad.append(f"MessageData.lean `generatedRaise` guards != pythscribe/runtime/generated_raises.py "
                   f"(lean-only {sorted(set(lean.items()) - set(shipped.items()))[:3]}, "
                   f"shipped-only {sorted(set(shipped.items()) - set(lean.items()))[:3]})")
    chunks = chunk_files()
    if not chunks:
        bad.append("no built Gradio chunk list_buffer-*.js found")
    for c in chunks:
        ct = c.read_text(encoding="utf-8")
        if parse_js_table(ct) != want_js_table(rows):
            bad.append(f"{c.relative_to(REPO)}: the built chunk's {JS_NAME} differs from the table (rebuild the component)")
        if parse_js_strerror(ct) != STRERROR or parse_js_errno_fn(ct) != parse_js_errno_fn(want):
            bad.append(f"{c.relative_to(REPO)}: the built chunk's {STRERROR_NAME} / {ERRNO_FN} differ (rebuild the component)")
    return bad


N_CONTROLS = 5  # the planted drifts of `check_controls`, each must be seen


def check_controls(rows) -> list[str]:
    """The --check gate's paired controls, in memory on every run (the files are never touched): one message changed
    in a shim region, one Lean guard's message changed, one row dropped from the built chunk -- each must be seen."""
    failed = []
    want = gen_js(rows)
    shim = SHIMS[0].read_text(encoding="utf-8")
    first = next(r for r in rows if r["str"])
    mutated = shim.replace(json.dumps(first["str"]), json.dumps(first["str"] + "!"), 1)
    if mutated == shim or js_region(mutated) == want:
        failed.append("a shim region with a changed message stayed equal")
    lean_text = (REPO / "verification" / "MessageData.lean").read_text(encoding="utf-8")
    lm = lean_text.replace(f'#guard generatedRaise {first["code"]} = some ({json.dumps(first["class"])}, some '
                           f'{json.dumps(first["str"])})', f'#guard generatedRaise {first["code"]} = some '
                           f'({json.dumps(first["class"])}, some {json.dumps(first["str"] + "!")})', 1)
    with tempfile.TemporaryDirectory() as td:
        t = Path(td) / "MessageData.lean"
        t.write_text(lm, encoding="utf-8")
        if lm == lean_text or lean_guard_table(t) == shipped_py_table():
            failed.append("a Lean guard with a changed message stayed equal to the shipped table")
    lt = LEAN_EXC.read_text(encoding="utf-8")
    lrow = f"({first['code']}, {lean_ctor(first['class'])})"
    lmut = lt.replace(lrow, f"({first['code']}, .keyError)", 1)
    if lmut == lt or lean_region(lmut) == gen_lean(rows):
        failed.append("an ExcPropagation.lean region with a changed class stayed equal")
    chunks = chunk_files()
    if chunks:
        ct = chunks[0].read_text(encoding="utf-8")
        cm = re.sub(rf"\n\t?\s*{rows[-1]['code']}: \[[^\n]*\],?", "", ct, count=1)
        if cm == ct or parse_js_table(cm) == want_js_table(rows):
            failed.append("a chunk with a dropped row stayed equal")
        # (#565 round 5: the errno helper's platform conditional, mutated in the built chunk, is seen by the table
        # check itself -- round 4 only looked for the helper's name, so only the separate errno runner saw it)
        em = ct.replace('p === "linux" ? t[0] : t[1]', 'p !== "linux" ? t[0] : t[1]', 1)
        if em == ct or parse_js_errno_fn(em) == parse_js_errno_fn(want):
            failed.append("a chunk with an inverted errno-helper conditional stayed equal")
    else:
        failed.append("no chunk to plant into")
    return failed

# ---------------------------------------------------------------------------------------------------------------
# --lanes: every HOST lane that turns `__err_code` into an exception decodes through the generated table.
#   Every shipped file that maps a code to an exception (reads `__err_code` and names a class through a code table)
#   must decode through the generated table (`__PY_GENERATED_RAISES` / `GENERATED_RAISES` / `generated_raises`). The
#   lane set is DISCOVERED (every shipped file that reads `__err_code` or holds an `ERROR_NAMES` table), and each
#   discovered file is classified: a LANE must reference the table; the non-lane readers are an explicit whitelist
#   with the reason. An unclassified discovered file is RED. Which codes the EMITTER writes is decided on the emitted
#   module, never on its Rust source: scripts/err_channel_gate.py (#565 with #652).
# ---------------------------------------------------------------------------------------------------------------
SHIPPED_ROOTS = ["pythscribe", "crates", "npm", "packages", "runtime"]
LANE_TOKENS = ("__PY_GENERATED_RAISES", "GENERATED_RAISES", "generated_raises")
# what a LANE must do with the table: a decode LOOKUP by code (a comment or an unused import does not count)
LANE_LOOKUP = {".py": re.compile(r"\bGENERATED_RAISES\.get\("), ".rs": re.compile(r"__PY_GENERATED_RAISES\[code\]"),
               ".mjs": re.compile(r"__PY_GENERATED_RAISES\[code\]"), ".js": re.compile(r"__PY_GENERATED_RAISES\[code\]")}
NON_LANE = {
    # reset-only / pass-through readers: they never turn a code into an exception
    "pythscribe/build/optimizer.py": "names the mutable globals binaryen must keep; no decode",
    "pythscribe/data/engine.py": "carries `.wasm_err_code` through the CPython replay; the class comes from status.py",
    "crates/pyths_codegen_wasm/src/settle_call.js": "the settle ORDER only; `__check_err` is the shim's / glue's",
    "crates/pyths_codegen_wasm/src/emit.rs": "the producer (its writes: scripts/err_channel_gate.py, on the emitted module)",
    "crates/pyths_codegen_wasm/src/engine.rs": "the producer's batch entry: copies the code into the OutRecord",
    "crates/pyths_codegen_wasm/src/abi.rs": "the ABI contract text (global names)",
    "crates/pyths_codegen_wasm/src/lib.rs": "re-exports / docs",
    "crates/pyths_codegen_wasm/src/optimize.rs": "keeps the global alive through wasm-opt",
    "crates/pyths_codegen_wasm/src/test_faults.rs": "test-faults build only: the reset prologue text",
    "crates/pyths_codegen_wasm/src/numrepr_cells.rs": "the producer (its writes: scripts/err_channel_gate.py, on the emitted module)",
    "crates/pyths_codegen_wasm/src/numrepr_table.rs": "the producer's lowering table (docs)",
    "pythscribe/runtime/__init__.py": "binds the exported globals into the StatusRecord; the decode is status.py's",
    "crates/pyths_hir/src/wasm_analysis.rs": "admission + the class-code assignment (`exception_code`)",
    "crates/pyths_codegen_wasm/src/err_ledger.rs": "the sink check of the emitted module: AUTHORIZES each `__err_code` "
        "write by its provenance (refuses a module); never maps a code to an exception",
    "crates/pyths_codegen_wasm/src/pending_check.rs": "the pending-error check of the emitted module (#670): proves "
        "each user call is followed by `global.get $__err_code; if`; holds no class table, never maps a code to an "
        "exception (sweep18b r2 A73)",
    # validation harnesses that hold a class-code literal but never decode a kernel's code with it
    "verification/exc_propagation_shipped_binding.py": "transliteration leg: compares the Lean / bridge / status "
        "CLASS tables; its kernel runs decode through the shipped lanes (ServerKernel, the glue)",
    "tests/pythscribe/test_gradio_callback_shim_err.py": "pins the class tables across copies (SF-2)",
    "tests/differential/auto_route_demo.glue.js": "a committed glue fixture (build output of its own committed module)",
    "tests/pythscribe/fixtures/settle_call_m1/list_buffer_pre_m1_chunk.js": "a frozen PRE-M1 chunk fixture (the settle "
        "identity lint's historical input); never loaded as a lane",
}
# validation harnesses (tests, verification, tools, scripts) that decode a kernel's code by hand are lanes too: one is
# discovered by its CLASS-code literal (`1: "ValueError", 2: "TypeError"`); `@generated` build outputs are skipped
HARNESS_ROOTS = ["tests", "verification", "tools", "scripts"]
CLASS_LITERAL = re.compile(r"""1:\s*["']ValueError["'],\s*2:\s*["']TypeError""")
# `#[cfg(test)]` control modules of the codegen crate read `__err_code` to ASSERT on it; they never decode for a user
CONTROL_MODULE = re.compile(r"crates/pyths_codegen_wasm/src/[a-z0-9_]*controls[a-z0-9_]*\.rs$")
SITE_COUNT: list[int] = []


def _shipped_files(root: Path):
    for top in SHIPPED_ROOTS:
        base = root / top
        if not base.exists():
            continue
        for f in base.rglob("*"):
            if not f.is_file() or f.suffix not in (".py", ".mjs", ".js", ".ts", ".rs"):
                continue
            rel = f.relative_to(root).as_posix()
            if any(p in rel for p in ("/node_modules/", "/tests/", "/target/", "test_", "_test.", ".test.", "/dist/")):
                continue
            if rel.startswith("crates/") and "/src/" not in rel:
                continue
            yield f, rel


def scan_lanes(root: Path) -> tuple[list[str], list[str]]:
    bad, lanes = [], []
    for top in HARNESS_ROOTS:
        base = root / top
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.suffix not in (".py", ".mjs", ".js") or "node_modules" in f.parts:
                continue
            rel = f.relative_to(root).as_posix()
            if rel in ("scripts/gen_generated_raises.py", "tests/differential/gen_565_raise_rows.py"):
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if "@generated" in text[:300] or not CLASS_LITERAL.search(text) or rel in NON_LANE:
                continue
            lanes.append(rel)
            if not LANE_LOOKUP[f.suffix].search(text):
                bad.append(f"{rel}: maps an error code to an exception (a class-code table) without the generated-raise table")
    for f, rel in _shipped_files(root):
        text = f.read_text(encoding="utf-8", errors="replace")
        if rel.endswith(("generated_raises.py", "generated_raises.js", "generated_raises.rs")):
            continue
        reads = "__err_code" in text or "err_code" in text and "ERROR_NAMES" in text
        table = re.search(r"\b(?:__)?ERROR_NAMES\b", text) is not None
        if not (reads or table):
            continue
        is_lane = table and re.search(r"ERROR_NAMES\s*(?:\[|\.get\()", text) is not None
        if not is_lane and (rel in NON_LANE or CONTROL_MODULE.search(rel)):
            continue
        if is_lane:
            lanes.append(rel)
            if not LANE_LOOKUP[f.suffix].search(text):
                bad.append(f"{rel}: maps an error code to an exception (ERROR_NAMES lookup) without the generated-raise table")
            continue
        if rel not in NON_LANE:
            bad.append(f"{rel}: reads `__err_code` but is neither a classified lane nor a whitelisted non-lane reader")
    return bad, lanes


def _copy_tree(tmp: Path) -> Path:
    root = tmp / "repo"
    for top in SHIPPED_ROOTS + ["verification", "tests", "tools", "scripts"]:
        src = REPO / top
        if not src.exists():
            continue
        shutil.copytree(src, root / top, ignore=shutil.ignore_patterns("node_modules", "target", ".lake", "*.olean"))
    return root


LANE_PLANTS = {
    # the pip server lane decodes without the table
    "lane-status-py": ("pythscribe/runtime/status.py", "GENERATED_RAISES.get(code)", "{}.get(code)"),
    # a shim copy decodes without the table
    "lane-shim": ("pythscribe/streamlit/wasm_component/list_buffer.mjs", "__PY_GENERATED_RAISES[code]", "undefined"),
    # the npm glue writer decodes without the table
    "lane-bridge": ("crates/pyths_codegen_wasm/src/bridge.rs", "__PY_GENERATED_RAISES[code]", "undefined"),
    # a NEW lane file (a worker path) that decodes with the class table only
    "lane-new-file": ("pythscribe/data/worker_decode.py", None,
                      "from pythscribe.runtime.status import ERROR_NAMES\n\n"
                      "def decode(code):\n    return ERROR_NAMES.get(code)  # reads __err_code\n"),
    # a validation harness that decodes kernel codes with the class table only
    "lane-harness": ("tests/differential/wasm_net/run_wasm_direct.mjs", "__PY_GENERATED_RAISES[code]", "undefined"),
    # a NEW shipped reader of `__err_code` that is neither a lane nor classified (the err_ledger.rs shape, unlisted)
    "reader-unclassified": ("crates/pyths_codegen_wasm/src/err_reader_unlisted.rs", None,
                            "//! reads the `__err_code` writes of a module\npub fn n() -> usize { 0 }\n"),
}


def _plant(root: Path, name: str) -> None:
    rel, old, new = LANE_PLANTS[name]
    p = root / rel
    s = p.read_text(encoding="utf-8") if p.exists() else ""
    if old is None:
        assert not p.exists(), f"plant target exists: {name}"
        p.write_text(new, encoding="utf-8")
        return
    assert old in s, f"plant anchor missing: {name}"
    s2 = s.replace(old, new)
    p.write_text(s2, encoding="utf-8")




def lanes_controls(baseline: list[str]) -> list[dict]:
    """Each lane plant, applied to a copy of the tree, must add a finding (RED)."""
    work = REPO / "target" / f"lanes-{uuid4().hex}"
    work.mkdir(parents=True)
    out = []
    try:
        root = _copy_tree(work)
        for name, (rel, _, _) in LANE_PLANTS.items():
            path = root / rel
            original = path.read_bytes() if path.exists() else None
            try:
                _plant(root, name)
                pb, _ = scan_lanes(root)
                findings = [b for b in pb if b not in baseline]
                out.append({"id": name, "expected": "RED", "actual": "RED" if findings else "GREEN",
                            "findings": findings})
            finally:
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(original)
    finally:
        shutil.rmtree(work)
    return out


def main() -> int:
    rows = load()
    args = sys.argv[1:]
    if "--check" in args:
        bad = check(rows)
        for b in bad:
            print("DRIFT:", b)
        ctl = check_controls(rows)
        for c in ctl:
            print("PAIRED CONTROL FAILED (drift):", c)
        print(f"[generated-raises] {len(rows)} entries; copies {'OK' if not bad else 'STALE'}; "
              f"in-run drift controls RED {N_CONTROLS - len(ctl)}/{N_CONTROLS}")
        return 1 if bad or ctl else 0
    if "--lanes" in args:
        bad, lanes = scan_lanes(REPO)
        print(f"[generated-raises lanes] lanes on the table: "
              f"{len(lanes) - sum(1 for b in bad if 'without the generated-raise table' in b)}/{len(lanes)} "
              f"({', '.join(sorted(lanes))})")
        for b in bad:
            print("  RED:", b)
        ctl = lanes_controls(bad)
        for c in ctl:
            note = f" -- {c['findings'][0]}" if c["findings"] else ""
            print(f"  plant {c['id']}: {c['actual']}{' (CONTROL FAILED)' if c['actual'] != 'RED' else ''}{note}")
        ok = not bad and all(c["actual"] == "RED" for c in ctl)
        print(f"[generated-raises lanes] {'PASS' if ok else 'FAIL'}: real tree {'clean' if not bad else 'RED'}; "
              f"lane plants RED {sum(c['actual'] == 'RED' for c in ctl)}/{len(ctl)}")
        return 0 if ok else 1
    for path, text in ((RS_OUT, gen_rust(rows)), (PY_OUT, gen_py(rows)), (JS_OUT, gen_js(rows))):
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(REPO)}")
    write_lean(rows)
    print(f"wrote the region of {LEAN_EXC.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
