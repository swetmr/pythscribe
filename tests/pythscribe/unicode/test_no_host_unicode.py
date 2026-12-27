"""V-U6 -- no host Unicode in the Python semantics: the one-authority lint (A.4-U validation V-U6).

Scope: every `runtime/src/**/*.js` (except `stdlib/re.js`, owned by A.4a, and the DOM / React / web-worker surfaces
`react.js`, `dom.js`, `web.js`, `web/`, whose ASCII identifier transforms are not Python semantics), the vendored
mirror `pythscribe/_runtime/pyths-runtime/src/` (same findings required), and the JS text the codegen emits
(`emit.rs` / `method_lowering.rs` string literals, `method_table.rs` target names).

Every finding must be covered by `host_unicode_allow.json` (file, rule, the stripped line, a one-line reason); the
allowlist's size is pinned (ALLOWLIST_SIZE), no entry may be stale, and no key may be a wildcard. Paired controls:
one planted token per rule in a real, non-allowlisted site goes RED; widening the allowlist goes RED.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _host_unicode_lint as L  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "runtime" / "src"
VENDORED = REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src"
ALLOW_PATH = Path(__file__).resolve().parent / "host_unicode_allow.json"
EXCLUDED = {"stdlib/re.js": "A.4a owns re.js", "react.js": "React DOM surface (not Python semantics)",
            "dom.js": "DOM surface (not Python semantics)", "web.js": "worker handler surface (not Python semantics)"}
EXCLUDED_DIRS = ("web/", "fixtures/")
CODEGEN = [("crates/pyths_codegen_js/src/emit.rs", False), ("crates/pyths_codegen_js/src/method_lowering.rs", False),
           ("crates/pyths_codegen_js/src/method_table.rs", True)]

# Pinned allowlist size (validation V-U6: "its size is pinned"). Changing it is a deliberate, reviewed edit.
# 191 -> 224 (2026-10-21, after 609c): -15 stale (14 rewritten 609c lines + the emit.rs key-encoder mirror 609c
# deleted), +48 per-site reasoned NUM_PARSE/REGEX_CLASS entries (each class (b), proven in
# kg_consult/KG_CONSULT_no_host_unicode_609c.md).
# 224 -> 224 (C7 B2, after #534 C6): -2 stale (operators.js `Number(a) ** Number(b)`: the host `**` became the CR pow),
# 1 rewritten (stdlib/math.js `2 ** 55` -> its literal), +2 crm/_load.js BARE_SORTs (export-name set equality).
# 254 -> 365 (after the trusted-call rewrite and the complex / datetime ports): the lint reads the routed call form too;
# 40 rows moved to their routed spelling, 7 stale rows dropped, 115 added (111 Number() calls on numeric values, 2 on the
# internal stamp audit's own stack text, 2 class-source tests); no new site reads Python text
ALLOWLIST_SIZE = 364  # #858: -2 stale (the URL comparison `__name__` no longer makes), +1 (the started file's name against the written one, NFC); RELPREP2 A5: -8 stale (J2a rewrites), +12 re-derived (J2a r2-r5 sites); MERGE-RELPREP: +2 (W1 r11 registry); decport: -4 +11 (the decimal port); decport7: -5 +22 (the exponent's Number / BigInt forms); none reads Python text


def runtime_files(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*.js")):
        rel = p.relative_to(root).as_posix()
        if rel in EXCLUDED or rel.startswith(EXCLUDED_DIRS):
            continue
        out.append(p)
    return out


def scan_runtime(root: Path, override: dict | None = None) -> list[L.Finding]:
    found = []
    for p in runtime_files(root):
        rel = p.relative_to(root).as_posix()
        src = (override or {}).get(rel) or p.read_text(encoding="utf-8")
        key = (rel, src)
        if key not in _SCAN_MEMO:
            _SCAN_MEMO[key] = L.scan_js(rel, src)
        found += _SCAN_MEMO[key]
    return found


_SCAN_MEMO: dict = {}


def scan_codegen(override: dict | None = None) -> list[L.Finding]:
    found = []
    for rel, names in CODEGEN:
        src = (override or {}).get(rel) or (REPO / rel).read_text(encoding="utf-8")
        found += L.scan_rust_emitted(rel, src, target_names=names)
    return found


def load_allow() -> list[dict]:
    return json.loads(ALLOW_PATH.read_text(encoding="utf-8"))["entries"]


def uncovered(findings: list[L.Finding], allow: list[dict]) -> tuple[list[L.Finding], list[dict]]:
    """(findings no entry covers, entries no finding uses), matching (path, rule, text) with multiplicity."""
    budget = collections.Counter((e["path"], e["rule"], e["text"]) for e in allow)
    left = []
    for f in findings:
        k = (f.path, f.rule, f.text)
        if budget[k] > 0:
            budget[k] -= 1
        else:
            left.append(f)
    stale = [e for e in allow if budget[(e["path"], e["rule"], e["text"])] > 0]
    return left, stale


def all_findings(rt_override=None, cg_override=None):
    return scan_runtime(RUNTIME, rt_override) + scan_codegen(cg_override)


# ------------------------------------------------------------------ the gate
def test_every_finding_is_allowlisted_and_none_stale():
    left, stale = uncovered(all_findings(), load_allow())
    assert not left, "host-Unicode pattern(s) outside the allowlist (route through the ucd.js helpers, or add a " \
        "reasoned entry):\n" + "\n".join(f"{f.path}:{f.line} {f.rule}: {f.text}" for f in left)
    assert not stale, "stale allowlist entries (the site changed or was removed):\n" + \
        "\n".join(json.dumps(e, ensure_ascii=False) for e in stale)


def test_allowlist_is_pinned_reasoned_and_literal():
    allow = load_allow()
    assert len(allow) == ALLOWLIST_SIZE, f"allowlist size {len(allow)} != pinned {ALLOWLIST_SIZE}"
    for e in allow:
        assert set(e) == {"path", "rule", "text", "reason"}, e
        assert e["rule"] in L.RULES, e
        assert e["reason"].strip(), e
        # keys are literal source lines, matched exactly; a pattern-looking key is a widening attempt
        assert any(ch.isalnum() for ch in e["text"]) and e["text"] not in {".*", "*", "**"}, f"wildcard key: {e}"


def test_vendored_mirror_has_the_same_findings():
    assert VENDORED.is_dir(), "the vendored mirror is committed (prepare_release_payloads.py --vendor)"
    rt = collections.Counter((f.path, f.rule, f.text) for f in scan_runtime(RUNTIME))
    vd = collections.Counter((f.path, f.rule, f.text) for f in scan_runtime(VENDORED))
    assert rt == vd, "vendored mirror findings differ from runtime/src (run prepare_release_payloads.py --vendor)"


def test_scope_excludes_only_the_named_files():
    rels = {p.relative_to(RUNTIME).as_posix() for p in RUNTIME.rglob("*.js")}
    for x in EXCLUDED:
        assert x in rels, f"excluded file {x} no longer exists: drop it from EXCLUDED"
    scanned = {p.relative_to(RUNTIME).as_posix() for p in runtime_files(RUNTIME)}
    for must in ("runtime.js", "operators.js", "ucd.js", "ucd_norm.js", "stdlib/json.js", "stdlib/decimal.js",
                 "stdlib/fractions.js", "stdlib/datetime.js", "stdlib/collections.js", "stdlib/unicodedata.js"):
        assert must in scanned, must


# ------------------------------------------------------------------ paired controls (each goes RED)
def _plant(rel: str, anchor: str, new: str, root: Path = RUNTIME) -> dict:
    src = (root / rel).read_text(encoding="utf-8")
    assert src.count(anchor) >= 1, f"control anchor gone from {rel}: {anchor!r}"
    return {rel: src.replace(anchor, new, 1)}


CONTROLS = [
    # (id, file, anchor, replacement, rule that must fire)
    ("p_L_in_isalpha", "runtime.js", "function pyStrIsalpha__str(s) {",
     "function pyStrIsalpha__str(s) {\n    if (/\\p{L}/u.test(s)) return true;", "REGEX_CLASS"),
    ("trim_in_pyFloat", "operators.js", "export function pyFloat(",
     "const __plantTrim = (s) => s.trim();\nexport function pyFloat(", "HOST_CALL"),
    ("trimStart_in_lstrip", "runtime.js", "function pyStrLstrip__str(",
     "const __plantTs = (s) => s.trimStart();\nfunction pyStrLstrip__str(", "HOST_CALL"),
    ("bare_sort_in_pyDir", "runtime.js", "return __PY_STAMP.fresh([...names].sort(__pyStrKeyCmp));",
     "return __PY_STAMP.fresh([...names].sort());", "BARE_SORT"),
    # the routed call form (`__pyFnCall(__pyExcHost(x.m), x)`), for a host-Unicode method and for a bare sort
    ("routed_trim_new_site", "operators.js", "export function pyFloat(",
     "const __plantRt = (s) => __pyFnCall(__pyExcHost(s.trim), s);\nexport function pyFloat(", "HOST_CALL"),
    ("routed_bare_sort_new_site", "operators.js", "export function pyFloat(",
     "const __plantRs = (xs) => __pyFnCall(__pyExcHost(xs.sort), xs);\nexport function pyFloat(", "BARE_SORT"),
    ("digit_re_in_resolveField", "runtime.js", "        let idx = getInteger(first);",
     "        let idx = /^\\d+$/.test(first) ? Number(first) : -1;", "REGEX_CLASS"),
    ("i_flag_new_site", "runtime.js", "function pyStrIsalpha__str(s) {",
     "function pyStrIsalpha__str(s) {\n    if (/inf/i.test(s)) return true;", "REGEX_IFLAG"),
    ("parseFloat_in_complex", "operators.js", "export function pyComplexOf(",
     "const __plantPf = (s) => parseFloat(s);\nexport function pyComplexOf(", "NUM_PARSE"),
    ("localeCompare_new_site", "runtime.js", "function pyStrIsalpha__str(s) {",
     "function pyStrIsalpha__str(s) {\n    if (s.localeCompare('a') === 0) return true;", "HOST_CALL"),
    ("RegExp_string_class", "runtime.js", "function pyStrIsalpha__str(s) {",
     "function pyStrIsalpha__str(s) {\n    if (new RegExp(\"^\\\\s+$\").test(s)) return true;", "REGEX_CLASS"),
]


@pytest.mark.parametrize("cid,rel,anchor,new,rule", CONTROLS, ids=[c[0] for c in CONTROLS])
def test_planted_control_goes_red(cid, rel, anchor, new, rule):
    left, _ = uncovered(all_findings(rt_override=_plant(rel, anchor, new)), load_allow())
    assert any(f.rule == rule and f.path == rel for f in left), \
        f"control {cid}: the planted {rule} token was not reported (the lint is vacuous for it)"


def test_planted_codegen_host_call_goes_red():
    rel = "crates/pyths_codegen_js/src/emit.rs"
    src = (REPO / rel).read_text(encoding="utf-8")
    anchor = 'self.write(&format!("{f} = pyStrLower({f});\\n", f = field_name));'
    assert anchor in src
    planted = src.replace(anchor, 'self.write(&format!("{f} = {f}.toLowerCase();\\n", f = field_name));', 1)
    left, _ = uncovered(all_findings(cg_override={rel: planted}), load_allow())
    assert any(f.rule == "HOST_CALL" and f.path == rel for f in left)


def test_allowlist_widening_control_goes_red(tmp_path, monkeypatch):
    allow = load_allow()
    widened = allow + [{"path": "runtime.js", "rule": "HOST_CALL", "text": "*", "reason": "wildcard"}]
    monkeypatch.setattr(sys.modules[__name__], "load_allow", lambda: widened)
    with pytest.raises(AssertionError):
        test_allowlist_is_pinned_reasoned_and_literal()


def test_lexer_ignores_comments_and_strings():
    src = ('// s.toLowerCase() in a comment\n/* x.trim() */\nconst a = "y.trim()";\nconst b = `${c.trim()}`;\n'
           'const r = /\\\\s/; const d = x / 2 / y;\n')
    got = [(f.rule, f.line) for f in L.scan_js("t.js", src)]
    assert got == [("HOST_CALL", 4)], got
