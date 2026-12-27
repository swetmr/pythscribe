"""#618: engine kernels defined in interactive-shell cells, generated and run in a REAL kernel (nbclient + ipykernel).

A function defined in a notebook cell is compiled by the shell one top-level statement at a time
(`IPython/core/interactiveshell.py:run_ast_nodes`), and its bytecode depends on its compile unit: CPython's
`Python/codegen.c:maybe_optimize_method_call` skips the method-call form for a receiver the unit imports
(`is_import_originated`, `Python/symtable.c:symtable_visit_alias` marks it `DEF_IMPORT`). The engine's source
location must bind the cell's text to the live function under the unit the shell used, and must keep refusing a text
that is NOT the live function.

The axes are those decisions' branches:

* SHAPES (the cell that defines the kernel; `compiler_limit` shapes are texts the compiler itself refuses, which
  must stay that refusal and never become `source-stale`): no import in the cell; an import before / after the def; an alias; an
  import inside a compound statement; a `from` import (a plain call, not an attribute call); a non-import statement
  before the def; a second def; the `@wasm` decorator; another decorator; a lambda; `from __future__ import
  annotations` in an earlier cell and in the same cell, with a nested annotated def (the future features the code
  records, `Python/compile.c:compute_code_flags`).
* EXECUTION: the cell run once; run twice unchanged (the shell's cell file is a hash of the text, so the second run
  reuses the entry); edited and re-run (a new entry).
* CALL PATHS: the call in the defining cell itself; the kernel called by name, through a variable, in a loop; the
  wrapper entry `wasm(f)(s)`; the default fallback policy (CPython's values with no fallback warning); pickle,
  `copy.copy`, `copy.deepcopy` of the UDF; its K1/K2 kind; the binding proof (`module_shadow_problem`);
  `bound_source` / `kind_source` themselves.
* STALE (the refusal's own case): the shell's cell file name held fixed (`IPYKERNEL_CELL_NAME`) and the cell edited and
  re-run, so the text an older function was defined from is gone: its body edited, its def moved down one line; a
  module file edited after import; a lambda's cell edited.

Every observed value is emitted raw (the float's IEEE bits), with CPython's own result for the same input.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

DATA = "[1.0, float('nan'), -0.0, 2.5, float('-inf'), -3.25, float('inf')]"
ROW = "N618ROW "

# the kernel body: `M` is the name the cell binds the math module to
BODY = "    if M.isnan(x):\n        return -1.0\n    return M.fabs(x) * {c}\n"
EDIT_FROM = "4.0"  # the constant of the cell's first version (EXECUTION "edited")
CONST = "2.0"

SETUP = f"""\
import copy, json, math, os, pickle, struct, sys, warnings
sys.path.insert(0, os.environ["N618_REPO"])
import pandas as pd
from pythscribe import wasm
from pythscribe.data import engine as E
from pythscribe import decorators as D
s = pd.Series({DATA})

def _raw(v):
    if isinstance(v, float):
        return ["f", struct.pack(">d", v).hex()]
    return [type(v).__name__, repr(v)]

def obs(row, path, thunk, oracle=None):
    rec = {{"row": row, "path": path}}
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            out = thunk()
            if hasattr(out, "tolist"):
                out = out.tolist()
            rec["got"] = [_raw(v) for v in out] if isinstance(out, list) else _raw(out)
        except Exception as e:
            rec["got"] = ["refused", type(e).__name__, getattr(e, "reason", None), str(e)[:300]]
    rec["warnings"] = sorted({{type(x.message).__name__ for x in w if issubclass(x.category, D.WasmEngineFallbackWarning)}})
    if oracle is not None:
        o = oracle()
        rec["want"] = [_raw(v) for v in (o.tolist() if hasattr(o, "tolist") else o)]
    print({ROW!r} + json.dumps(rec), flush=True)
"""

# (shape, notebook group, cells before the def cell, def-cell builder, kind: def / wasm / decorated / lambda / nested)
# `{n}` is the kernel's name, `{c}` its constant.
SHAPES = {
    "no_import": ("main", [], lambda n, c: f"def {n}(x: float) -> float:\n" + BODY.format(c=c).replace("M.", "math."),
                  "def"),
    "import_before": ("main", [], lambda n, c: "import math\n\n\n" + f"def {n}(x: float) -> float:\n"
                      + BODY.format(c=c).replace("M.", "math."), "def"),
    "import_after": ("main", [], lambda n, c: f"def {n}(x: float) -> float:\n" + BODY.format(c=c).replace("M.", "math.")
                     + "\n\nimport math\n", "def"),
    "import_alias": ("main", [], lambda n, c: "import math as mm\n" + f"def {n}(x: float) -> float:\n"
                     + BODY.format(c=c).replace("M.", "mm."), "compiler_limit"),
    "import_in_if": ("main", [], lambda n, c: "if True:\n    import math\n" + f"def {n}(x: float) -> float:\n"
                     + BODY.format(c=c).replace("M.", "math."), "def"),
    "from_import_plain": ("main", [], lambda n, c: "from math import isnan, fabs\n" + f"def {n}(x: float) -> float:\n"
                          + BODY.format(c=c).replace("M.", ""), "compiler_limit"),
    "stmt_before": ("main", [], lambda n, c: "y_618 = 1\n\n" + f"def {n}(x: float) -> float:\n"
                    + BODY.format(c=c).replace("M.", "math."), "def"),
    "import_two_defs": ("main", [], lambda n, c: "import math\n\ndef helper_618(v):\n    return v\n\n"
                        + f"def {n}(x: float) -> float:\n" + BODY.format(c=c).replace("M.", "math."), "def"),
    "import_wasm_decorated": ("main", [], lambda n, c: "import math\n\n@wasm\n" + f"def {n}(x: float) -> float:\n"
                              + BODY.format(c=c).replace("M.", "math."), "wasm"),
    "import_other_decorator": ("main", [], lambda n, c: "import math\n\ndef ident_618(f):\n    return f\n\n@ident_618\n"
                               + f"def {n}(x: float) -> float:\n" + BODY.format(c=c).replace("M.", "math."),
                               "decorated"),
    "import_lambda": ("main", [], lambda n, c: f"import math\n{n} = lambda x: -1.0 if math.isnan(x) else math.fabs(x) * {c}\n",
                      "lambda"),
    "future_earlier_nested": ("future", ["from __future__ import annotations\n"],
                              lambda n, c: "import math\n" + f"def {n}(x: float) -> float:\n"
                              "    def inner(y: float) -> float:\n        return y\n" + BODY.format(c=c).replace("M.", "math."),
                              "nested"),
    "future_same_cell_nested": ("future2", [], lambda n, c: "from __future__ import annotations\nimport math\n"
                                + f"def {n}(x: float) -> float:\n    def inner(y: float) -> float:\n        return y\n"
                                + BODY.format(c=c).replace("M.", "math."), "nested"),
    # a cell holding the def alone (one statement: the whole text IS the statement's unit)
    "def_alone": ("main", [], lambda n, c: "import math\n" * 0 + f"def {n}(x: float) -> float:\n"
                  + BODY.format(c=c).replace("M.", "math."), "def"),
    # a LATER statement of the cell fails to compile: the shell has already defined the kernel (it compiles and runs
    # one statement at a time), so the cell's text as one unit does not compile while the def's statement does
    "later_compile_error": ("main", [], lambda n, c: "import math\n" + f"def {n}(x: float) -> float:\n"
                            + BODY.format(c=c).replace("M.", "math.") + "{tail}break\n", "def"),
    "import_closure": ("main", [], lambda n, c: "import math\n" + f"def make_{n}():\n    c = {c}\n"
                       "    def inner(x: float) -> float:\n        return math.fabs(x) * c\n    return inner\n"
                       f"{n} = make_{n}()\n", "closure"),
    "import_nonlocal_closure": ("main", [], lambda n, c: "import math\n" + f"def make_{n}():\n    c = {c}\n"
                                "    def inner(x: float) -> float:\n        nonlocal c\n        return math.fabs(x) * c\n"
                                f"    return inner\n{n} = make_{n}()\n", "nonlocal"),
    "import_callable_object": ("main", [], lambda n, c: "import math\n" + "class C_" + n + ":\n"
                               "    def __call__(self, x: float) -> float:\n        return math.fabs(x)\n"
                               f"{n} = C_{n}()\n", "notfn"),
    "exec_defined": ("main", [], lambda n, c: "import math\n" + f"exec({(f'def {n}(x: float) -> float:' + chr(10) + BODY.format(c=c).replace('M.', 'math.'))!r})\n",
                     "sourceless"),
    "import_lambda_pair": ("main", [], lambda n, c: f"import math\n{n} = [lambda x: math.fabs(x) * {c}, lambda x: x][0]\n",
                           "lambda"),
    "import_lambda_nested": ("main", [], lambda n, c: f"import math\n{n} = lambda x: (lambda y: math.fabs(y) * {c})(x)\n",
                             "lambda"),
    # another decorator, and the body names the def's own name (which is the decorator's result, not the kernel)
    "import_decorated_self_named": ("main", [], lambda n, c: "import math\n\ndef ident2_618(f):\n    return f\n\n@ident2_618\n"
                                    + f"def {n}(x: float) -> float:\n    if x != x:\n        return {n}(0.0)\n"
                                    + BODY.format(c=c).replace("M.", "math."), "decorated_self"),
    # a nested annotated def and no future import (the bind must not inherit this module's own future features)
    "import_nested_annotated": ("main", [], lambda n, c: "import math\n" + f"def {n}(x: float) -> float:\n"
                                "    def inner(y: float) -> float:\n        return y\n" + BODY.format(c=c).replace("M.", "math."),
                                "nested"),
    # the name defined twice in the cell: the live function is the SECOND def (the one at `co_firstlineno`)
    "import_redefined": ("main", [], lambda n, c: "import math\n" + f"def {n}(x: float) -> float:\n    return x\n\n"
                         + f"def {n}(x: float) -> float:\n" + BODY.format(c=c).replace("M.", "math."), "def"),
    # two lambdas with the same code on one line: only the instruction positions tell them apart
    "import_lambda_twins": ("main", [], lambda n, c: f"import math\n{n} = [lambda x: math.fabs(x) * {c}, "
                            f"lambda x: math.fabs(x) * {c}][1]\n", "lambda"),
}
ALONE = ("def_alone",)  # shapes whose defining cell holds nothing else (no call in the same cell)
EXECUTIONS = ("first", "rerun", "edited")

STRICT = "wasm(fallback='raise')"
# (path, the call cell's code given the kernel name `{n}`, the paths a kernel KIND reaches)
PATHS = {
    "by_name": "s.map({n}, engine=" + STRICT + ")",
    "variable": "(lambda fn: s.map(fn, engine=" + STRICT + "))(K)",
    "loop": "[s.map(fn, engine=" + STRICT + ") for fn in [K]][0]",
    "wrapper": "wasm(K, fallback='raise')(s)",
    "default_policy": "s.map(K, engine=wasm)",
    "pickle": "pickle.loads(pickle.dumps(wasm(K, fallback='raise')))(s)",
    "copy": "copy.copy(wasm(K, fallback='raise'))(s)",
    "deepcopy": "copy.deepcopy(wasm(K, fallback='raise'))(s)",
    "kind": "wasm(K).kernel_kind()",
    "binding_proof": "D.module_shadow_problem(getattr(K, '__wrapped__', K))",  # (a `@wasm` lane proves the raw function)
    "bound_source": "E.bound_source(K)[0]",
    "kind_source": "E.kind_source(K)[0]",
    # the remote-worker transport binds an entry decorator's raw function (`bound_source(decorated=True)`)
    "bound_decorated": "E.bound_source(K, decorated=True)[0]",
}
VALUE_PATHS = ("same_cell", "by_name", "variable", "loop", "wrapper", "default_policy", "pickle", "copy", "deepcopy")


# the kinds whose texts ARE the live function but which the engine refuses for another, documented reason (a closure,
# a non-function object, a function with no source): the same refusal on main, never `source-stale`
EXPECT = {
    "closure": {"kind": ("eq", ["str", repr("K1")]), "binding_proof": ("eq", ["NoneType", "None"]),
                "bound_source": ("refused", ("kernel-not-compilable",)), "kind_source": ("eq", ["str", repr("inner")])},
    # a `nonlocal` closure's def cannot compile apart from its enclosing function (`Python/symtable.c`: "no binding
    # for nonlocal"), so its text is not bound: kind undetermined (the live annotation then reads K1); the compile
    # unit refuses the closure before reading any text
    "nonlocal": {"kind": ("eq", ["str", repr("K1")]),
                 "binding_proof": ("prefix", "the kernel's source cannot be read"),
                 "bound_source": ("refused", ("kernel-not-compilable",)), "kind_source": ("refused", ("source-stale",))},
    "notfn": {"kind": ("refused_any", (), ("StaticDecorationError",)),
              "binding_proof": ("prefix", "the kernel's source cannot be read"),
              "bound_source": ("refused", ("kernel-not-compilable",)), "kind_source": ("refused", ("kernel-not-compilable",)),
              **{p: ("refused_any", (), ("StaticDecorationError",)) for p in ("wrapper", "pickle", "copy", "deepcopy")}},
    "sourceless": {"kind": ("refused_any", (), ("StaticDecorationError",)),  # `wasm(f)`: no readable file
                   "binding_proof": ("prefix", "the kernel's source cannot be read"),
                   "bound_source": ("refused", ("kernel-not-compilable",)),
                   "kind_source": ("refused", ("kernel-not-compilable",)),
                   **{p: ("refused_any", (), ("StaticDecorationError",)) for p in ("wrapper", "pickle", "copy", "deepcopy")}},
}


def expect(kind: str, path: str, stale: bool) -> tuple:
    """What the row must observe: ("values",) = CPython's values (exactly, with no fallback warning on the default
    policy); ("refused", reasons) = a refusal with one of the reasons; ("eq", value) = exactly that value."""
    if stale:
        if path == "kind":
            return ("kind_stale",)
        if path in WRAPS:  # `wasm(f)` reads the role first: a def no longer at its line is the decorator lane's
            return ("refused_any", ("source-stale",), ("StaticDecorationError",))
        if path == "binding_proof":
            return ("prefix", "the kernel's source cannot be read")
        if path == "default_policy":
            return ("values_warned",)
        return ("refused", ("source-stale",))
    if path == "bound_decorated":  # a decorator is admitted; a decorated body naming itself is not
        if kind == "decorated_self":
            return ("refused", ("kernel-not-compilable",))
        if kind == "decorated":
            return ("eq", None)
        path = "bound_source"
    if kind == "decorated_self":
        kind = "decorated"
    if kind in EXPECT and path in EXPECT[kind]:
        return EXPECT[kind][path]
    if kind == "decorated" and path in WRAPS:  # `wasm(f)` of a def under another decorator: the decorator lane
        return ("refused_any", (), ("StaticDecorationError",))
    if path == "kind":
        return ("eq", ["str", repr("K1")])
    if path == "binding_proof":
        return ("eq", ["NoneType", "None"])
    if path in ("bound_source", "kind_source"):
        if path == "bound_source" and kind in ("lambda", "decorated"):  # (a lambda: IC-3b; another decorator)
            return ("refused", ("kernel-not-compilable",))
        return ("eq", None)  # the located name (checked below)
    # value paths: the compile-unit / compiler refusals of a text that IS the live function (not stale)
    if kind in ("lambda", "decorated", "nested", "compiler_limit", "closure", "nonlocal", "notfn", "sourceless"):
        return ("values_warned",) if path == "default_policy" else ("refused", ("kernel-not-compilable",))
    return ("values",)


WRAPS = ("wrapper", "pickle", "copy", "deepcopy", "kind")  # the paths that call `wasm(f)` on the function itself


def _call_cell(row: str, path: str, name: str) -> str:
    code = PATHS[path].replace("{n}", name).replace("K", name)
    want = f"lambda: s.map({name})" if path in VALUE_PATHS else "None"
    return f"obs({row!r}, {path!r}, lambda: {code}, {want})\n"


def build() -> dict:
    """{group: (cells, {row id: (shape, execution, path, kind, stale, located name)})}."""
    groups: dict = {}
    for shape, (group, pre, cell, kind) in SHAPES.items():
        for ex in EXECUTIONS:
            gname = group
            cells, rows = groups.setdefault(gname, ([SETUP], {}))
            if not any(p in cells for p in pre):
                cells.extend(pre)
            name = f"k_{shape}_{ex}"
            same = _call_cell(f"{shape}/{ex}/same_cell", "by_name", name).replace("'by_name'", "'same_cell'")
            text = cell(name, CONST).replace("{tail}", same)  # (a later statement: after the call)
            if ex == "rerun":
                cells.append(text)
            if ex == "edited":
                cells.append(cell(name, EDIT_FROM).replace("{tail}", ""))
            if shape in ALONE:
                cells.append(text)
            else:
                rid = f"{shape}/{ex}/same_cell"
                rows[rid] = (shape, ex, "same_cell", kind, False, name)
                cells.append(text if "{tail}" in cell(name, CONST) else text + "\n" + same)
            for path in PATHS:
                rid = f"{shape}/{ex}/{path}"
                rows[rid] = (shape, ex, path, kind, False, name)
                cells.append(_call_cell(rid, path, name))
    _stale(groups)
    return groups


def _stale(groups: dict) -> None:
    """The stale controls: the text an older function was defined from has changed."""
    cells, rows = groups.setdefault("stale", ([SETUP], {}))
    paths = ("by_name", "wrapper", "default_policy", "pickle", "kind", "binding_proof", "bound_source", "kind_source")
    fixed = "os.environ['IPYKERNEL_CELL_NAME'] = os.path.join(os.environ['N618_TMP'], 'fixed_cell_{i}.py')\n"
    imp = "import math\n\n"
    cases = {
        # (the first text, the edited text that replaces it under the same cell name), the kernel's name
        "stale_body": (imp + "def k_stale_body(x: float) -> float:\n" + BODY.format(c=CONST).replace("M.", "math."),
                       imp + "def k_stale_body(x: float) -> float:\n" + BODY.format(c="3.0").replace("M.", "math.")),
        "stale_moved": (imp + "def k_stale_moved(x: float) -> float:\n" + BODY.format(c=CONST).replace("M.", "math."),
                        imp + "\ndef k_stale_moved(x: float) -> float:\n" + BODY.format(c=CONST).replace("M.", "math.")),
        "stale_lambda": (imp + f"k_stale_lambda = lambda x: math.fabs(x) * {CONST}\n",
                         imp + "k_stale_lambda = lambda x: math.fabs(x) * 3.0\n"),
    }
    for i, (case, (v1, v2)) in enumerate(cases.items()):
        name = f"k_{case}"
        cells.append(fixed.replace("{i}", str(i)))
        cells.append(v1 + f"old_{case} = {name}\n")
        cells.append(v2 + "os.environ.pop('IPYKERNEL_CELL_NAME')\n")
        kind = "lambda" if "lambda" in case else "def"
        for path in paths:
            if kind == "lambda" and path not in ("kind", "kind_source"):
                continue
            rid = f"{case}/stale/{path}"
            rows[rid] = (case, "stale", path, kind, True, name)
            cells.append(_call_cell(rid, path, f"old_{case}"))
        if kind == "def":  # the new function, defined from the text as it stands, compiles
            rid = f"{case}/current/by_name"
            rows[rid] = (case, "current", "by_name", kind, False, name)
            cells.append(_call_cell(rid, "by_name", name))
    # the cell's registered text replaced by a text that does not parse (a cell edited into an incomplete one)
    name = "k_stale_unparsable"
    cells.append(imp + f"def {name}(x: float) -> float:\n" + BODY.format(c=CONST).replace("M.", "math.")
                 + "import linecache\n_f = " + name + ".__code__.co_filename\n"
                 + "linecache.cache[_f] = (30, None, ['import math\\n', 'def " + name + "(x):\\n', '    return (\\n'], _f)\n")
    for path in paths:
        rid = f"stale_unparsable/stale/{path}"
        rows[rid] = ("stale_unparsable", "stale", path, "def", True, name)
        cells.append(_call_cell(rid, path, name))
    # ONE read per observation: the kind reads (and binds) the text; the cell's entry is then replaced by an edited
    # text; the compile unit of the same, unchanged function is the text the kind read, never a second read
    name = "k_one_read"
    cells.append(imp + f"def {name}(x: float) -> float:\n" + BODY.format(c=CONST).replace("M.", "math.")
                 + f"u_one_read = wasm({name}, fallback='raise')\nu_one_read.kernel_kind()\n"
                 + "import linecache\n_f = " + name + ".__code__.co_filename\n"
                 + "_t = [ln.replace('* " + CONST + "', '* 3.0') for ln in linecache.cache[_f][2]]\n"
                 + "linecache.cache[_f] = (sum(map(len, _t)), None, _t, _f)\n")
    rid = "one_read/current/wrapper"
    rows[rid] = ("one_read", "current", "wrapper", "def", False, name)
    cells.append(f"obs({rid!r}, 'wrapper', lambda: u_one_read(s), lambda: s.map({name}))\n")
    # a module file edited after import (the case the refusal was written for)
    mod = ("p = os.path.join(os.environ['N618_TMP'], 'kmod618.py')\n"
           "open(p, 'w').write('import math\\n\\ndef k_file(x: float) -> float:\\n" + BODY.format(c=CONST)
           .replace("M.", "math.").replace("\n", "\\n") + "')\n"
           "sys.path.insert(0, os.environ['N618_TMP']); import kmod618\n"
           "t = open(p).read().replace('* " + CONST + "', '* 3.0'); open(p, 'w').write(t)\n"
           "os.utime(p, (1e9, 1e9)); import linecache; linecache.checkcache(p)\n"
           "old_file = kmod618.k_file\n")
    cells.append(mod)
    for path in paths:
        rid = f"file_edited/stale/{path}"
        rows[rid] = ("file_edited", "stale", path, "def", True, "k_file")
        cells.append(_call_cell(rid, path, "old_file"))


EXPECTED_ERRORS = ("'break' outside loop",)


def run_group(cells: list, python: str, env_extra: dict | None = None, timeout: int = 1200,
              launcher: tuple = (), repo: str | None = None) -> list:
    """Execute `cells` in a real ipykernel on `python` (nbclient); return the emitted rows. `launcher`: arguments
    between the interpreter and `-m ipykernel_launcher` (e.g. a coverage run); `repo`: the checkout whose package the
    kernel imports (default: this one)."""
    import nbclient
    import nbformat

    tmp = tempfile.mkdtemp(prefix="n618_")
    kd = Path(tmp, "kernels", "n618")
    kd.mkdir(parents=True)
    (kd / "kernel.json").write_text(json.dumps({"argv": [python, *launcher, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
                                                "display_name": "n618", "language": "python"}))
    saved = {k: os.environ.get(k) for k in ("JUPYTER_PATH", "N618_TMP", "N618_REPO", *(env_extra or {}))}
    os.environ.update({"JUPYTER_PATH": str(Path(tmp)), "N618_TMP": tmp,
                       "N618_REPO": repo or str(Path(__file__).resolve().parents[3]), **(env_extra or {})})
    try:
        nb = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell(c) for c in cells])
        nbclient.NotebookClient(nb, timeout=timeout, kernel_name="n618", allow_errors=True).execute()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    out, errors = [], []
    for c in nb.cells:
        for o in c.get("outputs", []):
            if o.get("output_type") == "error" and not any(x in str(o.get("evalue")) for x in EXPECTED_ERRORS):
                errors.append(f"{o.get('ename')}: {o.get('evalue')}")
            for line in (o.get("text") or "").splitlines():
                if line.startswith(ROW):
                    out.append(json.loads(line[len(ROW):]))
    if errors:
        out.append({"row": "<cell-error>", "errors": errors})
    return out


def judge(meta: dict, got: list) -> dict:
    """{row id: None (as required) or the reason it is not}; a generated row that never ran is a failure."""
    seen = {r["row"]: r for r in got}
    verdicts = {}
    for rid, (shape, ex, path, kind, stale, name) in meta.items():
        r = seen.get(rid)
        if r is None:
            verdicts[rid] = "never ran"
            continue
        e = expect(kind, path, stale)
        g = r["got"]
        bad = None
        if e[0] == "values":
            if g != r.get("want"):
                bad = f"{g} != CPython {r.get('want')}"
            elif r["warnings"]:
                bad = f"fell back: {r['warnings']}"
        elif e[0] == "values_warned":
            if g != r.get("want") or not r["warnings"]:
                bad = f"expected CPython's values with the fallback warning, got {g} {r['warnings']}"
        elif e[0] == "refused":
            if not (isinstance(g, list) and g[:1] == ["refused"] and g[2] in e[1]):
                bad = f"expected a {e[1]} refusal, got {g}"
        elif e[0] == "refused_any":  # a WasmEngineRefusal with one of the reasons, or one of the exception types
            if not (isinstance(g, list) and g[:1] == ["refused"]
                    and ((g[1] == "WasmEngineRefusal" and g[2] in e[1]) or g[1] in e[2])):
                bad = f"expected a {e[1]} refusal or a {e[2]}, got {g}"
        elif e[0] == "kind_stale":  # undetermined (fail-closed); K1 read from the LIVE function's scalar annotation
            # (never from the stale text); or the decorator lane's refusal of `wasm(f)`
            if g not in (["str", repr("undetermined")], ["str", repr("K1")]) and not (
                    isinstance(g, list) and g[:2] == ["refused", "StaticDecorationError"]):
                bad = f"expected an undetermined kind, got {g}"
        elif e[0] == "prefix":
            if not (isinstance(g, list) and g[0] == "str" and eval(g[1]).startswith(e[1])):  # noqa: S307 -- own repr
                bad = f"expected {e[1]!r}..., got {g}"
        elif e[0] == "eq":
            want = e[1] if e[1] is not None else ["str", repr(E_NAME.get(kind, name))]
            if g != want:
                bad = f"{g} != {want}"
        verdicts[rid] = bad
    extra = [r for r in got if r["row"] not in meta]
    if extra:
        verdicts["<unexpected>"] = repr(extra)[:2000]
    return verdicts


E_NAME = {"lambda": "_lambda"}


def metadata() -> dict:
    """The generated set's dimensions, counted from `build()` itself (the evidence's numbers come from here): shapes,
    call paths (`PATHS` plus the defining cell's own call, `same_cell`, which a cell holding the def alone has not),
    executions, and the rows of each kind."""
    meta = {}
    for _, m in build().values():
        meta.update(m)
    live = [m for m in meta.values() if not m[4]]
    grid = [m for m in live if m[1] in EXECUTIONS]
    return {"rows": len(meta), "live": len(live), "stale": len(meta) - len(live),
            "shapes": len({m[0] for m in grid}), "paths": len({m[2] for m in grid}),
            "executions": len({m[1] for m in grid}), "grid_rows": len(grid),
            "stale_cases": len({m[0] for m in meta.values() if m[4]}), "other_rows": len(live) - len(grid),
            "shapes_without_same_cell": len({m[0] for m in grid} - {m[0] for m in grid if m[2] == "same_cell"})}


def classify(meta: dict, verdicts: dict) -> dict:
    """Counts: rows, wrongly refused (a live text refused, or values not CPython's), stale admitted."""
    wrong = [r for r, v in verdicts.items() if v and r in meta and not meta[r][4]]
    stale_admitted = [r for r, v in verdicts.items() if v and r in meta and meta[r][4]]
    return {"rows": len(meta), "wrong": wrong, "stale_admitted": stale_admitted,
            "other": [r for r, v in verdicts.items() if v and r not in meta]}
