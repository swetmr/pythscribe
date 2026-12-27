"""The source-location authority's failed results, generated across their transitions (`data.engine._located`).

A kernel's text is located and bound to the live code once per observation and kept with the UDF's record, so the
compile unit, the kind, the binding proof's inventory and the pickle all take one read. A SUCCESSFUL binding is
reused for the life of the observation (the text it read IS the live function). A REFUSAL depends only on the text
it was refused on (the code is the record's own key), so it holds exactly while that text stands: the next use
reads the text again (`linecache.getlines`, which is what CPython's tracebacks and `inspect` read) and locates it
afresh when it changed. A text that comes back -- restored, made available again, parsable again -- binds, and a
text that changes to another failure reports that failure.

The axes are the authority's own branches:

* KERNELS: an element def (K1, its first parameter annotated with a scalar), a row def (K2: the projection reads a
  field of its unannotated first parameter), a lambda (the kind reader's own locator), a closure (refused before
  any text is read: a refusal no text change can lift) and a def whose body names itself (`selfref`: the remote
  transport binds a decorated def's raw function but refuses a decorated body naming itself, its OWN consumer
  refusal of a located text, which the transport keeps: `remote._holds`).
* FAILURES: every refusal `_locate` can return for a def, each produced by a text edit: the body edited (the bind
  finds other code: `stale`), the def moved down one line (no def at `co_firstlineno`: `moved`), the text gone
  (`unavailable`), a text that does not parse (`unparsable`), a def whose own text does not compile (`uncompilable`);
  for a lambda, the first four. And a CONSUMER's refusal of a located, bound text: a decorator added above the def
  (`decorated`: the def's code is unchanged -- `co_firstlineno` moves onto the decorator line -- so the text locates
  and binds, and the compile unit refuses it while the kind and the remote transport accept it: `ACCEPTED`; for
  `selfref`, `self_named`: the transport refuses it).
* REPAIRS: how each text change after the definition reaches `linecache`: the entry REPLACED (a new entry, or the
  file rewritten and `linecache.checkcache`d) or changed IN PLACE (the entry's own list, which `getlines` returns,
  mutated: `linecache.cache[name][2][:] = ...`; a file is rewritten and its cached list mutated the same way). A text
  that is gone, or not yet cached, is always replaced.
* SOURCES: where the text lives: a `linecache` entry with no file stamp, compiled one top-level statement at a time
  (what an interactive shell registers for a cell and how it runs it) or as one module (`exec(compile(text, name,
  "exec"))` under a registered name), and a module file on disk (edited, then `linecache.checkcache`).
* DIRECTIONS: the states the text passes through after the function is defined: failure -> repair, repair ->
  failure (a success is reused), failure -> repair -> failure, failure -> another failure -> repair, failure asked
  again on the unchanged text -> repair, and (a registered text) a function defined while its text was never
  registered, then registered.
* OPERATIONS: every consumer of the text: pickle, `copy.copy`, `copy.deepcopy`, a scalar call, a Series call,
  `s.map(f, engine=...)` (the same UDF: `udf_for`), the K1/K2 kind -- all one record -- and the remote transport
  (`data.remote`): the driver's bound text (or its binding refusal) and a worker (the shipment unpickled at its first
  use, then reused), each its own record. The first state is observed through one operation and the next through
  another (the full cross product), so a refusal left by one consumer is seen by every other.

Each step's observation is emitted raw (floats as IEEE bits) with CPython's own result, and the number of times
the step parsed the row's text (`ast.parse` called with its file name): a step that re-asks a refusal on the
unchanged text, or follows a success, parses nothing (the refusal's re-check is the lines compare; the success is
reused), counted, not inferred.
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROW = "N618T "

GOOD = {
    "def": ("import math\n\n"
            "def k(x: float) -> float:\n"
            "    if math.isnan(x):\n"
            "        return -1.0\n"
            "    return math.fabs(x) * 2.0\n"),
    "lambda": "import math\nk = lambda x: -1.0 if math.isnan(x) else math.fabs(x) * 2.0\n",
    # a row kernel (K2: the projection reads a field of its first parameter, which no annotation declares)
    "row": ("import math\n\n"
            "def k(row) -> float:\n"
            "    if math.isnan(row[\"a\"]):\n"
            "        return -1.0\n"
            "    return math.fabs(row[\"a\"]) * 2.0\n"),
    # a closure: refused before any text is read (its free variables are not part of the compile unit), so the
    # transport's refusal is decided by the observation alone and holds whatever the text does
    "closure": ("import math\n\n"
                "def make():\n"
                "    c = 2.0\n"
                "    def k(x: float) -> float:\n"
                "        return math.fabs(x) * c\n"
                "    return k\n\n"
                "k = make()\n"),
}
GOOD["selfref"] = ("import math\n\n"
                   "def k(x: float) -> float:\n"
                   "    if math.isnan(x) or k is None:\n"
                   "        return -1.0\n"
                   "    return math.fabs(x) * 2.0\n")
KIND = {"def": "K1", "lambda": "K1", "row": "K2", "closure": "K1", "selfref": "K1"}  # (the kind of each kernel as written: element, element, row)



def _decorate(t: str) -> str:
    """A decorator line added directly above the kernel's `def` (at the def's own indentation)."""
    i = t.index("def k(")
    return t[:i] + "@identity\n" + t[t.rindex("\n", 0, i) + 1:i] + t[i:]


# failure -> (the edit of the good text, None = no text at all; the refusal's reason; a phrase of its message)
FAILURES = {
    "def": {
        "stale": (lambda t: t.replace("2.0", "3.0"), "source-stale", "is not the live function"),
        "moved": (lambda t: "\n" + t, "source-stale", "starts at line"),
        "unavailable": (lambda t: None, "kernel-not-compilable", "is unavailable"),
        "unparsable": (lambda t: t + "def broken(:\n", "source-stale", "does not parse"),
        "uncompilable": (lambda t: t.replace("        return -1.0\n", "        return -1.0\n    break\n"),
                         "source-stale", "does not compile"),
        "decorated": (_decorate, "kernel-not-compilable", "carries a decorator"),
    },
    "row": {
        "stale": (lambda t: t.replace("2.0", "3.0"), "source-stale", "is not the live function"),
        "moved": (lambda t: "\n" + t, "source-stale", "starts at line"),
        "unavailable": (lambda t: None, "kernel-not-compilable", "is unavailable"),
        "unparsable": (lambda t: t + "def broken(:\n", "source-stale", "does not parse"),
        "uncompilable": (lambda t: t.replace("        return -1.0\n", "        return -1.0\n    break\n"),
                         "source-stale", "does not compile"),
        "decorated": (_decorate, "kernel-not-compilable", "carries a decorator"),
    },
    "closure": {
        "stale": (lambda t: t.replace("2.0", "3.0"), "kernel-not-compilable", "closes over"),
        "moved": (lambda t: "\n" + t, "kernel-not-compilable", "closes over"),
        "unavailable": (lambda t: None, "kernel-not-compilable", "closes over"),
        "unparsable": (lambda t: t + "def broken(:\n", "kernel-not-compilable", "closes over"),
        "decorated": (_decorate, "kernel-not-compilable", "closes over"),
    },
    "selfref": {
        "stale": (lambda t: t.replace("2.0", "3.0"), "source-stale", "is not the live function"),
        "self_named": (_decorate, "kernel-not-compilable", "names itself"),
    },
    "lambda": {
        "stale": (lambda t: t.replace("2.0", "3.0"), "source-stale", "is not the live lambda"),
        "moved": (lambda t: "\n" + t, "source-stale", "is not the live lambda"),
        "unavailable": (lambda t: None, "kernel-not-compilable", "is unavailable"),
        "unparsable": (lambda t: t + "def broken(:\n", "source-stale", "does not compile as it stands"),
    },
}
# a CONSUMER refusal -> the operations that accept the located text (the kind ignores a decorator; the remote
# transport binds a decorated def's raw function, `bound_source(decorated=True)`); every other operation refuses it
ACCEPTED = {"decorated": frozenset({"kind", "ship_driver", "ship_worker"}), "self_named": frozenset()}
SOURCES = ("cell", "exec", "file")
REPAIRS = ("replace", "inplace")
# direction -> the text state at each step: "G" the good text, "F" the row's failure, "F2" the next failure
DIRECTIONS = {
    "fail_repair": ("F", "G", "G"),
    "repair_fail": ("G", "F"),
    "fail_repair_fail": ("F", "G", "F"),
    "fail_other_repair": ("F", "F2", "G"),
    "fail_again_repair": ("F", "F", "G"),  # (the refusal asked again on the unchanged text)
    "undefined_then_registered": ("F", "G", "G"),  # (a cell defined with no text registered: `unavailable` only)
}
OPS = {
    "def": ("pickle", "copy", "deepcopy", "scalar", "series", "engine_map", "kind", "ship_driver", "ship_worker"),
    "lambda": ("kind",),  # (every compile path refuses a lambda before reading its text: IC-3b)
    "row": ("kind",),  # (the kind decides a row kernel's route; its text is read for the kind alone here)
    "closure": ("ship_driver",),  # (the transport keeps a refusal made before any text is read)
    "selfref": ("ship_driver",),  # (the transport keeps its own refusal of a located text: a decorated self-reference)
}


def rows() -> list:
    """(kernel, source, failure, direction, repair, first operation, second operation), every combination."""
    out = []
    for kernel, fails in FAILURES.items():
        for source, failure, direction, repair in itertools.product(SOURCES, fails, DIRECTIONS, REPAIRS):
            if direction == "undefined_then_registered" and (source == "file" or failure != "unavailable"):
                continue
            for a, b in itertools.product(OPS[kernel], repeat=2):
                out.append((kernel, source, failure, direction, repair, a, b))
    return out


def row_id(r: tuple) -> str:
    return "/".join(r[:5]) + f"/{r[5]}>{r[6]}"


def consumer_refused(r: tuple) -> bool:
    """Does the row's failure reach a consumer that refuses a LOCATED text (a consumer refusal, `ACCEPTED`)?"""
    kernel, failure, a, b = r[0], r[2], r[5], r[6]
    return failure in ACCEPTED and kernel != "closure" and not {a, b} <= ACCEPTED[failure]


def metadata() -> dict:
    """The generated set's dimensions, read from the axes (the evidence's numbers come from here)."""
    rs = rows()
    return {"rows": len(rs), "steps": sum(len(DIRECTIONS[r[3]]) for r in rs),
            "pinned_rows": sum(any(e[0] == "pinned" for e in expect(r)) for r in rs),
            "inplace_rows": sum(r[4] == "inplace" for r in rs),
            "consumer_refusal_rows": sum(consumer_refused(r) for r in rs),
            "failures": {k: len(v) for k, v in FAILURES.items()}, "sources": len(SOURCES),
            "directions": len(DIRECTIONS), "repairs": len(REPAIRS),
            "operations": {k: len(v) for k, v in OPS.items()}}


def _other(kernel: str, failure: str) -> str:
    names = list(FAILURES[kernel])
    return names[(names.index(failure) + 1) % len(names)]


# which record keeps each operation's located text: the UDF's (`wasm(f)`, the one `s.map(f, engine=...)` takes), the
# remote transport's driver bundle (`Shipment`), and a worker's (a shipment unpickled once, at its first use)
STORE = {"ship_driver": "D", "ship_worker": "W"}


def _simulate(r: tuple) -> list:
    """Per step: (the required result, must the step parse nothing?). Each record binds on its own: a success is
    reused for the function's life; a refusal is the CURRENT text's and is held (not parsed again) while the text it
    was refused on stands. The driver bundle is made at the first shipment operation; a worker, at its first use,
    receives the driver's text when the driver bound one (and then binds it whatever the worker's own text, contract
    item 2b). A worker's OWN text is the module file's when the function travels by reference (an importable module:
    the file source); a function of a cell or an `exec`'d text travels by value, so its code has no text on the worker
    (`<dynamic-code>`): such a worker binds the driver's text or refuses for good (its inputs never change)."""
    kernel, source, failure, direction, _, a, b = r
    seq = DIRECTIONS[direction]
    bound = {"D": False, "W": False}
    held = {"D": None, "W": None}  # the state a store's refusal was made in, while the text stands
    worker_text = None  # None: no worker yet; else whether it received the driver's text
    # the UDF record's ONE located entry: the text it was located from (a failure's name, "G", or None: none yet).
    # An entry the asking operation accepts is reused without reading (a binding of the live code: the compile
    # unit's, or a decorated def the kind reads); any other is re-read and located afresh when the text changed.
    uent = None
    out = []
    for j, state in enumerate(seq):
        if kernel == "closure":  # refused by the observation alone, in every state; no text is ever parsed
            out.append((("refused", "kernel-not-compilable", "closes over"), True))
            continue
        if j and state != seq[j - 1]:
            held = {k: (None if v != "always" else v) for k, v in held.items()}
        op = (a, b)[j % 2]
        store = STORE.get(op, "U")
        cur = None if state == "G" else (failure if state == "F" else _other(kernel, failure))
        fail = None if cur is None else FAILURES[kernel][cur]
        # the operation accepts the text: the good text, or a located text only another consumer refuses
        acc = cur is None or op in ACCEPTED.get(cur, ())
        quiet = store != "U" and (bound[store] or held[store] == state)

        def ask(st: str) -> bool:  # (the remote transport's driver bundle "D" and worker "W": a bind is kept)
            if bound[st]:
                return True
            if acc:
                bound[st] = True
                return True
            held[st] = state
            return False

        if store == "W" and worker_text is None:
            worker_text = ask("D")  # (the shipment pickled: the driver bundle of the state now)
            quiet = False  # (a new worker locates its own text)
        own = source == "file" and acc  # (the worker's own text binds: a by-reference function, repaired)
        if store == "W" and worker_text and not bound["W"] and not own and source != "cell":
            # PINNED (loud; pre-existing on main, the #618 compile-unit mechanism at `remote.text_is_code`): a worker
            # whose own text does not bind compiles the driver's def text ALONE, while the live code was compiled in a
            # module that imports the receiver (`Python/codegen.c:maybe_optimize_method_call`), so the codes differ
            # and it refuses. (A cell's def was compiled alone, as the shell runs a statement: it binds.)
            quiet = quiet or held["W"] == (state if source == "file" else "always")
            out.append((("pinned", "source-stale", "is not the function this worker resolved"), quiet))
            held["W"] = state if source == "file" else "always"
            continue
        if store == "W" and worker_text and not bound["W"]:
            bound["W"] = True
        if store == "W" and source != "file" and not bound["W"]:  # (no own text: refused for good)
            quiet = quiet or held["W"] is not None
            out.append((("refused",) + FAILURES[kernel]["unavailable"][1:], quiet))
            held["W"] = "always"
            continue
        if store == "U":
            if uent == "G" or (uent is not None and op in ACCEPTED.get(uent, ())):
                out.append((("ok",), True))
                continue
            quiet = uent == (cur or "G")  # (a refusal re-checked on the unchanged text parses nothing)
            uent = cur or "G"
            ok = acc
        else:
            ok = ask(store)
        if ok:
            out.append((("ok",), quiet))
        elif op == "kind" and kernel in ("lambda", "row"):  # (no scalar annotation to read the kind from)
            out.append((("undetermined", fail[1], fail[2]), quiet))
        elif op == "kind":  # the def's kind is read from its live scalar annotation (K1) when the text is refused
            out.append((("ok",), quiet))
        else:
            out.append((("refused", fail[1], fail[2]), quiet))
    return out


def expect(r: tuple) -> list:
    """Per step: ("ok",) CPython's result, ("refused", reason, phrase) the CURRENT text's refusal, or
    ("undetermined", ...) a kind that cannot be read while the text is refused (`_simulate`)."""
    return [e for e, _ in _simulate(r)]


# ---- the program run in a child interpreter against one repository (main's or the branch's)
CHILD = r'''
import ast, collections, copy, importlib.util, json, linecache, math, os, pickle, struct, sys, warnings
repo, tmp, gen = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, repo)
sys.path.insert(1, gen)
import pandas as pd
from pythscribe import wasm
from pythscribe.data import engine as E
import gen_n618_transitions as G
import cloudpickle
from pythscribe.data import remote as RM
DATA = [1.5, float("nan"), -0.0, float("-inf")]
PARSES = collections.Counter()
_parse = ast.parse

def _counting_parse(source, filename="<unknown>", *a, **k):
    PARSES[filename] += 1
    return _parse(source, filename, *a, **k)

ast.parse = _counting_parse

def raw(v):
    if isinstance(v, float):
        return ["f", struct.pack(">d", v).hex()]
    if hasattr(v, "tolist"):
        return [raw(x) for x in v.tolist()]
    return [type(v).__name__, repr(v)]

def run(i, r):
    kernel, source, failure, direction, repair, a, b = r
    good = G.GOOD[kernel]
    texts = {"G": good, "F": G.FAILURES[kernel][failure][0](good),
             "F2": G.FAILURES[kernel][G._other(kernel, failure)][0](good)}
    path = os.path.join(tmp, f"k{i}.py")
    stamp = [1_000_000_000]

    def publish(text, change=False):
        # `change`: a text change after the definition, made as the row's REPAIR says (in place: the cached entry's
        # own list mutated, when there is one and there is a text; a lazy entry -- `linecache.lazycache`'s 1-tuple,
        # left on 3.12 once the file is gone -- holds no list, and is replaced)
        inplace = change and repair == "inplace" and text is not None and len(linecache.cache.get(path, ())) == 4
        if source != "file":
            if text is None:
                linecache.cache.pop(path, None)
            elif inplace:
                linecache.cache[path][2][:] = text.splitlines(True)
            else:
                linecache.cache[path] = (len(text), None, text.splitlines(True), path)
            return
        if text is None:
            if os.path.exists(path):
                os.remove(path)
        else:
            with open(path, "w") as fh:
                fh.write(text)
            stamp[0] += 10
            os.utime(path, (stamp[0], stamp[0]))
        if inplace:
            linecache.cache[path][2][:] = text.splitlines(True)
        else:
            linecache.checkcache(path)

    if source != "file":  # the text registered, then run one top-level statement at a time (a shell) or as one module
        if direction != "undefined_then_registered":
            publish(good)
        ns = {"__name__": "__main__"}
        units = [ast.Module([n], []) for n in ast.parse(good).body] if source == "cell" else [good]
        for unit in units:
            exec(compile(unit, path, "exec", dont_inherit=True), ns)
        f = ns["k"]
    else:
        publish(good)
        spec = importlib.util.spec_from_file_location(f"n618t_{i}", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # (importable: a pickler sends its functions by reference)
        spec.loader.exec_module(mod)
        f = mod.k
    # (`wasm(f)` of a function whose text is not registered is the decorator's lane, decided when it wraps; the
    # engine's own UDF for the function -- the one `s.map(f, engine=...)` takes -- is what the text lifecycle reaches)
    u = wasm(f, fallback="raise") if direction != "undefined_then_registered" else E.udf_for(f, fallback="raise")
    eng = wasm(fallback="raise")
    s = pd.Series(DATA)
    seg = next((ast.get_source_segment(good, n) for n in ast.parse(good).body if getattr(n, "name", None) == "k"), None)
    made = {}

    def shipment():  # the driver's shipment, made at the first shipment operation
        if "S" not in made:
            made["S"] = RM.Shipment(f, fallback="raise")
        return made["S"]

    def ship_driver():
        t = shipment().text
        if t is None:
            reason, message = shipment().driver_refusal
            raise E._refuse(message, reason)
        return t

    def ship_worker():  # a worker: the shipment unpickled once, at its first use, then reused
        if "W" not in made:
            made["W"] = cloudpickle.loads(cloudpickle.dumps(shipment()))
        return made["W"].udf(s)
    ops = {
        "pickle": (lambda: pickle.loads(pickle.dumps(u))(s), lambda: s.map(f)),
        "copy": (lambda: copy.copy(u)(s), lambda: s.map(f)),
        "deepcopy": (lambda: copy.deepcopy(u)(s), lambda: s.map(f)),
        "scalar": (lambda: u(1.5), lambda: f(1.5)),
        "series": (lambda: u(s), lambda: s.map(f)),
        "engine_map": (lambda: s.map(f, engine=eng), lambda: s.map(f)),
        "kind": (lambda: u.kernel_kind(), lambda: G.KIND[kernel]),
        "ship_driver": (ship_driver, lambda: (seg or "") + "\n"),
        "ship_worker": (ship_worker, lambda: s.map(f)),
    }
    seq = G.DIRECTIONS[direction]
    steps = []
    for j, state in enumerate(seq):
        if not (j == 0 and direction == "undefined_then_registered"):
            publish(texts[state], change=True)
        thunk, oracle = ops[(a, b)[j % 2]]
        before = PARSES[path]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                got = raw(thunk())
            except Exception as e:
                got = ["refused", type(e).__name__, getattr(e, "reason", None), str(e)[:400]]
        parses = PARSES[path] - before
        steps.append({"state": state, "got": got, "want": raw(oracle()), "parses": parses})
    return steps

sel = json.loads(os.environ.get("N618T_ONLY", "null"))
for i, r in enumerate(G.rows()):
    if sel is not None and G.row_id(r) not in sel:
        continue
    try:
        rec = {"row": G.row_id(r), "steps": run(i, r)}
    except Exception as e:  # (the row is reported, never lost)
        rec = {"row": G.row_id(r), "steps": [], "error": f"{type(e).__name__}: {e}"}
    print("N618T " + json.dumps(rec), flush=True)
'''


def run(repo: str, python: str = sys.executable, env_extra: dict | None = None, only: list | None = None,
        timeout: int = 3600, launcher: tuple = ()) -> list:
    """Run every generated row against the package in `repo` (a checkout); returns the emitted records. `launcher`:
    arguments between the interpreter and the program (e.g. a coverage run)."""
    tmp = tempfile.mkdtemp(prefix="n618t_")
    prog = Path(tmp, "child.py")
    prog.write_text(CHILD)
    env = os.environ | dict(**(env_extra or {}))
    if only is not None:
        env["N618T_ONLY"] = json.dumps(only)
    p = subprocess.run([python, "-I", *launcher, str(prog), str(repo), tmp, str(Path(__file__).resolve().parent)],
                       capture_output=True, text=True, env=env, timeout=timeout, cwd=tmp)
    out = [json.loads(ln[len(ROW):]) for ln in p.stdout.splitlines() if ln.startswith(ROW)]
    if p.returncode != 0:
        out.append({"row": "<child-error>", "stderr": p.stderr[-4000:]})
    return out


def no_parse(r: tuple) -> list:
    """Per step: must it parse nothing? (its record has bound the text, or holds a refusal of the unchanged text)"""
    return [q for _, q in _simulate(r)]


def judge_steps(r: tuple, steps: list) -> str | None:
    """None when every step is as required, else the first difference."""
    want = expect(r)
    if len(steps) != len(want):
        return f"{len(steps)} steps, expected {len(want)}"
    for j, (e, st, quiet) in enumerate(zip(want, steps, no_parse(r))):
        if quiet and st["parses"]:
            return f"step {j} ({st['state']}): parsed the text {st['parses']} time(s); its answer is held"
        g = st["got"]
        if e[0] == "ok":
            if g != st["want"]:
                return f"step {j} ({st['state']}): {g} != CPython {st['want']}"
        elif e[0] == "pinned":
            if not (g[:1] == ["refused"] and g[2] == e[1] and e[2] in g[3]):
                return f"step {j} ({st['state']}): expected the pinned {e[1]} refusal ({e[2]!r}), got {g}"
        elif e[0] == "undetermined":
            if g != ["str", repr("undetermined")]:
                return f"step {j} ({st['state']}): expected an undetermined kind, got {g}"
        elif not (g[:1] == ["refused"] and g[2] == e[1] and e[2] in g[3]):
            return f"step {j} ({st['state']}): expected a {e[1]} refusal ({e[2]!r}), got {g}"
    return None


def classify(r: tuple, steps: list) -> str:
    """ok; stuck (a refusal where CPython's result is required: repeated after its text was repaired, or a reused
    success refused, or an earlier failure reported for a later one); admitted (a failing text gave values without an
    earlier success); reread (the values as required, but a held answer was parsed again); other."""
    if judge_steps(r, steps) is None:
        return "ok"
    want = expect(r)
    if judge_steps(r, [dict(st, parses=0) for st in steps]) is None:
        return "reread"
    for e, st in zip(want, steps):
        g = st["got"]
        refused = g[:1] == ["refused"] or g == ["str", repr("undetermined")]
        if e[0] == "ok" and refused:
            return "stuck"
        if e[0] in ("refused", "undetermined", "pinned") and refused:
            if e[0] in ("refused", "pinned") and e[2] not in g[3]:
                return "stuck"
            continue
        if e[0] in ("refused", "undetermined", "pinned") and not refused:
            return "admitted"
    return "other"


def judge(got: list) -> dict:
    """{row id: classification} over the whole generated set (a row that never ran is `never ran`)."""
    by = {g["row"]: g for g in got}
    out = {}
    for r in rows():
        rid = row_id(r)
        out[rid] = classify(r, by[rid]["steps"]) if rid in by else "never ran"
    for g in got:
        if g["row"] not in out:
            out[g["row"]] = "unexpected: " + json.dumps(g)[:2000]
    return out
