#!/usr/bin/env python3
"""gen_re_engine_divergence.py -- the GENERATED per-CPython-minor `re` ENGINE divergence lists (spec 25-09-26-lib-regex,
plan R0.5 / XU-1; the full-Unicode spec's SEMANTICS_DIVERGENCE registry, requirements R-U-S6).

The regex kernel runs CPython 3.14.7's `re` semantics (the Rust port of its sre). A user on an older minor opts in
with `python="3.14"`; this list says, per corpus case, where that minor's own `re` would have answered differently.
CPython side only, no engine needed: the SAME corpus program runs under the interpreter this script runs on (the
minor) and under the pinned 3.14.7 (`--pin-python`, default `py -3.14`, verified), and the outcomes are compared.

Corpus: the r1 census (tests/pythscribe/regex/_re_census.py), the path-J SPOT rows (tests/pythscribe/regex/_re_spots.py,
the op rows), the pinned `\\z` / `\\B` rows, and a seeded generated set (the census grammar, seed 20260925, 600 cases).

Comparison (the TYPE CONTRACT, not the class name): two outcomes differ when their values differ, or one raises and
the other returns, or both raise with different exception KINDS -- `re.error` and `re.PatternError` are ONE kind
(3.13 renamed the class) -- or the same kind at a different position; a difference in MESSAGE TEXT alone is recorded
under `message_only`, never as a row (U-1.5: message text is the host's, outside the pin).

    py -3.12 scripts/gen_re_engine_divergence.py --minor 3.12           write pythscribe/_semantics_divergence/3.12/re.{json,md}
    py -3.12 scripts/gen_re_engine_divergence.py --minor 3.12 --check   regenerate, byte-compare, check _pin.py's sha
Exit: 0 ok; 1 --check found a difference; 2 refused / usage / the pinned interpreter is not 3.14.7.
3.10-compatible by design (it runs under every supported minor).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT_ROOT = REPO / "pythscribe" / "_semantics_divergence"
PIN_FILE = REPO / "pythscribe" / "_pin.py"
CORPUS_DIR = REPO / "tests" / "pythscribe" / "regex"
PIN_PYTHON_ENV = "PYTHSCRIBE_RE_PIN_PYTHON"
SEED = 20260925
N_GEN = 600
# the class-name renames across minors: one TYPE CONTRACT per family
KIND_CONTRACT = {"error": "PatternError"}
# the rows the list MUST carry (validation V-K5 (c)): `\z` is new in 3.14; `\B` matches the empty string from 3.14
MUST_HAVE = [("search", "a\\z", "", "a", None), ("search", "\\B", "", "", None), ("search", "(?a)\\B", "", "", None)]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ the corpus (deterministic)
ATOMS = ["a", "b", "é", "ſ", "k", ".", "\\d", "\\w", "\\s", "\\W", "\\b", "\\B", "[ab]", "[^a]",
         "[a-zé]", "\\.", "x", "S", "\\z", "\\Z", "a*+", "(?>a|b)", "(a)?(?(1)b|c)"]
ALPHA = ["a", "b", "é", "ſ", "K", "k", "K", "٣", "1", " ", "\n", "\r", "_", ".",
         " ", "x", "ß", "S", "\x85", "﻿", "\x1c", ""]
GEN_OPS = ["search", "match", "fullmatch", "findall", "split", "sub", "finditer"]
GEN_FLAGS = ["", "", "I", "M", "S", "A", "X"]


def gen_pattern(rng, depth=0):
    parts = []
    for _ in range(rng.randint(1, 3)):
        if depth < 1 and rng.random() < 0.2:
            parts.append(rng.choice(["(%s)", "(?:%s)"]) % gen_pattern(rng, depth + 1))
        else:
            a = rng.choice(ATOMS)
            if a not in ("\\b", "\\B", "\\z", "\\Z") and rng.random() < 0.35:
                a += rng.choice(["*", "+", "?", "*?", "+?", "{1,2}"])
            parts.append(a)
    p = "".join(parts)
    if rng.random() < 0.15:
        p += "|" + rng.choice(ATOMS)
    if rng.random() < 0.15:
        p = "^" + p
    if rng.random() < 0.2:
        p += "$"
    return p


def generated_cases(n=N_GEN, seed=SEED):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        op = rng.choice(GEN_OPS)
        extra = None
        if op == "split":
            extra = rng.choice([0, 0, 1])
        elif op == "sub":
            extra = [rng.choice(["-", "<\\g<0>>"]), rng.choice([0, 0, 1])]
        out.append((op, gen_pattern(rng), rng.choice(GEN_FLAGS),
                    "".join(rng.choice(ALPHA) for _ in range(rng.randint(0, 6))), extra))
    return out


def corpus():
    """[(op, pattern, flags letters, subject, extra)], deterministic order, no duplicates."""
    if str(CORPUS_DIR) not in sys.path:
        sys.path.insert(0, str(CORPUS_DIR))
    census = _load("_re_census", CORPUS_DIR / "_re_census.py")
    sys.modules.setdefault("_re_census", census)
    cases = [(op, pat, fl, subj, extra) for (_i, _cat, op, pat, fl, subj, extra) in census.CASES]
    spots = _load("_re_spots", CORPUS_DIR / "_re_spots.py")
    cases += [row for row in spots.op_rows()]
    cases += MUST_HAVE
    cases += generated_cases()
    seen = set()
    out = []
    for c in cases:
        key = json.dumps(c, ensure_ascii=True, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


# ------------------------------------------------------------------ the outcome program (runs under BOTH interpreters)
OUTCOME_PROGRAM = r'''
import json, re, sys

def enc(v):
    if v is None:
        return "N"
    if isinstance(v, bool):
        return "b:" + str(v)
    if isinstance(v, int):
        return "i:" + str(v)
    if isinstance(v, str):
        return "s:" + ascii(v)
    if isinstance(v, tuple):
        return "T(" + ",".join([enc(x) for x in v]) + ")"
    if isinstance(v, list):
        return "L(" + ",".join([enc(x) for x in v]) + ")"
    if isinstance(v, dict):
        return "D(" + ",".join([ascii(k) + "=" + enc(v[k]) for k in sorted(v)]) + ")"
    if hasattr(v, "keys") and not hasattr(v, "span"):
        return enc(dict(v))
    return "M(" + enc(v.span()) + enc(v.group(0)) + enc(v.groups()) + enc(v.groupdict()) + enc(v.regs) + enc(v.lastindex) + enc(v.lastgroup) + ")"

def flagval(name):
    f = 0
    for ch in name:
        f |= {"I": re.I, "M": re.M, "S": re.S, "A": re.A, "X": re.X, "U": re.U, "L": re.L}[ch]
    return f

def rcall(m):
    return "<" + m.group(0) + ">"

def rbad(m):
    return 5

def run(op, pat, fname, subj, extra):
    fl = flagval(fname)
    if op == "search": return re.search(pat, subj, fl)
    if op == "match": return re.match(pat, subj, fl)
    if op == "fullmatch": return re.fullmatch(pat, subj, fl)
    if op == "findall": return re.findall(pat, subj, fl)
    if op == "finditer": return [m for m in re.finditer(pat, subj, fl)]
    if op == "split": return re.split(pat, subj, extra, fl)
    if op == "sub": return re.sub(pat, extra[0], subj, extra[1], fl)
    if op == "subn": return re.subn(pat, extra[0], subj, extra[1], fl)
    if op == "subf": return re.sub(pat, rcall, subj, extra, fl)
    if op == "subf_bad": return re.sub(pat, rbad, subj, extra, fl)
    if op == "prepr": return repr(re.compile(pat, fl))
    if op == "flagrepr": return repr(fl)
    if op == "compile": return re.compile(pat, fl).pattern
    if op == "attrs":
        m = re.search(pat, subj, fl)
        if m is None: return None
        return [m.lastindex, m.lastgroup, [m.span(i) for i in range(len(m.groups()) + 1)]]
    if op == "groups_default": return re.search(pat, subj, fl).groups(extra)
    if op == "groupdict_default": return re.search(pat, subj, fl).groupdict(extra)
    if op == "getitem": return re.search(pat, subj, fl)[extra]
    if op == "expand": return re.search(pat, subj, fl).expand(extra)
    if op == "group_multi": return re.search(pat, subj, fl).group(extra[0], extra[1], extra[2])
    if op == "group_bad": return re.search(pat, subj, fl).group(extra)
    if op == "mstr":
        m = re.search(pat, subj, fl)
        return [m.string, m.pos, m.endpos, m.re.pattern, m.start(), m.end()]
    if op == "span_named":
        m = re.search(pat, subj, fl)
        return [m.span(extra), m.start(extra), m.end(extra)]
    if op == "escape": return re.escape(subj)
    if op == "psearch_pos": return re.compile(pat, fl).search(subj, extra)
    if op == "pmatch_pos": return re.compile(pat, fl).match(subj, extra)
    if op == "pfullmatch_endpos": return re.compile(pat, fl).fullmatch(subj, 0, extra)
    if op == "pgroups":
        p = re.compile(pat, fl)
        return [p.groups, p.groupindex]
    if op == "pflags": return re.compile(pat, fl).flags & 2
    if op == "kw_sub": return re.sub(pat, extra[0], subj, count=extra[1])
    if op == "kw_split": return re.split(pat, subj, maxsplit=extra)
    if op == "kw_search": return re.search(pat, subj, flags=fl)
    if op == "kw_findall": return re.findall(pat, subj, flags=fl)
    if op == "hasattr": return hasattr(re, subj)
    if op == "echo": return [pat, subj]
    raise ValueError("unknown op " + op)

def outcome(c):
    try:
        return ["ok", enc(run(c[0], c[1], c[2], c[3], c[4]))]
    except Exception as e:
        kind = type(e).__name__
        pos = getattr(e, "pos", None) if isinstance(e, re.error) else None
        return ["err", kind, pos, ascii(str(e))]

cases = json.loads(sys.stdin.read())
print(json.dumps([outcome(c) for c in cases], ensure_ascii=True))
'''


def _spawn_module():
    """tests/conformance/spawn.py: the repo's ONE capped spawner (a 1 GiB Job Object / rlimit per child, a bounded
    output capture, a timeout, no orphan) -- every oracle child of this generator runs under it."""
    return _load("_conformance_spawn", REPO / "tests" / "conformance" / "spawn.py")


def run_outcomes(cmd, cases, timeout=300):
    spawn = _spawn_module()
    import tempfile
    fd, path = tempfile.mkstemp(prefix="pyths_re_div_in_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(cases, ensure_ascii=True))
        program = OUTCOME_PROGRAM.replace("sys.stdin.read()", "open(sys.argv[-1], encoding='utf-8').read()")
        rc, out, err = spawn.run_capped([*cmd, "-W", "ignore", "-c", program, path], cwd=str(REPO), timeout=timeout,
                                        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONHASHSEED="0"),
                                        oracle=True)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if rc != 0:
        raise RuntimeError("outcome program failed under %r (rc %s): %s" % (cmd, rc, err[-2000:]))
    out = json.loads(out.splitlines()[-1])
    if len(out) != len(cases):
        raise RuntimeError("outcome program answered %d of %d cases" % (len(out), len(cases)))
    return out


def contract(kind):
    return KIND_CONTRACT.get(kind, kind)


def differs(pin, minor):
    """The ROW predicate (the type contract): value, raise-vs-return, exception kind, or position differs."""
    if pin[0] != minor[0]:
        return True
    if pin[0] == "ok":
        return pin[1] != minor[1]
    return contract(pin[1]) != contract(minor[1]) or pin[2] != minor[2]


def message_only(pin, minor):
    return pin[0] == "err" and minor[0] == "err" and not differs(pin, minor) and pin[3] != minor[3]


def semantics_pin():
    return _load("_pin_for_re_divergence", PIN_FILE).SEMANTICS_PIN


def resolve_pin_python(spec):
    cmd = spec.split() if spec else (os.environ.get(PIN_PYTHON_ENV) or "py -3.14").split()
    # the identity probe runs under the ONE capped spawner too (review r1 S3: EVERY child of this generator is capped)
    spawn = _spawn_module()
    try:
        rc, out, err = spawn.run_capped([*cmd, "-c", "import platform, _sre; print(platform.python_version(), _sre.MAGIC)"],
                                        timeout=60, oracle=True)
    except OSError as e:
        raise SystemExit("gen_re_engine_divergence.py refuses: cannot run the pinned interpreter %r (%s)" % (cmd, e))
    want = semantics_pin()
    got = out.split()
    if rc != 0 or got != [want["python"], str(want["sre_magic"])]:
        raise SystemExit("gen_re_engine_divergence.py refuses: %r is not CPython %s with sre MAGIC %s (got %r)"
                         % (cmd, want["python"], want["sre_magic"], out.strip() or err.strip()))
    return cmd


def generate(minor, pin_cmd, cases=None, differs_fn=None, message_only_fn=None):
    cases = corpus() if cases is None else cases
    differs_fn = differs if differs_fn is None else differs_fn
    message_only_fn = message_only if message_only_fn is None else message_only_fn
    pin = run_outcomes(pin_cmd, cases)
    here = run_outcomes([sys.executable], cases)
    rows, msgs = [], []
    for c, a, b in zip(cases, pin, here):
        if differs_fn(a, b):
            rows.append({"op": c[0], "pattern": c[1], "flags": c[2], "subject": c[3], "extra": c[4],
                         "pin": a, "minor": b})
        elif message_only_fn(a, b):
            msgs.append({"op": c[0], "pattern": c[1], "flags": c[2], "subject": c[3], "extra": c[4],
                         "pin": a, "minor": b})
    spin = semantics_pin()
    return {
        "pin": {"python": spin["python"], "sre_magic": spin["sre_magic"]},
        # keyed by the MINOR, never the patch (the list's bytes are patch-independent; the patch is stdout provenance)
        "interpreter": {"python": minor},
        "claim": ("`re` ENGINE differences between this CPython minor and the pinned 3.14.7 over the regex spec's corpus "
                  "(the census, the SPOT rows, the \\z / \\B rows, a seeded generated set): a row is a value, "
                  "raise-vs-return, exception-KIND (re.error == PatternError) or position difference; message-text-only "
                  "differences are under message_only (U-1.5: message text is the host's). Exact per case; outside "
                  "the corpus the claim is the kernel's pin, not this list."),
        "counts": {"cases": len(cases), "rows": len(rows), "message_only": len(msgs)},
        "rows": rows,
        "message_only": msgs,
    }


def render(doc):
    js = (json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")
    lines = ["# `re` engine divergence: CPython %s vs the pin (CPython %s, sre MAGIC %s)"
             % (doc["interpreter"]["python"], doc["pin"]["python"], doc["pin"]["sre_magic"]), "",
             "Generated by `scripts/gen_re_engine_divergence.py`; do not edit. " + doc["claim"], "",
             "| what | n |", "|---|---|"]
    lines += ["| `%s` | %s |" % (k, v) for k, v in sorted(doc["counts"].items())]
    lines += ["", "| op | pattern | flags | subject | pin | minor |", "|---|---|---|---|---|---|"]
    for r in doc["rows"]:
        lines.append("| `%s` | `%s` | `%s` | `%s` | `%s` | `%s` |" % (
            r["op"], ascii(r["pattern"]), r["flags"], ascii(r["subject"]), json.dumps(r["pin"]), json.dumps(r["minor"])))
    return js, ("\n".join(lines) + "\n").encode("ascii")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--minor", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--pin-python", default=None, help="the pinned 3.14.7 interpreter command (default: $%s or `py -3.14`)" % PIN_PYTHON_ENV)
    ap.add_argument("--out-root", type=Path, default=OUT_ROOT, help=argparse.SUPPRESS)
    ap.add_argument("--pin-file", type=Path, default=PIN_FILE, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    running = "%d.%d" % sys.version_info[:2]
    if running != a.minor:
        print("gen_re_engine_divergence.py refuses: asked for CPython %s, running %s (run it as `py -%s "
              "scripts/gen_re_engine_divergence.py --minor %s`)" % (a.minor, running, a.minor, a.minor), file=sys.stderr)
        return 2
    try:
        pin_cmd = resolve_pin_python(a.pin_python)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 2
    doc = generate(a.minor, pin_cmd)
    js, md = render(doc)
    d = a.out_root / a.minor
    if a.check:
        probs = []
        for name, data in (("re.json", js), ("re.md", md)):
            p = d / name
            if not p.is_file() or p.read_bytes() != data:
                probs.append("%s differs from the regenerated bytes" % p if p.is_file() else "%s is missing" % p)
        pinned = _load("_pin_for_re_divergence_check", a.pin_file).SEMANTICS_DIVERGENCE.get(a.minor, {}).get("re")
        if pinned != hashlib.sha256(js).hexdigest():
            probs.append("_pin.py SEMANTICS_DIVERGENCE[%r]['re'] = %s != sha256 of the regenerated list %s"
                         % (a.minor, pinned, hashlib.sha256(js).hexdigest()))
        if probs:
            print("re divergence --check RED:\n  " + "\n  ".join(probs), file=sys.stderr)
            return 1
        print("re divergence --check GREEN: %s/re.json reproduced (sha256 %s; %d rows, %d message-only; generated under "
              "CPython %s)" % (a.minor, hashlib.sha256(js).hexdigest(), doc["counts"]["rows"],
                               doc["counts"]["message_only"], platform.python_version()))
        return 0
    d.mkdir(parents=True, exist_ok=True)
    (d / "re.json").write_bytes(js)
    (d / "re.md").write_bytes(md)
    print("wrote %s sha256 %s under CPython %s; counts %s" % (d / "re.json", hashlib.sha256(js).hexdigest(),
                                                               platform.python_version(), json.dumps(doc["counts"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
