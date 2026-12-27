"""Where node kinds come from: an audit of the harness's own source and of the records it writes.

`schema_kinds(write, read)` answers "is every node kind constructed by `d1_schema.make` and validated from
`d1_schema.GRAMMAR`":
- `literals`: dictionary literals that carry a kind (`{"k": "<kind>", ...}`) in the modules that write records
  (the writer, the Arrow reader, the runner, the pin policy, the comparator, the inventory's sample generator) and
  in `d1_schema` outside `make` itself (found in the AST);
- `validator_classes`: `Spec` subclasses of `d1_schema` that name one kind (a per-kind validator, what the Arrow
  array had before it became a row of the grammar);
- `written` / `written_made`: the kinds in the records `write()` yields while `make` is instrumented, and how many
  of them `make` built;
- `exercised`: the rows of `GRAMMAR` that occur in those records or in the already-written ones `read` holds.
`from_schema` is the number of rows when there is no literal and no per-kind class, else 0.
"""
from __future__ import annotations

import ast
import inspect

import d1_canon
import d1_cdata
import d1_compare
import d1_inventory
import d1_policy
import d1_runner
import d1_schema as S

WRITING_MODULES = (d1_canon, d1_cdata, d1_inventory, d1_runner, d1_compare, d1_policy)


def _is_node_literal(n) -> bool:
    return isinstance(n, ast.Dict) and any(
        isinstance(k, ast.Constant) and k.value == "k" and isinstance(v, (ast.Constant, ast.JoinedStr))
        and not isinstance(getattr(v, "value", ""), int) for k, v in zip(n.keys, n.values))


def node_literals() -> list[str]:
    """`module:line` of every dictionary literal with a kind outside `d1_schema.make` (and the NaN constant the
    class table compares with)."""
    out = []
    for mod in WRITING_MODULES:
        out += [f"{mod.__name__}:{n.lineno}" for n in ast.walk(ast.parse(inspect.getsource(mod))) if _is_node_literal(n)]
    tree = ast.parse(inspect.getsource(S))
    allowed: set = set()
    for fn in ast.walk(tree):
        if (isinstance(fn, ast.FunctionDef) and fn.name == "make") or (
                isinstance(fn, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_NAN" for t in fn.targets)):
            allowed |= {id(n) for n in ast.walk(fn)}
    out += [f"d1_schema:{n.lineno}" for n in ast.walk(tree) if _is_node_literal(n) and id(n) not in allowed]
    return out


def per_kind_validators() -> list[str]:
    return sorted(c.__name__ for c in vars(S).values() if isinstance(c, type) and issubclass(c, S.Spec)
                  and any(repr(k) in inspect.getsource(c) for k in S.GRAMMAR if k != "unobservable"))


def kinds_of(o, into: set) -> None:
    if type(o) is dict:
        if "k" in o:
            into.add(o["k"])
        for v in o.values():
            kinds_of(v, into)
    elif type(o) is list:
        for v in o:
            kinds_of(v, into)


def schema_kinds(write, read=()) -> dict:
    literals, classes = node_literals(), per_kind_validators()
    made: set = set()
    real = S.make

    def make(kind, **fields):
        made.add(kind)
        return real(kind, **fields)
    written: set = set()
    names = [(m, n) for m in WRITING_MODULES + (S,) for n in ("mk", "make") if getattr(m, n, None) is real]
    try:
        for m, n in names:
            setattr(m, n, make)
        d1_canon._CACHE.clear()
        for node in write():
            kinds_of(node, written)
    finally:
        for m, n in names:
            setattr(m, n, real)
        d1_canon._CACHE.clear()
        d1_canon.take_unobservable()
    exercised = set(written)
    for o in read:
        kinds_of(o, exercised)
    rows = set(S.GRAMMAR)
    return {"rows": len(rows), "from_schema": len(rows) if not literals and not classes else 0,
            "literals": literals, "validator_classes": classes, "written": len(written),
            "written_made": len(written & made & rows), "not_made": sorted(written - made),
            "exercised": len(exercised & rows), "unexercised": sorted(rows - exercised),
            # one row per kind: was it written here, did `make` build it, does it occur in a record
            "per_row": {k: [k in written, k in made, k in exercised] for k in sorted(rows)}}
