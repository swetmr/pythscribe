"""Kernels of the remote-worker transport tests (`test_remote_transport.py`, `flink_job.py`): decorated defs, bodies
that read module globals or close over a value, multi-argument bodies, and the refusal shapes."""
from __future__ import annotations

OFFSET = 7
CALLS: list = []


def _tag(f):
    """An entry-like decorator: records the function and returns it unchanged."""
    _tag.seen.append(f.__name__)
    return f


_tag.seen = []


@_tag
def deco_poly(x: float) -> float:
    return x * x - 0.5 * x


@_tag
def deco_twice(x: int) -> int:
    return x * 2 + 1


@_tag
def deco_self(x: int) -> int:
    if x > 100:
        return x
    return deco_self(x + 50)


def gdep(x: int) -> int:
    return x + OFFSET


def gget(x: int) -> int:
    return x + globals().get("OFFSET", 0)


def counted(x: float) -> float:
    CALLS.append(x)
    return x + 1.0


def make_adder(k: int):
    def adder(x: int) -> int:
        return x + k

    return adder


def add_xy(x: float, y: float = 0.0) -> float:
    return x + y


def wsum3(x: float, y: float, z: float) -> float:
    return x * 0.5 + y * 0.25 - z


def mix_iy(x: int, y: float) -> float:
    return x * y


def need2(x: int, y: int) -> int:
    return x - y


def cmp2(x: float, y: float) -> bool:
    return x < y


def heavy_div(x: int, y: int) -> int:
    return x // y


def plus127(x: int) -> int:
    return x + 127
