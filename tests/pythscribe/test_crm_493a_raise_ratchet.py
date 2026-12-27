"""#534 r1 S4: the cross-spec RED ratchet for #493a's raising cells (OWNER: #493a, spec
`specs/23-09-26-lib-493a-scalar-numeric-repr`, the D5b / D5p raising cells; the #534 close may NOT claim
"values = CPython" on these rows).

Through the pip `@wasm` path (`py -3.14`, compile-on-first-call, server mode) a math kernel returns the raw
IEEE value (`inf` / `nan`) where CPython raises `OverflowError` / `ValueError` / `ZeroDivisionError` or
returns a `complex`: the raising cells are not built yet (#493a). The behaviour is PRE-EXISTING on main
(main's host import gives the same `_jsmath` JS-semantics value); #534 does not change it. The ratchet:

* the row set is every committed corpus row of tiers S (the Annex F special-value grid), T (pow) and R (the
  seeded random set) on which the pip outcome differs from THIS interpreter's CPython outcome in OCCURRENCE
  (value vs raise / complex) -- pinned in `crm/ratchet_493a_error_occurrence.json`: S and T row by row with
  both outcomes, R exactly by a set digest (+ per-class counts, so a move names its class);
* RED-pinned and TWO-SIDED: a pinned row whose pip outcome changes (e.g. #493a lands its raising cell) is RED
  ("remove it from the ratchet"), and an UNPINNED row that diverges in occurrence is RED (a new hole);
* value rows (CR != this libm, the licensed class) are NOT in it: they are the divergence list's job.

Regenerate (reviewed): PYTHSCRIBE_RATCHET_WRITE=1 py -3.14 -m pytest tests/pythscribe/test_crm_493a_raise_ratchet.py
"""
from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)

CRM = REPO / "tests" / "pythscribe" / "crm"
sys.path.insert(0, str(CRM))
import corpus_io  # noqa: E402
import gen_divergence  # noqa: E402
import py_outcomes  # noqa: E402

COMMITTED = CRM / "ratchet_493a_error_occurrence.json"
# r2 S-r2-2: the real test reads the ratchet from this FILE; the override exists so the paired control can feed
# the SAME test a planted copy (`test_the_ratchet_is_two_sided_on_the_committed_file`)
RATCHET = Path(os.environ.get("PYTHSCRIBE_CRM_RATCHET") or COMMITTED)
PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
OWNER = "#493a (specs/23-09-26-lib-493a-scalar-numeric-repr: the D5b / D5p raising cells)"
TIERS = ("S", "T", "R")
INT_EXP_CAP = 10 ** 4  # an int-flagged base (D5p) larger than this is skipped (no huge int ** float)

KERNELS = "import math\nfrom pythscribe import wasm\n\n" + "".join(
    f"@wasm\ndef k_{g}(x: float) -> float:\n    return math.{g}(x)\n\n" for g in py_outcomes.ONE_ARG
) + ("@wasm\ndef k_atan2(y: float, x: float) -> float:\n    return math.atan2(y, x)\n\n"
     "@wasm\ndef k_mpow(x: float, y: float) -> float:\n    return math.pow(x, y)\n\n"
     "@wasm\ndef k_pow(x: float, y: float) -> float:\n    return x ** y\n")


def _f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def outcome(fn, args) -> tuple:
    from pythscribe.runtime import WasmRefused

    try:
        r = fn(*args)
    except (ValueError, OverflowError, ZeroDivisionError) as e:
        return ("raise", type(e).__name__)
    except WasmRefused as e:  # #493a channel R (C.19): the kernel refuses, never a value
        return ("refused", e.wasm_channel)
    if isinstance(r, complex):
        return ("complex",)
    return ("value", py_outcomes.NAN if r != r else py_outcomes.bits(float(r)))


def rows():
    for f in py_outcomes.ONE_ARG + ("atan2", "pow"):
        c = corpus_io.read(CRM / "corpus" / f"{f}.crmc.gz")
        ops = ("math.atan2",) if f == "atan2" else (("pow", "mpow") if f == "pow" else ("math." + f,))
        for t in TIERS:
            for fl, args, _ in c["tiers"].get(t, []):
                if fl & 1 and abs(_f(args[0])) > INT_EXP_CAP:
                    continue
                for op in ops:
                    yield op, t, fl, args


def kernel_for(mod, op):
    return getattr(mod, {"math.atan2": "k_atan2", "mpow": "k_mpow", "pow": "k_pow"}.get(op) or "k_" + op[5:])


def key(op, fl, args) -> str:
    return f"{op}|{fl}|" + ",".join("%016x" % a for a in args)


def listed_error_rows() -> dict:
    """The divergence list's OWN error rows (kind error-occurrence / error-kind) of THIS platform: CR's raise /
    complex outcome where this libm returns a value (or another class), e.g. `pow` just past DBL_MAX, which CR
    rounds to inf (OverflowError) and UCRT returns finite. That is the licensed CR != libm class, not a raising-
    cell hole: a row where pip gives EXACTLY the listed CR outcome is the list's job, never a ratchet row."""
    p = gen_divergence.list_path()
    if not p.is_file() or os.environ.get("PYTHSCRIBE_CRM_LICENSING") == "off":  # "off": the paired control only
        return {}
    return {key(r["op"], int(r["int_base"]), [int(a, 16) for a in r["args"]]): r["cr"]
            for r in gen_divergence.decode(p.read_bytes()) if r["kind"] != "value"}


def as_listed(pip: tuple) -> str | None:
    """The divergence list's spelling of a non-value pip outcome (`OverflowError` / ... / `complex`)."""
    if pip[0] == "raise":
        return pip[1]
    if tuple(pip) == ("refused", "R"):
        return "complex"
    return None


def agree(cp: tuple, pip: tuple) -> bool:
    """#493a A-M3b (the main bdc5b520 merge, the raising cells landed): the pip outcome AGREES with CPython's
    when both are values (bits are NOT compared: CR != this libm is the divergence list's licensed class), both
    raise the SAME class (C4 error-kind, not only occurrence), or CPython returns a complex and the kernel
    refuses through channel R (C.19, the `complex-result` contract). Anything else is a ratchet row."""
    if cp[0] == "value" or pip[0] == "value":
        return cp[0] == pip[0]
    if cp[0] == "complex":
        return tuple(pip) == ("refused", "R")
    return tuple(cp) == tuple(pip)


def test_493a_error_occurrence_ratchet(tmp_path, monkeypatch, import_source):
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")
    gate(sys.version_info[:2] == (3, 14), "the ratchet's CPython outcomes are pinned on CPython 3.14 (PYTHS_ORACLE_PYTHON)")
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    from pythscribe import binding_of

    mod = import_source(KERNELS, "ratchet493a")
    seen: dict[str, dict] = {}
    licensed = listed_error_rows()
    n = n_licensed = 0
    for op, t, fl, args in rows():
        n += 1
        a = [_f(x) for x in args]
        if fl & 1:
            a[0] = int(a[0])  # the D5p int base: the pip kernel takes the float, CPython the int (as the corpus)
        cp = py_outcomes.cpython_outcome(op, fl, tuple(args))
        pip = outcome(kernel_for(mod, op), [float(v) for v in a])
        if not agree(cp, pip):
            if licensed.get(key(op, fl & 1, args)) == as_listed(pip):
                n_licensed += 1
                continue
            seen[key(op, fl, args)] = {"op": op, "tier": t, "args": ["%016x" % x for x in args],
                                       "int_base": bool(fl & 1), "cpython": list(cp), "pip": list(pip)}
    for k in {kk for kk in dir(mod) if kk.startswith("k_")}:
        b = binding_of(getattr(mod, k))
        assert b.mode == "server" and b.python_calls == 0, (k, b.mode, b.fallback_reason, b._jit_reason)
    assert n > 3000, f"only {n} rows driven: the ratchet is vacuous"
    listed = {k: v for k, v in seen.items() if v["tier"] in LISTED_TIERS}
    digested = {k: v for k, v in seen.items() if v["tier"] not in LISTED_TIERS}
    if os.environ.get("PYTHSCRIBE_RATCHET_WRITE") == "1":
        assert RATCHET == COMMITTED, "regeneration writes the committed file only"
        RATCHET.write_text(json.dumps({
            "owner": OWNER, "spec": "#534 r1 S4", "tiers": list(TIERS), "rows_driven": n,
            "listed_tiers": list(LISTED_TIERS), "rows": [listed[k] for k in sorted(listed)],
            "digested": {"sha256": set_digest(digested), "n": len(digested), "classes": classes(digested)},
        }, indent=1) + "\n", encoding="utf-8")
    pinned = json.loads(RATCHET.read_text(encoding="utf-8"))
    assert pinned["owner"] == OWNER and pinned["rows_driven"] == n, (pinned["rows_driven"], n)
    want = {key(r["op"], int(r["int_base"]), [int(x, 16) for x in r["args"]]): r for r in pinned["rows"]}
    problems = compare(listed, want)
    if problems:  # every side reported in full (pytest truncates a long assert message)
        pytest.fail("\n".join(problems), pytrace=False)
    dg = pinned["digested"]
    assert (set_digest(digested), len(digested)) == (dg["sha256"], dg["n"]), (
        f"the R-tier error-occurrence set moved ({OWNER}): pinned {dg['n']} rows {dg['classes']}, "
        f"now {len(digested)} rows {classes(digested)}")
    # #493a A-M3b: the raising cells landed (main bdc5b520 merge): the r1 S4 floor (176 rows) is retired with the
    # rows it counted (727 listed + 8563 digested -> 0). Non-vacuity is now (a) the rows driven above, (b) the
    # licensed rows actually met (every one of them is a row the raising cells decide), and (c) the paired control
    # below, which turns the licensing off and must surface them as NEW.
    # The licensing floor is a property of the platform's divergence list: UCRT's holds the CR-overflow class (pow
    # just past DBL_MAX: CR raises, UCRT returns finite) the floor counts; glibc 2.39's holds 13 error rows, none of
    # them a row this corpus meets (sweep18b A53). Where the list cannot license 200 rows the floor is not asserted
    # (the R-tier digest above still pins the set exactly); the two-sided control below then skips, allow-listed.
    if len(licensed) >= 200:
        assert n_licensed >= 200, f"only {n_licensed} divergence-list error rows met: the licensing is vacuous"
    else:
        assert n_licensed <= len(licensed), (n_licensed, len(licensed))


LISTED_TIERS = ("S", "T")  # pinned row by row; the R tier is pinned EXACTLY by a set digest (+ class counts)


def set_digest(rows: dict) -> str:
    import hashlib

    h = hashlib.sha256()
    for k in sorted(rows):
        h.update(f"{k}|{rows[k]['cpython']}|{rows[k]['pip']}\n".encode())
    return h.hexdigest()


def classes(rows: dict) -> dict:
    out: dict[str, int] = {}
    for r in rows.values():
        c = f"{r['op']}:{'/'.join(map(str, r['cpython'][:2]))}->{r['pip'][0]}"
        out[c] = out.get(c, 0) + 1
    return dict(sorted(out.items()))


def compare(seen: dict, want: dict) -> list[str]:
    new = sorted(set(seen) - set(want))
    fixed = sorted(set(want) - set(seen))
    changed = sorted(k for k in set(want) & set(seen)
                     if seen[k]["pip"] != want[k]["pip"] or seen[k]["cpython"] != want[k]["cpython"])
    p = []
    if new:
        p.append(f"{len(new)} NEW error-occurrence rows (a new silent hole, not #493a's pinned set): {new[:10]}")
    if fixed:
        p.append(f"{len(fixed)} pinned rows now agree with CPython: remove them from the ratchet ({OWNER}): {fixed[:10]}")
    if changed:
        p.append(f"{len(changed)} pinned rows changed outcome: re-review: {changed[:10]}")
    return p


def test_the_ratchet_is_two_sided_on_the_committed_file(tmp_path):
    """The paired control (r2 S-r2-2; re-bound by #493a A-M3b when the raising cells emptied the pinned set),
    through the REAL test via `PYTHSCRIBE_CRM_RATCHET` / `PYTHSCRIBE_CRM_LICENSING`: with the divergence-list
    licensing OFF, the listed CR-raise rows (pip raises where this libm returns a value) are real error-occurrence
    divergences, so a planted copy of `ratchet_493a_error_occurrence.json` holding ONE of them with a FLIPPED pip
    outcome and ONE FAKE row must be RED on all three sides (the other listed rows NEW, the flipped one CHANGED,
    the fake one now-agree-with-CPython); the unedited committed file with licensing ON must be GREEN."""
    import subprocess

    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")
    gate(sys.version_info[:2] == (3, 14), "the ratchet's CPython outcomes are pinned on CPython 3.14")
    gate(gen_divergence.list_path().is_file(), f"no divergence list for {gen_divergence.platform_key()}")
    pinned = json.loads(COMMITTED.read_text(encoding="utf-8"))
    lic = [r for r in gen_divergence.decode(gen_divergence.list_path().read_bytes())
           if r["kind"] == "error-occurrence" and r["tier"] in LISTED_TIERS and r["cr"] == "OverflowError"
           and not r["int_base"] and r["cpython"] not in ("ValueError", "ZeroDivisionError", "OverflowError", "complex")]
    if len(lic) < 2:  # glibc: no CR-overflow licensing rows (see the floor note in the ratchet test)
        pytest.skip(f"#493a licensing control: {gen_divergence.platform_key()} lists {len(lic)} CR-overflow rows "
                    "(the class is UCRT's; the control runs on win-ucrt)")
    flipped = {"op": lic[0]["op"], "tier": lic[0]["tier"], "args": lic[0]["args"], "int_base": False,
               "cpython": ["value", int(lic[0]["cpython"], 16)], "pip": ["value", 0]}
    fake = {"op": "math.exp", "tier": "S", "args": ["0000000000000000"], "int_base": False,
            "cpython": ["raise", "OverflowError"], "pip": ["value", 0]}
    planted = {**pinned, "rows": pinned["rows"] + [flipped, fake]}
    clean = tmp_path / "clean.json"
    clean.write_text(json.dumps(pinned), encoding="utf-8")
    bad = tmp_path / "planted.json"
    bad.write_text(json.dumps(planted), encoding="utf-8")

    def run(path, licensing):
        env = os.environ | {"PYTHSCRIBE_CRM_RATCHET": str(path), "PYTHSCRIBE_PYTHS": str(PYTHS),
               "PYTHSCRIBE_CRM_LICENSING": licensing}
        env.pop("PYTHSCRIBE_RATCHET_WRITE", None)
        return subprocess.run([sys.executable, "-m", "pytest", str(Path(__file__)), "-q", "-p", "no:cacheprovider",
                               "-k", "test_493a_error_occurrence_ratchet"], capture_output=True, text=True,
                              env=env, cwd=str(REPO), timeout=1200)

    ok = run(clean, "on")
    assert ok.returncode == 0, "the unedited copy must be GREEN through the override:\n" + ok.stdout[-2000:]
    r = run(bad, "off")
    out = r.stdout + r.stderr
    assert r.returncode != 0, "the planted ratchet passed the real test"
    assert "NEW error-occurrence rows" in out, "the unlicensed CR-raise rows did not surface as NEW:\n" + out[-3000:]
    assert "pinned rows changed outcome" in out, "the FLIPPED outcome did not surface as CHANGED:\n" + out[-3000:]
    assert "now agree with CPython" in out, "the FAKE row did not surface as FIXED:\n" + out[-3000:]
