"""W1 r11 (Codex r10 B1; plans/RCA_W1.md section 10): every float-box PRODUCER in the tree registers its checker.

The inventory (`_w1_box_producers.py`) is found by SCANNING every tracked text file, never a hand list: the runtime
copies, the vendored payload, the emitter (`bridge.rs`), every committed `*.glue.js`, every per-artifact
`pyths-runtime/operators.js` companion, the demo, the Cloudflare worker. Paired controls, each RED: a planted
unregistered producer; the brand (or the registration) dropped from one real producer; the r10 committed glue (the
unmigrated producer Codex executed). Codex's witness, end to end under node: the committed glue's
`rms_gain([0.5], __pyF(1))` output fed to the public shim's `rms_gain([result], 1)` gives CPython's 0.5 (and the r10
glue's output is refused there: fail-before).
"""
from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

import _w1_box_producers as P
from _dev_tree import dev_history, present

REPO = P.REPO
GLUE = "examples/gradio-wasm/__pythscribe__/rms_gain/rms_gain.glue.js"
R10_HEAD = "984f6cb5"  # the round-10 head Codex reviewed (its committed glue still built unregistered boxes)
SHIM = REPO / "pythscribe" / "ffi" / "list_buffer.mjs"


def _show(rev: str, path: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), "show", f"{rev}:{path}"], capture_output=True, text=True, check=True).stdout


def test_every_producer_in_the_tree_is_registered():
    inv = P.inventory()
    assert P.unregistered(inv) == [], P.unregistered(inv)
    # non-vacuity: the scan reaches every producer family (the emitter, both runtime copies, the vendored payload,
    # every committed __pythscribe__ glue and runtime companion, the demo, the worker)
    must = ["crates/pyths_codegen_wasm/src/bridge.rs", "runtime/src/operators.js",
            "pythscribe/_runtime/pyths-runtime/src/operators.js", GLUE,
            "examples/gradio-wasm/__pythscribe__/rms_gain/pyths-runtime/operators.js",
            "demos/streamlit_slider_demo/__pythscribe__/response/response.glue.js",
            "examples/cloudflare-bench/pythscribe-worker/src/worker.js"]
    for p in must:
        assert p in inv and all(x["registered"] for x in inv[p]), (p, inv.get(p))
    shipped = [p for p in inv if p not in P.EXEMPT]
    assert sum(1 for p in shipped if p.endswith(".glue.js")) >= 11, shipped
    assert sum(1 for p in shipped if p.endswith("pyths-runtime/operators.js")) >= 21, shipped


def test_exemptions_are_live_test_lookalikes_and_never_shipped():
    inv = P.inventory()
    for p in present(P.EXEMPT):
        assert P.EXEMPT[p] and not p.startswith(P.SHIPPED), p
        assert p in inv, f"exemption {p} holds no producer any more: delete it"


def test_control_a_planted_unregistered_producer_is_red():
    files = P.tracked() + ["examples/planted/__pythscribe__/k/k.glue.js"]
    planted = "class __PyFloatW extends Number { get __pyfloat__() { return true; } }\nexport const f = (v) => new __PyFloatW(v);\n"
    read = lambda p: planted if p.startswith("examples/planted/") else (REPO / p).read_text(encoding="utf-8", errors="replace")  # noqa: E731
    assert P.unregistered(P.inventory(files, read)) == ["examples/planted/__pythscribe__/k/k.glue.js:1 __PyFloatW"]


@pytest.mark.parametrize("path, old, new", [
    (GLUE, "#pyFloatBrand; ", ""),                                              # the brand dropped from the class
    (GLUE, "__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);", ""),                   # the registration dropped
    ("runtime/src/operators.js", "    #pyFloatBrand; //", "    //"),
    ("runtime/src/operators.js", "__pyFloatBoxRegistry(PyFloat.__pyIsBox);", ""),
    ("crates/pyths_codegen_wasm/src/bridge.rs", "#pyFloatBrand; static", "static"),  # the emitter's class text
])
def test_control_the_brand_dropped_from_one_real_producer_is_red(path, old, new):
    real = (REPO / path).read_text(encoding="utf-8")
    assert old in real, (path, old)
    read = lambda p: real.replace(old, new, 1) if p == path else (REPO / p).read_text(encoding="utf-8", errors="replace")  # noqa: E731
    bad = P.unregistered(P.inventory(None, read))
    assert len(bad) == 1 and bad[0].startswith(path + ":"), bad


@dev_history(R10_HEAD)
def test_control_the_r10_committed_glue_is_red():
    """The unmigrated producer Codex executed (fail-before): the r10 tree's committed glue is flagged by the scan."""
    read = lambda p: _show(R10_HEAD, p) if p == GLUE else (REPO / p).read_text(encoding="utf-8", errors="replace")  # noqa: E731
    bad = P.unregistered(P.inventory(None, read))
    assert bad == [f"{GLUE}:157 __PyFloatW"], bad


WITNESS = """
import * as glue from {glue};
import * as ops from {ops};
import * as shim from {shim};
const r = await glue.rms_gain([0.5], ops.__pyF(1));
const k = await shim.instantiate({wasm});
let out;
try {{ out = {{ ok: shim.call(k, "rms_gain", ["list[float]", "float"], [[r], 1]).value }}; }}
catch (e) {{ out = {{ err: e.constructor.name, msg: e.message }}; }}
console.log(JSON.stringify({{ first: Number(r), first_is_box: typeof r === "object" && r.__pyfloat__ === true, ...out }}));
"""


def _witness(tmp_path: Path, glue_dir: Path) -> dict:
    f = tmp_path / "witness.mjs"
    f.write_text(WITNESS.format(glue=json.dumps((glue_dir / "rms_gain.glue.js").as_uri()),
                                ops=json.dumps((glue_dir / "pyths-runtime" / "operators.js").as_uri()),
                                shim=json.dumps(SHIM.as_uri()), wasm=json.dumps(str(glue_dir / "rms_gain.wasm"))), encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _cpython() -> tuple[float, float]:
    src = textwrap.dedent("""
        import sys; sys.path.insert(0, %r)
        from kernels import rms_gain
        a = rms_gain([0.5], 1.0); print(repr(a), repr(rms_gain([a], 1)))
        """) % str(REPO / "examples" / "gradio-wasm")
    r = subprocess.run([__import__("os").environ.get("PYTHS_ORACLE_PYTHON", "python3.14"), "-c", src], capture_output=True,
                       text=True, timeout=120, env=__import__("os").environ | {"PYTHSCRIBE_MODE": "fallback", "PYTHONPATH": str(REPO)})
    assert r.returncode == 0, r.stderr[-2000:]
    a, b = r.stdout.split()
    return float(a), float(b)


def test_codex_r10_b1_witness_the_committed_glue_box_is_admitted_by_the_public_shim(tmp_path):
    want_first, want = _cpython()
    assert (want_first, want) == (2.0, 0.5)
    got = _witness(tmp_path, REPO / "examples" / "gradio-wasm" / "__pythscribe__" / "rms_gain")
    assert got == {"first": 2.0, "first_is_box": True, "ok": want}, got


@dev_history(R10_HEAD)
def test_codex_r10_b1_witness_fails_before_on_the_r10_glue(tmp_path):
    """Fail-before: the r10 tree's committed artifact (its glue AND companion runtime) beside the CURRENT shim: the
    unregistered box is refused (Codex's TypeError)."""
    d = tmp_path / "r10" / "rms_gain"
    ls = subprocess.run(["git", "-C", str(REPO), "ls-tree", "-r", "--name-only", R10_HEAD, "examples/gradio-wasm/__pythscribe__/rms_gain/"],
                        capture_output=True, text=True, check=True).stdout.split()
    for p in ls:
        out = d / Path(p).relative_to("examples/gradio-wasm/__pythscribe__/rms_gain")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(subprocess.run(["git", "-C", str(REPO), "show", f"{R10_HEAD}:{p}"], capture_output=True, check=True).stdout)
    got = _witness(tmp_path, d)
    assert got["first"] == 2.0 and got["first_is_box"] and got.get("err") == "TypeError", got
