"""Renderings of the evidence file (req 6.2; plan 6). A pure function of EVIDENCE and an explicit
evaluation date.

``assurance/REPORT.md`` is rendered whole; ``TRUST.md`` (and any other file) carries
``<!-- evidence:begin <view> -->`` ... ``<!-- evidence:end <view> -->`` regions.
The validator checks both two-sided, so a quoted count cannot drift from the record.

    python -m tools.evidence.render --check  assurance/REPORT.md --check TRUST.md
    python -m tools.evidence.render --update assurance/REPORT.md --update TRUST.md [--as-of YYYY-MM-DD]

Rules: one row per producer x build x subject x path x oracle (the unique summary per
key, req 5.2), never aggregated across corpora; headline = ``diverges_silent``;
waived findings are shown as "k waived" and never subtracted; every cell cites its
record as ``ev:<16 hex>``; the default filter is ``implementation = pythscribe``; an
expected (registry ``subjects``) corpus x path with no summary at a build shows
"no evidence" (N-8); the Status column is ``RED`` only for a deterministic diverging
record, and an advisory record shows ``advisory``, never RED (A5, re-checked by the
validator). ``TRUST.md`` is compared with CRLF normalised to LF (r1 S-3).

Waiver expiry (req 4.3; codex x1 S2): every view states its evaluation date on an ``Evaluated as of:``
line. The date is explicit -- ``--as-of`` or, by default, the newest record's ``date`` (at release
Phase 5b that is the release emission run) -- and never the clock, so a rendering is reproducible.
A waived finding counts as "k waived" while its waiver is active on that date (``core.waiver_active``:
``as_of <= expires``, inclusive) and as "k waiver expired" after; neither is ever subtracted. The
validator re-renders with the date the checked file states, and refuses a date before the newest
record (a rendering cannot pre-date its evidence to keep an expired waiver active).

Views: ``report`` (every producer), ``external-corpora`` (conformance-harness),
``producer:<id>``. An unknown view is an error (fail closed).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from tools.evidence import core

REGION_RE = re.compile(r"<!-- evidence:begin ([a-z0-9:_-]+) -->\n(.*?)<!-- evidence:end \1 -->", re.S)
REGION_OPEN_RE = re.compile(r"<!-- evidence:(begin|end) ([^ ]*) -->")
AS_OF_RE = re.compile(r"^Evaluated as of: ([0-9]{4}-[0-9]{2}-[0-9]{2}|-)$", re.M)
CITE_RE = re.compile(r"\bev:([0-9a-f]+)")
CITE_LEN = 16
MIN_CITE = 12

HEADER = (
    "# Assurance report\n\n"
    "Rendered from `assurance/evidence.jsonl` by `python -m tools.evidence.render`. The validator "
    "checks this file two-sided against the records, so it is never edited by hand. Filter: "
    "implementation = pythscribe. Headline: silent divergences (`diverges_silent`); refused and "
    "inconclusive are coverage counts; waived findings are shown next to the count (\"k waived\" while "
    "a waiver is active on the evaluation date, \"k waiver expired\" after its `expires`) and never "
    "subtracted. \"no evidence\" marks an expected corpus x path with no record at that build. "
    "Status: RED = a deterministic record that diverges; an advisory record shows `advisory` and is "
    "never RED. Independence: the record's own `independence` (`enforced`, `temporal`, `none`), or "
    "`not recorded` when it carries none; it is never inferred, and only `enforced` or `temporal` marks "
    "an independent verdict.\n"
)
COLS = ("Producer", "Build", "Release", "Subject", "Path", "Oracle", "n", "match", "refused",
        "silent", "loud", "inconclusive", "waived", "Independence", "Status", "Record")


class RenderError(ValueError):
    pass


def row_status(r):
    """A5: the rendered status of a summary. An ADVISORY record never renders RED, whatever its
    counts (the validator re-checks every rendering independently: validate.advisory_red_errors)."""
    if r["class"] == "advisory":
        return "advisory"
    return "RED" if r["verdict"] == "diverges" else "GREEN"


def independence_cell(r):
    """D11: the record's own independence, or ``not recorded``. Never inferred: a null is never shown as
    any value, so a pass is never rendered stronger than its separation (the validator re-checks every
    rendering independently: validate.independence_overclaim_errors)."""
    v = core.independence_of(r)
    return v if v is not None else core.NOT_RECORDED


def _cite(rid):
    return "ev:" + rid[4:4 + CITE_LEN]


def default_as_of(records):
    """The default evaluation date: the newest record's ``date`` (None when there are no records)."""
    return max((r["date"] for r in records), default=None)


def waiver_state(records, as_of):
    """{finding id: True if some waiver of it is active on ``as_of``, else False (all expired)}."""
    state = {}
    for w in records:
        if w["record_kind"] == "waiver":
            active = as_of is not None and core.waiver_active(w, as_of)
            for fid in w["waiver"]["waives"]:
                state[fid] = state.get(fid, False) or active
    return state


def waived_cell(findings, state):
    k = sum(1 for f in findings if state.get(f) is True)
    x = sum(1 for f in findings if state.get(f) is False)
    parts = ([f"{k} waived"] if k else []) + ([f"{x} waiver expired"] if x else [])
    return ", ".join(parts) or "0"


def rows(records, reg, producer=None, implementation="pythscribe", as_of=None):
    sums = [r for r in records if r["record_kind"] == "summary"
            and r["subject"]["implementation"]["name"] == implementation]
    state = waiver_state(records, as_of or default_as_of(records))
    builds = sorted({r["subject"]["implementation"]["version"] for r in sums})
    release_of = {}
    for r in sums:
        release_of.setdefault(r["subject"]["implementation"]["version"], r["subject"]["release"])
    out = []
    seen = set()
    for r in sums:
        if producer is not None and r["producer"] != producer:
            continue
        c = r["counts"]
        build = r["subject"]["implementation"]["version"]
        seen.add((r["producer"], build, r["subject"]["id"], r["path"]))
        out.append((r["producer"], build, r["subject"]["release"] or "-", r["subject"]["id"], r["path"],
                    f"{r['oracle']['name']} {r['oracle']['version']}", str(c["n"]), str(c["match"]),
                    str(c["refused"]), str(c["diverges_silent"]), str(c["diverges_loud"]),
                    str(c["inconclusive"]), waived_cell(r["findings"], state), independence_cell(r),
                    row_status(r),
                    _cite(r["record_id"])))
    for pid, e in sorted(reg.producers.items()):
        if producer is not None and pid != producer:
            continue
        for build in builds:
            for s in e.get("subjects", []):
                for path in s["paths"]:
                    if (pid, build, s["id"], path) not in seen:
                        out.append((pid, build, release_of.get(build) or "-", s["id"], path, "-",
                                    "no evidence", "", "", "", "", "", "", "", "", ""))
    return sorted(out)


#: Every character ``str.splitlines`` breaks a line on (the validator reads a rendering with it), which is a
#: superset of GFM's line endings. ``\n``/``\r`` and the C0 separators are already refused in a record by
#: ``core.string_errors``; U+0085, U+2028 and U+2029 are admitted, so the renderer must neutralise them.
_LINE_BREAKS = "".join(map(chr, (0x0A, 0x0D, 0x0B, 0x0C, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)))
_CELL_ESCAPES = {"\\": "\\\\", "|": "\\|", "&": "&amp;", **{c: f"&#x{ord(c):X};" for c in _LINE_BREAKS}}


def cell(s):
    r"""One table cell's source text -- the ONE escaping authority for every rendered cell (#563).

    ``|`` -> ``\|`` (GFM cell content; ``validate._cells`` splits only on UNESCAPED pipes), ``\`` -> ``\\``
    (so a value's own backslash cannot escape the pipe after it), and each line break -> a numeric character
    reference, which GFM decodes back to the character, so the row stays on one line for every reader. ``&``
    -> ``&amp;`` keeps the encoding injective (a literal ``&#x2028;`` is not a U+2028). A row therefore always
    has exactly ``len(COLS)`` cells."""
    return "".join(_CELL_ESCAPES.get(c, c) for c in s)


def table(rs, cols=COLS):
    """The ONE table writer of every view (v1 and v2 columns): every cell through ``cell``."""
    if not rs:
        return "No evidence records yet.\n"
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rs:
        lines.append("| " + " | ".join(cell(c) for c in r) + " |")
    return "\n".join(lines) + "\n"


def view(name, records, reg, as_of=None):
    as_of = as_of or default_as_of(records)
    head = f"Evaluated as of: {as_of or '-'}\n\n"
    if name == "report":
        return head + table(rows(records, reg, as_of=as_of))
    if name == "external-corpora":
        return head + table(rows(records, reg, producer="conformance-harness", as_of=as_of))
    if name.startswith("producer:") and name[len("producer:"):] in reg.producers:
        return head + table(rows(records, reg, producer=name[len("producer:"):], as_of=as_of))
    raise RenderError(f"unknown evidence view {name!r}")


def report(records, reg, as_of=None):
    return HEADER + "\n" + view("report", records, reg, as_of)


def as_of_errors(as_of, records):
    """An explicit evaluation date must be a strict date and not before the newest record."""
    from tools.evidence import schema_subset
    if not schema_subset.date_ok(as_of):
        return [f"evaluation date {as_of!r} is not a YYYY-MM-DD date"]
    newest = default_as_of(records)
    if newest is not None and as_of < newest:
        return [f"evaluated as of {as_of}, before its newest record ({newest}): a rendering cannot pre-date "
                f"its evidence (an expired waiver would read as active)"]
    return []


def require_as_of(as_of, records):
    """The ONE check of an explicit ``--as-of``, for every schema, before anything is rendered or checked: a
    malformed date, or one before the newest record, makes the whole run RED (RenderError)."""
    if as_of is not None:
        errs = as_of_errors(as_of, records)
        if errs:
            raise RenderError(errs[0])


def stated_as_of(text, records, rel):
    """(as_of, errors): the ONE evaluation date a checked file states (req 4.3), or the default when it
    states none (its two-sided check then fails on the missing line)."""
    found = sorted(set(AS_OF_RE.findall(text)))
    if not found:
        return default_as_of(records), []
    if len(found) > 1:
        return None, [f"{rel}: states more than one evaluation date ({', '.join(found)})"]
    if found[0] == "-":
        return default_as_of(records), []
    return found[0], [f"{rel}: {m}" for m in as_of_errors(found[0], records)]


def load(root):
    root = Path(root)
    reg = core.load_registry(root)
    schemas = core.schema_versions(root)
    data = (root / core.EVIDENCE).read_bytes() if (root / core.EVIDENCE).exists() else b""
    errs, records = core.validate_bytes(data, reg, schemas)
    if errs:
        raise RenderError("evidence.jsonl is RED; nothing is rendered: " + errs[0])
    return records, reg


def render_regions(text, records, reg, as_of=None):
    """Return text with every region re-rendered (the only bytes --update rewrites)."""
    def sub(m):
        return (f"<!-- evidence:begin {m.group(1)} -->\n{view(m.group(1), records, reg, as_of)}"
                f"<!-- evidence:end {m.group(1)} -->")
    opens = REGION_OPEN_RE.findall(text)
    if len(opens) != 2 * len(REGION_RE.findall(text)):
        raise RenderError("unbalanced or malformed <!-- evidence:begin/end --> markers")
    return REGION_RE.sub(sub, text)


def citation_errors(text, ids, label):
    errs = []
    hexes = [i[4:] for i in ids]
    for m in CITE_RE.finditer(text):
        h = m.group(1)
        if len(h) < MIN_CITE:
            errs.append(f"{label}: citation ev:{h} is shorter than {MIN_CITE} hex")
            continue
        hits = [x for x in hexes if x.startswith(h)]
        if len(hits) != 1:
            errs.append(f"{label}: citation ev:{h} resolves to {len(hits)} records (must be exactly one)")
    return errs


def _is_report(rel):
    return Path(rel).as_posix() == core.REPORT


def current_text(root, rel, git, env=None):
    """The file's content for the two-sided check, by the ONE comparison authority (``closure.clean_bytes``):
    ``REPORT.md`` (the identity set) byte-exact; ``TRUST.md`` as git stores it (its clean filter: a
    ``core.autocrlf=true`` or ``eol=crlf`` checkout holds it with CRLF, git stores LF, and a line ending git
    adds on checkout is not content). ``git=False`` (the public profile, or a source snapshot with no git work tree:
    no git call): CRLF read as LF. ``git`` is the entrypoint's comparison context (``closure.use_git``); it has no
    default, so an entrypoint that does not state it fails instead of calling git in a tree without one."""
    from tools.evidence import closure
    return closure.clean_bytes(root, rel, git, env).decode("utf-8", "replace")


def _template(root, rel, git, env=None):
    """A region file's text as the renderer's template: its content (``current_text``) with CRLF read as LF. The
    rendering is LF; its prose comes from the file, never its line endings, so a file whose content git would store
    with CRLF renders (and ``--update`` repairs it) instead of failing on its markers. The two-sided check compares
    the rendering with ``current_text`` itself."""
    return current_text(root, rel, git, env).replace("\r\n", "\n")


def expected_text(root, rel, records, reg, as_of=None, *, git):
    """The rendering, in LF (compared with ``current_text``)."""
    if _is_report(rel):
        return report(records, reg, as_of)
    return render_regions(_template(root, rel, git), records, reg, as_of)


def write_rendering(root, rel, txt, git, env=None):
    """--update: write the rendering ``txt`` (LF) as git's checkout writes it for ``rel`` (``closure.checkout_bytes``:
    CRLF where the checkout's attributes and config give the path CRLF), so ``current_text`` reads ``txt`` back
    and git sees no line-ending change. Without git (``git=False``) there is no checkout policy: LF."""
    from tools.evidence import closure
    p = Path(root) / rel
    p.write_bytes(closure.checkout_bytes(root, rel, txt.encode("utf-8"), git, env))


def update_file(root, rel, records, reg, as_of=None, *, git):
    """--update: rewrite the rendering in the path's checkout representation (``write_rendering``)."""
    write_rendering(root, rel, expected_text(root, rel, records, reg, as_of, git=git), git)


def check_file(root, rel, records, reg, *, git):
    """Two-sided check of one rendering + its ev: citations, under the comparison context ``git``. Returns errors."""
    p = Path(root) / rel
    if not p.exists():
        return [f"{rel}: missing (render it: python -m tools.evidence.render --update {rel})"]
    have = current_text(root, rel, git)
    as_of, errs = stated_as_of(have, records, rel)
    if errs:
        return errs
    try:
        want = expected_text(root, rel, records, reg, as_of, git=git)
    except RenderError as e:
        return [f"{rel}: {e}"]
    if have != want:
        errs.append(f"{rel}: differs from its rendering (regenerate with "
                    f"python -m tools.evidence.render --update {rel}; never edit by hand)")
    errs += citation_errors(have, [r["record_id"] for r in records], rel)
    return errs


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    checks, updates, as_of = [], [], None
    i = 0
    while i < len(argv):
        if argv[i] in ("--check", "--update") and i + 1 < len(argv):
            (checks if argv[i] == "--check" else updates).append(argv[i + 1])
            i += 2
        elif argv[i] == "--as-of" and i + 1 < len(argv) and as_of is None:
            as_of = argv[i + 1]
            i += 2
        else:
            print("usage: python -m tools.evidence.render (--check FILE | --update FILE)... [--as-of DATE]",
                  file=sys.stderr)
            return 2
    if not checks and not updates:
        print("usage: python -m tools.evidence.render (--check FILE | --update FILE)...", file=sys.stderr)
        return 2
    root = Path.cwd()
    from tools.evidence import closure, v2 as _v2
    git = closure.use_git(root)          # the ONE comparison context of this run: every check and update uses it
    if _v2.cutover(root):
        try:
            records, reg, ck, rep = v2_state(root)
            if rep.items:
                raise RenderError("evidence.jsonl is RED; nothing is rendered: " + rep.lines()[0])
            require_as_of(as_of, records)
            for rel in updates:
                update_file_v2(root, rel, records, reg, ck, git, as_of)
                print(f"evidence-render: updated {rel}")
        except (RenderError, core.RegistryError, OSError) as e:
            print(f"evidence-render: RED: {e}", file=sys.stderr)
            return 1
        rc = 0
        for rel in checks:
            errs = check_file_v2(root, rel, records, reg, ck, git)
            for e in errs:
                print(f"evidence-render: RED: {e}", file=sys.stderr)
            rc = 1 if errs else rc
            if not errs:
                print(f"evidence-render: {rel} OK")
        return rc
    try:
        records, reg = load(root)
        require_as_of(as_of, records)
        for rel in updates:
            update_file(root, rel, records, reg, as_of, git=git)
            print(f"evidence-render: updated {rel}")
    except (RenderError, core.RegistryError, OSError) as e:
        print(f"evidence-render: RED: {e}", file=sys.stderr)
        return 1
    rc = 0
    for rel in checks:
        errs = check_file(root, rel, records, reg, git=git)
        for e in errs:
            print(f"evidence-render: RED: {e}", file=sys.stderr)
        if errs:
            rc = 1
        else:
            print(f"evidence-render: {rel} OK")
    return rc



# ================================================================ v2 views (spec 19-11-26 section 7, R1-R5)
SEVERITY_VOCAB = ("RED", "advisory", "info: no finding within this scope", "unresolved")
COLS_V2 = ("Producer", "Build", "Release", "Subject", "Path", "Observation", "Analysis", "Scope", "Independence",
           "Severity", "Guarantee", "Unknowns", "Record")
HEADER_V2 = (
    "# Assurance report\n\n"
    "Rendered from `assurance/evidence.jsonl` by `python -m tools.evidence.render` (schema v2). The validator checks "
    "this file two-sided against the records, so it is never edited by hand. Filter: implementation = pythscribe. "
    "One row per summary; a migrated v1 summary shows the v1 record's identity and cites both records. The columns "
    "keep the four statement kinds apart: `Observation` (what the run recorded), `Analysis` (evidence kind, verdict, "
    "counts, binding strength), `Scope` (inputs, budget, assumptions), `Severity` (the registered policy's verdict: "
    "`RED`, `advisory`, `info: no finding within this scope`, or `unresolved` for an analysis that could not resolve "
    "its construct) and `Guarantee` (a registered property within a stated model, or empty). A clean result is never "
    "called safe: it is `info: no finding within this scope`, followed by its `Unknowns`. Deterministic does not mean "
    "correct. Independence: the record's own `independence` (`enforced`, `temporal`, `none`), or `not recorded`.\n"
)


def oracle_note(oracles):
    return "".join(f"Oracle statement: {o}\n" for o in sorted(oracles))


def severity_cell(kind, level):
    """R2: the closed Severity vocabulary (an UNKNOWN-kind record renders `unresolved`, its level advisory)."""
    if kind == "UNKNOWN":
        return "unresolved"
    return "info: no finding within this scope" if level == "info" else level


def _scope_cell(sc):
    def v(x):
        return x if isinstance(x, (str, int)) else core.canonical(x).decode()
    inp = sc.get("inputs")
    a = sc.get("assumptions")
    ast = "none" if a == [] else (", ".join(a) if isinstance(a, list) else str(a))
    if isinstance(inp, dict):
        lim = inp.get("limits")
        lim_s = (", ".join(f"{k} {lim[k]}" for k in sorted(lim)) if isinstance(lim, dict) else str(lim))
        tl = inp.get("time_limit")
        budget = f"inputs {v(inp.get('count'))}, time limit {v(tl)}{' s' if isinstance(tl, int) else ''}, limits {lim_s}"
    else:
        budget = f"inputs {v(inp)}"
    return f"{budget}; assumptions {ast}"


def _analysis_cell(e, kind):
    c = e.get("counts") or {}
    counts = (f"match {c.get('match')} / refused {c.get('refused')} / silent {c.get('diverges_silent')} / "
              f"loud {c.get('diverges_loud')} / inconclusive {c.get('inconclusive')}") if c else ""
    strength = e.get("binding_strength")
    if kind == "UNKNOWN":
        return f"unresolved; {e.get('verdict')}; {counts}; {strength}"
    return f"{kind}; {e.get('verdict')}; {counts}; {strength}"


def _observation_cell(e):
    sc = (e.get("detail") or {}).get("status_counts") or {}
    raw = ", ".join(f"{k} {sc[k]}" for k in sorted(sc))
    return f"n {(e.get('counts') or {}).get('n')}" + (f"; {raw}" if raw else "")


def _guarantee_cell(g):
    if not isinstance(g, dict):
        return ""
    a = g.get("assumptions")
    return f"{g.get('property')} (assumptions: {'none' if a == [] else ', '.join(a)})"


def v2_state(root):
    """(records, registry, checker) of the tree, through the one v2 authority (levels, unknowns, effective sets)."""
    from tools.evidence import v2
    reg = core.load_registry(root)
    schemas = core.schema_versions(root)
    data = (Path(root) / core.EVIDENCE).read_bytes() if (Path(root) / core.EVIDENCE).exists() else b""
    rep, records, ck = v2.validate_ledger(root, "public", data, reg, schemas)
    return records, reg, ck, rep


def rows_v2(records, reg, ck, producer=None, implementation="pythscribe"):
    from tools.evidence import v2
    out, seen, oracles = [], set(), set()
    mig = {r["migrates"]: r for r in records if r.get("record_kind") == "migration"}
    sums = []
    for r in records:
        if r.get("record_kind") == "summary":
            if r.get("schema_version") == 1:
                m = mig.get(r["record_id"])
                if m is not None:
                    sums.append((r, m))
            else:
                sums.append((r, r))
    builds = sorted({r["subject"]["implementation"]["version"] for r, _ in sums
                     if r["subject"]["implementation"]["name"] == implementation})
    release_of = {}
    for r, _ in sums:
        release_of.setdefault(r["subject"]["implementation"]["version"], r["subject"]["release"])
    for r, m in sums:
        if r["subject"]["implementation"]["name"] != implementation or (producer and r["producer"] != producer):
            continue
        kind = m.get("evidence_kind")
        level = ck.level.get(m["record_id"], m["severity"]["level"])
        unk = ", ".join(sorted(ck.unk.get(m["record_id"], set())))
        build = r["subject"]["implementation"]["version"]
        seen.add((r["producer"], build, r["subject"]["id"], r["path"]))
        os_ = (m.get("scope") or {}).get("oracle_statement")
        if isinstance(os_, str) and os_ not in (v2.UNKNOWN, v2.NA):
            oracles.add(os_)
        rec = _cite(r["record_id"]) + (f" via {_cite(m['record_id'])}" if m is not r else "")
        out.append((r["producer"], build, r["subject"]["release"] or "-", r["subject"]["id"], r["path"],
                    _observation_cell(r), _analysis_cell({**r, "evidence_kind": kind}, kind), _scope_cell(m["scope"]),
                    independence_cell(r), severity_cell(kind, level), _guarantee_cell(m.get("guarantee")), unk, rec))
    for pid, e in sorted(reg.producers.items()):
        if producer is not None and pid != producer:
            continue
        for build in builds:
            for s in e.get("subjects", []):
                for path in s["paths"]:
                    if (pid, build, s["id"], path) not in seen:
                        out.append((pid, build, release_of.get(build) or "-", s["id"], path, "no evidence",
                                    "", "", "", "", "", "", ""))
    return sorted(out), oracles


def table_v2(rs):
    return table(rs, COLS_V2)


def view_v2(name, records, reg, ck, as_of=None):
    as_of = as_of or default_as_of(records)
    head = f"Evaluated as of: {as_of or '-'}\n\n"
    if name == "report":
        rs, orc = rows_v2(records, reg, ck)
    elif name == "external-corpora":
        rs, orc = rows_v2(records, reg, ck, producer="conformance-harness")
    elif name.startswith("producer:") and name[len("producer:"):] in reg.producers:
        rs, orc = rows_v2(records, reg, ck, producer=name[len("producer:"):])
    else:
        raise RenderError(f"unknown evidence view {name!r}")
    return head + (oracle_note(orc) + "\n" if orc else "") + table_v2(rs)


def report_v2(records, reg, ck, as_of=None):
    return HEADER_V2 + "\n" + view_v2("report", records, reg, ck, as_of)


def render_regions_v2(text, records, reg, ck, as_of=None):
    def sub(m):
        return (f"<!-- evidence:begin {m.group(1)} -->\n{view_v2(m.group(1), records, reg, ck, as_of)}"
                f"<!-- evidence:end {m.group(1)} -->")
    opens = REGION_OPEN_RE.findall(text)
    if len(opens) != 2 * len(REGION_RE.findall(text)):
        raise RenderError("unbalanced or malformed <!-- evidence:begin/end --> markers")
    return REGION_RE.sub(sub, text)


def expected_text_v2(root, rel, records, reg, ck, git, as_of=None):
    """``git``: the entrypoint's comparison context (``closure.use_git``: False under the validator's public profile
    and in a source snapshot without a git work tree). ``as_of``: the evaluation date (the v1 contract: an explicit
    ``--as-of`` on --update, the date the checked file states on --check, else the newest record's date)."""
    if _is_report(rel):
        return report_v2(records, reg, ck, as_of)
    return render_regions_v2(_template(root, rel, git, ck.env), records, reg, ck, as_of)


def check_file_v2(root, rel, records, reg, ck, git):
    p = Path(root) / rel
    if not p.exists():
        return [f"{rel}: missing (render it: python -m tools.evidence.render --update {rel})"]
    have = current_text(root, rel, git, ck.env)
    as_of, errs = stated_as_of(have, records, rel)      # X1-S2 kept: a rendering cannot pre-date its evidence
    if errs:
        return errs
    try:
        want = expected_text_v2(root, rel, records, reg, ck, git, as_of)
    except RenderError as e:
        return [f"{rel}: {e}"]
    if have != want:
        errs.append(f"{rel}: differs from its rendering (regenerate with python -m tools.evidence.render --update "
                    f"{rel}; never edit by hand)")
    errs += citation_errors(have, [r["record_id"] for r in records], rel)
    return errs


def update_file_v2(root, rel, records, reg, ck, git, as_of=None):
    write_rendering(root, rel, expected_text_v2(root, rel, records, reg, ck, git, as_of), git, ck.env)


if __name__ == "__main__":
    raise SystemExit(main())
