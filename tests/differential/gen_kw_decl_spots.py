"""Generate corpus.d/kw_decl_spots.json — ONE+ pinned CPython row per DECLARED
stdlib keyword (#490 N1/N2 class guard).

Each row carries `kw` = "<stamped qual>:<keyword>".
runtime/src/stdlib/kw_declarations.test.mjs asserts that the set of tags
equals the declared keyword lists (plus signature-bound keywords), and
tests/differential/run.mjs drives every row through the SHIPPED compile path
against the CPython oracle. So a list cannot drift from its implementation
again without going RED.

Run with the pinned oracle, for example:  py -3.14 tests/differential/gen_kw_decl_spots.py
Every row is executed here first. A row that raises in CPython is a
generator bug, not a pin.
"""
import json
import pathlib
import sys

PROBE = (
    "def _probe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__\n"
)
DT = "from datetime import datetime, date, timedelta, timezone\n"
JS = "import json\n"
ENC = JS + (
    "class SetEnc(json.JSONEncoder):\n"
    "    def default(self, o):\n"
    "        return sorted(o)\n"
)
DATA = {"k": "é😀", "a": [1, 2.5, None, True], "b": {}}

# (kw tag, setup, expr)
ROWS = [
    # cmath / math
    ("cmath.isclose:rel_tol", "import cmath\n", "cmath.isclose(1+0j, 1.1+0j, rel_tol=0.2)"),
    ("cmath.isclose:abs_tol", "import cmath\n", "cmath.isclose(0j, 1e-10+0j, abs_tol=1e-9)"),
    ("math.isclose:rel_tol", "import math\n", "[math.isclose(1.0, 1.1, rel_tol=0.2), math.isclose(1.0, 1.1, rel_tol=0.01)]"),
    ("math.isclose:abs_tol", "import math\n", "math.isclose(0.0, 1e-10, abs_tol=1e-9)"),
    ("math.prod:start", "import math\n", "math.prod([2, 3], start=4)"),
    # collections
    ("collections.deque:maxlen", "from collections import deque\n", "list(deque([1, 2, 3], maxlen=2))"),
    ("collections.OrderedDict.move_to_end:last", "from collections import OrderedDict\n",
     "(lambda od: (od.move_to_end('b', last=False), list(od))[1])(OrderedDict([('a', 1), ('b', 2)]))"),
    ("collections.OrderedDict.popitem:last", "from collections import OrderedDict\n",
     "OrderedDict([('a', 1), ('b', 2)]).popitem(last=False)"),
    ("collections.namedtuple:rename", "from collections import namedtuple\n",
     "namedtuple('P', ['a', 'def', 'a', '_x'], rename=True)._fields"),
    ("collections.namedtuple:defaults", "from collections import namedtuple\nP = namedtuple('P', 'x y', defaults=[5])\n",
     "[tuple(P(1)), tuple(P(1, 2)), P._field_defaults]"),
    ("collections.namedtuple:module", "from collections import namedtuple\n",
     "namedtuple('P', 'x', module='m').__module__"),
    # namedtuple construction binds through the CPython signature (S-c)
    (None, "from collections import namedtuple\nP = namedtuple('P', 'x y')\n" + PROBE,
     "[_probe(lambda: P(y=5)), _probe(lambda: P(1, 2, 3)), _probe(lambda: P(1, x=2)), _probe(lambda: P(z=1)), _probe(lambda: P(1))]"),
    (None, "from collections import namedtuple\nP = namedtuple('P', 'x y')\n",
     "[tuple(P(x=1, y=2)), tuple(P(1, y=2)), tuple(P(y=2, x=1)), P(1, 2).y]"),
    (None, "from collections import namedtuple\nQ = namedtuple('Q', 'v')\n",
     "[tuple(Q(3)), tuple(Q(v=4)), len(Q(3))]"),
    # datetime
    ("datetime.datetime:hour", DT, "datetime(2020, 1, 2, hour=3).isoformat()"),
    ("datetime.datetime:minute", DT, "datetime(2020, 1, 2, minute=4).isoformat()"),
    ("datetime.datetime:second", DT, "datetime(2020, 1, 2, second=5).isoformat()"),
    ("datetime.datetime:microsecond", DT, "datetime(2020, 1, 2, microsecond=6).isoformat()"),
    ("datetime.datetime:tzinfo", DT, "datetime(2020, 1, 2, 3, tzinfo=timezone.utc).isoformat()"),
    (None, DT, "datetime(2020, 1, 2, 3, 4, 5, 6, tzinfo=timezone.utc).isoformat()"),
    ("datetime.date.replace:year", DT, "date(2020, 1, 2).replace(year=2021).isoformat()"),
    ("datetime.date.replace:month", DT, "date(2020, 1, 2).replace(month=3).isoformat()"),
    ("datetime.date.replace:day", DT, "date(2020, 1, 2).replace(day=9).isoformat()"),
    ("datetime.datetime.replace:year", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(year=2021).isoformat()"),
    ("datetime.datetime.replace:month", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(month=7).isoformat()"),
    ("datetime.datetime.replace:day", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(day=9).isoformat()"),
    ("datetime.datetime.replace:hour", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(hour=0).isoformat()"),
    ("datetime.datetime.replace:minute", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(minute=0).isoformat()"),
    ("datetime.datetime.replace:second", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(second=0).isoformat()"),
    ("datetime.datetime.replace:microsecond", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(microsecond=7).isoformat()"),
    # N1: the canonical tag/strip-a-timezone idiom
    ("datetime.datetime.replace:tzinfo", DT, "datetime(2020, 1, 2, 3, 4, 5).replace(tzinfo=timezone.utc).isoformat()"),
    (None, DT, "datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc).replace(tzinfo=None).isoformat()"),
    ("datetime.datetime.astimezone:tz", DT,
     "datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=2))).astimezone(tz=timezone.utc).isoformat()"),
    # timedelta: signature-bound (positional-or-keyword)
    ("datetime.timedelta:days", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(days=2))"),
    ("datetime.timedelta:seconds", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(seconds=30))"),
    ("datetime.timedelta:microseconds", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(microseconds=7000))"),
    ("datetime.timedelta:milliseconds", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(milliseconds=1500))"),
    ("datetime.timedelta:minutes", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(minutes=2))"),
    ("datetime.timedelta:hours", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(hours=-5))"),
    ("datetime.timedelta:weeks", DT, "(lambda t: (t.days, t.seconds, t.microseconds))(timedelta(weeks=1))"),
    (None, DT, "[(t.days, t.seconds) for t in (timedelta(1), timedelta(0, 30), timedelta(1, hours=1))]"),
    # decimal
    ("decimal.Decimal.quantize:rounding", "from decimal import Decimal, ROUND_HALF_UP\n",
     "str(Decimal('1.25').quantize(Decimal('0.1'), rounding=ROUND_HALF_UP))"),
    # heapq
    ("heapq.merge:key", "import heapq\n", "list(heapq.merge([3, 1], [4, 2], key=lambda x: -x))"),
    ("heapq.merge:reverse", "import heapq\n", "list(heapq.merge([3, 1], [4, 2], reverse=True))"),
    # itertools
    ("itertools.repeat:times", "import itertools\n", "list(itertools.repeat('a', times=2))"),
    ("itertools.count:start", "import itertools\n", "list(itertools.islice(itertools.count(start=5), 2))"),
    ("itertools.count:step", "import itertools\n", "list(itertools.islice(itertools.count(step=3), 3))"),
    ("itertools.zip_longest:fillvalue", "import itertools\n", "list(itertools.zip_longest([1, 2], [3], fillvalue=0))"),
    ("itertools.accumulate:func", "import itertools, operator\n", "list(itertools.accumulate([1, 2, 3], func=operator.mul))"),
    ("itertools.accumulate:initial", "import itertools\n", "list(itertools.accumulate([1, 2], initial=10))"),
    ("itertools.product:repeat", "import itertools\n", "list(itertools.product('ab', repeat=2))"),
    ("itertools.groupby:key", "import itertools\n", "[(k, list(g)) for k, g in itertools.groupby([1, 2, 3, 4], key=lambda x: x // 3)]"),
    # json.dumps — N2 and the whole encoder surface
    ("json.dumps:ensure_ascii", JS, f"json.dumps({DATA!r}, ensure_ascii=False)"),
    (None, JS, f"json.dumps({DATA!r})"),
    (None, JS, "json.dumps(['\\x7f\\x00\\u2028', 'tab\\there', 'q\"b\\\\'])"),
    (None, JS, "json.dumps(['\\x7f\\x00\\u2028', 'tab\\there'], ensure_ascii=False)"),
    ("json.dumps:indent", JS, f"json.dumps({DATA!r}, indent=2)"),
    (None, JS, f"[json.dumps({DATA!r}, indent=0), json.dumps([], indent=0), json.dumps({{}}, indent=3)]"),
    (None, JS, f"[json.dumps({DATA!r}, indent='\\t'), json.dumps([1, [2]], indent=None), json.dumps([1, [2]], indent=-1)]"),
    ("json.dumps:separators", JS,
     "[json.dumps({'a': 1, 'b': [1, 2]}, separators=(',', ':')), json.dumps({'a': 1, 'b': 2}, separators=(',', ': ')), json.dumps({'a': [1]}, separators=(';', '='))]"),
    (None, JS, "json.dumps({'a': [1, 2]}, indent=1, separators=(' ,', ' : '))"),
    (None, JS + PROBE, "[_probe(lambda: json.dumps([1], separators=(',',))), _probe(lambda: json.dumps([1], separators=(',', 1))), _probe(lambda: json.dumps([1], indent=2.0))]"),
    ("json.dumps:sort_keys", JS, "json.dumps({'b': 1, 'a': {'d': 2, 'c': 3}}, sort_keys=True)"),
    ("json.dumps:default", JS, "json.dumps({'s': {3, 1, 2}}, default=sorted)"),
    ("json.dumps:cls", ENC, "json.dumps({'s': {2, 1}}, cls=SetEnc)"),
    (None, JS + PROBE, "[json.dumps([1e-07, 1.5, 10**20, -0.0, float('inf'), float('nan')]), _probe(lambda: json.dumps({1}))]"),
    ("json.JSONEncoder:ensure_ascii", JS, "json.JSONEncoder(ensure_ascii=False).encode(['é'])"),
    ("json.JSONEncoder:indent", JS, "json.JSONEncoder(indent=1).encode({'a': [1]})"),
    ("json.JSONEncoder:sort_keys", JS, "json.JSONEncoder(sort_keys=True).encode({'b': 1, 'a': 2})"),
    ("json.JSONEncoder:separators", JS, "json.JSONEncoder(separators=(',', ':')).encode({'a': [1, 2]})"),
    ("json.JSONEncoder:default", JS, "json.JSONEncoder(default=sorted).encode({'s': {2, 1}})"),
    # random (degenerate weights → deterministic under any RNG)
    ("random.choices:weights", "import random\n", "random.choices(['x', 'y', 'z'], weights=[0, 0, 1], k=3)"),
    ("random.choices:k", "import random\n", "len(random.choices([1, 2], k=4))"),
]


def main():
    out, seen = [], {}
    for tag, setup, expr in ROWS:
        base = (tag or "extra").replace(".", "_").replace(":", "__")
        seen[base] = seen.get(base, 0) + 1
        rid = f"kwdecl_{base}" + (f"_{seen[base]}" if seen[base] > 1 else "")
        ns = {}
        exec(setup, ns)
        eval(expr, ns)  # a CPython error here is a generator bug
        row = {"id": rid, "expr": expr, "_setup": setup}
        if tag:
            row["kw"] = tag
        out.append(row)
    dest = pathlib.Path(__file__).with_name("corpus.d") / "kw_decl_spots.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(out)} rows -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
