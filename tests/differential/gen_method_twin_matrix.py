"""Generate corpus.d/method_twin_matrix.json — the GENERATED completeness
differential for the builtin-method authority (#490s r1,
plans/PLAN_490_silent.md "r1").

Every runtime method twin (the helper the JS codegen routes `recv.m(...)` to
for a dict / list / tuple / set / frozenset / str method) must, on EVERY
receiver arm, (a) classify the receiver like CPython, (b) bind the arguments
exactly, (c) return CPython's value (None for mutators), (d) never mutate an
immutable receiver. Hand-picked rows cannot converge on that — so this file
ENUMERATES, from CPython 3.14's own catalog (`dir()` + `__text_signature__`):

  method  x  receiver  x  argument shape

  receivers : dict (str keys), dict (int keys), list, tuple, set, frozenset,
              str — each STATICALLY typed (a local literal: the codegen fast
              paths) and OPAQUE (through `_id`: the runtime twin) — plus
              None, a user class defining EVERY method (`U`), a user class
              defining none (`P`), and the value path (`m = r.meth; m(...)`).
  shapes    : canonical call, one extra positional, an unknown keyword, every
              keyword CPython accepts, a positional-only argument passed by
              name, zero args where one is required.

Each case records CPython's outcome — the value repr (dict views normalized
to a list: views are a separate, documented design point) plus the receiver
state after the call, or the exception TYPE — and run.mjs drives every row
through the SHIPPED compile path (`pyths compile` + the package runtime).

Also emits tests/differential/method_twin_catalog.json (the CPython catalog
the structural gate runtime/src/method_twin_authority.test.mjs pins the
runtime's __PY_SIGS table to).

Run with the pinned oracle:  py -3.14 tests/differential/gen_method_twin_matrix.py
"""
import json
import pathlib
import sys

KINDS = {"dict": dict, "list": list, "tuple": tuple, "set": set, "frozenset": frozenset, "str": str}
STATIC = {("dict", "fromkeys"), ("str", "maketrans")}  # static methods: own rows below

# Receiver literals (set literals in ascending order: CPython iterates small
# ints in hash order, PythScribe in insertion order — same for sorted input).
RECV = {
    "dict_s": ("dict", "{'b': 1, 'a': 2}"),
    "dict_i": ("dict", "{2: 'x', 1: 'y'}"),
    "list": ("list", "[3, 1, 2]"),
    "tuple": ("tuple", "(3, 1, 2)"),
    "set": ("set", "{1, 2, 3}"),
    "frozenset": ("frozenset", "frozenset({1, 2, 3})"),
    "str": ("str", "'abcab'"),
    # J3 (spec 29-09-26-lib-js-branded-repr): a namedtuple IS a tuple (B4).
    "nt": ("tuple", "NT(3, 1, 2)"),
}
# J3: receiver families that appear ONLY as foreign receivers (every catalog
# method they do not own must be CPython's AttributeError): bytes/bytearray
# (R5 — never a TypedArray member, B3) and the stdlib dict subclasses.
FOREIGN_ONLY = {
    "bytes": (bytes, "b'abc'"),
    "bytearray": (bytearray, "bytearray(b'abc')"),
    "ordereddict": (__import__("collections").OrderedDict, "OrderedDict(b=1, a=2)"),
    "counter": (__import__("collections").Counter, "Counter('aab')"),
    "defaultdict": (__import__("collections").defaultdict, "defaultdict(int, {'b': 1})"),
}

# Canonical positional arguments per (kind, method) — a CPython-valid call.
CANON = {
    "dict": {"clear": [], "copy": [], "get": ["'a'", "0"], "items": [], "keys": [], "pop": ["'a'"],
             "popitem": [], "setdefault": ["'z'", "7"], "update": ["{'c': 3}"], "values": []},
    "list": {"append": ["9"], "clear": [], "copy": [], "count": ["1"], "extend": ["[7, 8]"],
             "index": ["1"], "insert": ["1", "9"], "pop": ["0"], "remove": ["1"], "reverse": [],
             "sort": []},
    "tuple": {"count": ["1"], "index": ["1"]},
    "set": {"add": ["9"], "clear": [], "copy": [], "difference": ["{1}"], "difference_update": ["{1}"],
            "discard": ["1"], "intersection": ["{1, 2}"], "intersection_update": ["{1, 2}"],
            "isdisjoint": ["{7}"], "issubset": ["{1, 2, 3, 4}"], "issuperset": ["{1}"], "pop": [],
            "remove": ["1"], "symmetric_difference": ["{1, 4}"], "symmetric_difference_update": ["{1, 4}"],
            "union": ["{4}"], "update": ["{4}"]},
    "str": {"capitalize": [], "casefold": [], "center": ["9", "'*'"], "count": ["'a'"], "encode": [],
            "endswith": ["'ab'"], "expandtabs": [], "find": ["'b'"], "format": [], "format_map": ["{}"],
            "index": ["'b'"], "isalnum": [], "isalpha": [], "isascii": [], "isdecimal": [], "isdigit": [],
            "isidentifier": [], "islower": [], "isnumeric": [], "isprintable": [], "isspace": [],
            "istitle": [], "isupper": [], "join": ["['x', 'y']"], "ljust": ["7"], "lower": [],
            "lstrip": ["'a'"], "partition": ["'c'"], "removeprefix": ["'ab'"], "removesuffix": ["'ab'"],
            "replace": ["'a'", "'X'"], "rfind": ["'b'"], "rindex": ["'b'"], "rjust": ["7"],
            "rpartition": ["'c'"], "rsplit": ["'c'"], "rstrip": ["'b'"], "split": ["'c'"], "splitlines": [],
            "startswith": ["'ab'"], "strip": ["'a'"], "swapcase": [], "title": [], "translate": ["{97: 'X'}"],
            "upper": [], "zfill": ["8"]},
}
CANON["frozenset"] = {m: CANON["set"][m] for m in dir(frozenset) if not m.startswith("_")}
DICT_I = {"get": ["1", "0"], "pop": ["1"], "setdefault": ["5", "7"], "update": ["{3: 'z'}"]}

# A CPython-valid value for an optional parameter (by name) — used to fill
# positions up to the maximum so the EXTRA positional is purely an arity
# violation, and as the value of a by-name keyword.
FILL = {"default": "None", "start": "0", "end": "100", "stop": "100", "index": "-1", "fillchar": "'-'",
        "chars": "None", "count": "1", "maxsplit": "1", "sep": "'b'", "keepends": "True", "tabsize": "4",
        "encoding": "'ascii'", "errors": "'ignore'", "key": "_neg", "reverse": "True", "other": "{}",
        "value": "None"}


def params(kind, meth):
    """(positional params after self as [(name, optional, posonly)], kwonly names, varargs, varkw)."""
    text = getattr(KINDS[kind], meth).__text_signature__
    if text is None:  # dict.update([E, ]**F)
        return [("other", True, True)], [], False, True
    body = text.strip("()").replace("$self, ", "").replace("$self", "")
    body = body.replace("[, start[, end]]", ", start=, end=")
    toks = [t.strip() for t in body.split(",") if t.strip()]
    pos, kwonly, varargs, varkw = [], [], False, False
    posonly_end = toks.index("/") if "/" in toks else -1
    star = False
    for i, t in enumerate(toks):
        if t == "/":
            continue
        if t == "*":
            star = True
            continue
        if t.startswith("**"):
            varkw = True
            continue
        if t.startswith("*"):
            varargs = True
            star = True
            continue
        name = t.split("=")[0]
        if star:
            kwonly.append(name)
        else:
            pos.append((name, "=" in t, i < posonly_end))
    return pos, kwonly, varargs, varkw


def shapes(kind, meth, recv_id):
    """[(label, arg-source)] for one owner (kind, method)."""
    canon = list(CANON[kind][meth])
    if recv_id == "dict_i" and meth in DICT_I:
        canon = list(DICT_I[meth])
    pos, kwonly, varargs, varkw = params(kind, meth)
    out = [("ok", ", ".join(canon))]
    if not varargs:
        pad = list(canon)
        for name, _opt, _po in pos[len(canon):]:
            pad.append(FILL.get(name, "None"))
        out.append(("extra", ", ".join(pad + ["0"])))
    out.append(("kwbad", ", ".join(canon + ["zzz=1"])))
    for name, opt, po in pos[len(canon):]:
        if not po:
            out.append((f"kw_{name}", ", ".join(canon + [f"{name}={FILL.get(name, 'None')}"])))
    for name in kwonly:
        out.append((f"kw_{name}", ", ".join(canon + [f"{name}={FILL.get(name, 'None')}"])))
    if pos and pos[0][2] and len(canon) == 1:
        out.append((f"byname_{pos[0][0]}", f"{pos[0][0]}={canon[0]}"))
    if pos and not pos[0][1]:
        out.append(("noargs", ""))
    return out


PROBE = (
    "def _id(x):\n"
    "    return x\n"
    "def _neg(x):\n"
    "    return -x\n"
    "def _r(v):\n"
    "    if type(v).__name__ in ('dict_keys', 'dict_values', 'dict_items'):\n"
    "        return repr(list(v))\n"
    "    return repr(v)\n"
    "def _st(r):\n"
    "    if r is None or type(r).__name__ in ('dict', 'list', 'tuple', 'set', 'frozenset', 'str', 'NT', 'bytes', 'bytearray'):\n"
    "        return repr(r)\n"
    "    return type(r).__name__\n"
    "class P:\n"
    "    pass\n"
    "from collections import namedtuple, OrderedDict, Counter, defaultdict\n"
    "NT = namedtuple('NT', 'a b c')\n"
)


def case_fn(name, recv_src, call):
    """A case function: build the receiver, call, report value | state."""
    return (
        f"def {name}():\n"
        f"    r = {recv_src}\n"
        f"    try:\n"
        f"        v = _r({call})\n"
        f"    except BaseException as e:\n"
        f"        v = type(e).__name__\n"
        f"    return v + ' | ' + _st(r)\n"
    )


def bound_fn(name, recv_src, meth, args):
    return (
        f"def {name}():\n"
        f"    r = {recv_src}\n"
        f"    try:\n"
        f"        m = r.{meth}\n"
        f"        v = _r(m({args}))\n"
        f"    except BaseException as e:\n"
        f"        v = type(e).__name__\n"
        f"    return v + ' | ' + _st(r)\n"
    )


def user_class(methods):
    lines = ["class U:"]
    for m in methods:
        lines.append(f"    def {m}(self, *a, **k):")
        lines.append(f"        return ('U.{m}', a, sorted(k.items()))")
    return "\n".join(lines) + "\n"


# Declared JS-interop deviations (runtime __PY_METH_INTEROP, #301): a Python
# list IS a JS Array and keeps Array.prototype.find/join.
INTEROP = {("list", "find"), ("tuple", "find"), ("list", "join"), ("tuple", "join")}
INTEROP_SKIP = ("#301 declared JS-interop deviation (runtime __PY_METH_INTEROP): a Python list/tuple IS a JS "
                "Array and keeps Array.prototype.find/join; CPython raises AttributeError")


def main():
    catalog = {k: {m: getattr(t, m).__text_signature__ for m in dir(t) if not m.startswith("_")}
               for k, t in KINDS.items()}
    methods = sorted({m for k in catalog for m in catalog[k] if (k, m) not in STATIC})
    for k in KINDS:
        for m in catalog[k]:
            if (k, m) not in STATIC:
                assert m in CANON[k], f"no canonical args for {k}.{m} — extend CANON"
    ucls = user_class(methods)
    rows = []

    def add(rid, fns, skip=None):
        setup = PROBE + ucls + "".join(src for _n, src in fns)
        expr = "[" + ", ".join(f"{n}()" for n, _s in fns) + "]"
        row = {"id": rid, "expr": expr, "_setup": setup}
        if skip:
            row["_xfail"] = skip  # #599: a pinned divergence RUNS and must still diverge (MANIFEST xfails)
        rows.append(row)

    # 1. owners: every (receiver variant, method it owns) x shape x {static, opaque, bound}
    for rid, (kind, lit) in RECV.items():
        for meth in sorted(catalog[kind]):
            if (kind, meth) in STATIC:
                continue
            fns = []
            for label, args in shapes(kind, meth, rid):
                fns.append((f"_s_{label}", case_fn(f"_s_{label}", lit, f"r.{meth}({args})")))
                fns.append((f"_o_{label}", case_fn(f"_o_{label}", f"_id({lit})", f"r.{meth}({args})")))
                if label in ("ok", "extra", "kwbad"):
                    fns.append((f"_b_{label}", bound_fn(f"_b_{label}", f"_id({lit})", meth, args)))
            add(f"mt_{rid}_{meth}", fns)

    # 2. foreign: every method on every receiver that does NOT own it
    #    (+ None, + P) — CPython AttributeError, statically typed and opaque.
    for meth in methods:
        owner = next(k for k in KINDS if meth in catalog[k] and (k, meth) not in STATIC)
        args = ", ".join(CANON[owner][meth])
        fns, interop = [], []
        for rid, (kind, lit) in list(RECV.items()) + [("none", (None, "None")), ("P", (None, "P()"))] + [
                (fid, (None, flit)) for fid, (ftype, flit) in FOREIGN_ONLY.items() if not hasattr(ftype, meth)]:
            if kind is not None and meth in catalog[kind]:
                continue
            tgt = interop if (kind, meth) in INTEROP else fns
            for form, src in (("s", lit), ("o", f"_id({lit})")):
                n = f"_{form}_{rid}"
                src_fn = case_fn(n, src, f"r.{meth}({args})")
                if rid in FOREIGN_ONLY:
                    # value / exception only: type(r).__name__ of the stdlib
                    # dict subclasses is a separate (type-repr) contract.
                    src_fn = src_fn.replace("return v + ' | ' + _st(r)", "return v")
                tgt.append((n, src_fn))
            if kind is not None and (kind, meth) not in INTEROP:
                # The value path on a PLAIN-object dict is only AttributeError
                # when the codegen PROVES the receiver a dict (pyBoundMethod's
                # `strict` flag: an unproven plain object may be JS interop —
                # React props — where an absent attribute reads as undefined).
                n = f"_b_{rid}"
                fns.append((n, bound_fn(n, lit if rid == "dict_s" else f"_id({lit})", meth, args)))
        add(f"mt_foreign_{meth}", fns)
        if interop:
            add(f"mt_interop_{meth}", interop, skip=INTEROP_SKIP)

    # 3. a user class defining EVERY method: the call is forwarded with the
    #    EXACT arguments (positional, extra, keywords) and its value returned.
    for meth in methods:
        owner = next(k for k in KINDS if meth in catalog[k] and (k, meth) not in STATIC)
        canon = CANON[owner][meth]
        fns = []
        for label, args in (("ok", ", ".join(canon)), ("extra", ", ".join(canon + ["0", "1"])),
                            ("kw", ", ".join(canon + ["zzz=1"])), ("none", "")):
            for form, src in (("s", "U()"), ("o", "_id(U())")):
                n = f"_{form}_{label}"
                fns.append((n, case_fn(n, src, f"r.{meth}({args})")))
            n = f"_b_{label}"
            fns.append((n, bound_fn(n, "_id(U())", meth, args)))
        add(f"mt_user_{meth}", fns)

    # 3b. J3 (R4, #136 / D-11): an ANNOTATION never narrows the value domain.
    #     A parameter annotated with the method's owning kind receives every
    #     OTHER receiver (and None) — CPython answers by the real type, never
    #     by the annotation (B2: `def f(s: str): s.isalpha()` given None).
    for meth in methods:
        owner = next(k for k in KINDS if meth in catalog[k] and (k, meth) not in STATIC)
        args = ", ".join(CANON[owner][meth])
        fns, calls = [], []
        for rid, (kind, lit) in list(RECV.items()) + [("none", (None, "None"))]:
            if kind == owner or (kind, meth) in INTEROP:  # #301 interop: the documented skip rows
                continue
            n = f"_a_{rid}"
            fns.append(f"def {n}(r: {owner}):\n"
                       f"    try:\n"
                       f"        v = _r(r.{meth}({args}))\n"
                       f"    except BaseException as e:\n"
                       f"        v = type(e).__name__\n"
                       f"    return v + ' | ' + _st(r)\n")
            calls.append(f"{n}({lit})")
        rows.append({"id": f"mt_annot_{owner}_{meth}", "expr": "[" + ", ".join(calls) + "]",
                     "_setup": PROBE + ucls + "".join(fns)})

    # 4. static methods + the hashing / copy authorities touched by r1.
    extra_rows = [
        ("mt_static_fromkeys", PROBE + "def _t(f):\n    try:\n        return _r(f())\n    except BaseException as e:\n        return type(e).__name__\n",
         "[_t(lambda: dict.fromkeys('ab')), _t(lambda: {}.fromkeys('ab', 1)), _t(lambda: dict.fromkeys('ab', 1, 2)),"
         " _t(lambda: dict.fromkeys()), _t(lambda: dict.fromkeys('ab', value=1)),"
         " _t(lambda: dict.fromkeys([1, (1, 2), True])), _t(lambda: dict.fromkeys([2, '2'], 0))]"),
        ("mt_static_maketrans", PROBE + "def _t(f):\n    try:\n        return _r(f())\n    except BaseException as e:\n        return type(e).__name__\n",
         "[_t(lambda: str.maketrans('a', 'b')), _t(lambda: 'q'.maketrans({'a': 'b'})), _t(lambda: str.maketrans('a', 'b', 'c', 'd')),"
         " _t(lambda: str.maketrans()), _t(lambda: str.maketrans('a', y='b'))]"),
        ("mt_hash_frozenset", PROBE + "import functools\n@functools.lru_cache\ndef memo(s):\n    return len(s)\n"
         "@functools.cache\ndef memo2(a, s):\n    return (a, sorted(s))\n",
         "[memo(frozenset({1, 2})), memo(frozenset({2, 1})), memo.cache_info(), memo2(1, frozenset({3})),"
         " {frozenset({1, 2}): 'a', frozenset({2, 1}): 'b'}, len({frozenset({1}), frozenset({1})}),"
         " frozenset({1}) in {frozenset({1}): 0}, {(1, frozenset({2})): 1}[(1, frozenset({2}))]]"),
        ("mt_copy_module", PROBE + "import copy\nfrom collections import Counter, OrderedDict\n",
         "(lambda d, t, f: [copy.copy(d), list(copy.copy(d)), copy.copy(t) is t, copy.copy(f) is f, copy.copy(f),"
         " copy.copy({1, True, 2}), copy.copy({(1, 2): 3}), copy.copy(Counter('aab')), copy.copy(OrderedDict(b=1, a=2)),"
         " copy.copy([1, [2]])])({'b': 1, '1': 2, 'a': 3}, (1, 2), frozenset({3}))"),
        ("mt_set_algebra_kind", PROBE,
         "(lambda f, s: [(type(x).__name__, sorted(x)) for x in [f | s, s | f, f & {1}, f - {1}, f ^ {9}, f.union(), f.copy(), s.copy()]])(frozenset({1, 2}), {2, 3})"),
    ]
    for rid, setup, expr in extra_rows:
        rows.append({"id": rid, "expr": expr, "_setup": setup})

    # Every row is executed here first: a CPython error at top level is a
    # generator bug, not a pin.
    ncases = 0
    for row in rows:
        ns = {}
        exec(row["_setup"], ns)
        val = eval(row["expr"], ns)
        ncases += len(val) if isinstance(val, list) else 1
    here = pathlib.Path(__file__)
    dest = here.with_name("corpus.d") / "method_twin_matrix.json"
    dest.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    cat = here.with_name("method_twin_catalog.json")
    cat.write_text(json.dumps({"python": sys.version.split()[0], "static": sorted(f"{k}.{m}" for k, m in STATIC),
                               "catalog": catalog}, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in rows if "_xfail" in r]
    print(f"{len(rows)} rows / {ncases} cases ({len(xfails)} xfail rows) -> {dest} (python {sys.version.split()[0]})")
    print("xfails:", xfails)


if __name__ == "__main__":
    main()
