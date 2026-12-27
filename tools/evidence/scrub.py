"""The scrub-term set, read from ONE authority: the public-snapshot script (req 8.5).

The snapshot script holds a single ``FORBIDDEN='<ERE>'`` assignment (grepped with
``-i`` over the produced tree) and a list of ``-e 's#<lhs>#<rhs>#g'`` content
substitutions. Invariant (checked here, C32b): the literal prefix of every
substitution left side is matched by FORBIDDEN (case-insensitively), so a record
string the writer accepts can never be rewritten on the mirror.

Fail closed on format drift: zero or several FORBIDDEN assignments, no
substitution, an empty literal prefix, or an ERE construct outside the supported
subset (literals, ``\\.``, ``\\\\``, ``|``) is a ScrubError.

No shipped file carries a literal scrub witness: tests generate witnesses at
runtime from ``Scrub.witnesses()``.
"""
from __future__ import annotations

import re
from pathlib import Path

_FORBIDDEN_LINE = re.compile(r"^FORBIDDEN='([^']*)'\s*$", re.M)
_SUBST = re.compile(r"-e\s+'s#([^#']*)#([^#']*)#g?'")
_STOP = set("[({.*+?|^$")
_ERE_OK = re.compile(r"(?:[A-Za-z0-9_ :/-]|\\[.\\]|\|)+")


class ScrubError(ValueError):
    pass


def literal_prefix(lhs):
    """req 8.5 (N-1): escaped characters are literals; the prefix ends at the first
    UNESCAPED one of ``[ ( { . * + ? | ^ $``."""
    out, i = [], 0
    while i < len(lhs):
        c = lhs[i]
        if c == "\\" and i + 1 < len(lhs):
            out.append(lhs[i + 1])
            i += 2
            continue
        if c in _STOP:
            break
        out.append(c)
        i += 1
    return "".join(out)


def _alt_literal(alt):
    """An ERE alternative of the supported subset -> the literal it matches."""
    return re.sub(r"\\(.)", r"\1", alt)


class Scrub:
    def __init__(self, forbidden, lhs_list):
        self.forbidden = forbidden
        self.rx = re.compile(forbidden, re.I)
        self.lhs = list(lhs_list)

    def search(self, s):
        m = self.rx.search(s)
        return m.group(0) if m else None

    def alternatives(self):
        return forbidden_alternatives(self.forbidden)

    def witnesses(self):
        """One literal string per FORBIDDEN alternative, generated at runtime."""
        return [_alt_literal(a) for a in self.alternatives()]

    def uncovered(self):
        """Substitution left sides whose literal prefix FORBIDDEN does not match (C32b)."""
        bad = []
        for lhs in self.lhs:
            pre = literal_prefix(lhs)
            if not pre or not self.rx.search(pre):
                bad.append(pre or lhs)
        return bad


def forbidden_alternatives(forbidden):
    parts, cur, i = [], [], 0
    while i < len(forbidden):
        c = forbidden[i]
        if c == "\\" and i + 1 < len(forbidden):
            cur.append(forbidden[i:i + 2])
            i += 2
            continue
        if c == "|":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return parts


def parse_text(text):
    found = _FORBIDDEN_LINE.findall(text)
    if len(found) != 1:
        raise ScrubError(f"scrub authority format drift: expected exactly one FORBIDDEN= assignment, "
                         f"found {len(found)}")
    forbidden = found[0]
    if not forbidden or not _ERE_OK.fullmatch(forbidden) or "" in forbidden_alternatives(forbidden):
        raise ScrubError("scrub authority format drift: FORBIDDEN uses an ERE construct outside the "
                         "supported subset (literals, \\., \\\\, |) or has an empty alternative")
    lhs = [m.group(1) for m in _SUBST.finditer(text)]
    if not lhs:
        raise ScrubError("scrub authority format drift: no -e 's#...#...#g' substitution found")
    sc = Scrub(forbidden, lhs)
    bad = sc.uncovered()
    if bad:
        raise ScrubError("scrub rewrites a term FORBIDDEN does not reject: " + ", ".join(bad))
    return sc


def load(root, snapshot_rel="scripts/make-public-snapshot.sh"):
    p = Path(root) / snapshot_rel
    if not p.is_file():
        raise ScrubError(f"scrub authority missing: {snapshot_rel} not found (the dev profile needs it; "
                         f"never a skip)")
    return parse_text(p.read_text(encoding="utf-8", errors="replace"))
