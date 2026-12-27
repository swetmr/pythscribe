from pythscribe import wasm, Array, float64


@wasm
def fpick(xs: list[float], i: int) -> float:
    return xs[i]


@wasm
def ipick(xs: list[int], i: int) -> int:
    return xs[i]


@wasm
def bpick(xs: list[bool], i: int) -> bool:
    return xs[i]


@wasm
def fscale(xs: list[float], k: float) -> None:
    for i in range(len(xs)):
        xs[i] = xs[i] * k


@wasm
def apick(a: Array[float64], i: int) -> float:
    return a[i]


@wasm
def a2pick(a: Array[float64, 2], i: int) -> float:
    return a[i, 0]


@wasm
def ascale(a: Array[float64]) -> None:
    for i in range(len(a)):
        a[i] = a[i] * 1.5


@wasm
def a2sum(a: Array[float64, 2], k: int) -> float:
    s = 0.0
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s


@wasm
def la2sum(xs: list[float], a: Array[float64, 2]) -> float:
    s = xs[0]
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s


@wasm
def flasum(xs: list[float], a: Array[float64]) -> float:
    s = 0.0
    for i in range(len(xs)):
        s = s + xs[i]
    for i in range(len(a)):
        s = s + a[i]
    return s


@wasm
def flsum(xs: list[float], k: int) -> float:
    s = 0.0
    for i in range(len(xs)):
        s = s + xs[i]
    return s


@wasm
def flm2sum(xs: list[float], a: Array[float64, 2]) -> float:
    s = 0.0
    for i in range(len(xs)):
        s = s + xs[i]
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s
