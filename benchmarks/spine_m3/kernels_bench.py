"""Spine M3 benchmark kernels: the same K1 UDF three ways (engine batch, CPython `s.map`, the per-element `@wasm`
scalar path). `@wasm` here is the decorator role (one boundary crossing per element when pandas maps it)."""
import math

from pythscribe import wasm


def clean(x: float) -> float:
    if x != x:
        return -1.0
    y = x * 1.5 - 2.0
    if y < 0.0:
        return -y
    return y


@wasm
def clean_scalar(x: float) -> float:
    if x != x:
        return -1.0
    y = x * 1.5 - 2.0
    if y < 0.0:
        return -y
    return y


def kind(x: float | None) -> int:
    return 2 if x is None else (1 if math.isnan(x) else 0)
