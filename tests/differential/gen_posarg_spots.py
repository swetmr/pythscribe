"""Generate corpus.d/posarg_spots.json — CPython-pinned rows that pass a
stdlib keyword consumer's POSITIONAL-OR-KEYWORD parameters POSITIONALLY.

The class (#490 B1): a consumer that read only a keyword bag (`replace(kw = {})`,
`quantize(exp, { rounding })`) took a positional argument as the bag and dropped
every value with no error — `date(2020, 1, 1).replace(2021)` was 2020-01-01,
`Decimal('1.29').quantize(Decimal('0.1'), ROUND_DOWN)` was 1.3. Each row here
carries `pos` = "<stamped qual>:<parameter>". runtime/src/stdlib/
kw_declarations.test.mjs asserts that every positional-or-keyword parameter of
every declared or converted consumer has a row, and tests/differential/run.mjs
drives every row through the SHIPPED compile path against the CPython oracle.

Run with the pinned oracle:  py -3.14 tests/differential/gen_posarg_spots.py
Every row is executed here first. A row that raises in CPython is a generator
bug, not a pin (error rows go through _probe, which returns the type name).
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
DEC = "from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, ROUND_HALF_EVEN\n"
IT = "import itertools\n"

# (pos tag, setup, expr)
ROWS = [
    # date.replace(year, month, day) — converted to a bound signature
    ("datetime.date.replace:year", DT, "date(2020, 1, 1).replace(2021).isoformat()"),
    ("datetime.date.replace:month", DT, "date(2020, 1, 1).replace(2021, 3).isoformat()"),
    ("datetime.date.replace:day", DT, "date(2020, 1, 1).replace(2021, 3, 4).isoformat()"),
    (None, DT, "date(2020, 1, 1).replace(2021, day=5).isoformat()"),
    (None, DT + PROBE,
     "[_probe(lambda: date(2020, 1, 1).replace(2021, year=2022)), _probe(lambda: date(2020, 1, 1).replace(1, 2, 3, 4)),"
     " _probe(lambda: date(2020, 1, 1).replace(2021, hour=1))]"),
    # datetime.replace(year, month, day, hour, minute, second, microsecond, tzinfo)
    ("datetime.datetime.replace:year", DT, "datetime(2020, 1, 1, 5, 6, 7).replace(2021).isoformat()"),
    ("datetime.datetime.replace:month", DT, "datetime(2020, 1, 1, 5, 6, 7).replace(2021, 2).isoformat()"),
    ("datetime.datetime.replace:day", DT, "datetime(2020, 1, 1).replace(2021, 2, 3).isoformat()"),
    ("datetime.datetime.replace:hour", DT, "datetime(2020, 1, 1).replace(2021, 2, 3, 4).isoformat()"),
    ("datetime.datetime.replace:minute", DT, "datetime(2020, 1, 1).replace(2021, 2, 3, 4, 5).isoformat()"),
    ("datetime.datetime.replace:second", DT, "datetime(2020, 1, 1).replace(2021, 2, 3, 4, 5, 6).isoformat()"),
    ("datetime.datetime.replace:microsecond", DT, "datetime(2020, 1, 1).replace(2021, 2, 3, 4, 5, 6, 7).isoformat()"),
    ("datetime.datetime.replace:tzinfo", DT,
     "datetime(2020, 1, 1).replace(2021, 2, 3, 4, 5, 6, 7, timezone.utc).isoformat()"),
    (None, DT, "datetime(2020, 1, 1, tzinfo=timezone.utc).replace(2021, 1, 1, 0, 0, 0, 0, None).isoformat()"),
    (None, DT, "datetime(2020, 1, 1).replace(2021, day=5).isoformat()"),
    (None, DT, "datetime(2020, 1, 1, 5, 6, 7).replace(2021, 2, minute=9, tzinfo=timezone.utc).isoformat()"),
    (None, DT + PROBE,
     "[_probe(lambda: datetime(2020, 1, 1).replace(2021, year=2022)),"
     " _probe(lambda: datetime(2020, 1, 1).replace(1, 2, 3, 4, 5, 6, 7, None, 9))]"),
    # Decimal.quantize(exp, rounding=None, context=None)
    ("decimal.Decimal.quantize:exp", DEC, "str(Decimal('1.29').quantize(Decimal('0.1')))"),
    ("decimal.Decimal.quantize:rounding", DEC, "str(Decimal('1.29').quantize(Decimal('0.1'), ROUND_DOWN))"),
    ("decimal.Decimal.quantize:context", DEC, "str(Decimal('1.29').quantize(Decimal('0.1'), ROUND_DOWN, None))"),
    (None, DEC, "[str(Decimal('2.675').quantize(Decimal('0.01'), ROUND_HALF_UP)), str(Decimal('-1.21').quantize(Decimal('0.1'), ROUND_UP)),"
     " str(Decimal('1.25').quantize(Decimal('0.1'), None)), str(Decimal('1.25').quantize(exp=Decimal('0.1'), rounding=ROUND_HALF_EVEN))]"),
    (None, DEC + PROBE,
     "[_probe(lambda: Decimal('1.29').quantize(Decimal('0.1'), ROUND_DOWN, rounding=ROUND_UP)),"
     " _probe(lambda: Decimal('1.29').quantize())]"),
    # Consumers that already read their positional-or-keyword parameters
    # positionally — pinned so a future bag-only rewrite goes RED.
    ("collections.deque:maxlen", "from collections import deque\n", "list(deque([1, 2, 3], 2))"),
    ("collections.OrderedDict.move_to_end:last", "from collections import OrderedDict\n",
     "(lambda od: (od.move_to_end('b', False), list(od))[1])(OrderedDict([('a', 1), ('b', 2)]))"),
    ("collections.OrderedDict.popitem:last", "from collections import OrderedDict\n",
     "OrderedDict([('a', 1), ('b', 2)]).popitem(False)"),
    ("datetime.datetime:hour", DT, "datetime(2020, 1, 2, 3).isoformat()"),
    ("datetime.datetime:minute", DT, "datetime(2020, 1, 2, 3, 4).isoformat()"),
    ("datetime.datetime:second", DT, "datetime(2020, 1, 2, 3, 4, 5).isoformat()"),
    ("datetime.datetime:microsecond", DT, "datetime(2020, 1, 2, 3, 4, 5, 6).isoformat()"),
    ("datetime.datetime:tzinfo", DT, "datetime(2020, 1, 2, 3, 4, 5, 6, timezone.utc).isoformat()"),
    ("datetime.datetime.astimezone:tz", DT,
     "datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc).astimezone(timezone(timedelta(hours=2))).isoformat()"),
    ("itertools.repeat:times", IT, "list(itertools.repeat('a', 2))"),
    ("itertools.count:start", IT, "list(itertools.islice(itertools.count(5), 3))"),
    ("itertools.count:step", IT, "list(itertools.islice(itertools.count(5, 2), 3))"),
    ("itertools.accumulate:func", IT + "import operator\n", "list(itertools.accumulate([1, 2, 3], operator.mul))"),
    ("itertools.groupby:key", IT, "[k for k, _ in itertools.groupby([1, 3, 2, 4], lambda x: x % 2)]"),
    ("random.choices:population", "import random\n", "random.choices(['q'])"),
    ("random.choices:weights", "import random\n", "random.choices(['x', 'y', 'z'], [0, 0, 1])"),
    (None, "import random\n" + PROBE,
     "[len(random.choices(['x', 'y', 'z'], None, k=2)), random.choices(['x', 'y'], [1, 0], k=3),"
     " _probe(lambda: random.choices(['x'], [1], weights=[1]))]"),
    # posarg r1 codex: an explicit None is NOT an omitted field (B1), and the
    # keyword-only cum_weights/k are never bound positionally (B2).
    (None, DT + PROBE,
     "[_probe(lambda: date(2020, 1, 1).replace(None)), _probe(lambda: date(2020, 1, 1).replace(month=None)),"
     " _probe(lambda: datetime(2020, 1, 1).replace(None)), _probe(lambda: datetime(2020, 1, 1).replace(2021, 1, 1, None)),"
     " _probe(lambda: date(2020, 1, 1).replace(month=1.5)), date(2020, 1, 1).replace(True).isoformat()]"),
    (None, "import random\n" + PROBE,
     "[_probe(lambda: random.choices(['x'], None, None, 3)), _probe(lambda: random.choices(['x'], None, None)),"
     " _probe(lambda: random.choices(['x'], None, None, 3, **{})), random.choices(['x'], None, k=3)]"),
]


def main():
    out, seen = [], {}
    for tag, setup, expr in ROWS:
        base = (tag or "extra").replace(".", "_").replace(":", "__")
        seen[base] = seen.get(base, 0) + 1
        rid = f"posarg_{base}" + (f"_{seen[base]}" if seen[base] > 1 else "")
        ns = {}
        exec(setup, ns)
        eval(expr, ns)  # a CPython error here is a generator bug
        row = {"id": rid, "expr": expr, "_setup": setup}
        if tag:
            row["pos"] = tag
        out.append(row)
    dest = pathlib.Path(__file__).with_name("corpus.d") / "posarg_spots.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(out)} rows -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
