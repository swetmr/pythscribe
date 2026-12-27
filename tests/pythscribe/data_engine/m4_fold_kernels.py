"""Kernels of the spine M4 review fold (r1 S1 / S2 / N-2), in their own module: the module-level constant `n` sits
beside the local alias `n = row["a"]` (S2's silent-wrong-value scenario: an unbound alias would read it)."""

n = 10


def alias_in_tuple(row) -> int:
    # (A.4 A4-E: a tuple display is a WALKED form now -- the alias is rewritten there -- so the unprojected form of
    # this SPOT is a dict display; the name is kept for the gate registry's control rows)
    n = row["a"]
    return {n: 1}[n]


def alias_walked(row) -> int:
    n = row["a"]
    return n if n > 0 else -n


def bitlen(x) -> int:
    return x.bit_length()


def times2(r):
    return r["a"] * 2


def times_k(r, k):
    return r["a"] * k


# two lambdas on ONE line (R-A1-9: located by co_positions columns, never guessed) and a closure lambda
row_l, elem_l = (lambda r: r["a"] * 2), (lambda x: x + 1)


def closure_lambda(k):
    return lambda r: r["a"] + k
