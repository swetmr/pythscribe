"""#493a A-M3b (plan 4.1b; requirements §2 "Loud rows") — THE loud-predicate family, Python copy.

`loud_pred(kind, op, args, outcome)` holds exactly when the decided contract lets the lowering
differ from CPython LOUDLY at that evaluation. It is a fixed, closed set of predicates over the
operator token (the A3 table's: `add`, `truediv`, `pow`, `floordiv`, `mod`, `subscript`, …), the
INPUT values and CPython's REAL outcome there. The Rust copy is
`crates/pyths_codegen_wasm/src/numrepr_table.rs::loud_pred`; both are bound to the committed
witness fixture `loud_pred_witnesses.json` (>= 1 positive and >= 1 negative row per kind; NC34).
The Lean `#guard`s (L8) read the same fixture at A-M5.

An `outcome` is `("ok", value)` or `("err", exception class name)`. The kinds are pairwise
disjoint (`loud_pred_disjoint`), each with exactly one channel (`CHANNEL`).
"""
from __future__ import annotations

KINDS = ("oI64", "oDiv2p53", "oIntNegPow", "complexResult", "tNewC")
CHANNEL = {"oI64": "O", "oDiv2p53": "O", "oIntNegPow": "O", "complexResult": "R", "tNewC": "trap"}
_I64_MIN, _I64_END = -(2**63), 2**63
_TWO53 = 2**53


def _int(v):
    """A Python int / bool as an int (bool is CPython's 0/1 int); anything else: None."""
    return int(v) if type(v) in (int, bool) else None


def loud_pred(kind: str, op: str, args: list, outcome: tuple) -> bool:
    if kind not in KINDS:
        raise ValueError(f"not a LoudKind: {kind!r}")
    ints = [_int(a) for a in args]
    all_int = bool(ints) and all(i is not None for i in ints)
    if kind == "oI64":
        return outcome[0] == "ok" and type(outcome[1]) is int and not (_I64_MIN <= outcome[1] < _I64_END)
    if kind == "oDiv2p53":
        return (op == "truediv" and all_int and len(ints) == 2 and ints[1] != 0
                and (abs(ints[0]) > _TWO53 or abs(ints[1]) > _TWO53))
    if kind == "oIntNegPow":
        return op == "pow" and all_int and len(ints) == 2 and ints[1] < 0 and ints[0] != 0
    if kind == "complexResult":
        return outcome[0] == "ok" and type(outcome[1]) is complex
    # tNewC: int `//` / `%` by zero, or a list subscript out of range
    if op in ("floordiv", "mod"):
        return all_int and len(ints) == 2 and ints[1] == 0
    if op in ("subscript", "subscript_store"):
        return outcome == ("err", "IndexError")
    return False


def holding_kinds(op: str, args: list, outcome: tuple) -> list[str]:
    return [k for k in KINDS if loud_pred(k, op, args, outcome)]
