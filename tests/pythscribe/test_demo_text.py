"""The demo folder's user-facing text carries no internal label (plan section, design-decision id, review round).

Scanned: every text file that ships in examples/dataframe-engine/ (the notebooks' sources AND their outputs, the run
logs, the record files, the Python modules and their comments, the README and app files). The product's own messages
are shown through `props.shown`, which replaces their labels (`props.PLAIN_WORDING`); that table is the one place the
labels appear, so its left-hand side is the only text exempted. The paired control: a planted label is found.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "dataframe-engine"
SUFFIXES = {".py", ".ipynb", ".md", ".log", ".jsonl", ".json", ".txt", ".toml", ".cfg"}
# plan sections (A4-O, MU3, the A.4 prefix), design decisions (D-11, R-A2-3a, OQ6), milestones and review findings
# (E2, B1, M4, S9, W3, r2 B1), reviewer and round names, RCA file names. Lint codes (E402, F401, BLE001) are not labels.
LABEL = re.compile(
    r"\b(?:A4-[A-Z]\b|MU\d\b|D-\d+(?:\b| b-min)|R-A\d-\d+[a-z]?\b|OQ\d+\b|V-A\d-\d+\b|E\d{1,2}[a-z]?(?: r\d+)?\b(?!\d)"
    r"|[BMNSW]\d{1,2}[a-z]?\b(?=[ :),.'])|plan (?:§|O\.\d|A4)|r\d+ [BMNS]\d|Codex|demos0210[a-z]?\b|e2r\d\b"
    r"|RCA_\w+)|\[A\.\d+ ")


def _props():
    spec = importlib.util.spec_from_file_location("demo_props_text", EXAMPLE / "props.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def shipped_files() -> list[Path]:
    return sorted(p for p in EXAMPLE.rglob("*") if p.is_file() and p.suffix in SUFFIXES
                  and "__pycache__" not in p.parts and ".ipynb_checkpoints" not in p.parts)


def text_of(p: Path, exempt: list[str]) -> str:
    t = p.read_text(encoding="utf-8")
    if p.suffix == ".ipynb":  # sources and every text output (stdout, stderr, results, tracebacks)
        nb = json.loads(t)
        parts = []
        for c in nb["cells"]:
            parts.append("".join(c["source"]))
            for o in c.get("outputs", []):
                parts.append("".join(o.get("text", [])))
                for k, v in o.get("data", {}).items():
                    if k.startswith("text/"):
                        parts.append("".join(v) if isinstance(v, list) else v)
                parts.append("\n".join(o.get("traceback", [])))
        t = "\n".join(parts)
    if p.name == "props.py":
        for old in exempt:
            t = t.replace(repr(old)[1:-1], "").replace(old, "")
    return t


def labels_in(text: str) -> list[str]:
    return [m.group(0) for m in LABEL.finditer(text)]


def scan() -> dict[str, list[str]]:
    exempt = [old for old, _ in _props().PLAIN_WORDING]
    out = {}
    for p in shipped_files():
        found = labels_in(text_of(p, exempt))
        if found:
            out[str(p.relative_to(EXAMPLE))] = sorted(set(found))
    return out


def test_demo_text_has_no_internal_label():
    found = scan()
    n = sum(len(v) for v in found.values())
    print(f"[demo-text] {len(shipped_files())} files scanned; internal labels in demo text: {n}")
    assert not found, found


@pytest.mark.parametrize("planted", ["it is an MU3 arm", "the lanes (D-11)", "plan A4-O O.5", "E2 demo kernels",
                                     "Codex r2 B1's witness", "[A.4 str-form-not-admitted]", "RCA_e2_deps.md",
                                     "the e2r7 control", "R-A2-3a", "the D-3 b-min model"])
def test_a_planted_label_is_found(planted):
    assert labels_in(f"some demo text: {planted}; more text"), planted  # the control: RED on a planted label


@pytest.mark.parametrize("plain", ["# noqa: E402", "noqa: BLE001", "F401", "the 12 trips", "3.14.7",
                                   "+1-555-246-8100", "[kernel-not-compilable]", "[str-form-not-admitted]",
                                   "10M rows", "100M polars", "S&P"])
def test_plain_text_is_not_a_label(plain):
    assert not labels_in(plain), (plain, labels_in(plain))


def test_shown_replaces_every_label_the_engine_prints():
    p = _props()
    for old, new in p.PLAIN_WORDING:
        assert labels_in(old) or old.startswith(" (no Timestamp"), old  # each entry exists because of a label
        assert not labels_in(p.shown(f"x {old} y")), (old, p.shown(old))
        assert p.shown(f"x {old} y") == f"x {new} y"
    msg = "[A.4 str-form-not-admitted] `f`: it is an MU3 arm, admitted when MU3 lands (plan A4-O O.5); [kernel-not-compilable]"
    assert "[kernel-not-compilable]" in p.shown(msg) and "[str-form-not-admitted]" in p.shown(msg)
