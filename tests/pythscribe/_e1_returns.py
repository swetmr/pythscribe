"""E1 (owner 2026-11-03): the shared corpus + app writers for the generic-return SPOTs through the SHIPPED
browser paths (`test_e1_returns_e2e_gradio.py`, `test_e1_returns_e2e_streamlit.py`).

One kernel per crossed return type. `KERNELS` is built ahead (`python -m pythscribe.build`) so the browser
path really runs; `KERNELS_FB` holds the returns the compiler's `@wasm` admission refuses today
(`is_scalar_wasm_return`: `Optional[int]`, `list[...]`), which never get an artifact and so always run the
Python fallback. The ORACLE is the same source executed by CPython 3.14 with an identity decorator, so the
check is "the displayed value equals CPython's", type included (`repr` + `type().__name__`).

MUTANTS (the paired controls): the generated app wraps `pythscribe.gradio._settle` -- the ONE decoder of every
result both adapters hand the app, on every path (E1 r2 / B1) -- with a mutant when `E1_MUTANT` is set:
  float     -> the value comes back as a float (int 21 -> 21.0, True -> 1.0, a list of floats, a str -> nan)
  dropnone  -> None comes back as nan (the #495 `-> None` bug)
  f32       -> a float comes back rounded through float32 (-0.1 -> -0.10000000149011612)
  display   -> the app gets the payload's lossy DISPLAY value (round 1's direct fallbacks: an int past 2**53 or
               a non-finite float -> None); the paired control of the `B1_ROWS` legs

B1 LEGS (E1 r2): `B1_ROWS` run on the BUILT app with the browser made to fail for real (Playwright aborts the
kernel's glue fetch on Gradio -> the browser-error path; aborts the component's shim on Streamlit -> no answer,
the deadline path), so the app's value comes from a DIRECT fallback; it must still equal CPython's.
B2 ROWS: `k_chr` / `k_long` return lone surrogates, non-BMP code points, NUL and a long str; on Gradio the
dispatch payload carrying them crosses `orjson` (round 1: `TypeError: str is not valid UTF-8`).
Each row names the mutant that must turn it RED (None: the row's type is controlled by another row).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

KERNELS = '''from typing import Optional
from pythscribe import wasm


@wasm
def k_float(x: float) -> float:
    return x * -1.0


@wasm
def k_int(x: int) -> int:
    return x * 3


@wasm
def k_big(x: int) -> int:
    return x * 1024


@wasm
def k_bool(x: int) -> bool:
    return x > 0


@wasm
def k_none(x: int) -> None:
    y = x + 1


@wasm
def k_str(x: int) -> str:
    return "ab" * x


@wasm
def k_optstr(x: int) -> Optional[str]:
    if x > 0:
        return "p"
    return None


@wasm
def k_big1(x: int) -> int:
    return x + 2


@wasm
def k_sq(x: float) -> float:
    return x * x


@wasm
def k_pow10(n: int) -> int:
    return 10 ** n


@wasm
def k_slen(s: str) -> float:
    return float(len(s))


@wasm
def k_sret(s: str) -> str:
    return s
'''

KERNELS_FB = '''from typing import Optional
from pythscribe import wasm


@wasm
def k_optint(x: int) -> Optional[int]:
    if x < 0:
        return None
    return x


@wasm
def k_lint(n: int) -> list[int]:
    out = []
    for i in range(n):
        out.append(i * 9007199254740993)
    return out


@wasm
def k_lfloat(n: int) -> list[float]:
    out = []
    for i in range(n):
        out.append(i * -0.1)
    return out


@wasm
def k_lbool(n: int) -> list[bool]:
    out = []
    for i in range(n):
        out.append(i % 2 == 0)
    return out


@wasm
def k_chr(x: int) -> str:
    return chr(x) + chr(0) + chr(x)


@wasm
def k_long(n: int) -> str:
    return ("\u00e9\U0001F600z" * n) + chr(0xDBFF)
'''


@dataclass(frozen=True)
class Row:
    id: str
    fn: str
    args: tuple
    mutant: str | None  # the mutant decoder that must turn this row RED
    browser: bool  # True: the compiler lowers this return, so the browser path must run


ROWS = [
    Row("float", "k_float", (0.1,), "f32", True),
    Row("float_neg_zero", "k_float", (0.0,), None, True),  # -0.0: the sign survives only through the bits
    Row("int", "k_int", (7,), "float", True),
    Row("int_past_2_53", "k_big", (2**50,), "float", True),  # 2**60: a BigInt in the tab, exact on the wire
    Row("bool", "k_bool", (5,), "float", True),
    Row("None", "k_none", (1,), "dropnone", True),
    Row("str", "k_str", (2,), "float", True),
    Row("str_or_None_value", "k_optstr", (1,), "float", True),
    Row("str_or_None_none", "k_optstr", (-1,), "dropnone", True),
    Row("int_or_None_none", "k_optint", (-1,), "dropnone", False),
    Row("int_or_None_value", "k_optint", (4,), "float", False),
    Row("list_int", "k_lint", (3,), "float", False),  # 9007199254740993 * 2 is past 2**53
    Row("list_float", "k_lfloat", (3,), "f32", False),  # [-0.0, -0.1, -0.2]
    Row("list_bool", "k_lbool", (3,), "float", False),
    # E1 r2 / B1: one past 2**53 (Codex's witness) and a non-finite float, lowered (the browser carries them too)
    Row("int_2_53_plus_1", "k_big1", (2**53 - 1,), "float", True),
    Row("float_inf", "k_sq", (1e308,), None, True),  # controlled by the `display` mutant on its B1 legs
    # E1 r2 / B2: the str wire (the compiler does not admit `chr`: fallback-only, A.4 str-form-not-admitted). These
    # rows pin the FALLBACK's str wire only; the tab's lone-surrogate RESULT is pinned by R3_ROWS `str_ret_*` (E1 r5).
    Row("str_lone_high", "k_chr", (0xD800,), "float", False),
    Row("str_lone_low", "k_chr", (0xDFFF,), "float", False),
    Row("str_non_bmp_nul", "k_chr", (0x1F600,), "float", False),
    Row("str_long_surrogate", "k_long", (20_000,), "float", False),
]
MUTANTS = ("float", "dropnone", "f32", "display")
# the rows driven through a REAL browser failure (B1 legs), each paired with the `display` mutant
B1_ROWS = [r for r in ROWS if r.id in ("int_2_53_plus_1", "float_inf")]
# E1 r3: B2 (an int past the 4300-digit `str()` limit: Gradio's tab computes it on the glue's exact JS twin, Streamlit's
# shim refuses the i64 overflow and the direct fallback answers) and the str-ARGUMENT SHOULD-FIX (a lone surrogate in
# the dispatch payload; Gradio's glue runs it on its JS twin, Streamlit's shim refuses it at the WASM boundary).
# Each pairs with a mutant: `decimal_int` (round 2's decimal int wire) and `raw_args` (round 2's raw payload args).
R3_ROWS = [
    Row("int_10_4300", "k_pow10", (4300,), "decimal_int", True),
    Row("str_arg_lone_high", "k_slen", (chr(0xD800),), "raw_args", True),
    Row("str_arg_lone_low_tail", "k_slen", ("ab" + chr(0xDFFF),), "raw_args", True),
    # E1 r5 (fable r4 BLOCKER): the RETURN direction. `k_sret` is lowered; a lone-surrogate str RESULT leaves the
    # Gradio tab as its code-point wire (`path="browser-wasm"`, `python_calls=0`); Streamlit's WASM boundary refuses the
    # argument and the direct fallback answers (`path="python-fallback"`, `browser_error`). The edge sweep's
    # `str_return_throws` control is the encoder-side mutant; here `raw_args` (the dispatch payload) is the control.
    Row("str_ret_lone_high", "k_sret", (chr(0xD800),), "raw_args", True),
    Row("str_ret_long_lone_tail", "k_sret", ("ab" * 500 + chr(0xDBFF),), "raw_args", True),
]


def safe_repr(v) -> str:
    """repr, except an int past the 4300-digit repr limit (CPython's own repr raises): its hex."""
    try:
        return repr(v)
    except ValueError:
        return "int:" + hex(v)


def oracle(row: Row):
    """CPython's value for `row`: the kernel source executed with an identity decorator."""
    ns: dict = {}
    src = (KERNELS + "\n" + KERNELS_FB).replace("from pythscribe import wasm", "wasm = lambda f: f")
    exec(compile(src, "<e1-kernels>", "exec"), ns)
    return ns[row.fn](*row.args)


def expect(row: Row) -> dict:
    v = oracle(row)
    return {"repr": safe_repr(v), "type": type(v).__name__}


# The app-side mutant installer (test code, written into the generated app; never shipped).
_MUTANT_HOOK = '''
import math as _m
import pythscribe.gradio as _G


def _to_float(v):
    if isinstance(v, list):
        return [_to_float(x) for x in v]
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return _m.nan


import struct as _st


def _f32(v):
    if isinstance(v, list):
        return [_f32(x) for x in v]
    return _st.unpack("<f", _st.pack("<f", v))[0] if type(v) is float else v


_MUTANT = os.environ.get("E1_MUTANT")
if _MUTANT == "decimal_int":  # E1 r3 control: round 2's decimal int wire (refused past 4300 digits)
    import re as _re
    _ENC = _G._encode_scalar
    _DEC = _G._decode_scalar

    def _dec_enc(t, v, where):
        if t == "int" and type(v) is int:
            try:
                return str(v)
            except ValueError:
                raise TypeError(f"{where}: int has more than 4300 digits; refused") from None
        return _ENC(t, v, where)

    _G._encode_scalar = _dec_enc
    _G._decode_scalar = lambda t, w: int(w, 10) if t == "int" and _re.fullmatch(r"-?[0-9]+", str(w)) else (
        (_ for _ in ()).throw(ValueError("int wire is not decimal")) if t == "int" else _DEC(t, w))
    _MUTANT = None
elif _MUTANT == "raw_args":  # E1 r3 control: round 2's raw payload arguments (a lone surrogate breaks serializers)
    _G._tab_args = lambda params, args: (list(args), None)
    try:
        import pythscribe.streamlit as _S0
        _S0._tab_args = _G._tab_args
    except ImportError:
        pass
    _MUTANT = None
_MUTATE = {"float": _to_float, "dropnone": lambda v: _m.nan if v is None else v, "f32": _f32}.get(_MUTANT)
if _MUTANT is not None:
    # the mutant sits on the ONE decoder of every result both adapters hand the app (`_settle`, every path)
    _ORIG_SETTLE = _G._settle

    def _mutant_settle(ret, r):
        out = _ORIG_SETTLE(ret, r)
        if out.get("error") is not None:
            return out
        if _MUTANT == "display":  # round 1: the payload's lossy display value, not the wire
            return {**out, "value": r.get("value")}
        return {**out, "value": _MUTATE(out["value"])}

    _G._settle = _mutant_settle
    try:
        import pythscribe.streamlit as _S
        _S._settle = _mutant_settle
    except ImportError:
        pass
'''

_LINE = '''

def line(r):
    if r is None:
        return "E1RESULT running"
    v = r.get("value")
    try:
        rv = repr(v)
    except ValueError:
        rv = "int:" + hex(v)
    return "E1RESULT " + json.dumps({"path": r.get("path"), "python_calls": r.get("python_calls"), "repr": rv,
                                     "type": type(v).__name__, "error": r.get("error"),
                                     "browser_error": r.get("browser_error")})
'''

GRADIO_APP = '''import json
import os
import sys
from pathlib import Path

import gradio as gr

sys.path.insert(0, str(Path(__file__).resolve().parent))
''' + _MUTANT_HOOK + '''
import kernels  # noqa: E402
import kernels_fb  # noqa: E402
from pythscribe.gradio import WasmFunction, bundle_url, deadline_result, dispatch, result_of  # noqa: E402

K = {n: getattr(m, n) for m in (kernels, kernels_fb) for n in dir(m) if n.startswith("k_")}
for _f in K.values():
    bundle_url(_f)  # register each artifact dir as a static path at construction (None: no artifact)
''' + _LINE + '''

def run(name, args_json):
    p = dispatch(K[name], *json.loads(args_json))
    return p, line(result_of(K[name], p))


def show(p):
    if not p or not isinstance(p, dict) or p.get("fn") not in K:
        return gr.skip()
    return line(result_of(K[p["fn"]], p))


def deadline(p):
    if not p or not isinstance(p, dict) or p.get("fn") not in K:
        return gr.skip()
    r = deadline_result(K[p["fn"]], p, wait_s=20.0)
    return gr.skip() if r is None else line(r)


with gr.Blocks() as demo:
    name = gr.Textbox(label="kernel", elem_id="name")
    args = gr.Textbox(label="args (JSON list)", elem_id="args")
    btn = gr.Button("Run", elem_id="run")
    comp = WasmFunction(label="kernel (@wasm)", elem_id="wasm")
    out = gr.Textbox(label="result", elem_id="result", interactive=False)
    btn.click(run, [name, args], [comp, out]).then(deadline, [comp], [out])
    comp.change(show, [comp], [out])

if __name__ == "__main__":
    demo.launch(server_name="127.0.0.1", server_port=int(os.environ["GRADIO_SERVER_PORT"]), show_error=True, quiet=True)
'''

STREAMLIT_APP = '''import json
import os
import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
''' + _MUTANT_HOOK + '''
import kernels  # noqa: E402
import kernels_fb  # noqa: E402
from pythscribe.streamlit import WasmComponent, deadline_result, dispatch, result_of  # noqa: E402

K = {n: getattr(m, n) for m in (kernels, kernels_fb) for n in dir(m) if n.startswith("k_")}
''' + _LINE + '''

qp = st.query_params
if "payload" not in st.session_state and qp.get("k") in K:
    st.session_state["payload"] = dispatch(K[qp["k"]], *json.loads(qp.get("a", "[]")))
payload = st.session_state.get("payload")
r = None
waiting = False
if payload is not None:
    fn = K[payload["fn"]]
    if payload.get("wasm_b64"):
        value = WasmComponent()(payload=payload, key="wasm", default=None)
        r = result_of(fn, value, expect_nonce=payload["nonce"])
        if r is None:
            r = deadline_result(fn, payload, wait_s=20.0)
            waiting = r is None
    else:
        r = result_of(fn, payload, expect_nonce=payload["nonce"])
st.code(line(r), language=None)
if waiting:
    time.sleep(0.5)
    st.rerun()
'''


def write_app(app_dir: Path, app_src: str) -> Path:
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "kernels.py").write_text(KERNELS, encoding="utf-8")
    (app_dir / "kernels_fb.py").write_text(KERNELS_FB, encoding="utf-8")
    (app_dir / "app.py").write_text(app_src, encoding="utf-8")
    return app_dir


def build_kernels(app_dir: Path) -> None:
    """Pre-build `kernels.py` (NOT `kernels_fb.py`: the compiler refuses those returns) so the browser path
    has an artifact for every lowerable row."""
    env = os.environ | {"PYTHONPATH": os.pathsep.join(p for p in (str(REPO), os.environ.get("PYTHONPATH", "")) if p)}
    r = subprocess.run([sys.executable, "-m", "pythscribe.build", "kernels.py"], cwd=app_dir, env=env,
                       capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    for fn in ("k_float", "k_int", "k_big", "k_bool", "k_none", "k_str", "k_optstr", "k_big1", "k_sq", "k_pow10", "k_slen", "k_sret"):
        assert (app_dir / "__pythscribe__" / fn).is_dir(), (fn, r.stdout[-2000:])


def parse_line(text: str) -> dict:
    assert text.startswith("E1RESULT {"), text
    return json.loads(text[len("E1RESULT "):])


def check(row: Row, got: dict, *, path: str, browser_failed: bool = False) -> None:
    """THE SPOT: the path marker, then the value equals CPython's (repr AND type). `browser_failed`: a B1 leg,
    where the browser failed for real and a DIRECT fallback answered (`browser_error` set)."""
    assert got["error"] is None and (got["browser_error"] is not None) == browser_failed, (row.id, got)
    assert got["path"] == path, (row.id, got)
    assert got["python_calls"] == (0 if path == "browser-wasm" else 1), (row.id, got)
    want = expect(row)
    assert (got["repr"], got["type"]) == (want["repr"], want["type"]), (row.id, got, want)
