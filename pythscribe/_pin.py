"""The compiler pin (pin, don't float).

The build step refuses to build against a `pyths` whose reported version differs from
COMPILER_VERSION, and every manifest records the pin it was built with. Bump these two
constants (one-line commit) when the compiler moves.
"""

COMPILER_VERSION = "0.2.10"
COMPILER_COMMIT = "a650711c40760e9e70c3c096a0e1c76f7667de79"

# M2.1 (spec 13-09-26 §5.6, Layer 2): the range of compiler versions whose PREBUILT artifacts
# this runtime LOADS (`artifacts.resolve()` classifies an out-of-range `manifest.compiler.version`
# as unusable -> Python fallback + warning; explicit mode/artifact= raises). COMPILER_VERSION above
# stays the exact BUILD pin. The in-module `pyths.abi` section (Layer 1, `runtime/abi.py`) is the
# authority on layout compatibility within the range.
ACCEPTED_COMPILER_RANGE = ">=0.2.4,<0.3"

# Artifact manifest schema version. Bump on any layout change; older manifests are then
# reported as unusable (-> Python fallback), never half-read.
MANIFEST_SCHEMA = 1

# ---------------------------------------------------------------------------------------------------------------------
# A.4-U (spec 25-09-26-lib-full-unicode-strings, plan MU0). Constants only; their first runtime reader is MU3 3.5.
#
# R-U-G4: the ONE Unicode-table pin. `sha256` is the sha256 of ucd/ucd-16.0.0.bin, which scripts/gen_ucd_tables.py
# writes from CPython 3.14.7 and re-checks (`--check`, release.sh Phase 3 + tests/pythscribe/unicode/test_ucd_pin.py):
# a pin that disagrees with the regenerated blob is RED.
UCD_PIN = {"unicode": "16.0.0", "oracle": "3.14.7",
           "sha256": "15452888c86e1afafaaef21e30f3c4ffbcebac8961ccf8639fbedbe0fa5dae5b"}

# R-U-S1: the ONE CPython-semantics pin (UCD_PIN inside it; `sre_magic` = `_sre.MAGIC` of 3.14.7, measured).
SEMANTICS_PIN = {"python": "3.14.7", "minor": [3, 14], "sre_magic": 20230612, "ucd": UCD_PIN}

# R-U-S2: the version-specific dependency registry. Each entry: the owner of its compiler predicate (MU3 3.5) and its
# per-minor list generator. v0.2.10 has `ucd` and `re`; `exc_type` joins with ERR_KINDS (plan 3.6 (g)), before any
# `chr` admission.
SEMANTICS_DEPS = {
    "re": {"owner": "25-09-26-lib-regex", "predicate": "uses_sre",
           "generator": "scripts/gen_re_engine_divergence.py"},
    "ucd": {"owner": "25-09-26-lib-full-unicode-strings", "predicate": "reads_ucd",
            "generator": "scripts/gen_ucd_divergence.py"},
}

# R-U-G8 / R-U-S6: the supported older minors and the sha256 of each committed per-minor, per-dependency list
# (pythscribe/_semantics_divergence/<minor>/<dep>.json), each generated under that minor's PINNED interpreter
# (scripts/provision_oracles.py CPYTHON_PINS; the pip gate provisions them, D1 2026-10-18). A minor in
# SEMANTICS_PENDING_MINORS would have no list: its gate is a NAMED FAILURE under PYTHSCRIBE_REQUIRE_ORACLE=1, and the
# opt-in fails closed on it (R-U-S4 last row). None is pending. `re` lists come from the regex
# spec's generator (XU-1, scripts/gen_re_engine_divergence.py, landed with its R0): a minor WITHOUT a `re` entry has
# no list yet (its pinned interpreter was not reachable where the list was generated), so a regex kernel's opt-in
# fails closed on that minor until the list is generated under it (`py -3.1x scripts/gen_re_engine_divergence.py
# --minor 3.1x`) and its sha added here.
SEMANTICS_MINORS = ("3.10", "3.11", "3.12", "3.13")
SEMANTICS_PENDING_MINORS: tuple = ()
SEMANTICS_DIVERGENCE = {
    "3.10": {"ucd": "5d8d48d7e0317ef349ce49c3105de26522ff62d923b22fe34919f8a3e0de9146",
             "re": "d02e959d7dea78bca6d5655711523a416419d87a4f6cce3270ace8489d201b82"},
    "3.11": {"ucd": "dfb3c273ff63d5c1c5636a786565f03b716b492b15ee14b3708c8b5db430f4a5",
             "re": "aba5b83a0f6f933aad4fc4bc14a34c6cd85c21da5c679ca5d2d8a77ac48b2630"},
    "3.12": {"ucd": "8d7b522c17b2702c17a1b25d0b8e11e98b277c4b49e6237b6987c3bcc417604c",
             "re": "d484f82aeed39f3c78d08b6a12e3845bd5e85be7c3e02adabe321f21f7724641"},
    "3.13": {"ucd": "6480d45a0d196829ef2864676e922ae3dc0f85747912061f2f8d08e5e9d08639",
             "re": "7ef1fb136a2f89f8f1233cec62e1041a15a5271f61f8191ff510914121558aec"},
}
