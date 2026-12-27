"""E1 (owner 2026-11-03) -- generic returns through the SHIPPED Streamlit path, driven with Playwright.

The Streamlit twin of `test_e1_returns_e2e_gradio.py`: per crossed return type, one SPOT through the
browser path (the vendored component instantiating the artifact bytes through the FFI shim in its
iframe: path=browser-wasm, python_calls=0) and one through the Python fallback (no artifact,
compile-on-first-call off), each asserting the displayed value equals CPython's, type included.
Not-lowered returns (`Optional[int]`, `list[...]`) are pinned strict-xfail RED browser rows; the
mutant-decoder controls turn each controlled row RED on both paths.

The app dispatches from the URL (`?k=<kernel>&a=<JSON args>`) once per session, so every SPOT is one
page load.
"""
from __future__ import annotations

import json
from urllib.parse import quote

import pytest

from _e1_returns import B1_ROWS, MUTANTS, R3_ROWS, ROWS, STREAMLIT_APP, build_kernels, check, parse_line, write_app
from _streamlit_harness import StreamlitApp
from conftest import gate_import

NO_JIT = {"PYTHSCRIBE_NO_JIT": "1"}
XFAIL_NOT_LOWERED = pytest.mark.xfail(
    strict=True,
    reason="pinned RED: the compiler's @wasm admission refuses this kernel (the return: is_scalar_wasm_return; "
           "`chr`: A.4 str-form-not-admitted), so no artifact exists and the Python fallback runs; the browser "
           "leg needs the compiler to lower it (not E1)",
)


@pytest.fixture(autouse=True, scope="module")
def _need_stack():
    gate_import("playwright.sync_api")
    gate_import("streamlit")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture(scope="module")
def built_dir(tmp_path_factory):
    d = write_app(tmp_path_factory.mktemp("e1-st-built"), STREAMLIT_APP)
    build_kernels(d)
    return d


@pytest.fixture(scope="module")
def bare_dir(tmp_path_factory):
    return write_app(tmp_path_factory.mktemp("e1-st-bare"), STREAMLIT_APP)


_APPS: dict = {}


def _app(key, app_dir, env):
    if key not in _APPS:
        app = StreamlitApp(app_dir, env=env)
        app.__enter__()
        _APPS[key] = app
    return _APPS[key]


@pytest.fixture(autouse=True, scope="module")
def _stop_apps():
    yield
    for app in _APPS.values():
        app.__exit__(None, None, None)
    _APPS.clear()


SHIM = "**/list_buffer.mjs"  # the component's FFI shim (aborted on the B1 legs: the component never answers)


def drive(app: StreamlitApp, browser, fn: str, args: tuple, timeout_ms: int = 90_000, abort: str | None = None) -> dict:
    ctx = browser.new_context()
    aborted: list[str] = []
    if abort is not None:
        ctx.route(abort, lambda route: (aborted.append(route.request.url), route.abort()))
    page = ctx.new_page()
    page.goto(f"{app.url}/?k={quote(fn)}&a={quote(json.dumps(list(args)))}", wait_until="load")
    page.wait_for_function(
        "() => [...document.querySelectorAll('code')].some(e => e.textContent.startsWith('E1RESULT {'))",
        timeout=timeout_ms,
    )
    texts = page.eval_on_selector_all("code", "els => els.map(e => e.textContent)")
    ctx.close()
    if abort is not None:
        assert aborted, f"nothing matched {abort}: the browser failure was not exercised"
    return parse_line(next(t for t in texts if t.startswith("E1RESULT {")))


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id, marks=() if r.browser else XFAIL_NOT_LOWERED) for r in ROWS])
def test_e1_streamlit_browser_path_equals_cpython(browser, built_dir, row):
    check(row, drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args), path="browser-wasm")


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in ROWS])
def test_e1_streamlit_fallback_equals_cpython(browser, bare_dir, row):
    assert not (bare_dir / "__pythscribe__").exists()
    check(row, drive(_app(("bare", None), bare_dir, NO_JIT), browser, row.fn, row.args), path="python-fallback")


def _control_rows():
    out = []
    for r in ROWS:
        if r.mutant is None:
            continue
        legs = ["fallback"] + (["browser"] if r.browser else [])
        out += [pytest.param(r, leg, id=f"{r.id}-{leg}-{r.mutant}") for leg in legs]
    return out


@pytest.mark.parametrize("row,leg", _control_rows())
def test_e1_streamlit_mutant_decoder_goes_red(browser, built_dir, bare_dir, row, leg):
    """PAIRED CONTROL: the row's mutant decoder in the app turns the SAME SPOT check RED, on the value."""
    assert row.mutant in MUTANTS
    d = built_dir if leg == "browser" else bare_dir
    path = "browser-wasm" if leg == "browser" else "python-fallback"
    got = drive(_app((leg, row.mutant), d, {**NO_JIT, "E1_MUTANT": row.mutant}), browser, row.fn, row.args)
    with pytest.raises(AssertionError):
        check(row, got, path=path)
    assert got["path"] == path, got


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in B1_ROWS])
def test_e1r2_streamlit_deadline_fallback_equals_cpython(browser, built_dir, row):
    """SPOT (B1): the component's shim cannot load, so the browser never answers -> the 20 s deadline's DIRECT
    fallback answers -> CPython's exact value (round 1: None)."""
    got = drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args, abort=SHIM)
    check(row, got, path="python-fallback", browser_failed=True)
    assert got["browser_error"].startswith("timeout"), got


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in B1_ROWS])
def test_e1r2_streamlit_deadline_display_mutant_goes_red(browser, built_dir, row):
    """PAIRED CONTROL (B1): with round 1's decoder (the display value) the SAME leg is RED, on the value."""
    got = drive(_app(("built", "display"), built_dir, {**NO_JIT, "E1_MUTANT": "display"}), browser, row.fn,
                row.args, abort=SHIM)
    with pytest.raises(AssertionError):
        check(row, got, path="python-fallback", browser_failed=True)
    assert got["path"] == "python-fallback" and got["browser_error"] and got["repr"] == "None", got


# ------------------------------------------------------------------------------------------------- E1 r3
@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in R3_ROWS])
def test_e1r3_streamlit_tab_route_equals_cpython(browser, built_dir, row):
    """SPOT (E1 r3, real browser): the call goes to the tab; the shim refuses it there (B2: `10**4300` overflows i64;
    the SHOULD-FIX: a lone-surrogate str argument is refused at the WASM boundary), the component publishes the
    error, and the DIRECT Python fallback answers with CPython's exact value (the int crosses as the hex wire)."""
    got = drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args)
    check(row, got, path="python-fallback", browser_failed=True)
    assert "timeout" not in got["browser_error"], got  # the tab answered (with its refusal), not the deadline


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in R3_ROWS])
def test_e1r3_streamlit_fallback_equals_cpython(browser, bare_dir, row):
    check(row, drive(_app(("bare", None), bare_dir, NO_JIT), browser, row.fn, row.args), path="python-fallback")


def test_e1r3_streamlit_decimal_int_mutant_goes_red(browser, built_dir):
    """PAIRED CONTROL (B2): round 2's decimal int wire refuses 10**4300 on the same leg (an error, no value). The
    str-argument rows have no Streamlit-specific control: Streamlit's JSON hop ASCII-escapes a lone surrogate
    (its class is controlled on Gradio and by the edge sweep's `raw_args` mutant)."""
    row = next(r for r in R3_ROWS if r.mutant == "decimal_int")
    got = drive(_app(("built", "decimal_int"), built_dir, {**NO_JIT, "E1_MUTANT": "decimal_int"}), browser, row.fn,
                row.args)
    with pytest.raises(AssertionError):
        check(row, got, path="python-fallback", browser_failed=True)
    assert got["error"] and "4300" in got["error"], got
