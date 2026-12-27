"""The differential on another host: which values may differ with the C maths library (tests/differential/host_libm.py and
its record), and which C library may run under the oracle's `decimal` (tests/differential/decimal/oracle.py)."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

DIFF = REPO / "tests" / "differential"
TOOL = DIFF / "host_libm.py"
RECORD = json.loads((DIFF / "host_libm.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(Path(__file__).parent / "unicode"))
import _oracle as O  # noqa: E402  (the pinned CPython: the provisioned one, or an installed one at the exact patch)


def _oracle(*args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([*O.oracle(), *args], capture_output=True, text=True, encoding="utf-8", **kw)


def test_the_oracle_here_is_the_provisioned_one_and_no_other(tmp_path, monkeypatch):
    """The pip job's `python` is another 3.14 patch than the pin: what this file needs may only come from the pinned root."""
    monkeypatch.setenv("PYTHS_ORACLE_PYTHON", "python")
    monkeypatch.setenv(O.ORACLES.ORACLE_ROOT_ENV, str(tmp_path))
    assert O.interpreter_candidates("3.14") == [(str(O.ORACLES.cpython_exe(tmp_path, "3.14")),)]
    monkeypatch.setattr(O.conftest, "REQUIRE_ORACLE", True)
    with pytest.raises(pytest.fail.Exception, match="CPython 3.14.7"):
        _oracle("-c", "print(1)")


# ------------------------------------------------------------------------------------------ the rows
def test_the_record_holds_exactly_the_places_that_show_the_library():
    r = _oracle(str(TOOL), "--check")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
    assert f"{len(RECORD['rows'])} rows recorded under {len(RECORD['libraries'])} libraries" in r.stdout


def _differing() -> dict[tuple[str, str], list[str]]:
    return {(i, n): v for i, places in RECORD["rows"].items() for n, v in places.items() if len(set(v)) > 1}


SHOWS = {
    "call": "math.sin(0.5)", "imported": "L(3)", "operator": "2.0 ** 0.5", "int_negative": "3 ** -1", "dunder": "(2.0).__pow__(0.5)",
    "augmented": "aug()", "fraction": "Fraction(1, 3) ** 0.5", "statistics": "statistics.NormalDist().cdf(0.3)",
    "random": "random.Random(1).lognormvariate(0, 1)", "complex": "cmath.sqrt(1+2j)", "abs_complex": "abs(1+2j)",
    "by_name": "getattr(math, 'exp')(1)", "in_text": "f'{math.exp(1)}'", "beside_exact": "(2.0 ** 3, 2.0 ** 0.5)",
    "complex_pow": "(1+2j) ** 0.5", "rpow": "(0.5).__rpow__(2.0)",
}
HIDES = {
    "exact_pow": "2.0 ** 3", "exact_root": "4 ** 0.5", "nan_pow_0": "float('nan') ** 0", "one_pow_nan": "1.0 ** float('nan')",
    "sqrt": "math.sqrt(2)", "log2_exact": "math.log2(8)", "log10_big": "math.log10(10 ** 400)", "hypot": "math.hypot(3.3, 4)",
    "plus": "0.1 + 0.2", "cos_0": "math.cos(0)", "rounded": "f'{math.exp(1):.3f}'", "shown_as_itself": "(math.sin, math.sin.__name__)",
    "abs_exact": "abs(1.5+2j)", "complex_root_exact": "cmath.sqrt(-4+0j)", "complex_int_pow": "(1.5+2.5j) ** 3",
    "complex_root_pow": "(4+0j) ** 0.5", "own_pow_pair": "P() ** 2",
}
SETUP = ("import cmath, math, random, statistics\nfrom fractions import Fraction\nfrom math import log as L\n"
         "def aug():\n    x = 2.0\n    x **= 0.5\n    return x\n"
         "class P:\n    def __pow__(self, o):\n        return (2.5, o)")


def _rows(exprs: dict) -> list[dict]:
    return [{"id": k, "_setup": SETUP, "expr": e} for k, e in exprs.items()]


def _tree(tmp: Path, rows: list[dict], *mutant: str, kept: str = "{}", record: dict | None = None) -> Path:
    """The shipped tool beside a small corpus and record, with one text replaced; its list of `_xfail` rows is its own."""
    d = tmp / "differential"
    (d / "corpus.d").mkdir(parents=True)
    src = TOOL.read_text(encoding="utf-8")
    src, n = re.subn(r"^XFAIL_KEPT = \{\n.*?^\}\n", f"XFAIL_KEPT = {kept}\n", src, flags=re.M | re.S)
    assert n == 1
    if mutant:
        assert src.count(mutant[0]) == 1, f"re-aim the mutant: {mutant[0]!r}"
        src = src.replace(*mutant)
    (d / TOOL.name).write_text(src, encoding="utf-8")
    (d / "cpython_corpus.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    if record is not None:
        (d / "host_libm.json").write_text(json.dumps(record), encoding="utf-8")
    return d / TOOL.name


def test_a_row_is_recorded_when_and_only_when_it_shows_a_last_digit(tmp_path):
    tool = _tree(tmp_path, _rows({**SHOWS, **HIDES}))
    r = _oracle(str(tool), "--check")
    assert r.returncode == 1 and set(re.findall(r"RED: (\w+): shows a last digit", r.stdout)) == set(SHOWS), r.stdout + r.stderr
    r = _oracle(str(tool), "--write")
    assert r.returncode == 0, r.stdout + r.stderr
    r = _oracle(str(tool), "--check")
    assert r.returncode == 0 and f"{len(SHOWS)} rows recorded under 1 libraries" in r.stdout, r.stdout + r.stderr
    record = json.loads((tool.parent / "host_libm.json").read_text(encoding="utf-8"))
    assert set(record["rows"]) == set(SHOWS)
    assert list(record["rows"]["beside_exact"]) == ["1"]        # (2.0 ** 3, 2.0 ** 0.5): the exact result is no place


SINE = {"id": "r", "_setup": "import math", "expr": "math.sin(0.5)"}
OTHER = "another library"      # a second column, so that the check has something to compare on a host it does not know
OK = {"libraries": [OTHER], "rows": {"r": {"0": ["0.479425538604203"]}}}
NONE = {"libraries": [OTHER], "rows": {}}
# fault -> (the row, the record, XFAIL_KEPT, what the tool says, (the check, what is left without it))
FAULTS = {
    "not-recorded": (SINE, NONE, "{}", "is not recorded", ("sorted(shown.keys() - rows.keys())", "()")),
    "recorded-without-need": ({**SINE, "expr": "math.sqrt(2)"}, OK, "{}", "shows no last digit", ("sorted(rows.keys() - shown.keys())", "()")),
    "another-place": ({**SINE, "expr": "(0.25, math.sin(0.5))"}, OK, "{}", "recorded at the places 0, the library shows at 1",
                      ("if list(shown[i]) != list(rows[i]):", "if False:")),
    "no-value": (SINE, {**OK, "rows": {"r": {"0": [None]}}}, "{}", "place 0 has no value of another library",
                 ("if len(values) != len(names) or None in values:", "if False:")),
    "another-value-here": (SINE, {"libraries": ["@here"], "rows": {"r": {"0": ["0.47942553860420295"]}}}, "{}", "prints 0.479425538604203 at place 0 here",
                           ("elif here in names and values[names.index(here)] != shown[i][n]:", "elif False:")),
    "xfail-that-may-pass": ({**SINE, "_xfail": "x"}, NONE, "{}", "a host may make it pass", ("sorted(kept - set(XFAIL_KEPT))", "()")),
    "kept-without-need": ({**SINE, "expr": "math.sqrt(2)", "_xfail": "x"}, NONE, '{"r": "x"}', "not such a row any more",
                          ("sorted(set(XFAIL_KEPT) - kept)", "()")),
    "raises": ({**SINE, "expr": "math.exp(1) / 0"}, NONE, "{}", "raises here (ZeroDivisionError", ('if error and "_skip" not in row:', "if False:")),
    "ends-the-process": ({**SINE, "_setup": "import math, os", "expr": "os._exit(3) or math.exp(1)"}, NONE, "{}", "ended the process that ran it (exit 3)",
                         ('f"ended the process that ran it (exit {r.returncode}): {r.stderr[-200:]}"', '""')),
    "more-than-a-digit": ({**SINE, "expr": "math.exp(1) - 2.718281828459045"}, NONE, "{}", "moves more than a last digit of the row",
                          ("if up is None or down is None:", "if up is None or down is None:\n        return {}, ''\n    if False:")),
}


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_each_wrong_record_is_red_and_accepted_without_its_check(tmp_path, fault):
    row, record, kept, says, mutant = FAULTS[fault]
    here = _oracle("-c", f"import runpy; print(runpy.run_path({str(TOOL)!r})['library']())").stdout.strip()
    record = json.loads(json.dumps(record).replace("@here", here))
    r = _oracle(str(_tree(tmp_path / "shipped", [row], kept=kept, record=record)), "--check")
    assert r.returncode == 1 and says in r.stdout, r.stdout + r.stderr
    r = _oracle(str(_tree(tmp_path / "mutant", [row], *mutant, kept=kept, record=record)), "--check")
    assert r.returncode == 0, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------ the comparison (run.mjs)
def _accepts(cases: list[tuple[str, str, str]]) -> list[bool]:
    """run.mjs's own comparison, over the shipped record: is `b` accepted for the row, whose CPython printed `a`."""
    text = (DIFF / "run.mjs").read_text(encoding="utf-8")
    m = re.search(r"^function onlyLibraryValues.*?^\}\n", text, re.M | re.S)
    token = re.search(r"^const FLOAT_TOKEN = .*?;", text, re.M).group(0)
    assert re.search(r"/(.*)/g", token).group(1) == re.search(r'^FLOAT = re.compile\(r"(.*)"\)$', TOOL.read_text(encoding="utf-8"), re.M).group(1)
    code = (token + "\n" + m.group(0) + "const { rows, cases } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));\n"
            "const places = (id) => rows[id] && new Map(Object.entries(rows[id]).filter(([, v]) => new Set(v).size > 1)"
            ".map(([n, v]) => [Number(n), new Set(v)]));\n"
            "console.log(JSON.stringify(cases.map(([id, a, b]) => onlyLibraryValues(places(id), a, b))));")
    r = subprocess.run([gate_node(), "-e", code], input=json.dumps({"rows": RECORD["rows"], "cases": cases}), capture_output=True,
                       text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


FLOAT = re.compile(r"-?(?:\d+\.\d*(?:e[+-]?\d+)?|\d+e[+-]?\d+)")


def _with(text: str, place: int, value: str) -> str:
    at = list(FLOAT.finditer(text))[place]
    return text[:at.start()] + value + text[at.end():]


def test_only_a_recorded_value_at_its_place_is_accepted():
    """Every row of the record, as CPython prints it: at every float of the text the next double up, the next one down and 0.0,
    and at a recorded place the other library's value. Accepted: exactly the last one."""
    corpora = [DIFF / "cpython_corpus.json", *(p for p in (DIFF / "corpus.d").glob("*.json") if p.name != "MANIFEST.json")]
    rows = {r["id"]: r for p in corpora for r in json.loads(p.read_text(encoding="utf-8")) if r["id"] in RECORD["rows"]}
    code = ("import json, sys\nfor r in json.load(sys.stdin):\n    g = {'__name__': '__main__'}\n"
            "    exec(r.get('_setup') or '', g)\n    print(json.dumps(repr(eval(r['expr'], g))))")
    out = _oracle("-c", code, input=json.dumps(list(rows.values())))
    assert out.returncode == 0, out.stderr[-2000:]
    printed = dict(zip(rows, map(json.loads, out.stdout.splitlines()), strict=True))
    differing = _differing()
    cases, want = [], []
    for i, text in printed.items():
        for n, m in enumerate(FLOAT.finditer(text)):
            x = float(m.group())
            for v in {repr(math.nextafter(x, math.inf)), repr(math.nextafter(x, -math.inf)), "0.0"} - {m.group()}:
                values = differing.get((i, str(n)), [])
                cases.append((i, text, _with(text, n, v)))
                want.append(v in values and m.group() in values)
    got = _accepts(cases)
    assert [c for c, g, w in zip(cases, got, want) if g != w] == []
    assert len(cases) > 2 * len(RECORD["rows"])
    # the two changes the tolerance let pass: an exact power read as zero, and an exact 8.0 as its neighbour
    assert _accepts([("pp_dyn_5Em324", printed["pp_dyn_5Em324"], printed["pp_dyn_5Em324"].replace("5e-324", "0.0")),
                     ("crm784_used", printed["crm784_used"], printed["crm784_used"].replace("8.0", "8.000000000000002"))]) == [False, False]
    # every listed pair, whichever library this host has
    pairs = [(i, _with(printed[i], int(n), a), _with(printed[i], int(n), b)) for (i, n), v in differing.items() for a in v for b in v if a != b]
    assert pairs and all(_accepts(pairs))


# ------------------------------------------------------------------------------------------ the C library under `decimal`
def _loads(version: str, source: str) -> subprocess.CompletedProcess:
    """The oracle's module body (its pins and tables, no case) as if `decimal` ran over this libmpdec."""
    code = ("import decimal, sys\ndecimal.__libmpdec_version__ = sys.argv[1]\n"
            "exec(compile(sys.stdin.read(), 'oracle.py', 'exec'), {'__name__': 'pins', '__file__': sys.argv[2]})")
    return _oracle("-c", code, version, str(DIFF / "decimal" / "oracle.py"), input=source)


def test_the_decimal_oracle_runs_over_the_two_compared_libraries_and_no_other():
    src = (DIFF / "decimal" / "oracle.py").read_text(encoding="utf-8")
    pin = "assert C.__libmpdec_version__ in LIBMPDEC"
    assert src.count(pin) == 1
    for version in ("2.5.1", "4.0.0"):
        assert _loads(version, src).returncode == 0, version
    for version in ("2.5.0", "4.0.1", ""):
        r = _loads(version, src)
        assert r.returncode != 0 and f"libmpdec {version} is not one of" in r.stderr, r.stderr
        assert _loads(version, src.replace(pin, "assert True or C")).returncode == 0, version


def test_the_decimal_gate_says_why_its_oracle_did_not_run(tmp_path):
    script = ("const { runDecimalGate } = await import(process.argv[1]);"
              "const execOracle = () => { throw Object.assign(new Error('Command failed: python oracle.py'),"
              " { stderr: Buffer.from('Traceback\\n  File x\\nAssertionError: libmpdec 9 is not one of them\\n') }); };"
              "const r = await runDecimalGate({ execOracle, scratch: process.argv[2] }); console.log(JSON.stringify(r));")
    r = subprocess.run([gate_node(), "--input-type=module", "-e", script, (DIFF / "decimal" / "gate.mjs").as_uri(), str(tmp_path)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got == {"ok": False, "lines": ["[decimal] RED: the CPython oracle did not run: AssertionError: libmpdec 9 is not one of them"]}
