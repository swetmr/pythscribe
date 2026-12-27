#!/usr/bin/env python3
"""wasm_net: the PIP arm (#493a M0, plan 1.3) — the shipped `pythscribe` data-engine path:
wasmtime via `ServerKernel`, reached THROUGH the decorator's `run_server` (so the pip
marshaller `_scalar_in` / `_pack_list`, the read-back and the status settle are all on the
path, exactly as a user's `@wasm` kernel runs).

    python pip_arm.py <module.ps> <spec.json> <work-dir>      -> JSON {name: [outcome...]}

The module is re-written as a `.py` twin in <work-dir> with `@wasm` on every spec function
(the decorator reads the source statically, so the twin must be a real file). The first call
compiles the kernel on the shipped compile-on-first-call path (`PYTHSCRIBE_PYTHS` = the net's
`pyths`; `PYTHSCRIBE_CACHE` = a fresh dir per run, so no artifact of another compiler build is
ever reused). A function whose binding does not reach `mode == "server"` (not WASM-eligible,
or a helper the per-function kernel source cannot see) is reported `not-exported` — the pip
twin of the direct arm's refusal — with the binding's reason and the fallback's EXECUTED outcome
(`executed`, the same row shape as a server row).

Outcomes use the CPython arm's type-exact `norm` (encoding_fixture.json) so the pip value is
compared with the same rule as every other arm; WASM_NET_LEGACY_NORM reaches it through
`cpython_arm`.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cpython_arm import bits, decode_value, elem_type, norm  # noqa: E402


def twin_source(source: str, names: set[str]) -> str:
    """The pip twin of a kernel module. `from __future__` imports are hoisted to the top (a
    notebook cell's own `from __future__ import annotations` would otherwise follow the header
    and fail to import), and `annotations` is always on so an `Array[...]` annotation is never
    evaluated at def time (the decorator reads the AST). A kernel's own `@wasm` decorator is
    REPLACED by the metered one, never stacked under it."""
    futures, body = ["from __future__ import annotations"], []
    for line in source.splitlines():
        if re.match(r"from __future__ import ", line):
            if line.strip() not in futures:
                futures.append(line.strip())
            continue
        m = re.match(r"def (\w+)\(", line)
        if m and m.group(1) in names:
            j = len(body)
            while j > 0 and body[j - 1].startswith("@"):
                j -= 1
            body[j:] = [d for d in body[j:] if not re.match(r"@wasm\b", d)]
            # a metered sandbox: a kernel that would loop forever (`range(a, b, 0)` is a
            # ValueError in CPython, an unguarded loop in a lowering) traps on fuel exhaustion
            # and is recorded as an error kind, never a hung arm (the node arms' watchdog twin)
            body.append("@wasm(fuel=FUEL)")
        body.append(line)
    out = futures + ["from pythscribe import wasm", "FUEL = 400_000_000", ""] + body
    return "\n".join(out) + "\n"


def _arr_dtype(ty: str) -> str:
    return ty[len("Array["):-1].split(",")[0].strip()


def array_arg(v, ty: str):
    """An `Array[dtype(, 2)]` param crosses as a real NumPy array of the declared dtype (the pip
    binding marshals ndarrays; a plain list is a marshal refusal that never reaches the kernel).
    The pip twin of run_module.mjs's buildTypedArray / build2dRows."""
    import numpy as np

    def dec(x):
        x = decode_value(x)
        return int(x) if isinstance(x, str) else x

    def walk(x):
        return [walk(e) for e in x] if isinstance(x, list) else dec(x)

    return np.asarray(walk(v), dtype=_arr_dtype(ty))


def array_out(a, ty: str) -> list:
    """Read an array param back flat row-major: ints as decimal strings, floats as IEEE bits
    (the node arms' readTypedArray encoding)."""
    import numpy as np

    flat = np.asarray(a).reshape(-1).tolist()
    return [str(int(x)) for x in flat] if _arr_dtype(ty) in ("uint8", "int32", "int64") else [bits(float(x)) for x in flat]


def _arm(row: dict, binding, pc0: int) -> dict:
    if binding is not None and hasattr(binding, "counts") and binding.counts()[0] > pc0:
        row["arm"] = "cpython"
    return row


def main() -> None:
    src, spec_path, work = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    work.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PYTHSCRIBE_CACHE", str(work / "cache"))
    # The pip arm IS the shipped compile-on-first-call path. The pip suite's autouse fixture sets
    # PYTHSCRIBE_NO_JIT=1 for its own tests and it leaks into every subprocess the gate spawns:
    # every kernel then took the plain-Python fallback and the whole arm read `refused(pip)`.
    # One place, both callers (wasm_net.py and the freeze gate's pip lane).
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    twin = work / (src.stem + "_pip.py")
    twin.write_text(twin_source(src.read_text(encoding="utf-8"), set(spec["functions"])), encoding="utf-8")

    mod_spec = importlib.util.spec_from_file_location("wasm_net_pip_" + src.stem, twin)
    mod = importlib.util.module_from_spec(mod_spec)
    try:
        mod_spec.loader.exec_module(mod)
    except Exception as e:  # noqa: BLE001 — a decoration refused at import is the datum for every function
        sys.stdout.write(json.dumps({n: [{"kind": "not-exported", "reason": f"import: {type(e).__name__}: {e}"[:300]}
                                         for _ in f["calls"]] for n, f in spec["functions"].items()}))
        return

    out = {}
    for name, f in spec["functions"].items():
        fn = getattr(mod, name)
        binding = getattr(fn, "__pythscribe__", None)
        results = []
        for args in f["calls"]:
            py_args = [array_arg(a, ty) if ty.startswith("Array[") else decode_value(a) for a, ty in zip(args, f["params"])]
            for src_i, dst in f.get("alias", []):
                py_args[dst] = py_args[src_i]
            # G3 M0 (3): the binding's (python_calls, server_calls) delta names the arm that ran
            # THIS call: the Python body (OD1(a) reroute / fallback) -> `cpython`, else `wasm`
            pc0 = binding.counts()[0] if binding is not None and hasattr(binding, "counts") else 0
            try:
                r = fn(*py_args)
            except Exception as e:  # noqa: BLE001 — the exception KIND is the datum
                results.append(_arm({"kind": "err", "exc": type(e).__name__}, binding, pc0))
                continue
            lists, arrays = {}, {}
            for i, ty in enumerate(f["params"]):
                if ty.startswith("list["):
                    lists[str(i)] = [norm(e, elem_type(ty)) for e in py_args[i]]
                elif ty.startswith("Array["):
                    arrays[str(i)] = array_out(py_args[i], ty)
            row = {"kind": "ok", "value": norm(r, f["ret"]), "lists": lists}
            if arrays:
                row["arrays"] = arrays
            results.append(_arm(row, binding, pc0))
        # The lane is read AFTER the calls: compile-on-first-call binds the server path on the
        # first call. A binding that never reached the server ran the Python body throughout
        # (the exact fallback) — reported as the pip refusal, never compared as a value row.
        # #493a M1 review: the row also carries the fallback's EXECUTED outcome (`executed`: the value /
        # exception the shipped path returned), so an oracle can check what the user actually got,
        # not only that the lane fell back.
        if binding is None or binding.mode != "server":
            reason = "no binding" if binding is None else f"mode={binding.mode}: {binding.mode_reason}; jit={getattr(binding, '_jit_reason', None)}"
            results = [{"kind": "not-exported", "reason": reason[:300], "executed": row} for row in results]
        out[name] = results
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
