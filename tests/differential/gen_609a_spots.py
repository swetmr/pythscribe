"""Generate corpus.d/a609a_spots.json -- CPython-pinned SPOTs for 609a (plans/PLAN_609a.md).

The three lifted A.11 refusal classes, each row driven through the SHIPPED path (`pyths compile` +
node, repr-compared against the live CPython oracle by tests/differential/run.mjs):

  B1  bytes / bytearray methods (every implemented method, its optional arguments, the error arms,
      the exact-bytes identity results, the bytes repr quoting);
  B5  builtin iterator objects as values (laziness, one-shot exhaustion, type()/repr/isinstance
      identity, the iterator consumers sorted/min/max/sum/join/unpack/in, the name-binding arm);
  R24 seeded random (CPython's MT19937 streams through every binding form).

Every exception arm is pinned as `Type: message` through `_k`, so a wrong error KIND or TEXT is as
RED as a wrong value. Run with the pinned oracle:  py -3.14 tests/differential/gen_609a_spots.py
Every row is executed here first (a row that fails under CPython is a generator bug, not a pin).
"""
import json
import pathlib
import sys

K = (
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

ROWS = []


def row(rid, setup, expr):
    ROWS.append({"id": rid, "_setup": K + setup, "expr": expr})


# ---- B1: bytes / bytearray methods ----------------------------------------------------------
row("b1_split_family", "b = b'  a,b  c,,d '\nba = bytearray(b)\n",
    "(b.split(), b.split(b','), b.split(b',', 1), b.rsplit(None, 1), b.rsplit(b',', 2), ba.split(),"
    " b.split(maxsplit=0), _k(lambda: b.split(b'')), _k(lambda: b.split('a')), b'a\\nb\\r\\nc\\rd'.splitlines(True))")
row("b1_strip_partition", "b = b'xxhixx'\n",
    "(b.strip(b'x'), b.lstrip(b'x'), b.rstrip(b'x'), b'  t \\t'.strip(), b.partition(b'h'), b.rpartition(b'x'),"
    " b.partition(b'zz'), _k(lambda: b.partition(b'')), _k(lambda: b.strip('x')), bytearray(b).partition(b'i'))")
row("b1_pad_case", "b = b'Hello wORLD 3x'\n",
    "(b.center(20, b'*'), b.ljust(16), b.rjust(16, bytearray(b'.')), b'-42'.zfill(6), b.upper(), b.lower(),"
    " b.swapcase(), b.title(), b.capitalize(), _k(lambda: b.center(9, b'ab')), _k(lambda: b.center(9, 'a')))")
row("b1_predicates", "",
    "(b'abc'.isalpha(), b'a1'.isalnum(), b'12'.isdigit(), b' \\t\\x0b'.isspace(), b'\\x1c'.isspace(), b'ab'.islower(),"
    " b'AB1'.isupper(), b'Ab Cd'.istitle(), b'\\x80'.isascii(), b''.isalpha(), b'\\x80cat'.islower())")
row("b1_replace_translate", "t = bytes.maketrans(b'ab', b'xy')\n",
    "(b'aaa'.replace(b'a', b'bb', 2), b'AB'.replace(b'', b'-'), b'AB'.replace(b'', b'-', 2), b'ab'.translate(t),"
    " b'abc'.translate(None, b'b'), b'abc'.translate(t, delete=b'c'), _k(lambda: b'a'.translate(b'x')),"
    " _k(lambda: bytes.maketrans(b'a', b'')), len(t), type(bytearray.maketrans(b'', b'')).__name__)")
row("b1_join_affix", "",
    "(b','.join([b'a', bytearray(b'b'), b'c']), bytearray(b'-').join((b'x',)), b''.join(iter([b'p', b'q'])),"
    " _k(lambda: b','.join([b'a', 'b'])), _k(lambda: b','.join(5)), b'abc'.removeprefix(b'ab'), b'abc'.removesuffix(b'z'))")
row("b1_hex_fromhex", "b = b'\\x00\\x7f\\xff\\x10\\xab'\n",
    "(b.hex(), b.hex(':'), b.hex('-', 2), b.hex(b'_', -2), b.hex(sep=' ', bytes_per_sep=3), bytes.fromhex(' 61 62\\t63 '),"
    " bytearray.fromhex('ff00'), bytes.fromhex(b'4142'), _k(lambda: bytes.fromhex('6')), _k(lambda: bytes.fromhex('6g')),"
    " _k(lambda: b.hex('::')), _k(lambda: bytes.fromhex(5)))")
row("b1_expandtabs_decode", "",
    "(b'a\\tb\\r\\tc'.expandtabs(), b'01\\t012'.expandtabs(4), b'a\\tb'.expandtabs(0), b'\\xe9'.decode('latin-1'),"
    " b'\\xc3\\xa9'.decode(errors='strict'), b'\\xff'.decode('ascii', errors='replace'), _k(lambda: b'\\xff'.decode()))")
row("b1_identity_results", "b = b'abc'\n",
    "(b.strip() is b, b.center(1) is b, b.replace(b'z', b'y') is b, b.translate(None) is b, b.split()[0] is b,"
    " b.partition(b'z')[0] is b, b.zfill(2) is b, b.upper() is b, bytearray(b).strip() is bytearray(b))")
row("b1_bytearray_kind", "ba = bytearray(b'a b')\n",
    "(ba.upper(), ba.split(), ba.center(5), ba.replace(b' ', b'_'), type(ba.title()).__name__,"
    " (ba.resize(5), ba)[1], _k(lambda: ba.resize(-1)))")
row("b1_repr_quotes", "",
    "(b\"'\", b'\\'\"', bytearray(b\"'\"), b'\\\\\\'', repr(b'a\\'b'), str(bytearray(b'x\"y')))")
row("b1_ord_bytes", "", "(ord(b'a'), ord(bytearray(b'\\xff')), _k(lambda: ord(b'ab')), _k(lambda: ord(5)))")
row("b1_shadowed_bytes", "def bytes(x):\n    return 'q' * x\n", "(bytes(3).center(5), bytes(1).upper())")

# ---- B5: builtin iterator objects -----------------------------------------------------------
row("b5_type_identity", "",
    "(type(enumerate([])) == enumerate, type(map(str, [])) is map, type(filter(None, [])) is filter, type(zip()) is zip,"
    " type(reversed((1,))) is reversed, isinstance(map(str, []), map), isinstance(iter([]), map),"
    " isinstance(zip(), (map, zip)), issubclass(enumerate, object), repr(map), map.__name__)")
row("b5_unnamed_types", "",
    "(type(iter([])).__name__, type(iter(())).__name__, type(iter('a')).__name__, type(iter('\\xe9')).__name__,"
    " type(iter(b'')).__name__, type(iter({})).__name__, type(iter({1})).__name__, type(iter(range(3))).__name__,"
    " type(reversed([])).__name__, type(reversed(range(2))).__name__, type(reversed({})).__name__,"
    " type(iter({}.values())).__name__, isinstance(iter([]), type(iter([]))))")
row("b5_repr", "",
    "(repr(iter([]))[:22], repr(map(str, []))[:15], repr(enumerate(''))[:21], str(zip())[:15])")
row("b5_lazy_one_shot", "log = []\ndef f(x):\n    log.append(x)\n    return x * 2\nm = map(f, [1, 2, 3])\n",
    "(len(log), next(m), len(log), list(m), list(m), next(m, 'done'), iter(m) is m)")
row("b5_infinite_inputs",
    "class Counter:\n    def __init__(self):\n        self.c = 0\n    def __iter__(self):\n        return self\n"
    "    def __next__(self):\n        self.c += 1\n        return self.c\n",
    "(next(enumerate(Counter())), next(map(lambda v: -v, Counter())), next(filter(lambda v: v > 3, Counter())),"
    " next(zip(Counter(), 'ab')))")
row("b5_stopiteration_from_fn", "def stop_at(v):\n    def f(x):\n        if x == v:\n            raise StopIteration\n        return x\n    return f\n",
    "(list(map(stop_at(3), [1, 2, 3, 4])), list(filter(stop_at(2), [1, 2, 3])))")
row("b5_consumers", "",
    "(sorted(map(abs, [-3, 1, -2])), min(iter([4, 2])), max(filter(None, [0, 5, 3])), sum(map(int, '123')),"
    " '|'.join(map(str, reversed(range(3)))), dict(zip('ab', range(2))), list(enumerate('ab', 1)),"
    " 2 in map(int, '123'), any(map(bool, [0, 1])), tuple(zip('ab', 'cd')), set(map(len, ['a', 'bb'])) == {1, 2})")
row("b5_unpack_and_star", "a, b = map(int, '4 5'.split())\nc, *d = iter([1, 2, 3])\n",
    "(a, b, c, d, [*map(str, (1, 2))], (*zip([1], [2]),))")
row("b5_errors", "",
    "(_k(lambda: next([1])), _k(lambda: len(map(str, []))), _k(lambda: map(str, [])[0]), _k(lambda: map(len)),"
    " _k(lambda: reversed({1})), _k(lambda: reversed(iter([]))), _k(lambda: iter(5)), _k(lambda: iter(5, 1)),"
    " _k(lambda: list(zip([1], [], strict=True))), _k(lambda: list(map(len, ['a'], ['b', 'c'], strict=True))),"
    " _k(lambda: filter(None)), _k(lambda: next()))")
row("b5_callable_and_getitem",
    "class Seq:\n    def __getitem__(self, i):\n        if i > 2:\n            raise IndexError(i)\n        return i * 10\n"
    "it = iter([5, 6, 0, 7]).__next__\n",
    "(list(iter(it, 0)), list(iter(Seq())), type(iter(Seq())).__name__, list(Seq()), [x for x in Seq()])")
row("b5_live_list_iterators", "xs = [1, 2]\nit = iter(xs)\nxs.append(3)\nys = [1, 2, 3]\nr = reversed(ys)\nys.pop()\n",
    "(list(it), list(r), iter([]).__length_hint__())")
row("b5_shadowed_names", "def iter(x):\n    return 'mine'\nmap = 7\n",
    "(iter([1]), map, type(enumerate([])) == enumerate)")
row("b5_comprehension_over_iterators", "",
    "([i * x for i, x in enumerate([3, 4])], [c for c in reversed('abc')], {k: v for k, v in zip('ab', 'cd')})")

# ---- R24: seeded random (CPython's MT19937) ---------------------------------------------------
row("r24_module_seed", "import random\nrandom.seed(1234)\n",
    "(random.random(), random.randint(1, 11), random.getrandbits(70), random.randrange(10, 100, 7),"
    " random.choice('abcdef'), random.uniform(1, 3))")
row("r24_shuffle_sample", "import random\nrandom.seed(1234)\nxs = list(range(10))\nrandom.shuffle(xs)\n",
    "(xs, random.choice(xs), random.choices(['red', 'black', 'green'], [18, 18, 2], k=6), random.sample(range(3), 3),"
    " random.sample(['x', 'y'], k=3, counts=[2, 1]))")
row("r24_instance_forms", "import random\nfrom random import Random as R\nr = random.Random(42)\nq = R(42)\n",
    "(r.random() == q.random(), r.randint(1, 100), [r.randrange(5) for _ in range(5)], r.randbytes(4))")
row("r24_seed_types", "import random\n",
    "[random.Random(s).random() for s in (0, -5, 2**64 + 1, True, 3.0, -2.75, 'hello', b'hello', bytearray(b'q'))]")
row("r24_seed_v1_and_state", "import random\nrandom.seed('abc', version=1)\nv1 = random.random()\nst = random.getstate()\nx = random.random()\nrandom.setstate(st)\n",
    "(v1, x == random.random(), st[0], len(st[1]))")
row("r24_star_import", "from random import *\nseed(7)\n", "(randint(1, 1000), random(), choice([1, 2, 3]))")
row("r24_alias_and_reseed", "import random\ns = random.seed\ns(42)\na = random.randint(1, 100)\nr = random.Random()\nr.seed(42)\n",
    "(a, r.randint(1, 100), random.Random(42).randint(1, 100))")
row("r24_errors", "import random\nr = random.Random(1)\n",
    "(_k(lambda: r.randrange(0)), _k(lambda: r.randint(5, 1)), _k(lambda: r.choice([])), _k(lambda: r.getrandbits(-1)),"
    " _k(lambda: r.sample(range(3), 4)), _k(lambda: r.sample({1, 2}, 1)), _k(lambda: random.Random([1])),"
    " _k(lambda: r.choices('ab', 3)), _k(lambda: r.shuffle((1, 2))), r.shuffle([1]))")
row("r24_unseeded_admitted", "import random\nrandom.seed()\nr = random.Random()\n",
    "(0 <= random.random() < 1, r.randint(3, 3), type(r.random()).__name__)")
row("r24_shadowed_random", "random = 5\n", "(random + 1,)")


def main():
    out = pathlib.Path(__file__).resolve().parent / "corpus.d" / "a609a_spots.json"
    bad = 0
    for r in ROWS:
        ns = {}
        try:
            exec(r["_setup"], ns)
            eval(r["expr"], ns)
        except BaseException as e:  # a row that cannot run under CPython is a generator bug
            print(f"ROW FAILS UNDER CPYTHON: {r['id']}: {type(e).__name__}: {e}", file=sys.stderr)
            bad += 1
    if bad:
        sys.exit(1)
    out.write_text(json.dumps(ROWS, indent=1, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(ROWS)} rows -> {out}")


if __name__ == "__main__":
    main()
