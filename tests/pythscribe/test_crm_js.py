"""#534 C6 (GitHub #549; requirements §4.10): the plain JS backend is correctly rounded.

SPOTs through the SHIPPED path (`pyths run`, `pyths compile --target js` + the runtime package on node, Bun and
Deno) and the paired negative controls of the C6 gates, each a sandwich in ONE run (the clean tree GREEN, the
mutant RED with its predicted symptom). Mutants are applied to scratch COPIES of the runtime / the compiler
sources, never to committed files.

  W-C15  the raw corpus through the runtime's `crm_<f>`                                (js-node / bun / deno)
  W-C16/W-C17  the Python-level rows (`**`, `pow`, `math.pow`, `operator.pow`, `math.<f>`, guards, signed
         zeros, the user's `3 ** -6`, the user-`def exp` shadow, `from math import pow`) vs the reference
  W-C19 / NC-C26  `node --jitless`: the loud `PythscribeRefused("crm-unavailable: pow: ...")`, loader mutants
  W-C21 / NC-C28  two-argument `math.log` (the 42 committed CPython 3.14.7 rows) and its mutants
  NC-C22 `crm-js-host-math`  the lint and its (a)-(e) mutants
  NC-C24 (c)/(e)/(f)  zero cost unbundled (Z0 with `src/crm/` deleted), link exactness, the collector miss
  NC-C30 / W-C22  the import cycle and the body-registration / late-import mutants
  P-C6 / P-C7  generated rows vs `cr_ref` / the guard reference, and the planted `y == 3.0 -> x*x*x` mutant
  review r1 B1  the `pyths bundle` lane (the rows that need no stdlib module, js-node / bun / deno), the
         missing-routine (`crm-unlinked`) and pre-fix drop-imports (`ReferenceError`) controls, `--jitless`
  review r1 S1  `random`'s distributions vs CPython's random.py on a correctly rounded libm (and vs plain
         CPython 3.14.7 wherever the oracle's libm is correctly rounded), the host-math mutant RED
"""
from __future__ import annotations

import gzip
import json
import random
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate

sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "crm"))
import cr_ref  # noqa: E402
import js_lanes as L  # noqa: E402

CORPUS = REPO / "tests" / "pythscribe" / "crm" / "corpus"
LOG2ARG = REPO / "tests" / "fixtures" / "crm" / "log2arg_cpython_3.14.7.txt"
JS_LANES = ["js-node", "js-bun", "js-deno"]


def need_pyths():
    gate(L.PYTHS.is_file(), f"the release pyths binary is required at {L.PYTHS}")


def need(lane):
    gate(L.have(lane), f"{L.HOSTS[lane][0]} is required for the {lane} lane")


def f2b(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def cr_repr(f: str, *args: float) -> str:
    return "V " + repr(cr_ref.bits_to_float(cr_ref.cr(f, [f2b(a) for a in args])))


# ------------------------------------------------------------------------------------------- W-C15
@pytest.mark.parametrize("lane", JS_LANES)
def test_w_c15_raw_corpus_through_the_runtime_routine_modules(lane):
    need(lane)
    host = L.HOSTS[lane]
    r = subprocess.run([*host, str(REPO / "tests/pythscribe/crm/run_corpus_js.mjs"), str(REPO / "runtime/src"), str(CORPUS)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    res = L.json_lines(r.stdout)
    assert {x["f"] for x in res} == set(cr_ref_routines()), res
    bad = [x for x in res if x["diffs"]]
    assert not bad, bad
    assert sum(x["rows"] for x in res) > 1_000_000


def cr_ref_routines():
    return ["exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow"]


# ------------------------------------------------------------------------------------- W-C16 / W-C17
# (row, reference): None = CPython's own outcome; ("cr", f, *args) = the correctly rounded value (a single
# CRM op, where the platform libm may differ: the per-platform divergence list, U8); a literal = a documented
# contract (channel R).
ROWS = [
    ("3 ** -6", ("cr", "pow", 3.0, -6.0)),  # the user's witness (node's host: ...533)
    ("2.0 ** 0.5", ("cr", "pow", 2.0, 0.5)), ("2 ** 0.5", ("cr", "pow", 2.0, 0.5)),
    ("1.5 ** 2.5", ("cr", "pow", 1.5, 2.5)), ("10 ** -2", ("cr", "pow", 10.0, -2.0)),
    ("True ** 0.5", None), ("0.5 ** 1075.0", ("cr", "pow", 0.5, 1075.0)),
    ("pow(2, 0.5)", ("cr", "pow", 2.0, 0.5)), ("pow(2.0, 3)", None), ("pow(2, 0.5, None)", ("cr", "pow", 2.0, 0.5)),
    ("math.pow(2, 0.5)", ("cr", "pow", 2.0, 0.5)), ("operator.pow(1.5, 2.5)", ("cr", "pow", 1.5, 2.5)),
    ("math.exp(1.0)", ("cr", "exp", 1.0)), ("math.exp(-0.5)", ("cr", "exp", -0.5)),
    ("math.log(10.0)", ("cr", "log", 10.0)), ("math.log2(3.0)", ("cr", "log2", 3.0)),
    ("math.log10(7.0)", ("cr", "log10", 7.0)), ("math.sin(1e22)", ("cr", "sin", 1e22)),
    ("math.cos(2.5)", ("cr", "cos", 2.5)), ("math.tan(1.0)", ("cr", "tan", 1.0)),
    ("math.asin(0.3)", ("cr", "asin", 0.3)), ("math.acos(-0.7)", ("cr", "acos", -0.7)),
    ("math.atan(1e10)", ("cr", "atan", 1e10)), ("math.atan2(1.0, -3.0)", ("cr", "atan2", 1.0, -3.0)),
    ("math.log(8.0, 2.0)", None), ("math.log(1000, 10)", None),
    ("0.0 ** -1.0", None), ("math.log(-1.0)", None), ("math.exp(1000.0)", None), ("math.sqrt(-1.0)", None),
    ("math.sin(float('inf'))", None), ("math.asin(2.0)", None), ("math.pow(0.0, -1.0)", None),
    ("(-8.0) ** 0.5", "E PythscribeRefused"),  # CPython: a complex; the JS backend: channel R (documented)
    ("math.pow(-8.0, 0.5)", None), ("1.0 ** float('nan')", None), ("(-1.0) ** float('inf')", None),
    ("0.0 ** float('-inf')", None), ("math.sin(-0.0)", None), ("(-0.0) ** 3.0", None),
    ("math.atan2(-0.0, -1.0)", None), ("10.0 ** 400.0", None), ("(-10.0) ** 400.5", None),
    ("2 ** 100", None), ("(-3) ** 5", None), ("3 ** 33", None), ("math.sqrt(2.0)", None),
    ("math.exp(709.78)", ("cr", "exp", 709.78)), ("math.log(2**1024, 2)", None), ("math.atan2(0.0, -0.0)", None),
    ("xs[0] ** 2.0", ("cr", "pow", 1.25, 2.0)), ("aug()", ("cr", "pow", 1.1, 3.3)),
    ("exp_user(2.0)", None),  # a user `def exp` is not a CRM op (W-C17)
    ("mpow(2, 0.5)", ("cr", "pow", 2.0, 0.5)),  # `from math import pow as mpow`
]
HEADER = """import math
import operator
from math import pow as mpow
xs = [1.25]
def aug():
    z = 1.1
    z **= 3.3
    return z
def exp_user(x: float) -> float:
    return x + 1.0
"""


def expected_rows(d: Path) -> dict[str, str]:
    cp = L.cpython(d, L.outcome_program([r for r, _ in ROWS], HEADER))
    assert cp.returncode == 0, cp.stderr
    got = L.lines_by_tag(cp.stdout)
    out = {}
    for i, (_, ref) in enumerate(ROWS):
        if ref is None:
            out[str(i)] = got[str(i)]
        elif isinstance(ref, str):
            out[str(i)] = ref
        else:
            out[str(i)] = cr_repr(ref[1], *ref[2:])
    return out


def diff(want: dict, got: dict) -> list[str]:
    return [f"{ROWS[int(k)][0]}: want {v!r}, got {got.get(k)!r}" for k, v in want.items() if got.get(k) != v]


@pytest.fixture(scope="module")
def rows_dir(tmp_path_factory):
    need_pyths()
    d = tmp_path_factory.mktemp("rows")
    L.install_runtime(d)
    L.compile_js(d, "main", L.outcome_program([r for r, _ in ROWS], HEADER))
    return d


def test_w_c16_w_c17_rows_under_pyths_run(rows_dir, tmp_path):
    want = expected_rows(tmp_path)
    r = L.run_ps(tmp_path, L.outcome_program([r for r, _ in ROWS], HEADER))
    assert r.returncode == 0, r.stderr
    assert not diff(want, L.lines_by_tag(r.stdout))
    assert L.lines_by_tag(r.stdout)["0"] == "V 0.0013717421124828531"


@pytest.mark.parametrize("lane", JS_LANES)
def test_w_c16_w_c17_rows_on_the_package_lanes(rows_dir, lane, tmp_path):
    need(lane)
    want = expected_rows(tmp_path)
    r = L.run_lane(lane, rows_dir)
    assert r.returncode == 0, r.stderr
    assert not diff(want, L.lines_by_tag(r.stdout))


def test_nc_c18_a_host_math_mutant_is_red_on_the_rows(tmp_path):
    """The JS runtime with host math in the value source (the pre-C6 behaviour) is RED on the rows whose host
    value is not CR on this host (node: `3 ** -6`, and the acos / pow divergence rows) -- the rows are
    discriminating, not vacuous."""
    need_pyths()
    need("js-node")
    want = expected_rows(tmp_path)
    L.install_runtime(tmp_path, mutate=[
        ("src/operators.js", '        const r = __crm("pow")(x, y);\n        return r !== Infinity ? r : fail(3);',
         '        const r = x ** y;\n        return r !== Infinity ? r : fail(3);'),
        ("src/stdlib/math.js", 'export function acos(x) { return __pyF(__crm("acos")(__unitArg(x))); }',
         'export function acos(x) { return __pyF(Math.acos(__unitArg(x))); }'),
    ])
    L.compile_js(tmp_path, "main", L.outcome_program([r for r, _ in ROWS], HEADER))
    r = L.run_lane("js-node", tmp_path)
    assert r.returncode == 0, r.stderr
    bad = diff(want, L.lines_by_tag(r.stdout))
    assert any(b.startswith("3 ** -6:") for b in bad), bad
    assert any(b.startswith("math.acos(-0.7):") for b in bad), bad


# ------------------------------------------------------------------------------------- W-C19 / NC-C26
NOWASM = "x = 3.0\ny = -6.0\nprint(2 * 3)\ntry:\n    print(x ** y)\nexcept Exception as e:\n    print('caught', type(e).__name__)\n"
REFUSAL_JS = """import { crm_pow } from "pyths-runtime/crm/pow";
for (const k of [1, 2]) {
  try { console.log("value", crm_pow(3, -6)); }
  catch (e) { console.log(k, e.constructor.name, e.name, String(e.message).slice(0, 22)); }
}
"""


def run_refusal(d: Path, lane: str) -> str:
    (d / "refusal.mjs").write_text(REFUSAL_JS, encoding="utf-8")
    r = L.run_lane(lane, d, "refusal.mjs")
    return r.stdout + r.stderr


def test_w_c19_jitless_is_loud_at_the_call_and_a_crm_free_program_runs(tmp_path):
    need("js-node")
    L.install_runtime(tmp_path)
    out = run_refusal(tmp_path, "js-nowasm")
    assert out.splitlines()[:2] == ["1 PythscribeRefused PythscribeRefused crm-unavailable: pow: ", "2 PythscribeRefused PythscribeRefused crm-unavailable: pow: "], out
    # with WebAssembly: the CR value
    assert run_refusal(tmp_path, "js-node").splitlines()[0] == "value 0.0013717421124828531"
    need_pyths()
    L.compile_js(tmp_path, "z0", "import math\nprint(2 * 3, math.floor(2.5), math.sqrt(2.0), 7 // 2)\n")
    r = L.run_lane("js-nowasm", tmp_path, "z0.js")
    assert r.returncode == 0 and r.stdout.strip() == "6 2 1.4142135623730951 3", r.stdout + r.stderr


LOADER = "src/crm/_load.js"
NC_C26 = {
    # (a) a host fallback when WebAssembly is absent: a value where the refusal is asserted
    "a-math-fallback": ([(LOADER, 'export function __crmLoad(name, b64) {\n',
                          'export function __crmLoad(name, b64) {\n    if (typeof WebAssembly !== "object") return (x, y) => Math.pow(x, y);\n')],
                        lambda o: o.startswith("value 0.0013717421124828533")),

    # (c) the failure swallowed into NaN
    "c-nan": ([(LOADER, "    const thrower = function () { throw new PythscribeRefused(text); };",
                "    const thrower = function () { return NaN; };")],
              lambda o: o.startswith("value NaN")),
    # (d) the wrapper returns the exports OBJECT: the success path breaks (TypeError), see W-C15
    "d-object": ([(LOADER, '"crm-unavailable")["__crm_" + name];', '"crm-unavailable");')], None),
    # (g) r6's BARE thrower restored: `crm_pow` indexes it and gets undefined -> TypeError, not the refusal
    "g-bare": ([(LOADER, "    const o = Object.create(null);\n    for (const k of exportSet) o[k] = thrower;\n    return Object.freeze(o);",
                 "    return thrower;")],
               lambda o: o.startswith("1 TypeError")),
}


def test_nc_c26_b_the_loader_is_lazy_and_an_import_time_failure_mutant_is_red(tmp_path):
    """A program that LINKS `pow` but never calls it runs on a host without WebAssembly (nothing is compiled
    at import); the mutant that refuses at import time (an eager loader) fails that program. (Under the r6
    linking a CRM-free program never loads the loader at all, so the link-but-no-call program is the
    discriminating witness.)"""
    need("js-node")
    probe = 'import "pyths-runtime/crm/pow";\nconsole.log("linked, not called");\n'
    for name, mut, ok in [
        ("clean", None, True),
        ("eager", [(LOADER, 'const __loaded = new Map();',
                    'if (typeof WebAssembly !== "object") throw new PythscribeRefused("crm-unavailable: eager");\nconst __loaded = new Map();')], False),
    ]:
        d = tmp_path / name
        d.mkdir()
        L.install_runtime(d, mutate=mut)
        (d / "p.mjs").write_text(probe, encoding="utf-8")
        r = L.run_lane("js-nowasm", d, "p.mjs")
        assert (r.returncode == 0 and r.stdout.strip() == "linked, not called") is ok, (name, r.stdout, r.stderr)


@pytest.mark.parametrize("mutant", sorted(NC_C26))
def test_nc_c26_loader_mutants_are_red(tmp_path, mutant):
    need("js-node")
    mut, red = NC_C26[mutant]
    L.install_runtime(tmp_path, mutate=mut)
    if mutant == "d-object":
        out = run_refusal(tmp_path, "js-node")  # WITH WebAssembly: the first crm_pow call
        assert "TypeError" in out and "value" not in out, out
        return
    out = run_refusal(tmp_path, "js-nowasm")
    assert red(out), out
    assert not out.startswith("1 PythscribeRefused PythscribeRefused crm-unavailable: pow: "), out


def test_nc_c26_e_reload_reuses_the_cached_module_and_its_recompile_mutant_is_red(tmp_path):
    need("js-node")
    probe = ('import { __wasmLoadSync, __wasmReload, __wasmLoadCounts } from "pyths-runtime/crm/_load";\n'
             'import { readFileSync } from "node:fs";\n'
             'const t = readFileSync(new URL(import.meta.resolve("pyths-runtime/crm/exp")), "utf8");\n'
             'const B = /const B = "([^"]+)"/.exec(t)[1];\n'
             'const a = __wasmLoadSync("exp", B, ["__crm_exp"], "crm-unavailable");\n'
             'const b = __wasmReload("exp");\n'
             'console.log(a !== b, b.__crm_exp(1), __wasmLoadCounts().get("exp"));\n'
             '// a failure value is exports-shaped: EVERY name (a memory, a global) maps to the thrower\n'
             'const f = __wasmLoadSync("bad", "AGFzbQEAAAA=", ["memory", "__heap_base", "f"], "sre-unavailable");\n'
             'let first = null; try { f.f(); } catch (e) { first = e.name + " " + e.message; }\n'
             'console.log(Object.getPrototypeOf(f) === null, Object.isFrozen(f), typeof f.memory, f.memory === f.f, first);\n')
    for name, mut, want in [
        ("clean", None, "true 2.718281828459045 1"),
        ("recompile", [(LOADER, "        rec = { module: m, exports: __instantiate(m), reason, exportSet };",
                        "        rec = { module: m, exports: __instantiate(m), reason, exportSet, b64 };"),
                       (LOADER, "        c.exports = __instantiate(c.module);",
                        "        c.module = new WebAssembly.Module(__bytes(c.b64));\n        __compiles.set(name, __compiles.get(name) + 1);\n        c.exports = __instantiate(c.module);")],
         "true 2.718281828459045 2"),
    ]:
        d = tmp_path / name
        d.mkdir()
        L.install_runtime(d, mutate=mut)
        (d / "p.mjs").write_text(probe, encoding="utf-8")
        r = L.run_lane("js-node", d, "p.mjs")
        lines = r.stdout.splitlines()
        assert lines and lines[0] == want, (name, r.stdout, r.stderr)
        assert lines[1] == "true true function true PythscribeRefused sre-unavailable: bad: the module exports [], expected exactly [__heap_base, f, memory]", lines


# ------------------------------------------------------------------------------------- W-C21 / NC-C28
def log2arg_rows() -> list[tuple[str, str]]:
    rows = []
    for line in LOG2ARG.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s+math\.log\((.*)\)\s+-> (.*)$", line)
        if m:
            rows.append((f"math.log({m.group(1)})", m.group(2).strip()))
    assert len(rows) == 42, len(rows)
    return rows


def log_expected(d: Path) -> dict[str, str]:
    rows = log2arg_rows()
    cp = L.cpython(d, L.outcome_program([e for e, _ in rows]))
    assert cp.returncode == 0, cp.stderr
    got = L.lines_by_tag(cp.stdout)
    # the live oracle reproduces the committed Part A (class or value)
    for i, (e, committed) in enumerate(rows):
        live = got[str(i)]
        ok = live.split()[1] == committed.split(":")[0] if live.startswith("E") else float(live[2:]) == float(committed) or live[2:] == committed
        assert ok, (e, live, committed)
    return got


NC_C28 = {
    "a-no-zero-divisor": ('    if (nb === 0) throw new ZeroDivisionError("division by zero");\n', ""),
    "b-check-first": ('    const nx = __logArg(x);\n    if (base === undefined) return __pyF(nx);\n',
                      '    if (base !== undefined && __n(base) === 1) throw new ZeroDivisionError("division by zero");\n    const nx = __logArg(x);\n    if (base === undefined) return __pyF(nx);\n'),
    "d-base-shortcut": ('    const nb = __logArg(base);\n',
                        '    if (__n(base) === 10) return __pyF(__crm("log10")(__n(x)));\n    if (__n(base) === 2) return __pyF(__crm("log2")(__n(x)));\n    const nb = __logArg(base);\n'),
    "e-x-one-shortcut": ('    const nx = __logArg(x);\n', '    if (x === 1 || +x === 1) return __pyF(0);\n    const nx = __logArg(x);\n'),
}
NC_C28_RED = {
    "a-no-zero-divisor": "math.log(1.0, 1.0)", "b-check-first": "math.log(-1.0, 1.0)",
    "d-base-shortcut": "math.log(1000.0, 10.0)", "e-x-one-shortcut": "math.log(1.0, 0.5)",
}


@pytest.mark.parametrize("lane", JS_LANES)
def test_w_c21_two_argument_log_matches_cpython_on_every_row(lane, tmp_path):
    need_pyths()
    need(lane)
    rows = log2arg_rows()
    want = log_expected(tmp_path)
    L.install_runtime(tmp_path)
    L.compile_js(tmp_path, "main", L.outcome_program([e for e, _ in rows]))
    r = L.run_lane(lane, tmp_path)
    assert r.returncode == 0, r.stderr
    got = L.lines_by_tag(r.stdout)
    assert {k: v for k, v in got.items() if v != want[k]} == {}


@pytest.mark.parametrize("mutant", sorted(NC_C28))
def test_nc_c28_log_base_mutants_are_red(mutant, tmp_path):
    need_pyths()
    need("js-node")
    rows = log2arg_rows()
    want = log_expected(tmp_path)
    old, new = NC_C28[mutant]
    L.install_runtime(tmp_path, mutate=[("src/stdlib/math.js", old, new)])
    L.compile_js(tmp_path, "main", L.outcome_program([e for e, _ in rows]))
    r = L.run_lane("js-node", tmp_path)
    got = L.lines_by_tag(r.stdout)
    red = [rows[int(k)][0] for k, v in want.items() if got.get(k) != v]
    assert NC_C28_RED[mutant] in red, (mutant, red)


# ------------------------------------------------------------------------------------- NC-C22 lint
def lint_tree(tmp: Path) -> Path:
    root = tmp / "repo"
    shutil.copytree(REPO / "runtime" / "src", root / "runtime" / "src", ignore=shutil.ignore_patterns("*.map"))
    shutil.copy2(REPO / "runtime" / "crm_lint_allowlist.json", root / "runtime" / "crm_lint_allowlist.json")
    (root / "crates" / "pyths_codegen_js" / "src").mkdir(parents=True)
    shutil.copy2(REPO / "crates/pyths_codegen_js/src/emit.rs", root / "crates/pyths_codegen_js/src/emit.rs")
    return root


def lint(root: Path, *emitted: Path) -> subprocess.CompletedProcess:
    args = ["node", str(REPO / "scripts" / "crm_js_lint.mjs"), "--root", str(root)]
    if emitted:
        args += ["--emitted", *map(str, emitted)]
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8")


NC_C22 = {
    "a-math-exp": ("runtime/src/stdlib/math.js", '    const r = __crm("exp")(v);', "    const r = Math.exp(v);", "math.js"),
    "b-hand-pypow": ("crates/pyths_codegen_js/src/emit.rs", "// #534 C6 (J12): pyPow is NOT hand-written here",
                     "function pyPow(a, b, fctx) { return Number(a) ** Number(b); }\n//", "emit.rs"),
    "c-extra-allowlisted": ("runtime/src/utils/tenacity.js", "d = delay * Math.pow(multiplier, attempt - 1);",
                            "d = delay * Math.pow(multiplier, attempt - 1) * Math.pow(1, 1);", "occurs 2 time(s)"),
    "d-vanished-allowlisted": ("runtime/src/utils/tenacity.js", "d = delay * Math.pow(multiplier, attempt - 1);",
                               "d = delay * multiplier;", "stale"),
    "e-loader-math": ("runtime/src/crm/_load.js", "    let rec;\n", "    let rec;\n    if (typeof WebAssembly !== \"object\") return Math[name];\n", "_load.js"),
    # review r1 S1: random.js's libm calls are no longer allowlisted -- a host call there is RED
    "f-random-host-log": ("runtime/src/stdlib/random.js", 'function __crLog(x) { return __crm("log")(x); }',
                          "function __crLog(x) { return Math.log(x); }", "random.js"),
    # review r2 S1: a `${...}` template body is executable code -- host math or a Number `**` inside it is RED
    "g-template-math-log": ("runtime/src/stdlib/random.js", 'function __crLog(x) { return __crm("log")(x); }',
                            "function __crLog(x) { return +`${Math.log(x)}`; }", "random.js"),
    "h-template-pow": ("runtime/src/stdlib/math.js", '    const r = __crm("exp")(v);',
                       "    const r = +`${Math.E ** v}`;", "math.js"),
    "i-nested-template-math": ("runtime/src/stdlib/random.js", 'function __crLog(x) { return __crm("log")(x); }',
                               "function __crLog(x) { return +`${`${Math.log(x)}`}`; }", "random.js"),
    # review r3 S1: a brace inside a COMMENT within the `${...}` body must not close the body (the pre-fix scanner
    # ended the body at `// }` and skipped the host call as template text)
    "j-template-line-comment-brace": ("runtime/src/stdlib/random.js", 'function __crLog(x) { return __crm("log")(x); }',
                                      "function __crLog(x) { return +`${ // }\n Math.log(x) }`; }", "random.js"),
    "k-template-block-comment-brace": ("runtime/src/stdlib/math.js", '    const r = __crm("exp")(v);',
                                       "    const r = +`${ /* } */ Math.E ** v }`;", "math.js"),
}


def test_nc_c22_lint_is_green_on_the_tree_and_on_emitted_programs(rows_dir):
    r = lint(REPO, rows_dir / "main.js")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "crm-js-host-math GREEN" in r.stdout


@pytest.mark.parametrize("mutant", sorted(NC_C22))
def test_nc_c22_lint_mutants_are_red(mutant, tmp_path):
    root = lint_tree(tmp_path)
    assert lint(root).returncode == 0
    rel, old, new, names = NC_C22[mutant]
    p = root / rel
    t = p.read_text(encoding="utf-8")
    assert old in t, (mutant, old)
    p.write_text(t.replace(old, new, 1), encoding="utf-8", newline="\n")
    r = lint(root)
    assert r.returncode == 1 and names in r.stdout, (mutant, r.stdout)


# ------------------------------------------------------------------------------------- NC-C24 (c)/(e)/(f)
Z = {
    "Z0": ("import math\nprint(2 * 3, math.floor(2.5), math.sqrt(2.0), 7 // 2, 2 ** 10)\n", []),
    "Z1": ("x = 3.0\ny = -6.0\nprint(x ** y)\n", ["pow"]),
    "Z2": ("import math\nprint(math.exp(1.0))\n", ["exp"]),
    "Z3": ("import math\nprint(math.exp(1.0) + math.log(2.0) + math.log2(2.0) + math.log10(2.0) + math.sin(1.0) + math.cos(1.0)"
           " + math.tan(1.0) + math.asin(0.5) + math.acos(0.5) + math.atan(1.0) + math.atan2(1.0, 2.0) + math.pow(2.0, 0.5))\n",
           cr_ref_routines()),
}


def links_of(js: str) -> list[str]:
    return re.findall(r'^import "pyths-runtime/crm/([a-z0-9]+)";$', js, re.M)


@pytest.mark.parametrize("lane", JS_LANES)
def test_nc_c24_c_z0_runs_identically_with_the_crm_dir_deleted(lane, tmp_path):
    need_pyths()
    need(lane)
    outs = []
    for ablate in (False, True):
        d = tmp_path / ("ablated" if ablate else "clean")
        d.mkdir()
        L.install_runtime(d, ablate=ablate)
        js = L.compile_js(d, "main", Z["Z0"][0]).read_text(encoding="utf-8")
        assert "crm" not in js, js
        r = L.run_lane(lane, d)
        outs.append((r.returncode, r.stdout, r.stderr))
    assert outs[0] == outs[1] and outs[0][0] == 0, outs
    # anti-vacuity: the ablation is effective -- Z2 fails to resolve its routine module
    d = tmp_path / "z2-ablated"
    d.mkdir()
    L.install_runtime(d, ablate=True)
    L.compile_js(d, "main", Z["Z2"][0])
    r = L.run_lane(lane, d)
    assert r.returncode != 0 and "crm" in (r.stderr + r.stdout), r.stderr


def test_nc_c24_c_z0_under_pyths_run_carries_no_crm_import(tmp_path):
    """`pyths run` (P-R): the CRM-free inline program imports nothing of `crm/` and no link table."""
    need_pyths()
    (tmp_path / "z0.ps").write_text(Z["Z0"][0], encoding="utf-8")
    r = L.pyths("run", tmp_path / "z0.ps")
    assert r.returncode == 0 and r.stdout.strip() == "6 2 1.4142135623730951 3 1024", r.stdout + r.stderr


@pytest.mark.parametrize("prog", sorted(Z))
def test_nc_c24_e_link_exactness(prog, tmp_path):
    need_pyths()
    src, want = Z[prog]
    js = L.compile_js(tmp_path, "main", src).read_text(encoding="utf-8")
    assert links_of(js) == want, (prog, links_of(js))


def test_nc_c24_f_a_collector_miss_is_loud_never_a_host_value(tmp_path):
    """The emitted link import removed (what a collector miss produces): `crm-unlinked: exp`, never a value."""
    need_pyths()
    need("js-node")
    L.install_runtime(tmp_path)
    js = L.compile_js(tmp_path, "main", "import math\nprint(math.exp(1.0))\n")
    t = js.read_text(encoding="utf-8")
    assert 'import "pyths-runtime/crm/exp";\n' in t
    js.write_text(t.replace('import "pyths-runtime/crm/exp";\n', ""), encoding="utf-8")
    r = L.run_lane("js-node", tmp_path)
    assert r.returncode != 0 and "crm-unlinked: exp" in r.stderr and "2.718281828459045" not in r.stdout, r.stdout + r.stderr


# ------------------------------------------------------------------------------------- review r2 B1/B2
# Every import form that can reach a routine: (program, the CPython twin or None when identical, the exact link
# set or "refused:<text>"). The link set is the Rust table's (`crm_deps.rs::IMPORT_FORMS`); here each program runs
# END TO END on js-node (and `pyths run`) and must print what CPython 3.14.7 prints -- a `crm-unlinked` for a
# program the compiler accepted is the failure. ALL = the 12 routines, RANDOM = random.js's set.
ALL = cr_ref_routines()
RANDOM = ["exp", "log", "log2", "sin", "cos", "acos", "pow"]
IMPORT_FORMS = {
    "import_math": ("import math\nprint(math.sin(1.0))\n", None, ["sin"]),
    "import_as": ("import math as m\nprint(m.sin(1.0))\n", None, ["sin"]),
    "from_import": ("from math import exp\nprint(exp(1.0))\n", None, ["exp"]),
    "from_import_as": ("from math import exp as e\nprint(e(1.0))\n", None, ["exp"]),
    "func_local": ("def f():\n    import math\n    return math.exp(1.0)\nprint(f())\n", None, ["exp"]),
    "class_local": ("class C:\n    import math\n    v = math.exp(1.0)\nprint(C.v)\n", None, "refused:directly in a class body (class `C`)"),  # (sweep18b A22: relprep0210a dropped the #592 tag)
    "same_alias_two_scopes": ("def a():\n    from math import exp as f\n    return f(1.0)\n\ndef b():\n    from math import log as f\n"
                              "    return f(2.0)\n\nprint(a())\nprint(b())\n", None, ["exp", "log"]),
    "alias_rebound": ("import math as m\nprint(m.exp(1.0))\nm = 3\nprint(m)\n", None, ALL),
    "conditional": ("if len('ab') == 2:\n    import math\ntry:\n    from math import log2 as L\nexcept ImportError:\n    L = None\n"
                    "print(math.exp(1.0), L(8.0))\n", None, ["exp", "log2"]),
    # the documented API example (codex r2 B2). radians(45) is the same double on both sides; CPython's ucrt
    # libm returns sin(...) = ...476, 1 ulp off the correctly rounded ...475 (`cr_ref`) -- the CR reference is
    # the oracle for this row (W-C15 discipline), plain CPython is not
    "from_pyths_import_math": ("from pyths import math\nangle = math.radians(45)\nprint(math.sin(angle))\n",
                               "import math\nangle = math.radians(45)\nprint(math.sin(angle))\n", ["sin"],
                               ("sin", 0.7853981633974483)),
    "from_pyths_math": ("from pyths.math import exp\nprint(exp(1.0))\n", "from math import exp\nprint(exp(1.0))\n", ["exp"]),
    "import_pyths_math_as": ("import pyths.math as m\nprint(m.exp(1.0))\n", "import math as m\nprint(m.exp(1.0))\n", ["exp"]),
    "import_pyths_math_noalias": ("import pyths.math\nprint(pyths.math.sin(1.0))\n", "import math\nprint(math.sin(1.0))\n", ["sin"]),
    "pyths_math_escapes": ("from pyths import math\nm = math\nprint(m.tan(1.0))\n", "import math\nm = math\nprint(m.tan(1.0))\n", ALL),
    "from_pyths_math_star": ("from pyths.math import *\nprint(cos(1.0))\n", "from math import *\nprint(cos(1.0))\n", ALL),
    "pyths_random_as": ("import pyths.random as r\nprint(r.Random(7).expovariate(2.0))\n",
                        "import random as r\nprint(r.Random(7).expovariate(2.0))\n", RANDOM),
    "from_pyths_import_random": ("from pyths import random\nprint(random.Random(7).expovariate(2.0))\n",
                                 "import random\nprint(random.Random(7).expovariate(2.0))\n", RANDOM),
    "from_pyths_random": ("from pyths.random import Random\nprint(Random(7).expovariate(2.0))\n",
                          "from random import Random\nprint(Random(7).expovariate(2.0))\n", RANDOM),
    # the head graft reaches the module's FUNCTIONS; `pyths.random.Random(7)` (a CapWords call on an Attribute
    # receiver) is a pre-existing `new`-lowering gap on main too, backlog `[534-c6 r2]`, not a link miss
    "pyths_random_noalias": ("import pyths.random\npyths.random.seed(7)\nprint(pyths.random.expovariate(2.0))\n",
                             "import random\nrandom.seed(7)\nprint(random.expovariate(2.0))\n", RANDOM),
    "from_pyths_operator": ("from pyths.operator import pow as p\nprint(p(2.0, 0.5))\n",
                            "from operator import pow as p\nprint(p(2.0, 0.5))\n", ["pow"]),
    "pow_ops": ("x = 2.0\nprint(x ** 0.5, pow(x, 0.5), 3 ** -6)\ny = 1.5\ny **= 2.5\nprint(y)\n", None, ["pow"]),
    "math_pow": ("import math\nprint(math.pow(2.0, 0.5))\n", None, ["pow"]),
    "operator_pow": ("import operator\nfrom operator import pow as p\nprint(operator.pow(2.0, 0.5), p(2.0, 0.5))\n", None, ["pow"]),
    # review r3 (codex B1): a power dunder spelled as a STRING LITERAL is the attribute form (`crm-unlinked: pow` before)
    "getattr_pow_dunder_float": ("print(getattr(float, '__pow__')(2.0, 0.5))\n", None, ["pow"]),
    "getattr_pow_dunder_int": ("print(getattr(int, '__pow__')(2, -1))\n", None, ["pow"]),
    "getattr_rpow_dunder": ("print(getattr(float, '__rpow__')(2.0, 9.0))\n", None, ["pow"]),
    "getattr_no_cr": ("print(getattr(float, 'is_integer')(2.0), getattr(str, 'upper')('ab'))\n", None, []),
    "module_through_var": ("import math\nm = math\nprint(m.sin(1.0))\n", None, ALL),
    "function_value": ("import math\nf = math.exp\ng = f\nprint(g(1.0))\n", None, ["exp"]),
    "getattr": ("import math\nprint(getattr(math, 'sin')(1.0))\n", None, ALL),
    "star": ("from math import *\nprint(sin(1.0))\n", None, ALL),
    "from_random": ("from random import gauss, seed\nseed(7)\nprint(gauss(0.0, 1.0))\n", None, RANDOM),
    "user_shadow": ("class math:\n    @staticmethod\n    def sin(x):\n        return 42\nprint(math.sin(1.0))\n", None, []),
    "no_cr": ("import math\nprint(2 * 3, math.floor(2.5), math.sqrt(2.0), 7 // 2, 2 ** 10)\n", None, []),
}


@pytest.mark.parametrize("form", sorted(IMPORT_FORMS))
def test_r2_every_import_form_links_and_matches_cpython(form, tmp_path):
    need_pyths()
    need("js-node")
    src, twin, want, *cr = IMPORT_FORMS[form]
    if isinstance(want, str):
        # a NAMED refusal (class-body `import`, #592): the compiler refuses, nothing runs
        (tmp_path / "main.ps").write_text(src, encoding="utf-8", newline="\n")
        r = L.pyths("compile", tmp_path / "main.ps", "--target", "js", "--stdout")
        assert r.returncode != 0 and want.split(":", 1)[1] in r.stderr, (form, r.stderr)
        return
    L.install_runtime(tmp_path)
    js = L.compile_js(tmp_path, "main", src).read_text(encoding="utf-8")
    assert links_of(js) == [r for r in cr_ref_routines() if r in want], (form, links_of(js))
    oracle = L.cpython(tmp_path, twin or src)
    assert oracle.returncode == 0, oracle.stderr
    expect = oracle.stdout.strip()
    if cr:
        # the row's value is a correctly rounded routine call whose host-libm CPython value is 1 ulp off
        f, arg = cr[0]
        expect = repr(cr_ref.bits_to_float(cr_ref.cr(f, [f2b(arg)])))
        # (sweep18b A22: the stale-override guard is for the release host's UCRT libm, which is 1 ulp off here;
        # glibc's sin is correctly rounded at this argument, so off Windows the override equals the oracle)
        if sys.platform == "win32":
            assert expect != oracle.stdout.strip(), (form, "the host libm is CR here: drop the cr_ref override")
    node = L.run_lane("js-node", tmp_path)
    assert node.returncode == 0 and "crm-unlinked" not in node.stderr, (form, node.stderr)
    assert node.stdout.strip() == expect, (form, node.stdout, expect)
    rundir = tmp_path / "run"
    rundir.mkdir()
    run = L.run_ps(rundir, src)
    assert run.returncode == 0 and run.stdout.strip() == expect, (form, run.stdout, run.stderr)


def test_r3_computed_power_dunder_name_is_loud(tmp_path):
    """Review r3 (codex B1): a COMPUTED dunder name (`'__' + 'pow__'`) links nothing (+0 bytes, like any CR-free
    `getattr` program) and is the deliberate loud last resort at the call: `crm-unlinked: pow`, never a host value
    (CPython prints 1.4142135623730951). Documented in docs/known-limitations.md D11."""
    need_pyths()
    need("js-node")
    L.install_runtime(tmp_path)
    src = "print(getattr(float, '__' + 'pow__')(2.0, 0.5))\n"
    js = L.compile_js(tmp_path, "main", src).read_text(encoding="utf-8")
    assert links_of(js) == [] and "crm" not in js, js
    r = L.run_lane("js-node", tmp_path)
    assert r.returncode != 0 and "PythscribeRefused: crm-unlinked: pow" in r.stderr, r.stdout + r.stderr
    assert "1.4142135623730951" not in r.stdout and "ReferenceError" not in r.stderr, r.stdout + r.stderr
    # the paired literal form of the SAME call is linked and prints CPython's value (the r3 fix)
    d = tmp_path / "literal"
    d.mkdir()
    L.install_runtime(d)
    js = L.compile_js(d, "main", "print(getattr(float, '__pow__')(2.0, 0.5))\n").read_text(encoding="utf-8")
    assert links_of(js) == ["pow"], js
    ok = L.run_lane("js-node", d)
    assert ok.returncode == 0 and ok.stdout.strip() == "1.4142135623730951", ok.stdout + ok.stderr


# ------------------------------------------------------------------------------------- W-C22 / NC-C30
# The codex r7 cycle (requirements §4.10 2b): `a` defines `f` (math.exp), THEN imports `b`; `b` calls `a.f` in its
# body while `a` is still pending. (`from .b import g` stands in for `from . import b`, which `pyths compile` lowers
# to a directory import; the evaluation order -- a's routine import, then b, then a's body -- is the same.)
A_PS = "import math\ndef f():\n    return math.exp(1.0)\nfrom .b import g\n"
B_PS = "from .a import f\ndef g():\n    return 0\nprint(f())\n"


def build_cycle(d: Path, mutant: str | None = None):
    pkg = d / "pkg"
    pkg.mkdir(parents=True)
    L.install_runtime(d)
    (pkg / "__init__.ps").write_text("", encoding="utf-8")
    for name, src in [("a", A_PS), ("b", B_PS)]:
        (pkg / f"{name}.ps").write_text(src, encoding="utf-8")
        r = L.pyths("compile", pkg / f"{name}.ps", "--target", "js", "--no-dts", "--force", "-o", pkg / f"{name}.js")
        assert r.returncode == 0, r.stderr
    # `pyths compile` emits extension-less relative specifiers (bundler style); a plain ESM host needs `.js`
    for name in ("a", "b"):
        p = pkg / f"{name}.js"
        p.write_text(re.sub(r'from "\./([ab])";', r'from "./\1.js";', p.read_text(encoding="utf-8")), encoding="utf-8")
    a = (pkg / "a.js").read_text(encoding="utf-8")
    first_import = next(l for l in a.splitlines() if l.startswith("import "))
    assert first_import == 'import "pyths-runtime/crm/exp";', a
    assert "__crmLink" not in a
    if mutant == "late-import":
        lines = a.splitlines()
        lines.remove('import "pyths-runtime/crm/exp";')
        i = next(k for k, l in enumerate(lines) if "./b.js" in l)
        lines.insert(i + 1, 'import "pyths-runtime/crm/exp";')
        (pkg / "a.js").write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif mutant == "body-registration":
        # the r7/r8 design: side-effect-free routine modules, the emitted module registers in its BODY
        crm = d / "node_modules/pyths-runtime/src/crm/exp.js"
        t = crm.read_text(encoding="utf-8")
        crm.write_text(t.replace('__crmLink("exp", crm_exp);', ""), encoding="utf-8")
        a = a.replace('import "pyths-runtime/crm/exp";',
                      'import { crm_exp as __crm_exp } from "pyths-runtime/crm/exp";\nimport { __crmLink } from "pyths-runtime/crm_link";')
        a += '__crmLink("exp", __crm_exp);\n'
        (pkg / "a.js").write_text(a, encoding="utf-8")
    return pkg


@pytest.mark.parametrize("lane", JS_LANES)
@pytest.mark.parametrize("entry", ["a", "b"])
def test_w_c22_the_import_cycle_prints_e_on_both_entries(lane, entry, tmp_path):
    need_pyths()
    need(lane)
    pkg = build_cycle(tmp_path)
    r = L.run_lane(lane, pkg, f"{entry}.js")
    assert r.returncode == 0 and r.stdout.strip() == "2.718281828459045", r.stdout + r.stderr


@pytest.mark.parametrize("mutant", ["body-registration", "late-import"])
def test_nc_c30_link_order_mutants_are_red_on_entry_a(mutant, tmp_path):
    need_pyths()
    need("js-node")
    pkg = build_cycle(tmp_path, mutant)
    r = L.run_lane("js-node", pkg, "a.js")
    assert r.returncode != 0 and "crm-unlinked: exp" in r.stderr, r.stdout + r.stderr
    rb = L.run_lane("js-node", pkg, "b.js")  # the sanity row: `a` finishes before `b`'s body
    assert rb.stdout.strip() == "2.718281828459045", rb.stdout + rb.stderr


# ------------------------------------------------------------------------------------- P-C6 / P-C7
def gen_rows(f: str, n: int, seed: int) -> list[tuple[float, ...]]:
    rng = random.Random(seed)

    def rnd():
        k = rng.random()
        if k < 0.25:
            return struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))[0]
        if k < 0.5:
            return rng.uniform(-10, 10)
        if k < 0.6:
            return rng.choice([0.0, -0.0, 1.0, -1.0, 2.0, 0.5, float("inf"), float("-inf"), 1e-310, -1e-310, 709.78, -745.1])
        return rng.uniform(-1, 1) * 10.0 ** rng.randint(-30, 30)

    out = []
    while len(out) < n:
        a = (rnd(), rnd()) if f in ("pow", "atan2") else (rnd(),)
        if any(x != x for x in a):
            continue
        out.append(a)
    return out


PC6_JS = """import { readFileSync } from "node:fs";
const rows = JSON.parse(readFileSync("rows.json", "utf8"));
const dv = new DataView(new ArrayBuffer(8));
const hex = (x) => { dv.setFloat64(0, x, true); return dv.getBigUint64(0, true).toString(16); };
const num = (h) => { dv.setBigUint64(0, BigInt("0x" + h), true); return dv.getFloat64(0, true); };
for (const r of rows) r[1] = r[1].map(num);
const out = {};
for (const [f, args] of rows) {
  const m = await import("pyths-runtime/crm/" + f);
  (out[f] ??= []).push(hex(m["crm_" + f](...args)));
}
const ops = await import("pyths-runtime");
await import("pyths-runtime/crm/pow");
out.__crmPow = rows.filter(([f]) => f === "pow").map(([, [x, y]]) => { try { return hex(ops.__crmPow(x, y, "op")); } catch (e) { return e.name; } });
console.log(JSON.stringify(out));
"""


def pc6_run(d: Path, rows) -> dict:
    (d / "rows.json").write_text(json.dumps([[f, [format(f2b(x), "x") for x in a]] for f, a in rows]), encoding="utf-8")
    (d / "pc6.mjs").write_text(PC6_JS, encoding="utf-8")
    r = L.run_lane("js-node", d, "pc6.mjs")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_p_c6_generated_rows_equal_cr_ref_and_the_planted_fast_path_is_red(tmp_path):
    need("js-node")
    rows = [(f, a) for f in cr_ref_routines() for a in gen_rows(f, 120, seed=534_06)]
    rows += [("pow", (x, 3.0)) for x in (1.1, 1.0000001, 7.3, -2.9, 0.3, 1e-100, 12345.678)]
    want = {}
    for f, a in rows:
        want.setdefault(f, []).append(format(cr_ref.cr(f, [f2b(x) for x in a]), "x"))
    clean = tmp_path / "clean"
    clean.mkdir()
    L.install_runtime(clean)
    got = pc6_run(clean, rows)
    for f in cr_ref_routines():
        bad = [(rows_f, w, g) for rows_f, w, g in zip([a for ff, a in rows if ff == f], want[f], got[f]) if w != g]
        assert not bad, (f, bad[:3])
    # the planted inexact fast path in the D5p guard source: `y == 3.0` -> x*x*x double-rounds
    mut = tmp_path / "mutant"
    mut.mkdir()
    L.install_runtime(mut, mutate=[("src/operators.js",
                                    "export function __crmPow(a, b, kind) {\n",
                                    "export function __crmPow(a, b, kind) {\n    if (__reqNum(b) === 3) { const t = __reqNum(a); return t * t * t; }\n")])
    got_m = pc6_run(mut, rows)
    pow_rows = [a for f, a in rows if f == "pow"]
    shrunk = [(a, w, g) for a, w, g in zip(pow_rows, want["pow"], got_m["__crmPow"]) if g != w and a[1] == 3.0]
    assert shrunk, "the planted x*x*x fast path must give a non-CR row"
    clean_ops = [(a, w, g) for a, w, g in zip(pow_rows, want["pow"], got["__crmPow"]) if g != w and g not in ("ZeroDivisionError", "OverflowError", "PythscribeRefused")]
    assert not clean_ops, clean_ops[:3]


def test_p_c7_guard_parity_against_the_reference(tmp_path):
    """Generated edge-weighted inputs through the Python-level path: the JS outcome (bits, or the exception
    class) equals the reference program (CPython's guards and special values, each CRM value bound to
    cr_ref)."""
    need_pyths()
    need("js-node")
    edge = [0.0, -0.0, 1.0, -1.0, 2.0, -2.0, 0.5, 3.0, -3.0, 1e308, -1e308, 5e-324, float("inf"), float("-inf"),
            float("nan"), 1.0000000000000002, 0.9999999999999999, 709.78, 710.0, -745.2, 1e-300]
    rng = random.Random(534_07)
    pairs = [(rng.choice(edge), rng.choice(edge + [2.5, -2.5, 1e10, -0.5])) for _ in range(160)]
    exprs, refs = [], []
    for x, y in pairs:
        exprs.append(f"float({x!r}) ** float({y!r})")
        refs.append(("pow", x, y))
        exprs.append(f"math.pow(float({x!r}), float({y!r}))")
        refs.append(("pow", x, y))
    for x in edge:
        for f in ("exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan"):
            exprs.append(f"math.{f}(float({x!r}))")
            refs.append((f, x))
    exprs = [e.replace("float(inf)", "float('inf')").replace("float(-inf)", "float('-inf')").replace("float(nan)", "float('nan')") for e in exprs]
    cp = L.cpython(tmp_path, L.outcome_program(exprs))
    assert cp.returncode == 0, cp.stderr
    py = L.lines_by_tag(cp.stdout)
    want = {}
    for i, (e, ref) in enumerate(zip(exprs, refs)):
        o = py[str(i)]
        if o.startswith("E"):
            want[str(i)] = o
        elif o == "V nan":
            want[str(i)] = o
        elif o.startswith("V (") or "j)" in o:
            want[str(i)] = "E PythscribeRefused"  # a complex result: channel R
        else:
            want[str(i)] = cr_repr(ref[0], *ref[1:])
    L.install_runtime(tmp_path)
    L.compile_js(tmp_path, "main", L.outcome_program(exprs))
    r = L.run_lane("js-node", tmp_path)
    assert r.returncode == 0, r.stderr
    got = L.lines_by_tag(r.stdout)
    bad = [(exprs[int(k)], v, got.get(k)) for k, v in want.items() if got.get(k) != v]
    assert not bad, bad[:10]


# ------------------------------------------------------------------------------------- NC-C23 crm-js-fresh
def fresh_check(d: Path) -> subprocess.CompletedProcess:
    return L.pyths("crm-runtime", "--out", d, "--check")


def _wasm_with_an_import() -> bytes:
    # magic, version; type section: 1 type () -> (); import section: env.f (func 0)
    return (b"\0asm\x01\0\0\0" + b"\x01\x04\x01\x60\x00\x00"
            + b"\x02\x09\x01\x03env\x01f\x00\x00")


@pytest.mark.parametrize("mutant", ["clean", "a-flip", "b-stale-digest", "c-import"])
def test_nc_c23_crm_js_fresh(mutant, tmp_path):
    need_pyths()
    import base64
    import hashlib
    d = tmp_path / "crm"
    shutil.copytree(REPO / "runtime" / "src" / "crm", d)
    p = d / "exp.js"
    t = p.read_text(encoding="utf-8")
    if mutant == "a-flip":
        i = t.index('const B = "') + len('const B = "') + 200
        t = t[:i] + ("A" if t[i] != "A" else "B") + t[i + 1:]
    elif mutant == "b-stale-digest":
        t = re.sub(r"crm-blob [0-9a-f]{64}", "crm-blob " + "0" * 64, t, count=1)
    elif mutant == "c-import":
        mod = _wasm_with_an_import()
        b64 = base64.b64encode(mod).decode()
        t = re.sub(r'const B = "[^"]+";', f'const B = "{b64}";', t, count=1)
        t = re.sub(r"module sha256 [0-9a-f]{64}", "module sha256 " + hashlib.sha256(mod).hexdigest(), t, count=1)
    p.write_text(t, encoding="utf-8", newline="\n")
    r = fresh_check(d)
    if mutant == "clean":
        assert r.returncode == 0 and "12 routine modules fresh" in r.stdout, r.stdout + r.stderr
        return
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "crm-js-fresh RED" in out and "exp:" in out, out
    if mutant == "a-flip":
        assert "differs from the generated text" in out and ("sha256" in out or "verify_final RED" in out), out
    if mutant == "c-import":
        assert "imports" in out, out

@pytest.mark.parametrize("mutant", ["a-eager-edge", "c-loader-only-edge", "d-inline-payload"])
def test_nc_c24_a_edge_and_marker_lint_mutants_are_red(mutant, tmp_path):
    root = lint_tree(tmp_path)
    assert lint(root).returncode == 0
    p = root / "runtime/src/operators.js"
    t = p.read_text(encoding="utf-8")
    anchor = 'import { __crmLinked } from "./crm_link.js";\n'
    assert anchor in t
    add = {
        "a-eager-edge": 'import "./crm/pow.js";\n',
        "c-loader-only-edge": 'import { __wasmLoadSync } from "./crm/_load.js";\n',
        "d-inline-payload": (REPO / "runtime/src/crm/pow.js").read_text(encoding="utf-8").split("\n")[4] + "\n",
    }[mutant]
    p.write_text(t.replace(anchor, anchor + add, 1), encoding="utf-8", newline="\n")
    r = lint(root)
    want = "carries CR-payload text" if mutant == "d-inline-payload" else "imports ./crm/"
    assert r.returncode == 1 and "runtime/src/operators.js" in r.stdout and want in r.stdout, r.stdout

# ------------------------------------------------------------------------------------- review r1 B1: `pyths bundle`
# A float `**` program bundled and ran before C6; the C6 bundle died with `ReferenceError: __crmLinked is not defined`
# (the bundler dropped the link prologue and the never-inline imports). The bundle now inlines `refused.js`,
# `crm_link.js`, `crm/_load.js` and each linked `crm/<f>.js` once, before every unit. `pyths bundle` does not inline
# stdlib modules (pre-existing: `import math` does not bundle on main either), so the bundle lane runs the rows that
# need none.
BUNDLE_ROWS = [(r, ref) for r, ref in ROWS
               if not any(s in r for s in ("math.", "operator.", "mpow(", "exp_user("))]
BUNDLE_HEADER = "\n".join(l for l in HEADER.splitlines() if not l.startswith(("import ", "from "))) + "\n"


def bundle(d: Path, src: str, name: str = "main") -> str:
    (d / f"{name}.ps").write_text(src, encoding="utf-8", newline="\n")
    r = L.pyths("bundle", d / f"{name}.ps", "-o", d / f"{name}.mjs")
    assert r.returncode == 0, r.stdout + r.stderr
    return (d / f"{name}.mjs").read_text(encoding="utf-8")


def drop_runtime_section(text: str, pkg_path: str) -> str:
    banner = f"// --- pyths-runtime: {pkg_path} (inlined, #534 C6) ---"
    lines = text.split("\n")
    i = lines.index(banner)
    j = lines.index("})();", i)
    return "\n".join(lines[:i] + lines[j + 1:])


@pytest.mark.parametrize("lane", JS_LANES)
def test_b1_bundle_lane_rows_are_correctly_rounded(lane, tmp_path):
    need_pyths()
    need(lane)
    assert len(BUNDLE_ROWS) >= 20 and BUNDLE_ROWS[0][0] == "3 ** -6"
    prog = L.outcome_program([r for r, _ in BUNDLE_ROWS], BUNDLE_HEADER)
    cp = L.cpython(tmp_path, prog)
    assert cp.returncode == 0, cp.stderr
    got_cp = L.lines_by_tag(cp.stdout)
    want = {}
    for i, (_, ref) in enumerate(BUNDLE_ROWS):
        want[str(i)] = got_cp[str(i)] if ref is None else ref if isinstance(ref, str) else cr_repr(ref[1], *ref[2:])
    text = bundle(tmp_path, prog)
    assert text.count("const __crmTable = new Map();") == 1  # ONE link table per bundle
    r = L.run_lane(lane, tmp_path, "main.mjs")
    assert r.returncode == 0, r.stdout + r.stderr
    got = L.lines_by_tag(r.stdout)
    assert {k: (v, got.get(k)) for k, v in want.items() if got.get(k) != v} == {}
    assert got["0"] == "V 0.0013717421124828531"  # T13: the user's witness, CR (node's host: ...533)


def test_b1_bundle_controls_missing_routine_old_drop_and_jitless(tmp_path):
    need_pyths()
    need("js-node")
    text = bundle(tmp_path, "x = 2.0\ny = 0.5\nprint(x ** y)\nprint(3 ** -6)\n", "p")
    ok = L.run_lane("js-node", tmp_path, "p.mjs")
    assert ok.returncode == 0 and ok.stdout.split() == ["1.4142135623730951", "0.0013717421124828531"], ok.stdout + ok.stderr
    # (b) a routine module omitted: the loud channel-R refusal, never a ReferenceError, never a host value
    (tmp_path / "missing.mjs").write_text(drop_runtime_section(text, "src/crm/pow.js"), encoding="utf-8")
    r = L.run_lane("js-node", tmp_path, "missing.mjs")
    assert r.returncode != 0 and "PythscribeRefused: crm-unlinked: pow" in r.stderr and "ReferenceError" not in r.stderr, r.stderr
    assert "1.4142135623730951" not in r.stdout
    # (a) the pre-fix bundler (every C6 runtime import line dropped): the reviewer's B1 symptom
    old = text
    for p in ("src/refused.js", "src/crm_link.js", "src/crm/_load.js", "src/crm/pow.js"):
        old = drop_runtime_section(old, p)
    old = "\n".join(l for l in old.split("\n") if not re.match(r"^\s*const \{[^}]*\} = \$pyMod_pyths_runtime_\w+;$", l))
    (tmp_path / "old.mjs").write_text(old, encoding="utf-8")
    r = L.run_lane("js-node", tmp_path, "old.mjs")
    assert r.returncode != 0 and "ReferenceError: __crmLinked is not defined" in r.stderr, r.stderr
    # (c) no WebAssembly: the loud `crm-unavailable` at the call, the first (int) line still prints
    j = L.run_lane("js-nowasm", tmp_path, "p.mjs")
    assert j.returncode != 0 and "PythscribeRefused: crm-unavailable: pow" in j.stderr, j.stderr
    # a CRM-free program inlines nothing of C6
    q = bundle(tmp_path, "x = 7\nprint(x + 2, 2 * 3)\n", "q")
    assert "pyths-runtime:" not in q and "$pyMod_pyths_runtime_" not in q
    assert L.run_lane("js-node", tmp_path, "q.mjs").stdout.strip() == "9 6"


# ------------------------------------------------------------------------------------- review r1 S1: `random`
# random.js is CPython's MT19937 + random.py (not mulberry32: X3's premise was false); its libm calls now go
# through `__crm`. THE reference is CPython's own random.py on a correctly rounded libm (random_cr_ref.py); plain
# CPython 3.14.7 is bit-equal to it wherever the oracle's libm is correctly rounded (on this oracle the UCRT's
# sin / cos / acos / pow are not, on a few % of inputs: those rows are the U8 platform list, never pythscribe's).
RANDOM_DISTS = [
    ("expovariate", "r.expovariate(2.0)", "log"), ("gauss", "r.gauss(0.0, 1.0)", "log sin cos"),
    ("normalvariate", "r.normalvariate(1.0, 2.0)", "log"), ("lognormvariate", "r.lognormvariate(0.0, 0.5)", "log exp"),
    ("vonmisesvariate", "r.vonmisesvariate(1.0, 4.0)", "cos exp acos"),
    ("gammavariate_lt1", "r.gammavariate(0.5, 1.0)", "log exp pow"), ("gammavariate_eq1", "r.gammavariate(1.0, 2.0)", "log"),
    ("gammavariate_gt1", "r.gammavariate(3.0, 2.0)", "log exp"), ("betavariate", "r.betavariate(2.0, 5.0)", "log exp pow"),
    ("paretovariate", "r.paretovariate(2.5)", "pow"), ("weibullvariate", "r.weibullvariate(1.5, 2.0)", "log pow"),
    ("triangular", "r.triangular(0.0, 10.0, 3.0)", ""), ("binomial_btrs", "r.binomialvariate(100, 0.3)", "log lgamma"),
    ("binomial_geom", "r.binomialvariate(20, 0.2)", "log2"), ("sample", "r.sample(range(100000), 30)[-1]", "log"),
]
RANDOM_SEEDS = (1, 7, 42, 534, 2026)
RANDOM_PS = "import random\n" + "".join(
    f"for seed in {RANDOM_SEEDS!r}:\n    r = random.Random(seed)\n"
    f"    print({name!r}, seed, ' '.join(repr({call}) for _ in range(60)))\n" for name, call, _ in RANDOM_DISTS)


def random_lines(stdout: str) -> dict[tuple[str, str], list[str]]:
    out = {}
    for line in stdout.splitlines():
        p = line.split(" ", 2)
        if len(p) == 3:
            out[(p[0], p[1])] = p[2].split()
    return out


@pytest.fixture(scope="module")
def random_refs(tmp_path_factory):
    import mpmath
    d = tmp_path_factory.mktemp("randref")
    shutil.copytree(Path(mpmath.__file__).parent, d / "mp" / "mpmath", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (d / "r.py").write_text(RANDOM_PS, encoding="utf-8")
    cr = subprocess.run([*L.ORACLE, str(REPO / "tests/pythscribe/crm/random_cr_ref.py"), str(d / "mp"), str(d / "r.py")],
                        capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert cr.returncode == 0, cr.stderr
    cp = L.cpython(d, RANDOM_PS)
    assert cp.returncode == 0, cp.stderr
    ref, plain = random_lines(cr.stdout), random_lines(cp.stdout)
    assert len(ref) == len(plain) == len(RANDOM_DISTS) * len(RANDOM_SEEDS)
    # the reference is CPython's own random.py: it differs from plain CPython only on rows that reach a libm call
    for (name, _), v in ref.items():
        if plain[(name, _)] != v:
            assert dict((n, libm) for n, _c, libm in RANDOM_DISTS)[name], name
    return ref, plain


def random_run(lane: str, d: Path, mutate=None) -> dict:
    if lane == "js-run":
        r = L.run_ps(d, RANDOM_PS)
    else:
        L.install_runtime(d, mutate=mutate)
        L.compile_js(d, "main", RANDOM_PS)
        r = L.run_lane(lane, d)
    assert r.returncode == 0, r.stdout + r.stderr
    return random_lines(r.stdout)


@pytest.mark.parametrize("lane", ["js-run", *JS_LANES])
def test_s1_random_distributions_equal_cpython_on_a_correctly_rounded_libm(lane, random_refs, tmp_path):
    need_pyths()
    if lane != "js-run":
        need(lane)
    ref, plain = random_refs
    got = random_run(lane, tmp_path)
    assert {k for k in ref if got.get(k) != ref[k]} == set()
    # plain CPython 3.14.7, bit for bit, on every row its libm rounds correctly (incl. the reviewer's witness)
    same = [k for k in ref if plain[k] == ref[k]]
    assert len(same) >= len(ref) // 2 and all(got[k] == plain[k] for k in same)
    assert got[("expovariate", "7")][0] == plain[("expovariate", "7")][0] == "0.19565742211740214"


def test_s1_random_host_math_mutant_is_red(random_refs, tmp_path):
    """The pre-fix random.js (host `Math.*` for every libm call) is RED on the rows -- the SPOTs discriminate."""
    need_pyths()
    need("js-node")
    ref, _ = random_refs
    mut = [("src/stdlib/random.js", f'function __cr{f}(x) {{ return __crm("{f.lower()}")(x); }}',
            f"function __cr{f}(x) {{ return Math.{f.lower()}(x); }}") for f in ("Log", "Log2", "Sin", "Cos", "Acos")]
    mut.append(("src/stdlib/random.js", '    const r = __crm("exp")(x);\n', "    const r = Math.exp(x);\n"))
    got = random_run("js-node", tmp_path, mutate=mut)
    red = {k[0] for k in ref if got.get(k) != ref[k]}
    assert {"expovariate", "gauss", "lognormvariate"} <= red, red
    assert got[("expovariate", "7")][0] == "0.1956574221174021"  # the reviewer's 1-ULP host value


def test_s1_random_constants_are_the_correctly_rounded_values_and_cpythons():
    t = (REPO / "runtime/src/stdlib/random.js").read_text(encoding="utf-8")
    lit = {k: float(re.search(rf"^const {k} = ([0-9.e+-]+);", t, re.M).group(1)) for k in ("NV_MAGICCONST", "LOG4", "SG_MAGICCONST")}
    cr = lambda f, x: cr_ref.bits_to_float(cr_ref.cr(f, [f2b(x)]))
    assert lit["NV_MAGICCONST"] == 4 * cr("exp", -0.5) / 2.0 ** 0.5
    assert lit["LOG4"] == cr("log", 4.0)
    assert lit["SG_MAGICCONST"] == 1.0 + cr("log", 4.5)
    cp = subprocess.run([*L.ORACLE, "-c", "import random; print(repr(random.NV_MAGICCONST), repr(random.LOG4), repr(random.SG_MAGICCONST))"],
                        capture_output=True, text=True, timeout=60)
    assert cp.stdout.split() == [repr(lit["NV_MAGICCONST"]), repr(lit["LOG4"]), repr(lit["SG_MAGICCONST"])], cp.stdout


LOGNORM_PS = ("import random\nr = random.Random(1)\nfor i in range(3):\n    try:\n        print(repr(r.lognormvariate(0.0, 1000.0)))\n"
              "    except Exception as e:\n        print('E', type(e).__name__, e)\n")


@pytest.mark.parametrize("lane", ["js-run", "js-node"])
def test_s1_random_exp_overflow_is_cpythons_overflow_error(lane, tmp_path):
    """`_exp` is `math.exp`: `lognormvariate(0.0, 1000.0)`'s third draw overflows -> CPython's OverflowError
    (pre-fix: a silent `inf`); the paired mutant (the raw routine, no overflow arm) prints `inf`."""
    need_pyths()
    if lane != "js-run":
        need(lane)
    cp = L.cpython(tmp_path, LOGNORM_PS)
    assert cp.stdout.splitlines()[2] == "E OverflowError math range error", cp.stdout
    for mutant in (False, True):
        d = tmp_path / ("mut" if mutant else "clean")
        d.mkdir()
        if lane == "js-run" and not mutant:
            r = L.run_ps(d, LOGNORM_PS)
        else:
            L.install_runtime(d, mutate=[("src/stdlib/random.js", "    if (r === Infinity && x !== Infinity) throw new OverflowError(\"math range error\");\n", "")] if mutant else None)
            L.compile_js(d, "main", LOGNORM_PS)
            r = L.run_lane("js-node", d)
        assert r.returncode == 0, r.stderr
        if mutant:
            assert r.stdout.splitlines()[2] == "inf", r.stdout
        else:
            assert r.stdout == cp.stdout, (r.stdout, cp.stdout)


def test_s1_random_import_is_free_without_webassembly(tmp_path):
    """No routine runs at `import random` (the constants are literals): the integer methods run on a host with
    no WebAssembly; a transcendental distribution there is the loud `crm-unavailable`, never a host value."""
    need_pyths()
    need("js-node")
    L.install_runtime(tmp_path)
    L.compile_js(tmp_path, "main", "import random\nr = random.Random(7)\nprint(r.randrange(1000), r.random())\n"
                 "try:\n    print(r.expovariate(2.0))\nexcept BaseException as e:\n    print('refused', type(e).__name__)\n")
    # (sweep18b A22: a refusal is a BaseException subclass since LINC V1 M1, f502fb561; `except Exception` never
    # swallows it)
    r = L.run_lane("js-nowasm", tmp_path)
    cp = L.cpython(tmp_path, "import random\nr = random.Random(7)\nprint(r.randrange(1000), r.random())\n")
    assert r.returncode == 0 and r.stdout.splitlines() == [cp.stdout.strip(), "refused PythscribeRefused"], r.stdout + r.stderr
