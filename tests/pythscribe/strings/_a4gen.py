"""A.4 string differential harness -- the GENERATOR (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.1).

Two things are generated here, both deterministic for a seed:

* strings: code points from every plane (0-16), with the Unicode Table 3-6 UTF-8 boundary code points
  (U+007F/0080, U+07FF/0800, U+FFFF/10000, U+10FFFF) drawn at P_BOUNDARY >= 0.3 per code point, empty strings,
  NUL, ASCII-only strings (the fast arm), and long strings over CHUNK_BYTES (the largest per-operation scan block a
  lowering may use; A4-O pins its real block size and this constant must stay above it). Surrogates are never
  drawn: a lone surrogate is refused at the WASM boundary, so it is not an A.4 kernel input.
* op calls: one KERNEL per (operation arm, argument form) of requirements section 6.2's A.4 rows, with the
  argument forms of the binder's signatures (positional, keyword, `None` where CPython accepts it, negative and
  out-of-range bounds), plus the pinned SPOT witnesses of validation.md section G.

A kernel is a Python function whose first parameter is the receiver `s: str`; a ROW is a kernel plus one argument
tuple. The same kernel text is what CPython runs, what the JS twin compiles (`pyths compile --target js`), and what
the WASM legs try to admit (pip `@wasm` on wasmtime, `.ps` `@wasm` through the node glue).

Every row carries `family` (inspection / search / compare / build / convert / other), `lowering` (the op the arm
belongs to, the key of the reachability rule), `admitted` (False for the forms the binder or MU3 owns: they stay a
refusal, so the version-intersection runner skips them) and the all-ASCII / UTF-8-width facts V-A4-0 counts.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

SEED = 0xA40
ROWS_PER_KERNEL = 10
P_BOUNDARY = 0.35            # >= 0.3 per code point (plan 0.1)
BOUNDARY = (0x7F, 0x80, 0x7FF, 0x800, 0xFFFF, 0x10000, 0x10FFFF)
CHUNK_BYTES = 4096           # see the module doc; a long string is > CHUNK_BYTES of UTF-8
FAMILIES = ("inspection", "search", "compare", "build", "convert", "other")

# test-only generator mutants (V-A4-0's paired controls); never set outside the selftests
MUTANTS = ("ascii-only-generator", "shrunk-corpus")


def utf8_width(cp: int) -> int:
    return 1 if cp < 0x80 else 2 if cp < 0x800 else 3 if cp < 0x10000 else 4


def plane(cp: int) -> int:
    return cp >> 16


class Gen:
    """The seeded string generator. `ascii_only` is the `ascii-only-generator` mutant."""

    def __init__(self, seed: int, ascii_only: bool = False):
        self.rng = random.Random(seed)
        self.ascii_only = ascii_only

    def cp(self) -> int:
        r = self.rng
        if self.ascii_only:
            return r.randint(0x20, 0x7E)
        x = r.random()
        if x < P_BOUNDARY:
            return r.choice(BOUNDARY)
        if x < P_BOUNDARY + 0.04:
            return 0
        if x < P_BOUNDARY + 0.34:
            return r.randint(0x20, 0x7E)
        if x < P_BOUNDARY + 0.37:
            return r.randint(0x01, 0x1F)
        pl = r.randrange(17)
        if pl:
            return r.randint(pl << 16, (pl << 16) | 0xFFFD)
        if r.random() < 0.5:
            return r.randint(0x80, 0x7FF)
        return r.choice((r.randint(0x800, 0xD7FF), r.randint(0xE000, 0xFFFD)))

    def text(self, lo: int = 0, hi: int = 8) -> str:
        return "".join(chr(self.cp()) for _ in range(self.rng.randint(lo, hi)))

    def ascii(self, lo: int = 0, hi: int = 8) -> str:
        return "".join(chr(self.rng.randint(0x20, 0x7E)) for _ in range(self.rng.randint(lo, hi)))

    def long(self) -> str:
        out, nbytes = [], 0
        while nbytes <= CHUNK_BYTES + self.rng.randint(0, 64):
            c = self.cp()
            out.append(chr(c))
            nbytes += utf8_width(c)
        return "".join(out)

    def receiver(self, allow_long: bool = True) -> str:
        x = self.rng.random()
        if self.ascii_only:
            return self.ascii(0, 8)
        if x < 0.08:
            return ""
        if x < 0.11:
            return "\x00" * self.rng.randint(1, 3)
        if x < 0.40:
            return self.ascii(1, 8)
        if allow_long and x < 0.45:
            return self.long()
        return self.text(1, 8)

    def needle(self, s: str) -> str:
        """A search / separator argument: a substring of `s` (so searches hit), a fresh string, '' or one code
        point (a boundary code point or a common separator)."""
        r = self.rng
        x = r.random()
        if s and x < 0.45:
            i = r.randrange(len(s))
            return s[i:i + r.randint(1, 3)]
        if x < 0.55:
            return ""
        if x < 0.75:
            pool = (",", " ", "x", "é", "\U0001d538", "\x00", chr(0x800), chr(0x10ffff))
            return r.choice([p for p in pool if not self.ascii_only or p < "\x80"])
        return self.text(1, 3) if not self.ascii_only else self.ascii(1, 3)

    def index(self, s: str) -> int:
        n = len(s)
        return self.rng.randint(-n - 2, n + 2)

    def small_int(self, lo: int, hi: int) -> int:
        return self.rng.randint(lo, hi)


# ------------------------------------------------------------------------------------------------- kernels
@dataclass
class Kernel:
    kid: str
    family: str
    lowering: str
    params: tuple                 # ((name, annotation), ...); params[0] is the receiver `s: str`
    ret: str                      # the return annotation text
    body: tuple                   # body lines (no indentation)
    args: object                  # (Gen, receiver) -> tuple of the non-receiver argument values
    admitted: bool = True         # False: a binder refusal / an MU3 arm (named, never admitted by A.4)
    receivers: object = None      # optional (Gen) -> receiver override


def _k(kid, family, lowering, params, ret, body, args=lambda g, s: (), admitted=True, receivers=None):
    if isinstance(body, str):
        body = (body,)
    return Kernel(kid, family, lowering, tuple(params), ret, tuple(body), args, admitted, receivers)


S = ("s", "str")


def _one_cp(g: Gen, s: str) -> str:
    r = g.rng.random()
    if r < 0.8:
        return chr(g.cp())
    return "" if r < 0.9 else chr(g.cp()) + chr(g.cp())


def _floats(g: Gen) -> float:
    return g.rng.choice((0.0, -0.0, 0.1, 0.5, 1.5, 2.5, 0.125, 2.675, 1e16, 1e-5, 1e21, 123456.789, -3.25,
                         float("inf"), float("-inf"), float("nan"), 5e-324, 1.7976931348623157e308))


def kernels() -> list[Kernel]:
    ks = []
    a = ks.append
    # ---- inspection: len, truth, s[i], s[a:b:c], iteration, comprehension, isascii
    a(_k("len", "inspection", "len", [S], "int", "return len(s)"))
    a(_k("truth_bool", "inspection", "truth", [S], "bool", "return bool(s)"))
    a(_k("truth_not", "inspection", "truth", [S], "bool", "return not s"))
    a(_k("truth_if", "inspection", "truth", [S], "int", ("if s:", "    return 1", "return 0")))
    a(_k("truth_and", "inspection", "truth", [S], "str", "return s and 'y'"))
    a(_k("truth_or", "inspection", "truth", [S], "str", "return s or 'é'"))
    a(_k("getitem", "inspection", "getitem", [S, ("i", "int")], "str", "return s[i]", lambda g, s: (g.index(s),)))
    a(_k("slice2", "inspection", "slice", [S, ("i", "int"), ("j", "int")], "str", "return s[i:j]",
         lambda g, s: (g.index(s), g.index(s))))
    a(_k("slice3", "inspection", "slice", [S, ("i", "int"), ("j", "int"), ("k", "int")], "str", "return s[i:j:k]",
         lambda g, s: (g.index(s), g.index(s), g.small_int(-3, 3))))
    a(_k("slice_rev", "inspection", "slice", [S], "str", "return s[::-1]"))
    a(_k("slice_from", "inspection", "slice", [S, ("i", "int")], "str", "return s[i:]", lambda g, s: (g.index(s),)))
    a(_k("slice_to", "inspection", "slice", [S, ("j", "int")], "str", "return s[:j]", lambda g, s: (g.index(s),)))
    a(_k("iter_list", "inspection", "iter", [S], "list[str]", "return [c for c in s]"))
    a(_k("iter_loop", "inspection", "iter", [S], "str",
         ("out = ''", "for c in s:", "    out = c + out", "return out")))
    a(_k("iter_genexp", "inspection", "iter", [S, ("t", "str")], "int", "return sum(1 for c in s if c == t)",
         lambda g, s: (_one_cp(g, s),)))
    a(_k("isascii", "inspection", "isascii", [S], "bool", "return s.isascii()"))
    # ---- search: in / not in, find family with start/end, startswith/endswith with str or tuple
    a(_k("in", "search", "in", [S, ("t", "str")], "bool", "return t in s", lambda g, s: (g.needle(s),)))
    a(_k("not_in", "search", "in", [S, ("t", "str")], "bool", "return t not in s", lambda g, s: (g.needle(s),)))
    a(_k("in_tuple", "search", "in_display", [S], "bool", "return s in ('', 'n/a', 'é', '\\x00')"))
    a(_k("in_list", "search", "in_display", [S, ("t", "str")], "bool", "return s in [t, 'x', '']",
         lambda g, s: (g.needle(s),)))
    for m in ("find", "rfind", "index", "rindex", "count"):
        a(_k(f"{m}1", "search", m, [S, ("t", "str")], "int", f"return s.{m}(t)", lambda g, s: (g.needle(s),)))
        a(_k(f"{m}2", "search", m, [S, ("t", "str"), ("i", "int")], "int", f"return s.{m}(t, i)",
             lambda g, s: (g.needle(s), g.index(s))))
        a(_k(f"{m}3", "search", m, [S, ("t", "str"), ("i", "int"), ("j", "int")], "int", f"return s.{m}(t, i, j)",
             lambda g, s: (g.needle(s), g.index(s), g.index(s))))
        a(_k(f"{m}_none", "search", m, [S, ("t", "str"), ("j", "int")], "int", f"return s.{m}(t, None, j)",
             lambda g, s: (g.needle(s), g.index(s))))
    for m in ("startswith", "endswith"):
        a(_k(f"{m}1", "search", m, [S, ("t", "str")], "bool", f"return s.{m}(t)", lambda g, s: (g.needle(s),)))
        a(_k(f"{m}2", "search", m, [S, ("t", "str"), ("i", "int")], "bool", f"return s.{m}(t, i)",
             lambda g, s: (g.needle(s), g.index(s))))
        a(_k(f"{m}3", "search", m, [S, ("t", "str"), ("i", "int"), ("j", "int")], "bool", f"return s.{m}(t, i, j)",
             lambda g, s: (g.needle(s), g.index(s), g.index(s))))
        a(_k(f"{m}_tuple", "search", m, [S, ("t", "str"), ("u", "str")], "bool", f"return s.{m}((t, u))",
             lambda g, s: (g.needle(s), g.needle(s))))
        a(_k(f"{m}_tuple2", "search", m, [S, ("t", "str"), ("u", "str"), ("i", "int")], "bool",
             f"return s.{m}((t, u), i)", lambda g, s: (g.needle(s), g.needle(s), g.index(s))))

    # ---- compare: code-point order
    def other(g: Gen, s: str):
        r = g.rng.random()
        if r < 0.25:
            return (s,)
        if r < 0.5 and s:
            return (s[:g.rng.randrange(len(s))],)
        if r < 0.65:
            return (s + chr(g.cp()),)
        return (g.receiver(allow_long=False),)
    for name, op in (("eq", "=="), ("ne", "!="), ("lt", "<"), ("le", "<="), ("gt", ">"), ("ge", ">=")):
        a(_k(f"cmp_{name}", "compare", "compare", [S, ("t", "str")], "bool", f"return s {op} t", other))
    # ---- build: + += *, replace, removeprefix/suffix, join, split/rsplit with a str sep, partition, strip(chars),
    #      zfill, ljust/rjust/center
    a(_k("add", "build", "concat", [S, ("t", "str")], "str", "return s + t", lambda g, s: (g.receiver(False),)))
    a(_k("iadd", "build", "concat", [S, ("t", "str")], "str", ("x = s", "x += t", "x += 'é'", "return x"),
         lambda g, s: (g.receiver(False),)))
    a(_k("mul", "build", "repeat", [S, ("n", "int")], "str", "return s * n", lambda g, s: (g.small_int(-2, 4),)))
    a(_k("rmul", "build", "repeat", [S, ("n", "int")], "str", "return n * s", lambda g, s: (g.small_int(-2, 4),)))
    a(_k("replace2", "build", "replace", [S, ("o", "str"), ("n", "str")], "str", "return s.replace(o, n)",
         lambda g, s: (g.needle(s), g.needle(s))))
    a(_k("replace3", "build", "replace", [S, ("o", "str"), ("n", "str"), ("c", "int")], "str",
         "return s.replace(o, n, c)", lambda g, s: (g.needle(s), g.needle(s), g.small_int(-2, 3))))
    a(_k("removeprefix", "build", "removeprefix", [S, ("t", "str")], "str", "return s.removeprefix(t)",
         lambda g, s: (g.needle(s),)))
    a(_k("removesuffix", "build", "removesuffix", [S, ("t", "str")], "str", "return s.removesuffix(t)",
         lambda g, s: (g.needle(s),)))
    a(_k("join_list", "build", "join", [S, ("t", "str"), ("u", "str")], "str", "return s.join([t, u, t])",
         lambda g, s: (g.receiver(False), g.receiver(False))))
    a(_k("join_tuple", "build", "join", [S, ("t", "str")], "str", "return s.join((t, 'é', ''))",
         lambda g, s: (g.receiver(False),)))
    a(_k("join_gen", "build", "join", [S, ("t", "str")], "str", "return s.join(c for c in t)",
         lambda g, s: (g.receiver(False),)))
    a(_k("join_str", "build", "join", [S, ("t", "str")], "str", "return s.join(t)", lambda g, s: (g.receiver(False),)))
    a(_k("join_empty", "build", "join", [S], "str", "return s.join([])"))
    for m in ("split", "rsplit"):
        a(_k(f"{m}1", "build", m, [S, ("t", "str")], "list[str]", f"return s.{m}(t)", lambda g, s: (g.needle(s),)))
        a(_k(f"{m}2", "build", m, [S, ("t", "str"), ("k", "int")], "list[str]", f"return s.{m}(t, k)",
             lambda g, s: (g.needle(s), g.small_int(-1, 3))))
        a(_k(f"{m}_kw", "build", m, [S, ("t", "str")], "list[str]", f"return s.{m}(sep=t)", lambda g, s: (g.needle(s),)))
        a(_k(f"{m}_kw2", "build", m, [S, ("t", "str"), ("k", "int")], "list[str]", f"return s.{m}(t, maxsplit=k)",
             lambda g, s: (g.needle(s), g.small_int(-1, 3))))
        a(_k(f"{m}_kw3", "build", m, [S, ("t", "str"), ("k", "int")], "list[str]",
             f"return s.{m}(sep=t, maxsplit=k)", lambda g, s: (g.needle(s), g.small_int(-1, 3))))
    for m in ("partition", "rpartition"):
        a(_k(m, "build", m, [S, ("t", "str")], "tuple[str, str, str]", f"return s.{m}(t)", lambda g, s: (g.needle(s),)))
    for m in ("strip", "lstrip", "rstrip"):
        a(_k(f"{m}_chars", "build", m, [S, ("t", "str")], "str", f"return s.{m}(t)", lambda g, s: (g.needle(s),)))
    a(_k("zfill", "build", "zfill", [S, ("w", "int")], "str", "return s.zfill(w)",
         lambda g, s: (g.small_int(-1, len(s) + 4),),
         receivers=lambda g: g.rng.choice(("-42", "+7", "42", "", "-", g.receiver(False))
                                          + (() if g.ascii_only else ("é", "-é1")))))
    for m in ("ljust", "rjust", "center"):
        a(_k(f"{m}1", "build", m, [S, ("w", "int")], "str", f"return s.{m}(w)",
             lambda g, s: (g.small_int(-1, len(s) + 5),)))
        a(_k(f"{m}2", "build", m, [S, ("w", "int"), ("f", "str")], "str", f"return s.{m}(w, f)",
             lambda g, s: (g.small_int(-1, len(s) + 5), _one_cp(g, s))))
    # ---- convert out (str(x), f-strings, literal specs, format(), str.format with a literal template)
    a(_k("str_s", "convert", "str", [S], "str", "return str(s)"))
    a(_k("fstr_s", "convert", "fstring", [S], "str", "return f'<{s}>'"))
    a(_k("fstr_bang_s", "convert", "fstring", [S], "str", "return f'{s!s}'"))
    a(_k("fspec_right", "convert", "format_spec", [S], "str", "return f'{s:>6}'"))
    a(_k("fspec_center", "convert", "format_spec", [S], "str", "return f'{s:*^7}'"))
    a(_k("fspec_prec", "convert", "format_spec", [S], "str", "return f'{s:.2}'"))
    a(_k("format_s", "convert", "format", [S], "str", "return format(s, '<5')"))
    a(_k("strformat", "convert", "str_format", [S, ("n", "int")], "str", "return '{}-{}'.format(s, n)",
         lambda g, s: (g.small_int(-50, 50),)))
    a(_k("str_int", "convert", "str", [S, ("n", "int")], "str", "return s + str(n) + f'{n!r}' + f'{n:05d}'",
         lambda g, s: (g.rng.choice((0, -1, 7, 1234567, -9007199254740993, 2 ** 62)),)))
    a(_k("fspec_int", "convert", "format_spec", [S, ("n", "int")], "str", "return f'{n:,}|{n:x}|{n:>8}|' + format(n, 'b')",
         lambda g, s: (g.rng.choice((0, -1, 255, 1234567, -65536)),)))
    a(_k("str_bool", "convert", "str", [S, ("b", "bool")], "str", "return str(b) + f'{b!r}' + s",
         lambda g, s: (g.rng.random() < 0.5,)))
    a(_k("str_none", "convert", "str", [S], "str", "return str(None) + f'{None!r}' + s"))
    a(_k("str_float", "convert", "str", [S, ("x", "float")], "str", "return s + str(x) + '|' + repr(x)",
         lambda g, s: (_floats(g),)))
    a(_k("fspec_float", "convert", "format_spec", [S, ("x", "float")], "str",
         "return f'{x:.2f}|{x:e}|{x:g}|{x:.1%}|{x:,.0f}'", lambda g, s: (_floats(g),)))
    # ---- other: ord, isinstance, in-kernel list[str] / tuple[str, ...]
    a(_k("ord", "other", "ord", [S], "int", "return ord(s)", receivers=lambda g: _one_cp(g, "")))
    a(_k("isinstance_str", "other", "isinstance", [S], "bool", "return isinstance(s, str)"))
    a(_k("isinstance_tuple", "other", "isinstance", [S], "bool", "return isinstance(s, (int, float))"))
    a(_k("list_display", "other", "list", [S, ("t", "str")], "str", ("xs = [s, t]", "return xs[1] + xs[0]"),
         lambda g, s: (g.receiver(False),)))
    a(_k("list_len_in", "other", "list", [S, ("t", "str")], "int", ("xs = [s, t, s]", "return len(xs) + (t in xs)"),
         lambda g, s: (g.receiver(False),)))
    a(_k("list_comp", "other", "list", [S, ("t", "str")], "list[str]", "return [c for c in s if c in t]",
         lambda g, s: (g.needle(s),)))
    a(_k("split_index", "other", "list", [S, ("t", "str"), ("i", "int")], "str", "return s.split(t)[i]",
         lambda g, s: (g.needle(s), g.small_int(-3, 3))))
    a(_k("split_len", "other", "list", [S, ("t", "str")], "int", "return len(s.split(t))", lambda g, s: (g.needle(s),)))
    a(_k("split_in", "other", "list", [S, ("t", "str"), ("u", "str")], "bool", "return u in s.split(t)",
         lambda g, s: (g.needle(s), g.needle(s))))
    a(_k("split_join", "other", "list", [S, ("t", "str")], "str", "return t.join(s.split(t))",
         lambda g, s: (g.needle(s),)))
    a(_k("append_grow", "other", "list", [S, ("t", "str")], "str",
         ("parts = []", "for p in s.split(t):", "    parts.append(p + 'é')", "return '-'.join(parts)"),
         lambda g, s: (g.needle(s),)))
    # review r1 B1: the list's identity through a SECOND holder across growth (an alias local; the `for` loop's
    # iterated list, whose length CPython's iterator re-reads every step)
    a(_k("alias_grow_len", "other", "list", [S, ("t", "str")], "int",
         ("xs = s.split(t)", "ys = xs", "xs.append('z')", "xs.append('é')", "xs.append('w')", "xs.append('v')",
          "return len(ys)"), lambda g, s: (g.needle(s),)))
    a(_k("alias_grow_elem", "other", "list", [S, ("t", "str")], "str",
         ("xs = s.split(t)", "ys = xs", "xs.append('z')", "xs.append('é')", "xs.append('w')", "xs.append('v')",
          "return ys[-1] + ys[-4]"), lambda g, s: (g.needle(s),)))
    a(_k("alias_grow_back", "other", "list", [S, ("t", "str")], "str",
         ("xs = s.split(t)", "ys = xs", "ys.append('y')", "ys.append('é')", "ys.append('x')", "ys.append('w')",
          "return xs[-1] + xs[-3]"), lambda g, s: (g.needle(s),)))
    a(_k("for_grow", "other", "list", [S, ("t", "str")], "int",
         ("xs = s.split(t)", "n = 0", "for x in xs:", "    if n < 5:", "        xs.append(x)", "    n += 1",
          "return n"), lambda g, s: (g.needle(s),)))
    a(_k("for_grow_last", "other", "list", [S, ("t", "str")], "str",
         ("xs = s.split(t)", "n = 0", "for x in xs:", "    if n < 5:", "        xs.append(x + 'é')", "    n += 1",
          "return xs[-1]"), lambda g, s: (g.needle(s),)))
    # review r1 OQ-A (plan O-9): `is None` / `is not None` on a `str | None` local
    a(_k("is_none", "other", "truth", [S, ("t", "str")], "bool",
         ("x = None if s == t else s", "return x is None"), lambda g, s: (g.needle(s),)))
    a(_k("is_not_none", "other", "truth", [S, ("t", "str")], "bool",
         ("x = None if s == t else s", "return x is not None"), lambda g, s: (g.needle(s),)))
    a(_k("list_truth", "other", "list", [S, ("t", "str")], "int", ("xs = [c for c in s if c == t]", "return 1 if xs else 0"),
         lambda g, s: (_one_cp(g, s),)))
    a(_k("tuple_display", "other", "tuple", [S, ("t", "str")], "str", ("tp = (s, t)", "return tp[1] + tp[0]"),
         lambda g, s: (g.receiver(False),)))
    a(_k("tuple_unpack", "other", "tuple", [S, ("t", "str")], "str", ("x, _, y = s.partition(t)", "return y + x"),
         lambda g, s: (g.needle(s),)))
    a(_k("tuple_in", "other", "tuple", [S, ("t", "str")], "bool", "return s in (t, 'x')", lambda g, s: (g.needle(s),)))
    return ks


# ------------------------------------------------------------------------------------------------- SPOT witnesses
_NA = object()   # "validation.md states no value": distinct from a stated None, which IS checked (codex r1 S1)


@dataclass
class Spot:
    sid: str
    row: str                     # the validation.md row it pins
    family: str
    lowering: str
    params: tuple
    ret: str
    body: tuple
    args: tuple                  # every argument value (the receiver first)
    expect: object = _NA         # the value validation.md states (_NA: not stated); checked against CPython
    expect_exc: str | None = None
    admitted: bool = True
    helpers: tuple = ()          # extra top-level function definitions the body calls (V-A4-3's h/g)
    bounds: tuple | None = None  # (needle, start, end) of a find-family SPOT (the known-divergence predicate)


def _sp(sid, row, family, lowering, body, args, expect=_NA, expect_exc=None, ret="str", params=None,
        admitted=True, helpers=(), bounds=None):
    params = params or tuple(("s" if i == 0 else f"a{i}", _ann(v)) for i, v in enumerate(args))
    if isinstance(body, str):
        body = (body,)
    return Spot(sid, row, family, lowering, tuple(params), ret, tuple(body), tuple(args),
                expect, expect_exc, admitted, tuple(helpers), bounds)


def _ann(v) -> str:
    return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else "float" if isinstance(v, float) else "str"


def spots() -> list[Spot]:
    """The pinned witnesses of validation.md section G (and section S) that are plain string expressions or
    single-module kernels. `expect` is the value the spec states; the harness checks the live CPython value
    against it, so a spec typo is a harness failure, not a silently wrong pin."""
    out = []
    a = out.append
    # V-A4-6 SPOTs
    a(_sp("v6_astral_find", "V-A4-6", "search", "find", "return s.find('x')", ("\U0001d538x",), 1, ret="int"))
    a(_sp("v6_getitem_e", "V-A4-6", "inspection", "getitem", "return s[1]", ("éx",), "x"))
    a(_sp("v6_getitem_neg", "V-A4-6", "inspection", "getitem", "return s[-1]", ("aé",), "é"))
    a(_sp("v6_rev", "V-A4-6", "inspection", "slice", "return s[::-1]", ("añb",), "bña"))
    a(_sp("v6_split_ascii", "V-A4-6", "build", "split", "return s.split(',', 2)", ("a,b,,c",), ["a", "b", ",c"],
          ret="list[str]"))
    a(_sp("v6_split_e", "V-A4-6", "build", "split", "return s.split(',', 2)", ("é,b,,c",), ["é", "b", ",c"],
          ret="list[str]"))
    a(_sp("v6_center_fill", "V-A4-6", "build", "center", "return s.center(4, 'é')", ("x",), "éxéé"))
    a(_sp("v6_center_ab", "V-A4-6", "build", "center", "return s.center(5)", ("ab",), "  ab "))
    a(_sp("v6_center_eb", "V-A4-6", "build", "center", "return s.center(5)", ("éb",), "  éb "))
    a(_sp("v6_zfill", "V-A4-6", "build", "zfill", "return s.zfill(5)", ("-42",), "-0042"))
    a(_sp("v6_lt_e_f", "V-A4-6", "compare", "compare", "return s < 'f'", ("é",), False, ret="bool"))
    a(_sp("v6_lt_utf16", "V-A4-6", "compare", "compare", "return s < '\U0001d538'", ("￿",), True, ret="bool"))
    a(_sp("v6_join_digits", "V-A4-6", "build", "join", "return ''.join(c for c in s if c in '0123456789')",
          ("a1é2",), "12"))
    # the ASCII twins V-A4-6 names (GREEN under the non-ASCII mutants)
    a(_sp("v6_twin_getitem", "V-A4-6", "inspection", "getitem", "return s[1]", ("ax",), "x"))
    a(_sp("v6_twin_find_ax", "V-A4-6", "search", "find", "return s.find('x')", ("ax",), 1, ret="int"))
    a(_sp("v6_find_e", "V-A4-6", "search", "find", "return s.find('x')", ("éx",), 1, ret="int"))
    a(_sp("v6_twin_lt_ab", "V-A4-6", "compare", "compare", "return s < 'b'", ("a",), True, ret="bool"))
    # V-A4-7 (the shipped-kernel deviation-law witnesses)
    a(_sp("v7_m4_red", "V-A4-7", "search", "find", "return s.find('x')", ("éax",), 2, ret="int"))
    a(_sp("v7_m4_ascii_control", "V-A4-7", "search", "find", "return s.find('x')", ("abx",), 2, ret="int"))
    # V-A4-8 (the binder; both receivers); MU3 arms and binder refusals are admitted=False
    for tag, recv in (("a", "a,b,c"), ("e", "é,b,c")):
        a(_sp(f"v8_split_kw_{tag}", "V-A4-8", "build", "split", "return s.split(',', maxsplit=1)", (recv,),
              [recv[0], "b,c"], ret="list[str]"))
        a(_sp(f"v8_split_sep_kw_{tag}", "V-A4-8", "build", "split", "return s.split(sep=',')", (recv,),
              [recv[0], "b", "c"], ret="list[str]"))
        a(_sp(f"v8_rsplit_none_{tag}", "V-A4-8", "build", "rsplit", "return s.rsplit(None, 1)", (recv,),
              [recv], ret="list[str]", admitted=False))  # MU3 arm (no sep): refused until MU3
        a(_sp(f"v8_startswith_tuple_{tag}", "V-A4-8", "search", "startswith", "return s.startswith(('a', 'b'), 1)",
              (recv,), False, ret="bool"))
        a(_sp(f"v8_find_neg_{tag}", "V-A4-8", "search", "find", "return s.find('a', -3)", (recv,), -1, ret="int"))
        a(_sp(f"v8_replace_count_{tag}", "V-A4-8", "build", "replace", "return s.replace('a', 'b', 1)", (recv,),
              recv.replace("a", "b", 1)))
        a(_sp(f"v8_split_dict_{tag}", "V-A4-8", "build", "split", "return s.split({'sep': 'x'})", (recv,),
              expect_exc="TypeError", ret="list[str]", admitted=False))
        a(_sp(f"v8_strip_int_{tag}", "V-A4-8", "build", "strip", "return s.strip(1)", (recv,),
              expect_exc="TypeError", admitted=False))
        a(_sp(f"v8_find_noarg_{tag}", "V-A4-8", "search", "find", "return s.find()", (recv,),
              expect_exc="TypeError", ret="int", admitted=False))
        a(_sp(f"v8_split_dup_kw_{tag}", "V-A4-8", "build", "split", "return s.split(',', maxsplit=1, sep=',')", (recv,),
              expect_exc="TypeError", ret="list[str]", admitted=False))
    # section T obligations 3/4: the empty needle / prefix at and beyond len (start > len -> -1 / ValueError / 0 /
    # False in CPython), on both arms
    for tag, recv in (("a", "abc"), ("e", "éb\U0001d538")):
        n = len(recv)
        for st in (n, n + 1):
            a(_sp(f"t3_find_empty_{tag}{st}", "T-3", "search", "find", f"return s.find('', {st})", (recv,),
                  n if st == n else -1, ret="int", bounds=("", st, None)))
            a(_sp(f"t3_rfind_empty_{tag}{st}", "T-3", "search", "rfind", f"return s.rfind('', {st})", (recv,),
                  n if st == n else -1, ret="int", bounds=("", st, None)))
            a(_sp(f"t3_count_empty_{tag}{st}", "T-3", "search", "count", f"return s.count('', {st})", (recv,),
                  1 if st == n else 0, ret="int"))
            a(_sp(f"t3_index_empty_{tag}{st}", "T-3", "search", "index", f"return s.index('', {st})", (recv,),
                  n if st == n else _NA, expect_exc=None if st == n else "ValueError", ret="int",
                  bounds=("", st, None)))
            a(_sp(f"t3_rindex_empty_{tag}{st}", "T-3", "search", "rindex", f"return s.rindex('', {st})", (recv,),
                  n if st == n else _NA, expect_exc=None if st == n else "ValueError", ret="int",
                  bounds=("", st, None)))
            a(_sp(f"t4_startswith_empty_{tag}{st}", "T-4", "search", "startswith", f"return s.startswith('', {st})",
                  (recv,), st == n, ret="bool"))
            a(_sp(f"t4_endswith_empty_{tag}{st}", "T-4", "search", "endswith", f"return s.endswith('', {st})",
                  (recv,), st == n, ret="bool"))
        a(_sp(f"t3_find_empty_end_{tag}", "T-3", "search", "find", f"return s.find('', {n + 2}, {n + 5})", (recv,),
              -1, ret="int", bounds=("", n + 2, n + 5)))
    # V-A4-18 (raise types on both arms)
    a(_sp("v18_index_ab", "V-A4-18", "inspection", "getitem", "return s[9]", ("ab",), expect_exc="IndexError"))
    a(_sp("v18_index_eb", "V-A4-18", "inspection", "getitem", "return s[9]", ("éb",), expect_exc="IndexError"))
    a(_sp("v18_index_value", "V-A4-18", "search", "index", "return s.index('z')", ("éb",), expect_exc="ValueError",
          ret="int"))
    # V-A4-1 SPOT kernels (one call each here; the two-call / heap-poison shapes are A4-R's)
    a(_sp("v1_k_ab", "V-A4-1", "build", "replace", "return s.replace('b', 'x')[0]", ("ab",), "a"))
    a(_sp("v1_k_eb", "V-A4-1", "build", "replace", "return s.replace('b', 'x')[0]", ("éb",), "é"))
    a(_sp("v1_len_replace", "V-A4-1", "build", "replace", "return len((s + 't').replace('t', 'é'))", ("ab",), 3,
          ret="int"))
    a(_sp("v1_loose_getitem", "V-A4-1", "inspection", "getitem", "return s[1]", ("éx",), "x"))
    a(_sp("v1_propagated", "V-A4-1", "build", "replace", "return s.replace('a', 'é')[0]", ("a",), "é"))
    a(_sp("v1_lying_cplen", "V-A4-1", "inspection", "len", "return len(s)", ("é",), 1, ret="int"))
    # V-A4-2 (R-A4-7 narrowing; validation.md's `g`, renamed: `g` is an intrinsic SVG tag, reserved in .ps)
    g_def = ("def maybe_e(s: str) -> str | None:", "    return None if s == '' else s + 'é'")
    a(_sp("v2_k_or", "V-A4-2", "inspection", "truth", "return (maybe_e(s) or 'x')[0]", ("",), "x", helpers=(g_def,)))
    a(_sp("v2_k2_len_none", "V-A4-2", "inspection", "len", "return len(maybe_e(s))", ("",), expect_exc="TypeError",
          ret="int", helpers=(g_def,)))
    a(_sp("v2_k_or_nonempty", "V-A4-2", "inspection", "truth", "return (maybe_e(s) or 'x')[0]", ("b",), "b", helpers=(g_def,)))
    # V-A4-3 (internal calls pass a view; literals)
    h_def = ("def tail1(s: str) -> str:", "    return s[1:]")   # validation.md's `h`
    a(_sp("v3_k_h", "V-A4-3", "inspection", "slice", "return tail1(s.replace('a', 'é'))", ("aab",), "éb", helpers=(h_def,)))
    a(_sp("v3_lit_a", "V-A4-3", "build", "concat", "return s + 'é'", ("a",), "aé"))
    a(_sp("v3_lit_b", "V-A4-3", "build", "concat", "return s + 'é'", ("b",), "bé"))
    a(_sp("v3_lambda_twice", "V-A4-3", "build", "concat", ("f = lambda t: t + 'é'", "return f(s) + f(s)"), ("x",),
          "xéxé"))
    # V-A4-4 (identity on the codec: U+FEFF kept, NUL and astral round trip)
    for i, v in enumerate(("é\U0001d538\x00", "﻿x", "﻿﻿x", "x﻿", "﻿")):
        a(_sp(f"v4_identity_{i}", "V-A4-4", "inspection", "identity", "return s", (v,), v))
    # V-A4-14 (the routing SPOT's body)
    a(_sp("v14_len", "V-A4-14", "inspection", "len", "return len(s)", ("ab",), 2, ret="int"))
    # V-A4-22 (in-kernel lists / tuples)
    a(_sp("v22_split_last", "V-A4-22", "other", "list", ("xs = s.split(',')", "return xs[-1]"), ("a,é",), "é"))
    a(_sp("v22_append_1000", "V-A4-22", "other", "list",
          ("parts = []", "for p in s.split(','):", "    parts.append(p.replace('é', 'e'))", "return '-'.join(parts)"),
          (",".join(["é"] * 1000),), "-".join(["e"] * 1000)))
    a(_sp("v22_partition", "V-A4-22", "other", "tuple", ("a, _, b = s.partition(':')", "return b + a"),
          ("k:é",), "ék"))
    a(_sp("v22_in_tuple", "V-A4-22", "other", "tuple", "return s in ('', 'n/a')", ("n/a",), True, ret="bool"))
    a(_sp("v22_m_a4", "V-A4-22", "other", "list", ("xs = [s + 'a', s.replace('x', 'y')]", "return xs[1][0]"),
          ("éx",), "é"))
    a(_sp("v22_n_a4", "V-A4-22", "other", "list",
          ("out = s", "for c in [s.replace('x', 'y')]:", "    out = c[0]", "return out"), ("éx",), "é"))
    # V-A4-10 SPOTs (formatting, A4-F's rows; compared live now)
    a(_sp("v10_tie", "V-A4-10", "convert", "format_spec", "return f'{x:.2f}'", (0.125,), "0.12",
          params=(("x", "float"),)))
    a(_sp("v10_2675", "V-A4-10", "convert", "format_spec", "return f'{x:.2f}'", (2.675,), "2.67",
          params=(("x", "float"),)))
    a(_sp("v10_str01", "V-A4-10", "convert", "str", "return str(x)", (0.1,), "0.1", params=(("x", "float"),)))
    a(_sp("v10_repr1e16", "V-A4-10", "convert", "str", "return repr(x)", (1e16,), "1e+16", params=(("x", "float"),)))
    a(_sp("v10_repr1e5", "V-A4-10", "convert", "str", "return repr(x)", (1e-5,), "1e-05", params=(("x", "float"),)))
    a(_sp("v10_group", "V-A4-10", "convert", "format_spec", "return f'{x:,.2f}'", (1234567.891,), "1,234,567.89",
          params=(("x", "float"),)))
    a(_sp("v10_pct", "V-A4-10", "convert", "format_spec", "return f'{x:.0%}'", (0.5,), "50%", params=(("x", "float"),)))
    a(_sp("v10_width_e", "V-A4-10", "convert", "format_spec", "return f'{s:>3}'", ("é",), "  é"))
    a(_sp("v10_negzero", "V-A4-10", "convert", "fstring", "return f'{x}'", (-0.0,), "-0.0", params=(("x", "float"),)))
    # section S: the structural flagship twin and mask_s over the pinned corpus's str rows (nan / NA are A4-E's)
    clean = ("try:",
             "    digits = ''.join(c for c in s.strip(' \\t') if c in '0123456789')",
             "    if len(digits) == 10:",
             "        return f'+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}'",
             "    return None",
             "except (ValueError, AttributeError):",
             "    return None")
    mask = ("if isinstance(s, str) and len(s) > 2:", "    return s[:2] + '*' * (len(s) - 2)", "return None")
    corpus = ("(555) 123-4567", " 555.987.6543 ", "bad", "５５５１２３４５６７", "٥٥٥١٢٣٤٥٦٧",
              "\xa0(555)　123-4567\xa0", "555-123-456é7", "")
    # validation.md section S: None for "bad", the full-width and the Arabic-Indic digits and ""; the twin keeps only
    # ASCII digits, so "555-123-456é7" (é dropped) is a phone string (a transcription None here was skipped until
    # codex r1 S1 made a stated None checked)
    cexp = ("+1-555-123-4567", "+1-555-987-6543", None, None, None, "+1-555-123-4567", "+1-555-123-4567", None)
    for i, (v, e) in enumerate(zip(corpus, cexp)):
        a(_sp(f"sS_clean_{i}", "V-A4-21", "other", "flagship", clean, (v,), e, ret="str | None"))
        a(_sp(f"sS_mask_{i}", "V-A4-21", "other", "flagship", mask, (v,),
              (v[:2] + "*" * (len(v) - 2)) if len(v) > 2 else None, ret="str | None"))
    return out


# ------------------------------------------------------------------------------------------------- rows
@dataclass
class Row:
    rid: str
    kid: str                    # the kernel id (a SPOT is its own kernel)
    family: str
    lowering: str
    args: tuple
    admitted: bool
    spot: Spot | None = None
    strs: tuple = field(default_factory=tuple)   # every str argument (the receiver first)

    @property
    def ascii(self) -> bool:
        return all(c < "\x80" for t in self.strs for c in t)

    def widths(self) -> set:
        return {utf8_width(ord(c)) for t in self.strs for c in t}

    def planes(self) -> set:
        return {plane(ord(c)) for t in self.strs for c in t}


@dataclass
class Corpus:
    kernels: dict               # kid -> Kernel | Spot
    rows: list


def build(seed: int = SEED, n: int = ROWS_PER_KERNEL, mutant: str | None = None) -> Corpus:
    """Every kernel x n generated rows, then every SPOT. Deterministic for (seed, n)."""
    if mutant is not None and mutant not in MUTANTS:
        raise ValueError(f"unknown generator mutant {mutant!r}")
    g = Gen(seed, ascii_only=(mutant == "ascii-only-generator"))
    kmap, rows = {}, []
    ks = kernels()
    if mutant == "shrunk-corpus":   # drop one op family (V-A4-0's pinned per-family row count must go RED)
        ks = [k for k in ks if k.family != "compare"]
    for k in ks:
        kmap[k.kid] = k
        for i in range(n):
            s = k.receivers(g) if k.receivers else g.receiver()
            args = (s, *k.args(g, s))
            rows.append(Row(f"{k.kid}#{i}", k.kid, k.family, k.lowering, args, k.admitted,
                            strs=tuple(x for x in args if isinstance(x, str))))
    for sp in spots():
        if mutant == "shrunk-corpus" and sp.family == "compare":
            continue
        if mutant == "ascii-only-generator" and not all(c < "\x80" for x in sp.args if isinstance(x, str) for c in x):
            continue   # the mutant generator sees ASCII only, its pinned witnesses included
        kmap[sp.sid] = sp
        rows.append(Row(sp.sid, sp.sid, sp.family, sp.lowering, sp.args, sp.admitted, spot=sp,
                        strs=tuple(x for x in sp.args if isinstance(x, str))))
    return Corpus(kmap, rows)


def family_counts(c: Corpus) -> dict:
    out = {f: 0 for f in FAMILIES}
    for r in c.rows:
        out[r.family] = out.get(r.family, 0) + 1
    return out


def branch_problems(c: Corpus) -> list[str]:
    """V-A4-0's generator assertion: both arms are exercised. RED when the ASCII or the non-ASCII row count is 0,
    when any of the four UTF-8 widths is absent from the non-ASCII rows, or when a plane / a Table 3-6 boundary
    code point / NUL / the empty string / a long string is absent from the corpus."""
    probs = []
    asc = [r for r in c.rows if r.ascii]
    non = [r for r in c.rows if not r.ascii]
    if not asc:
        probs.append("branch-count: 0 all-ASCII rows (the fast arm is never exercised)")
    if not non:
        probs.append("branch-count: 0 non-ASCII rows (the code-point walk is never exercised)")
    widths = set().union(*(r.widths() for r in non)) if non else set()
    for w in (1, 2, 3, 4):
        if w not in widths:
            probs.append(f"branch-count: UTF-8 width {w} is absent from the non-ASCII rows")
    cps = {ord(ch) for r in c.rows for t in r.strs for ch in t}
    planes = {cp >> 16 for cp in cps}
    for p in range(17):
        if p not in planes:
            probs.append(f"coverage: plane {p} is absent")
    for b in BOUNDARY:
        if b not in cps:
            probs.append(f"coverage: boundary code point U+{b:04X} is absent")
    if 0 not in cps:
        probs.append("coverage: NUL is absent")
    if not any(t == "" for r in c.rows for t in r.strs):
        probs.append("coverage: the empty string is absent")
    if not any(len(t.encode("utf-8")) > CHUNK_BYTES for r in c.rows for t in r.strs):
        probs.append(f"coverage: no string longer than CHUNK_BYTES={CHUNK_BYTES}")
    return probs


def boundary_share(c: Corpus) -> float:
    """The measured share of boundary code points among the non-ASCII-mode draws (a sanity read of P_BOUNDARY)."""
    cps = [ord(ch) for r in c.rows if r.spot is None for t in r.strs for ch in t]
    return sum(1 for cp in cps if cp in BOUNDARY) / max(1, len(cps))
