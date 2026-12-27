"""#534 C2: generate the frozen, sha-pinned corpus (plan C2) from the pinned CORE-MATH `.wc` files.

    python tests/pythscribe/crm/gen_corpus.py --wc-root <core-math clone at 708e86ef> [--full-wc]

Tiers per routine (requirements §4.6, validation V-C1):
  W  CORE-MATH's published worst cases: every row of a `.wc` file under 300k rows; a deterministic
     stratified 50k sample of each larger one (every k-th row + the first and last 2,000 rows, so the
     files' leading special and trailing underflow/overflow sections are kept whole);
  T  (`pow`) every #493a D5p row (`pow_specials.json`), the ties, the int-base D5p rows, the V-C0.4
     subnormal double-rounding witness, and the overflow/underflow-boundary rows of a targeted search;
  R  a seeded random set (seed 534): raw bit patterns, log-uniform, subnormals, near 1, the domain
     boundaries, trig huge arguments, asin/acos near ±1, the H8 cast rows, the atan2 t == 0 /
     corr == 0 / subnormal-quotient rows, the pow / powf `exact` restore rows;
  S  the Annex F special-value grid (60+ rows per routine);
  F  (`powf`) the binary32 `.wc` sample, the two f64-then-demote double-rounding witnesses, the NumPy
     fast-path inputs, the f32 subnormal witness, a seeded f32 random set.

Every expected value is `cr_ref` (canonical NaN). `--full-wc` also computes the per-function digest of
the FULL `.wc` file (the release-local job's expectation). Writes `corpus/<f>.crmc.gz` and
`corpus/MANIFEST.json`. Parallel: at most 4 worker processes (MEMORY: cap subprocess resources).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing as mp
import random
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import corpus_io  # noqa: E402
import cr_ref  # noqa: E402
import wc_format  # noqa: E402

REPO = HERE.parents[2]
CORPUS = HERE / "corpus"
ARITY = {"atan2": 2, "pow": 2, "powf": 2}
ROUTINES = ["exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow", "powf"]
WC_WHOLE_BELOW = 300_000
WC_SAMPLE = 50_000
SEED = 534
F64 = cr_ref.float_to_bits


def wc_path(root: Path, f: str) -> Path:
    return root / "src" / ("binary32/pow/powf.wc" if f == "powf" else f"binary64/{f}/{f}.wc")


def sample(rows: list, n: int = WC_SAMPLE) -> list:
    if len(rows) < WC_WHOLE_BELOW:
        return rows
    k = math.ceil(len(rows) / n)
    keep = set(range(0, len(rows), k)) | set(range(2000)) | set(range(len(rows) - 2000, len(rows)))
    return [rows[i] for i in sorted(keep)]


def b64(x: float) -> int:
    return F64(x)


def b32(x: float) -> int:
    return cr_ref.float_to_bits(x, 32)


def rnd_finite_bits(r: random.Random, w: int = 64) -> int:
    while True:
        b = r.getrandbits(w)
        if not (cr_ref.is_nan(b, w) or cr_ref.is_inf(b, w)):
            return b


def r_tier(f: str, r: random.Random) -> list[tuple[int, tuple[int, ...]]]:
    rows: list[tuple[int, tuple[int, ...]]] = []
    add = lambda *a: rows.append((0, tuple(a)))  # noqa: E731
    lu = lambda lo, hi: math.copysign(2.0 ** r.uniform(lo, hi), r.choice((-1, 1)))  # noqa: E731
    if f in ARITY and f != "powf":
        for _ in range(1500):
            add(rnd_finite_bits(r), rnd_finite_bits(r))
        if f == "pow":
            for _ in range(800):
                add(b64(abs(lu(-60, 60))), b64(lu(-8, 8)))
            for _ in range(400):  # negative bases with integral exponents, near-integer exponents
                k = r.randint(-60, 60)
                add(b64(-abs(lu(-20, 20))), b64(float(k)))
                add(b64(abs(lu(-20, 20))), b64(math.nextafter(float(k), r.choice((-math.inf, math.inf)))))
            for _ in range(400):  # x near 1, large |y| (the over/underflow neighbourhood)
                x = 1.0 + r.choice((-1, 1)) * r.randint(1, 1 << 20) * 2.0 ** -52
                add(b64(x), b64(lu(30, 63)))
            for x in (0.5, 0.9999999999999999, 1.0000000000000002, 2.0, -2.0, -0.5, 1.5, 0.75):  # H8
                for y in (2.0 ** 31, 2.0 ** 53, 2.0 ** 63, 2.0 ** 64, 2.0 ** 70, 2.0 ** 1000):
                    add(b64(x), b64(y))
                    add(b64(x), b64(-y))
            for x, y in ((3.0, 34.0), (4097.0, 2.0), (2.0, 0.5), (16.0, 0.25), (1e-160, 2.0), (2.0 ** -537, 2.0)):
                add(b64(x), b64(y))  # the exact / is_exact restore rows (pow.c :1757 / :1773)
        else:  # atan2(y, x)
            for _ in range(800):
                add(b64(lu(-1000, 1000)), b64(lu(-1000, 1000)))
            for _ in range(300):  # t == 0: |y| tiny, |x| huge (the quotient underflows to 0)
                add(b64(lu(-1074, -1000)), b64(lu(100, 1020)))
            for _ in range(300):  # corr == 0: an exact small quotient t = y / x
                x = lu(-200, 200)
                t = r.randint(1, 1 << 20) * 2.0 ** r.randint(-60, -27)
                add(b64(t * x), b64(abs(x)))
            for _ in range(300):  # a subnormal quotient
                add(b64(lu(-1074, -1022)), b64(lu(0, 52)))
        return rows
    for _ in range(1500):
        add(rnd_finite_bits(r))
    for _ in range(600):
        add(b64(lu(-1074, 1023)))
    for _ in range(300):
        add(r.randint(1, (1 << 52) - 1) | (r.getrandbits(1) << 63))  # subnormals
    for _ in range(300):
        add(b64(1.0 + r.uniform(-2.0 ** -20, 2.0 ** -20)))
    if f == "exp":
        for _ in range(400):
            add(b64(r.uniform(700.0, 709.79)))
            add(b64(r.uniform(-745.2, -700.0)))
    if f in ("sin", "cos", "tan"):
        for e in (63, 64, 100, 500, 1000, 1023):  # H8 huge arguments
            for _ in range(40):
                add(b64(math.copysign(r.uniform(1.0, 2.0) * 2.0 ** e, r.choice((-1, 1)))))
        for k in range(1, 400):  # near multiples of pi/2 (the argument-reduction stress)
            add(b64(math.nextafter(k * math.pi / 2, r.choice((-math.inf, math.inf)))))
    if f in ("asin", "acos"):
        for _ in range(400):
            add(b64(math.copysign(1.0 - r.randint(1, 1 << 30) * 2.0 ** -53, r.choice((-1, 1)))))
    if f in ("log", "log2", "log10"):
        for _ in range(400):
            add(b64(abs(lu(-1074, 1023))))
    while len(rows) < 3100:  # the V-C1 floor is 3,000 R rows: pad with moderate magnitudes
        add(b64(lu(-30, 30)))
    return rows


S_BASE = [0.0, math.inf, math.nan, 2.2250738585072014e-308, 5e-324, 1.7976931348622157e308, 1.0, 0.5, 2.0,
          math.pi, math.pi / 2, math.e, 10.0, 1e-300, 1e300, 0.1, 3.0, 709.782712893384, 745.1332191019411,
          1.0000000000000002, 0.9999999999999999, 2.0 ** -1022 * 1.5, 2.0 ** 52, 2.0 ** 53, 2.0 ** 63,
          2.0 ** 1023, 1e-10, 1e10, 100.0, 1e22]


def s_tier(f: str) -> list[tuple[int, tuple[int, ...]]]:
    vals = []
    for v in S_BASE:
        vals += [b64(v), b64(v) | (1 << 63)]
    vals.append(0x7FF0000000000001)  # a signalling NaN
    vals.append(0x7FF800000000DEAD)  # the payload-NaN row of W-C1
    if f in ("asin", "acos"):
        vals += [b64(math.nextafter(1.0, 2)), b64(math.nextafter(1.0, 0)), b64(-math.nextafter(1.0, 2)), b64(-math.nextafter(1.0, 0))]
    if f in ("log", "log2", "log10"):
        vals += [b64(-1.0)]
    if f not in ARITY:
        return [(0, (v,)) for v in dict.fromkeys(vals)]
    grid = [b64(v) for v in (0.0, -0.0, math.inf, -math.inf, math.nan, 1.0, -1.0, 0.5, -0.5, 2.0, -2.0,
                             5e-324, 1.7976931348622157e308, 3.0, -3.0)]
    return [(0, (a, b)) for a in grid for b in grid]


def t_tier() -> list[tuple[int, tuple[int, ...]]]:
    """pow: every #493a D5p row (`pow_specials.json`, op pow and mpow share the inputs), the ties, the
    V-C0.4 witness and the boundary search."""
    d = json.loads((REPO / "tests/pythscribe/pow_specials.json").read_text())
    rows: list[tuple[int, tuple[int, ...]]] = []

    def num(s: str):
        t = s.strip()
        if t in ("True", "False"):
            return (1.0 if t == "True" else 0.0), 1
        if any(c in t.lower() for c in ".einfa"):
            return float(t), 0
        return float(int(t)), 1

    seen = set()
    for row in d["rows"]:
        (x, xi), (y, _) = num(row["x"]), num(row["y"])
        key = (xi, b64(x), b64(y))
        if key not in seen:
            seen.add(key)
            rows.append((xi, (b64(x), b64(y))))
    for x, y, xi in ((0.5, 1075.0, 0), (-0.5, 1075.0, 0), (2.0, -1075.0, 0), (-2.0, -1075.0, 0), (0.25, 537.5, 0),
                     (2.0, -1075.0, 1), (-2.0, -1075.0, 1), (134217727.0, 2.0, 0), (3.0, 34.0, 0),
                     (68718952449.0, 1.5, 0), (0.5, 1074.0, 0), (float.fromhex("0x1.deeea11683f49p-537"), 2.0, 0),
                     (81.0, 1.25, 0), (6561.0, 1.25, 0), (9.0, 2.5, 0)):
        key = (xi, b64(x), b64(y))
        if key not in seen:
            seen.add(key)
            rows.append((xi, (b64(x), b64(y))))
    # the overflow / underflow boundary: x = 1 + k*2^-52, y with y*log(x) within an ulp of log(DBL_MAX)
    lmax, lmin = math.log(1.7976931348622157e308), math.log(2.0 ** -1074)
    for k in range(1, 101):
        for sgn in (1, -1):
            x = 1.0 + sgn * k * 2.0 ** -52
            lx = math.log(x)
            for target in (lmax, lmin):
                y = target / lx
                for yy in (math.nextafter(y, -math.inf), y, math.nextafter(y, math.inf)):
                    key = (0, b64(x), b64(yy))
                    if key not in seen:
                        seen.add(key)
                        rows.append((0, (b64(x), b64(yy))))
    return rows


def f_extra() -> list[tuple[int, tuple[int, ...]]]:
    xs = [("0x1.1efefp+1", "0x1.61eb2p+3"), ("0x1.865b6ep+1", "0x1.e73794p+4"), ("0x1.2236b6p-71", "0x1p+1")]
    rows = [(0, (b32(float.fromhex(a)), b32(float.fromhex(b)))) for a, b in xs]
    for a, b in ((-0.0, 0.5), (-math.inf, 0.5), (3.0, 2.0), (3.0, -1.0), (4097.0, 2.0), (2.0, 0.5)):
        rows.append((0, (b32(a), b32(b))))
    r = random.Random(SEED + 32)
    for _ in range(4000):
        rows.append((0, (rnd_finite_bits(r, 32), rnd_finite_bits(r, 32))))
    for _ in range(1000):
        rows.append((0, (b32(abs(math.copysign(2.0 ** r.uniform(-30, 30), 1))), b32(r.uniform(-20, 20)))))
    return rows


def _cr_chunk(job):
    f, chunk = job
    w = 32 if f == "powf" else 64
    return [cr_ref.canonical(cr_ref.cr(f, args), w) for args in chunk]


def evaluate(pool, f: str, args_list: list[tuple[int, ...]]) -> list[int]:
    step = 2000
    jobs = [(f, args_list[i:i + step]) for i in range(0, len(args_list), step)]
    out: list[int] = []
    for part in pool.imap(_cr_chunk, jobs):
        out.extend(part)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wc-root", type=Path, required=True)
    ap.add_argument("--full-wc", action="store_true")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    CORPUS.mkdir(exist_ok=True)
    man_path = CORPUS / "MANIFEST.json"
    manifest = json.loads(man_path.read_text()) if man_path.is_file() else {"schema": 1, "functions": {}}
    manifest.update({"about": "#534 C2 frozen corpus (tests/pythscribe/crm/gen_corpus.py). Expected values: cr_ref "
                              "(mpmath Ziv, IEEE rounding, canonical NaN). W rows are CORE-MATH data (see NOTICE).",
                     "core_math_pin": "708e86ef634414431070336099bb5745f061dc21", "seed": SEED})
    with mp.Pool(4) as pool:
        for f in a.only or ROUTINES:
            t0 = time.time()
            w = 32 if f == "powf" else 64
            arity = ARITY.get(f, 1)
            wc_text = wc_path(a.wc_root, f).read_bytes()
            wc_rows = wc_format.parse_wc(wc_text.decode(), arity, f32=(w == 32))
            r = random.Random(f"{SEED}:{f}")
            tiers_in: dict[str, list[tuple[int, tuple[int, ...]]]] = {"W": [(0, x) for x in sample(wc_rows)]}
            if f == "pow":
                tiers_in["T"] = t_tier()
            if f == "powf":
                tiers_in["F"] = f_extra()
            else:
                tiers_in["R"] = r_tier(f, r)
            tiers_in["S"] = s_tier(f) if f != "powf" else [(0, (b32(a_), b32(b_))) for a_ in (0.0, -0.0, math.inf, -math.inf, math.nan, 1.0, -1.0, 0.5, 2.0)
                                                         for b_ in (0.0, -0.0, math.inf, -math.inf, math.nan, 1.0, -1.0, 0.5, 2.0)]
            tiers = {}
            for name, rows in tiers_in.items():
                exp_ = evaluate(pool, f, [x for _, x in rows])
                tiers[name] = [(fl, x, e) for (fl, x), e in zip(rows, exp_)]
            out = CORPUS / f"{f}.crmc.gz"
            corpus_io.write(out, f, w, arity, tiers)
            ent = manifest["functions"].get(f, {})
            ent.update({"file": out.name, "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                        "tiers": {k: len(v) for k, v in tiers.items()},
                        "wc": {"path": str(wc_path(Path("."), f).as_posix()), "sha256": hashlib.sha256(wc_text).hexdigest(),
                               "rows": len(wc_rows), "committed": len(tiers["W"])}})
            if a.full_wc:
                if len(tiers["W"]) == len(wc_rows):
                    full = [e for _, _, e in tiers["W"]]
                else:
                    full = evaluate(pool, f, wc_rows)
                ent["wc"]["full_digest_cr_ref"] = corpus_io.result_digest(full, w)
            manifest["functions"][f] = ent
            print(f"{f}: {ent['tiers']} in {time.time() - t0:.0f}s", flush=True)
            man_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
