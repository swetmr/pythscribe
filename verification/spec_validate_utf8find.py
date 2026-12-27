#!/usr/bin/env python3
"""Stage-3 spec validation (lean-spec-quality) for verification/Utf8Deviation.lean.

The A.4 UTF-8 deviation law (plan/v0.2.10_plan.md §4, Strings bullet). This script
transliterates the Lean models and checks every statement differentially against REAL
CPython on a boundary-heavy generated corpus (ASCII / 2-byte / 3-byte / 4-byte mixes,
the exact Table 3-6 boundary code points, empty needles, absent needles, non-ASCII and
astral needles) and EXHAUSTIVELY on the encoder/decoder domains. A counterexample here
means the STATEMENT (or its transliteration) is wrong. Phase 1 ran it before proving;
phase 2 (statements approved + proved, 2026-10-08) keeps it as the CPython leg of the
binding (L9: never one binding alone — the Lean leg is spec_lean_drift_utf8.py).

Transliterated models (one function each, same names as the Lean):
  utf8Units / utf8Bytes / utf8Encode / utf8Len / utf8Excess / sumWidth /
  isCont / cpOffset / bytesFindSub / u8FindSub / utf8FindFast / utf8FindKernel
  inByteRange / utf8Decode                      (§1b, the INDEPENDENT decoder)
  perm1234 / permutedEncode                     (mutant M9)
  smFindSub (PythExpandVerify, wave 19) / js16FindSub / utf16Units

Oracles: `s.find(t)` (code points), `s.encode().find(t.encode())` (the byte
search a UTF-8 kernel performs — CPython's bytes.find IS a memmem),
`chr(c).encode('utf-8')` (the encoding) and `bytes.decode('utf-8')` (strict
decoding: rejects overlong forms, surrogates, > U+10FFFF, truncation, strays).

Checks, per (hay, needle) corpus pair:
  S0  utf8Encode == s.encode('utf-8')                       (encoding faithful)
  S1  smFindSub == s.find(t)                                 (reference faithful)
  S2  bytesFindSub(enc hay, enc needle) == bytes.find        (byte-search model faithful)
  S3  u8FindSub == (smFindSub).map(i ↦ i + utf8Excess(take i))   [u8FindSub_eq_smFindSub_map]
  S4  bytesFindSub == u8FindSub                              [bytesFindSub_utf8Encode]
  S5  bytes.find == i + excess when found                    [utf8ByteOffset_eq_smFindSub_add_excess]
  S6  cpOffset(enc, utf8Len(take i)) == i for all i ≤ len    [cpOffset_utf8Len_take]
  S7  utf8FindConv == smFindSub                              [utf8FindConv_faithful]
  S8  utf8FindKernel == smFindSub                            [utf8FindKernel_faithful]
  S9  all bytes < 0x80 → bytesFindSub == smFindSub           [utf8Find_ascii_fast_path]
  S10 non-ASCII cp before match → bytes.find ≠ i, > i        [smFindSub_ne_utf8Byte_nonascii]
  S11 utf8Len == len + excess; len(enc) == utf8Len           [utf8Len_eq_length_add_excess, utf8Encode_length]
  S12 utf8Decode(enc hay) == hay                             [utf8Decode_utf8Encode, on the corpus]
  M1–M8  each mutant disagrees with the reference on ≥1 corpus input (kill rate)

EXHAUSTIVE checks (the L5 fix — the encoder's domain is FINITE, so sample nothing):
  E1  utf8Bytes(c) == chr(c).encode()            for EVERY scalar c (1,112,064)
  E2a utf8Decode(chr(c).encode()) == [c]         for EVERY scalar (decoder == CPython on CPython's bytes)
  E2b utf8Decode(utf8Bytes(c)) == [c]            for EVERY scalar (the round trip, Lean theorem's domain)
  E3  utf8Decode(bs) == CPython strict decode    for EVERY 1-byte and 2-byte sequence (65,792)
  E4  utf8Decode(bs) == CPython strict decode    for EVERY 3-byte sequence with lead E0..EF (1,048,576)
  E5  utf8Decode(bs) == CPython strict decode    on the 4-byte grid: lead F0..FF × every 2nd byte ×
                                                 {00,7F,80,8F,90,9F,A0,BF,C0,FF}² (409,600)
  E5b utf8Decode(bs) == CPython strict decode    for EVERY 4-byte sequence with lead F0..F4 and a
                                                 continuation-range 2nd byte 80..BF (5 × 64 × 256²
                                                 = 20,971,520; N2 — the full third/fourth-byte space
                                                 of every well-formed 4-byte lead, not a sample; the
                                                 2nd-byte columns outside 80..BF are in E5). Skipped
                                                 by --quick and --no-exhaustive (release layer only).
  E6  utf8Decode(bs) == None                     for EVERY distinct proper prefix of a valid encoding
                                                 (truncations; also checked == CPython)
  E7  utf8Decode(bs) == CPython strict decode    on seeded random byte strings (malformed-biased) and
                                                 on valid multi-cp encodings with one byte corrupted
  M9  permutedEncoder: #scalars c with utf8Decode(permutedEncode([c])) ≠ [c]  (expect 2: U+1234, U+1235)
      — the corpus kill count is ALSO reported (expected 0: the corpus never draws U+1234/U+1235),
      which is exactly why M9 needs the exhaustive leg, not two more witnesses.
  M10/M11 (2026-10-08 review note 2): the overlong-/surrogate-accepting decoders transliterated
      (ONE marked line each, as in the Lean), killed against the DecodeCanonical predicate —
      `D(bs) = cps` accepted with NOT (every cps scalar AND utf8Encode(cps) == bs) — over the §6
      malformed witnesses (every mode) and the whole E4 3-byte domain (exhaustive modes).
  M12 (review B1): the M1 byte-offset kernel killed ONLY on corpus pairs with |needle| ≥ 2 — the
      panel's check that the corpus discriminates a `needle.length ≤ 1`-weakened FindFaithful.
  DOMAIN COUNTS (review note 1; T8: count, don't time): every exhaustive leg's input count is
      asserted against EXPECTED_DOMAIN (E1/E2 1,112,064; E3 65,792; E4 1,048,576; E5 409,600;
      E5b 20,971,520; E6 17,651; E7 150,020). A shrunk generator is RED even when every remaining
      input agrees with CPython. Control: `--mutant shrunk-domain` (E4 without lead E0: 983,040).

Paired negative controls (the anti-vacuity rule d′ — the validator must go RED when the model is wrong):
  IN-RUN (every run, no flag): the E1 scan is re-run with the permuted encoder and MUST report
                              exactly {U+1234, U+1235}; anything else prints `PAIRED CONTROL FAILED`
                              and the run is RED. The real E1 and the control share ONE scan function,
                              so a gutted scan cannot stay green: it would also fail to see the mutant.
  --mutant permuted-encoder   inject utf8Bytes ∘ perm1234 (codex's L5 satisfier). MUST go RED at
                              U+1234 in E1 (encoder ≠ CPython) and E2b (round trip).
  --mutant permuted-pair      inject the permutation into BOTH encoder and decoder (a SYNCHRONISED
                              bug). The round trip E2b stays GREEN — Lean alone cannot see this —
                              but E1 and E2a (both vs CPython) MUST go RED at U+1234. L9: never one
                              binding alone.

LEG SET (r5): after the exhaustive layer the set of legs that RAN is asserted equal to the mode's leg set
  (quick = E1–E7 without E5b; full = all), so a deleted or mis-indented leg is RED even when every remaining
  leg is green at its full domain size. Control: `--mutant dropped-leg` (E6 absent from the table) MUST be RED.

Run:  py -3.14 verification/spec_validate_utf8find.py [N_RANDOM] [SEED] [--mutant NAME] [--quick | --no-exhaustive]
  (default = FULL: corpus + E1–E7 + E5b, the release.sh Phase-6 layer, ~2 min;
   --quick = corpus + E1–E7 without E5b, the every-run lean_gate.sh layer, ~30 s;
   --no-exhaustive = corpus only, dev iteration; the in-run control runs in every mode)
"""
from __future__ import annotations

import random
import sys

# ---------------------------------------------------------------- Lean models

def utf16Units(cp: int) -> int:
    return 2 if cp >= 0x10000 else 1


def utf8Units(cp: int) -> int:
    return 1 if cp < 0x80 else 2 if cp < 0x800 else 3 if cp < 0x10000 else 4


def utf8Bytes_standard(cp: int) -> list[int]:
    n = max(cp, 0)  # Int.toNat
    if n < 0x80:
        return [n]
    if n < 0x800:
        return [0xC0 + n // 0x40, 0x80 + n % 0x40]
    if n < 0x10000:
        return [0xE0 + n // 0x1000, 0x80 + (n // 0x40) % 0x40, 0x80 + n % 0x40]
    return [0xF0 + n // 0x40000, 0x80 + (n // 0x1000) % 0x40, 0x80 + (n // 0x40) % 0x40, 0x80 + n % 0x40]


# `utf8Bytes` is rebound by --mutant (see inject_mutant); every model below calls it by name.
utf8Bytes = utf8Bytes_standard


def utf8Encode(cps: list[int]) -> list[int]:
    out: list[int] = []
    for c in cps:
        out += utf8Bytes(c)
    return out


def utf8Len(cps): return sum(utf8Units(c) for c in cps)
def utf8Excess(cps): return sum(utf8Units(c) - 1 for c in cps)
def sumWidth(W, cps): return sum(W(c) for c in cps)
def isCont(b: int) -> bool: return 0x80 <= b < 0xC0
def cpOffset(bs, j): return sum(1 for b in bs[:j] if not isCont(b))


# ---- §1b: the INDEPENDENT decoder (RFC 3629 §3 / Table 3-7), transliterated case for case.

def inByteRange(b: int, lo: int, hi: int) -> bool:
    return lo <= b <= hi


def utf8Decode_standard(bs: list[int]) -> list[int] | None:
    """Lean `utf8Decode`: Table 3-7 lead/second-byte ranges, mask-and-shift values.
    Iterative form of the Lean structural recursion (same case split, same bits)."""
    out: list[int] = []
    i, n = 0, len(bs)
    while i < n:
        b0 = bs[i]
        if b0 <= 0x7F:
            out.append(b0); i += 1
        elif inByteRange(b0, 0xC2, 0xDF):
            if i + 1 >= n: return None
            b1 = bs[i + 1]
            if not inByteRange(b1, 0x80, 0xBF): return None
            out.append(((b0 & 0x1F) << 6) | (b1 & 0x3F)); i += 2
        elif inByteRange(b0, 0xE0, 0xEF):
            if i + 2 >= n: return None
            b1, b2 = bs[i + 1], bs[i + 2]
            lo = 0xA0 if b0 == 0xE0 else 0x80
            hi = 0x9F if b0 == 0xED else 0xBF
            if not (inByteRange(b1, lo, hi) and inByteRange(b2, 0x80, 0xBF)): return None
            out.append(((b0 & 0x0F) << 12) | ((b1 & 0x3F) << 6) | (b2 & 0x3F)); i += 3
        elif inByteRange(b0, 0xF0, 0xF4):
            if i + 3 >= n: return None
            b1, b2, b3 = bs[i + 1], bs[i + 2], bs[i + 3]
            lo = 0x90 if b0 == 0xF0 else 0x80
            hi = 0x8F if b0 == 0xF4 else 0xBF
            if not (inByteRange(b1, lo, hi) and inByteRange(b2, 0x80, 0xBF) and inByteRange(b3, 0x80, 0xBF)):
                return None
            out.append(((b0 & 0x07) << 18) | ((b1 & 0x3F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F)); i += 4
        else:
            return None   # 80..C1 stray/overlong lead, F5..FF, non-byte
    return out


utf8Decode = utf8Decode_standard


def _decoder_with_3byte_columns(e0_lo: int, ed_hi: int):
    """`utf8Decode_standard` with the 3-byte second-byte columns as PARAMETERS: (0xA0, 0x9F) is the
    real decoder; M10 = (0x80, 0x9F) (overlong `E0 80 80` accepted); M11 = (0xA0, 0xBF) (surrogate
    `ED A0 80` accepted). Mirrors the Lean `utf8DecodeOverlong` / `utf8DecodeSurrogate`, whose ONLY
    change from `utf8Decode` is the marked `lo` / `hi` line."""
    def dec(bs: list[int]) -> list[int] | None:
        out: list[int] = []
        i, n = 0, len(bs)
        while i < n:
            b0 = bs[i]
            if b0 <= 0x7F:
                out.append(b0); i += 1
            elif inByteRange(b0, 0xC2, 0xDF):
                if i + 1 >= n: return None
                b1 = bs[i + 1]
                if not inByteRange(b1, 0x80, 0xBF): return None
                out.append(((b0 & 0x1F) << 6) | (b1 & 0x3F)); i += 2
            elif inByteRange(b0, 0xE0, 0xEF):
                if i + 2 >= n: return None
                b1, b2 = bs[i + 1], bs[i + 2]
                lo = e0_lo if b0 == 0xE0 else 0x80
                hi = ed_hi if b0 == 0xED else 0xBF
                if not (inByteRange(b1, lo, hi) and inByteRange(b2, 0x80, 0xBF)): return None
                out.append(((b0 & 0x0F) << 12) | ((b1 & 0x3F) << 6) | (b2 & 0x3F)); i += 3
            elif inByteRange(b0, 0xF0, 0xF4):
                if i + 3 >= n: return None
                b1, b2, b3 = bs[i + 1], bs[i + 2], bs[i + 3]
                lo = 0x90 if b0 == 0xF0 else 0x80
                hi = 0x8F if b0 == 0xF4 else 0xBF
                if not (inByteRange(b1, lo, hi) and inByteRange(b2, 0x80, 0xBF) and inByteRange(b3, 0x80, 0xBF)):
                    return None
                out.append(((b0 & 0x07) << 18) | ((b1 & 0x3F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F)); i += 4
            else:
                return None
        return out
    return dec


utf8DecodeOverlong = _decoder_with_3byte_columns(0x80, 0x9F)    # M10
utf8DecodeSurrogate = _decoder_with_3byte_columns(0xA0, 0xBF)   # M11


def isScalar(c: int) -> bool:
    return 0 <= c <= 0x10FFFF and not (0xD800 <= c <= 0xDFFF)


def decodeCanonical_violated(D, bs: list[int]) -> bool:
    """The Lean `DecodeCanonical D` refuted at `bs`: D accepts it as `cps` with NOT (Scalars cps ∧
    utf8Encode cps = bs). The kill criterion for M10/M11 (same predicate as the Lean stubs, L4)."""
    cps = D(bs)
    return cps is not None and not (all(isScalar(c) for c in cps) and utf8Encode(cps) == bs)


# ---- mutant M9 (codex L5 satisfier, 2026-10-08)

def perm1234(cp: int) -> int:
    return 0x1235 if cp == 0x1234 else 0x1234 if cp == 0x1235 else cp


def permutedEncode(cps: list[int]) -> list[int]:
    return utf8Encode([perm1234(c) for c in cps])


def isPrefix(needle, hay) -> bool:
    return len(needle) <= len(hay) and hay[:len(needle)] == needle


def smFindSub(hay, needle):
    """wave-19 `smFindSub`: first offset where needle is a prefix; None if absent."""
    for i in range(len(hay) + 1):
        if isPrefix(needle, hay[i:]):
            return i
    return None


bytesFindSub = smFindSub  # same first-occurrence recursion over raw bytes


def weighted(hay, needle, W):
    i = smFindSub(hay, needle)
    return None if i is None else sumWidth(W, hay[:i])


def u8FindSub(hay, needle): return weighted(hay, needle, utf8Units)
def js16FindSub(hay, needle): return weighted(hay, needle, utf16Units)


def utf8FindFast(flag, hay, needle):
    bs = utf8Encode(hay)
    r = bytesFindSub(bs, utf8Encode(needle))
    return r if flag else (None if r is None else cpOffset(bs, r))


def utf8FindConv(hay, needle): return utf8FindFast(False, hay, needle)


def utf8FindKernel(hay, needle):
    return utf8FindFast(all(b < 0x80 for b in utf8Encode(hay)), hay, needle)


def utf8UnitsBad3(cp): return 1 if cp < 0x80 else 2 if cp <= 0x800 else 3 if cp < 0x10000 else 4
def utf8UnitsNo4(cp): return 1 if cp < 0x80 else 2 if cp < 0x800 else 3 if cp <= 0x10000 else 4


MUTANTS = {
    "M1 utf8ByteIndex (raw byte offset)": lambda h, n: bytesFindSub(utf8Encode(h), utf8Encode(n)),
    "M2 lyingFlag (flag forced true)": lambda h, n: utf8FindFast(True, h, n),
    "M3 utf16Offset (js16FindSub)": js16FindSub,
    "M4 contCount conversion": lambda h, n: (lambda bs, r: None if r is None else sum(1 for b in bs[:r] if isCont(b)))(
        utf8Encode(h), bytesFindSub(utf8Encode(h), utf8Encode(n))),
}
WIDTH_MUTANTS = {
    "M5 utf16Width": utf16Units,
    "M6 unitWidth": lambda _c: 1,
    "M7 width3Boundary (<= 0x800)": utf8UnitsBad3,
    "M8 width4Boundary (<= 0x10000)": utf8UnitsNo4,
}
M9 = "M9 permutedEncoder (round trip)"
DECODER_MUTANTS = {   # killed against DecodeCanonical (the Lean M10/M11 predicate)
    "M10 overlongAccepting decoder": utf8DecodeOverlong,
    "M11 surrogateAccepting decoder": utf8DecodeSurrogate,
}
M12 = "M12 utf8ByteIndex at |needle|>=2"   # M1's kernel, counted on multi-code-point needles only

# The exhaustive legs' input counts (T8: count, don't time). A generator that silently shrinks a
# domain must be RED even if every remaining input agrees with CPython.
EXPECTED_DOMAIN = {
    "E1/E2a/E2b scalars": 1_112_064,
    "E3 1-&2-byte seqs": 65_792,
    "E4 3-byte E0..EF": 1_048_576,
    "E5 4-byte grid": 409_600,
    "E5b 4-byte F0..F4 x 80..BF x 256^2": 20_971_520,
    "E6 truncations": 17_651,
    "E7 witnesses+random+corrupted": 150_020,
}

# The LEG SET per mode (r5): the keys of `ex` after a run must be EXACTLY these — a deleted leg is RED
# even when every leg that did run is green at its full domain size. quick = all but E5b.
def expected_legs(quick: bool) -> set:
    legs = set(EXPECTED_DOMAIN)
    if quick:
        legs.discard("E5b 4-byte F0..F4 x 80..BF x 256^2")
    return legs


DROPPED_LEG: str | None = None   # set by --mutant dropped-leg (the leg-set control)


# ---------------------------------------------------------------- mutant injection (paired controls)

def inject_mutant(name: str) -> None:
    """Rebind the model under test. `permuted-encoder` = codex's L5 satisfier (encoder only);
    `permuted-pair` = the SYNCHRONISED encoder+decoder permutation the round trip cannot see."""
    global utf8Bytes, utf8Decode, seqs_3_e0_ef, DROPPED_LEG
    if name == "permuted-encoder":
        utf8Bytes = lambda cp: utf8Bytes_standard(perm1234(cp))
    elif name == "permuted-pair":
        utf8Bytes = lambda cp: utf8Bytes_standard(perm1234(cp))
        utf8Decode = lambda bs: (lambda r: None if r is None else [perm1234(c) for c in r])(utf8Decode_standard(bs))
    elif name == "shrunk-domain":
        # DOMAIN-COUNT CONTROL (review note 1): the E4 generator silently drops lead E0 (the overlong
        # 3-byte column). Every remaining input still agrees with CPython, so ONLY the count assertion
        # can make this RED (983,040 != 1,048,576).
        def seqs_3_e0_ef():
            for a in range(0xE1, 0xF0):
                for b in range(0x100):
                    for c in range(0x100):
                        yield [a, b, c]
    elif name == "dropped-leg":
        # LEG-SET CONTROL (r5): the E6 truncation leg's result is dropped from the leg table exactly as a
        # deleted/mis-indented leg would leave it. Every leg that ran is green at its full domain, so ONLY
        # the leg-set assertion can make this RED.
        DROPPED_LEG = "E6 truncations"
    else:
        raise SystemExit(f"unknown --mutant {name!r} (permuted-encoder | permuted-pair | shrunk-domain | dropped-leg)")


# ---------------------------------------------------------------- corpus

BOUNDARY = [0x00, 0x41, 0x7F, 0x80, 0xA9, 0xE9, 0x7FF, 0x800, 0x20AC, 0xD7FF, 0xE000, 0xFFFD, 0xFFFF,
            0x10000, 0x1D538, 0x1F4A9, 0x10FFFF]
BUCKETS = [(0x00, 0x7F), (0x80, 0x7FF), (0x800, 0xD7FF), (0xE000, 0xFFFF), (0x10000, 0x10FFFF)]


def rand_cp(rng):
    if rng.random() < 0.3:
        return rng.choice(BOUNDARY)
    lo, hi = rng.choice(BUCKETS)
    return rng.randint(lo, hi)


def rand_str(rng, maxlen):
    return [rand_cp(rng) for _ in range(rng.randint(0, maxlen))]


FIXED_PAIRS = [("abx", "x"), ("abc", "d"), ("", ""), ("abc", ""), ("", "a"), ("éx", "x"), ("aéx", "x"),
               ("ࠀx", "x"), ("￿x", "x"), ("\U00010000x", "x"), ("\U0001d538x", "x"),
               ("é€\U0001d538x", "x"), ("aéb", "éb"), ("éé", "é"),
               ("x\U0001f4a9y\U0001f4a9", "\U0001f4a9"), ("é", "©")]


def gen_pairs(n, seed):
    rng = random.Random(seed)
    pairs = [([ord(c) for c in s], [ord(c) for c in t]) for s, t in FIXED_PAIRS]
    for _ in range(n):
        hay = rand_str(rng, 8)
        mode = rng.random()
        if mode < 0.5 and hay:          # needle = a real substring (found case)
            a = rng.randint(0, len(hay)); b = rng.randint(a, len(hay))
            needle = hay[a:b]
        elif mode < 0.7:                 # empty needle
            needle = []
        else:                            # random needle (often absent)
            needle = rand_str(rng, 3)
        pairs.append((hay, needle))
    return pairs


# ---------------------------------------------------------------- exhaustive domains
# (shared with spec_lean_drift_utf8.py, which evaluates the LEAN definitions over the same sets)

def all_scalars():
    """Every Unicode scalar value: 0..0x10FFFF minus the surrogates (1,112,064)."""
    for c in range(0x110000):
        if not (0xD800 <= c <= 0xDFFF):
            yield c


def seqs_1_2():
    for a in range(0x100):
        yield [a]
    for a in range(0x100):
        for b in range(0x100):
            yield [a, b]


def seqs_3_e0_ef():
    for a in range(0xE0, 0xF0):
        for b in range(0x100):
            for c in range(0x100):
                yield [a, b, c]


GRID_TAIL = [0x00, 0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC0, 0xFF]


def grid_4byte():
    for a in range(0xF0, 0x100):
        for b in range(0x100):
            for c in GRID_TAIL:
                for d in GRID_TAIL:
                    yield [a, b, c, d]


def grid_4byte_full():
    """E5b (N2): every 4-byte sequence with a well-formed lead F0..F4 and a 2nd byte in 80..BF —
    the complete 3rd/4th-byte space (5 × 64 × 65,536 = 20,971,520)."""
    for a in range(0xF0, 0xF5):
        for b in range(0x80, 0xC0):
            for c in range(0x100):
                for d in range(0x100):
                    yield [a, b, c, d]


def e1_scan(encoder) -> list[int]:
    """E1: the scalars on which `encoder(c)` differs from CPython `chr(c).encode()`. ONE function for
    the real check (expects []) and for the in-run paired control (expects [0x1234, 0x1235] with the
    permuted encoder) — the control therefore exercises the very scan the gate relies on."""
    bad = []
    for c in all_scalars():
        if encoder(c) != list(chr(c).encode("utf-8")):
            bad.append(c)
    return bad


def truncations():
    """Every DISTINCT proper prefix of a valid encoding (CPython's bytes), as a sorted list."""
    seen: set[bytes] = set()
    for c in all_scalars():
        e = chr(c).encode("utf-8")
        for k in range(1, len(e)):
            seen.add(e[:k])
    return [list(p) for p in sorted(seen)]


MALFORMED_WITNESSES = [  # the §6 REJECT pins, in order
    [0xC0, 0x80], [0xC1, 0xBF], [0xE0, 0x80, 0x80], [0xE0, 0x9F, 0xBF], [0xF0, 0x80, 0x80, 0x80],
    [0xF0, 0x8F, 0xBF, 0xBF], [0xED, 0xA0, 0x80], [0xED, 0xBF, 0xBF], [0xF4, 0x90, 0x80, 0x80],
    [0xF5, 0x80, 0x80, 0x80], [0xF8, 0x88, 0x80, 0x80, 0x80], [0xFF], [0xC3], [0xE2, 0x82],
    [0xF0, 0x9D, 0x94], [0x80], [0x61, 0xA9], [0xC3, 0x29], [0xC3, 0xC3, 0xA9], [0xC3, 0xA9, 0xC0, 0x80],
]


def random_malformed(seed, n):
    """Seeded random byte strings biased to the interesting ranges (lead/continuation bytes)."""
    rng = random.Random(seed)
    pool = list(range(0x100)) + [0x80, 0xBF, 0xC0, 0xC1, 0xC2, 0xDF, 0xE0, 0xED, 0xEF, 0xF0, 0xF4, 0xF5] * 8
    out = []
    for _ in range(n):
        out.append([rng.choice(pool) for _ in range(rng.randint(1, 8))])
    return out


def random_corrupted(seed, n):
    """Valid multi-cp encodings with ONE byte overwritten (tests rejection in context)."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        e = list("".join(chr(c) for c in rand_str(rng, 5) if c >= 0x80).encode("utf-8"))
        if not e:
            e = [0xC3, 0xA9]
        e[rng.randrange(len(e))] = rng.randrange(0x100)
        out.append(e)
    return out


def cpy_decode(bs: list[int]) -> list[int] | None:
    """CPython strict UTF-8 decode as a code-point list; None on UnicodeDecodeError."""
    try:
        return [ord(ch) for ch in bytes(bs).decode("utf-8")]
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------- checks

def main():
    args = [a for a in sys.argv[1:]]
    mutant = None
    exhaustive = True
    quick = False
    if "--mutant" in args:
        k = args.index("--mutant"); mutant = args[k + 1]; del args[k:k + 2]
    if "--no-exhaustive" in args:
        exhaustive = False; args.remove("--no-exhaustive")
    if "--quick" in args:
        quick = True; args.remove("--quick")
    mode = "corpus-only (--no-exhaustive)" if not exhaustive else ("quick (E1-E7, no E5b)" if quick else "FULL (E1-E7 + E5b)")
    print(f"[spec-validate-utf8] mode: {mode}")
    if mutant:
        inject_mutant(mutant)
        print(f"*** MUTANT INJECTED: {mutant} (this run MUST be RED) ***")
    n = int(args[0]) if len(args) > 0 else 20000
    seed = int(args[1]) if len(args) > 1 else 20261008
    pairs = gen_pairs(n, seed)
    checks = 0
    fails: list[str] = []
    kills = {k: 0 for k in list(MUTANTS) + [M12] + list(WIDTH_MUTANTS)}
    long_needle_pairs = 0
    seen = {"ascii_found": 0, "nonascii_prefix_found": 0, "absent": 0, "empty_needle": 0,
            "needle_nonascii": 0, "w2": 0, "w3": 0, "w4": 0}

    def chk(name, cond, ctx):
        nonlocal checks
        checks += 1
        if not cond:
            fails.append(f"{name}: {ctx}")

    m9_corpus_kills = 0
    for hay, needle in pairs:
        s = "".join(map(chr, hay)); t = "".join(map(chr, needle))
        bs, bt = s.encode("utf-8"), t.encode("utf-8")
        enc_h, enc_n = utf8Encode(hay), utf8Encode(needle)
        ctx = f"hay={hay} needle={needle}"
        i = s.find(t); i_ref = None if i < 0 else i
        j = bs.find(bt); j_ref = None if j < 0 else j

        chk("S0 utf8Encode==encode", enc_h == list(bs) and enc_n == list(bt), ctx)
        sm = smFindSub(hay, needle)
        chk("S1 smFindSub==str.find", sm == i_ref, ctx)
        bf = bytesFindSub(enc_h, enc_n)
        chk("S2 bytesFindSub==bytes.find", bf == j_ref, ctx)
        u8 = u8FindSub(hay, needle)
        chk("S3 u8FindSub==smFindSub.map(+excess)", u8 == (None if sm is None else sm + utf8Excess(hay[:sm])), ctx)
        chk("S4 bytesFindSub==u8FindSub", bf == u8, ctx)
        if sm is not None:
            chk("S5 bytes.find==i+excess", j_ref == sm + utf8Excess(hay[:sm]), ctx)
        for k in range(len(hay) + 1):
            chk("S6 cpOffset exact", cpOffset(enc_h, utf8Len(hay[:k])) == k, ctx + f" k={k}")
        chk("S7 utf8FindConv==smFindSub", utf8FindConv(hay, needle) == sm, ctx)
        chk("S8 utf8FindKernel==smFindSub", utf8FindKernel(hay, needle) == sm, ctx)
        if all(b < 0x80 for b in enc_h):
            chk("S9 ascii fast path", bf == sm, ctx)
            if sm is not None: seen["ascii_found"] += 1
        if sm is not None and any(c >= 0x80 for c in hay[:sm]):
            chk("S10 nonascii prefix -> byte offset > i", bf is not None and bf > sm and bf != sm, ctx)
            seen["nonascii_prefix_found"] += 1
        chk("S11 utf8Len==len+excess", utf8Len(hay) == len(hay) + utf8Excess(hay) and len(enc_h) == utf8Len(hay), ctx)
        chk("S12 utf8Decode(utf8Encode hay)==hay", utf8Decode(enc_h) == hay, ctx)
        # coverage
        if sm is None: seen["absent"] += 1
        if not needle: seen["empty_needle"] += 1
        if any(c >= 0x80 for c in needle): seen["needle_nonascii"] += 1
        for c in hay:
            w = utf8Units(c)
            if w > 1: seen[f"w{w}"] += 1
        # mutants
        for name, F in MUTANTS.items():
            if F(hay, needle) != sm: kills[name] += 1
        if len(needle) >= 2:
            long_needle_pairs += 1
            if bytesFindSub(enc_h, enc_n) != sm: kills[M12] += 1
        if sm is not None:
            for name, W in WIDTH_MUTANTS.items():
                if sumWidth(W, hay[:sm]) != j_ref: kills[name] += 1
        if utf8Decode(permutedEncode(hay)) != hay: m9_corpus_kills += 1

    print(f"corpus: pairs={len(pairs)} checks={checks} failures={len(fails)} (pairs with |needle|>=2: {long_needle_pairs})")
    print("coverage:", seen)
    # M10/M11 on the §6 malformed witnesses (every mode; the E4 domain adds to it below)
    for name, D in DECODER_MUTANTS.items():
        kills[name] = sum(1 for bs in MALFORMED_WITNESSES if decodeCanonical_violated(D, bs))

    # ------------------------------------------------------------ exhaustive leg
    ex = {}
    m9_exhaustive_kills = 0
    if exhaustive:
        first_fail_before = len(fails)
        for c in e1_scan(utf8Bytes):
            fails.append(f"E1 utf8Bytes!=chr.encode: U+{c:04X} ours={bytes(utf8Bytes(c)).hex(' ')} "
                         f"cpython={chr(c).encode('utf-8').hex(' ')}")
        cnt = 0
        for c in all_scalars():
            e = list(chr(c).encode("utf-8"))
            ours = utf8Bytes(c)
            cnt += 1
            if utf8Decode(e) != [c]:
                fails.append(f"E2a utf8Decode(cpython bytes)!=[c]: U+{c:04X} bytes={bytes(e).hex(' ')} got={utf8Decode(e)}")
            if utf8Decode(ours) != [c]:
                fails.append(f"E2b round trip: U+{c:04X} enc={bytes(ours).hex(' ')} dec={utf8Decode(ours)}")
            if utf8Decode(permutedEncode([c])) != [c]:
                m9_exhaustive_kills += 1
        ex["E1/E2a/E2b scalars"] = cnt; checks += 3 * cnt

        def diff_vs_cpython(tag, seqs, on_each=None):
            k = 0
            for bs in seqs:
                k += 1
                if utf8Decode(bs) != cpy_decode(bs):
                    fails.append(f"{tag} utf8Decode!=CPython: {bytes(bs).hex(' ')} ours={utf8Decode(bs)} cpython={cpy_decode(bs)}")
                if on_each:
                    on_each(bs)
            return k

        def decoder_mutant_kills(bs):
            for name, D in DECODER_MUTANTS.items():
                if decodeCanonical_violated(D, bs):
                    kills[name] += 1
        ex["E3 1-&2-byte seqs"] = diff_vs_cpython("E3", seqs_1_2())
        ex["E4 3-byte E0..EF"] = diff_vs_cpython("E4", seqs_3_e0_ef(), decoder_mutant_kills)
        ex["E5 4-byte grid"] = diff_vs_cpython("E5", grid_4byte())
        if not quick:
            ex["E5b 4-byte F0..F4 x 80..BF x 256^2"] = diff_vs_cpython("E5b", grid_4byte_full())
        tr = truncations()
        k = 0
        for bs in tr:
            k += 1
            if utf8Decode(bs) is not None or cpy_decode(bs) is not None:
                fails.append(f"E6 truncation accepted: {bytes(bs).hex(' ')} ours={utf8Decode(bs)} cpython={cpy_decode(bs)}")
        ex["E6 truncations"] = k
        ex["E7 witnesses+random+corrupted"] = diff_vs_cpython(
            "E7", MALFORMED_WITNESSES + random_malformed(seed, 100_000) + random_corrupted(seed, 50_000))
        if DROPPED_LEG:                      # --mutant dropped-leg: the leg never reaches the table
            ex.pop(DROPPED_LEG)
        checks += sum(v for kk, v in ex.items() if not kk.startswith("E1"))
        print("exhaustive:", ex, f"failures={len(fails) - first_fail_before}")
        # DOMAIN COUNTS (T8): every leg that ran must have seen EXACTLY its expected number of inputs.
        for leg, got in ex.items():
            want = EXPECTED_DOMAIN[leg]
            if got != want:
                fails.append(f"DOMAIN SHRUNK: {leg} saw {got:,} inputs, expected {want:,} -- the exhaustive claim is false")
        print("domain counts:", "all legs at their expected sizes" if not any(f.startswith("DOMAIN") for f in fails)
              else "MISMATCH (see FAIL lines)")
        # LEG SET (r5): the legs that RAN must be exactly the mode's legs -- a deleted leg (a `del`, a mis-indented
        # `if`, a renamed key) is RED even though every remaining leg is green at its full domain size.
        want_legs = expected_legs(quick)
        if set(ex) != want_legs:
            fails.append(f"LEG SET: ran {sorted(ex)} but the {'quick' if quick else 'full'} mode requires "
                         f"{sorted(want_legs)} (missing {sorted(want_legs - set(ex))}, extra {sorted(set(ex) - want_legs)})")
        print("leg set:", "exactly the mode's legs" if set(ex) == want_legs else "MISMATCH (see FAIL lines)")
        kills[M9] = m9_exhaustive_kills
    else:
        kills[M9] = m9_corpus_kills

    print("mutant kill counts (inputs on which the mutant disagrees with the reference):")
    for k, v in kills.items():
        extra = ""
        if k == M9:
            extra = f"   [corpus kills={m9_corpus_kills}; exhaustive-scalar kills={m9_exhaustive_kills}]"
        print(f"  {k:40s} {v:6d}  {'KILLED' if v else 'SURVIVED <-- weak panel'}{extra}")
    for f in fails[:20]:
        print("FAIL", f)
    if len(fails) > 20:
        print(f"... {len(fails) - 20} more failures")
    ok = not fails and all(kills.values()) and all(v > 0 for v in seen.values())

    # ---------------------------------------------------- IN-RUN PAIRED NEGATIVE CONTROL (the anti-vacuity rule d')
    # The E1 scan with codex's L5 permuted encoder MUST report exactly U+1234 and U+1235. It runs on
    # every non-mutant run, through the SAME e1_scan the real E1 uses; a scan that cannot see the
    # planted bug fails here, whatever the real run printed.
    if not mutant:
        got = e1_scan(lambda cp: utf8Bytes_standard(perm1234(cp)))
        if got == [0x1234, 0x1235]:
            print("paired control: permuted-encoder E1 RED at exactly U+1234, U+1235 (as required)")
        else:
            print(f"PAIRED CONTROL FAILED: permuted-encoder E1 scan reported {[hex(c) for c in got[:5]]}"
                  f"{'...' if len(got) > 5 else ''} (expected exactly [0x1234, 0x1235]) -- the scan is not seeing the planted bug")
            ok = False
    print(f"total checks={checks}")
    print("RESULT:", "GREEN" if ok else "RED", "| CPython", sys.version.split()[0],
          f"| mutant={mutant}" if mutant else "")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
