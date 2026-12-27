"""A kernel whose module rebinds a name the engine lowers (`abs`): the engine must refuse it (CPython honours the
module binding at call time), and the remote worker must fall back to the transported function."""
from __future__ import annotations


def abs(v):  # noqa: A001 -- the shadow under test
    return -1.0


def shabs(x: float) -> float:
    return abs(x) + 1.0
