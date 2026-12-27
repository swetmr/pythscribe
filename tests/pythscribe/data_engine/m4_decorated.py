"""Spine M4 R-A1-6 fixture: a literal `@wasm` ROW kernel (the decorator role). Called per row from `df.apply(k,
axis=1)` without the engine it runs its body (its row parameter is unannotated: no scalar artifact), and the
granularity warning tells the user to batch it; under `engine=wasm` the engine runs it in one crossing."""
from pythscribe import wasm


@wasm
def rowk(row) -> int:
    return row["a"] * 2
