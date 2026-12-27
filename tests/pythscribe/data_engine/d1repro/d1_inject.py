"""The injectivity sweep: distinct observations never serialise alike. Generated, and judged over ALL pairs.

Every generated object is observed and its record put in ONE table keyed by the record's bytes; two objects that
land on the same record are a COLLISION unless an independent judge says they are the same observation
(`d1_values.exact_same`, which reads nothing through the writer; exception graphs: `gkey`, an independent
identity-keyed traversal). So `pairs` = n * (n - 1) / 2 over the admitted objects, and every pair is checked.

Families (the axes come from the libraries and from the grammar, d1_inventory):
- dtype parameters x nesting x payload x container: every inventory dtype (numpy type codes, units and byte
  orders; every Arrow leaf under every nesting and child-field parameter; pandas' extension dtypes over their
  parameters; polars' dtypes over theirs), two payload variants each, and each object again under container
  variations (name, index, frame column, reshape, inside a Python list / dict);
- minimal payload differences, generated from the Arrow array node of a sample: one leaf value changed (first
  and last valid slot, at every depth), one validity bit cleared, two list sizes exchanged, one dictionary entry
  changed; numpy: one byte of the first / last element;
- Python values: the round-trip generator's value set;
- what must be REFUSED (d1_inventory.fail_closed_cases, and exceptions that need user code to print): each must
  come out unobservable, with a valid record that counts what it refuses; an admitted one is a failure;
- exception graphs x depth x cycles: chains of `__cause__` / `__context__` / suppressed context to depth 2000
  with the distinguishing message at the leaf, the middle or the top; self-loops, rings, lassos; a shared child
  versus two equal children (identity); exceptions inside `args` (bare, in a tuple, in a list) and attributes;
  exception groups (order, nesting, a member shared by two groups); notes; one type changed; a user class's
  `__slots__` (unset, and four values).

An object the writer refuses (unobservable) is counted and left out: refusing is fail-closed, never a collision.
Every record is also validated against the grammar (`invalid` must be 0) and observed twice (`nondeterministic`).
"""
from __future__ import annotations

import copy
import random
import struct

import numpy as np
import pandas as pd
import polars as pl
import pyarrow as pa

import d1_canon as C
import d1_cdata as X
import d1_inventory as I
import d1_schema as S
import d1_values as V


# ------------------------------------------------------------------------------------------- value families
def containers(v) -> list[tuple[str, object]]:
    """[(variation, thunk)]: the same object under each container variation its kind has."""
    t = type(v)
    out = [("as-is", lambda: v)]
    if t is pd.Series:
        n = len(v)
        out += [("name", lambda: v.rename("n2")),
                ("index.range1", lambda: v.set_axis(pd.RangeIndex(1, n + 1))),
                ("index.str", lambda: v.set_axis(pd.Index([f"r{i}" for i in range(n)], dtype=object))),
                ("index.named", lambda: v.set_axis(pd.RangeIndex(n, name="ix"))),
                ("frame", lambda: pd.DataFrame({"c": v})),
                ("frame.2cols", lambda: pd.DataFrame({"c": v, "d": v})),
                ("in list", lambda: [v])]
        if isinstance(v.array, pd.arrays.ArrowExtensionArray):  # the same values twice, in two Arrow chunks
            out.append(("2 chunks", lambda: pd.Series(type(v.array)(pa.chunked_array(
                [v.array._pa_array.combine_chunks()] * 2)))))
    elif t is pl.Series:
        out += [("name", lambda: v.alias("t")), ("frame", lambda: pl.DataFrame([v])),
                ("frame.2cols", lambda: pl.DataFrame([v, v.alias("u")])), ("in list", lambda: [v]),
                ("2 chunks", lambda: pl.concat([v, v], rechunk=False))]
    elif t is np.ndarray:
        out += [("in list", lambda: [v]), ("in tuple", lambda: (v,)), ("in dict", lambda: {"k": v}),
                ("series", lambda: pd.Series(v) if v.ndim == 1 else [v, v])]
    else:
        out += [("in list", lambda: [v]), ("in tuple", lambda: (v,))]
    return out


def _walk(node: dict, path=()):
    yield path, node
    for i, c in enumerate(node["children"]):
        yield from _walk(c, path + (("children", i),))
    if node["dictionary"]["k"] != "py.none":
        yield from _walk(node["dictionary"], path + (("dictionary", None),))


def _at(node: dict, path) -> dict:
    for key, i in path:
        node = node[key] if i is None else node[key][i]
    return node


def _other(x):
    """A value of the same shape that differs from `x` (a data item of an arrow.array node)."""
    if type(x) is bool:
        return not x
    if type(x) is int:
        return x + 1
    head, sep, body = x.rpartition(":")
    if not body:
        return x  # an empty variable-length value has nothing to change at the same length
    # the lowest bit of the first byte (the least significant: a decimal stays in its precision, a time in its day)
    return head + sep + body[0] + "%x" % (int(body[1], 16) ^ 1) + body[2:]


def arrow_neighbours(field: dict, node: dict) -> list[tuple[str, dict]]:
    """[(what changed, array node)]: `node` with exactly one thing changed, at every array of its tree."""
    out = []
    for path, sub in _walk(node):
        where = "/".join(f"{k}{'' if i is None else i}" for k, i in path) or "top"
        sizes = sub["data"] and type(sub["data"][0]) is int and type(sub["data"][0]) is not bool
        if sub["data"] and not sizes:
            for j in sorted({0, len(sub["data"]) - 1}):
                # another value the SAME array already holds (valid for its type by construction), else one bit
                new = next((y for y in sub["data"] if y != sub["data"][j]), None) or _other(sub["data"][j])
                if type(sub["data"][j]) is bool:
                    new = not sub["data"][j]
                if sub["dictionary"]["k"] != "py.none":  # an index: another entry of the same dictionary
                    w = len(sub["data"][j]) // 2
                    new = ((int.from_bytes(bytes.fromhex(sub["data"][j]), "little") + 1) % sub["dictionary"]["n"]
                           ).to_bytes(w, "little").hex()
                if new != sub["data"][j]:
                    m = copy.deepcopy(node)
                    _at(m, path)["data"][j] = new
                    out.append((f"{where}: data[{j}]", m))
        if sizes and len(sub["data"]) >= 2 and sub["data"][0] != sub["data"][1]:
            m = copy.deepcopy(node)
            d = _at(m, path)["data"]
            d[0], d[1] = d[1], d[0]  # (the child keeps its length: only the grouping changes)
            out.append((f"{where}: sizes exchanged", m))
    # a validity bit cleared at the top level (its data item, and what it holds below, removed with it)
    top = node
    if "1" in top["valid"] and not top["children"]:
        j = top["valid"].index("1")
        m = copy.deepcopy(node)
        m["valid"] = m["valid"][:j] + "0" + m["valid"][j + 1:]
        if m["data"]:
            del m["data"][0]
        out.append(("top: validity bit cleared", m))
    return out


def _safe(build):
    def thunk():
        return build()
    return thunk


def value_objects(max_arrow_neighbours: int = 4, stride: int = 1):
    """Yields (key, thunk) for every value object of the sweep (a key is the recipe, unique by construction).
    `stride` > 1 keeps every stride-th dtype of each family (the planted-fault runs; the gate runs stride 1)."""
    for i, (label, lib, build) in enumerate(I.cases()):
        if i % stride and lib != "numpy":  # (the numpy family is small and is always swept in full)
            continue
        for variant in (0, 1):
            try:
                base = build(variant)
            except Exception:
                continue
            for cname, thunk in containers(base):
                yield (label, variant, cname), thunk
    # minimal differences from the Arrow array node of a layout-generated sample
    for label, t in I.arrow_types()[::stride]:
        try:
            field = X.read_schema(t)
        except S.Unsupported:
            continue
        node = I.random_array(field, 5, random.Random(f"{t}|inject"))
        cands = [("base", node)] + arrow_neighbours(field, node)
        if len(cands) > max_arrow_neighbours + 1:  # the first, the last and an even spread of the others
            step = (len(cands) - 1) / max_arrow_neighbours
            cands = [cands[0]] + [cands[1 + int(i * step)] for i in range(max_arrow_neighbours)]
        for what, m in cands:
            def thunk(field=field, m=m, t=t):
                arr = pa.array(X.build(field, m))
                arr.validate(full=True)
                return pd.Series(pd.arrays.ArrowExtensionArray(arr))
            yield (f"pa-neighbour:{label}", what), thunk
    # polars: the same from the node a polars Series exports (the neighbour is imported by polars itself)
    for d in I.polars_dtypes()[0][::stride]:
        if type(d).__name__ in ("Object", "Categorical", "Enum"):
            continue  # (no Arrow form / the import validates the dictionary against the dtype's own categories)
        try:
            field, node = X.read(I._pl_builder(d)(0))
        except Exception:
            continue
        for what, m in [("base", node)] + arrow_neighbours(field, node)[:max_arrow_neighbours]:
            yield (f"pl-neighbour:{d!r}", what), (lambda field=field, m=m, d=d: pl.Series(X.build(field, m)).cast(d))
    # numpy: one byte of the first / last element
    for d in I.numpy_dtypes():
        if d.kind in "OU" or d.hasobject or not d.itemsize or d.kind == "b":
            continue
        a = I.np_sample(d, 0)
        for pos in (0, a.nbytes - 1):
            def thunk(a=a, pos=pos, d=d):
                raw = bytearray(a.tobytes())
                raw[pos] ^= 0x01
                return np.frombuffer(bytes(raw), dtype=d).copy()
            yield (f"np-neighbour:{d.str}({d.char})", pos), thunk
    for i, v in enumerate(V.generate()):
        yield ("py", i), (lambda v=v: v)
        yield ("py in list", i), (lambda v=v: [v])
    # an exception as a VALUE (inside a container a kernel returns): its own graph, in place
    for msg in ("a", "b"):
        yield ("exception in a list", msg), (lambda msg=msg: [ValueError(msg), 1])
    # what the writer must REFUSE (state with no exact record): counted, and an admitted one is a failure
    for name, v in I.fail_closed_cases().items():
        yield (REFUSED, name), (lambda v=v: v)


REFUSED = "must be refused"


# ------------------------------------------------------------------------------------------- exception graphs
class Slotted(ValueError):
    """State in a slot: in neither `args` nor `__dict__`."""
    __slots__ = ("x",)


class PythonStr(ValueError):
    def __str__(self):
        raise AssertionError("the observer ran user code")


class Opaque:
    def __repr__(self):
        raise AssertionError("the observer ran user code")


def _slotted(*x):
    e = Slotted("m")
    if x:
        e.x = x[0]
    return e


def _chain(n: int, link: str, msg: str, pos: str, typ=ValueError):
    """`n` wrappers over a leaf; the distinguishing message `msg` sits at the leaf, the top or the middle."""
    where = {"leaf": 0, "top": n, "middle": n // 2}[pos]
    e = typ(msg if where == 0 else "x")
    for i in range(1, n + 1):
        w = ValueError(msg if where == i else "x")
        kind = ("cause", "context")[i % 2] if link == "alternate" else link
        if kind == "cause":
            w.__cause__ = e
        else:
            w.__context__ = e
            w.__suppress_context__ = kind == "suppressed"
        e = w
    return e


def _ring(k: int, msg_at: int, tail: int = 0):
    nodes = [ValueError("m" if i == msg_at else "x") for i in range(k)]
    for i in range(k):
        nodes[i].__cause__ = nodes[(i + 1) % k]
    e = nodes[0]
    for _ in range(tail):
        w = ValueError("t")
        w.__context__ = e
        e = w
    return e


def _diamond(shared: bool):
    a = ValueError("top")
    x1, x2 = KeyError("child"), KeyError("child")
    a.__cause__, a.__context__ = x1, (x1 if shared else x2)
    return a


def _group(order, nest: int, shared: bool):
    members = [ValueError(m) for m in order]
    g = ExceptionGroup("g", members)
    for _ in range(nest):
        g = ExceptionGroup("g", [g, members[0] if shared else ValueError(order[0])])
    return g


def exception_recipes(max_depth: int = 2000):
    """Yields (label, thunk) of exception graphs (fresh objects each call); chains up to `max_depth` wrappers."""
    for n in (d for d in (0, 1, 2, 3, 4, 5, 8, 40, 400, 2000) if d <= max_depth):
        for link in ("cause", "context", "suppressed", "alternate"):
            for msg in ("a", "b"):
                for pos in ("leaf", "middle", "top"):
                    yield f"chain n={n} {link} {msg}@{pos}", (lambda n=n, link=link, msg=msg, pos=pos: _chain(n, link, msg, pos))
    for n in (0, 4, 40):
        yield f"chain n={n} leaf type", (lambda n=n: _chain(n, "cause", "a", "leaf", KeyError))

    def self_loop(attr):
        e = ValueError("s")
        setattr(e, attr, e)
        return e
    yield "self cause", lambda: self_loop("__cause__")
    yield "self context", lambda: self_loop("__context__")
    for k in (2, 3, 5):
        for at in range(k):
            for tail in (0, 1, 3):
                yield f"ring k={k} m@{at} tail={tail}", (lambda k=k, at=at, tail=tail: _ring(k, at, tail))
    yield "diamond shared", lambda: _diamond(True)
    yield "diamond two equal children", lambda: _diamond(False)
    for n in (0, 1, 4, 40):
        for msg in ("a", "b"):
            yield f"arg bare n={n} {msg}", (lambda n=n, msg=msg: ValueError(_chain(n, "cause", msg, "leaf")))
            yield f"arg tuple n={n} {msg}", (lambda n=n, msg=msg: ValueError((_chain(n, "cause", msg, "leaf"),)))
            yield f"arg list n={n} {msg}", (lambda n=n, msg=msg: ValueError([_chain(n, "cause", msg, "leaf")]))

            def attr(n=n, msg=msg):
                e = ValueError("holder")
                e.inner = _chain(n, "cause", msg, "leaf")
                return e
            yield f"attr n={n} {msg}", attr

    def arg_is_cause(same):
        inner = KeyError("i")
        e = ValueError(inner)
        e.__cause__ = inner if same else KeyError("i")
        return e
    yield "arg is the cause", lambda: arg_is_cause(True)
    yield "arg equals the cause", lambda: arg_is_cause(False)
    for order in (("p", "q"), ("q", "p"), ("p",), ("p", "p")):
        for nest in (0, 1, 3):
            for shared in (False, True):
                yield f"group {order} nest={nest} shared={shared}", (lambda o=order, n=nest, s=shared: _group(o, n, s))
    # user classes: state in `__slots__` is observed; a message only user code could produce, or an argument only
    # user code could print, is REFUSED (and no user code runs)
    for label, x in (("unset", ()), ("1", (1,)), ("2", (2,)), ("0.0", (0.0,)), ("-0.0", (-0.0,))):
        yield f"slot {label}", (lambda x=x: _slotted(*x))
    yield REFUSED + ": a Python __str__", lambda: PythonStr("m")
    yield REFUSED + ": an argument of no admitted type", lambda: KeyError(Opaque())
    yield REFUSED + ": an exception argument with a Python __str__", lambda: ValueError(PythonStr("m"))
    for notes in ((), ("n1",), ("n2",), ("n1", "n2"), ("n2", "n1")):
        def noted(notes=notes):
            e = _chain(2, "cause", "a", "leaf")
            for x in notes:
                e.add_note(x)
            return e
        yield f"notes {notes}", noted


def gkey(e: BaseException) -> tuple:
    """An exception graph's identity, by a traversal that shares nothing with the writer: nodes numbered by
    `id()` in this function's own discovery order (args, then attributes, then cause, then context)."""
    ids: dict[int, int] = {}
    order: list = []

    def nid(x) -> int:
        if id(x) not in ids:
            ids[id(x)] = len(order)
            order.append(x)
        return ids[id(x)]

    def val(a):
        if isinstance(a, BaseException):
            return ("exc", nid(a))
        if type(a) in (tuple, list):
            return (type(a).__name__, tuple(val(y) for y in a))
        if type(a) is float:
            return ("float", struct.pack(">d", a))
        return (type(a).__name__, repr(a))
    nid(e)
    out, i = [], 0
    while i < len(order):
        x = order[i]
        i += 1
        slots = tuple((name, val(getattr(x, name, "<unset slot>"))) for c in type(x).__mro__
                      for name in vars(c).get("__slots__", ()))
        out.append((type(x).__module__, type(x).__qualname__, val(x.args), slots,
                    tuple((k, val(v)) for k, v in vars(x).items()),
                    None if x.__cause__ is None else nid(x.__cause__),
                    None if x.__context__ is None else nid(x.__context__), x.__suppress_context__))
    return tuple(out)


# ------------------------------------------------------------------------------------------- the sweep
def run(max_arrow_neighbours: int = 4, stride: int = 1, max_depth: int = 2000, record=None) -> dict:
    """{objects, admitted, unobservable, pairs, collisions, equivalent, invalid, nondeterministic,
    graphs, graph_keys, failures}. `record` (optional) is called once per generated object with its per-case
    outcome: {key, family, outcome: admitted | unobservable | unconstructible, sha256 (of the record, when
    admitted), judged: first | same | collision, invalid, nondeterministic, must_refuse}."""
    import hashlib

    def emit(key, family, outcome, rec=None, judged=None, flags=(0, 0), must_refuse=False):
        if record is not None:
            record({"key": repr(key), "family": family, "outcome": outcome,
                    "sha256": None if rec is None else hashlib.sha256(rec.encode()).hexdigest(), "judged": judged,
                    "invalid": flags[0], "nondeterministic": flags[1], "must_refuse": must_refuse})
    out = {"objects": 0, "admitted": 0, "unobservable": 0, "unconstructible": 0, "collisions": 0, "equivalent": 0,
           "invalid": 0, "nondeterministic": 0, "graphs": 0, "graph_keys": 0, "must_refuse": 0, "failures": []}
    table: dict[str, tuple] = {}

    def fail(kind, msg):
        out[kind] += 1
        if len(out["failures"]) < 40:
            out["failures"].append(f"{kind}: {msg}"[:300])

    for key, thunk in value_objects(max_arrow_neighbours, stride):
        try:
            v = thunk()
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:  # (polars reports some refusals as a panic, a BaseException)
            out["unconstructible"] += 1  # a neighbour the library itself refuses to hold is not an observation
            emit(key, "value", "unconstructible")
            continue
        out["objects"] += 1
        C.take_unobservable()
        node = C.observe(v)
        refused = C.take_unobservable()
        bad0 = out["invalid"]
        if S.value_problems(node) != ([], sorted(set(refused))):
            fail("invalid", f"{key}: not a valid record, or it miscounts what it refuses: {S.value_problems(node)}")
        if key[0] == REFUSED:
            out["must_refuse"] += 1
            if not refused:
                fail("invalid", f"{key}: admitted (it holds state the record cannot represent)")
        bad = out["invalid"] - bad0
        if refused:
            out["unobservable"] += 1
            emit(key, "value", "unobservable", flags=(bad, 0), must_refuse=key[0] == REFUSED)
            continue
        rec = C.dump(node)
        out["admitted"] += 1
        prev = table.setdefault(rec, (key, thunk))
        judged = "first"
        if prev[0] != key:
            try:
                same = V.exact_same(prev[1](), v)
            except Exception as e:  # a pair the judge cannot judge is reported, never passed
                fail("collisions", f"{prev[0]} vs {key}: one record, and the judge raised {type(e).__name__}: {e}")
                emit(key, "value", "admitted", rec, "collision", (bad, 0), key[0] == REFUSED)
                continue
            if same:
                out["equivalent"] += 1  # two recipes of ONE observation (e.g. two samples of a null-typed array)
                judged = "same"
            else:
                fail("collisions", f"{prev[0]} vs {key}: distinct observations, one record")
                judged = "collision"
        emit(key, "value", "admitted", rec, judged, (bad, 0), key[0] == REFUSED)
    by_key: dict[tuple, str] = {}
    for label, thunk in exception_recipes(max_depth):
        out["objects"] += 1
        out["graphs"] += 1
        e = thunk()
        C.take_unobservable()
        node = C.exc_obs(e)
        refused = C.take_unobservable()
        must = label.startswith(REFUSED)
        if must:
            out["must_refuse"] += 1
        bad0, nd0 = out["invalid"], out["nondeterministic"]
        if bool(refused) != must or S.value_problems(node) != ([], sorted(set(refused))):
            fail("invalid", f"{label}: refused {refused!r:.120} (an exception graph is refused exactly when it needs user code)")
        if refused:
            out["unobservable"] += 1
            emit(label, "exception graph", "unobservable", flags=(out["invalid"] - bad0, 0), must_refuse=must)
            continue
        rec, k = C.dump(node), gkey(e)
        if C.dump(C.exc_obs(thunk())) != rec:
            fail("nondeterministic", label)
        out["admitted"] += 1
        prev = table.setdefault(rec, (("exc", label), k))
        judged = "first"
        if prev[1] != k:
            fail("collisions", f"{prev[0]} vs exc {label}: distinct graphs, one record")
            judged = "collision"
        elif prev[0] != ("exc", label):
            out["equivalent"] += 1
            judged = "same"
        if by_key.setdefault(k, rec) != rec:
            fail("nondeterministic", f"{label}: one graph, two records")
        emit(label, "exception graph", "admitted", rec, judged,
             (out["invalid"] - bad0, out["nondeterministic"] - nd0), must)
    out["graph_keys"] = len(by_key)
    n = len(table)
    out["distinct_records"] = n
    out["pairs"] = n * (n - 1) // 2
    return out
