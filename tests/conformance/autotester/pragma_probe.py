#!/usr/bin/env python3
"""A.11a — what PythScribe ACTUALLY does with each Transcrypt `__pragma__` kind (plan §1.3/§1.4).

Probes the SHIPPED `pyths run` against CPython 3.14 (never a model), one program per scope:

  module / function   a user-bound recording `__pragma__` called with every kind the autotester
                      testlets use (pragma_inventory.json) — incl. `('js', '{}', 'console.log(...)')`
                      — must print IDENTICAL call records on both sides and never run the raw JS.
  class_body          the same calls in a class body: CPython records them; pyths DROPS class-body
                      expression statements (emit.rs emit_class_body) — the class-body-drop
                      root class, filed as #535. Reported, not asserted equal.
  unbound_module      `__pragma__('opov')` with nothing bound: both sides must exit non-zero with
                      the name in stderr (pyths ReferenceError / CPython NameError) and no stdout.
  unbound_class_body  the same inside a class body: CPython NameError, pyths SILENT (rc 0) — the
                      caveat of plan §1.3, reported.

`honour=True` simulates a pragma-HONOURING compiler (the paired negative control): the emitted
`__pragma__("js", "{}", <code>)` call is replaced by <code> itself before node runs it, so the
module probe prints RAWJS and must stop matching CPython.

Usage: python pragma_probe.py            # prints the per-kind table used by PRAGMA_AUDIT.md
Env: PYTHS_BIN, PYTHS_ORACLE_PYTHON (as the harness).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness as H  # noqa: E402

KINDS = ("opov", "noopov", "kwargs", "nokwargs", "jsiter", "nojsiter", "iconv", "tconv", "docat",
         "gsend", "endif", "ecom", "noecom", "skip", "noskip", "js")
RAW = 'console.log("RAWJS")'


def _call(kind: str) -> str:
    return f"__pragma__('js', '{{}}', '{RAW}')" if kind == "js" else f"__pragma__('{kind}')"


def programs() -> dict[str, str]:
    rec = "calls = []\ndef __pragma__(*args):\n    calls.append(args)\n"
    mod = rec + "".join(_call(k) + "\n" for k in KINDS) + "print(calls)\n"
    fn = rec + "def f():\n" + "".join("    " + _call(k) + "\n" for k in KINDS) + "f()\nprint(calls)\n"
    cls = rec + "class A:\n" + "".join("    " + _call(k) + "\n" for k in KINDS) + "print(calls)\n"
    return {"module": mod, "function": fn, "class_body": cls,
            "unbound_module": "__pragma__('opov')\nprint('after')\n",
            "unbound_class_body": "class A:\n    __pragma__('opov')\nprint('after')\n"}


def run_pyths(src: str, d: Path, honour: bool = False) -> tuple[int, str, str]:
    f = d / "probe.py"
    f.write_text(src, encoding="utf-8")
    if not honour:
        return H.run([str(H.PYTHS), "run", str(f)], env={**os.environ, "PYTHS_NO_CACHE": "1"})
    js = d / "probe.mjs"
    rc, so, se = H.run([str(H.PYTHS), "compile", str(f), "--target", "js", "-o", str(js), "--no-dts"])
    if rc != 0:
        return rc, so, se
    text = js.read_text(encoding="utf-8")
    text2 = re.sub(r'__pragma__\(\s*"js"\s*,\s*"\{\}"\s*,\s*"((?:[^"\\]|\\.)*)"\s*\)',
                   lambda m: json.loads('"' + m.group(1) + '"'), text)
    assert text2 != text, "honour control: no __pragma__('js', ...) call found in the emitted JS"
    js.write_text(text2, encoding="utf-8")
    H.rewire(js)
    return H.run(["node", str(js)])


def probe(honour: bool = False) -> dict[str, dict]:
    out = {}
    with tempfile.TemporaryDirectory(prefix="pragma_probe_") as td:
        d = Path(td)
        for name, src in programs().items():
            if honour and name != "module":
                continue
            (d / "cp.py").write_text(src, encoding="utf-8")
            prc, pout, perr = H.run([*H.ORACLE, "-X", "utf8", str(d / "cp.py")])
            src_rc, sout, serr = run_pyths(src, d, honour=honour)
            out[name] = {"cpython": {"rc": prc, "stdout": pout, "err": (perr.strip().splitlines() or [""])[-1]},
                         "pyths": {"rc": src_rc, "stdout": sout,
                                   "err": next((l for l in serr.splitlines() if "__pragma__" in l), "")[:160]},
                         "same_stdout": pout == sout,
                         "rawjs_ran": any(l.strip() == "RAWJS" for l in sout.splitlines())}
    return out


if __name__ == "__main__":
    res = probe()
    for name, r in res.items():
        print(f"{name:20s} cpython rc={r['cpython']['rc']} pyths rc={r['pyths']['rc']} "
              f"same_stdout={r['same_stdout']} rawjs_ran={r['rawjs_ran']}")
        print(f"    cpython: {r['cpython']['stdout'].strip()[:150]!r} {r['cpython']['err'][:80]!r}")
        print(f"    pyths  : {r['pyths']['stdout'].strip()[:150]!r} {r['pyths']['err'][:80]!r}")
    h = probe(honour=True)["module"]
    print(f"honour control (module): same_stdout={h['same_stdout']} rawjs_ran={h['rawjs_ran']}")
