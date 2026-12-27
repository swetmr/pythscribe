"""V-U1 -- the table pin and its reproducibility (spec 25-09-26-lib-full-unicode-strings, requirements R-U-G1..G7;
plan MU0 0.1 / 0.2). Every check here has its paired negative control in this file; each control names its mutant and
the witness on which it provably goes RED.

The generator runs as a subprocess under the pinned oracle (`py -3.14` = CPython 3.14.7), one process at a time.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import _oracle as O

REPO = O.REPO
GEN = REPO / "scripts" / "gen_ucd_tables.py"
UCD_DIR = REPO / "ucd"
BLOB = UCD_DIR / "ucd-16.0.0.bin"
MANIFEST = UCD_DIR / "ucd-16.0.0.manifest.json"
PIN_FILE = REPO / "pythscribe" / "_pin.py"
GEN_TIMEOUT = 1500          # the full self-check sweeps every cp for every section-3 op (one process)
FAST_TIMEOUT = 300          # --no-self-check: probe + encode + the R-DEP asserts


def _gen(cmd, *args, env=None, timeout=FAST_TIMEOUT, script=GEN):
    return subprocess.run([*cmd, str(script), *args], capture_output=True, text=True, encoding="utf-8",
                          timeout=timeout, env=O.child_env(env), cwd=REPO)


@pytest.fixture(scope="module")
def regen_seed2(tmp_path_factory):
    """One --no-self-check regeneration under PYTHONHASHSEED=2 (the generator re-execs itself with seed 0)."""
    cmd = O.oracle("3.14")
    out = tmp_path_factory.mktemp("ucd_seed2")
    r = _gen(cmd, "--no-self-check", "--out", str(out), env={"PYTHONHASHSEED": "2"})
    assert r.returncode == 0, r.stderr
    return out


# ------------------------------------------------------------------ E1/E2: --check is reproducible, under two seeds
def test_check_reproducible():
    """`py -3.14 scripts/gen_ucd_tables.py --check` exits 0 (the release.sh gate line), run under PYTHONHASHSEED=1:
    the blob, the manifest and pythscribe/_pin.py UCD_PIN are byte-identical to the regenerated ones, after the full
    self-check (every section-3 op x every cp, the contextual corpus, the exhaustive literal rule)."""
    cmd = O.oracle("3.14")
    r = _gen(cmd, "--check", env={"PYTHONHASHSEED": "1"}, timeout=GEN_TIMEOUT)
    assert r.returncode == 0, f"--check RED (exit {r.returncode}):\n{r.stdout}\n{r.stderr}"
    assert "ucd --check GREEN" in r.stdout and "self-check GREEN" in r.stdout


def test_two_seed_determinism(regen_seed2):
    """Under PYTHONHASHSEED=2 the regenerated blob and manifest are byte-identical to the committed ones (the seed-1
    run is test_check_reproducible)."""
    assert (regen_seed2 / BLOB.name).read_bytes() == BLOB.read_bytes()
    assert (regen_seed2 / MANIFEST.name).read_bytes() == MANIFEST.read_bytes()


def _mutant_tree(tmp: Path, edits: dict) -> Path:
    """A test copy of the generator (+ the reference it imports), with `edits` = {exact old line text: new text}."""
    (tmp / "scripts").mkdir(parents=True)
    shutil.copytree(REPO / "tools" / "ucd", tmp / "tools" / "ucd")
    (tmp / "pythscribe").mkdir()
    shutil.copy(PIN_FILE, tmp / "pythscribe" / "_pin.py")
    shutil.copytree(UCD_DIR, tmp / "ucd")
    src = GEN.read_text(encoding="utf-8")
    for old, new in edits.items():
        assert src.count(old) == 1, f"mutant site not found exactly once: {old!r}"
        src = src.replace(old, new)
    (tmp / "scripts" / GEN.name).write_text(src, encoding="utf-8", newline="\n")
    return tmp / "scripts" / GEN.name


HASH_ORDER_MUTANT = {
    "    for key in sorted(pair_set):  # MUTANT-SITE: hash-order": "    for key in pair_set:",
    '    if os.environ.get("PYTHONHASHSEED") != "0":  # MUTANT-SITE: seed-reexec': "    if False:",
}


def test_hash_order_mutant_is_red(tmp_path):
    """CONTROL (V-U1 hash-order): a copy that iterates the str-keyed composition-pair set without sorted() and skips the
    seed re-exec emits DIFFERENT blobs under PYTHONHASHSEED=1 and =2 (the unmutated generator: identical, above)."""
    cmd = O.oracle("3.14")
    gen = _mutant_tree(tmp_path / "m", HASH_ORDER_MUTANT)
    blobs = []
    for seed in ("1", "2"):
        out = tmp_path / f"out{seed}"
        r = _gen(cmd, "--no-self-check", "--out", str(out), env={"PYTHONHASHSEED": seed}, script=gen)
        assert r.returncode == 0, r.stderr
        blobs.append((out / BLOB.name).read_bytes())
    assert blobs[0] != blobs[1], "hash-order mutant stayed GREEN: the two seeds gave identical blobs"


# ------------------------------------------------------------------ E1/E5: the table-version mutants
def test_table_version_mutant_312_regen_is_red(tmp_path):
    """CONTROL (V-U1 table-version (a)): the generator run under `py -3.12` with the refusal bypassed
    (--i-know-unpinned) cannot reproduce the committed blob -- `--check` is RED with "differs" -- and its 3.12 blob read
    through ucd_ref disagrees with live 3.14.7 on exactly the 4,924 `isalpha` cps of requirements 2.4."""
    py312 = O.oracle("3.12")
    r = _gen(py312, "--i-know-unpinned", "--check", "--no-self-check")
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    assert "ucd-16.0.0.bin differs from the regenerated bytes" in r.stderr
    out = tmp_path / "ucd312"
    r = _gen(py312, "--i-know-unpinned", "--out", str(out), "--no-self-check")
    assert r.returncode == 0, r.stderr
    cmd = O.oracle("3.14")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import ucd_ref; u = ucd_ref.UCD.load(sys.argv[2]);"
            "print(sum(1 for cp in range(0x110000) if chr(cp).isalpha() != u.isalpha(chr(cp))))")
    r = O.run_python(cmd, ["-c", code, str(REPO / "tools" / "ucd"), str(out / BLOB.name)])
    assert r.returncode == 0, r.stderr
    assert int(r.stdout) == 4924


def test_table_version_mutant_byte_flip_is_red(tmp_path, regen_seed2):
    """CONTROL (V-U1 table-version (b)): one byte of a COPY of the committed blob flipped -> the --check comparison
    (the generator's own `check`) and the manifest/sha verification are both RED."""
    gen = _load_gen()
    d = tmp_path / "flip"
    shutil.copytree(UCD_DIR, d)
    b = bytearray((d / BLOB.name).read_bytes())
    b[5000] ^= 0x01
    (d / BLOB.name).write_bytes(bytes(b))
    regenerated = (regen_seed2 / BLOB.name).read_bytes(), (regen_seed2 / MANIFEST.name).read_bytes()
    probs = gen.check(*regenerated, O.PIN.UCD_PIN, d, PIN_FILE)
    assert any("ucd-16.0.0.bin differs" in p for p in probs), probs
    assert O.ucd_ref.verify_manifest(bytes(b), json.loads(MANIFEST.read_text()), O.PIN.UCD_PIN)
    # the unflipped copy is GREEN through the same function (the control is bound to the flip)
    assert gen.check(*regenerated, O.PIN.UCD_PIN, UCD_DIR, PIN_FILE) == []


def test_table_version_mutant_unicode_string_is_red(tmp_path, regen_seed2):
    """CONTROL (V-U1 table-version (c)): UCD_PIN.unicode changed to "15.0.0" in a copy of _pin.py -> RED."""
    gen = _load_gen()
    pin = tmp_path / "_pin.py"
    text = PIN_FILE.read_text(encoding="utf-8")
    assert text.count('UCD_PIN = {"unicode": "16.0.0"') == 1
    pin.write_text(text.replace('UCD_PIN = {"unicode": "16.0.0"', 'UCD_PIN = {"unicode": "15.0.0"'), encoding="utf-8")
    regenerated = (regen_seed2 / BLOB.name).read_bytes(), (regen_seed2 / MANIFEST.name).read_bytes()
    probs = gen.check(*regenerated, O.PIN.UCD_PIN, UCD_DIR, pin)
    assert any("UCD_PIN" in p for p in probs), probs


def test_generator_refuses_unpinned_interpreters():
    """R-U-G1 + CONTROL (V-U1 generator-bypass): the refusal predicate refuses a faked 3.12 / 15.0.0 and a faked
    3.14.6, accepts exactly 3.14.7 / 16.0.0; and the REAL `py -3.12` run without the bypass exits 2 before probing."""
    gen = _load_gen()
    assert gen.refusal((3, 12, 10, "final", 0), "15.0.0")
    assert gen.refusal((3, 14, 6, "final", 0), "16.0.0")
    assert gen.refusal((3, 14, 7, "final", 0), "15.1.0")
    assert gen.refusal((3, 14, 7, "final", 0), "16.0.0") is None
    r = _gen(O.oracle("3.12"), "--out", "unused-dir", timeout=60)
    assert r.returncode == 2 and "refuses CPython 3.12" in r.stderr, (r.returncode, r.stderr)
    r = _gen(O.oracle("3.12"), "--i-know-unpinned", timeout=60)       # the bypass never writes ucd/
    assert r.returncode == 2 and "never writes ucd/" in r.stderr


def _load_gen():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_gen_ucd_tables_under_test", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ E3: the skip -> fail flip
FLIP_TARGET = "tests/pythscribe/unicode/test_ucd_pin.py::test_check_reproducible"


def _outcome(env_extra, plugin=None):
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", FLIP_TARGET]
    if plugin:
        args[3:3] = ["-p", plugin]
    env = {k: v for k, v in O.child_env().items() if k != "PYTHSCRIBE_REQUIRE_ORACLE"}
    env.update(env_extra)
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120, env=env, cwd=REPO)
    tail = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr
    if " failed" in tail or " error" in tail:
        return "failed"
    if " skipped" in tail:
        return "skipped"
    if " passed" in tail:
        return "passed"
    return f"unknown: {tail}"


def flip_holds(required: str, unrequired: str) -> bool:
    """The R-U-G5 (r2, S6) property: with the oracle missing, REQUIRE=1 fails and unset skips."""
    return required == "failed" and unrequired == "skipped"


def test_require_oracle_flip():
    """E3: with PYTHSCRIBE_REQUIRE_ORACLE=1 and no `py -3.14`, test_check_reproducible FAILS; unset, it skips."""
    hide = {O.HIDE_ENV: "3.14"}
    req = _outcome({**hide, "PYTHSCRIBE_REQUIRE_ORACLE": "1"})
    unreq = _outcome(hide)
    assert flip_holds(req, unreq), (req, unreq)


PLUGIN = '''
import sys
import pytest

def pytest_collection_modifyitems(session, config, items):
    mod = sys.modules["_oracle"]
    def always_skip(ok, what):
        if not ok:
            pytest.skip(what)
    mod.require_oracle = always_skip
'''


def test_require_oracle_always_skip_mutant_is_red(tmp_path):
    """CONTROL (V-U1 require-oracle): a `require_oracle` that always skips makes the REQUIRE=1 leg skip, so the flip
    assertion is RED."""
    (tmp_path / "always_skip_plugin.py").write_text(PLUGIN, encoding="utf-8")
    env = {O.HIDE_ENV: "3.14", "PYTHONPATH": str(tmp_path)}
    req = _outcome({**env, "PYTHSCRIBE_REQUIRE_ORACLE": "1"}, plugin="always_skip_plugin")
    unreq = _outcome(env, plugin="always_skip_plugin")
    assert req == "skipped" and not flip_holds(req, unreq), (req, unreq)


# ------------------------------------------------------------------ E14: the regex-spec exports are under the pin
RDEP_CODE = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import ucd_ref, re, _sre
import re._casefix as cf
u = ucd_ref.UCD.load(sys.argv[2])
out = {
  "casefix_equal": {k: tuple(v) for k, v in u.casefix_rows.items()} == {k: tuple(v) for k, v in cf._EXTRA_CASES.items()},
  "casefix_rows": len(u.casefix_rows),
  "i_fold_has_dotless": u.sre_literal_matches(0x69, 0x131),
  "re_i_matches_dotless": re.fullmatch("i", "\u0131", re.I) is not None,
  "iscased_sharp_s": u.sre_iscased(0xDF), "sre_iscased_sharp_s": bool(_sre.unicode_iscased(0xDF)),
  "upper1_sharp_s": u.simple_upper(0xDF),
}
print(json.dumps(out))
'''


def _rdep(blob_path):
    r = O.run_python(O.oracle("3.14"), ["-c", RDEP_CODE, str(REPO / "tools" / "ucd"), str(blob_path)])
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_rdep_exports_under_the_pin():
    """R-DEP-1/2: CASEFIX is a sub-table INSIDE the hashed blob with its own sha256 (verify_manifest), equal to the
    pinned interpreter's re._casefix._EXTRA_CASES (50 rows); the simple functions are CPython's (first cp of the full
    mapping: upper1('ß') = 'S'). The all-cp equality with _sre is test_ucd_ref_exhaustive's `rdep` family."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert "CASEFIX" in manifest["subtables"]
    assert O.ucd_ref.verify_manifest(BLOB.read_bytes(), manifest, O.PIN.UCD_PIN) == []
    got = _rdep(BLOB)
    assert got["casefix_equal"] and got["casefix_rows"] == 50
    assert got["i_fold_has_dotless"] and got["re_i_matches_dotless"]
    assert got["iscased_sharp_s"] and got["sre_iscased_sharp_s"] and got["upper1_sharp_s"] == 0x53


def test_casefix_byte_flip_is_red(tmp_path):
    """CONTROL (V-U1 pin-mismatch (a)): one byte inside the CASEFIX sub-table of a copy flipped -> its per-sub-table
    sha256 and UCD_PIN.sha256 checks are RED."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    b = bytearray(BLOB.read_bytes())
    o = manifest["subtables"]["CASEFIX"]["offset"]
    b[o + 8] ^= 0x01
    probs = O.ucd_ref.verify_manifest(bytes(b), manifest, O.PIN.UCD_PIN)
    assert any(p.startswith("CASEFIX: sha256") for p in probs) and any("UCD_PIN.sha256" in p for p in probs), probs


def test_casefix_outside_the_pin_is_red(tmp_path):
    """CONTROL (V-U1 pin-mismatch (b)): a mutant emission that writes CASEFIX to a SIDE file the blob hash does not
    cover and drops the 0x69 -> (0x131,) row. The "every exported table lies inside the hashed blob" check is RED, and
    the strptime literal rule built on it no longer matches 'ı' for the format literal 'i' (S19a `strptime('5ı',
    '%di')`), where `re` does."""
    gen = _load_gen()
    u = O.ucd_ref.default()
    rows = {k: v for k, v in u.casefix_rows.items() if k != 0x69}
    subs = {name: u.blob[o:o + ln] for name, (o, ln) in u.directory.items()}
    subs["CASEFIX"] = gen.build_casefix({})                       # the blob carries an EMPTY CASEFIX ...
    blob, layout = gen.assemble(subs)
    side = tmp_path / "casefix.side.json"                         # ... and the real rows live outside the hash
    side.write_text(json.dumps({str(k): v for k, v in rows.items()}), encoding="utf-8")
    manifest = {"blob": {"length": len(blob), "sha256": hashlib.sha256(blob).hexdigest()},
                "subtables": {k: v for k, v in layout.items() if k != "CASEFIX"}, "casefix_side_file": side.name}
    probs = O.ucd_ref.verify_manifest(blob, manifest)
    assert any("an exported table outside the blob" in p for p in probs), probs
    mut = tmp_path / "mut.bin"
    subs["CASEFIX"] = gen.build_casefix(rows)
    mut.write_bytes(gen.assemble(subs)[0])
    got = _rdep(mut)
    assert got["re_i_matches_dotless"] and not got["i_fold_has_dotless"]


class _UnicodeDataSimpleUpper(O.ucd_ref.UCD):
    """MUTANT (V-U1 pin-mismatch (c)): upper1 from UnicodeData's SIMPLE uppercase field -- which is empty for a cp whose
    uppercase is a multi-cp mapping (ß, ŉ, ǰ, ...) -- instead of the first cp of the full mapping."""

    def simple_upper(self, cp):
        full = self.case_full(cp, "upper")
        return full[0] if len(full) == 1 else cp


def test_unicodedata_simple_mutant_is_red():
    """CONTROL (V-U1 pin-mismatch (c)): RED on 'ß' -- mutant upper1 = U+00DF, CPython's first cp of 'ß'.upper() is
    'S' -- and the mutant's sre iscased('ß') is False where _sre.unicode_iscased(0xDF) is True (so S19a
    `strptime('5ẞ', '%dß')` would raise where CPython gives day 5)."""
    m = _UnicodeDataSimpleUpper(O.ucd_ref.default().blob)
    assert m.simple_upper(0xDF) == 0xDF != ord("SS"[0])
    assert not m.sre_iscased(0xDF)
    assert O.ucd_ref.default().simple_upper(0xDF) == 0x53 and O.ucd_ref.default().sre_iscased(0xDF)
    # SF1 (review r1): the GATE's own predicate (ucd_check.sweep, what the generator's self-check runs) reports the
    # mutant -- one mismatch per op on 'ß' -- and none on the real reference.
    _, bad = O.ucd_check.sweep(m, ["upper_first", "sre_iscased"], cps=[0xDF])
    assert bad == {"upper_first": 1, "sre_iscased": 1}, bad
    _, clean = O.ucd_check.sweep(O.ucd_ref.default(), ["upper_first", "sre_iscased"], cps=[0xDF])
    assert clean == {"upper_first": 0, "sre_iscased": 0}, clean


PFP_CODE = r'''
import json, sys, importlib.util
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("g", sys.argv[2]); g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
import ucd_ref
u = ucd_ref.UCD.load(sys.argv[3])
lower1 = [u.simple_lower(cp) for cp in range(0x110000)]
inverse = {}
for d, lo in enumerate(lower1):
    inverse.setdefault(lo, []).append(d)
def rule(c):
    cls = set(inverse.get(lower1[c], ()))
    for e in u.casefix(lower1[c]):
        cls.update(inverse.get(e, ()))
    return cls
def planted(c):
    cls = rule(c)
    if c == ord("k"):
        cls.add(0x138)                        # U+0138 KRA: lower1 is itself, and re does not match it for 'k'
    return cls
print(json.dumps({
  "exhaustive_mutant": len(g.literal_rule_check(u, [ord("k")], planted, "exhaustive")),
  "sampled_mutant": len(g.literal_rule_check(u, [ord("k")], planted, "sampled")),
  "exhaustive_clean": len(g.literal_rule_check(u, [ord("k"), ord("s"), 0x3c3], rule, "exhaustive")),
}))
'''


def test_planted_false_positive_fold_is_red():
    """CONTROL (V-U1 planted-false-positive, R-DEP-2 N-r3-3): the rule class for 'k' also admitting U+0138 is RED under
    the exhaustive check (re's match set for 'k' over all 0x110000 cps lacks U+0138); the r3 SAMPLED check stays GREEN
    on the same mutant under the pinned seed -- so the exhaustive sweep is what carries detection."""
    r = O.run_python(O.oracle("3.14"), ["-c", PFP_CODE, str(REPO / "tools" / "ucd"), str(GEN), str(BLOB)], timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got == {"exhaustive_mutant": 1, "sampled_mutant": 0, "exhaustive_clean": 0}, got


# ------------------------------------------------------------------ fast structural checks (no oracle)
def test_manifest_blob_and_pins_agree():
    """The committed blob, manifest, UCD_PIN and SEMANTICS_PIN["ucd"] describe one table set."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert O.ucd_ref.verify_manifest(BLOB.read_bytes(), manifest, O.PIN.UCD_PIN) == []
    assert O.PIN.UCD_PIN == {"unicode": "16.0.0", "oracle": "3.14.7", "sha256": hashlib.sha256(BLOB.read_bytes()).hexdigest()}
    assert O.PIN.SEMANTICS_PIN["ucd"] is O.PIN.UCD_PIN
    assert manifest["counts"]["case_ignorable"] == 2749 and manifest["counts"]["cased"] == 4578
    assert manifest["counts"]["p1_without_cased"] == 0 and manifest["counts"]["sre_iscased"] == 2981
    assert manifest["generator"]["sha256"] == hashlib.sha256(GEN.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), \
        "the generator changed since the manifest was written: regenerate with `py -3.14 scripts/gen_ucd_tables.py`"


# The public scrub's left-hand sides, SPELLED IN FRAGMENTS (review r1 B1). The snapshot seds every *.py with these
# words -> their public names; a literal list of them in this file was rewritten too, so on the published tree the
# oracle became `pythscribe|...|reference-app|...` and flagged the generator's legitimate `pythscribe/_pin.py` (RED on
# every public pip gate, with the sources correct). No fragment below is itself a scrub term, so the scrub leaves this
# file -- and therefore this oracle -- unchanged (asserted by test_the_scrub_oracle_survives_the_scrub).
_LEGACY = "pyth" + "script"
SCRUB_TERMS = (_LEGACY, _LEGACY.upper(), "Pyth" + "Script", "Pyth" + "script", "paper" + "top", "Paper" + "top",
               "C:" + "/Users/" + "DELL", "C:" + "\\" + "Users" + "\\" + "DELL", "C:" + "\\\\" + "Users" + "\\\\" + "DELL",
               "semantic_" + "preservance")
SCRUB = re.compile("|".join(map(re.escape, SCRUB_TERMS)))
SNAPSHOT_SCRIPT = REPO / "scripts" / "make-public-snapshot.sh"     # dev tree only (the snapshot deletes it)


def _pinned_sources() -> list[Path]:
    """The files whose bytes are sha-pinned: the generator (sha in the manifest), the manifest, the divergence generator
    and the divergence lists (sha in _pin.py)."""
    return [GEN, MANIFEST, REPO / "scripts" / "gen_ucd_divergence.py",
            *sorted((REPO / "pythscribe" / "_semantics_divergence").rglob("*.json"))]


def scrub_hits(paths) -> dict:
    """{path: [scrub terms found]} for the files that hold any (the predicate of the tests below)."""
    out = {}
    for p in map(Path, paths):
        found = SCRUB.findall(p.read_text(encoding="utf-8"))
        if found:
            out[p.name] = found
    return out


def snapshot_seds() -> list[tuple[str, str]]:
    """The (lhs, rhs) of every `-e 's#lhs#rhs#g'` content scrub in make-public-snapshot.sh (dev tree)."""
    text = SNAPSHOT_SCRIPT.read_text(encoding="utf-8")
    return re.findall(r"-e 's#((?:[^#\\]|\\.)*)#((?:[^#\\]|\\.)*)#g'", text)


def _sed_literal_prefix(lhs: str) -> str:
    """The literal text a sed LHS starts with (up to its first regex metacharacter; `\\x` is the literal x)."""
    out, i = [], 0
    while i < len(lhs):
        c = lhs[i]
        if c == "\\" and i + 1 < len(lhs):
            out.append(lhs[i + 1])
            i += 2
            continue
        if c in "[.*^$":
            break
        out.append(c)
        i += 1
    return "".join(out)


def _apply_seds(seds, text: str) -> str:
    for lhs, rhs in seds:
        text = re.sub(lhs, lambda _m, r=rhs.replace("\\", ""): r, text)
    return text


def _r1_literal_oracle() -> str:
    """The pre-fix (r1) line: the scrub terms spelled out in a raw string."""
    return 'SCRUB = re.compile(r"' + "|".join(SCRUB_TERMS[:7]) + '")\n'


def test_pinned_sources_survive_the_public_scrub():
    """The public snapshot sed-rewrites *.py/*.json/*.md for these patterns; the files whose bytes are sha-pinned (the
    generator, whose sha is in the manifest, and the divergence lists, whose sha is in _pin.py) must hold none, or
    `--check` would go RED on the scrubbed tree."""
    hits = scrub_hits(_pinned_sources())
    assert not hits, hits


def test_the_scrub_oracle_survives_the_scrub():
    """B1 (review r1): this file is scrubbed too, so its oracle must spell no scrub term out; and every term is still a
    real one (the fragments join to the words the scrub rewrites)."""
    assert not scrub_hits([Path(__file__)]), "a scrub term is spelled out in this file: the public scrub rewrites it"
    for word in ("pyth" "script", "Pyth" "Script", "paper" "top", "Paper" "topia", "C:/Users/" "DELL",
                 "semantic_" "preservance"):
        assert SCRUB.search(word), word


def test_scrub_oracle_mutants_are_red(tmp_path):
    """Paired controls. (a) planted term: a pinned-source copy carrying the joined legacy word is reported. (b) the r1
    literal oracle: a file spelling the scrub terms out (the pre-fix `SCRUB = re.compile(r"...")` line) is reported by
    the self-survival predicate -- exactly the file the scrub would rewrite."""
    planted = tmp_path / "gen_ucd_tables.py"
    planted.write_text(GEN.read_text(encoding="utf-8") + "\n# see " + "pyth" + "script" + "-src/x\n", encoding="utf-8")
    assert scrub_hits([planted]), "(a) a planted scrub term was not reported"
    r1 = tmp_path / "test_ucd_pin_r1.py"
    r1.write_text(_r1_literal_oracle(), encoding="utf-8")
    assert scrub_hits([r1]), "(b) the r1 literal oracle was not reported"


def test_scrub_terms_cover_the_snapshot_seds():
    """Drift guard + the B1 drill, on the dev tree (the snapshot deletes make-public-snapshot.sh and release.sh, so on
    the public tree this leg has nothing to read and the fragment form above is what holds). (1) every content-scrub
    LHS of the script starts with a SCRUB_TERMS word (a new scrub term not mirrored here is RED). (2) the script's own
    seds change NO byte of this file or of the pinned sources (the property the sha pins need). (3) the same seds DO
    rewrite the r1 literal oracle, which is how this drill catches B1."""
    if not SNAPSHOT_SCRIPT.is_file():
        assert not (REPO / "scripts" / "release.sh").is_file(), "a dev tree without make-public-snapshot.sh"
        return
    seds = snapshot_seds()
    assert len(seds) >= 15, f"parsed only {len(seds)} scrub expressions from {SNAPSHOT_SCRIPT.name}"
    uncovered = [lhs for lhs, _ in seds if not SCRUB.search(_sed_literal_prefix(lhs))]
    assert not uncovered, f"scrub expressions with no SCRUB_TERMS word: {uncovered}"
    changed = [p.name for p in [Path(__file__), *_pinned_sources()]
               if _apply_seds(seds, p.read_text(encoding="utf-8")) != p.read_text(encoding="utf-8")]
    assert not changed, f"the public scrub rewrites {changed}"
    r1 = _r1_literal_oracle()
    assert _apply_seds(seds, r1) != r1 and ("pyth" "scribe") in _apply_seds(seds, r1), \
        "the drill does not rewrite the r1 literal oracle"


def test_no_bare_skip_in_the_unicode_tests():
    """Every oracle-dependent test of this spec goes through _oracle.require_oracle (R-U-G5 r2): no bare skip."""
    here = Path(__file__).parent
    bad = [p.name for p in here.glob("*.py") if p.name != "_oracle.py"
           and re.search(r"pytest\.skip\(|importorskip\(|mark\.skip\b", p.read_text(encoding="utf-8").replace(
               "pytest.skip(what)", ""))]
    assert not bad, bad
