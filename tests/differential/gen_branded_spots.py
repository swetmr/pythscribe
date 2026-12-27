"""Generate corpus.d/branded_spots.json — CPython-pinned SPOT rows for
specs/29-09-26-lib-js-branded-repr (V1/V2/V2b/V4/V7 + the r1-review
blockers B2-B5), driven through the SHIPPED compile path by run.mjs (which
runs every row in BRAND-AUDIT mode: an unbranded plain-object dict reprs as
`JSdict{...}`, so every value CPython reports as a dict must be branded).

  B2  fast paths trusted parameter ANNOTATIONS (R4)
  B3  bytes/bytearray methods reached TypedArray members (R5)
  B4  a namedtuple was classified as a list (R1 prototype brand)
  B5  dict.fromkeys stringified non-str keys
  V2  every Python dict producer is branded: a branded dict keeps dict
      semantics for a function-valued key (`d.get("get")` is the value),
      an unbranded one would call it — so `d["get"] = g; d.get("get") is g`
      is the oracle-derived brand probe, plus the audit repr
  V2b metadata is never data: len/keys/items/repr/==/json.dumps/**, and the
      brand survives clear/popitem/update/pop
  V7  dynamic callees on the fast call shape: bound method, getattr, a
      rebound name, user classes with the same method name, __getattr__,
      a property-backed method

Run with the pinned oracle:  py -3.14 tests/differential/gen_branded_spots.py
"""
import json
import pathlib

PROBE = (
    "def _p(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__\n"
    "def g(*a):\n"
    "    return 'g-called'\n"
    "def _brand(d):\n"
    "    d['get'] = g\n"
    "    r = d.get('get') is g\n"
    "    del d['get']\n"
    "    return r\n"
)

ROWS = {
    # ---- B2 / V4: annotations never narrow the value domain (R4) ----
    "br_b2_annotated": (
        "def is_word(s: str):\n    return s.isalpha()\n"
        "def is_sp(s: str):\n    return s.isspace()\n"
        "def up(s: str):\n    return s.upper()\n"
        "def low(s: str):\n    return s.lower()\n"
        "def reset(xs: list):\n    xs.clear()\n    return xs\n"
        "def add(xs: list):\n    xs.append(9)\n    return xs\n"
        "def ext(xs: list):\n    xs.extend([1])\n    return xs\n"
        "def ins(xs: list):\n    xs.insert(0, 1)\n    return xs\n"
        "def cp(xs: list):\n    return xs.copy()\n"
        "def sadd(s: set):\n    s.add(1)\n    return s\n",
        "[_p(lambda: is_word(None)), _p(lambda: is_sp(5)), _p(lambda: up(None)), _p(lambda: low(3)),"
        " _p(lambda: reset({'a': 1})), _p(lambda: add((1, 2))), _p(lambda: ext('ab')), _p(lambda: ins({1})),"
        " _p(lambda: cp((1, 2))), _p(lambda: sadd(frozenset({2}))), _p(lambda: is_word('ab')), _p(lambda: add([1]))]",
    ),
    # ---- B3: bytes / bytearray are table kinds (R5) ----
    "br_b3_bytes": (
        "def _st(f, r):\n    v = _p(f)\n    return v + ' | ' + repr(r)\n",
        "(lambda b, ba: [_p(lambda: b.reverse()), _p(lambda: b.find(b'-')), _p(lambda: b.sort()),"
        " _p(lambda: b.count(b'a')), _p(lambda: b.index(b'b')), _p(lambda: b.copy()), _p(lambda: b.append(1)),"
        " _st(lambda: ba.reverse(), ba), _st(lambda: ba.append(120), ba), _st(lambda: ba.pop(), ba),"
        " _p(lambda: ba.find(b'b')), _st(lambda: ba.clear(), ba), _p(lambda: b.startswith(b'a')),"
        " _p(lambda: b.startswith(b'a'))])(b'a-b', bytearray(b'abc'))",
    ),
    # ---- B4: namedtuple is a tuple (prototype brand) ----
    "br_b4_namedtuple": (
        "from collections import namedtuple\nP = namedtuple('P', 'x y')\n",
        "(lambda p: [_p(lambda: p.sort()), _p(lambda: p.count(1)), _p(lambda: p.append(3)), _p(lambda: p.index(1)),"
        " _p(lambda: p.clear()), _p(lambda: p.reverse()), _p(lambda: p.pop()), _p(lambda: p.copy()),"
        " isinstance(p, tuple), p, p._asdict(), _brand(p._asdict())])(P(2, 1))",
    ),
    # ---- B5: dict.fromkeys keeps the key objects ----
    "br_b5_fromkeys": (
        "",
        "[dict.fromkeys([1, 2]), {}.fromkeys([(1, 2), True], 0), dict.fromkeys('ab'), dict.fromkeys([1, '1']),"
        " _brand(dict.fromkeys('ab')), list(dict.fromkeys([2, 1, 2]))]",
    ),
    # ---- V2: every Python dict producer is branded ----
    "br_v2_producers": (
        "import json\nimport copy\nfrom collections import namedtuple\n"
        "def kwc(**kw):\n    return kw\n"
        "def kwget(**kw):\n    return kw.get('a', 'dflt')\n"
        "class O:\n    def __init__(self):\n        self.x = 1\n"
        "Q = namedtuple('Q', 'a')\n",
        "[_brand({'a': 1}), _brand({}), _brand({k: 1 for k in 'ab'}), _brand(dict()), _brand(dict(a=1)),"
        " _brand(dict(**{'a': 1})), _brand(dict([('a', 1)])), _brand(kwc(a=1)), _brand(kwc()), kwget(get=g),"
        " _brand(json.loads('{\"a\": {\"b\": {}}}')), _brand(json.loads('{\"a\": {\"b\": {}}}')['a']),"
        " _brand(json.loads('{}')), _brand(json.loads('[{\"x\": 1}]')[0]), _brand(json.loads('{\"1\": 2, \"a\": 3}')),"
        " _brand(copy.copy({'a': 1})), _brand(copy.deepcopy({'a': {'b': 1}})), _brand(copy.deepcopy({'a': {'b': 1}})['a']),"
        " _brand({'a': 1}.copy()), _brand({**{'a': 1}, 'b': 2}), _brand(vars(O())),"
        " _brand(Q(1)._asdict()), json.loads('{\"n\": [{}, {\"k\": null}]}'), kwc(x=1, y={})]",
    ),
    # ---- V2′ (U-1b): every producer that can put a CALLABLE under a brand
    # key yields a dict that keeps dict semantics for it. `_gz(d)` calls the
    # dict method `get` on a dict holding `g` under 'get' — CPython returns
    # the default 5; a missing brand would call `g` ('g-called'). The
    # twin-name witness: a callable under 'append' (a LIST method name) must
    # keep CPython's AttributeError, so the brand keys are every method name
    # the classifier is consulted on, not only dict.* ----
    "br_v2p_callable_producers": (
        "import copy\nimport re\nfrom collections import namedtuple\n"
        "def kwc(**kw):\n    return kw\n"
        # r4 (fable review): a stdlib producer storing a CALLER-SUPPLIED value —
        # re groupdict(default) with twin-named unmatched groups; the leak is
        # sticky across a later routed write and across .copy().
        "def gd(p, s):\n    return re.match(p, s).groupdict(g)\n"
        "def gd_w():\n    d = gd(r'(?P<get>a)?b', 'b')\n    d['x'] = 1\n    return d\n"
        "def _gz(d):\n    return _p(lambda: d.get('zz', 5))\n"
        "class O:\n    def __init__(self):\n        self.get = g\n"
        "Q = namedtuple('Q', 'get a')\n"
        "def sub():\n    d = {}\n    d['get'] = g\n    return d\n"
        "def sdef():\n    d = {}\n    d.setdefault('get', g)\n    return d\n"
        "def upd1():\n    d = {'a': 1}\n    d.update({'get': g})\n    return d\n"
        "def upd2():\n    d = {}\n    d.update(get=g)\n    return d\n"
        "def upd3():\n    d = {}\n    d.update([('get', g)])\n    return d\n"
        "def ior():\n    d = {'a': 1}\n    d |= {'get': g}\n    return d\n"
        "def lit_var():\n    h = g\n    return {'a': 1, 'get': h}\n"
        "def lit_fs():\n    k = 'et'\n    return {f'g{k}': g}\n"
        "def aug():\n    d = {'get': 0}\n    d['get'] = g\n    return d\n"
        "def app():\n    d = {}\n    d['append'] = g\n    return _p(lambda: d.append(1))\n"
        "def app_lit():\n    h = g\n    return _p(lambda: {'append': h}.append(1))\n",
        "[_gz(sub()), _gz(sdef()), _gz(upd1()), _gz(upd2()), _gz(upd3()), _gz(ior()), _gz(lit_var()), _gz(lit_fs()),"
        " _gz(aug()), _gz({k: g for k in ['get']}), _gz(dict(get=g)), _gz(dict({'get': g})), _gz(dict([('get', g)])),"
        " _gz(dict(**{'get': g})), _gz(kwc(get=g)), _gz(dict.fromkeys(['get'], g)), _gz({**{'get': g}}),"
        " _gz({'a': 1} | {'get': g}), _gz({'get': g}.copy()), _gz(copy.copy({'get': g})),"
        " _gz(copy.deepcopy({'get': g})), _gz(copy.deepcopy({'x': {'get': g}})['x']), _gz(vars(O())),"
        " _gz(Q(g, 1)._asdict()), app(), app_lit(), _gz(sub().copy()), _gz(copy.copy(sub())),"
        " _gz({f'g{k}': g for k in ['et']}),"
        " _gz(gd(r'(?P<get>a)?b', 'b')), _p(lambda: list(gd(r'(?P<get>a)?(?P<keys>b)?c', 'c').keys())),"
        " _gz(gd_w()), _gz(gd(r'(?P<get>a)?b', 'b').copy()), _p(lambda: gd(r'(?P<append>a)?b', 'b').append(1))]",
    ),
    # ---- V2b′ (U-1b): a PARTIAL deletion keeps the brand — the dict still
    # holds callables under brand keys after `pop`/`popitem`/`del` ----
    "br_v2b_partial_delete": (
        "def _del(d):\n    del d['append']\n    return _p(lambda: d.get('zz', 5))\n",
        "(lambda d: [d.pop('get') is g, _p(lambda: list(d.keys())), _p(lambda: d.append(1)),"
        " d.popitem()[0], _del(d), _p(lambda: len(list(d.values()))), len(d)])({'get': g, 'append': g, 'keys': g, 'values': g, 'x': g})",
    ),
    # ---- V2b: metadata is never data; the brand survives every mutation ----
    "br_v2b_not_data": (
        "import json\ndef f(**kw):\n    return sorted(kw)\n",
        "(lambda d: [len(d), list(d), list(d.keys()), list(d.items()), repr(d), d == {'a': 1, 'b': 2},"
        " json.dumps(d), f(**d), [k for k in d], {**d}, _brand(d), d.pop('a'), _brand(d), d.popitem(), _brand(d),"
        " d.update({'z': 1}), _brand(d), d.setdefault('y', 2), d.clear(), _brand(d), len(d), d])({'a': 1, 'b': 2})",
    ),
    "br_v2b_function_values": (
        "",
        "(lambda d: [d.get('get') is g, d.get('nope', 7), _p(lambda: list(d.keys())), _p(lambda: d.append(1)),"
        " len(d), 'get' in d])({'get': g, 'keys': g, 'append': g})",
    ),
    # ---- V7: dynamic callees on the fast call shape ----
    "br_v7_dynamic": (
        "class C:\n    def append(self, x):\n        return ('C.append', x)\n"
        "    def get(self, k, d=None):\n        return ('C.get', k, d)\n"
        "    def strip(self):\n        return 'C.strip'\n"
        "class G:\n    def __getattr__(self, n):\n        return lambda *a: ('G', n, a)\n"
        "class Pr:\n    n = 0\n    @property\n    def get(self):\n        Pr.n += 1\n        return lambda k: 'prop:' + k\n"
        "def v_bound(d):\n    m = d.get\n    return m('a')\n"
        "def v_getattr(d):\n    return getattr(d, 'get')('a')\n"
        "def v_rebound(d):\n    get = d.get\n    return get('zz', 3)\n"
        "def v_bound_append(xs):\n    m = xs.append\n    m(5)\n    return xs\n",
        "(lambda d, xs: [v_bound(d), v_rebound(d), v_bound_append(xs),"
        " C().append(1), C().get('k'), C().strip(), G().append(1), G().get('k'),"
        " Pr().get('a'), Pr.n, _p(lambda: (1).append(2)), _p(lambda: None.get('a'))])({'a': 1}, [1])",
    ),
    # ---- V7 pinned RED (pre-existing at f12bcbc8, out of scope for #490s):
    # a BOUND-METHOD value of a dict that holds a callable under the same
    # twin name. `m = d.get` reaches pyBoundMethod's own-callable arm, which
    # returns the stored function instead of binding dict.get.
    "br_v7_bound_own_callable": (
        "def v_bound_own(d):\n    m = d.get\n    return _p(lambda: m('zz', 5))\n",
        "v_bound_own({'get': g})",
    ),
}


# Pinned RED ratchet rows (corpus.d MANIFEST xfail list, #599): the differential RUNS the row and
# requires it to still MISMATCH CPython (a match is XPASS, RED) until the named gap is fixed.
SKIPS = {
    # (br_v7_bound_own_callable: fixed by jsc1 R1, #572 -- a dict's attribute namespace is its method twins)
}


def main():
    rows = []
    for rid, (setup, expr) in ROWS.items():
        row = {"id": rid, "expr": expr, "_setup": PROBE + setup}
        if rid in SKIPS:
            row["_xfail"] = SKIPS[rid]
        ns = {}
        exec(row["_setup"], ns)
        eval(row["expr"], ns)  # a CPython error at top level is a generator bug, not a pin
        rows.append(row)
    dest = pathlib.Path(__file__).with_name("corpus.d") / "branded_spots.json"
    dest.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(rows)} rows -> {dest}")


if __name__ == "__main__":
    main()
