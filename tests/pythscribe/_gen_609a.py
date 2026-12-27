"""609a differential program generators (PBT-style: seeded random inputs, CPython is the oracle).

Each generator returns ONE Python program whose every line prints either a value's repr or the
`Type: message` of the exception it raised, so a wrong value, a wrong exception KIND and a wrong
exception TEXT are all line diffs against CPython 3.14. Programs are plain Python (no PythScribe
syntax), so the same file runs under `py -3.14` and through `pyths run` / `pyths compile`.

  bytes_program(seed, n)    the bytes / bytearray method surface (every optional argument, the
                            error arms, the exact-bytes identity results)
  iter_program(seed, n)     builtin iterator objects (iter/map/filter/zip/enumerate/reversed):
                            laziness, one-shot exhaustion, type identity, repr, consumers
  random_program(seeds)     MT19937 streams: every exact Random method over many seeds and calls
"""
from __future__ import annotations

import random as _r

PRELUDE = (
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

_ALPHA = b" \t\n\r\x0b\x0cAaBbZz09-+_.,:'\"\\\x80\xff"


def _rb(g: _r.Random, lo: int = 0, hi: int = 8) -> bytes:
    return bytes(g.choice(_ALPHA) for _ in range(g.randint(lo, hi)))


def _lit(g: _r.Random, b: bytes, allow_ba: bool = True) -> str:
    if allow_ba and g.random() < 0.3:
        return f"bytearray({b!r})"
    return repr(b)


def _width(g: _r.Random) -> str:
    return g.choice(["-2", "0", "1", "3", "5", "8", "12", "True", "2.0", "'3'", "b'4'", "None"])


def _sub(g: _r.Random, recv: bytes) -> bytes:
    """A separator that is often present in `recv` (so the found arms are exercised)."""
    if recv and g.random() < 0.6:
        i = g.randrange(len(recv))
        return recv[i:i + g.randint(1, 2)]
    return _rb(g, 0, 2)


def bytes_program(seed: int, n: int) -> str:
    g = _r.Random(seed)
    lines = [PRELUDE]
    for k in range(n):
        recv = _rb(g)
        r = _lit(g, recv)
        lines.append(f"x = {r}")
        m = g.choice([
            "center", "ljust", "rjust", "zfill", "expandtabs", "strip", "lstrip", "rstrip", "split",
            "rsplit", "splitlines", "partition", "rpartition", "join", "replace", "translate",
            "removeprefix", "removesuffix", "hex", "fromhex", "isalnum", "isalpha", "isascii",
            "isdigit", "islower", "isspace", "istitle", "isupper", "lower", "upper", "swapcase",
            "capitalize", "title", "count", "find", "rfind", "index", "rindex", "startswith",
            "endswith", "decode", "maketrans", "resize",
        ])
        if m in ("center", "ljust", "rjust"):
            fill = g.choice(["", ", b'*'", ", bytearray(b'-')", ", b'ab'", ", '*'", ", None", ", 42", ", b''"])
            call = f"x.{m}({_width(g)}{fill})"
        elif m == "zfill":
            call = f"x.zfill({_width(g)})"
        elif m == "expandtabs":
            call = g.choice(["x.expandtabs()", f"x.expandtabs({g.randint(-2, 9)})",
                             f"x.expandtabs(tabsize={g.randint(0, 5)})", "x.expandtabs('2')", "x.expandtabs(2**31)"])
        elif m in ("strip", "lstrip", "rstrip"):
            arg = g.choice(["", "None", repr(_sub(g, recv)), f"bytearray({_sub(g, recv)!r})", "'a'", "97", "b' '"])
            call = f"x.{m}({arg})"
        elif m in ("split", "rsplit"):
            sep = g.choice(["", "None", repr(_sub(g, recv)), f"bytearray({_sub(g, recv)!r})", "b''", "'a'", "b' '"])
            ms = g.choice(["", "-1", "0", "1", "2", "3", "None", "'1'"])
            if g.random() < 0.3:
                parts = [f"sep={sep}"] if sep else []
                if ms:
                    parts.append(f"maxsplit={ms}")
                call = f"x.{m}({', '.join(parts)})"
            else:
                args = sep if sep else ("None" if ms else "")
                call = f"x.{m}({args}{', ' + ms if ms else ''})"
        elif m == "splitlines":
            call = g.choice(["x.splitlines()", "x.splitlines(True)", "x.splitlines(False)",
                             "x.splitlines(keepends=True)", "x.splitlines(0)", "x.splitlines('y')"])
            lines[-1] = f"x = {r[:-1] if r.endswith(')') and r.startswith('bytearray') else r}"
            lines[-1] = "x = " + _lit(g, bytes(g.choice(b"ab\n\r") for _ in range(g.randint(0, 8))))
        elif m in ("partition", "rpartition"):
            sep = g.choice([repr(_sub(g, recv)), f"bytearray({_sub(g, recv)!r})", "b''", "'a'", "None"])
            call = f"x.{m}({sep})"
            # the identity arms: the miss returns self; the bytes receiver hands back the sep object
            lines.append(f"s = {sep}")
            call = (f"(lambda t: (t, t[0] is x, t[2] is x, t[1] is s))(x.{m}(s))" if len(recv) >= 2
                    else f"x.{m}(s)")
        elif m == "join":
            items = ", ".join(g.choice([repr(_rb(g, 0, 3)), f"bytearray({_rb(g, 0, 3)!r})", "'s'", "7"])
                              if g.random() < 0.15 else repr(_rb(g, 0, 3)) for _ in range(g.randint(0, 4)))
            call = g.choice([f"x.join([{items}])", f"x.join(({items}{',' if items else ''}))", f"x.join(iter([{items}]))", "x.join(5)",
                             "x.join(None)"])
        elif m == "replace":
            old = g.choice([repr(_sub(g, recv)), "b''", "'a'"])
            new = g.choice([repr(_rb(g, 0, 2)), "b''", "bytearray(b'Q')"])
            cnt = g.choice(["", ", -1", ", 0", ", 1", ", 2", ", 'x'"])
            call = f"x.replace({old}, {new}{cnt})"
        elif m == "translate":
            tbl = g.choice(["None", f"bytes.maketrans({_sub(g, recv)!r}, {bytes(reversed(_sub(g, recv)))!r})",
                            "bytes(range(256))", "b'x'", "5"])
            dl = g.choice(["", f", {_sub(g, recv)!r}", f", delete={_sub(g, recv)!r}", ", 'a'"])
            call = f"x.translate({tbl}{dl})"
        elif m in ("removeprefix", "removesuffix"):
            a = recv[:g.randint(0, len(recv))] if m == "removeprefix" else recv[g.randint(0, len(recv)):]
            call = f"x.{m}({g.choice([repr(a), repr(_rb(g, 0, 2)), 'None', repr(str(a))])})"
        elif m == "hex":
            sep = g.choice(["", "':'", "b'-'", "'::'", "1", "None", "bytearray(b'.')", "'\\xe9'"])
            bps = g.choice(["", ", 1", ", 2", ", -2", ", 3", ", 0", ", '1'"])
            if not sep:
                bps = ""
            call = g.choice([f"x.hex({sep}{bps})", f"x.hex(sep={sep or repr(':')})"])
        elif m == "fromhex":
            s = "".join(g.choice("0123456789abcdefABCDEF  \tg") for _ in range(g.randint(0, 9)))
            call = g.choice([f"bytes.fromhex({s!r})", f"bytearray.fromhex({s!r})", f"bytes.fromhex({s.encode()!r})",
                             "bytes.fromhex(5)", f"x.fromhex({s!r})"])
        elif m == "maketrans":
            a = _rb(g, 0, 3)
            call = g.choice([f"bytes.maketrans({a!r}, {bytes(reversed(a))!r})[:8]",
                             f"bytes.maketrans({a!r}, b'zz')", f"bytearray.maketrans({a!r}, {a!r})[96:100]"])
        elif m == "resize":
            lines[-1] = f"x = bytearray({recv!r})"
            call = g.choice([f"(x.resize({g.randint(0, 10)}), x)", "x.resize(-1)", "x.resize('1')"])
        elif m in ("count", "find", "rfind", "index", "rindex"):
            s = g.choice([repr(_sub(g, recv)), str(g.choice(list(recv) or [97])), "'a'"])
            se = g.choice(["", ", 1", ", -3", ", 1, 4", ", None, -1"])
            call = f"x.{m}({s}{se})"
        elif m in ("startswith", "endswith"):
            s = g.choice([repr(_sub(g, recv)), f"({_sub(g, recv)!r}, {_rb(g, 0, 2)!r})", "97", "'a'"])
            call = f"x.{m}({s}{g.choice(['', ', 1', ', 0, 3'])})"
        elif m == "decode":
            call = g.choice(["x.decode()", "x.decode('latin-1')", "x.decode('ascii', 'ignore')",
                             "x.decode(errors='replace')", "x.decode(encoding='latin-1')", "x.decode('utf-8', 'strict', 1)"])
        else:
            # (arity misuse of the zero-argument methods is the shared binder's message wording,
            # `backlog_v0.2.11.md` 609a-B1 -- not this generator's subject)
            call = f"x.{m}()"
        lines.append(f"print({k}, _k(lambda: {call}))")
        # identity results (CPython return_self); an empty or 1-byte bytes is one of CPython's
        # cached singletons (b'' and the 256 single-byte objects) -- a separate identity class
        # (`backlog_v0.2.11.md` 609a-B2), so the identity probes run on receivers of >= 2 bytes.
        if len(recv) < 2 or m == "splitlines":
            continue
        if m in ("center", "ljust", "rjust", "zfill", "strip", "lstrip", "rstrip", "replace", "translate",
                 "removeprefix", "removesuffix", "lower", "upper", "title", "expandtabs"):
            lines.append(f"print({k}, 'is', _k(lambda: {call} is x))")
        if m in ("split", "rsplit", "splitlines"):
            lines.append(f"print({k}, 'is', _k(lambda: [y is x for y in {call}]))")
    return "\n".join(lines) + "\n"


def iter_program(seed: int, n: int) -> str:
    g = _r.Random(seed)
    lines = [PRELUDE, (
        "class Counter:\n"
        "    def __init__(self):\n"
        "        self.c = 0\n"
        "    def __iter__(self):\n"
        "        return self\n"
        "    def __next__(self):\n"
        "        self.c += 1\n"
        "        return self.c\n"
        "class Seq:\n"
        "    def __getitem__(self, i):\n"
        "        if i > 3:\n"
        "            raise IndexError(i)\n"
        "        return i * 10\n"
        "class Rev:\n"
        "    def __reversed__(self):\n"
        "        return iter('zyx')\n"
        "class Sized:\n"
        "    def __len__(self):\n"
        "        return 3\n"
        "    def __getitem__(self, i):\n"
        "        return 'abc'[i]\n"
        "def stop_at(v):\n"
        "    def f(x):\n"
        "        if x == v:\n"
        "            raise StopIteration\n"
        "        return x\n"
        "    return f\n"
        "def gen(n):\n"
        "    for i in range(n):\n"
        "        yield i\n"
    )]
    sources = ["[3, 1, 2]", "(4, 5)", "'abc'", "'h\\xe9'", "''", "b'xy'", "bytearray(b'q')", "{1: 'a', 2: 'b'}",
               "{7}", "frozenset({9})", "range(4)", "range(2**70, 2**70 + 2)", "{1: 2}.values()", "{1: 2}.items()",
               "{3: 4}.keys()", "gen(3)", "Seq()", "[]"]
    makers = [
        "iter({s})", "map(str, {s})", "map(lambda a, b: (a, b), {s}, {s})", "filter(None, {s})",
        "filter(lambda v: v, {s})", "zip({s}, {s})", "zip({s})", "enumerate({s})", "enumerate({s}, 5)",
        "enumerate({s}, start=-2)", "reversed({s})", "iter(iter({s}))", "map(stop_at(1), {s})",
        "filter(stop_at(2), {s})",
    ]
    consumers = [
        "list(it)", "(list(it), list(it))", "(next(it), list(it))", "next(it, 'dflt')", "type(it)", "type(it).__name__",
        "repr(it)[:repr(it).find(' at ')]", "iter(it) is it", "sorted(it)", "tuple(it)", "len(list(it))",
        "[v for v in it]", "sorted(map(repr, it))", "sum(1 for _ in it)", "'|'.join(map(repr, it))", "len(it)",
        "it[0]", "isinstance(it, type(it))", "min(it)", "max(it)",
        "(lambda a=list(it): (a, list(it)))()",
    ]
    for k in range(n):
        s = g.choice(sources)
        mk = g.choice(makers).format(s=s)
        con = g.choice(consumers)
        lines.append(f"print({k}, _k(lambda: (lambda it: {con})({mk})))")
    # fixed SPOTs: type identity against the builtin names, infinite inputs, callable_iterator
    lines += [
        "print(_k(lambda: (type(map(str, [])) is map, type(filter(None, [])) == filter, type(zip()) is zip,"
        " type(enumerate([])) is enumerate, type(reversed((1,))) is reversed)))",
        "print(_k(lambda: (isinstance(map(str, []), map), isinstance(iter([]), map), issubclass(map, object),"
        " isinstance(enumerate([]), (zip, enumerate)))))",
        "print(_k(lambda: (repr(map), repr(enumerate), repr(type(iter([]))), map.__name__, type(map))))",
        "it = enumerate(Counter())",
        "print(_k(lambda: (next(it), next(it))))",
        "it = map(lambda v: v * 2, Counter())",
        "print(_k(lambda: (next(it), next(it))))",
        "it = zip(Counter(), 'ab')",
        "print(_k(lambda: list(it)))",
        "c = iter([5, 6, 0, 7]).__next__",
        "print(_k(lambda: list(iter(c, 0))), _k(lambda: type(iter(c, 0)).__name__), _k(lambda: iter(5, 1)))",
        "print(_k(lambda: list(reversed(Rev()))), _k(lambda: list(reversed(Sized()))), _k(lambda: reversed({1})),"
        " _k(lambda: reversed(iter([1]))), _k(lambda: reversed(gen(2))))",
        "print(_k(lambda: next([1])), _k(lambda: next(None)), _k(lambda: map(len)),"
        " _k(lambda: iter()), _k(lambda: list(map(lambda a, b: a + b, [1, 2], [3], strict=True))),"
        " _k(lambda: filter(None)), _k(lambda: reversed()), _k(lambda: next()), _k(lambda: iter([], 1, 2)),"
        " _k(lambda: list(zip([1, 2], [3], strict=True))), _k(lambda: list(map(len, ['a'], ['b', 'c'], strict=True))))",
        "it = iter([1, 2])",
        "print(_k(lambda: (list(it), list(it), next(it, 'done'))))",
        "it = map(str, (1, 2))",
        "print(_k(lambda: (list(it), list(it), next(it, 'done'))))",
        "xs = [1, 2]",
        "it = iter(xs)",
        "xs.append(3)",
        "print(_k(lambda: list(it)))",
        "xs = [1, 2, 3]",
        "it = reversed(xs)",
        "xs.pop()",
        "print(_k(lambda: list(it)))",
        "a, b = map(int, '4 5'.split())",
        "print(a, b, *map(str, (1, 2)), sep='/')",
        "print(dict(zip('ab', range(2))), list(enumerate(zip('ab', 'cd'))), 2 in map(int, '123'))",
        "print(_k(lambda: [i for i, _ in enumerate(reversed('abc'))]), _k(lambda: [x for x in reversed([1, 2])]))",
        "print(_k(lambda: sorted(reversed(range(3)))), _k(lambda: sum(map(int, '12'))), _k(lambda: any(map(bool, [0, 1]))))",
        "print(_k(lambda: list(iter(Seq()))), _k(lambda: type(iter(Seq())).__name__), _k(lambda: list(Seq())))",
        "print(_k(lambda: iter([]).__length_hint__()), _k(lambda: hasattr(map(len, []), '__length_hint__')))",
        "print(_k(lambda: (lambda m: (m.__next__(), m.__iter__() is m))(map(str, [1]))))",
    ]
    return "\n".join(lines) + "\n"


def random_program(seeds: list, calls: int) -> str:
    lines = [PRELUDE, "import random"]
    for k, sd in enumerate(seeds):
        lines.append(f"r = random.Random({sd})")
        lines.append(f"print({k}, 'r', [r.random() for _ in range({calls})])")
        lines.append(f"print({k}, 'g', [r.getrandbits(b) for b in (0, 1, 7, 31, 32, 33, 63, 64, 65, 100, 200)])")
        lines.append(f"print({k}, 'i', [r.randint(-5, 7) for _ in range({calls})], [r.randrange(10**20) for _ in range(5)])")
        lines.append(f"print({k}, 'rr', [r.randrange(3, 50, 4) for _ in range(9)], [r.randrange(20, 1, -3) for _ in range(9)])")
        lines.append(f"print({k}, 'c', [r.choice('abcdefg') for _ in range({calls})], r.choice(range(10**6)))")
        lines.append(f"xs = list(range(20)); r.shuffle(xs); print({k}, 's', xs)")
        lines.append(f"print({k}, 'sm', r.sample(range(100), 10), r.sample('abcdef', 6), r.sample(range(10**6), 30)[:5],"
                     f" r.sample(['x', 'y'], k=3, counts=[2, 1]))")
        lines.append(f"print({k}, 'u', [r.uniform(-3, 9) for _ in range(5)], r.uniform(10**20, 1), r.triangular(), r.triangular(1, 9, 2))")
        lines.append(f"print({k}, 'ch', r.choices('abc', k=6), r.choices('abc', [1, 0, 5], k=6), r.choices('abc', cum_weights=[1, 2, 9], k=5))")
        lines.append(f"print({k}, 'rb', r.randbytes(0), r.randbytes(5), r.binomialvariate(1, 0.3), r.binomialvariate(5, 0.5), r.binomialvariate(30, 0.1))")
        # the transcendental distributions: CPython's algorithms over the exact stream (the
        # math-module transcendental contract: compared within 1e-9 * max(1, |x|) by the test)
        lines.append(f"print({k}, 'd', [r.gauss() for _ in range(4)], r.gauss(5, 2), r.normalvariate(1, 3),"
                     f" r.lognormvariate(0, 0.5), r.expovariate(2), r.expovariate(), r.vonmisesvariate(1, 4),"
                     f" r.vonmisesvariate(0, 0), r.gammavariate(0.5, 2), r.gammavariate(1, 1), r.gammavariate(3, 2),"
                     f" r.betavariate(2, 3), r.paretovariate(2), r.weibullvariate(1, 2), r.binomialvariate(100, 0.3),"
                     f" r.binomialvariate(40, 0.9), r.triangular(0, 10), r.triangular(3, 3))")
    # the module-level instance + its seeding forms
    for sd in seeds[:12]:
        lines.append(f"random.seed({sd}); print('m', {sd!r}, random.random(), random.randint(1, 10**9), random.getrandbits(40))")
    lines += [
        "random.seed('hello', version=1); print('v1', random.random())",
        "random.seed(b'hello', version=1); print('v1b', random.random())",
        "random.seed(12345); st = random.getstate(); a = random.random(); random.setstate(st); print('state', a == random.random(), len(st[1]), st[0], st[1][-1])",
        "r = random.Random(7); r.seed(7); print('reseed', r.random())",
        "print('err', _k(lambda: random.Random(1).randrange(0)), _k(lambda: random.Random(1).randint(5, 1)),"
        " _k(lambda: random.Random(1).choice([])), _k(lambda: random.Random(1).getrandbits(-1)),"
        " _k(lambda: random.Random(1).sample(range(3), 4)), _k(lambda: random.Random(1).sample({1, 2}, 1)),"
        " _k(lambda: random.Random(1).randrange(1, 9, 0)), _k(lambda: random.Random([1])),"
        " _k(lambda: random.Random(1).choices('ab', [1], k=1)), _k(lambda: random.Random(1).randrange(2.5)),"
        " _k(lambda: random.Random(1).shuffle((1, 2))), _k(lambda: random.Random(1).choices('ab', 3)))",
        "print('none', random.Random(3).shuffle([1, 2]), random.seed(5))",
    ]
    return "\n".join(lines) + "\n"


def random_many_program(n_seeds: int, calls: int) -> str:
    """MT19937 breadth: n_seeds consecutive int seeds (plus their negatives and a 2**k offset, so
    one-, two- and three-limb init_by_array keys all occur) x `calls` draws of each exact method,
    crossing several 624-word twists per seed."""
    lines = ["import random"]
    for i in range(n_seeds):
        for sd in (f"{i}", f"-{i * 7919 + 3}", f"2**64 + {i}"):
            lines.append(
                f"r = random.Random({sd}); print({sd!r}, sum(r.getrandbits(32) for _ in range({calls})),"
                f" [r.random() for _ in range(3)], [r.randrange(1000003) for _ in range(5)],"
                f" r.getrandbits(97), r.randint(-10**12, 10**12), r.sample(range(50), 5))")
    return "\n".join(lines) + "\n"


def r1_program() -> str:
    """609a review r1 SPOTs (reviews/609a_review_r1_fable.md): B1 slice sink of iterator objects and
    generators (and every non-sequence), B2 random parameter arithmetic incl. the stream position after
    an error, B3 static-method arity texts + calling an iterator type, B5 Random(x=...), S1 an
    iterator type named from INSIDE a stdlib call, S2 operator.length_hint arity, S3 setstate texts,
    S5 fromhex non-ASCII position, S6 type-object attributes, S7 Random repr, S8 large getrandbits."""
    return PRELUDE + r'''import random
import operator
from fractions import Fraction
def g():
    yield 1
class U:
    pass
for it in [map(str, [1]), iter([1]), enumerate('a'), reversed([1]), zip('a'), filter(None, [1]), iter('a'), iter(b'a'), g()]:
    print('B1', type(it).__name__, _k(lambda: it[0:1]), _k(lambda: it[::2]), _k(lambda: it[0]), _k(lambda: list(it)))
five, nothing, aset = 5, None, {1}
print('B1', _k(lambda: five[0:1]), _k(lambda: nothing[0:1]), _k(lambda: aset[0:1]), _k(lambda: U()[0:1]), _k(lambda: [1, 2, 3][1:]), _k(lambda: 'abc'[::-1]), _k(lambda: b'ab'[1:]), _k(lambda: range(5)[1:3]))
def at(f):
    random.seed(777)
    r = _k(f)
    return r + ' next=' + repr(random.random())
for f in [lambda: random.uniform('a', 'b'), lambda: random.uniform(1, 'b'), lambda: random.uniform(None, 1),
          lambda: random.triangular('a', 'b'), lambda: random.triangular(0, 1, 'm'), lambda: random.triangular(3.0, 3.0, 3),
          lambda: random.gauss('a', 1), lambda: random.normalvariate(0, 's'), lambda: random.expovariate('x'),
          lambda: random.expovariate(0), lambda: random.gammavariate('a', 1), lambda: random.betavariate('a', 1),
          lambda: random.paretovariate('a'), lambda: random.weibullvariate('a', 1), lambda: random.vonmisesvariate('a', 1),
          lambda: random.vonmisesvariate(0, 'k'), lambda: random.lognormvariate('a', 1), lambda: random.Random(5).binomialvariate('a', 0.5),
          lambda: random.Random(5).binomialvariate(5, 'p'), lambda: random.choices([1, 2], ['a', 'b']),
          lambda: random.choices([1, 2], cum_weights=['a', 'b']), lambda: random.uniform(Fraction(1), Fraction(3)),
          lambda: random.triangular(Fraction(1), Fraction(3)), lambda: random.gauss(Fraction(1), 2),
          lambda: random.expovariate(Fraction(3, 2)), lambda: random.choices('ab', [Fraction(1, 3), Fraction(2, 3)], k=3),
          lambda: random.uniform(True, 3), lambda: random.gammavariate(Fraction(5, 2), 1), lambda: random.triangular(),
          lambda: random.gauss(), lambda: random.Random(5).binomialvariate(1.0, 0.25), lambda: random.Random(5).binomialvariate(True, 0.9)]:
    print('B2', at(f))
print('B3', _k(lambda: bytes.maketrans(b'a')), _k(lambda: bytes.maketrans(b'a', b'b', b'c')), _k(lambda: bytes.maketrans(frm=b'a', to=b'b')), _k(lambda: bytearray.maketrans(b'a')), _k(lambda: b''.maketrans(b'a', b'b')[97:99]))
print('B3', _k(lambda: bytes.fromhex()), _k(lambda: bytes.fromhex('a', 'b')), _k(lambda: bytearray.fromhex('6162', 1)), _k(lambda: bytes.fromhex(string='61')), _k(lambda: b''.fromhex()))
print('B3', _k(lambda: type(iter([]))()), _k(lambda: type(reversed([]))()), _k(lambda: type(map(str, []))()), _k(lambda: list(type(zip())())))
print('B5', _k(lambda: random.Random(x=3).random()), _k(lambda: random.Random(3).random()), _k(lambda: random.Random(1, 2)), _k(lambda: random.Random(y=1)))
print('S1', _k(lambda: random.choice(iter([1]))), _k(lambda: random.choice(map(str, [1]))), _k(lambda: random.choice(reversed([1]))), _k(lambda: operator.length_hint(iter([1, 2]))))
print('S2', _k(lambda: operator.length_hint()), _k(lambda: operator.length_hint(1, 2, 3)), _k(lambda: operator.length_hint(map(str, [1]), 5)))
r = random.Random(1)
t = r.getstate()[1]
print('S3', _k(lambda: r.setstate((3, (-1,) * 625, None))), _k(lambda: r.setstate((3, (1.0,) * 625, None))), _k(lambda: r.setstate((3, t, None, 4))), _k(lambda: r.setstate((2, (1.5,) * 625, None))))
print('S5', _k(lambda: bytes.fromhex('zz \xe9')), _k(lambda: bytes.fromhex('\xe9')), _k(lambda: bytes.fromhex(' 6\xe9')))
print('S6', map.__module__, map.__qualname__, type(iter([])).__module__, type(iter([])).__qualname__, repr(type(iter([]))), isinstance(iter([]), type(iter([]))), isinstance(iter(()), type(iter([]))), type(type(iter([]))).__name__)
print('S7', repr(random.Random())[:22])
print('S8', random.Random(5).getrandbits(100000) % 1000003, random.Random(5).getrandbits(1 << 22) % 1000003)
'''


# seeds as SOURCE expressions (a > 128-bit literal is a separate PythScribe limit; `10**40`
# computes the same int)
SEEDS = ["0", "1", "2", "7", "42", "1234", "-1", "-1234", "2**32 - 1", "2**32", "2**32 + 1", "2**64 + 5",
         "10**40", "-(10**25)", "True", "False", "0.5", "3.0", "-2.75", "1e300", "'a'", "'hello'", "''",
         "'\xe9\u20ac'", "b'xy'", "b''", "bytearray(b'q')", "2**53 + 1", "99999989",
         "123456789012345678901234567890", "-0.0", "2**200 - 7"]
