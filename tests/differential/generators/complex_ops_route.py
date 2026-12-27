"""The committed divergences of the complex operations from the release host's record.

Every complex quotient, power, `abs` and `cmath` call of the runtime is the port of the CPython function that computes
it (`complexobject.c`, `cmathmodule.c`), and nothing else: with the release host's maths library values the runtime's
answer is the release host's record on every row (`tests/pythscribe/test_complex_ops_records.py`, the replay). On
this host a port's library calls (`Math.atan2`, `Math.log`, `Math.exp`, `Math.cos`, `Math.sin`, ...) answer the
host's values, which differ from the release host's `ucrtbase.dll` in last digits. Each row whose answer on this host
is not the release host's record is a committed divergence: its answer is pinned bit for bit in
`complex_ops_finite.expected.json.gz` (`complex_ops_rows.py`'s rows) and `complex_arith_finite.expected.json.gz`
(`complex_arith_rows.py`'s). `load_expected` reads them.
"""
EXPECTED = "complex_ops_finite.expected.json.gz"
EXPECTED_ARITH = "complex_arith_finite.expected.json.gz"


def spaces():
    """{expectation file: (ops, rows of an op)} of the two operand-bit row spaces."""
    import complex_arith_rows as A
    import complex_ops_rows as R
    return {EXPECTED: (tuple(R.OPS), R.rows), EXPECTED_ARITH: (tuple(A.OPS), lambda op: A.rows())}


def load_expected(path=None, space=EXPECTED):
    """The committed divergences of one row space: {op: {row index: [observation, ...]}} (every observation a run may
    give; one per row today). Fails closed on a file that is not over this row space."""
    import gzip
    import json
    import os
    ops, rows = spaces()[space]
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), space)
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc["ops"] != {op: len(rows(op)) for op in ops}:
        raise ValueError(f"{path}: not over this row space")
    t = doc["table"]
    return {op: {int(k): [t[j] for j in v] for k, v in doc["rows"].get(op, {}).items()} for op in ops}
