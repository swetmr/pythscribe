"""Generate corpus.d/strfind_spots.json -- CPython-pinned SPOTs for the str search window rule
(fix/js-strfind-empty-needle; backlog_v0.2.11.md "A4-0: str.find-family empty needle with start > len").

CPython (unicodeobject.c any_find_slice / ADJUST_INDICES): a negative start/end counts from the end and floors at 0,
end is capped at len(s), start is NOT capped; then `end - start < len(sub)` means "not found" -- BEFORE the empty-needle
answer, so `'abc'.find('', 4)` is -1 and `'abc'.index('', 4)` raises ValueError, while `'abc'.find('', 3)` is 3. The
shipped JS runtime used to clamp start to len(s) first and answered len(s) (a silent wrong value).

Every row is a SPOT driven through the SHIPPED compile path by tests/differential/run.mjs (`pyths compile` + the
package runtime) and compared with the pinned CPython oracle. A row is one (method, receiver, needle) cell probed over
the whole BOUNDS grid: start > len, start == len, negative starts, end < start, None bounds -- with empty and non-empty
needles, on the ASCII (UTF-16 fast) path and the astral (code-point) path. Error cells go through _probe, which
returns the exception TYPE name and message, so each cell checks value AND exception.

  find / rfind / index / rindex   the fixed helper (__pyStrFind), literal-receiver fast entries AND a *args call
                                  through the generic method twin
  count / startswith / endswith   controls: their own window code was measured correct; pinned so it stays correct
  bytes find/rfind/index/rindex/count, list.index   twins with their own (correct) window code; controls

Run with the pinned oracle:  py -3.14 tests/differential/gen_strfind_spots.py
Every row is executed here first; a CPython error at top level is a generator bug, not a pin.
"""
import json
import pathlib
import sys

PROBE = (
    "def _probe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)
TPROBE = (
    "def _tprobe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__\n"
)
# the *args arm: a call whose receiver/arity the compiler cannot see -> the generic method twin
SPREAD = PROBE + (
    "def call(s, meth, *a):\n"
    "    if meth == 'find':\n"
    "        return s.find(*a)\n"
    "    if meth == 'rfind':\n"
    "        return s.rfind(*a)\n"
    "    if meth == 'index':\n"
    "        return s.index(*a)\n"
    "    if meth == 'rindex':\n"
    "        return s.rindex(*a)\n"
    "    if meth == 'count':\n"
    "        return s.count(*a)\n"
    "    if meth == 'startswith':\n"
    "        return s.startswith(*a)\n"
    "    return s.endswith(*a)\n"
)

# (start,) and (start, end) bounds; len('abc') == len('a\U0001F600b') == 3
BOUNDS = [
    (4,), (3,), (5,), (100,), (2,), (0,), (-1,), (-3,), (-4,), (-100,),
    (4, 3), (4, 10), (4, None), (3, 3), (3, 10), (2, 1), (1, 2), (0, -1), (-1, -2), (5, -1),
    (-100, 100), (None, 2), (None, None), (None, -10), (10, 20),
]
STR_METHODS = ("find", "rfind", "index", "rindex", "count", "startswith", "endswith")
RECEIVERS = (("abc", "'abc'"), ("empty", "''"), ("astral", "'a\\U0001F600b'"))
NEEDLES = {
    "abc": (("e", "''"), ("b", "'b'"), ("c", "'c'"), ("abcd", "'abcd'")),
    "empty": (("e", "''"), ("a", "'a'")),
    "astral": (("e", "''"), ("emoji", "'\\U0001F600'"), ("b", "'b'")),
}


def _args(needle, b):
    return ", ".join([needle] + ["None" if x is None else str(x) for x in b])


def str_rows():
    rows = []
    for meth in STR_METHODS:
        for rtag, recv in RECEIVERS:
            for ntag, needle in NEEDLES[rtag]:
                cells = ", ".join(f"_probe(lambda: {recv}.{meth}({_args(needle, b)}))" for b in BOUNDS)
                rows.append((f"{meth}_{rtag}_{ntag}", PROBE, f"[{cells}]"))
        # the *args arm (generic twin), empty needle + one non-empty, ASCII + astral receivers
        for rtag, recv in (("abc", "'abc'"), ("astral", "'a\\U0001F600b'")):
            for ntag, needle in (("e", "''"), ("b", "'b'")):
                cells = ", ".join(f"_probe(lambda: call({recv}, '{meth}', {_args(needle, b)}))" for b in BOUNDS)
                rows.append((f"spread_{meth}_{rtag}_{ntag}", SPREAD, f"[{cells}]"))
    return rows


def twin_rows():
    rows = []
    for meth in ("find", "rfind", "index", "rindex", "count"):
        for ntag, needle in (("e", "b''"), ("b", "b'b'")):
            cells = ", ".join(f"_probe(lambda: b'abc'.{meth}({_args(needle, b)}))" for b in BOUNDS)
            rows.append((f"bytes_{meth}_{ntag}", PROBE, f"[{cells}]"))
    lb = [b for b in BOUNDS if all(x is not None for x in b)]  # list.index takes no None bounds
    for ntag, needle in (("2", "2"), ("3", "3")):
        # type-only probe: list.index's 3.14 MESSAGE ("list.index(x): x not in list") is a separate, pre-existing
        # loud divergence (the JS runtime still prints the <=3.13 "2 is not in list"; backlog_v0.2.11.md)
        cells = ", ".join(f"_tprobe(lambda: [1, 2, 3].index({_args(needle, b)}))" for b in lb)
        rows.append((f"list_index_{ntag}", TPROBE, f"[{cells}]"))
    return rows


def main():
    out, seen = [], set()
    for tag, setup, expr in str_rows() + twin_rows():
        rid = f"strfind_{tag}"
        assert rid not in seen, rid
        seen.add(rid)
        ns = {}
        exec(setup, ns)
        eval(expr, ns)  # a CPython error here is a generator bug
        out.append({"id": rid, "expr": expr, "_setup": setup})
    dest = pathlib.Path(__file__).with_name("corpus.d") / "strfind_spots.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(out)} rows -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
