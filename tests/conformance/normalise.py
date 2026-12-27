"""Named output-normalisation rules for the external-corpus harness (v0.2.10 plan §3 A.11;
plans/PLAN_generic_corpus.md §3).

Every rule is a NAMED, reviewed entry, adopted (or not) from Nuitka's own comparison tool
(`nuitka/tools/testing/OutputComparison.py` @ a839ce06 — see the plan's adopt/reject table). Each has
a pure-Python paired control in tests/pythscribe/test_conformance_harness.py proving it does not mask
a real difference (inputs that differ OUTSIDE what the rule rewrites stay different), and
`--mutant normal:<rule>` disables one rule for a harness run (a corpus row that depends on it goes RED).

  addr          ` at 0x<hex>` -> ` at 0xADDR` in object reprs (Nuitka `instance_re`). Applied to
                stdout on BOTH sides.
  exc_chain     Nuitka's "message only" rule, chain-aware (r1 B2): an uncaught exception's outcome is
                the ORDERED chain of `Type: message` entries with the connective between each pair
                (`@cause` = "The above exception was the direct cause…", `@context` = "During
                handling of the above exception…"). Stack, `File`, code and caret lines are dropped
                (Nuitka `traceback_re` / `syntax_error_caret_re`, in stronger form). Disabled, the
                whole stderr is compared — which never matches across CPython and node.
  did_you_mean  strip CPython's `. Did you mean: '...'?` suffix inside exception messages only
                (Nuitka `did_you_mean_re`).
  d1 / set_order / ulp   the autotester transcript classes (autotester/diffnorm.py), registered here
                for the same control discipline; used by the autotester scorer only.
"""
from __future__ import annotations

import re

RULES = ("addr", "exc_chain", "did_you_mean", "d1", "set_order", "ulp")
DISABLED: set[str] = set()  # set by the harness for `--mutant normal:<rule>`

_ADDR = re.compile(r" at 0x[0-9A-Fa-f]+")
_DID_YOU_MEAN = re.compile(r"\. Did you mean:? '.*?'\?")
_EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*)(?::\s?(.*))?$", re.S)
_TB = "Traceback (most recent call last):"
CONNECTIVES = {
    "The above exception was the direct cause of the following exception:": "@cause",
    "During handling of the above exception, another exception occurred:": "@context",
}


def addr(s: str) -> str:
    return s if "addr" in DISABLED else _ADDR.sub(" at 0xADDR", s)


def did_you_mean(msg: str) -> str:
    return msg if "did_you_mean" in DISABLED else _DID_YOU_MEAN.sub("", msg)


def exc_key(type_name: str | None, message: str | None) -> str:
    """One chain entry: `Type: message` (message after `did_you_mean`); `Type` alone when the
    message is empty (CPython prints no colon then). Dotted type names keep only the last part
    (CPython prints `mod.Cls` for non-__main__ classes; the subject knows only the class name)."""
    t = (type_name or "?").strip().rsplit(".", 1)[-1]
    m = did_you_mean((message or "").strip())
    return f"{t}: {m}" if m else t


def cpython_chain(stderr: str) -> list[str] | None:
    """CPython's uncaught-exception chain from its stderr, in print order (earliest first), e.g.
    ["ZeroDivisionError: division by zero", "@cause", "MyErr: bad"]; None when stderr carries no
    traceback (the program is then an oracle error / a vendor-time exclusion, never scored)."""
    lines = [l.rstrip() for l in (stderr or "").replace("\r\n", "\n").split("\n")]
    if not any(l == _TB for l in lines):
        return None
    segs: list[list[str]] = [[]]
    links: list[str] = []
    for l in lines:
        if l in CONNECTIVES:
            links.append(CONNECTIVES[l])
            segs.append([])
        else:
            segs[-1].append(l)
    out: list[str] = []
    for i, seg in enumerate(segs):
        # the exception text = from the FIRST non-indented line after the frames (the `Type: msg`
        # header) to the end of the segment — so indented message continuation and add_note lines
        # stay part of the message (r4 SF-2), and frame lines (`  File …`, code, carets) never are
        body = [l for l in seg if l.strip()]
        if _TB in body:  # drop any stderr text printed before the traceback header
            body = body[len(body) - body[::-1].index(_TB):]
        head = next((j for j, l in enumerate(body) if not l.startswith((" ", "\t"))), len(body))
        text = "\n".join(body[head:]).strip()
        m = _EXC_LINE.match(text)
        if not m:
            return None
        if i:
            out.append(links[i - 1])
        out.append(exc_key(m.group(1), m.group(2) or ""))
    return out


def subject_chain(raw: list) -> list[str]:
    """The node runner's PYEXC payload ([[type, message], "@cause"|"@context", ...]) -> entries."""
    return [x if isinstance(x, str) else exc_key(x[0], x[1]) for x in raw]


def exc_compare(py: list[str] | None, subj: list[str] | None, full_py: str = "",
                full_subj: str = "") -> str:
    """'match' | 'exc_msg' (same types + connectives, some message differs — loud) | 'diverge'."""
    if "exc_chain" in DISABLED:
        return "match" if full_py == full_subj else "diverge"
    if py is None or subj is None or len(py) != len(subj):
        return "diverge"
    if py == subj:
        return "match"
    for a, b in zip(py, subj):
        if a.startswith("@") or b.startswith("@"):
            if a != b:
                return "diverge"
        elif a.split(":", 1)[0] != b.split(":", 1)[0]:
            return "diverge"
    return "exc_msg"
