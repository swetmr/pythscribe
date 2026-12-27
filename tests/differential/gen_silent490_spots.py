"""Generate corpus.d/silent490_spots.json — CPython-pinned rows for the SILENT
wrong-value remainder of #490/#513 (plans/PLAN_490_silent.md).

Each row is a SPOT driven through the SHIPPED compile path by
tests/differential/run.mjs (`pyths compile` + the package runtime) and compared
with the pinned CPython oracle; error rows go through _probe, which returns the
exception TYPE name, so every row checks value AND exception type.

  R-A  dict-view receiver dispatch: a user/stdlib-mapping/Map-subclass get()/
       keys()/values() receives the EXACT arguments and its value is returned
       unchanged; non-dict builtins raise AttributeError; a builtin dict binds
       its own signature (item 1, item 2).
  R-B  static fast paths bind the canonical shape only; every other shape binds
       through the runtime twin (item 3).
  R-C  functools.lru_cache/cache key = CPython _make_key (item 4).
  R-D  plain-object dicts keep INSERTION order for array-index keys (item 5).

Run with the pinned oracle:  py -3.14 tests/differential/gen_silent490_spots.py
Every row is executed here first; a CPython error at top level is a generator
bug, not a pin.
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
MAP = PROBE + (
    "from collections import OrderedDict, ChainMap\n"
    "class M:\n"
    "    def __init__(self):\n"
    "        self.d = {'a': 1}\n"
    "    def get(self, k, default='DFLT'):\n"
    "        return self.d[k] if k in self.d else ('got:' + str(default))\n"
    "    def keys(self):\n"
    "        return ('x', 'y')\n"
    "    def values(self):\n"
    "        return (10, 20)\n"
    "class D(OrderedDict):\n"
    "    def get(self, k, default=None):\n"
    "        return 'D.get:' + str(k) + ':' + str(default)\n"
    "    def keys(self):\n"
    "        return ['kk']\n"
    "    def values(self):\n"
    "        return ['vv']\n"
    "class N:\n"
    "    def get(self, k, default=0):\n"
    "        return None\n"
    "class KI:\n"
    "    def keys(self):\n"
    "        return 5\n"
    "class P:\n"
    "    pass\n"
    "m = M()\n"
)
FAST = PROBE + (
    "class C:\n"
    "    def upper(self, n=1):\n"
    "        return 'C.upper' + str(n)\n"
    "    def lower(self):\n"
    "        return 'C.lower'\n"
    "    def reverse(self, a):\n"
    "        return 'C.reverse' + str(a)\n"
    "    def add(self, a, b=0):\n"
    "        return a + b\n"
    "def up(x):\n"
    "    return x.upper(1)\n"
)
LRU = PROBE + (
    "import functools\n"
    "from functools import lru_cache, cache\n"
    "class P:\n"
    "    def __init__(self, v):\n"
    "        self.v = v\n"
)
ORD = PROBE + (
    "import json, copy\n"
    "from collections import OrderedDict\n"
    "def w(d, k, v):\n"
    "    d[k] = v\n"
    "    return d\n"
    "def dl(d, k):\n"
    "    del d[k]\n"
    "    return d\n"
)

# (tag, setup, expr)
ROWS = [
    # ---------------- R-A: get ----------------
    ("get_user_default", MAP, "[m.get('zz', 5), m.get('zz', None), m.get('zz'), m.get('a')]"),
    ("get_user_kw_default", MAP, "m.get('zz', default=7)"),
    ("get_user_none_result", MAP, "N().get(1, 99)"),
    ("get_bound_value", MAP, "(lambda g: g('zz', 3))(m.get)"),
    ("get_chainmap_none_value", MAP, "[ChainMap({'a': None}).get('a', 5), ChainMap({'a': 1}).get('b', 5), ChainMap({}).get('b')]"),
    ("get_map_subclass_override", MAP, "(lambda d: [d.get('z', 7), d.get('z')])(D())"),
    ("get_dict_shapes", MAP,
     "[_probe(lambda: {}.get()), _probe(lambda: {'a': 1}.get('a', 2, 3)), _probe(lambda: {'a': 1}.get('a', default=2)),"
     " {'a': 1}.get('a', 2), {'a': 1}.get('b', 2), {'a': 1}.get('b')]"),
    ("get_dict_param_shapes", MAP, "(lambda d: [_probe(lambda: d.get(1, 2, 3)), _probe(lambda: d.get()), d.get('a'), d.get('q', 0)])({'a': 1})"),
    ("get_nondict_receivers", MAP,
     "[_probe(lambda: 'ab'.get(0)), _probe(lambda: [1].get(0)), _probe(lambda: (1,).get(0)), _probe(lambda: (5).get(0)),"
     " _probe(lambda: P().get('v')), _probe(lambda: None.get('a', 1))]"),
    ("get_nondict_param", MAP, "(lambda x: _probe(lambda: x.get(0, 'dflt')))('ab')"),
    # ---------------- R-A: keys / values ----------------
    ("keys_user_tuple", MAP, "[m.keys(), m.values()]"),
    ("keys_user_spread", MAP, "[[*m.keys()], list(m.values()), [k for k in m.keys()], sum(v for v in m.values())]"),
    ("keys_user_nonseq", MAP, "KI().keys()"),
    ("keys_map_subclass_override", MAP, "(lambda d: [d.keys(), d.values(), list(d.keys())])(D())"),
    ("keys_nondict_receivers", MAP,
     "[_probe(lambda: [1, 2].keys()), _probe(lambda: {1, 2}.values()), _probe(lambda: 'ab'.keys()), _probe(lambda: (1,).values())]"),
    ("keys_dict_extra_arg", MAP, "[_probe(lambda: {'a': 1}.keys(1)), _probe(lambda: {'a': 1}.values(x=1)), list({'a': 1}.keys())]"),
    # ---------------- R-B: static fast paths ----------------
    ("fast_str_rename", FAST,
     "[_probe(lambda: 'a'.upper(1)), _probe(lambda: 'A'.lower(x=1)), _probe(lambda: 'Ab'.upper(*[1])), 'Ab'.upper(*[]), 'Ab'.upper(**{}), 'Ab'.lower()]"),
    ("fast_str_rename_untyped", FAST, "[_probe(lambda: up('a')), up(C())]"),
    ("fast_user_rename_methods", FAST, "(lambda c: [c.upper(), c.upper(3), c.lower(), c.reverse(5), c.add(1, b=2)])(C())"),
    ("fast_list_append_kw", FAST, "(lambda xs: [_probe(lambda: xs.append(1, x=2)), xs])([1, 2])"),
    ("fast_list_append_star", FAST, "(lambda ys: [_probe(lambda: ys.append(*[3, 4])), ys, _probe(lambda: ys.append(*[5])), ys])([1, 2])"),
    ("fast_list_append_typed", FAST, "[_probe(lambda: xs.append(1, x=2)), xs, _probe(lambda: xs.append(**{})), xs.append(3), xs]".replace("xs", "XS"),),
    ("fast_list_mutator_values", FAST, "[XS.append(3), XS.insert(0, 0), XS.extend([4]), XS.copy(), XS.clear(), XS]"),
    ("fast_list_reverse_arg", FAST, "(lambda ys: [_probe(lambda: ys.reverse(1)), ys, ys.reverse(), ys])([1, 2, 3])"),
    ("fast_set_add_arg", FAST, "(lambda s: [_probe(lambda: s.add(2, 3)), sorted(s), s.add(4), sorted(s)])({1})"),
    ("fast_frozenset_add", FAST, "_probe(lambda: frozenset([1]).add(2))"),
    ("fast_isinstance", FAST,
     "[_probe(lambda: isinstance(1, int, foo=1)), isinstance(*[1, int]), _probe(lambda: isinstance(1)),"
     " _probe(lambda: isinstance(1, int, str)), isinstance(1, (str, int)), isinstance('a', int)]"),
    ("fast_list_mutators_kw", FAST,
     "(lambda zs: [_probe(lambda: zs.insert(0, 5, k=1)), _probe(lambda: zs.extend([1], k=1)), _probe(lambda: zs.copy(k=1)),"
     " _probe(lambda: zs.clear(k=1)), _probe(lambda: zs.copy(1)), zs])([1])"),
    ("fast_str_predicates", FAST,
     "[_probe(lambda: 'ab'.isalpha(k=1)), _probe(lambda: 'ab'.isspace(1)), _probe(lambda: 'a'.isascii(*[1])), ' '.isspace(*[]), 'ab'.isalpha()]"),
    ("fast_tuple_no_list_methods", FAST,
     "(lambda t: [_probe(lambda: t.append(3)), _probe(lambda: t.clear()), _probe(lambda: t.copy()), _probe(lambda: t.reverse()), t])((1, 2))"),
    ("fast_tuple_typed", FAST, "[_probe(lambda: T.clear()), _probe(lambda: T.copy()), T]".replace("T", "(1, 2)")),
    ("fast_bound_value_methods", FAST,
     "(lambda xs: [_probe(lambda: (lambda m: m(1, 2))(xs.append)), _probe(lambda: (lambda m: m(1))(xs.reverse)), xs])([9])"),
    ("fast_arity_backstop_param", FAST,
     "[_probe(lambda: (lambda x: x.reverse(1))([1])), _probe(lambda: (lambda s: s.add(1, 2))(set())),"
     " _probe(lambda: (lambda d: d.keys(1))({})), _probe(lambda: (lambda x: x.pop(1, 2, 3))([1]))]"),
    # ---------------- R-C: lru_cache / cache key ----------------
    ("lru_kw_mark", LRU + "calls = []\n@lru_cache\ndef f(a, b=0):\n    calls.append((a, b))\n    return a + b\n",
     "[f(1), f(1, 2), f(1, b=2), f(1, 2), f(b=2, a=1), len(calls), f.cache_info()]"),
    ("lru_generators_identity", LRU + "g = cache(lambda it: list(it))\n", "[g(iter([1, 2])), g(iter([3])), g(iter([]))]"),
    ("lru_instances_identity", LRU + "@cache\ndef pv(p):\n    return p.v\n", "[pv(P(1)), pv(P(2))]"),
    ("lru_hash_folding", LRU + "@cache\ndef h(x):\n    return repr(x)\n", "[h(1), h(True), h(1.0), h('1'), h((1,)), h((True,))]"),
    ("lru_typed", LRU + "@lru_cache(typed=True)\ndef ht(x):\n    return repr(x)\n", "[ht(1), ht(True), ht(1.0), ht.cache_info()]"),
    ("lru_unhashable", LRU + "@cache\ndef h(*a, **k):\n    return len(a)\n",
     "[_probe(lambda: h([1])), _probe(lambda: h({})), _probe(lambda: h(1, {})), h(1, **{}), _probe(lambda: h(1, x=[1]))]"),
    ("lru_kwargs_vs_dict_arg", LRU + "@cache\ndef f(a, *rest, **kw):\n    return (a, rest, kw)\n",
     "[f(1, x=2), _probe(lambda: f(1, {'x': 2})), f(1, **{}), f(1)]"),
    ("lru_maxsize_eviction", LRU + "@lru_cache(maxsize=2)\ndef sq(x):\n    return x * x\n",
     "[sq(1), sq(2), sq(3), sq(1), sq(3), sq.cache_info()]"),
    ("lru_maxsize_zero", LRU + "@lru_cache(maxsize=0)\ndef z(x):\n    return x\n", "[z(1), z(1), z.cache_info()]"),
    ("lru_bad_maxsize", LRU, "[_probe(lambda: lru_cache('x')), _probe(lambda: lru_cache(1.5))]"),
    ("lru_bare_decorator", LRU + "@functools.lru_cache\ndef bd(x):\n    return x + 1\n", "[bd(1), bd(1), bd.cache_info()]"),
    ("lru_cache_clear", LRU + "@cache\ndef c1(x):\n    return x\n", "[c1(1), c1(1), (c1.cache_clear(), c1.cache_info())[1]]"),
    ("lru_method_kw", LRU + "class K:\n    @lru_cache\n    def meth(self, a, b=1):\n        return (a, b)\n",
     "(lambda k: [k.meth(1), k.meth(1, b=3), k.meth(1, 3)])(K())"),
    # ---------------- R-D: plain-dict insertion order ----------------
    ("ord_literal", ORD, "(lambda d: [d, list(d), list(d.keys()), list(d.values()), list(d.items()), [k for k in d]])({'b': 1, '1': 2})"),
    ("ord_json", ORD, "[json.dumps({'b': 1, '1': 2}), json.loads('{\"b\": 1, \"1\": [2, {\"9\": 0, \"a\": 1}], \"b\": 3}')]"),
    ("ord_comprehension", ORD, "[{str(i): i for i in [3, 1, 2]}, {f'{i}': i for i in [3, 1, 2]}, {f'k{i}': i for i in [3, 1]}]"),
    ("ord_str_keys_literal", ORD, "{str(3): 'a', str(1): 'b', 'z': 'c'}"),
    ("ord_writes", ORD,
     "(lambda h: (w(h, '0', 5), h.update({'5': 1, 'a': 2}), h.setdefault('2', 0), h)[3])(dict(b=1))"),
    ("ord_delete_readd", ORD, "w(dl(w({'x': 1}, '1', 2), '1'), '1', 3)"),
    ("ord_copy_merge", ORD,
     "(lambda d: [d.copy(), dict(d), {**d, 'a': 3}, copy.deepcopy(d), OrderedDict(d), d == {'1': 2, 'b': 1}])({'b': 1, '1': 2})"),
    ("ord_popitem", ORD, "(lambda d: [d.popitem(), d])({'b': 1, '1': 2, 'c': 3, '0': 4})"),
    ("ord_iter_consumers", ORD, "(lambda d: [list(d)[::-1], [k for k in d][0], ', '.join(d), max(d, key=lambda k: 0)])({'b': 1, '1': 2, '0': 3})"),
    ("ord_nested_repr", ORD, "[{'b': {'2': 1, 'a': 0}, '1': [{'9': 0, 'x': 1}]}]"),
    ("ord_pop_readd", ORD, "(lambda d: (d.pop('b'), w(d, 'b', 1), list(d))[2])({'b': 0, '1': 2, 'c': 3})"),
    ("ord_kwargs_dict", ORD, "dict(**{'b': 1, '1': 2})"),
]


def main():
    out, seen = [], set()
    for tag, setup, expr in ROWS:
        rid = f"silent490_{tag}"
        assert rid not in seen, rid
        seen.add(rid)
        setup_full = setup
        if "XS" in expr:
            setup_full = setup + "XS = [1, 2]\n"
        ns = {}
        exec(setup_full, ns)
        eval(expr, ns)  # a CPython error here is a generator bug
        out.append({"id": rid, "expr": expr, "_setup": setup_full})
    dest = pathlib.Path(__file__).with_name("corpus.d") / "silent490_spots.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(out)} rows -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
