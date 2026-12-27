"""R-U-S1/S2 + V-U19 -- the CPython-semantics pin, the dependency registry, and the corpus-bounded completeness gate
(spec 25-09-26-lib-full-unicode-strings, requirements section 6.6; plan MU0 0.6).

V-U19: the Python body of every conformance-corpus kernel whose `deps` is EMPTY must give the same VALUE, or the same
exception TYPE, under every supported minor as under CPython 3.14.7 (messages are out of scope by U-1.5, V-U20). It is
a corpus-bounded differential, not a completeness proof.

MU0 interims (build notes section 3): (a) `deps` is computed by an interim AST predicate per registry entry (the
compiler predicates `reads_ucd` / `uses_sre` and the recorded manifest `deps` land in MU3 3.5) and must equal each
kernel's declared deps; (b) the corpus sources not built yet -- the spine's V-X1 corpus (M5b), #534's W-C kernels, the
regex spec's kernel SPOTs -- are registered with a pinned count of 0 and named PENDING; (c) the `chr` rows and the
type-flag-dropped control join with ERR_KINDS (MU3 3.6 (g)); (d) every supported minor (3.10-3.13) runs under its
pinned interpreter (scripts/provision_oracles.py; D1 2026-10-18).
"""
from __future__ import annotations

import ast
import json

import pytest

import _oracle as O

PIN = O.PIN
LIVE = [m for m in PIN.SEMANTICS_MINORS if m not in PIN.SEMANTICS_PENDING_MINORS]


# ------------------------------------------------------------------ R-U-S1 / S2 shapes
def test_semantics_pin_shape():
    """R-U-S1: python 3.14.7, minor [3, 14], sre_magic = _sre.MAGIC of the pinned interpreter (measured live), UCD_PIN
    inside it."""
    assert PIN.SEMANTICS_PIN["python"] == "3.14.7" and PIN.SEMANTICS_PIN["minor"] == [3, 14]
    assert PIN.SEMANTICS_PIN["ucd"] is PIN.UCD_PIN
    r = O.run_python(O.oracle("3.14"), ["-c", "import _sre; print(_sre.MAGIC)"])
    assert int(r.stdout) == PIN.SEMANTICS_PIN["sre_magic"]


def test_semantics_deps_registry_shape():
    """R-U-S2: v0.2.10's registry has `ucd` and `re` (exc_type joins with ERR_KINDS, MU3 3.6 (g)), each naming its
    predicate owner and its per-minor list generator; the `ucd` generator exists."""
    assert set(PIN.SEMANTICS_DEPS) == {"re", "ucd"}
    for d, e in PIN.SEMANTICS_DEPS.items():
        assert set(e) == {"owner", "predicate", "generator"}, d
    assert (O.REPO / PIN.SEMANTICS_DEPS["ucd"]["generator"]).is_file()


def _missing_generators(registry) -> list:
    return sorted(d for d, e in registry.items() if not (O.REPO / e["generator"]).is_file())


def test_every_registered_dependency_has_its_generator():
    """XU-1 landed (the regex spec's scripts/gen_re_engine_divergence.py, regex R0): every registered dependency's
    per-minor list generator exists. Paired control: a registry naming a generator that does not exist is caught."""
    assert _missing_generators(PIN.SEMANTICS_DEPS) == []
    mutant = {**PIN.SEMANTICS_DEPS, "re": {**PIN.SEMANTICS_DEPS["re"], "generator": "scripts/gen_re_NOT_BUILT.py"}}
    assert _missing_generators(mutant) == ["re"]


# ------------------------------------------------------------------ the interim deps predicate (MU0)
UCD_METHODS = {"lower", "upper", "casefold", "title", "capitalize", "swapcase", "isalpha", "isdecimal", "isdigit",
               "isnumeric", "isalnum", "isspace", "isupper", "islower", "istitle", "isprintable", "isidentifier",
               "splitlines"}
UCD_NOARG_METHODS = {"strip", "lstrip", "rstrip", "split", "rsplit"}     # the whitespace arm only (no chars/sep)
UCD_CALLS = {"int", "float", "complex"}                                 # str -> number reads the decimal/space table


def _uses_ucd(tree) -> bool:
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in UCD_METHODS or (n.func.attr in UCD_NOARG_METHODS and not n.args and not n.keywords):
                return True
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in UCD_CALLS:
            return True
        if isinstance(n, ast.Name) and n.id == "unicodedata":
            return True
    return False


def _uses_re(tree) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "re" for n in ast.walk(tree))


PREDICATES = {"ucd": _uses_ucd, "re": _uses_re}


def interim_deps(src: str, registry=None) -> list:
    """The MU0 stand-in for the compiler predicates: the registry entries whose predicate holds on the kernel's source."""
    registry = PIN.SEMANTICS_DEPS if registry is None else registry
    tree = ast.parse(src)
    return sorted(d for d in registry if PREDICATES[d](tree))


# ------------------------------------------------------------------ the corpus (per source, pinned counts)
def _k(name, src, inputs, deps):
    return {"name": name, "src": src, "inputs": inputs, "deps": deps}


CORPUS = {
    # this spec's V-U19 SPOT kernels (+ the regex control fixture and a UCD witness kernel, both with deps)
    "unicode-spec": [
        _k("g", "def g(x: float) -> float:\n    return x * x + 1.0\n", [[2.0], [-0.5]], []),
        _k("h", "def h(s: str) -> str:\n    return s.replace('a', 'b')\n", [["banana"], ["éa\U0001f600"]], []),
        _k("fd", "def fd(a: int, b: int) -> int:\n    return a // b\n", [[1, 0], [7, 2], [-7, 2]], []),
        _k("r", "import math\n\ndef r(x: float) -> float:\n    return math.sqrt(x)\n", [[-2.5], [4.0]], []),
        _k("ends_a", "import re\n\ndef ends_a(s: str) -> bool:\n    return re.search(r'a\\z', s) is not None\n",
           [["a"], ["ba"]], ["re"]),
        _k("lo", "def lo(s: str) -> str:\n    return s.lower()\n", [["Ᲊ"], ["ABC"]], ["ucd"]),
    ],
    "spine-V-X1": [],          # PENDING: the spine's M5b corpus (not built)
    "534-W-C": [],             # PENDING: #534's W-C SPOT kernels (XU-2 C4; not published)
    "regex-spec": [],          # PENDING: the regex spec's kernel SPOTs (not built)
}
PINNED_COUNTS = {"unicode-spec": 6, "spine-V-X1": 0, "534-W-C": 0, "regex-spec": 0}
PENDING_SOURCES = {"spine-V-X1", "534-W-C", "regex-spec"}


class CorpusShrunk(AssertionError):
    pass


def load_corpus(corpus=None, pinned=None) -> list:
    """Every kernel of every source, after the per-source count assertion (the corpus cannot silently shrink)."""
    corpus, pinned = (CORPUS if corpus is None else corpus), (PINNED_COUNTS if pinned is None else pinned)
    for source, n in pinned.items():
        got = len(corpus.get(source, []))
        if got < n:
            raise CorpusShrunk(f"corpus source {source!r} has {got} kernels, pinned {n}")
    return [dict(k, source=s) for s, ks in corpus.items() for k in ks]


RUNNER = r'''
import json, sys
kernels = json.loads(sys.stdin.read())
out = []
for k in kernels:
    ns = {}
    exec(compile(k["src"], k["name"], "exec"), ns)
    f = ns[k["name"]]
    rows = []
    for args in k["inputs"]:
        try:
            rows.append(["ok", repr(f(*args))])
        except Exception as e:
            rows.append(["err", type(e).__module__ + "." + type(e).__qualname__, str(e)])
    out.append(rows)
print(json.dumps(out))
'''


def run_bodies(cmd, kernels) -> list:
    """The Python body of each kernel on each input, one process per interpreter (<= 60 s)."""
    r = O.run_python(cmd, ["-c", RUNNER], input_text=json.dumps(kernels))
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def completeness_failures(minor, registry=None, corpus=None) -> list:
    """V-U19: every deps == [] kernel must agree with 3.14.7 in value or exception TYPE. Returns the RED rows."""
    ks = [k for k in load_corpus(corpus) if interim_deps(k["src"], registry) == []]
    pinned, other = run_bodies(O.oracle("3.14"), ks), run_bodies(O.oracle(minor), ks)
    bad = []
    for k, a_rows, b_rows in zip(ks, pinned, other):
        for args, a, b in zip(k["inputs"], a_rows, b_rows):
            same = a == b if a[0] == "ok" and b[0] == "ok" else a[:2] == b[:2]
            if not same:
                bad.append(f"{k['name']}{tuple(args)!r} on {minor}: {b} vs 3.14.7 {a}")
    return bad


def test_interim_deps_equal_the_declared_deps():
    """Each corpus kernel's computed deps equals its declared deps (the interim predicate is bound to the corpus)."""
    for k in load_corpus():
        assert interim_deps(k["src"]) == k["deps"], k["name"]


def test_corpus_counts_are_pinned_per_source():
    assert set(CORPUS) == set(PINNED_COUNTS) and PENDING_SOURCES == {s for s, n in PINNED_COUNTS.items() if n == 0}
    load_corpus()


@pytest.mark.parametrize("minor", LIVE)
def test_completeness_gate(minor):
    """SPOTs: g(2.0) and h("banana") equal; fd(1, 0) GREEN (both ZeroDivisionError, texts differ and are not compared);
    r(-2.5) GREEN (both ValueError)."""
    assert completeness_failures(minor) == []


def test_registry_entry_dropped_mutant_is_red():
    """CONTROL (V-U19 registry-entry-dropped): `re` removed from the registry -> ends_a records deps [] and enters the
    gate; under py -3.12 its body raises re.error (bad escape \\z) where 3.14.7 returns True: RED, naming ends_a, "a",
    3.12 and both results. (Dropping `ucd` makes the UCD witness `lo('\\u1c89')` RED the same way.)"""
    reg = {d: e for d, e in PIN.SEMANTICS_DEPS.items() if d != "re"}
    bad = completeness_failures("3.12", registry=reg)
    assert any(b.startswith("ends_a('a',) on 3.12: ['err', 're.PatternError'") or b.startswith("ends_a('a',) on 3.12: ['err', 're.error'")
               for b in bad), bad
    assert any("True" in b for b in bad if b.startswith("ends_a('a',)")), bad
    reg = {d: e for d, e in PIN.SEMANTICS_DEPS.items() if d != "ucd"}
    assert any(b.startswith("lo('Ᲊ',) on 3.12") for b in completeness_failures("3.12", registry=reg))


def test_corpus_shrunk_mutant_is_red():
    """CONTROL (V-U19 corpus-shrunk): the loader dropping a registered source is RED naming it and its pinned count,
    before any comparison runs. (The #534-source leg joins when #534 publishes its W-C list.)"""
    shrunk = {s: ks for s, ks in CORPUS.items() if s != "unicode-spec"}
    with pytest.raises(CorpusShrunk, match=r"'unicode-spec' has 0 kernels, pinned 6"):
        load_corpus(shrunk)
