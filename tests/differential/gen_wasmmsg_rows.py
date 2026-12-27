#!/usr/bin/env python3
"""#717 rows: in a function compiled to WASM, a raise the function already caught must leave nothing behind.

CPython 3.14.7 replaces the whole pending exception on a raise (`Python/ceval.c:do_raise`,
`Python/errors.c:_PyErr_SetRaisedException`) and a handler takes it out of the thread state
(`Python/ceval.c` `exception_unwind`, `Python/errors.c:_PyErr_GetRaisedException`), so the message of a caught
exception is never carried by a later raise.

Axes (every cell is one program, run through every lane):
  first   the first raise: a class with a message, with an f-string message, without a message, a user exception class
          with a message (`class Bad(ValueError)`, where the WASM path admits it);
  handle  how it is handled: `except ValueError`, `except (KeyError, ValueError)`, bare `except`, `except ... as e`,
          `try / finally`, `try / else`, a nested `try` (around the raise; inside the handler), inside a loop (caught in one iteration, the next iteration
          raises), in a helper (compiled to WASM) called from the function;
  follow  what follows: no raise (the return value), `raise KeyError`, `raise KeyError()`, `raise KeyError("other")`,
          a raise of the first raise's class, a bare `raise` inside the handler, a raise from a helper;
  observe the class name, `repr`, `str`, `args` (or the return value), for x = 0, 1, 2 (the first raise fires for
          x > 0, the second for x > 1).

Lanes: `cpython` (the oracle), `js` (`pyths compile --target js`), `wasm` (`pyths compile --target js+wasm` of one or
two binaries: head / base / a fault build with `--test-fault <name>`). A WASM lane's row is admitted only when the
compiled program imports `f` from the WebAssembly glue (`__pyx$f`); otherwise it is REFUSED, keyed by the reason
the compiler prints for it (`Skipped f: <reason>`).

Usage: python3.14 tests/differential/gen_wasmmsg_rows.py --out rows.jsonl \
           --lane head=<pyths>:<repo> [--lane base=<pyths>:<repo>] [--lane mut=<pyths>:<repo>:<fault>] [--js <pyths>:<repo>]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "conformance"))
import spawn  # noqa: E402  (split_build_paths: the `<pyths>:<repo>` splitter that keeps a Windows drive colon)

FIRST = {
    "msg": 'raise ValueError("first message")',
    "fmsg": 'raise ValueError(f"first {x}")',
    "nomsg": "raise ValueError",
    "user": 'raise Bad("user message")',
}
SAME = {"msg": "ValueError", "fmsg": "ValueError", "nomsg": "ValueError", "user": "Bad"}
FOLLOW = {
    "none": None,
    "raise_K": "raise KeyError",
    "raise_K_call": "raise KeyError()",
    "raise_K_msg": 'raise KeyError("other")',
    "same": "raise {same}",
    "bare_raise": "BARE",  # a bare `raise` inside the handler (CPython: re-raises the caught exception)
    "helper_raise": "return k(x)",
}
HANDLE = ["except_E", "except_tuple", "bare_except", "except_as", "finally", "else", "nested", "nested_in_handler",
          "loop", "helper"]

HELPERS = '''
class Bad(ValueError):
    pass


def k(y: int) -> int:
    if y > 1:
        raise IndexError("from helper")
    return y

'''

DRIVER = '''

for x in (0, 1, 2):
    try:
        r = f(x)
        print("ret", r)
    except Exception as e:
        print(type(e).__name__, repr(e), "[" + str(e) + "]", e.args)
'''


def _indent(lines, n):
    return [" " * n + ln for ln in lines]


def body(first: str, handle: str, follow: str) -> str | None:
    """The source of `f` (and its helper `h`) for one cell, or None when the cell has no meaning."""
    r1 = f"if x > 0:\n    {FIRST[first]}".split("\n")
    fol = FOLLOW[follow]
    if fol is not None and fol != "BARE":
        fol = fol.format(same=SAME[first])
    clause = {"except_E": "except ValueError:", "except_tuple": "except (KeyError, ValueError):",
              "bare_except": "except:", "except_as": "except ValueError as e:", "finally": "except ValueError:",
              "else": "except ValueError:", "nested": "except ValueError:", "nested_in_handler": "except ValueError:",
              "loop": "except ValueError:",
              "helper": "except ValueError:"}[handle]
    hbody = ["if x > 1:", "    raise"] if fol == "BARE" else ["pass"]
    if handle == "nested_in_handler":  # the handler runs its own try, which catches a second message
        hbody = ["try:", "    if x > 0:", '        raise KeyError("inner message")', "except KeyError:", "    pass"] + (
            hbody if fol == "BARE" else [])
    after: list[str] = []
    if fol not in (None, "BARE"):
        after = [fol] if fol.startswith("return") else ["if x > 1:", "    " + fol]
    ret = [] if after and after[0].startswith("return") else ["return x"]
    out = []
    if handle == "helper":
        if fol == "BARE":
            out += ["def h(x: int) -> int:", "    try:"] + _indent(r1, 8) + ["    " + clause] + _indent(hbody, 8)
        else:
            out += ["def h(x: int) -> int:", "    try:"] + _indent(r1, 8) + ["    " + clause, "        pass"]
        out += ["    return x", "", "", "def f(x: int) -> int:", "    h(x)"] + _indent(after + ret, 4)
        return "\n".join(out) + "\n"
    out += ["def f(x: int) -> int:"]
    if handle == "nested":
        out += ["    try:", "        try:"] + _indent(r1, 12) + ["        except KeyError:", "            pass",
                                                               "    " + clause] + _indent(hbody, 8)
    elif handle == "loop":
        # caught in the first iteration; the second iteration runs the follow-up
        r1l = [f"if i == 0 and x > 0:", f"    {FIRST[first]}"]
        out += ["    for i in range(2):", "        try:"] + _indent(r1l, 12) + ["        " + clause]
        out += _indent(hbody, 12)
        if after and not after[0].startswith("return"):
            out += ["        if i == 1 and x > 1:", "            " + fol]
        if after and after[0].startswith("return"):
            out += ["    " + after[0]]
        else:
            out += ["    return x"]
        return "\n".join(out) + "\n"
    else:
        out += ["    try:"] + _indent(r1, 8) + ["    " + clause] + _indent(hbody, 8)
        if handle == "finally":
            out += ["    finally:", "        pass"]
        if handle == "else":
            out += ["    else:", "        pass"]
    out += _indent(after + ret, 4)
    return "\n".join(out) + "\n"


def cells():
    for first in FIRST:
        for handle in HANDLE:
            for follow in FOLLOW:
                src = body(first, handle, follow)
                if src is not None:
                    yield f"{first}/{handle}/{follow}", src


def run(cmd, cwd=None, timeout=120):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "PYTHS_NO_CACHE": "1"})
    return p.returncode, p.stdout, p.stderr


def lane_js(pyths: str, repo: str, src: str, d: Path, target: str, fault: str | None = None):
    """Compile `src` with `pyths compile --target <target>`, rewire, run under node: (stdout | None, error, routed);
    `routed` is True, or the refusal key (`refused: <the compiler's reason>`) when `f` stays JavaScript."""
    d.mkdir(parents=True, exist_ok=True)
    ps = d / "p.ps"
    ps.write_text(src, encoding="utf-8")
    pre = ["--test-fault", fault] if fault else []
    rc, cout, err = run([pyths, *pre, "--verbose", "compile", str(ps), "--target", target, "--no-dts"])
    if rc != 0:
        return None, "compile: " + err.strip().splitlines()[-1] if err.strip() else "compile failed", False
    js = (d / "p.js").read_text(encoding="utf-8")
    routed = "__pyx$f as f" in js
    if target != "js" and not routed:
        # the compiler names the reason a function stays JavaScript (`Skipped f: <reason>`)
        why = [re.sub(r"\x1b\[[0-9;]*m", "", ln.split("Skipped f:", 1)[1]).strip()
               for ln in (cout + err).splitlines() if "Skipped f:" in ln]
        routed = "refused: " + (why[0] if why else "(no reason printed)")
    rc, _, err = run(["node", str(Path(repo) / "tests/differential/rewire.mjs"), str(d / "p.js"), str(d / "p.run.mjs"),
                      repo])
    if rc != 0:
        return None, "rewire: " + err.strip(), routed
    rc, out, err = run(["node", str(d / "p.run.mjs")])
    if rc != 0:
        return None, "node: " + (err.strip().splitlines() or ["?"])[-1], routed
    return out, None, routed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--lane", action="append", default=[], help="name=<pyths>:<repo>[:<fault>]")
    ap.add_argument("--js", help="<pyths>:<repo> for the JS lane")
    ap.add_argument("--only", help="a cell id prefix")
    a = ap.parse_args()
    lanes = []
    for spec in a.lane:
        name, rest = spec.split("=", 1)
        parts = spawn.split_build_paths(rest)
        lanes.append((name, parts[0], parts[1], parts[2] if len(parts) > 2 else None))
    scratch = Path(tempfile.mkdtemp(prefix="wasmmsg_"))
    py = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14")
    n = 0
    with open(a.out, "w", encoding="utf-8") as fo:
        for cid, fsrc in cells():
            if a.only and not cid.startswith(a.only):
                continue
            src = HELPERS + fsrc + DRIVER
            d = scratch / cid.replace("/", "__")
            d.mkdir(parents=True, exist_ok=True)
            (d / "cp.py").write_text(src, encoding="utf-8")
            rc, out, err = run([py, str(d / "cp.py")])
            rec = {"id": cid, "src": fsrc, "cpython": out if rc == 0 else None,
                   "cpython_err": None if rc == 0 else err.strip().splitlines()[-1]}
            if a.js:
                jp, jr = spawn.split_build_paths(a.js)
                o, e, _ = lane_js(jp, jr, src, d / "js", "js")
                rec["js"] = o
                rec["js_err"] = e
            for name, pyths, repo, fault in lanes:
                o, e, routed = lane_js(pyths, repo, src, d / name, "js+wasm", fault)
                rec[name] = o
                rec[name + "_err"] = e
                rec[name + "_routed"] = routed is True
                if routed is not True:
                    rec[name + "_refusal"] = routed
                v = "refused" if routed is not True else ("equal" if o is not None and o == rec["cpython"] else "DIFF")
                rec[name + "_verdict"] = v
            if a.js:
                rec["js_verdict"] = "equal" if rec["js"] is not None and rec["js"] == rec["cpython"] else "DIFF"
            fo.write(json.dumps(rec) + "\n")
            fo.flush()
            n += 1
    shutil.rmtree(scratch, ignore_errors=True)
    print(f"[wasmmsg] {n} rows -> {a.out}")


if __name__ == "__main__":
    sys.exit(main())
