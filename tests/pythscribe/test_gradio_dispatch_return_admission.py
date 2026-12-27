"""#495 / E1 — the Gradio adapter's `dispatch` shares the ONE-authority crossed-return-type gate with
the Streamlit adapter (`pythscribe.gradio._require_crossable_return`; test_streamlit_adapter.py::test_u10
is the Streamlit twin).

E1 (owner 2026-11-03) widened #495's float-only M0 contract to `float`, `int`, `bool`, `str`, `None`,
`X | None` and `list[int|float|bool]`. The #495 ASYMMETRY CONTROL is kept: a return outside that grammar
must be REFUSED at `dispatch` — BEFORE the artifact / browser-vs-fallback branch — so no path can decode
it as a float / nan while the other path raises. That asymmetric silent-wrong-value class (browser vs
fallback) IS the #495 bug; closing it at the ONE shared boundary makes the contract path-INDEPENDENT.

Framework-free: `import pythscribe.gradio` lazy-imports Gradio, so these run without Gradio installed
(exactly like the Streamlit twin runs without Streamlit)."""
from __future__ import annotations

import pytest

import pythscribe.gradio as G
from pythscribe import binding_of

# returns OUTSIDE the crossed grammar (no exact wire for them)
_OUTSIDE = {
    "dict": "from pythscribe import wasm\n@wasm\ndef k(x: int) -> dict[str, int]:\n    return {'a': x}\n",
    "tuple": "from pythscribe import wasm\n@wasm\ndef k(x: int) -> tuple[int, int]:\n    return (x, x)\n",
    "list_str": "from pythscribe import wasm\n@wasm\ndef k(x: int) -> list[str]:\n    return [str(x)]\n",
}
# every admitted return, with its argument and its CPython value (the over-refusal control)
_ADMITTED = {
    "float": ("def k(x: float) -> float:\n    return x * 2.0\n", 3.0, 6.0),
    "int": ("def k(x: int) -> int:\n    return x * 3\n", 3, 9),
    "bool": ("def k(x: int) -> bool:\n    return x > 0\n", 3, True),
    "str": ("def k(x: int) -> str:\n    return 'ab' * x\n", 2, "abab"),
    "None": ("def k(x: int) -> None:\n    return None\n", 3, None),
    "Optional[int]": ("def k(x: int) -> Optional[int]:\n    return None if x < 0 else x\n", -1, None),
    "list[int]": ("def k(n: int) -> list[int]:\n    return [i for i in range(n)]\n", 3, [0, 1, 2]),
    "list[bool]": ("def k(n: int) -> list[bool]:\n    return [i % 2 == 0 for i in range(n)]\n", 3, [True, False, True]),
}


@pytest.mark.parametrize("ann", list(_OUTSIDE))
def test_495_gradio_dispatch_refuses_a_return_outside_the_grammar(import_source, ann, monkeypatch):
    """POSITIVE + PAIRED CONTROL (the #495 asymmetry control). A return outside the crossed grammar
    is refused at `dispatch`.

    The kernel has NO artifact, so the FALLBACK arm would otherwise run (`_python_result`); the
    guard fires BEFORE that branch, so the SAME refusal covers the browser arm too — no
    browser-decoded vs fallback-TypeError asymmetry.

    Mutant control: delete the `_require_crossable_return(b)` call in `dispatch` and this
    returns a payload (no raise) -> the test goes RED. That is the exact silent-wrong-value bug."""
    mod = import_source(_OUTSIDE[ann], stem=f"g_outside_{ann}")
    assert binding_of(mod.k).artifact is None
    # fallback arm: `_python_result` would refuse it too, so this leg alone cannot tell the guard apart
    with pytest.raises(TypeError, match="must return one of"):
        G.dispatch(mod.k, 3)
    # BROWSER arm (the discriminating leg): a bundle is "bound", so nothing but the up-front gate refuses
    monkeypatch.setattr(G, "bundle_url", lambda fn: "/gradio_api/file=/fake/k.glue.js")
    with pytest.raises(TypeError, match="must return one of"):
        G.dispatch(mod.k, 3)


@pytest.mark.parametrize("ann", list(_ADMITTED))
def test_495_gradio_dispatch_admits_every_crossed_return(import_source, ann, monkeypatch):
    """OVER-REFUSAL CONTROL. Every admitted return is NOT refused — `dispatch` returns a payload —
    so the gate discriminates by return type; it does not refuse everything (which would make the
    positive test vacuously green). The browser bundle is withheld so the fallback value is checked
    against CPython, type included."""
    src, arg, truth = _ADMITTED[ann]
    mod = import_source(f"from typing import Optional\nfrom pythscribe import wasm\n@wasm\n{src}", stem=f"g_ok_{ann.replace('[', '_').replace(']', '')}")
    monkeypatch.setattr(G, "bundle_url", lambda fn: None)
    p = G.dispatch(mod.k, arg)
    assert isinstance(p, dict) and p["fn"] == "k"
    r = G.result_of(mod.k, p)
    assert r["path"] == "python-fallback" and r.get("error") is None, r
    assert r["value"] == truth and type(r["value"]) is type(truth), (r, truth)


def test_495_shared_gate_is_one_authority():
    """The Streamlit adapter and the in-tab scalar client reuse the SAME helper object (ONE
    authority, not a divergent copy); the pre-E1 name is the same object."""
    import pythscribe.gradio.browser as B
    import pythscribe.streamlit as S

    assert S._require_crossable_return is G._require_crossable_return
    assert B._require_crossable_return is G._require_crossable_return
    assert G._require_scalar_float_return is G._require_crossable_return
    assert S._browser_value is G._browser_value and S._fallback_value is G._fallback_value
