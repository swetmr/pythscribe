"""E1 round 2 (Codex r1 B1 / B2 / the non-finite SHOULD-FIX) -- every result BOTH adapters hand back to the
app is decoded from the typed WIRE, never from the lossy display `value`, and the `str` wire carries any
Python str (lone surrogates, non-BMP, NUL, very long) through each framework's serializer.

Framework-free: the Gradio lane is the module Gradio's ORJSONResponse serializes component values with (read off gradio.routes), the Streamlit
lane is `json` (what `streamlit.components.v1` serializes args / parses values with). No browser: the
browser outcomes (a fetch error, a malformed result, a deadline expiry) are written into the payload exactly
as the frontends write them; `test_e1_returns_e2e_*.py` drive the real frontends.

THE CLASS (B1): `pythscribe.gradio._settle` is the ONE decoder of every result `result_of` /
`deadline_result` return on either adapter; a result it cannot decode is refused loudly (never `None`).
PAIRED CONTROLS: `test_e1r2_control_*` swap the decoder for the round-1 behaviour (the display value) and
for a str wire without the escape form, and show the same SPOTs go RED.
"""
from __future__ import annotations

import json
import math
import struct

import pytest

import pythscribe.gradio as G
import pythscribe.streamlit as S
from pythscribe import binding_of

from conftest import gradio_serializer  # noqa: E402

gjson = gradio_serializer()  # the serializer Gradio's ORJSONResponse calls (gradio.routes); fail-closed, never a skip

_HEAD = "from typing import Optional\nfrom pythscribe import wasm\n\n\n@wasm\n"
# (kernel source, argument): each kernel's CPython value is the oracle (`_oracle`)
WITNESSES = {
    # B1: Codex's witness, `9007199254740993` -- one past 2**53, the first int a JS Number cannot hold
    "int_2_53_plus_1": ("def k(x: int) -> int:\n    return x + 2\n", 2**53 - 1),
    "int_neg_big": ("def k(x: int) -> int:\n    return -(x * x)\n", 2**52 + 1),
    "opt_int_big": ("def k(x: int) -> Optional[int]:\n    return x + 2\n", 2**53 - 1),
    "list_int_big": ("def k(x: int) -> list[int]:\n    return [x + 2, x, -(x + 4)]\n", 2**53 - 1),
    # the non-finite SHOULD-FIX (pre-existing on main): `inf` / `nan` / `-inf` on the same direct fallbacks
    "float_inf": ("def k(x: float) -> float:\n    return x * x\n", 1e308),
    "float_neg_inf": ("def k(x: float) -> float:\n    return -(x * x)\n", 1e308),
    "float_nan": ("def k(x: float) -> float:\n    return x * x - x * x\n", 1e308),
    "float_neg_zero": ("def k(x: float) -> float:\n    return x * -1.0\n", 0.0),
    "opt_float_inf": ("def k(x: float) -> Optional[float]:\n    return x * x\n", 1e308),
    "list_float_nonfinite": ("def k(x: float) -> list[float]:\n    return [x * x, -(x * x), x * x - x * x, -0.0]\n", 1e308),
    # B2: the str wire -- lone surrogates, non-BMP, NUL, and very long strings
    "str_lone_high": ("def k(x: int) -> str:\n    return chr(x)\n", 0xD800),
    "str_lone_low": ("def k(x: int) -> str:\n    return 'a' + chr(x) + 'b'\n", 0xDFFF),
    "str_pair_as_two_code_points": ("def k(x: int) -> str:\n    return chr(x) + chr(0xDE00)\n", 0xD83D),
    "str_non_bmp": ("def k(x: int) -> str:\n    return chr(x) * 3\n", 0x1F600),
    "str_nul": ("def k(x: int) -> str:\n    return 'a' + chr(x) + 'b'\n", 0),
    "str_backslash_u": ("def k(x: int) -> str:\n    return '\\\\ud800' * x\n", 2),
    "str_long": ("def k(x: int) -> str:\n    return ('\\u00e9\\U0001F600\\x00z' * x)\n", 300_000),
    "str_long_surrogate": ("def k(x: int) -> str:\n    return ('ab' * x) + chr(0xDBFF) + ('c' * x)\n", 100_000),
    "opt_str_surrogate": ("def k(x: int) -> Optional[str]:\n    return chr(x)\n", 0xDC00),
}
PATHS = ("echo", "browser_error", "malformed_browser", "malformed_echo", "deadline")
ADAPTERS = ("gradio", "streamlit")


def _oracle(name):
    src, arg = WITNESSES[name]
    ns: dict = {}
    exec(compile(_HEAD.replace("from pythscribe import wasm", "wasm = lambda f: f") + src, "<w>", "exec"), ns)
    return ns["k"](arg)


def _same(got, want) -> bool:
    """Exact equality, type included, nan and the sign of zero included (repr of a float is exact)."""
    if type(got) is not type(want):
        return False
    if isinstance(want, list):
        return len(got) == len(want) and all(_same(a, b) for a, b in zip(got, want))
    if isinstance(want, float):
        return struct.pack("<d", got) == struct.pack("<d", want) or (math.isnan(got) and math.isnan(want))
    return got == want


@pytest.fixture
def kernel(import_source):
    def make(name):
        src, arg = WITNESSES[name]
        mod = import_source(_HEAD + src, stem=f"e1r2_{name}")
        assert binding_of(mod.k).artifact is None
        return mod.k, arg
    return make


def _hop(adapter, payload):
    """The framework's own serializer round trip (Gradio: its ORJSONResponse serializer; Streamlit: json)."""
    if adapter == "gradio":
        return gjson.loads(gjson.dumps(payload))
    return json.loads(json.dumps(payload))


def _run(adapter, path, fn, arg, monkeypatch):
    """Drive one direct return path of `adapter` and return what the app receives."""
    A = G if adapter == "gradio" else S
    browser = path in ("browser_error", "malformed_browser", "deadline")
    if adapter == "gradio":
        monkeypatch.setattr(G, "bundle_url", (lambda f: "/gradio_api/file=/fake/k.glue.js") if browser else (lambda f: None))
    else:
        monkeypatch.setattr(S, "_wasm_b64", (lambda f: ("AGFzbQ==", 4, None)) if browser else (lambda f: (None, 0, "no artifact")))
    payload = A.dispatch(fn, arg)
    payload = _hop(adapter, payload)  # B2: the dispatch payload must survive the framework's serializer
    if path == "browser_error":
        payload["error"] = "TypeError: Failed to fetch dynamically imported module"
    elif path == "malformed_browser":
        payload["result"] = {"path": "browser-wasm", "wire": {"not": "a wire"}, "value": None}
    elif path == "malformed_echo":
        payload["result"] = {**payload["result"], "wire": {"not": "a wire"}}
    kw = {} if adapter == "gradio" else {"expect_nonce": payload["nonce"]}
    if path == "deadline":
        if adapter == "streamlit":
            payload["dispatched_at"] = -1e9  # long past the deadline
        return A.deadline_result(fn, payload, wait_s=0.0)
    return A.result_of(fn, _hop(adapter, payload), **kw)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("name", list(WITNESSES))
def test_e1r2_every_direct_path_decodes_the_wire(kernel, monkeypatch, name, adapter, path):
    """SPOT (B1 + B2 + non-finite): on EVERY return path of BOTH adapters the app gets CPython's value,
    type, sign of zero, nan and lone surrogates included -- never the display value, never None."""
    fn, arg = kernel(name)
    r = _run(adapter, path, fn, arg, monkeypatch)
    want = _oracle(name)
    assert r is not None and r.get("error") is None, r
    assert r["path"] == "python-fallback", r
    assert (r.get("browser_error") is not None) == (path != "echo"), r
    assert _same(r["value"], want), (name, adapter, path, repr(r["value"])[:200], repr(want)[:200])


@pytest.mark.parametrize("name", [n for n in WITNESSES if n.startswith(("str", "opt_str"))])
def test_e1r2_str_wire_is_valid_utf8_and_exact(name):
    """B2 boundary invariant: the str wire of ANY Python str is valid UTF-8 JSON in both frameworks' serializers,
    decodes exactly, and the display value is valid UTF-8 too (a lone surrogate shows as U+FFFD)."""
    want = _oracle(name)
    ret = "str | None" if name.startswith("opt_") else "str"
    fields = G._wired_result(ret, want)
    blob = gjson.dumps(fields)  # Gradio's serializer: raises on a lone surrogate
    blob.decode("utf-8")
    json.dumps(fields, ensure_ascii=False).encode("utf-8")  # strict UTF-8: raises on a lone surrogate
    assert _same(G._decode_return(ret, gjson.loads(blob)["wire"]), want)
    assert _same(G._decode_return(ret, json.loads(json.dumps(fields))["wire"]), want)


def test_e1r2_settle_refuses_loudly():
    """A result with no error and no decodable wire is REFUSED (never handed to the app as None)."""
    with pytest.raises(RuntimeError, match="no decodable wire"):
        G._settle("int", {"path": "python-fallback", "value": 3, "wire": None, "error": None})
    with pytest.raises(RuntimeError, match="no decodable wire"):
        G._settle("str", {"path": "browser-wasm", "value": "x", "error": None})
    # an error result carries no value (and is not a refusal)
    assert G._settle("int", {"path": "python-fallback", "wire": None, "error": "ValueError: x"})["value"] is None


@pytest.mark.parametrize("wire", [["a"], [0xD800, "x"], [-1], [0x110000], [True], [1.5],
                                  [ord("a"), ord("b")],  # non-canonical: no surrogate, so must be a plain string
                                  "\ud800",  # a plain-string wire holding a surrogate is non-canonical (JSON-escaped)
                                  ])
def test_e1r2_str_wire_rejects_malformed_and_non_canonical(wire):
    with pytest.raises(ValueError):
        G._decode_return("str", wire)


# ------------------------------------------------------------------------------------------ paired controls

def test_e1r2_control_display_value_decoder_goes_red(kernel, monkeypatch):
    """PAIRED CONTROL (B1 class): revert `_settle` to round 1's behaviour (hand back the display `value`) and
    the B1 / non-finite SPOTs go RED on a direct path."""
    real = G._settle
    mutant = lambda ret, r: {**r, "value": r.get("value")} if r.get("error") is None else real(ret, r)  # noqa: E731
    monkeypatch.setattr(G, "_settle", mutant)
    monkeypatch.setattr(S, "_settle", mutant)  # the Streamlit adapter binds the same object by name
    reds = 0
    for name in ("int_2_53_plus_1", "float_inf", "list_float_nonfinite"):
        fn, arg = kernel(name)
        for adapter in ADAPTERS:
            r = _run(adapter, "browser_error", fn, arg, monkeypatch)
            reds += not _same(r["value"], _oracle(name))
    assert reds == 6, reds


def test_e1r2_control_unescaped_str_wire_goes_red(kernel, monkeypatch):
    """PAIRED CONTROL (B2 class): carry the str unescaped on the wire (round 1) and Gradio's serializer raises."""
    monkeypatch.setattr(G, "_str_wire", lambda s: s)
    fn, arg = kernel("str_lone_high")
    with pytest.raises(TypeError, match="surrogates not allowed"):
        _run("gradio", "echo", fn, arg, monkeypatch)


# ------------------------------------------------------------------------------------- the JS lane (the shim)

_JS_STRS = {  # code points (exact in both languages; a surrogate PAIR is not listed: JS cannot tell it from
    # the non-BMP code point, so the in-tab lane carries the non-BMP code point -- `str_non_bmp`)
    "lone_high": [0xD800],
    "lone_low_inside": [ord("a"), 0xDFFF, ord("b")],
    "non_bmp": [0x1F600] * 3,
    "nul": [ord("a"), 0, ord("b")],
    "backslash_u_text": [ord(c) for c in "\\ud800"],
    "long_well_formed": [0xE9, 0x1F600, 0, ord("z")] * 300_000,
    "long_with_surrogate": [ord("a")] * 200_000 + [0xDBFF] + [ord("c")] * 200_000,
}


def _run_shim(shim, cases):
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    script = (
        'import { readFileSync } from "node:fs";\n'
        'import { pathToFileURL } from "node:url";\n'
        "const ffi = await import(pathToFileURL(process.argv[1]).href);\n"
        'const cases = JSON.parse(readFileSync(0, "utf8"));\n'
        "const out = {};\n"
        "for (const [k, cps] of Object.entries(cases)) {\n"
        "  let s = ''; for (let i = 0; i < cps.length; i += 4096) s += String.fromCodePoint(...cps.slice(i, i + 4096));\n"
        "  for (const rt of ['str', 'str | None']) out[k + '|' + rt] = { wire: ffi.encodeReturn(rt, s), display: ffi.displayReturn(s) };\n"
        "}\n"
        "out['none|str | None'] = { wire: ffi.encodeReturn('str | None', null), display: ffi.displayReturn(undefined) };\n"
        "process.stdout.write(JSON.stringify(out));\n"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script, str(shim)], input=json.dumps(cases).encode(),
                       capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr.decode(errors="replace")[-2000:]
    return r.stdout


def _shim_path():
    from pathlib import Path

    return Path(G.__file__).resolve().parents[1] / "ffi" / "list_buffer.mjs"


def test_e1r2_js_shim_str_wire_round_trips_exactly():
    """SPOT (B2, the in-tab lane): the shim's `encodeReturn` (used by the Gradio component, the Streamlit
    component and the in-tab scalar client) emits a str wire that is valid UTF-8 JSON (Gradio's serializer parses it) and
    that the server's decoder rebuilds EXACTLY; the display value is valid UTF-8 too."""
    out = gjson.loads(_run_shim(_shim_path(), _JS_STRS))  # strict UTF-8 (raises on a lone surrogate)
    for k, cps in _JS_STRS.items():
        want = "".join(map(chr, cps))
        for rt in ("str", "str | None"):
            rec = out[f"{k}|{rt}"]
            assert _same(G._decode_return(rt, rec["wire"]), want), (k, rt)
            assert rec["display"] == G._json_value(want), (k, rt)
            gjson.dumps(rec)  # the record a frontend publishes is serializable by Gradio
    assert out["none|str | None"] == {"wire": None, "display": None}


def test_e1r2_control_js_shim_unescaped_str_wire_goes_red(tmp_path):
    """PAIRED CONTROL (B2, the in-tab lane): a shim whose str wire is the raw string (round 1) does not round
    trip a lone surrogate: either the JSON is not valid UTF-8 or the server refuses the non-canonical wire."""
    src = _shim_path().read_text(encoding="utf-8")
    mutant = src.replace("return strWire(x); }", "return x; }")
    assert mutant != src
    shim = tmp_path / "list_buffer.mjs"
    shim.write_text(mutant, encoding="utf-8")
    raw = _run_shim(shim, {"lone_high": _JS_STRS["lone_high"]})
    with pytest.raises((gjson.JSONDecodeError, ValueError)):
        G._decode_return("str", gjson.loads(raw)["lone_high|str"]["wire"])


def test_e1r2_three_shim_copies_are_identical():
    """The shim is vendored byte-identically into both frontends (the strWire / displayReturn twins included)."""
    from pathlib import Path

    root = Path(G.__file__).resolve().parents[1]
    copies = [root / "ffi" / "list_buffer.mjs", root / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
              root / "streamlit" / "wasm_component" / "list_buffer.mjs"]
    assert len({c.read_bytes() for c in copies}) == 1
