"""A.4 A4-R -- the representation on the SHIPPED hosts and the scalar boundary (spec 22-10-26-lib-a4-string-subset,
plan A4-R exit + R.5; validation V-A4-1, V-A4-3, V-A4-4, V-A4-5).

The plan's exit witness, verbatim (names avoid the `.ps` intrinsic tags):

    @wasm
    def hh(word: str) -> str:
        return word + 'é'

    @wasm
    def kk(word: str) -> str | None:
        return hh(word) if len(word) > 1 else None

called DIRECTLY on wasmtime (the pip runtime's host), node (the npm glue), the browser shim on node and in
Playwright Chromium, over the A4-0 generator's strings (every plane, the Table 3-6 boundary code points, NUL, empty,
long), each equal to CPython 3.14.7. Firefox / WebKit run only if Playwright has them installed (nothing is
installed): their legs are reported PENDING by name otherwise.

V-A4-4 (the strict codec, one source) and V-A4-5 (`str_layout` field by field on every host) with their paired RED
mutants; the shipped-path twins of V-A4-1 / V-A4-3 (the two-call ONE-instance witness, call-the-wrapper, missing-
finish on a poisoned heap are the in-crate wasmi controls `crates/pyths_codegen_wasm/src/str_view_controls.rs`).
"""
from __future__ import annotations

import locale
import functools
import http.server
import json
import random
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4gen as G  # noqa: E402
import _a4legs as L  # noqa: E402
import _a4r as R  # noqa: E402
from _dev_tree import dev_only  # noqa: E402
from conftest import copy_js_closure, gate  # noqa: E402

MODULE = '''@wasm
def hh(word: str) -> str:
    return word + "é"

@wasm
def kk(word: str) -> str | None:
    return hh(word) if len(word) > 1 else None

@wasm
def ident(word: str) -> str:
    return word

@wasm
def kget(word: str, ix: int) -> str:
    return word[ix]

@wasm
def kcat0(word: str) -> str:
    return (word + "b")[0]

@wasm
def klen(word: str) -> int:
    return len(word)
'''
SIG = {"hh": (["str"], "str"), "kk": (["str"], "str | None"), "ident": (["str"], "str"),
       "kget": (["str", "int"], "str"), "kcat0": (["str"], "str"), "klen": (["str"], "int")}
SEED = 0xA4F


def _prereq():
    gate(L.pyths_bin() is not None, "A4-R: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    gate(L.node_bin() is not None, "A4-R: node on PATH")
    gate(L.oracle_command()[0] is not None, "A4-R: CPython 3.14.7 (PYTHS_ORACLE_PYTHON)")


def exit_inputs() -> list[str]:
    """The A4-0 generator restricted to the exit witness's ops: receivers of every kind (seeded)."""
    g = G.Gen(SEED)
    xs = [g.receiver() for _ in range(160)] + ["", "a", "é", "ab", "é𝔸\x00", "﻿x", "﻿", "x﻿", "\U0010ffff"]
    return xs


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    _prereq()
    work = tmp_path_factory.mktemp("a4r")
    rc, log, _ = R.compile_module(MODULE, work)
    assert rc == 0 and (work / "k.wasm").is_file(), log
    return work


def _calls_exit():
    return [(f, [s]) for s in exit_inputs() for f in ("hh", "kk")]


def _shim_calls(calls):
    return [(f, SIG[f][0], SIG[f][1], args) for f, args in calls]


def _cmp(name, want, got):
    bad = [(c, w, g) for c, w, g in zip(_calls_exit(), want, got) if (w[0], w[1] if w[0] == "ok" else w[1]) != (g[0], g[1])]
    assert len(got) == len(want), f"{name}: {len(got)} rows run, {len(want)} loaded"
    assert not bad, f"{name} != CPython on {len(bad)} rows, first {bad[:3]}"


@pytest.fixture(scope="module")
def oracle(built):
    return R.cpython(MODULE, _calls_exit(), built)


def test_a4r_exit_inputs_exercise_both_arms():
    xs = exit_inputs()
    assert any(x and all(c < "\x80" for c in x) for x in xs), "no all-ASCII input (the fast arm)"
    widths = {G.utf8_width(ord(c)) for x in xs for c in x}
    assert widths == {1, 2, 3, 4}, widths
    assert "" in xs and any(len(x.encode("utf-8")) > G.CHUNK_BYTES for x in xs)


def test_a4r_exit_pip_wasmtime_equals_cpython(built, oracle):
    got = R.pip_kernel(built, _shim_calls(_calls_exit()))
    _cmp("pip/wasmtime", oracle, got)


def test_a4r_exit_node_glue_equals_cpython(built, oracle):
    got = R.node_glue(built, _calls_exit())
    _cmp("node glue", oracle, got)


def test_a4r_exit_shim_on_node_equals_cpython(built, oracle):
    got = R.node_shim(built, _shim_calls(_calls_exit()))
    _cmp("shim/node", oracle, got)


# ------------------------------------------------------------------------------------------------- the browsers
class _Quiet(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript",
                      ".js": "text/javascript", ".wasm": "application/wasm"}

    def log_message(self, *a):
        pass


def _browser_run(kind: str, built: Path, calls) -> list:
    pw = pytest.importorskip("playwright.sync_api")
    root = built / f"browser_{kind}"
    root.mkdir(exist_ok=True)
    copy_js_closure(R.SHIM, root)  # relfix r2: the shim's module closure (THE derivation), not the shim alone
    (root / "k.wasm").write_bytes((built / "k.wasm").read_bytes())
    (root / "index.html").write_text("<!doctype html><title>a4r</title>", encoding="utf-8")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pw.sync_playwright() as p:
            try:
                b = getattr(p, kind).launch()
            except Exception as e:  # noqa: BLE001
                gate(False, f"PENDING: the Playwright {kind} browser is not installed here (A4-R exit leg `{kind}`; "
                            f"nothing is installed by the gate): {str(e).splitlines()[0][:160]}")
            try:
                page = b.new_page()
                page.goto(f"http://127.0.0.1:{srv.server_address[1]}/index.html")
                js = R._JS_COMMON + f"""
                return (async () => {{
                  const ffi = await import("./list_buffer.mjs");
                  const k = await ffi.instantiate("./k.wasm");
                  const calls = {json.dumps([[f, t, r, [R.enc(a) for a in args]] for f, t, r, args in calls])};
                  const out = [];
                  for (const [fn, types, ret, args] of calls) {{
                    try {{ out.push(["ok", enc(ffi.call(k, fn, types, args.map(arg), {{ returnType: ret }}).value)]); }}
                    catch (e) {{ out.push(errOf(e)); }}
                  }}
                  return out;
                }})();"""
                return [R._js_out(o) for o in page.evaluate(f"() => {{ {js} }}")]
            finally:
                b.close()
    finally:
        srv.shutdown()


@pytest.mark.parametrize("kind", ["chromium", "firefox", "webkit"])
def test_a4r_exit_browser_shim_equals_cpython(built, oracle, kind):
    got = _browser_run(kind, built, _shim_calls(_calls_exit()))
    _cmp(f"shim/{kind}", oracle, got)


# ------------------------------------------------------------------------------------------------- V-A4-1 / V-A4-3
def test_v_a4_1_two_calls_one_instance_on_wasmtime(built):
    """Call 1 `kcat0('ab')`, call 2 `kcat0('éb')` on ONE wasmtime instance (the host restores `__heap_ptr` in
    between: the second call's views reuse the first call's addresses)."""
    got = R.pip_kernel(built, [("kcat0", ["str"], "str", ["ab"]), ("kcat0", ["str"], "str", ["éb"]),
                               ("kget", ["str", "int"], "str", ["éx", 1]), ("kget", ["str", "int"], "str", ["ax", 1])])
    assert got == [("ok", "a"), ("ok", "é"), ("ok", "x"), ("ok", "x")], got


def test_v_a4_3_call_the_wrapper_is_red_on_the_shipped_hosts(tmp_path):
    """`kk` calls `hh` through its `$body` (a view crosses, never a host record). The `str_call_the_wrapper`
    test-faults compile targets the export WRAPPER: RED on wasmtime and through the glue."""
    gate(R.tf_pyths() is not None, "V-A4-3: the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS)")
    rc, log, w = R.compile_module(MODULE, tmp_path / "w", fault="str_call_the_wrapper")
    assert rc == 0, log
    got = R.pip_kernel(w, [("kk", ["str"], "str | None", ["éa"])])
    assert got != [("ok", "éaé")], got
    rc, log, g = R.compile_module(MODULE, tmp_path / "g")
    assert R.pip_kernel(g, [("kk", ["str"], "str | None", ["éa"])]) == [("ok", "éaé")], "the unmutated build is GREEN"


# ------------------------------------------------------------------------------------------------- V-A4-4
SPOTS = ["é𝔸\x00", "﻿x", "﻿﻿x", "x﻿", "﻿", ""]


def test_v_a4_4_round_trip_and_bom_on_every_host(built):
    calls = [("ident", [s]) for s in SPOTS] + [("kk", ["a"])]
    want = [("ok", s) for s in SPOTS] + [("ok", None)]
    assert R.cpython(MODULE, calls, built) == want
    assert R.pip_kernel(built, _shim_calls(calls)) == want
    assert R.node_glue(built, calls) == want
    assert R.node_shim(built, _shim_calls(calls)) == want


def test_v_a4_4_lone_surrogate_is_refused_at_every_boundary(built, tmp_path):
    # pip: refused BEFORE anything crosses, naming the parameter (the binding then runs CPython; never U+FFFD)
    got = R.pip_kernel(built, [("ident", ["str"], "str", ["a\ud800"])])
    assert got[0][0] == "err" and got[0][1] == "StrBoundaryRefused" and "ident param 0" in got[0][2], got
    # the glue with twins: the boundary fault reroutes to the exact JS twin (the lone surrogate kept, no U+FFFD)
    assert R.node_glue(built, [("ident", ["a\ud800"])]) == [("ok", "a\ud800")]
    # an edge target (no twin): the loud boundary refusal naming the argument
    rc, log, e = R.compile_module(MODULE, tmp_path / "edge", target="wasi")
    assert rc == 0, log
    out = R.node_glue(e, [("ident", ["a\ud800"])])
    assert out[0][0] == "err" and "argument `word` of ident()" in out[0][2] and "lone surrogate" in out[0][2], out
    # the shim (no twin): refused, naming the param
    out = R.node_shim(built, [("ident", ["str"], "str", ["a\ud800"])])
    assert out[0][0] == "err" and "ident param 0" in out[0][2] and "lone surrogate" in out[0][2], out


def test_v_a4_4_control_replacement_encoder_is_red(tmp_path):
    """`str_codec_lenient`: the glue's codec without its well-formedness check (a bare TextEncoder): the lone
    surrogate reaches the kernel as U+FFFD."""
    gate(R.tf_pyths() is not None, "V-A4-4: the test-faults pyths")
    rc, log, w = R.compile_module(MODULE, tmp_path / "w", fault="str_codec_lenient")
    assert rc == 0, log
    assert R.node_glue(w, [("ident", ["a\ud800"])]) == [("ok", "a�")]
    # the shim twin of the mutant (the codec block served lenient)
    text = R.SHIM.read_text(encoding="utf-8").replace("function __pyStrWellFormed(s) {\n",
                                                      "function __pyStrWellFormed(s) {\n  return true;\n", 1)
    out = R.node_shim(w, [("ident", ["str"], "str", ["a\ud800"])], shim_text=text)
    assert out == [("ok", "a�")], out


def test_v_a4_4_control_lenient_decoder_is_red(tmp_path):
    """A planted INVALID return record (the `str_lying_flag` compile: `'éx'[1]` takes the ASCII arm and returns the
    lone continuation byte 0xA9): the strict decoders raise WasmInternalError; the lenient mutants return U+FFFD."""
    gate(R.tf_pyths() is not None, "V-A4-4: the test-faults pyths")
    rc, log, w = R.compile_module(MODULE, tmp_path / "w", fault="str_lying_flag")
    assert rc == 0, log
    call = [("kget", ["str", "int"], "str", ["éx", 1])]
    strict = R.pip_kernel(w, call)
    assert strict[0][:2] == ("err", "WasmInternalError"), strict
    assert R.pip_kernel(w, call, fault="str_lenient_decode") == [("ok", "�")]
    out = R.node_shim(w, call)
    assert out[0][:2] == ("err", "WasmInternalError"), out
    lenient = R.SHIM.read_text(encoding="utf-8").replace("{ fatal: true, ignoreBOM: true }", "{ fatal: false, ignoreBOM: true }", 1)
    assert R.node_shim(w, call, shim_text=lenient) == [("ok", "�")]
    out = R.node_glue(w, [("kget", ["éx", 1])])
    assert out[0][:2] == ("err", "WasmInternalError"), out
    rc, log, g = R.compile_module(MODULE, tmp_path / "g", fault="str_lying_flag+str_codec_nonfatal")
    assert rc == 0, log
    assert R.node_glue(g, [("kget", ["éx", 1])])[0] == ("ok", "�")


def test_v_a4_4_control_zero_is_empty_is_red(built):
    assert R.pip_kernel(built, [("kk", ["str"], "str | None", ["a"])]) == [("ok", None)]
    assert R.pip_kernel(built, [("kk", ["str"], "str | None", ["a"])], fault="str_zero_is_empty") == [("ok", "")]


def test_v_a4_4_control_bom_stripped_is_red(built, tmp_path):
    assert R.pip_kernel(built, [("ident", ["str"], "str", ["﻿x"])], fault="str_bom_stripped") == [("ok", "x")]
    assert R.pip_kernel(built, [("ident", ["str"], "str", ["﻿﻿x"])], fault="str_bom_stripped") == [("ok", "﻿x")]
    sniff = R.SHIM.read_text(encoding="utf-8").replace("{ fatal: true, ignoreBOM: true }", "{ fatal: true }", 1)
    assert R.node_shim(built, [("ident", ["str"], "str", ["﻿x"])], shim_text=sniff) == [("ok", "x")]
    assert R.node_shim(built, [("ident", ["str"], "str", ["﻿﻿x"])], shim_text=sniff) == [("ok", "﻿x")]


def test_v_a4_4_control_glue_bom_sniffing_codec_is_red(tmp_path):
    """The glue leg of the BOM control (S-4: a named gate, never a silent pass without the test-faults compiler)."""
    gate(R.tf_pyths() is not None, "V-A4-4: the test-faults pyths")
    rc, log, g = R.compile_module(MODULE, tmp_path / "g", fault="str_codec_bom")
    assert rc == 0, log
    assert R.node_glue(g, [("ident", ["﻿x"])]) == [("ok", "x")]


def _codec_copies(built: Path) -> dict:
    out = {name: p.read_text(encoding="utf-8") for name, p in R.SHIM_COPIES.items()}
    out["gradio-chunk"] = R.chunk().read_text(encoding="utf-8")
    out["glue"] = (built / "k.glue.js").read_text(encoding="utf-8")
    return out


def _sync_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("_sync_settle_call", R.REPO / "scripts" / "sync_settle_call.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _identity_problems(copies: dict) -> list[str]:
    """Byte-equal codec region in every verbatim copy; the BUILT Gradio chunk (build output, no markers: E1 r3 /
    B1) through the sync script's build-stable comparator (`codec_chunk_problem`), the one `--check` runs."""
    src = R.codec_region(R.CODEC_SRC.read_text(encoding="utf-8"))
    sync = _sync_script()
    bad = []
    for name, text in copies.items():
        if name == "gradio-chunk":
            if sync.codec_chunk_problem(text) is not None:
                bad.append(name)
        elif R.codec_region(text) != src:
            bad.append(name)
    return bad


def test_v_a4_4_codec_is_one_source_in_every_copy(built, tmp_path):
    """The identity lint (V-F4 style): the codec block is byte-equal across the glue, the edge loaders, the three
    `list_buffer.mjs` copies and the built Gradio chunk; `sync_settle_call.py --check` agrees."""
    copies = _codec_copies(built)
    for target in ("wasi", "deno", "wasm-edge"):
        rc, log, e = R.compile_module(MODULE, tmp_path / target, target=target)
        assert rc == 0, (target, log)
        glue = next(e.glob("*.glue.js"), None) or next(e.glob("*.js"))
        copies[f"loader:{target}"] = glue.read_text(encoding="utf-8")
    assert _identity_problems(copies) == [], copies.keys()
    assert len(copies) == 8, sorted(copies)
    r = subprocess.run([sys.executable, str(R.REPO / "scripts" / "sync_settle_call.py"), "--check"],
                       capture_output=True, text=True, encoding=locale.getpreferredencoding(False))
    assert r.returncode == 0, r.stdout + r.stderr


def test_v_a4_4_control_copy_drift_is_red(built):
    copies = _codec_copies(built)
    copies["streamlit"] = copies["streamlit"].replace("ignoreBOM: true", "ignoreBOM: false", 1)
    assert _identity_problems(copies) == ["streamlit"]


# E1 r3 / B1: the chunk arm of the identity lint is a build-stable comparison, so each mutant below is a SEMANTIC
# change the build could never produce from str_codec.js; every one is RED, and the rewrites the build DOES make
# (decimal for hex, `var` for a top-level `const`, the braces of a one-statement `if`/`else`) are not.
_CHUNK_MUTANTS = {
    "bom": ("ignoreBOM: true", "ignoreBOM: false"),
    "fatal": ("fatal: true", "fatal: false"),
    "low-surrogate-bound": ("c <= 56319", "c <= 56320"),
    "unbraced-arm": ("<= 57343) return false;\n", "<= 57343) return true;\n"),
    "extra-statement": ('e.name = "WasmInternalError";', 'e.name = "WasmInternalError"; e.x = 1;'),
    "renamed-decoder": ("__pyStrDecoder.decode", "__pyStrEncoder.decode"),
    "codec-absent": ("function __pyStrFromRecord(", "function __pyStrFromRecord2("),
}


@pytest.mark.parametrize("mutant", sorted(_CHUNK_MUTANTS))
def test_v_a4_4_control_chunk_mutant_is_red(built, mutant):
    a, b = _CHUNK_MUTANTS[mutant]
    copies = _codec_copies(built)
    assert _identity_problems(copies) == []
    assert a in copies["gradio-chunk"], mutant
    copies["gradio-chunk"] = copies["gradio-chunk"].replace(a, b, 1)
    assert _identity_problems(copies) == ["gradio-chunk"], mutant


def test_v_a4_4_chunk_is_build_output_not_hand_carried(built):
    """The committed chunk is the BUILD's text (no hand-carried `//` codec markers, which the build drops), and the
    build-stable comparator is not vacuous: the source block itself, re-spelled the way the build spells it, still
    passes, while the source block with a single semantic edit does not."""
    chunk = _codec_copies(built)["gradio-chunk"]
    assert R.CODEC_BEGIN not in chunk and R.CODEC_END not in chunk
    sync = _sync_script()
    src = R.codec_region(R.CODEC_SRC.read_text(encoding="utf-8"))
    respelled = src.replace("const __pyStr", "var __pyStr").replace("0xd800", "55296").replace("0xdfff", "57343")
    assert sync.codec_chunk_problem(respelled) is None
    assert sync.codec_chunk_problem(respelled.replace("ignoreBOM: true", "ignoreBOM: false")) is not None


# ------------------------------------------------------------------------------------------------- V-A4-5
def _bad_label(payload):
    return {**payload, "str_layout": "pyths-0.0.0-str-v0"}


def test_v_a4_5_str_module_loads_and_a_numeric_module_has_no_str_layout(built, tmp_path):
    from pythscribe.runtime import abi as A

    sec = A.read_abi_section((built / "k.wasm").read_bytes())
    assert sec["str_layout"] == A.STR_LAYOUT_VERSION
    rc, log, n = R.compile_module("@wasm\ndef inc(x: int) -> int:\n    return x + 1\n", tmp_path / "num")
    assert rc == 0, log
    assert "str_layout" not in A.read_abi_section((n / "k.wasm").read_bytes())
    assert "str_layout" not in (n / "k.glue.js").read_text(encoding="utf-8")


def test_v_a4_5_every_host_refuses_a_foreign_str_layout_and_the_skip_mutants_are_red(built, tmp_path):
    bad = tmp_path / "bad.wasm"
    bad.write_bytes(R.replace_abi_section((built / "k.wasm").read_bytes(), _bad_label))
    call = [("ident", ["str"], "str", ["é"])]
    # pip: refused at construction, field `str_layout`; the skip mutant loads it (RED)
    got = R.pip_kernel(tmp_path, call, wasm=bad)
    assert got[0][:2] == ("err", "AbiMismatchError") and "str_layout" in got[0][2], got
    assert R.pip_kernel(tmp_path, call, wasm=bad, fault="str_layout_skip") == [("ok", "é")]
    # the shim: refused before instantiation; a copy with the check line removed loads it (RED)
    out = R.node_shim(built, call, wasm=bad)
    assert out[0][0] == "err" and "str_layout" in out[0][2], out
    skip = R.SHIM.read_text(encoding="utf-8").replace("  checkStrLayout(abi, rows); // A.4 R-A4-13: before instantiation, field by field\n", "", 1)
    assert skip != R.SHIM.read_text(encoding="utf-8")
    assert R.node_shim(built, call, wasm=bad, shim_text=skip) == [("ok", "é")]
    # the glue: the module next to it carries the foreign label -> refused at load; the
    # `glue_str_layout_skip` compile loads it (RED)
    g = tmp_path / "glue_bad"
    rc, log, _ = R.compile_module(MODULE, g)
    assert rc == 0, log
    (g / "k.wasm").write_bytes(bad.read_bytes())
    out = R.node_glue(g, [("ident", ["é"])])
    assert out[0][0] == "err" and "str_layout" in out[0][2], out


def test_v_a4_5_control_glue_str_layout_skip_is_red(built, tmp_path):
    """The glue leg of the skip control (S-4: a named gate, never a silent pass without the test-faults compiler):
    the `glue_str_layout_skip` compile loads a module carrying a foreign `str_layout` label."""
    gate(R.tf_pyths() is not None, "V-A4-5: the test-faults pyths")
    bad = R.replace_abi_section((built / "k.wasm").read_bytes(), _bad_label)
    s = tmp_path / "glue_skip"
    rc, log, _ = R.compile_module(MODULE, s, fault="glue_str_layout_skip")
    assert rc == 0, log
    (s / "k.wasm").write_bytes(bad)
    assert R.node_glue(s, [("ident", ["é"])]) == [("ok", "é")]


def test_v_a4_5_the_str_ledgers_agree_and_the_unappended_control_is_red():
    """The ABI-history pin: the Rust label/ledger (abi.rs) == the pip mirror == the shim mirror, and the ledger's
    last row is the current label (history-unappended: a label bump without a new row is RED)."""
    from pythscribe.runtime import abi as A
    rs = (R.REPO / "crates" / "pyths_codegen_wasm" / "src" / "abi.rs").read_text(encoding="utf-8")
    assert f'pub const STR_LAYOUT_VERSION: &str = "{A.STR_LAYOUT_VERSION}";' in rs
    assert f'pub const STR_HISTORY: &[(u32, &str)] = &[(1, "{A.STR_LAYOUT_VERSION}")];' in rs
    for p in R.SHIM_COPIES.values():
        assert f'export const STR_LAYOUT_VERSION = "{A.STR_LAYOUT_VERSION}";' in p.read_text(encoding="utf-8")

    def problems(history, current):
        return [] if history and history[-1][1] == current else ["the ledger's last row is not the current label"]
    assert problems(A.STR_HISTORY, A.STR_LAYOUT_VERSION) == []
    assert problems(A.STR_HISTORY, "pyths-0.2.11-str-v2") != []


# ------------------------------------------------------------------------------------------------- S-1 / S-3 (Fable r1)
KDOC = '@wasm\ndef kdoc(x: int) -> int:\n    """doc"""\n    return x + 1\n'
KDOC_TWIN = "@wasm\ndef kdoc(x: int) -> int:\n    # doc\n    return x + 1\n"


def _code_bytes(wasm: bytes) -> bytes:
    """The module without its `pyths.bindings` custom section (sweep18b A47). n634 (a4ea63227) records the binding
    inventory there, and that section embeds the program SOURCE verbatim, so a docstring and a comment always
    differ in it; every other byte -- the code -- is what the S-1 SPOT compares. The section must be present
    exactly once, so the strip is never vacuous."""
    from pythscribe.runtime import abi as A
    out, i, dropped = bytearray(wasm[:8]), 8, 0
    while i < len(wasm):
        size, p = A._read_leb128_u32(wasm, i + 1)
        end = p + size
        if wasm[i] == 0:
            n, q = A._read_leb128_u32(wasm, p)
            if wasm[q:q + n] == b"pyths.bindings":
                dropped += 1
                i = end
                continue
        out += wasm[i:end]
        i = end
    assert dropped == 1, dropped
    return bytes(out)


def test_s1_docstring_kernel_is_the_undocumented_twin_through_the_shipped_compiler(tmp_path):
    """S-1 SPOT: a docstring is a no-op (CPython): the shipped `pyths compile` emits the documented explicit
    numeric kernel byte for byte as its undocumented twin (no `__strFinish`, no `str_layout`), and the pip
    wasmtime host and the glue return CPython's value."""
    _prereq()
    rc, log, d = R.compile_module(KDOC, tmp_path / "doc")
    assert rc == 0, log
    rc, log, t = R.compile_module(KDOC_TWIN, tmp_path / "twin")
    assert rc == 0, log
    assert _code_bytes((d / "k.wasm").read_bytes()) == _code_bytes((t / "k.wasm").read_bytes())
    from pythscribe.runtime import abi as A
    assert "str_layout" not in A.read_abi_section((d / "k.wasm").read_bytes())
    want = R.cpython(KDOC, [("kdoc", [41])], d)
    assert want == [("ok", 42)], want
    assert R.pip_kernel(d, [("kdoc", ["int"], "int", [41])]) == want
    assert R.node_glue(d, [("kdoc", [41])]) == want


def test_s1_control_counted_docstring_is_red_through_the_shipped_compiler(tmp_path):
    """S-1 paired control: the `noop_str_stmt_counted` test-faults compile counts the docstring as a str value
    (the kernel becomes a str kernel): its module differs from the undocumented twin."""
    gate(R.tf_pyths() is not None, "S-1: the test-faults pyths")
    rc, log, d = R.compile_module(KDOC, tmp_path / "doc", fault="noop_str_stmt_counted")
    assert rc == 0, log
    rc, log, t = R.compile_module(KDOC_TWIN, tmp_path / "twin", fault="noop_str_stmt_counted")
    assert rc == 0, log
    assert _code_bytes((d / "k.wasm").read_bytes()) != _code_bytes((t / "k.wasm").read_bytes())


S3_GLOBAL = 'PREFIX = "ab"\n\n@wasm\ndef g(word: str) -> int:\n    return len(PREFIX) + len(word)\n'
S3_KWARG = ('@wasm\ndef hh(word: str) -> str:\n    return word + "x"\n\n'
            '@wasm\ndef kk(word: str) -> int:\n    return len(hh(word=word))\n')


@pytest.mark.parametrize("src, fn, says, not_says", [
    (S3_GLOBAL, "g", "a read of the module-level binding `PREFIX`", "515 stand-in"),
    (S3_KWARG, "kk", "a keyword argument in a call of `hh`", "wrong arity"),
])
def test_s3_refusal_names_the_construct_through_the_shipped_compiler(tmp_path, src, fn, says, not_says):
    """S-3 SPOTs: the shipped compiler refuses the explicit request naming the construct (R-A4-80's
    `str-form-not-admitted`), never the old loud-but-wrong text; CPython runs the function (the fallback path)."""
    _prereq()
    rc, log, _ = R.compile_module(src, tmp_path / fn)
    assert rc != 0, log
    assert f"`@wasm` on function `{fn}` cannot be honored" in log and "[A.4 str-form-not-admitted]" in log, log
    assert says in log and not_says not in log, log


# ------------------------------------------------------------------------------------------------- S-2 (R-A4-80)
SPEC_REQ = R.REPO / "specs" / "22-10-26-lib-a4-string-subset" / "requirements.md"
# A compile-time A.4 refusal tag in a Rust string: `[A.4 <tag>]`, or a bare R-A4-80 name (`[lone-surrogate]`,
# `[str-form-...]`). The in-crate controls quote the tags they assert; they are not emitters.
_TAG = re.compile(r"\[A\.4 ([^\]\s]+)\]|\[(lone-surrogate[^\]\s]*|str-form-[^\]\s]+)\]")


def r_a4_80_allowed(text: str) -> set:
    """The names R-A4-80 admits: every backticked name of the R-A4-80 bullet (the reused reasons and the appended
    A.4 ones). The spec is the closed set; the compiler is checked against it, never the reverse."""
    m = re.search(r"- \*\*R-A4-80\.\*\*(.*?)(?=\n- \*\*R-A4-|\n## )", text, re.S)
    assert m, "R-A4-80 not found in requirements.md"
    return set(re.findall(r"`([^`]+)`", m.group(1)))


def emitted_tags(sources: dict) -> dict:
    """tag -> the source files that emit it."""
    out: dict = {}
    for name, text in sources.items():
        for a, b in _TAG.findall(text):
            out.setdefault(a or b, set()).add(name)
    return out


def _emitter_sources() -> dict:
    crates = R.REPO / "crates"
    return {str(p.relative_to(R.REPO)): p.read_text(encoding="utf-8") for p in sorted(crates.rglob("*.rs"))
            if "tests" not in p.parts and not p.name.endswith("_controls.rs")}


def tag_problems(sources: dict, allowed: set) -> list:
    return [f"`{t}` (emitted by {sorted(files)}) is not in R-A4-80's closed set"
            for t, files in sorted(emitted_tags(sources).items()) if t not in allowed]


@dev_only("specs/22-10-26-lib-a4-string-subset/requirements.md")
def test_s2_every_emitted_a4_refusal_tag_is_in_r_a4_80():
    """S-2: every A.4 compile-refusal tag the compiler emits is a name R-A4-80 admits (a mechanical check of the
    closed set; on pip a compile refusal is the `not-compilable` fallback cause carrying this tag)."""
    allowed = r_a4_80_allowed(SPEC_REQ.read_text(encoding="utf-8"))
    src = _emitter_sources()
    tags = emitted_tags(src)
    # anti-vacuity: the scan sees the three tags A4-R emits
    assert {"str-form-not-admitted", "R-A4-70", "lone-surrogate"} <= set(tags), sorted(tags)
    assert tag_problems(src, allowed) == []


@dev_only("specs/22-10-26-lib-a4-string-subset/requirements.md")
def test_s2_control_unlisted_tag_and_dropped_spec_name_are_red():
    allowed = r_a4_80_allowed(SPEC_REQ.read_text(encoding="utf-8"))
    src = _emitter_sources()
    planted = {**src, "planted.rs": 'Err(format!("[A.4 str-form-bogus] `{f}`: planted"))'}
    assert tag_problems(planted, allowed) == ["`str-form-bogus` (emitted by ['planted.rs']) is not in R-A4-80's "
                                              "closed set"]
    assert tag_problems(src, allowed - {"R-A4-70"}) != []
