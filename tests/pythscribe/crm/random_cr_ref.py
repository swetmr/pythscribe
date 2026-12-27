"""#534 C6 review r1 S1: THE reference of the `random` SPOTs -- CPython's own `random.py` (the oracle
interpreter's, e.g. CPython 3.14.7) on a CORRECTLY ROUNDED libm.

    <oracle python> random_cr_ref.py <dir holding the mpmath package> <program.py>

CPython's `random.py` reaches libm through `math.log/log2/exp/sin/cos/acos` (its module globals `_log`, ...)
and through the float `**` (C `pow`). This script loads the oracle's `random.py` SOURCE, rewrites every `**`
to a call of the correctly rounded power (CPython float_pow's special values untouched, `int ** int` exact),
rebinds the six libm globals to the correctly rounded routines (`cr_ref`, mpmath), installs the module as
`random` and runs `program.py`. The result is what CPython prints on a platform whose libm is correctly
rounded; where the oracle's own libm is not (here: the UCRT's sin / cos / acos / pow on some inputs), plain
CPython differs from it -- the per-platform divergence list (requirements U8), not a pythscribe divergence.
`math.lgamma` (binomialvariate) stays the oracle's own (its outcomes are integers).
"""
from __future__ import annotations

import ast
import math
import os
import struct
import sys
import types
from pathlib import Path

os.environ.setdefault("MPMATH_NOGMPY", "1")
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cr_ref  # noqa: E402
import random as _cpython_random  # noqa: E402


def _f2b(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def _cr1(name: str, x: float) -> float:
    return cr_ref.bits_to_float(cr_ref.cr(name, [_f2b(x)]))


def _libm(name: str):
    plain = getattr(math, name)

    def one(x):
        x = float(x)
        if name in ("log", "log2") and not x > 0.0:
            return plain(x)  # CPython's ValueError arm
        r = _cr1(name, x)
        if name == "exp" and math.isinf(r) and math.isfinite(x):
            return plain(x)  # CPython's OverflowError arm
        return r

    def f(x, *base):
        if base:  # math.log(x, base) = loghelper(x) / loghelper(base)
            return one(x) / one(base[0])
        return one(x)

    return f


def _crpow(a, b):
    if isinstance(a, int) and isinstance(b, int):
        return a ** b
    x, y = float(a), float(b)
    if x > 0 and x != 1 and math.isfinite(x) and y != 0 and math.isfinite(y):
        r = cr_ref.bits_to_float(cr_ref.cr_pow(_f2b(x), _f2b(y)))
        if math.isinf(r):
            raise OverflowError(34, "Numerical result out of range")
        return r
    return x ** y  # every other case is a special value: exact


class _PowToCall(ast.NodeTransformer):
    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Pow):
            return ast.copy_location(ast.Call(ast.Name("_crpow", ast.Load()), [node.left, node.right], []), node)
        return node


src = Path(_cpython_random.__file__).read_text(encoding="utf-8")
tree = ast.fix_missing_locations(_PowToCall().visit(ast.parse(src)))
mod = types.ModuleType("random")
mod.__file__ = _cpython_random.__file__
mod.__dict__["_crpow"] = _crpow
exec(compile(tree, _cpython_random.__file__, "exec"), mod.__dict__)
for _name in ("log", "log2", "exp", "sin", "cos", "acos"):
    assert ("_" + _name) in mod.__dict__, _name
    mod.__dict__["_" + _name] = _libm(_name)
sys.modules["random"] = mod

prog = sys.argv[2]
exec(compile(Path(prog).read_text(encoding="utf-8"), prog, "exec"), {"__name__": "__main__"})
