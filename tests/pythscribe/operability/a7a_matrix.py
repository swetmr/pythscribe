"""A.7a O0: THE matrix authority + THE runner (requirements §2, D-1, D-3, D-6; validation V-T1, V-EX1).

One table keyed (adapter, source, workflow, kernel set) over the DERIVED product; one runner; one I3 comparator;
cell verdicts are written ROWS (class 1), never asserts. The runner's exit code is non-zero only on class 2:
totality, record integrity, the I3 silent value mismatch on a lane-`wasm` effective-REQ call (UD-7), and a REF
cell's silent body run once its mechanism exists (UD-10). Controls are FIXTURE runs of `run_matrix`.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ADAPTERS = ("SS", "SB", "GS", "GB")
WORKFLOWS = ("W1", "W2", "W3", "W4")
SOURCES = {"SS": ("none", "PD", "PL", "PA", "AX"), "GS": ("none", "PD", "PL", "PA", "AX"),
           "SB": ("none", "demo", "PD", "PL"), "GB": ("none", "PD", "PL")}
KSETS = {"none": ("KN",), "PD": ("KE", "KR", "KS"), "PL": ("KE", "KR", "KS"), "PA": ("KE", "KS"), "AX": ("KE", "KS"),
         "demo": ("KS",)}


def ksets(adapter: str, source: str) -> tuple:
    ks = KSETS[source]
    return ("KN(float)", "KN(non-float)") if (adapter == "GB" and ks == ("KN",)) else ks


def is_dash(adapter: str, source: str, workflow: str) -> bool:
    """THE one exclusion rule (§2 "—")."""
    return (adapter in ("SB", "GB") and workflow in ("W2", "W4")) or (source == "demo" and workflow != "W1")


def derived_product() -> list:
    return [(a, s, w, k) for a in ADAPTERS for s in SOURCES[a] for k in ksets(a, s) for w in WORKFLOWS]


# The "—" golden list (V-T1 test obligation): derived product minus this == the table's key set.
DASH_GOLDEN = sorted([(a, s, w, k) for (a, s, w, k) in derived_product() if is_dash(a, s, w)])

S = ("S",)  # the 2.7a and 2.7 probes
T = ("T",)  # A.4 MU*, B3 Optional return, A.5


def REQ(): return {"label": "REQ"}
def UNCL(): return {"label": "REQ (unclaimed)"}
def DEP(*p): return {"label": "DEP", "probes": tuple(p)}
def DEFER(ud, what, loud): return {"label": "DEP", "deferred": f"{ud}: {what}", "loudness": loud}
def REF(why): return {"label": "REF", "why": why, "mechanism": "S"}


def _rows():
    """§2's status table, row by row (adapters × source × kernel sets -> per-workflow label)."""
    out = {}

    def put(ads, srcs, ks, per_w):
        for a, s, k in itertools.product(ads, srcs, ks):
            for w, lab in per_w.items():
                out[(a, s, w, k)] = lab

    allw = lambda f: {w: f() for w in WORKFLOWS}
    put(("SS", "GS"), ("none",), ("KN",), allw(REQ))
    put(("SS", "GS"), ("PD", "PL"), ("KE",), allw(lambda: DEP(*S, "M3")))
    put(("SS", "GS"), ("PD",), ("KR",), allw(lambda: DEP(*S, "M4")))
    put(("SS", "GS"), ("PL",), ("KR",), allw(lambda: REF("polars row-wise, UD-10")))
    put(("SS", "GS"), ("PD", "PL"), ("KS",), allw(lambda: DEP(*S, "M3", *T)))
    put(("SS", "GS"), ("PA", "AX"), ("KE", "KS"), allw(lambda: DEFER("UD-4", "Arrow-producer entry", "PA/AX-loud")))
    put(("SB",), ("none",), ("KN",), {"W1": UNCL(), "W3": DEFER("UD-2", "W3 UI half", "W3-UI-loud")})
    put(("SB",), ("demo",), ("KS",), {"W1": DEP("A.7b", "M5b", *T)})
    for a in ("SB", "GB"):
        put((a,), ("PD",), ("KE", "KR", "KS"), {w: DEFER("UD-2", "browser frames", "browser-frames-loud") for w in ("W1", "W3")})
        put((a,), ("PL",), ("KE", "KS"), {w: DEFER("UD-2", "browser frames", "browser-frames-loud") for w in ("W1", "W3")})
        put((a,), ("PL",), ("KR",), {w: REF("UD-10; V-K1 server-side SPOT") for w in ("W1", "W3")})
    put(("GB",), ("none",), ("KN(float)",), {"W1": UNCL(), "W3": DEFER("UD-2", "W3 UI half", "W3-UI-loud")})
    put(("GB",), ("none",), ("KN(non-float)",), {w: DEFER("UD-2", "GB non-float returns", "gb-nonfloat-loud") for w in ("W1", "W3")})
    return out


TABLE = _rows()

PHRASES = {  # I8 (UD-9): each phrase's cell set is the full derived product of its scope
    "server-side on Streamlit and Gradio": [(a, "none", w, "KN") for a in ("SS", "GS") for w in WORKFLOWS],
    "with pandas and polars DataFrames": [(a, s, w, k) for a in ("SS", "GS") for w in WORKFLOWS
                                          for (s, k) in (("PD", "KE"), ("PD", "KR"), ("PL", "KE"))],
    "string-cleaning kernels on pandas and polars columns": [(a, s, w, "KS") for a in ("SS", "GS") for s in ("PD", "PL") for w in WORKFLOWS],
    "any agent framework that calls Python functions": [(a, "none", w, "KN") for a in ("SS", "GS") for w in ("W2", "W3", "W4")],
    "in-tab for the cleaning demo": [("SB", "demo", "W1", "KS")],
}


def table_errors(table: dict, dash: list = DASH_GOLDEN, phrases: dict = PHRASES) -> list:
    """V-T1 (class 2): exactly one valid label per cell; total over the derived product minus the exact "—" set;
    deferred cells name a loudness assertion; no deferred/REF/unclaimed cell in a phrase set."""
    errs = []
    if sorted(dash) != DASH_GOLDEN:
        errs.append("dash set differs from the derived exclusion rule")
    want = set(derived_product()) - set(dash)
    have = set(table)
    errs += [f"missing cell {c}" for c in sorted(want - have)]
    errs += [f"cell outside the derived product or marked '—' {c}" for c in sorted(have - want)]
    for c, lab in table.items():
        if not isinstance(lab, dict) or lab.get("label") not in (*REQ_STATUSES, "DEP", "REF"):
            errs.append(f"{c}: not exactly one valid status ({lab!r})")
            continue
        if lab["label"] == "DEP" and ("deferred" in lab) == ("probes" in lab):
            errs.append(f"{c}: DEP must name probes XOR a deferral")
        if "deferred" in lab and not lab.get("loudness"):
            errs.append(f"{c}: deferred cell with no loudness assertion")
    for ph, cells in phrases.items():
        for c in cells:
            lab = table.get(c, {})
            if "deferred" in lab or lab.get("label") in ("REF", "REQ (unclaimed)"):
                errs.append(f"phrase {ph!r} holds {lab.get('label')}/{lab.get('deferred', '')} cell {c}")
    return errs


# ---------------------------------------------------------------------------------------------- probes (D-3)
def _probe_S() -> bool:
    try:
        from pythscribe.runtime import abi  # noqa: F401
        from pythscribe import data
        return hasattr(data, "_admit")  # spine 2.7: the one call boundary
    except Exception:
        return False


def _probe_wasm_attr(attr: str) -> Callable[[], bool]:
    def p() -> bool:
        from pythscribe import wasm
        return hasattr(wasm, attr)
    return p


PROBES: dict = {"S": _probe_S, "M3": _probe_wasm_attr("__pandas_udf__"), "M4": _probe_wasm_attr("__pandas_apply__"),
                "T": lambda: False, "A.7b": lambda: False, "M5b": lambda: False}


REQ_STATUSES = ("REQ", "REQ (unclaimed)")


def is_effective_req(status: str) -> bool:
    """THE one effective-REQ predicate (§2, UD-7): `REQ (unclaimed)` is REQ for every gate; "unclaimed"
    only keeps the cell out of every phrase set (V-T1). Every REQ test in this module goes through here."""
    return status in REQ_STATUSES


def effective(lab: dict, probes: dict) -> tuple:
    """(effective status, stale?) -- all-of; deferred never auto-promotes."""
    if lab["label"] != "DEP" or "deferred" in lab:
        return lab["label"], False
    ok = all(probes[p]() for p in lab["probes"])
    return ("REQ", True) if ok else ("DEP", False)


# ---------------------------------------------------------------------------------------------- I3 comparator
def outcome(fn, *args) -> tuple:
    try:
        return ("ok", fn(*args))
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e))


def same(k: tuple, o: tuple) -> bool:
    if k[0] != o[0]:
        return False
    if k[0] == "raise":
        return k[1] is o[1]
    return type(k[1]) is type(o[1]) and repr(k[1]) == repr(o[1])


def silent(k: tuple, o: tuple) -> bool:
    """THE UD-7 predicate: kernel returned normally AND (oracle raised OR type/repr differs)."""
    return k[0] == "ok" and (o[0] == "raise" or not same(k, o))


# ---------------------------------------------------------------------------------------------- record checks (I2)
def record_inconsistent(rec: dict) -> str | None:
    """V-M2 self-consistency (class 2)."""
    if rec["lane"] == "wasm" and rec["python_body_delta"] != 0:
        return "lane wasm with python_body_delta != 0"
    if rec["lane"] == "python-fallback" and rec["python_body_delta"] < 1:
        return "lane python-fallback with python_body_delta < 1"
    if rec["lane"] == "wasm" and not rec.get("module_sha256"):
        return "lane wasm with no module sha256"
    return None


def record_red(rec: dict, want_key: tuple | None, want_sha: str | None) -> str | None:
    """V-M1 (class 1): the record proves resolution, never behaviour."""
    if rec["lane"] != "wasm":
        return f"lane {rec['lane']} (reason {rec['reason']})"
    if want_key is not None and tuple(rec["spec_key"] or ()) != tuple(want_key):
        return f"spec key {rec['spec_key']} != cell key {want_key}"
    if want_sha is not None and rec["module_sha256"] != want_sha:
        return "module sha256 != the resolved artifact's"
    return None


# ---------------------------------------------------------------------------------------------- rows
ROW_KINDS = ("verdict", "dep", "deferred", "ref", "not-evaluable", "stale-dep-label")
ROW_FIELDS = ("schema", "cell", "static_label", "effective", "kind", "verdict", "profile", "baseline_sha", "run_id", "detail")


def _git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30,
                              cwd=Path(__file__).parent).stdout.strip() or None
    except Exception:
        return None


def read_profile() -> str:
    """D5's release-profile switch is unbuilt (requirements §6: O5 waits on it); until it exists every run is `dev`.
    Never a runner flag."""
    return "dev"


def validate_row(row: dict, table: dict) -> list:
    """The hard evidence-row validator (class 2): schema, kinds, and `not-evaluable` only on a REF cell whose
    mechanism does not exist yet."""
    errs = []
    if tuple(sorted(row)) != tuple(sorted(ROW_FIELDS)):
        errs.append(f"row fields {sorted(row)}")
    if row.get("kind") not in ROW_KINDS:
        errs.append(f"row kind {row.get('kind')!r}")
    if row.get("profile") not in ("dev", "release"):
        errs.append("profile")
    if row.get("profile") == "release" and not (isinstance(row.get("baseline_sha"), str) and len(row["baseline_sha"]) == 40):
        errs.append("release row without a 40-hex baseline sha")
    if row.get("kind") == "not-evaluable":
        lab = table.get(tuple(row["cell"]), {})
        if lab.get("label") != "REF" or PROBES[lab.get("mechanism", "S")]():
            errs.append(f"not-evaluable on a cell whose mechanism exists (or a non-REF cell) {row['cell']}")
    if row.get("kind") == "verdict" and row.get("verdict") not in ("GREEN", "RED"):
        errs.append("verdict")
    return errs


@dataclass
class Call:
    args: tuple
    kernel: tuple   # outcome()
    oracle: tuple   # outcome()
    rec: dict | None
    want_key: tuple | None = None
    want_sha: str | None = None
    kernel_id: str | None = None  # the called kernel's `module.qualname`: the record must be ITS record (S5)


@dataclass
class RunResult:
    rows: list = field(default_factory=list)
    hard: list = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if self.hard else 0


class MissingDependency(Exception):
    pass


def run_matrix(table: dict, evaluators: dict, probes: dict | None = None, dash: list = DASH_GOLDEN,
               phrases: dict = PHRASES, out: Path | None = None) -> RunResult:
    """THE runner. `evaluators[cell]()` -> list[Call] (or raises MissingDependency). Class 1 -> rows only."""
    probes = probes or PROBES
    res = RunResult()
    res.hard += [f"V-T1: {e}" for e in table_errors(table, dash, phrases)]
    run_id, base, prof = uuid.uuid4().hex, _git_head(), read_profile()

    def row(cell, lab, eff, kind, verdict=None, **detail):
        r = {"schema": "a7a.verdict/1", "cell": list(cell), "static_label": lab["label"] + (f"({','.join(lab['probes'])})" if "probes" in lab else ""),
             "effective": eff, "kind": kind, "verdict": verdict, "profile": prof, "baseline_sha": base, "run_id": run_id,
             "detail": detail}
        res.rows.append(r)

    for cell in sorted(table):
        lab = table[cell]
        eff, stale = effective(lab, probes)
        if stale:
            row(cell, lab, eff, "stale-dep-label", None, note="all probes pass; static label still DEP")
        if lab["label"] == "REF":
            if not probes[lab["mechanism"]]():
                row(cell, lab, "REF", "not-evaluable", None, why=lab["why"])
                continue
            # mechanism exists: V-K1 (O2) evaluates it; an evaluator-less REF cell after S is a class 2 failure
            if cell not in evaluators:
                res.hard.append(f"V-K1: REF cell {cell} unasserted after its mechanism exists")
                continue
        if eff == "DEP":
            row(cell, lab, eff, "deferred" if "deferred" in lab else "dep", None,
                **({"deferred": lab["deferred"], "loudness": lab.get("loudness")} if "deferred" in lab else {"probes": list(lab["probes"])}))
            continue
        if cell not in evaluators:
            row(cell, lab, eff, "verdict", "RED", why="no evaluator for this cell")
            continue
        try:
            got = evaluators[cell]()
        except MissingDependency as e:
            row(cell, lab, eff, "verdict", "RED", why=f"missing-dependency: {e}")
            continue
        calls, reds = got if isinstance(got, tuple) else (got, [])
        reds = list(reds)
        for c in calls:
            if c.rec is not None and (bad := record_inconsistent(c.rec)):
                res.hard.append(f"V-M2 record integrity {cell} {c.args}: {bad}")
            lane_wasm = c.rec is not None and c.rec["lane"] == "wasm"
            if c.rec is not None and c.kernel_id is not None and c.rec.get("kernel") != c.kernel_id:
                res.hard.append(f"I2 record of another kernel {cell} {c.args}: {c.rec.get('kernel')} != {c.kernel_id} (stale/inherited)")
            if lane_wasm and is_effective_req(eff) and silent(c.kernel, c.oracle):
                res.hard.append(f"UD-7 silent value mismatch {cell} {c.args}: {c.kernel} vs oracle {c.oracle}")
            elif not same(c.kernel, c.oracle):
                reds.append(f"I3 loud divergence {c.args}: {c.kernel} vs {c.oracle}")
            if c.rec is None:
                reds.append(f"no record for {c.args}")
            elif (why := record_red(c.rec, c.want_key, c.want_sha)):
                reds.append(f"I2 {c.args}: {why}")
        row(cell, lab, eff, "verdict", "RED" if reds else "GREEN", calls=len(calls), reds=reds[:5])
    for r in res.rows:
        res.hard += [f"evidence validator {r['cell']}: {e}" for e in validate_row(r, table)]
    if out is not None:
        out.write_text("".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in res.rows), encoding="utf-8")
    return res


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
