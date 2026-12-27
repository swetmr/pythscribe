# #493a M0 pre-scan witnesses (review B1, traces/codex_runs/m0_opus_review.md). Each
# non-`g` function fell back to JS under BASE (its locals pre-scan declared a local with
# a type the emitted code did not match -> invalid WASM -> #364 fallback); A1's pre-scan
# answer (A1.2 / A1.3 / A1.7) admits it, and `bs` / `bl` then return a wrong value
# (bs(True, True) -> true, CPython 2; bl(2, 1) -> 1, CPython True). At M0 the pre-scan
# stays BASE, so the admitted set is BASE's. Each `# ---` section is its OWN module (a
# free name must not resolve to another witness's param, A1.3); BASE admits nothing
# except `g` (the crossparam section).
def boolsum(a: bool, b: bool) -> int:
    s = a + b
    return s

# ---
def absloc(a: int) -> int:
    m = abs(a)
    return m

# ---
def forloc(n: int) -> float:
    ys = [1.5, 2.5]
    t = 0.0
    for y in ys:
        t = t + y
    return t

# ---
def g(xs: list[float]) -> float:
    return xs[0]

def crossparam(n: int) -> int:
    xs = [3, 4]
    t = 0
    for x in xs:
        t = t + x
    return t

# ---
def bs(a: bool, b: bool) -> bool:
    s = a + b
    return s

# ---
def bl(a: int, b: int) -> int:
    t = (a < b) if (a < a) else (b < a)
    return t
