#!/usr/bin/env python3
"""gen_ucd_divergence.py -- the GENERATED per-CPython-minor Unicode-table divergence lists (spec
25-09-26-lib-full-unicode-strings, plan MU0 0.6; requirements R-U-G8, R-U-S6).

Run ONCE PER SUPPORTED MINOR under that interpreter. The pinned 16.0 side is read from the committed blob through
tools/ucd/ucd_ref.py (never from a second interpreter), so both sides are the ones the kernel and the Python body
actually use. For every cp in 0..0x10FFFF and every single-cp observable the tables back, the list records the cps
where interpreter(op, chr(cp)) != pinned(op, cp). The claim it supports is about TABLE differences only: exact per
cp; for a string, a difference implies the string contains a cp of `any` (the converse does not hold). Engine and
library behaviour (the regex engine, the parsers' ASCII grammar) follow CPython 3.14.7 and are outside these lists
(the `re` engine list is the regex spec's, XU-1).

    py -3.12 scripts/gen_ucd_divergence.py --minor 3.12           write pythscribe/_semantics_divergence/3.12/ucd.{json,md}
    py -3.12 scripts/gen_ucd_divergence.py --minor 3.12 --check   regenerate and byte-compare with the committed files
                                                                  and pythscribe/_pin.py SEMANTICS_DIVERGENCE["3.12"]["ucd"]
Exit: 0 ok; 1 --check found a difference; 2 refused / usage / a case-fix source is missing; 3 a pinned count differs.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import platform
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "ucd"))
import ucd_ref  # noqa: E402

MAX_CP = ucd_ref.MAX_CP
OUT_ROOT = REPO / "pythscribe" / "_semantics_divergence"
PIN_FILE = REPO / "pythscribe" / "_pin.py"
SIGMA, FINAL = "Σ", "ς"

# requirements 2.4: the counts measured on CPython 3.12.10 vs 3.14.7 (exhaustive); the generator asserts them.
PINNED_COUNTS = {
    "3.12": {"isalpha": 4924, "isprintable": 5812, "isdigit": 80, "isdecimal": 80, "decimal": 80, "isnumeric": 90,
             "lower": 27, "upper": 27, "casefold": 27, "title": 27, "capitalize": 27, "swapcase": 54,
             "NFD": 20, "NFKC": 36, "NFKD": 56},
}

# The ONE map from a minor to where its `re` case-fix rows live (r5, N-r4-4). 3.11+ keeps them in
# re._casefix._EXTRA_CASES. 3.10's `re` is a single module over sre_compile, whose `_ignorecase_fixes` dict is built from
# its `_equivalences` tuple -- NOT CHECKED LOCALLY (3.10 is not installed on the dev machine; plan 0.6 confirms it at
# install). A missing attribute is a LOUD failure, never "no rows".
CASEFIX_SOURCES = {
    "3.10": ("sre_compile", "_ignorecase_fixes"),
    "3.11": ("re._casefix", "_EXTRA_CASES"),
    "3.12": ("re._casefix", "_EXTRA_CASES"),
    "3.13": ("re._casefix", "_EXTRA_CASES"),
}


class CasefixSourceMissing(Exception):
    pass


def casefix_rows(minor: str, importer=importlib.import_module) -> dict:
    """{key cp: tuple of equivalent cps} of `minor`'s `re` IGNORECASE fixes. Raises CasefixSourceMissing (naming the
    minor and the attribute) when the module or attribute is absent -- never an empty row set."""
    if minor not in CASEFIX_SOURCES:
        raise CasefixSourceMissing(f"no case-fix source is registered for CPython {minor}")
    mod_name, attr = CASEFIX_SOURCES[minor]
    try:
        mod = importer(mod_name)
    except ImportError as e:
        raise CasefixSourceMissing(f"CPython {minor}: cannot import {mod_name} ({e})") from None
    if not hasattr(mod, attr):
        raise CasefixSourceMissing(f"CPython {minor}: {mod_name}.{attr} is absent (the case-fix rows are not where "
                                   f"CASEFIX_SOURCES says)")
    return {int(k): tuple(int(x) for x in v) for k, v in getattr(mod, attr).items()}


def _interp_ops():
    import _sre
    return {
        "isalpha": str.isalpha, "isdecimal": str.isdecimal, "isdigit": str.isdigit, "isnumeric": str.isnumeric,
        "isalnum": str.isalnum, "isspace": str.isspace, "isupper": str.isupper, "islower": str.islower,
        "istitle": str.istitle, "isprintable": str.isprintable, "isidentifier": str.isidentifier,
        "xid_continue": lambda c: ("a" + c).isidentifier(),
        "linebreak": lambda c: len(("a" + c + "b").splitlines()) == 2,
        "lower": str.lower, "upper": str.upper, "casefold": str.casefold, "title": str.title,
        "capitalize": str.capitalize, "swapcase": str.swapcase,
        "cased": lambda c: (c + "a").title()[-1] == "a",
        "case_ignorable": lambda c: (("A" + c + SIGMA).lower()[-1] == FINAL) and not (("0" + c + SIGMA).lower()[-1] == FINAL),
        "decimal": lambda c: unicodedata.decimal(c, -1),
        "NFC": lambda c: unicodedata.normalize("NFC", c), "NFD": lambda c: unicodedata.normalize("NFD", c),
        "NFKC": lambda c: unicodedata.normalize("NFKC", c), "NFKD": lambda c: unicodedata.normalize("NFKD", c),
        "ccc": unicodedata.combining,
        "sre_tolower": lambda c: _sre.unicode_tolower(ord(c)),
        "sre_iscased": lambda c: bool(_sre.unicode_iscased(ord(c))),
    }


def _pinned_ops(u):
    return {
        "isalpha": u.isalpha, "isdecimal": u.isdecimal, "isdigit": u.isdigit, "isnumeric": u.isnumeric,
        "isalnum": u.isalnum, "isspace": u.isspace, "isupper": u.isupper, "islower": u.islower,
        "istitle": u.istitle, "isprintable": u.isprintable, "isidentifier": u.isidentifier,
        "xid_continue": lambda c: u.isidentifier("a" + c),
        "linebreak": lambda c: u.has(ord(c), "linebreak"),
        "lower": u.lower, "upper": u.upper, "casefold": u.casefold, "title": u.title,
        "capitalize": u.capitalize, "swapcase": u.swapcase,
        "cased": lambda c: u.has(ord(c), "cased"),
        "case_ignorable": lambda c: u.has(ord(c), "case_ignorable"),
        "decimal": lambda c: u.decimal(ord(c)),
        "NFC": lambda c: u.normalize("NFC", c), "NFD": lambda c: u.normalize("NFD", c),
        "NFKC": lambda c: u.normalize("NFKC", c), "NFKD": lambda c: u.normalize("NFKD", c),
        "ccc": lambda c: u.ccc(ord(c)),
        "sre_tolower": lambda c: u.simple_lower(ord(c)),
        "sre_iscased": lambda c: u.sre_iscased(ord(c)),
    }


def ranges(cps):
    out = []
    for cp in sorted(cps):
        if out and out[-1][1] == cp - 1:
            out[-1][1] = cp
        else:
            out.append([cp, cp])
    return out


def generate(minor: str, ucd: ucd_ref.UCD, casefix=None):
    interp, pinned = _interp_ops(), _pinned_ops(ucd)
    assert list(interp) == list(pinned)
    chars = [chr(cp) for cp in range(MAX_CP)]
    ops = {}
    for op in interp:
        a, b = interp[op], pinned[op]
        ops[op] = [ord(ch) for ch in chars if a(ch) != b(ch)]
    rows = casefix_rows(minor) if casefix is None else casefix
    pin_rows = ucd.casefix_rows
    ops["casefix"] = sorted(cp for cp in set(rows) | set(pin_rows)
                            if tuple(sorted(rows.get(cp, ()))) != tuple(sorted(pin_rows.get(cp, ()))))
    any_cps = set()
    for v in ops.values():
        any_cps.update(v)
    doc = {
        "pin": ucd_pin(),
        # The list is keyed by (minor, unidata_version) -- the contract R-U-S6 keys on -- never by the exact patch:
        # every 3.12.x carries Unicode 15.0.0, and a patch string in these sha-pinned bytes made `--check` RED on
        # any other 3.12 patch with the content identical (review r1 B3). The patch is provenance only (stdout).
        "interpreter": {"python": minor, "unicode": unicodedata.unidata_version},
        "claim": ("Unicode TABLE differences only: exact per code point for each op; for a string, a difference "
                  "implies the string contains a cp of `any` (not the converse). Engine/library behaviour follows "
                  "CPython 3.14.7 and is outside this list."),
        "ops": {op: ranges(v) for op, v in sorted(ops.items())},
        "counts": {op: len(v) for op, v in sorted(ops.items())},
        "any": ranges(any_cps),
    }
    return doc


def ucd_pin():
    spec = importlib.util.spec_from_file_location("_pin_for_divergence", PIN_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.UCD_PIN


def render(doc) -> tuple[bytes, bytes]:
    js = (json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")
    it = doc["interpreter"]
    lines = [f"# Unicode-table divergence: CPython {it['python']} (Unicode {it['unicode']}) vs the pin "
             f"(CPython {doc['pin']['oracle']}, Unicode {doc['pin']['unicode']})", "",
             "Generated by `scripts/gen_ucd_divergence.py`; do not edit. " + doc["claim"], "",
             "| op | cps that differ |", "|---|---|"]
    lines += [f"| `{op}` | {n:,} |" for op, n in doc["counts"].items()]
    lines += ["", f"`any` (the union): {sum(hi - lo + 1 for lo, hi in doc['any']):,} cps in {len(doc['any'])} ranges.",
              ""]
    return js, "\n".join(lines).encode("ascii")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--minor", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out-root", type=Path, default=OUT_ROOT, help=argparse.SUPPRESS)
    ap.add_argument("--pin-file", type=Path, default=PIN_FILE, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    running = "%d.%d" % sys.version_info[:2]
    if running != a.minor:
        print(f"gen_ucd_divergence.py refuses: asked for CPython {a.minor}, running {running} "
              f"(run it as `py -{a.minor} scripts/gen_ucd_divergence.py --minor {a.minor}`)", file=sys.stderr)
        return 2
    try:
        doc = generate(a.minor, ucd_ref.UCD.load())
    except CasefixSourceMissing as e:
        print(f"gen_ucd_divergence.py: {e}", file=sys.stderr)
        return 2
    want = PINNED_COUNTS.get(a.minor, {})
    bad = {op: (doc["counts"][op], n) for op, n in want.items() if doc["counts"][op] != n}
    if bad:
        print(f"gen_ucd_divergence.py: counts differ from requirements 2.4 for {a.minor}: "
              + ", ".join(f"{op} {got} != {n}" for op, (got, n) in bad.items()), file=sys.stderr)
        return 3
    js, md = render(doc)
    d = a.out_root / a.minor
    if a.check:
        probs = []
        for name, data in (("ucd.json", js), ("ucd.md", md)):
            p = d / name
            if not p.is_file() or p.read_bytes() != data:
                probs.append(f"{p} differs from the regenerated bytes" if p.is_file() else f"{p} is missing")
        spec = importlib.util.spec_from_file_location("_pin_for_divergence_check", a.pin_file)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        pinned_sha = mod.SEMANTICS_DIVERGENCE.get(a.minor, {}).get("ucd")
        if pinned_sha != hashlib.sha256(js).hexdigest():
            probs.append(f"_pin.py SEMANTICS_DIVERGENCE[{a.minor!r}]['ucd'] = {pinned_sha} != sha256 of the "
                         f"regenerated list {hashlib.sha256(js).hexdigest()}")
        if probs:
            print("divergence --check RED:\n  " + "\n  ".join(probs), file=sys.stderr)
            return 1
        print(f"divergence --check GREEN: {a.minor}/ucd.json reproduced (sha256 {hashlib.sha256(js).hexdigest()}; "
              f"generated under CPython {platform.python_version()})")
        return 0
    d.mkdir(parents=True, exist_ok=True)
    (d / "ucd.json").write_bytes(js)
    (d / "ucd.md").write_bytes(md)
    print(f"wrote {d / 'ucd.json'} sha256 {hashlib.sha256(js).hexdigest()} under CPython {platform.python_version()}; "
          f"counts {json.dumps(doc['counts'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
