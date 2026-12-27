"""#589: verification/formalization.yaml covers EVERY module of the lakefile's default targets.

The generator (verification/comparator/axiom_footprint.py) used to hard-code `MODULE = "PythExpandVerify"`,
so the merged Utf8Deviation and ExcPropagation modules (and every other default target) had no ledger
entry. It now iterates `lakefile.toml` `defaultTargets`; `ledger_problems` is the completeness authority
that `check` and `gate` run over the COMMITTED manifest.

SPOTs (no Lean needed):
  REAL     the committed ledger has a row for every default target of the real lakefile, with the
           theorem/lemma count the shipped counter gives for that module's file, and every claim names its
           module -> ledger_problems == [] (and Utf8Deviation + ExcPropagation, the issue's two, are present).
  CONTROL  (the issue's paired control) a module present in the lakefile but missing from the ledger -> RED,
           naming it; also: a ledger row that is not a default target, a duplicated row, a claim in a module
           that is not a default-target library, a ledger with no `modules:` section (the pre-#589 shape), an
           unknown default target -> each RED.
  EMIT     the generator itself, with only `#print axioms` stubbed (lake/lean are not needed for the ledger's
           structure), writes a ledger that ledger_problems accepts; META-MUTANT: the pre-#589 generator (only
           PythExpandVerify's row) writes a ledger that ledger_problems rejects, naming ExcPropagation.
"""
from __future__ import annotations

import importlib.util
import itertools
import re
import sys
from pathlib import Path

import pytest

REAL = Path(__file__).resolve().parents[2]
COMP = REAL / "verification" / "comparator"


def _load():
    sys.path.insert(0, str(COMP))
    spec = importlib.util.spec_from_file_location("axiom_footprint_589", COMP / "axiom_footprint.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AF = _load()
LAKE = (REAL / "verification" / "lakefile.toml").read_text(encoding="utf-8")
LEDGER = (REAL / "verification" / "formalization.yaml").read_text(encoding="utf-8")


def _drop_row(ledger: str, target: str) -> str:
    out, skip = [], False
    for line in ledger.splitlines(keepends=True):
        if line.startswith("  - target: "):
            skip = line.strip() == f"- target: {target}"
        elif not line.startswith("    "):
            skip = False
        if not skip:
            out.append(line)
    return "".join(out)


# ------------------------------------------------------------------------------------------ REAL
def test_real_lakefile_default_targets_are_all_in_the_committed_ledger():
    rows = AF.lake_default_modules(LAKE)
    targets = [r["target"] for r in rows]
    assert {"PythExpandVerify", "Utf8Deviation", "ExcPropagation"} <= set(targets), targets
    defaults = re.search(r"^defaultTargets = \[(.*)\]$", LAKE, re.M).group(1)
    # lakefile order; a library with several `roots` has one row per root module, side by side
    assert [t for t, _ in itertools.groupby(targets)] == [t.strip().strip('"') for t in defaults.split(",")], targets
    assert len({r["module"] for r in rows}) == len(rows), rows
    assert AF.ledger_problems(LEDGER, rows, AF.HEADLINE) == []
    for r in rows:  # each row's count is the shipped counter's, on that module's own file
        blocks = [b.split("\n  - ", 1)[0] for b in LEDGER.split(f"  - target: {r['target']}\n")[1:]]
        [block] = [b for b in blocks if f"    module: {r['module']}\n" in b]
        n = AF.count_theorems_lemmas(REAL / r["file"])
        assert f"    theorems_and_lemmas: {n}\n" in block + "\n", (r, block)
        assert f"    module: {r['module']}\n" in block and f"    file: {r['file']}\n" in block, (r, block)


def test_every_committed_claim_names_its_module_and_file():
    claims = LEDGER.split("headline_claims:\n", 1)[1].split("\nmodules:", 1)[0]
    decls = re.findall(r"^    declaration: (\S+)$", claims, re.M)
    mods = re.findall(r"^    module: (\S+)$", claims, re.M)
    files = re.findall(r"^    file: (\S+)$", claims, re.M)
    assert len(decls) == len(mods) == len(files) == len(AF.HEADLINE), (len(decls), len(mods), len(files))
    for d, m, f in zip(decls, mods, files):
        assert d.startswith(m + ".") and f == f"verification/{m.replace('.', '/')}.lean", (d, m, f)


# ------------------------------------------------------------------------------------------ CONTROL
@pytest.mark.parametrize("target", ["ExcPropagation", "Utf8Deviation", "PythExpandVerify", "axiomgate"])
def test_a_lakefile_module_missing_from_the_ledger_is_red(target):
    rows = AF.lake_default_modules(LAKE)
    gutted = _drop_row(LEDGER, target)
    assert gutted != LEDGER and f"  - target: {target}\n" not in gutted
    probs = AF.ledger_problems(gutted, rows, AF.HEADLINE)
    assert any(f"lakefile default target `{target}`" in p and "has NO ledger row" in p for p in probs), probs


def test_a_new_default_target_without_a_ledger_row_is_red(tmp_path, monkeypatch):
    # the lakefile gains a default target (a real source file, so the lakefile itself is valid)
    lake = LAKE.replace('defaultTargets = ["PythExpandVerify",', 'defaultTargets = ["PythExpandVerify", "MessageData",', 1)
    assert lake != LAKE
    rows = AF.lake_default_modules(lake)
    probs = AF.ledger_problems(LEDGER, rows, AF.HEADLINE)
    assert probs == ["lakefile default target `MessageData` (module MessageData) has NO ledger row -- it escapes "
                     "the ledger"], probs


def test_stale_duplicate_foreign_claim_and_pre589_ledgers_are_red():
    rows = AF.lake_default_modules(LAKE)
    head, tail = LEDGER.split("modules:", 1)
    extra = LEDGER.replace("modules:", "modules:\n  - target: Ghost\n    kind: lean_lib\n    module: Ghost", 1)
    assert any("`Ghost`" in p and "not a lakefile default target" in p
               for p in AF.ledger_problems(extra, rows, AF.HEADLINE))
    row = "  - target: Union7\n" + LEDGER.split("  - target: Union7\n", 1)[1].split("\n  - ", 1)[0] + "\n"
    dup = LEDGER.replace(row, row + row, 1)
    assert any("`Union7`" in p and "appears 2 times" in p for p in AF.ledger_problems(dup, rows, AF.HEADLINE))
    foreign = [{**AF.HEADLINE[0], "module": "MessageData"}]  # a lakefile lib, but not a DEFAULT target
    assert any("`MessageData` is not a lakefile default-target library" in p
               for p in AF.ledger_problems(LEDGER, rows, foreign))
    exe_claim = [{**AF.HEADLINE[0], "module": "Main"}]  # an exe root holds no headline claims
    assert any("`Main` is not a lakefile default-target library" in p
               for p in AF.ledger_problems(LEDGER, rows, exe_claim))
    pre = head.rstrip("\n") + "\n\naggregate_integrity:" + tail.split("aggregate_integrity:", 1)[1]
    probs = AF.ledger_problems(pre, rows, AF.HEADLINE)
    assert any("no `modules:` section" in p for p in probs) and \
        sum("has NO ledger row" in p for p in probs) == len(rows), probs


def test_an_unknown_or_sourceless_default_target_fails_closed():
    with pytest.raises(ValueError, match="no \\[\\[lean_lib\\]\\] or \\[\\[lean_exe\\]\\]"):
        AF.lake_default_modules(LAKE.replace('"axiomgate"]', '"axiomgate", "NoSuchTarget"]', 1))
    with pytest.raises(ValueError, match="has no source"):
        AF.lake_default_modules(LAKE.replace('name = "Union8"', 'name = "Union8"\nroots = ["NoSuchModule"]', 1))


# ------------------------------------------------------------------------------------------ EMIT
def _emit(monkeypatch, tmp_path: Path, rows_fn=None) -> str:
    """The real cmd_emit, with ONLY the Lean `#print axioms` probe stubbed (every name axiom-free)."""
    monkeypatch.setattr(AF, "run_print_axioms", lambda names, do_build=True: ({n: set() for n in names}, ""))
    if rows_fn is not None:
        monkeypatch.setattr(AF, "lake_default_modules", rows_fn)
    out = tmp_path / "formalization.yaml"
    assert AF.cmd_emit(do_build=False, out_path=out) == 0
    return out.read_text(encoding="utf-8")


def test_the_generator_writes_a_complete_ledger(monkeypatch, tmp_path):
    text = _emit(monkeypatch, tmp_path)
    assert AF.ledger_problems(text, AF.lake_default_modules(LAKE), AF.HEADLINE) == []
    # the stub changes only the axiom fields: modules + claims are the committed ledger's exactly
    strip = lambda t: re.sub(r"(?m)^(    (witness_)?axioms|  actual_axiom_union_over_headlines|  uses_classical_choice).*\n",  # noqa: E731
                             "", t)
    assert strip(text) == strip(LEDGER)


def test_the_pre589_generator_is_caught(monkeypatch, tmp_path):
    real = AF.lake_default_modules
    pre589 = lambda text=None: [r for r in real(text) if r["module"] == AF.MODULE]  # noqa: E731  (hard-wired module)
    text = _emit(monkeypatch, tmp_path, pre589)
    probs = AF.ledger_problems(text, real(LAKE), AF.HEADLINE)
    assert any("`ExcPropagation`" in p and "has NO ledger row" in p for p in probs), probs
    assert any("`Utf8Deviation`" in p and "has NO ledger row" in p for p in probs), probs
