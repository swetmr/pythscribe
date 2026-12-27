"""G3 M0 (PLAN_wasm_gate_g3 §4 M0): the ONE authority for a RED row's G3 class set, its
`cell_kind` and the M0 gates over a wasm_net run.

    python g3_classes.py <report.json> [--md G3_SILENT.md]   -> regenerate G3_SILENT.md + the M0 exit
    (wasm_net.py imports `g3_rows` for --update-baseline and `gate` for every ratchet run)

* class set (§1): each RED row carries every root class its mismatch notes / row shape show
  (C1..C14, C12-JS); a row not in a G3 class carries its baseline owner tag (`tag:<owner>`).
* `cell_kind` (M0 (4)): `boundary` = a glue/shim/pip marshal defect (C1, C2, C9, and C3 when the
  glue's WASM arm produced it: a returned brand-only box) -- closed only at the marshal authority,
  by a `fnshape:` refusal, or release-blocking; `construct` = an op-table cell (D5-quarantinable
  iff its JS fallback is GREEN, Q4).
* executing arm (M0 (3), N5): `Row.exec` (wasm_net.exec_arm), never inferred from the lane name.

Gates (`gate`, run by every wasm_net ratchet; each has a paired RED control in
`test_g3_m0_controls.py`): ATTRIBUTION (every RED arm names the arm that executed it), SEVERITY
DRILL (a missing raise is SILENT, never LOUD), V8 (a quarantine only closes a construct row whose
JS arm is GREEN; a `fnshape:` closure only holds while the net's own admission refuses the shape).
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
G3_MD = HERE / "G3_SILENT.md"
SILENT = ("SILENT-VALUE", "SILENT-MISSING-RAISE")
REFUSED_STATUSES = ("refused(expected)", "refused(acceptable)", "refused(pip)", "REFUSED", "compile-fail")
CMP_OPS = ("dom_eq", "dom_ne", "dom_lt", "dom_le", "dom_gt", "dom_ge")
BOUNDARY_CLASSES = {"C1", "C2", "C9"}


def _get(r, k, default=None):
    return r.get(k, default) if isinstance(r, dict) else getattr(r, k, default)


def severity(notes: list[str]) -> str:
    import wasm_net
    return wasm_net.d3_severity(notes)


def classes_of(r, tag: str | None = None) -> list[str]:
    """The G3 root-class SET of one RED row (rules over the row id and its FULL note set)."""
    rid, notes = _get(r, "id"), _get(r, "notes") or []
    mod, fn = rid.split("::")[0], rid.split("::")[-1]
    text = "\n".join(notes)
    sev = severity(notes)
    out: set[str] = set()
    if fn.startswith("r_is") or mod in ("dom_is", "dom_is_not", "dom_isnot"):
        out.add("C13")
    if mod == "dom_pow":
        if fn.startswith("p_plain_int_int"):
            out.add("C14")
        if "value " in text:
            out.add("C4")
        if re.search(r"err\([^)]*\) != ok\(|kind ", text):
            out.add("C5")
    if fn.startswith("m_"):
        out.add("C6")
    if fn.startswith("rng_"):
        out.add("C7")
    if mod == "dom_mul" and "_list_" in fn:
        out.add("C8")
    if fn.startswith("r_alias") or fn in ("alias_eq", "swap_first"):
        out.add("C9")
    if (mod in CMP_OPS and "_list_" in fn) or mod.startswith("listcmp"):
        out.add("C10")
    if fn == "agg_sum":
        out.add("C11")
    if mod == "dom_div" and fn.endswith("_int_int"):
        out.add("C12")
    if mod in ("dom_floordiv", "dom_mod") and "float" in fn and ("0000000000000080" in text or "-0.0" in text):
        out.add("C12-JS")
    if "lists-after" in text and re.search(r"'int:-?\d+'", text) and re.search(r"lists-after \{[^}]*'[0-9a-f]{16}'", text):
        out.add("C1")
    st = _get(r, "state") or {}
    if fn.startswith("c_arg_") and (st.get("glue") or {}).get("status") == "RED"             and (st.get("js") or {}).get("status") == "ok" and "value " in text:
        out.add("C2")  # a glue-only value defect at the argument boundary (the js reference is right)
    if mod in ("dom_and", "dom_or") and "float" in fn and ("-0.0" in text or "0000000000000080" in text):
        out.add("C3")
    red_arms = {a for a, c in (_get(r, "state") or {}).items() if c.get("status") in ("RED", "REFUSED", "compile-fail", "arm-failed", "missing")}
    if not out and red_arms == {"js"} and mod in ("dom_bitand", "dom_bitor", "dom_bitxor"):
        out.add("J1")  # bool & | ^ bool -> int on the plain-JS arm (NEW-B; a Q4 input)
    if not out and red_arms == {"js"} and mod in ("dom_eq", "dom_ne") and "_list_" not in fn:
        out.add("J3")  # True == 1 -> False on the plain-JS arm (NEW-B; a Q4 input)
    if not out and red_arms == {"pip"} and sev == "LOUD":
        out.add("PIP-LOUD")  # pip-only kind / int-range rows (#508 / contract-E.16): not SILENT, stay pinned
    if not out:
        out.add(f"tag:{tag or 'UNTAGGED'}")
    return sorted(out)


def cell_kind(classes: list[str], execs: dict) -> str:
    if BOUNDARY_CLASSES & set(classes):
        return "boundary"
    if "C3" in classes and "wasm" in (execs or {}).get("glue", []):
        return "boundary"  # a brand-only float box returned through the shipped glue (#575)
    if any(c.startswith("tag:#493a-M2") for c in classes):
        return "boundary"
    return "construct"


def g3_rows(rows, tags: dict) -> dict:
    """The baseline `g3` map: every RED row -> severity, class set, cell_kind, executing arms."""
    out = {}
    for r in rows:
        if not _get(r, "red"):
            continue
        rid = _get(r, "id")
        cl = classes_of(r, tags.get(rid))
        ex = _get(r, "exec") or {}
        out[rid] = {"severity": severity(_get(r, "notes") or []), "classes": cl,
                    "cell_kind": cell_kind(cl, ex), "exec": ex}
    return dict(sorted(out.items()))


# ---------------------------------------------------------------------------------------- gates


def attribution_check(rows) -> list[str]:
    """Every RED arm of every RED row names the arm(s) that executed it (M0 (3))."""
    bad = []
    for r in rows:
        if not _get(r, "red"):
            continue
        st, ex = _get(r, "state") or {}, _get(r, "exec") or {}
        for arm, cell in st.items():
            if cell.get("status") in ("RED", "REFUSED", "compile-fail", "arm-failed", "missing") and not ex.get(arm):
                bad.append(f"{_get(r, 'id')}[{arm}]")
    return [f"ATTRIBUTION — {len(bad)} RED arm(s) without an executing arm: {bad[:20]}"] if bad else []


def severity_drill(rows, classify=None) -> list[str]:
    """A missing raise (`err(X) != ok(v)`) is SILENT, a value note is SILENT-VALUE (F2(b))."""
    classify = classify or severity
    bad = []
    for r in rows:
        if not _get(r, "red"):
            continue
        notes = _get(r, "notes") or []
        got = classify(notes)
        if any(("value " in n and " != " in n) or "lists-after" in n for n in notes):
            if got != "SILENT-VALUE":
                bad.append(f"{_get(r, 'id')}: value note classed {got}")
        elif any(re.search(r"err\([^)]*\) != ok\(", n) for n in notes) and got not in SILENT:
            bad.append(f"{_get(r, 'id')}: missing raise classed {got}")
    return [f"SEVERITY — {len(bad)} row(s) mis-classified: {bad[:20]}"] if bad else []


def v8_check(rows, quarantine: dict, g3: dict) -> list[str]:
    """V8 (§4 M0 (4)): `quarantine` maps a row id to `construct` (refuse the op cell at release) or
    `fnshape:<shape>` (refuse every export of that shape at release). A construct quarantine on a
    `boundary` row, or on a row whose `js` arm is RED (Q4), is RED; a `fnshape:` closure holds
    only while the net's own admission (the direct arm, the compiler's verdict) refuses the row."""
    by_id = {_get(r, "id"): r for r in rows}
    bad = []
    for rid, how in sorted(quarantine.items()):
        r = by_id.get(rid)
        if r is None:
            bad.append(f"{rid}: quarantined but not in the run")
            continue
        kind = (g3.get(rid) or {}).get("cell_kind", "construct")
        st = _get(r, "state") or {}
        if how == "construct":
            if kind == "boundary":
                bad.append(f"{rid}: a boundary row cannot be closed by a construct quarantine")
            if (st.get("js") or {}).get("status") in ("RED", "arm-failed", "missing", "compile-fail"):
                bad.append(f"{rid}: quarantined while its JS fallback arm is RED (Q4)")
        elif how.startswith("fnshape:"):
            if (st.get("direct") or {}).get("status") not in REFUSED_STATUSES:
                bad.append(f"{rid}: `{how}` but the shape is still admitted (direct={st.get('direct')})")
        else:
            bad.append(f"{rid}: unknown quarantine form {how!r}")
    return [f"V8 — {len(bad)} invalid closure(s): {bad[:20]}"] if bad else []


def g3_drift(rows, base: dict) -> list[str]:
    """#597 (S-C/S-D): the run's attribution and severity must equal the PINNED `g3` for every row RED in both (a
    re-pin writes both from one run). A load-induced hang that turns a SILENT-VALUE row LOUD, or moves its executing
    arm to `watchdog`, is RED here even when the arm's status and mismatch count are unchanged."""
    pinned = base.get("g3", {})
    now = g3_rows(rows, base.get("tags", {}))
    bad = [f"{rid}: severity {pinned[rid]['severity']} -> {v['severity']}" if v["severity"] != pinned[rid]["severity"]
           else f"{rid}: exec {pinned[rid]['exec']} -> {v['exec']}"
           for rid, v in sorted(now.items()) if rid in pinned
           and (v["severity"] != pinned[rid]["severity"] or v["exec"] != pinned[rid]["exec"])]
    return [f"G3 DRIFT — {len(bad)} row(s) whose severity / executing arm differ from the pinned g3: {bad[:20]}"] if bad else []


_MD_ROW = re.compile(r"^\| `([^`]+)` \| ([^|]+) \| ([^|]*) \| ([^|]+) \| ([^|]*) \|")


def md_table(md: str) -> dict:
    """The RED-row table of a G3_SILENT.md: {row: {severity, classes, cell_kind, exec}} (exec as write_md spells it)."""
    out = {}
    sect = md.split("## RED rows", 1)[1].split("\n## ", 1)[0] if "## RED rows" in md else ""
    for ln in sect.splitlines():
        m = _MD_ROW.match(ln)
        if m:
            out[m.group(1)] = {"severity": m.group(2).strip(), "classes": m.group(3).strip(),
                               "cell_kind": m.group(4).strip(), "exec": m.group(5).strip()}
    return out


def _md_cells(v: dict) -> dict:
    return {"severity": v["severity"], "classes": ", ".join(v["classes"]), "cell_kind": v["cell_kind"],
            "exec": "; ".join(f"{a}:{'+'.join(e)}" for a, e in sorted(v["exec"].items()))}


def md_drift(base: dict, md_text: str | None) -> list[str]:
    """#597 (S-C): G3_SILENT.md and baseline.json's `g3` must come from ONE report: same RED rows, same severity /
    classes / cell_kind / exec per row."""
    if md_text is None:
        return ["G3 MD — G3_SILENT.md is missing (re-pin with --update-baseline, which writes it from the same run)"]
    table, pinned = md_table(md_text), {rid: _md_cells(v) for rid, v in base.get("g3", {}).items()}
    if not table:
        return ["G3 MD — G3_SILENT.md has no RED-row table (a vacuous md would agree with anything)"] if pinned else []
    bad = sorted(set(table) ^ set(pinned))
    bad = [f"{rid}: {'only in G3_SILENT.md' if rid in table else 'only in baseline g3'}" for rid in bad]
    bad += [f"{rid}: md {table[rid]} != baseline {pinned[rid]}" for rid in sorted(set(table) & set(pinned))
            if table[rid] != pinned[rid]]
    return [f"G3 MD — G3_SILENT.md and baseline.json g3 come from different reports ({len(table)} vs {len(pinned)} RED rows; "
            f"{len(bad)} difference(s)): {bad[:12]} -- re-pin with --update-baseline (it writes both)"] if bad else []


def gate(rows, base: dict, md_text: str | None = ...) -> list[str]:
    g3 = g3_rows(rows, base.get("tags", {}))
    if md_text is ...:
        md_text = G3_MD.read_text(encoding="utf-8") if G3_MD.is_file() else None
    return (attribution_check(rows) + severity_drill(rows) + v8_check(rows, base.get("quarantine", {}), g3)
            + g3_drift(rows, base) + md_drift(base, md_text))


# ---------------------------------------------------------------------------------------- M0 exit


def m0_exit(rows, tags: dict) -> list[tuple[str, bool, str]]:
    """The M0 exit clauses (§4), each evaluated over the run: (clause, holds, evidence)."""
    by_id = {_get(r, "id"): r for r in rows}
    out = []
    pp = by_id.get("dom_pow::p_plain_float_float")
    note = [n for n in (_get(pp, "notes") or []) if "2.5, 2.5" in n and "value " in n] if pp else []
    out.append(("the plain `**` row shows the `2.5**2.5` value note", bool(note), (note or ["(none)"])[0][:160]))
    mr = [r for r in rows if _get(r, "red") and any(re.search(r"err\([^)]*\) != ok\(", n) for n in _get(r, "notes") or [])]
    bad = [_get(r, "id") for r in mr if severity(_get(r, "notes")) not in SILENT]
    out.append(("every `err(X) != ok(v)` row is SILENT", not bad, f"{len(mr)} rows, {len(bad)} not SILENT {bad[:5]}"))
    ao = [r for rid, r in by_id.items() if rid.split("::")[0] in ("dom_and", "dom_or") and "::p_plain_" in rid]
    import domain_gen
    mixed = [r for r in ao if not domain_gen.logic_admits(*domain_gen.plain_types(_get(r, "id")))]
    notref = [_get(r, "id") for r in mixed if (_get(r, "state") or {}).get("direct", {}).get("status") != "refused(expected)"]
    out.append(("every Mixed and/or `p_plain` row is refused by design", bool(mixed) and not notref,
                f"{len(mixed)} Mixed rows, {len(notref)} not refused(expected) {notref[:5]}"))
    g3 = g3_rows(rows, tags)
    m2 = [rid for rid, v in g3.items() if {"C1", "C2", "C12-JS"} & set(v["classes"])]
    untagged = [rid for rid in m2 if tags.get(rid) != "#493a-M2"]
    # computed (S5): a surviving C1/C2/C12-JS row is RED, so it is listed below; it holds only if
    # every such row carries the `#493a-M2` tag in the baseline
    out.append(("every C1/C2/C12-JS row is GREEN or listed and tagged `#493a-M2`", not untagged,
                f"{len(m2)} surviving rows (listed below; tag in baseline: {len(m2) - len(untagged)} `#493a-M2`, "
                f"{len(untagged)} untagged {untagged[:5]})"))
    red = [r for r in rows if _get(r, "red")]
    noattr = attribution_check(rows)
    out.append(("every RED row has a `cell_kind` and an executing arm", all(_get(r, "id") in g3 for r in red) and not noattr,
                f"{len(red)} RED rows, {len(g3)} classified; attribution problems: {noattr or 'none'}"))
    return out


def write_md(rep: dict, tags: dict, path: Path) -> None:
    rows = rep["rows"]
    g3 = g3_rows(rows, tags)
    sev = Counter(v["severity"] for v in g3.values())
    kinds = Counter(v["cell_kind"] for v in g3.values())
    cls = Counter(c for v in g3.values() for c in v["classes"])
    ex = Counter(a for v in g3.values() for arms in v["exec"].values() for a in arms)
    L = [f"# G3_SILENT — the RED rows by G3 class (wasm_net @ {rep.get('git')}, {rep.get('pyths')})", "",
         "Generated by `g3_classes.py <report> --md` (G3 M0, PLAN_wasm_gate_g3 §4). Severity from the FULL note set: "
         "SILENT-VALUE (a value differs, no error), SILENT-MISSING-RAISE (CPython raises, the target returns a value), "
         "LOUD (extra raise / kind / hang / structural). `cell_kind`: boundary (marshal authority) or construct "
         "(op cell). `exec`: the arm that PRODUCED each RED arm's mismatches (`wasm`, `twin`, `plain-js`, `cpython`).", "",
         f"- RED rows: {len(g3)} — " + ", ".join(f"{k} {v}" for k, v in sorted(sev.items())),
         "- cell_kind: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())),
         "- executing arms (row x arm): " + ", ".join(f"{k} {v}" for k, v in sorted(ex.items())),
         "- classes: " + ", ".join(f"{k} {v}" for k, v in sorted(cls.items())), "",
         "## M0 exit", "", "| clause | holds | evidence |", "|---|---|---|"]
    for c, ok, ev in m0_exit(rows, tags):
        L.append(f"| {c} | {'yes' if ok else 'NO'} | {ev.replace('|', '/')} |")
    order = {"SILENT-VALUE": 0, "SILENT-MISSING-RAISE": 1, "LOUD": 2, "UNCLASSIFIED": 3}
    L += ["", "## RED rows (SILENT first)", "", "| row | severity | classes | cell_kind | exec | tag | first note |", "|---|---|---|---|---|---|---|"]
    by_id = {r["id"]: r for r in rows}
    for rid, v in sorted(g3.items(), key=lambda kv: (order.get(kv[1]["severity"], 9), kv[0])):
        n = (by_id[rid]["notes"] or [""])[0][:110].replace("|", "/")
        exs = "; ".join(f"{a}:{'+'.join(e)}" for a, e in sorted(v["exec"].items()))
        L.append(f"| `{rid}` | {v['severity']} | {', '.join(v['classes'])} | {v['cell_kind']} | {exs} | {tags.get(rid, '')} | {n} |")
    # G3 M0 (6) / Q1: the oracle answers `**` / math.pow / exp / log with the CR reference; the host
    # CPython value is KEPT here wherever it differs (the R6 column), never silently dropped
    r6 = [(r["id"], r.get("r6") or {}) for r in rows if r.get("r6")]
    L += ["", "## R6 — the host-CPython column (Q1)", "",
          "The oracle's value for `**` / `math.pow` / `exp` / `log` is the correctly-rounded (CR) reference; each call "
          "below is one where the host CPython (`" + str(rep.get("oracle") or "the wasm_net oracle interpreter") + "`, its libm) returned "
          "different bits. `WASM_NET_ORACLE=host` restores the host value (the paired control).", "",
          f"- rows with an R6 column: {len(r6)}; calls: {sum(len(c) for _, c in r6)}", "",
          "| row | call | host-CPython bits |", "|---|---|---|"]
    for rid, calls in sorted(r6):
        for i, bits in sorted(calls.items(), key=lambda kv: int(kv[0])):
            L.append(f"| `{rid}` | #{i} | {', '.join(bits)} |")
    path.write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    rep = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    base = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    out = Path(sys.argv[sys.argv.index("--md") + 1]) if "--md" in sys.argv else G3_MD
    write_md(rep, base.get("tags", {}), out)
    for c, ok, ev in m0_exit(rep["rows"], base.get("tags", {})):
        print(f"[g3] {'OK  ' if ok else 'FAIL'} {c}: {ev}")
    # #597 (S-C): a md written from a report OTHER than the one the baseline was pinned from is refused loudly
    drift = md_drift(base, out.read_text(encoding="utf-8"))
    for d in drift:
        print(f"[g3] FAIL {d}")
    sys.exit(1 if drift else 0)
