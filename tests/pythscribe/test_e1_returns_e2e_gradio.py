"""E1 (owner 2026-11-03) -- generic returns through the SHIPPED Gradio path, driven with Playwright.

Per crossed return type (`_e1_returns.ROWS`), one SPOT through the browser path (the committed
`WasmFunction` component bundle importing the kernel's glue in the tab: path=browser-wasm,
python_calls=0) and one through the Python fallback (no artifact, compile-on-first-call off:
path=python-fallback, python_calls=1). Both assert the displayed value equals CPython's, TYPE included
(`True` stays bool, `3` stays int, 2**60 stays an exact int, None stays None, -0.0 keeps its sign).

The returns the compiler's `@wasm` admission refuses today (`Optional[int]`, `list[...]`; see
kg_consult/KG_CONSULT_E1.md) have no artifact, so their BROWSER rows are pinned strict-xfail RED rows:
they flip to XPASS (and fail strict) the day the compiler lowers them, at which point the shim's list
decoder carries them.

PAIRED CONTROLS: the same app with a mutant server-side decoder (`E1_MUTANT`, see `_e1_returns`) must
turn each controlled row RED on both paths.

E1 r2 / B1: `B1_ROWS` also run on the BUILT app with the kernel's glue fetch ABORTED in the browser (a real
fetch error -> the component publishes `error` -> `result_of` answers with the DIRECT Python fallback); the
value must still equal CPython's (round 1 returned None there). Paired control: the `display` mutant.
"""
from __future__ import annotations

import pytest

from _app_harness import GradioApp
from _e1_returns import B1_ROWS, GRADIO_APP, MUTANTS, R3_ROWS, ROWS, build_kernels, check, parse_line, write_app
from conftest import gate_import

NO_JIT = {"PYTHSCRIBE_NO_JIT": "1"}  # artifacts come ONLY from the pre-build (browser leg) or not at all (fallback leg)
XFAIL_NOT_LOWERED = pytest.mark.xfail(
    strict=True,
    reason="pinned RED: the compiler's @wasm admission refuses this kernel (the return: is_scalar_wasm_return; "
           "`chr`: A.4 str-form-not-admitted), so no artifact exists and the Python fallback runs; the browser "
           "leg needs the compiler to lower it (not E1)",
)


@pytest.fixture(autouse=True, scope="module")
def _need_browser_stack():
    gate_import("playwright.sync_api")
    gate_import("gradio_wasmfunction")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture(scope="module")
def built_dir(tmp_path_factory):
    d = write_app(tmp_path_factory.mktemp("e1-gradio-built"), GRADIO_APP)
    build_kernels(d)
    return d


@pytest.fixture(scope="module")
def bare_dir(tmp_path_factory):
    return write_app(tmp_path_factory.mktemp("e1-gradio-bare"), GRADIO_APP)


_APPS: dict = {}


def _app(key, app_dir, env):
    """One running app per (dir, env) for the module (each launch costs seconds)."""
    if key not in _APPS:
        app = GradioApp(app_dir, env=env)
        app.__enter__()
        _APPS[key] = app
    return _APPS[key]


@pytest.fixture(autouse=True, scope="module")
def _stop_apps():
    yield
    for app in _APPS.values():
        app.__exit__(None, None, None)
    _APPS.clear()


GLUE = "**/*.glue.js"  # the kernel bundle the component imports (aborted on the B1 legs)


def drive(app: GradioApp, browser, fn: str, args: tuple, timeout_ms: int = 90_000,
          abort: str | None = None) -> tuple[dict, list[str]]:
    import json

    ctx = browser.new_context()
    aborted: list[str] = []
    if abort is not None:
        ctx.route(abort, lambda route: (aborted.append(route.request.url), route.abort()))
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.goto(app.url, wait_until="load")
    page.wait_for_selector("#run", timeout=timeout_ms)
    page.wait_for_selector("[data-testid=wasm-status]", timeout=timeout_ms)
    page.locator("#name textarea").fill(fn)
    page.locator("#args textarea").fill(json.dumps(list(args)))
    page.locator("#run").click()
    page.wait_for_function(
        "() => { const t = document.querySelector('#result textarea'); return !!t && t.value.startsWith('E1RESULT {'); }",
        timeout=timeout_ms,
    )
    text = page.locator("#result textarea").input_value()
    ctx.close()
    if abort is not None:
        assert aborted, f"nothing matched {abort}: the browser failure was not exercised"
    return parse_line(text), errors


def _browser_rows():
    return [pytest.param(r, id=r.id, marks=() if r.browser else XFAIL_NOT_LOWERED) for r in ROWS]


@pytest.mark.parametrize("row", _browser_rows())
def test_e1_gradio_browser_path_equals_cpython(browser, built_dir, row):
    got, errors = drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args)
    assert errors == [], errors
    check(row, got, path="browser-wasm")


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in ROWS])
def test_e1_gradio_fallback_equals_cpython(browser, bare_dir, row):
    assert not (bare_dir / "__pythscribe__").exists()
    got, errors = drive(_app(("bare", None), bare_dir, NO_JIT), browser, row.fn, row.args)
    assert errors == [], errors
    check(row, got, path="python-fallback")


def _control_rows():
    out = []
    for r in ROWS:
        if r.mutant is None:
            continue
        legs = ["fallback"] + (["browser"] if r.browser else [])
        out += [pytest.param(r, leg, id=f"{r.id}-{leg}-{r.mutant}") for leg in legs]
    return out


@pytest.mark.parametrize("row,leg", _control_rows())
def test_e1_gradio_mutant_decoder_goes_red(browser, built_dir, bare_dir, row, leg):
    """PAIRED CONTROL: with the row's mutant decoder installed in the app, the SAME SPOT check fails
    (a decoder that returns a float, drops None or rounds through f32 is caught, type included)."""
    assert row.mutant in MUTANTS
    d = built_dir if leg == "browser" else bare_dir
    got, _ = drive(_app((leg, row.mutant), d, {**NO_JIT, "E1_MUTANT": row.mutant}), browser, row.fn, row.args)
    with pytest.raises(AssertionError):
        check(row, got, path="browser-wasm" if leg == "browser" else "python-fallback")
    # and it is the VALUE that is caught, not the path marker
    assert got["path"] == ("browser-wasm" if leg == "browser" else "python-fallback"), got


def test_e1_gradio_built_dir_is_not_shared_with_the_fallback(built_dir, bare_dir):
    """Guard: the fallback leg really has no artifact (else its SPOT would run the browser path)."""
    assert (built_dir / "__pythscribe__").is_dir() and not (bare_dir / "__pythscribe__").exists()


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in B1_ROWS])
def test_e1r2_gradio_browser_fetch_error_fallback_equals_cpython(browser, built_dir, row):
    """SPOT (B1): the glue fetch fails in the tab -> the DIRECT fallback answers -> CPython's exact value."""
    got, _ = drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args, abort=GLUE)
    check(row, got, path="python-fallback", browser_failed=True)


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in B1_ROWS])
def test_e1r2_gradio_browser_fetch_error_display_mutant_goes_red(browser, built_dir, row):
    """PAIRED CONTROL (B1): with round 1's decoder (the display value) the SAME leg is RED, on the value."""
    got, _ = drive(_app(("built", "display"), built_dir, {**NO_JIT, "E1_MUTANT": "display"}), browser, row.fn,
                   row.args, abort=GLUE)
    with pytest.raises(AssertionError):
        check(row, got, path="python-fallback", browser_failed=True)
    assert got["path"] == "python-fallback" and got["browser_error"] and got["repr"] == "None", got


# ------------------------------------------------------------------------------------------------- E1 r3
@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in R3_ROWS])
def test_e1r3_gradio_tab_equals_cpython(browser, built_dir, row):
    """SPOT (E1 r3, real browser): B2 -- `10**4300` is computed in the tab (the glue's exact JS twin after the i64
    overflow) and crosses as the hex int wire; the SHOULD-FIX -- a lone-surrogate str ARGUMENT crosses Gradio's
    orjson payload as its code-point wire and the tab computes `float(len(s))`. Both equal CPython."""
    got, errors = drive(_app(("built", None), built_dir, NO_JIT), browser, row.fn, row.args)
    assert errors == [], errors
    check(row, got, path="browser-wasm")


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in R3_ROWS])
def test_e1r3_gradio_fallback_equals_cpython(browser, bare_dir, row):
    got, errors = drive(_app(("bare", None), bare_dir, NO_JIT), browser, row.fn, row.args)
    assert errors == [], errors
    check(row, got, path="python-fallback")


@pytest.mark.parametrize("row", [pytest.param(r, id=r.id) for r in R3_ROWS])
def test_e1r3_gradio_round2_mutant_goes_red(browser, built_dir, row):
    """PAIRED CONTROL: round 2's decimal int wire refuses 10**4300 (an error, no value); round 2's raw payload
    arguments make Gradio's orjson refuse the dispatch (no result ever renders)."""
    app = _app(("built", row.mutant), built_dir, {**NO_JIT, "E1_MUTANT": row.mutant})
    if row.mutant == "raw_args":
        with pytest.raises(Exception):
            drive(app, browser, row.fn, row.args, timeout_ms=20_000)
        return
    got, _ = drive(app, browser, row.fn, row.args)
    with pytest.raises(AssertionError):
        check(row, got, path="browser-wasm")
    assert got["error"] and "4300" in got["error"], got
