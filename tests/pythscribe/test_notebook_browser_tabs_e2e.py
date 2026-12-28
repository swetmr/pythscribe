"""The verdicts two demo notebooks show in the browser tab: the card validator and the PII scan of
`demos/gradio_multitab_demo.ipynb` and `examples/wasm-use-cases/browser_wasm_demos.ipynb`.

Each notebook's own code cells, up to the one that launches the app, run as a script. A headless browser types into the
two tabs and reads the TEXT each prints. The expected text is built from the kernel's plain-Python twin: the notebook's
own function without `@wasm`, run by CPython.

Paired control: the same notebook with `Number(...)` taken off the two results in the page's JavaScript (a scratch copy).
A whole-valued `float` result then reaches `r === 0` and `n ? ... : ...` as an object, so the check must report both tabs
by name. If a `-> float` export hands the page a plain number, `Number(...)` is no longer needed and the control says so.

Gated (skips, by name) without gradio, Playwright with Chromium, the compiler or wasmtime.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from _app_harness import free_port
from _jit_cache import child_env, new_jit_cache
from conftest import REPO, gate, gate_import
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

NOTEBOOKS = ("demos/gradio_multitab_demo.ipynb", "examples/wasm-use-cases/browser_wasm_demos.ipynb")
LAUNCH = "app.launch(inbrowser=True)"
UNWRAPS = ("Number(la.luhn_ok(d))", "Number(pa.pii_scan(b, 9))")
MIN_RUN = 9

LUHN_TAB, PII_TAB = "Card validator (isomorphic)", "On-device PII scan"
CARDS = ("4242 4242 4242 4242", "4111 1111 1111 1111", "5555-5555-5555-4444", "378282246310005",  # valid
         "4242 4242 4242 4241", "1234 5678 9012 3456")  # invalid
TEXTS = ("card 4242424242424242 ssn 123456789", "tel 9876543210 id 12345678",  # digit runs
         "no digits here", "id 12345678")  # none of 9 or more
# Typed before every case: its result is one no case has, so the text on the page changes for every case.
RESETS = {LUHN_TAB: "", PII_TAB: "x".join(["123456789"] * 7)}
# While it loads, the page can run a handler on a field's default value, and write that default back over a text typed at
# that moment. So each handler call is recorded, and a text is read once the last call is the one for the typed input and
# the result box shows what that call returned; a text the field no longer holds is typed again.
RECORD_JS = """() => { window.__last = {}; for (const name of ['__luhn', '__pii']) { const f = window[name];
  window[name] = (typed) => { const text = f(typed); window.__last[name] = [typed, text]; return text; }; } }"""
SETTLED_JS = "(box, [name, typed]) => { const l = window.__last[name]; return !!l && l[0] === typed && box.value === l[1]; }"


def code_cells(notebook: str) -> list[str]:
    cells = json.loads((REPO / notebook).read_text(encoding="utf-8"))["cells"]
    return ["".join(c["source"]) for c in cells if c["cell_type"] == "code"]


def app_script(notebook: str, *, unwrapped: bool = True) -> str:
    """The notebook's code up to its launch cell; the launch opens no browser window."""
    cells = code_cells(notebook)
    [last] = [i for i, c in enumerate(cells) if LAUNCH in c]
    text = "\n\n".join(cells[:last + 1])
    assert text.count(LAUNCH) == 1
    text = text.replace(LAUNCH, "app.launch(inbrowser=False)")
    if not unwrapped:
        for call in UNWRAPS:
            assert text.count(call) == 1, f"{notebook}: `{call}` is not in the page code exactly once"
            text = text.replace(call, call[len("Number("):-1])
    return text


def twin(notebook: str, name: str):
    """The notebook's kernel as plain Python: its own source without the decorator."""
    [node] = [n for c in code_cells(notebook) for n in ast.parse(c).body if isinstance(n, ast.FunctionDef) and n.name == name]
    node.decorator_list = []
    scope: dict = {}
    exec("from __future__ import annotations\n" + ast.unparse(node), scope)
    return scope[name]


def expected(notebook: str) -> dict[str, dict[str, str]]:
    """tab -> {typed text: the text the tab must print}, from the twins."""
    luhn, pii = twin(notebook, "luhn_ok"), twin(notebook, "pii_scan")

    def luhn_text(card: str) -> str:
        ok = luhn([int(c) for c in card if "0" <= c <= "9"]) == 0
        return ("VALID card" if ok else "INVALID (fails Luhn)") + "  (checked in your browser; the number never left the tab)"

    def pii_text(text: str) -> str:
        n = pii(list(text.encode("utf-8")), MIN_RUN)
        return (f"{n:g} sensitive item(s) - redact before upload" if n else "no long digit runs found") + \
            "  (scanned in your browser; the text was never sent to the server)"

    return {LUHN_TAB: {c: luhn_text(c) for c in CARDS}, PII_TAB: {t: pii_text(t) for t in TEXTS}}


class NotebookApp:
    """The notebook's app in a child process, started in the notebook's directory (it opens files relative to it)."""

    def __init__(self, notebook: str, script: str, work: Path, timeout: float = 120.0):
        self.url = f"http://127.0.0.1:{(port := free_port())}"
        self.cwd, self.timeout = (REPO / notebook).parent, timeout
        self.script, self.log = work / "notebook_app.py", work / "notebook_app.log"
        self.script.write_text(script, encoding="utf-8")
        self.env = child_env(new_jit_cache("nb"), base={k: v for k, v in os.environ.items() if k != "PYTHSCRIBE_NO_JIT"},
                             GRADIO_SERVER_PORT=str(port), GRADIO_ANALYTICS_ENABLED="False", PYTHONUTF8="1")

    def tail(self) -> str:
        return self.log.read_text(encoding="utf-8")[-3000:]

    def __enter__(self) -> "NotebookApp":
        with open(self.log, "w", encoding="utf-8") as out:
            self.proc = subprocess.Popen([sys.executable, str(self.script)], cwd=self.cwd, env=self.env, stdout=out,
                                         stderr=subprocess.STDOUT)
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"app exited early ({self.proc.returncode}):\n{self.tail()}")
            try:
                with urllib.request.urlopen(self.url, timeout=2) as r:
                    if r.status == 200:
                        return self
            except OSError:
                time.sleep(0.25)
        self.__exit__()
        raise TimeoutError(f"app did not come up on {self.url}:\n{self.tail()}")

    def __exit__(self, *exc) -> None:
        self.proc.kill()
        self.proc.wait(timeout=15)


def shown(app: NotebookApp, browser) -> dict[str, dict[str, str]]:
    """tab -> {typed text: the text the tab printed}."""
    ctx = browser.new_context()
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(app.url, wait_until="load")
    page.wait_for_function("() => window.__loaded === true", timeout=60_000)
    page.evaluate(RECORD_JS)
    out: dict[str, dict[str, str]] = {}
    for tab, handler, label, cases in ((LUHN_TAB, "__luhn", "card number", CARDS),
                                       (PII_TAB, "__pii", "text (stays in your browser)", TEXTS)):
        page.get_by_role("tab", name=tab).click()
        box = page.get_by_label(label, exact=True).locator("visible=true")
        result = page.get_by_label("result", exact=True).locator("visible=true")

        def type_and_read(text: str) -> str:
            box.fill(text)
            deadline = time.time() + 30
            while not result.evaluate(SETTLED_JS, [handler, text]):
                assert time.time() < deadline, f"tab '{tab}': no result for {text!r}, the page shows {result.input_value()!r}"
                page.wait_for_timeout(20)
                if box.input_value() != text:
                    box.fill(text)
            return result.input_value()

        out[tab] = {}
        for case in cases:
            reset = type_and_read(RESETS[tab])
            out[tab][case] = type_and_read(case)
            assert out[tab][case] != reset, f"tab '{tab}': {case!r} did not change the result {reset!r}"
    ctx.close()
    assert errors == [], errors
    return out


def wrong_verdicts(notebook: str, browser, work: Path, *, unwrapped: bool = True) -> list[str]:
    """One line, naming the tab, per typed text whose printed verdict is not the twin's."""
    with NotebookApp(notebook, app_script(notebook, unwrapped=unwrapped), work) as app:
        got = shown(app, browser)
    want = expected(notebook)
    for tab, texts in got.items():
        for text, verdict in texts.items():
            print(f"{notebook} | {tab} | {text!r} -> {verdict!r}")
    assert {t: list(v) for t, v in got.items()} == {t: list(v) for t, v in want.items()}
    return [f"tab '{tab}': {text!r} prints {got[tab][text]!r}, plain Python gives {verdict!r}"
            for tab, texts in want.items() for text, verdict in texts.items() if got[tab][text] != verdict]


@pytest.fixture(scope="module")
def browser():
    gate_import("gradio")
    sync_api = gate_import("playwright.sync_api")
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"no pyths compiler: {e}")
    gate(wasmtime_available(), "wasmtime is required to run a compiled kernel on the server")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
        except sync_api.Error as e:
            gate("Executable doesn't exist" not in str(e), "Playwright's Chromium is not installed")
            raise
        yield b
        b.close()


@pytest.mark.parametrize("notebook", NOTEBOOKS)
def test_cases_hold_both_verdicts_of_each_tab(notebook):
    """The twins' verdicts: at least three valid cards (the notebook's default among them), two invalid ones, a text
    with digit runs (the notebook's default) and one with none."""
    want = expected(notebook)
    valid = [c for c, v in want[LUHN_TAB].items() if v.startswith("VALID")]
    none = [t for t, v in want[PII_TAB].items() if v.startswith("no long digit runs")]
    assert len(valid) >= 3 and len(CARDS) - len(valid) >= 2 and none and len(none) < len(TEXTS)
    source = "\n".join(code_cells(notebook))
    assert f"value='{CARDS[0]}'" in source and f"value='{TEXTS[0]}'" in source
    assert CARDS[0] in valid and TEXTS[0] not in none


@pytest.mark.parametrize("notebook", NOTEBOOKS)
def test_tabs_print_the_plain_python_verdict(notebook, browser, tmp_path):
    wrong = wrong_verdicts(notebook, browser, tmp_path)
    assert not wrong, f"{notebook}: " + "\n".join(wrong)


@pytest.mark.parametrize("notebook", NOTEBOOKS)
def test_control_without_the_unwrap_both_tabs_are_reported(notebook, browser, tmp_path):
    wrong = wrong_verdicts(notebook, browser, tmp_path, unwrapped=False)
    for tab in (LUHN_TAB, PII_TAB):
        assert any(line.startswith(f"tab '{tab}'") for line in wrong), f"{notebook}: '{tab}' is right without Number(...): {wrong}"
