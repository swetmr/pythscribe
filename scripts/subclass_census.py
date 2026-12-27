#!/usr/bin/env python3
r"""subclass_census.py -- the D2 KIND-TEST CENSUS of spec 15-10-26-lib-builtin-subclass (609c, #517).

A builtin-subclass instance (`class L(list)`, `class S(str)`, ...) reaches every runtime site that
decides a value's builtin kind from its REPRESENTATION. Each such site, handed a subclass instance,
can take the wrong branch or skip a user override. This tool enumerates EVERY match of the committed
kind-test pattern set (requirements D2) in

  * the runtime (runtime/src/*.js, runtime/src/stdlib/*.js -- the ONE source; the crate copy
    crates/pyths_runtime/js re-exports it, and the pip-bundled copy is vendored from it at release),
  * the codegen inline mirror (the hand-written JS raw strings in crates/pyths_codegen_js/src/emit.rs)
    and every kind test the codegen emits INLINE into module JS (format strings in the codegen),

and holds the classification of each match in the committed data file
tests/subclass_census/census.json:

  (a) a subclass instance takes its base's branch (it IS an instance of the representation and
      carries the brands -- the structural family, D1);
  (b) the miss branch reaches dunder dispatch (a primitive box is no primitive; its class implements
      the base protocol, so the generic object path answers);
  (c) it routes through the ONE subclass-aware classifier (the override test, `__pysub__`);
  (d) allowlisted, with the reason a subclass instance cannot reach it.

A site is keyed by (file, enclosing declaration, pattern, whitespace-normalised text, occurrence) --
never a line number -- so moving code does not reclassify it. A NEW kind-test spelling is a pattern
added here in the same change (`--selftest` proves an unknown `__py...__` mark is caught by the
generic mark pattern).

Usage:
  python scripts/subclass_census.py scan            # print counts per pattern / class
  python scripts/subclass_census.py check --mode report|hard [--family structural|all]
        report: list unclassified / stale sites, exit 0; hard: exit 1 on any unclassified site of
        the selected family (structural = the (a)/(c) structural-kind patterns; all = every pattern)
  python scripts/subclass_census.py update [--propose]   # add NEW sites (class '?', i.e. RED in
                                                    # hard mode, unless --propose: the M0 seeding)
                                                    # and drop vanished ones; keeps every existing row
  python scripts/subclass_census.py selftest        # the paired negative controls (V3 (i), (ii))
Exit: 0 pass, 1 violation, 2 usage.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import re
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
CENSUS = pathlib.Path("tests/subclass_census/census.json")

# ---- the committed kind-test pattern set (requirements D2) -------------------------------------
# family: "structural" (a list/tuple/set/frozenset/dict/bytes/bytearray/complex subclass instance
# passes or fails it by representation) or "primitive" (a str/int/float box fails it) or "dict"
# (prototype tests a Map-based dict-subclass instance fails) or "enum" (own-key enumeration).
Q = r'\\?["\']'  # a quote, optionally escaped (patterns inside Rust string literals)
PATTERNS = [
    ("typeof", "primitive",
     re.compile(r'typeof\s+[\w$.\[\]?()]+\s*[!=]==?\s*' + Q +
                r'(string|number|bigint|boolean|object|function|symbol|undefined)' + Q)),
    ("isArray", "structural", re.compile(r'Array\.isArray\(')),
    ("instanceof", "structural",
     re.compile(r'instanceof\s+(Array|Set|Map|PySet|PyFrozenSet|PyDict|Uint8Array|PyBytes|PyByteArray|'
                r'PyComplex|PyFloat|Number|String|Object|__PyObjectBase|PyObject|OrderedDict|Counter|'
                r'DefaultDict)\b')),
    ("protoTest", "dict", re.compile(r'getPrototypeOf\([^)]*\)\s*[!=]==?\s*(Object\.prototype|null)|'
                                     r'(Object\.prototype|null)\s*[!=]==?\s*Object\.getPrototypeOf\(')),
    ("protoVar", "dict", re.compile(r'\b\w+\s*[!=]==\s*Object\.prototype\b')),
    ("ctorTest", "structural", re.compile(r'\.constructor\s*[!=]==?')),
    # any brand / mark property test, whatever its spelling (incl. optional chaining)
    ("mark", "primitive", re.compile(r'(\?\.|\.)__py[a-z0-9_]*__\s*[!=]==?|'
                                     r'[!=]==?\s*[\w$]+(\?\.|\.)__py[a-z0-9_]*__\b|'
                                     r'!\s*[\w$]+(\?\.|\.)__py[a-z0-9_]*__\b')),
    ("symMark", "structural", re.compile(r'\[__PY[A-Z0-9_]*\]')),
    ("isInteger", "primitive", re.compile(r'Number\.isInteger\(')),
    ("ownKeys", "enum", re.compile(r'Object\.(keys|entries|values|getOwnPropertyNames)\(|'
                                   r'for\s*\(\s*(const|let|var)\s+[\w$]+\s+in\s|__pyOwnKeys\(')),
]
STRUCTURAL_PATTERNS = {"isArray", "instanceof", "ctorTest", "symMark", "protoTest", "protoVar"}

RUNTIME_GLOBS = ["runtime/src/*.js", "runtime/src/stdlib/*.js"]
CODEGEN_FILES = ["crates/pyths_codegen_js/src/emit.rs", "crates/pyths_codegen_js/src/method_lowering.rs",
                 "crates/pyths_codegen_js/src/react.rs", "crates/pyths_codegen_js/src/dts.rs"]

DECL = re.compile(r'^(?:export\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([\w$]+)')
METHOD = re.compile(r'^    (?:static\s+)?(?:async\s+)?(?:get\s+|set\s+)?\*?([\w$]+|\[[^\]]+\])\s*\([^;]*\)\s*\{\s*$')
RUST_FN = re.compile(r'^\s*(?:pub\s+)?(?:const\s+)?fn\s+(\w+)|^(?:pub\s+)?const\s+(\w+)\s*:')


def strip_js_comment(line: str) -> str:
    s = line.strip()
    if s.startswith("//") or s.startswith("*") or s.startswith("/*"):
        return ""
    # a trailing `// ...` comment preceded by whitespace (URLs inside strings rarely are)
    m = re.search(r'\s//\s', line)
    if m and line.count('"', 0, m.start()) % 2 == 0 and line.count("'", 0, m.start()) % 2 == 0 \
            and line.count("`", 0, m.start()) % 2 == 0:
        return line[:m.start()]
    return line


def iter_runtime_lines(path: pathlib.Path):
    decl = "<module>"
    method = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = DECL.match(raw)
        if m:
            decl, method = m.group(1), None
        else:
            mm = METHOD.match(raw)
            if mm and mm.group(1) not in ("if", "for", "while", "switch", "catch", "function", "return"):
                method = mm.group(1)
        line = strip_js_comment(raw)
        if line:
            yield (decl if method is None else f"{decl}.{method}"), line


def iter_codegen_lines(path: pathlib.Path):
    """JS inside the codegen: raw-string blocks (the hand-written inline mirror) and every other
    non-comment, non-test line (emitted inline kind tests live in format strings)."""
    text = path.read_text(encoding="utf-8").splitlines()
    fn = "<module>"
    in_raw = False
    in_tests = False
    for raw in text:
        if re.match(r'^\s*#\[cfg\(test\)\]', raw):
            in_tests = True
        if in_tests:
            continue  # the codegen's own unit tests assert on emitted text; they are not sites
        if not in_raw:
            m = RUST_FN.match(raw)
            if m:
                fn = m.group(1) or m.group(2)
        starts = raw.count('r#"')
        ends = raw.count('"#')
        if in_raw:
            line = strip_js_comment(raw)
            if line:
                yield f"{fn}(raw)", line
        else:
            s = raw.strip()
            if s.startswith("//") or "assert" in s or "js.contains(" in s:
                pass
            else:
                yield fn, raw
        if starts > ends:
            in_raw = True
        elif ends > starts:
            in_raw = False


def norm(s: str) -> str:
    return re.sub(r'\s+', ' ', s.strip())


def scan(root: pathlib.Path):
    sites = []
    counters = collections.Counter()
    files = []
    for g in RUNTIME_GLOBS:
        files += sorted(p for p in root.glob(g) if not p.name.endswith(".test.mjs")
                        and "fixture" not in p.name)
    for f in CODEGEN_FILES:
        p = root / f
        if p.exists():
            files.append(p)
    for p in files:
        rel = p.relative_to(root).as_posix()
        it = iter_codegen_lines(p) if rel.endswith(".rs") else iter_runtime_lines(p)
        for decl, line in it:
            for pid, fam, rx in PATTERNS:
                for mt in rx.finditer(line):
                    text = norm(line)
                    base = (rel, decl, pid, text)
                    counters[base] += 1
                    occ = counters[base]
                    key = f"{rel}::{decl}::{pid}::{hashlib.sha1(text.encode()).hexdigest()[:12]}#{occ}"
                    sites.append({"key": key, "file": rel, "decl": decl, "pattern": pid,
                                  "family": fam, "match": mt.group(0), "text": text[:220]})
    return sites


# ---- proposed classification (M0: proposals; refined per site as the milestones land) ----------
# The protocol helpers whose structural branch MUST test for a user override before the native
# branch (class (c)); every other structural match is (a) by D1. Kept in sync with the runtime by
# the census itself: a helper listed here that has no matching site is reported stale.
PROTOCOL_HELPERS = {
    "pyLen", "pyBool", "pyIter", "pyForIter", "pySeq", "pyContains", "pyGetItem", "pySetItem",
    "pyDelItem", "pyEq", "pyNe", "pyLt", "pyLe", "pyGt", "pyGe", "pyAdd", "pyMul", "pyIAdd", "pyIMul",
    "pyRepr", "pyStr", "pyFormat", "pyHash", "__pyKey", "pySorted", "pyMin", "pyMax", "pySum",
    "pyType", "__pyTypeName", "__pyIsInstance", "pyListOf", "pyTupleOf",
}


def propose(site: dict) -> tuple[str, str]:
    decl = site["decl"].split(".")[0]
    pid = site["pattern"]
    rs = site["file"].endswith(".rs")
    if rs:
        if "(raw)" in site["decl"]:
            return ("c" if pid in STRUCTURAL_PATTERNS else "b",
                    "inline mirror of a runtime helper: classified with its canonical twin")
        return ("d", "emitted inline into module JS on a value the codegen built itself or a "
                     "match/dataclass check over the base representation; a subclass instance "
                     "takes the base branch (V1/V5 rows)")
    if pid == "ownKeys":
        return ("d", "own-key enumeration over a plain-object dict / kwargs record / module "
                     "namespace; a dict-subclass instance is Map-based (D1) and never takes it")
    if pid in ("protoTest", "protoVar"):
        return ("c" if decl in PROTOCOL_HELPERS else "d",
                "plain-dict prototype test: a dict-subclass instance is a Map-based PyDict (D1) "
                "and fails it, reaching the Map arm")
    if pid in STRUCTURAL_PATTERNS:
        if decl in PROTOCOL_HELPERS:
            return ("c", "protocol helper: the structural branch tests the override set first")
        return ("a", "a structural subclass instance is an instance of the representation and "
                     "carries its brands: it takes the base branch (builtin methods return the "
                     "base, as CPython)")
    # primitive-family tests (typeof / Number.isInteger / brand marks)
    if decl in PROTOCOL_HELPERS:
        return ("b", "a primitive box fails the primitive test; the miss branch reaches the "
                     "generic object path, whose dunder dispatch the box class answers")
    return ("b", "a primitive box is an object (no primitive, no exact-kind mark); the miss "
                 "branch is the object path (proposed; V1 rows verify)")


REASON_IDS: dict = {}


def load_census(root: pathlib.Path):
    p = root / CENSUS
    if not p.exists():
        return {"_comment": [], "sites": {}}
    return json.loads(p.read_text(encoding="utf-8"))


def write_census(root: pathlib.Path, data):
    p = root / CENSUS
    p.parent.mkdir(parents=True, exist_ok=True)
    # one site per line (diff-friendly, ~half the size of an indented dump)
    out = ["{", f' "_comment": {json.dumps(data.get("_comment", []), ensure_ascii=False)},',
           f' "reasons": {json.dumps(data.get("reasons", {}), ensure_ascii=False, sort_keys=True)},',
           ' "sites": {']
    items = list(data.get("sites", {}).items())
    for i, (k, v) in enumerate(items):
        out.append(f'  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}'
                   + ("," if i < len(items) - 1 else ""))
    out += [" }", "}"]
    p.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


# 609c's own subclass-aware machinery: a kind test in it IS the classifier (class (c))
SUBCLASS_MACHINERY_TOKENS = ("__pysub__", "__pySubOv", "__pySub", "__pySetStore", "__bStore", "__pyBaseCall",
                             "__pyBuiltinKindOf", "__pyMapKeysIter", "__pyPyMeth", "__pypyfn__", "__PY_SUBREG",
                             "__PY_SUBKIND",
                             # M2: the primitive family's box and the I10 key authority's arms
                             "__PY_BOXV", "__pyStrData", "__pyUnbox", "__pyIntData", "__pyNumData",
                             "__pySeqData", "__pyKeySubArm", "__pyIsProtoKey", "__pyKeySlot", "__pyKeyAt")
SUBCLASS_MACHINERY_DECLS = ("__pySub", "__pyBase", "__pySolidBase", "__pyByteArrayAlloc", "__pyByteArrayInit",
                            "__pyBuiltinKindOf", "__pyMroObj", "__pyPyMeth", "__pyMapKeysIter", "__pyHashResult",
                            "__pyLenResult", "__pyBox", "__pyKeySubArm", "__pyIsProtoKey", "__pyKeySlot",
                            "__pyStore", "__pyKeyComposite", "__pyKeyAt")
MACHINERY_REASON = ("609c: the subclass-aware classifier itself -- the override test (__pySubOv), the "
                    "representation family, the base calls of I4 or the storage views a builtin operation reads")


def cmd_update(root, propose_new=False):
    data = load_census(root)
    for rid, text in data.get("reasons", {}).items():
        REASON_IDS.setdefault(text, rid)

    def rid_of(why):
        if why not in REASON_IDS:
            used = {int(v[1:]) for v in REASON_IDS.values() if v[1:].isdigit()}
            REASON_IDS[why] = f"R{max(used, default=0) + 1}"
        return REASON_IDS[why]

    sites = scan(root)
    known = data.get("sites", {})
    keys_now = {s["key"] for s in sites}
    # a row whose site moved / was edited (its text hash changed): its file::decl::pattern prefix
    stale = {}
    for k, v in known.items():
        if k not in keys_now:
            stale.setdefault(k.rsplit("::", 1)[0], []).append(v)
    new = {}
    added = inherited = machinery = 0
    for s in sites:
        if s["key"] in known:
            new[s["key"]] = known[s["key"]]
            continue
        decl = s["decl"].split(".")[0]
        prefix = s["key"].rsplit("::", 1)[0]
        if any(t in s["text"] for t in SUBCLASS_MACHINERY_TOKENS) or decl.startswith(SUBCLASS_MACHINERY_DECLS):
            new[s["key"]] = {"class": "c", "reason": rid_of(MACHINERY_REASON), "proposed": False,
                             "text": s["text"][:140]}
            machinery += 1
        elif stale.get(prefix):
            row = dict(stale[prefix].pop(0))
            row["text"] = s["text"][:140]
            new[s["key"]] = row
            inherited += 1
        else:
            cls, why = propose(s)
            if not propose_new:
                # a NEW site needs an explicit decision: the HARD gate is RED until it is classified
                cls, why = "?", "unclassified: decide (a)/(b)/(c)/(d) for this new kind test"
            new[s["key"]] = {"class": cls, "reason": rid_of(why), "proposed": True, "text": s["text"][:140]}
            added += 1
    data["_comment"] = [
        "609c D2 kind-test census (scripts/subclass_census.py). One row per match of the committed",
        "pattern set; class a/b/c/d per requirements D2. `proposed: true` = the rule-proposed class",
        "(M0); a row a milestone verified carries `proposed: false` and the V1/V4 row ids it is",
        "bound to. Keys are content-addressed (file::decl::pattern::sha1(text)#occurrence).",
    ]
    data["reasons"] = {v: k for k, v in REASON_IDS.items()}
    data["sites"] = new
    write_census(root, data)
    print(f"census: {len(new)} sites ({added} new, {machinery} 609c machinery (c), {inherited} edited "
          f"(class kept), {len(known) - (len(new) - added - machinery - inherited)} dropped)")
    return 0


def cmd_classify(root, match, cls, reason):
    """Give every '?' site whose key or text contains `match` the class `cls` with `reason`."""
    data = load_census(root)
    for rid, text in data.get("reasons", {}).items():
        REASON_IDS.setdefault(text, rid)
    used = {int(v[1:]) for v in REASON_IDS.values() if v[1:].isdigit()}
    rid = REASON_IDS.setdefault(reason, f"R{max(used, default=0) + 1}")
    n = 0
    for k, row in data["sites"].items():
        if row.get("class") == "?" and (match in k or match in row.get("text", "")):
            row.update({"class": cls, "reason": rid, "proposed": False})
            n += 1
    data["reasons"] = {v: k for k, v in REASON_IDS.items()}
    write_census(root, data)
    print(f"classified {n} site(s) as ({cls})")
    return 0 if n else 1


def cmd_check(root, mode, family):
    data = load_census(root)
    known = data.get("sites", {})
    sites = scan(root)
    keys = {s["key"] for s in sites}
    unclassified = []
    for s in sites:
        if family == "structural" and s["pattern"] not in STRUCTURAL_PATTERNS:
            continue
        row = known.get(s["key"])
        if row is None or row.get("class") not in ("a", "b", "c", "d") or \
                (row.get("class") == "d" and not row.get("reason")):
            unclassified.append(s)
    stale = [k for k in known if k not in keys]
    by_pat = collections.Counter(s["pattern"] for s in sites)
    by_cls = collections.Counter(known[s["key"]]["class"] for s in sites if s["key"] in known)
    print(f"census: {len(sites)} matches over the pattern set; classified {len(sites) - len(unclassified)}"
          f" ({family}); unclassified {len(unclassified)}; stale rows {len(stale)}")
    print("  per pattern: " + ", ".join(f"{k}={v}" for k, v in sorted(by_pat.items())))
    print("  per class:   " + ", ".join(f"({k})={v}" for k, v in sorted(by_cls.items())))
    for s in unclassified[:50]:
        print(f"  UNCLASSIFIED {s['file']} :: {s['decl']} :: {s['pattern']} :: {s['text'][:120]}")
    for k in stale[:20]:
        print(f"  STALE {k}")
    if mode == "hard" and (unclassified or stale):
        print("census gate: RED")
        return 1
    print("census gate: " + ("GREEN" if not unclassified and not stale else "REPORT (not failing)"))
    return 0


def cmd_selftest(root):
    """The paired negative controls of the census gate (V3 (i), (ii)): in a scratch copy of the
    scanned tree, (i) an unclassified `typeof v === "string"` and (ii) a site using a NEW mark
    spelling (`v?.__pyfoo__`) must each be reported (report mode) and turn the HARD gate RED; the
    unmutated copy is GREEN first (so the control cannot pass for an unrelated reason)."""
    ok = True
    with tempfile.TemporaryDirectory(dir=root / "target" if (root / "target").exists() else None) as td:
        t = pathlib.Path(td)
        for g in RUNTIME_GLOBS:
            for p in root.glob(g):
                d = t / p.relative_to(root)
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, d)
        for f in CODEGEN_FILES + [CENSUS.as_posix()]:
            p = root / f
            if p.exists():
                d = t / f
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, d)
        rc0 = cmd_check(t, "hard", "all")
        if rc0 != 0:
            print("SELFTEST: the unmutated copy is not GREEN -- the controls would be vacuous")
            return 1
        target = t / "runtime/src/runtime.js"
        orig = target.read_text(encoding="utf-8")
        for label, inj in [("(i) unclassified typeof", 'export function __census_fx(v) { return typeof v === "string"; }\n'),
                           ("(ii) new mark spelling", 'export function __census_fy(v) { return v?.__pyfoo__ === true; }\n')]:
            target.write_text(orig + inj, encoding="utf-8", newline="\n")
            rc = cmd_check(t, "hard", "all")
            if rc == 1:
                print(f"SELFTEST {label}: RED as required")
            else:
                print(f"SELFTEST {label}: FAILED -- the gate stayed GREEN")
                ok = False
        target.write_text(orig, encoding="utf-8", newline="\n")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    c = sub.add_parser("check")
    c.add_argument("--mode", choices=["report", "hard"], default="report")
    c.add_argument("--family", choices=["structural", "all"], default="all")
    u = sub.add_parser("update")
    u.add_argument("--propose", action="store_true",
                   help="give NEW sites the rule-proposed class (the M0 seeding); default: class '?'")
    sub.add_parser("selftest")
    k = sub.add_parser("classify")
    k.add_argument("--match", required=True)
    k.add_argument("--cls", required=True, choices=["a", "b", "c", "d"])
    k.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "scan":
        sites = scan(ROOT)
        print(len(sites), dict(collections.Counter(s["pattern"] for s in sites)))
        return 0
    if a.cmd == "check":
        return cmd_check(ROOT, a.mode, a.family)
    if a.cmd == "update":
        return cmd_update(ROOT, a.propose)
    if a.cmd == "classify":
        return cmd_classify(ROOT, a.match, a.cls, a.reason)
    if a.cmd == "selftest":
        return cmd_selftest(ROOT)
    return 2


if __name__ == "__main__":
    sys.exit(main())
