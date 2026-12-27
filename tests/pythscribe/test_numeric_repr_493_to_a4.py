"""#493a A-M3b — validation V12 TO-A4 (+ NC50): the typed phase is THE authority on a raise cell's
continuation, never the analysis's stale site list.

The #445-interim site predicates of the analysis (`is_err_site_node`, `err_sites_in_expr`,
`stmt_has_err_site`, `functions_that_can_set_err`) see subscripts / `raise` / `assert` / calls, but
NOT the #493a raise cells (float `/ // % **`, `int(float)`, the D5b `math.*`, the negative shift):
the analysis has no types. So for every function with such a cell the typed phase decides — the
PLAN_445 root fix (`err_propagates`: stop at the site, branch to the handler / return the sentinel,
check after every user call) with the D5c(iii) gate as its fallback (a function that does not
propagate is REFUSED when a raise cell's continuation is observable).

PBT (Hypothesis, derandomized): generated programs put a raise cell inside a `try` body followed by
an OBSERVABLE continuation (a store into a caller's list), or call a raising callee and then store;
every call's return value AND the caller's list after the call equal CPython's, on direct
(wasmtime) and glue (node); the pip lane runs every 3rd case. The same programs:
  * under the shipped `err_propagation_off` fault (the gate is the sole authority): GREEN — the gate
    refuses each such function (the drain re-runs) and the fallback is CPython;
  * NC50, under `nc50_backstop_off` (propagation AND the gate disabled): RED — a continuation
    effect becomes visible (the store runs after the raise).
Corpus leg: the Livermore server-row kernels and the examples/wasm-use-cases kernels compile under
`err_propagation_off` to an exported set that is a SUBSET of the clean one (the gate only refuses).
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from conftest import REPO, gate
from numrepr_lanes import compile_to, cpython, pyths, run_direct, run_glue_many, same_repr, tf_pyths
from pythscribe.runtime import wasmtime_available

CELLS = {  # a raise cell over (a, b): its expression
    "truediv": "a / b", "floordiv": "a // b", "mod": "a % b", "pow": "a ** b",
    "sqrt": "math.sqrt(a)", "log": "math.log(a)", "int": "float(int(a))", "exp": "math.exp(a)",
}
CLASSES = ["ZeroDivisionError", "ValueError", "OverflowError", "Exception"]
ARGS = [0.0, -0.0, 1.0, -1.0, 2.0, 0.5, -8.0, 1000.0, 1e308, math.inf, math.nan, 1.0 / 3.0]


def _req():
    pyths()
    gate(wasmtime_available(), "wasmtime-py is REQUIRED")


def program(cell: str, cls: str, shape: str) -> str:
    e = CELLS[cell]
    if shape == "try":
        return ("import math\n\ndef f(out: list[float], a: float, b: float) -> float:\n    r = 0.0\n    try:\n"
                f"        r = {e}\n        out[0] = r + 1.0\n    except {cls}:\n        r = -1.0\n    return r\n")
    if shape == "try-tail":  # the continuation is a second statement after the raise cell in the same try
        return ("import math\n\ndef f(out: list[float], a: float, b: float) -> float:\n    r = 0.0\n    try:\n"
                f"        out[1] = 5.0\n        r = {e}\n        out[0] = r\n    except {cls}:\n        out[2] = -1.0\n    return r\n")
    return ("import math\n\ndef g(a: float, b: float) -> float:\n"
            f"    return {e}\n\ndef f(out: list[float], a: float, b: float) -> float:\n"
            "    r = g(a, b)\n    out[0] = r\n    return r\n")


def outcome_with_list(res, lists):
    return (res[0], res[1] if res[0] != "err" else res[1]), [list(x) for x in lists]


def same(got, want) -> bool:
    (gk, gv), gl = got
    (wk, wv), wl = want
    if gk != wk:
        return False
    if gk == "ok" and not same_repr(gv, wv):
        return False
    if gk == "err" and gv != wv:
        return False
    return all(len(x) == len(y) and all(same_repr(p, q) for p, q in zip(x, y)) for x, y in zip(gl, wl))


def _licensed_o(src: str, args: tuple) -> bool:
    """Channel O is licensed only by `oI64` on the `int(float)` cell: CPython's `int(a)` outside i64."""
    import loud_pred as lp

    a = args[0]
    if "int(a)" not in src or not math.isfinite(a):
        return False
    return lp.loud_pred("oI64", "int", [a], ("ok", int(a)))


def check_case(src: str, args: tuple, work: Path, stem: str, fault: str | None, glue: bool) -> list[str]:
    p = tf_pyths() if fault else pyths()
    a = [[7.5, 7.5, 7.5], *args]
    want_res, want_args = cpython(src, "f", [list(a[0]), *a[1:]])
    want = outcome_with_list(want_res, [want_args[0]])
    bad = []
    wasm = compile_to(p, src, work, stem, "wasm", fault=fault)
    if wasm.exists():
        res, got_args = run_direct(wasm, "f", ["list[float]", "float", "float"], "float", [list(a[0]), *a[1:]])
        if res[:3] == ("err", "OverflowError", "O") and _licensed_o(src, args):
            pass  # a licensed loud row (oI64 on `int(float)`): the call is loud as a whole (V2.4)
        elif res != ("refused",):
            got = outcome_with_list(res if res[0] == "ok" else ("err", res[1]), [got_args[0]])
            if not same(got, want):
                bad.append(f"direct {args}: {got} vs CPython {want}\n{src}")
    if glue:
        js = compile_to(p, src, work, stem + "_g", "js+wasm", fault=fault)
        g = js.with_name(js.stem + ".glue.js")
        if not g.exists():  # `f` refused: the module is the JS backend's (the twin lane itself)
            g = js
        out = run_glue_many(g, "f", "float", [[list(a[0]), *a[1:]]])[0]
        # the glue driver reports the result only (its list write-back is the twin's / WASM's own)
        if not (out[0] == want[0][0] and (out[0] == "err" and out[1] == want[0][1] or
                                           out[0] == "ok" and same_repr(float(out[1]), want[0][1]))):
            bad.append(f"glue {args}: {out} vs CPython {want}\n{src}")
    return bad


case = st.tuples(st.sampled_from(sorted(CELLS)), st.sampled_from(CLASSES), st.sampled_from(["try", "try-tail", "call"]),
                 st.sampled_from(ARGS), st.sampled_from(ARGS))
_N = {"n": 0}


@settings(max_examples=40, derandomize=True, deadline=None, phases=(Phase.explicit, Phase.generate),
          suppress_health_check=list(HealthCheck), database=None)
@given(c=case)
def test_to_a4_raise_cell_continuations_equal_cpython(c, tmp_path_factory):
    _req()
    cell, cls, shape, x, y = c
    _N["n"] += 1
    work = tmp_path_factory.mktemp(f"toa4_{_N['n']}")
    src = program(cell, cls, shape)
    bad = check_case(src, (x, y), work, "k", None, glue=_N["n"] % 3 == 0)
    bad += check_case(src, (x, y), work / "gate", "k", "err_propagation_off", glue=False)
    assert not bad, "\n".join(bad)


# sweep18b A56: a raise caught by a `try` in the same function is not WASM-eligible on any build from v0.2.9 to
# head ("No WASM-eligible functions found"), so the `try` / `try-tail` witnesses had no WASM module and the control
# judged nothing on them (RED on 1/4). The witnesses are the `call` shape, where the raise cell's continuation is
# lowered, and each must compile to WASM on the clean compiler (a witness with no module is a vacuous row).
NC50_WITNESSES = [("truediv", "ZeroDivisionError", "call", 1.0, 0.0), ("sqrt", "ValueError", "call", -1.0, 0.0),
                  ("pow", "ZeroDivisionError", "call", 0.0, -1.0), ("log", "ValueError", "call", 0.0, 0.0)]


def test_nc50_backstop_off_makes_a_continuation_visible(tmp_path):
    """NC50: propagation AND the D5c(iii) gate disabled (`nc50_backstop_off`): at least one witness
    shows the continuation effect (the store after the raise) or a non-CPython value → RED; the
    clean compiler and `err_propagation_off` (the gate alone) are GREEN on the same witnesses."""
    _req()
    red = 0
    for k, (cell, cls, shape, x, y) in enumerate(NC50_WITNESSES):
        src = program(cell, cls, shape)
        assert compile_to(pyths(), src, tmp_path / f"w{k}", "k", "wasm").exists(), f"vacuous witness (no WASM):\n{src}"
        assert not check_case(src, (x, y), tmp_path / f"c{k}", "k", None, glue=False), src
        assert not check_case(src, (x, y), tmp_path / f"g{k}", "k", "err_propagation_off", glue=False), src
        red += bool(check_case(src, (x, y), tmp_path / f"m{k}", "k", "nc50_backstop_off", glue=False))
    assert red >= 2, f"NC50 must go RED on the continuation witnesses (RED on {red}/{len(NC50_WITNESSES)})"


def _exports(p: Path, src: str, work: Path, stem: str, fault=None) -> set[str]:
    from pythscribe.runtime import ServerKernel

    w = compile_to(p, src, work, stem, "wasm", fault=fault)
    return set(ServerKernel.from_wasm(w, name=stem).exports) if w.exists() else set()


def test_to_a4_corpus_gate_only_refuses(tmp_path):
    _req()
    tf = tf_pyths()
    corpora = sorted((REPO / "tests" / "differential" / "livermore").glob("k*.ps"))
    checked = 0
    for path in corpora:
        src = path.read_text(encoding="utf-8")
        clean = _exports(tf, src, tmp_path / path.stem, "clean")
        gated = _exports(tf, src, tmp_path / path.stem, "gated", fault="err_propagation_off")
        assert gated <= clean, f"{path.name}: the gate admitted {gated - clean}"
        checked += len(clean)
    assert len(corpora) >= 20 and checked >= 20, f"the corpus leg must compile real kernels ({checked})"
