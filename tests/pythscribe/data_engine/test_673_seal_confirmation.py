"""The remote transport's audit seal is confirmed on the event it guards, per module copy (#673).

`remote._audit_hook_unconfirmed` drives the guarded write itself (a `__class__` assignment on this copy's probe, which
CPython audits as `object.__setattr__` and then refuses) and accepts only this copy's answer. Each row runs in a fresh
interpreter, with audit policies installed before the import:

* N1: a second fresh import of the package in one process (every `pythscribe*` entry of `sys.modules` dropped, the
  first copy's hook still installed): both copies seal by the same mode, both build a shipment that answers 2, and the
  second copy's raw `__class__` swap is refused; `importlib.reload` likewise.
* N3: an earlier allow-list hook that refuses every event outside CPython's own namespaces (`pythscribe.*` included),
  with `ctypes` address access denied: sealed by audit, 2, swap refused.
* The remaining cause of `refused`: an earlier hook that refuses the guarded event (`object.__setattr__`) itself; the
  import succeeds, a shipment raises the named `RuntimeError`, and the reason names the cause.

Paired controls plant the module's source in the child (a loader that edits `pythscribe/data/remote.py` before it
executes; each anchor must apply once): the hook answering ANY copy's probe (a module-independent marker answered by
the first copy's hook, caught by this copy's class object) turns N1 RED; the private-event confirmation planted back
turns N1 and N3 RED.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest

pytest.importorskip("pandas")

HERE = os.path.dirname(os.path.abspath(__file__))

# CPython's own audit-event namespaces (the first dotted part of every event CPython raises): the allow-list policy
# refuses any other event, as a sandbox's allow-list hook does
CPYTHON_NAMESPACES = (
    "_thread", "_winapi", "array", "builtins", "code", "compile", "cpython", "ctypes", "exec", "fcntl", "ftplib",
    "function", "gc", "glob", "http", "imaplib", "import", "io", "locale", "marshal", "mmap", "msvcrt", "nntplib",
    "object", "open", "os", "pathlib", "pdb", "pickle", "poplib", "pty", "resource", "select", "setopencode", "shutil",
    "signal", "smtplib", "socket", "sqlite3", "subprocess", "sys", "syslog", "telnetlib", "tempfile", "time",
    "urllib", "webbrowser", "winreg", "winsound",
)

CHILD = r"""
import importlib, importlib.abc, importlib.machinery, importlib.util, json, os, sys

POLICY = os.environ["S13_POLICY"].split(",") if os.environ.get("S13_POLICY") else []
NAMESPACES = set(os.environ.get("S13_NAMESPACES", "").split(","))
PLANT = json.loads(os.environ.get("S13_PLANT") or "[]")


def policy(event, args):
    if event in POLICY:
        raise RuntimeError(f"{event} denied by policy")
    if "typeerror-on-probe" in POLICY and event == "object.__setattr__" and type(args[0]).__name__ == "_HookProbe":
        raise TypeError("probe refused by policy")
    # #681: a refusal whose text cannot be formatted (`str()` of an int past `sys.int_max_str_digits` raises)
    if "unformattable-on-probe" in POLICY and event == "object.__setattr__" and type(args[0]).__name__ == "_HookProbe":
        raise ValueError(10 ** 5000)
    if ("unformattable-typeerror-on-probe" in POLICY and event == "object.__setattr__"
            and type(args[0]).__name__ == "_HookProbe"):
        raise TypeError(10 ** 5000)
    if "unformattable-cdata" in POLICY and event == "ctypes.cdata":
        raise PermissionError(10 ** 5000)
    if ("class-swap-of-pythscribe" in POLICY and event == "object.__setattr__" and args[1] == "__class__"
            and type(args[0]).__module__.startswith("pythscribe")):  # (every `__class__` swap of a pythscribe object)
        raise RuntimeError(f"__class__ assignment of a {type(args[0]).__qualname__} denied by policy")
    if "allow-list" in POLICY and event.split(".", 1)[0] not in NAMESPACES:
        raise RuntimeError(f"{event} is not on the allow-list")


if POLICY:
    sys.addaudithook(policy)


class Planted(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    # the control's plant: pythscribe/data/remote.py edited before it executes (each anchor applies once)
    def find_spec(self, name, path, target=None):
        if name != "pythscribe.data.remote":
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        return importlib.util.spec_from_file_location(name, spec.origin, loader=self)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        src = open(module.__spec__.origin, encoding="utf-8").read()
        for a, b in PLANT:
            assert src.count(a) == 1, ("plant anchor", a)
            src = src.replace(a, b)
        exec(compile(src, module.__spec__.origin, "exec"), module.__dict__)


if PLANT:
    sys.meta_path.insert(0, Planted())


def attempt(f):
    try:
        return ["ok", f()]
    except Exception as e:  # noqa: BLE001
        return ["raise", f"{type(e).__name__}: {e}"]


def copy_rows(R, E):
    out = {"mode": R._SEAL_MODE, "why": R._SEAL_WHY}
    out["answer"] = attempt(lambda: R.Shipment(abs).udf.python_fn(-2))

    def swap():
        u = R.Shipment(abs).udf

        class Other(E.WasmUdf):
            __slots__ = ()

        object.__dict__["__class__"].__set__(u, Other)
        return type(u).__name__

    out["swap"] = attempt(swap)
    return out


from pythscribe.data import engine as E, remote as R

rows = {"first": copy_rows(R, E)}
how = os.environ.get("S13_AGAIN", "")
if how == "fresh":
    for k in [k for k in sys.modules if k == "pythscribe" or k.startswith("pythscribe.")]:
        del sys.modules[k]
    from pythscribe.data import engine as E2, remote as R2

    assert R2 is not R and R2._SealHookLive is not R._SealHookLive
    rows["second"] = copy_rows(R2, E2)
elif how == "reload":
    R2 = importlib.reload(R)
    rows["second"] = copy_rows(R2, E)
print("S13" + json.dumps(rows))
"""

# the plants of the paired controls (anchor, replacement)
ANY_COPY_ANSWERS = [("        if obj is _HOOK_PROBE:\n", "        if type(obj).__name__ == \"_HookProbe\":\n")]
PRIVATE_EVENT = [
    ("        _SET_CLASS(_HOOK_PROBE, object)\n", "        sys.audit(\"pythscribe.data.remote.seal_confirm\")\n"),
    ("        if obj is _HOOK_PROBE:\n            raise _SealHookLive()\n",
     "        if obj is _HOOK_PROBE:\n            raise _SealHookLive()\n"
     "    elif event == \"pythscribe.data.remote.seal_confirm\":\n        raise _SealHookLive()\n"),
]
SWAP_REFUSED = "TypeError: __class__ assignment only supported for mutable types or ModuleType subclasses"
SHIPMENT_REFUSED = "RuntimeError: engine=wasm: a Shipment cannot be built in this process"


def run_child(policy: str = "", again: str = "", plant=None) -> dict:
    env = os.environ | dict(PYTHONPATH=os.pathsep.join([HERE, os.getcwd(), os.environ.get("PYTHONPATH", "")]),
                            S13_POLICY=policy, S13_AGAIN=again, S13_NAMESPACES=",".join(CPYTHON_NAMESPACES),
                            S13_PLANT=json.dumps(plant or []))
    p = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True, env=env, timeout=300)
    got = next((json.loads(ln[3:]) for ln in p.stdout.splitlines() if ln.startswith("S13{")), None)
    assert p.returncode == 0 and got is not None, (p.returncode, p.stdout[-1500:], p.stderr[-3000:])
    return got


def sealed_problems(row: dict, mode: str) -> list[str]:
    """A sealed copy: the expected mode, a shipment answers 2, the raw `__class__` swap refused."""
    bad = []
    if row["mode"] != mode:
        bad.append(f"mode {row['mode']} != {mode} (why {row['why']})")
    if row["answer"] != ["ok", 2]:
        bad.append(f"answer {row['answer']}")
    if row["swap"] != ["raise", SWAP_REFUSED]:
        bad.append(f"swap {row['swap']}")
    return bad


def refused_problems(row: dict, cause: str) -> list[str]:
    """A refused copy: no shipment is built (the named error), and the reason names `cause`."""
    bad = []
    if row["mode"] != "refused":
        bad.append(f"mode {row['mode']} != refused")
    if cause not in (row["why"] or ""):
        bad.append(f"why {row['why']!r} does not name {cause!r}")
    for k in ("answer", "swap"):
        if row[k][0] != "raise" or not row[k][1].startswith(SHIPMENT_REFUSED):
            bad.append(f"{k} {row[k]}")
    return bad


AUDIT = "ctypes.cdata"  # a `ctypes` address-access denial: the flag cannot be confirmed, the audit seal is used


def n1_problems(rows: dict, mode: str) -> list[str]:
    return [f"first: {b}" for b in sealed_problems(rows["first"], mode)] + \
           [f"second: {b}" for b in sealed_problems(rows["second"], mode)]


@pytest.mark.parametrize("again", ["fresh", "reload"])
def test_673_n1_a_second_import_in_audit_mode_seals(again):
    rows = run_child(AUDIT, again)
    assert n1_problems(rows, "audit") == [], rows


@pytest.mark.parametrize("again", ["fresh", "reload"])
def test_673_n1_a_second_import_in_this_builds_own_mode_seals(again):
    """No policy: both copies take the interpreter's own mode (the flag on a verified build; the child's, which a
    pytest plugin in this process does not change), unchanged by #673."""
    rows = run_child("", again)
    mode = rows["first"]["mode"]
    assert mode in ("flag", "audit"), rows
    assert n1_problems(rows, mode) == [], rows


def test_673_n3_an_earlier_allow_list_hook_still_seals_by_audit():
    rows = run_child(f"allow-list,{AUDIT}")
    assert sealed_problems(rows["first"], "audit") == [], rows


def test_673_n3_an_earlier_hook_refusing_the_guarded_event_is_refused_with_its_cause():
    """The one remaining cause: the guarded event never reaches our hook (an earlier hook refusing every `__class__`
    assignment of pythscribe's objects; a policy refusing `object.__setattr__` outright cannot import the standard
    library). Fail-closed (owner decision 2026-12-09: the loud refusal stays where neither seal is confirmed)."""
    rows = run_child(f"class-swap-of-pythscribe,{AUDIT}")
    assert refused_problems(rows["first"], "an earlier audit hook refused object.__setattr__") == [], rows


def test_673_a_vetoed_hook_is_refused_with_its_cause():
    rows = run_child(f"sys.addaudithook,{AUDIT}")
    assert refused_problems(rows["first"], "an installed audit hook vetoed it") == [], rows


def test_673_an_earlier_hook_refusing_the_probe_with_a_type_error_is_refused_with_its_text():
    rows = run_child(f"typeerror-on-probe,{AUDIT}")
    assert refused_problems(rows["first"], "audit hook unconfirmed: TypeError: probe refused by policy") == [], rows


# #681: an audit hook's exception whose text cannot be formatted; the import still succeeds and names the class
UNFORMATTED = "<exception str() failed>"
# the guard removed: the module formats the hook's exception with `str` again
NO_GUARD = [("from .._exc_text import exc_str as _exc_str\n", "_exc_str = str\n")]


@pytest.mark.parametrize("policy,cause", [
    ("unformattable-on-probe", f"an earlier audit hook refused object.__setattr__: ValueError: {UNFORMATTED}"),
    ("unformattable-typeerror-on-probe", f"audit hook unconfirmed: TypeError: {UNFORMATTED}")])
def test_681_an_unformattable_hook_refusal_imports_refused(policy, cause):
    """docs/known-limitations.md: the import succeeds in refused mode and a Shipment's construction raises."""
    rows = run_child(f"{policy},{AUDIT}")
    assert refused_problems(rows["first"], cause) == [], rows


def test_681_an_unformattable_flag_refusal_still_seals_by_audit():
    rows = run_child("unformattable-cdata")
    assert sealed_problems(rows["first"], "audit") == [], rows
    assert rows["first"]["why"] == f"PermissionError: {UNFORMATTED}", rows


@pytest.mark.parametrize("policy", ["unformattable-on-probe,ctypes.cdata", "unformattable-typeerror-on-probe,ctypes.cdata",
                                    "unformattable-cdata"])
def test_control_681_the_guard_removed_fails_the_import(policy):
    with pytest.raises(AssertionError, match=r"the limit \(4300 digits\) for integer string conversion"):
        run_child(policy, "", NO_GUARD)


def test_681_exc_str_falls_back_only_when_str_raises():
    from pythscribe._exc_text import exc_str

    class Unprintable(Exception):
        def __str__(self):
            raise RuntimeError("no text")

    class Interrupting(Exception):
        def __str__(self):
            raise KeyboardInterrupt

    assert exc_str(ValueError("plain")) == "plain"
    assert exc_str(ValueError()) == ""
    assert exc_str(ValueError(10 ** 5000)) == UNFORMATTED
    assert exc_str(Unprintable()) == UNFORMATTED
    with pytest.raises(KeyboardInterrupt):
        exc_str(Interrupting())


def test_673_a_probe_write_that_lands_is_unconfirmed(monkeypatch):
    """Defensive arm (CPython never lets the probe's `__class__` assignment to `object` land): a write that returns
    is not a confirmation."""
    from pythscribe.data import remote as R

    monkeypatch.setattr(R, "_SET_CLASS", lambda obj, cls: None)
    assert R._audit_hook_unconfirmed() == "audit hook unconfirmed: the probe's __class__ assignment was not refused"


def test_673_the_hook_decides_each_event_shape():
    """`_seal_audit` called directly (CPython runs audit hooks with tracing paused, so the rows above cannot show its
    branches to a coverage tool): every shape of event it is handed, and what it answers."""
    from pythscribe.data import engine as E, remote as R

    u = R.Shipment(abs).udf

    def answer(event, args):
        try:
            R._seal_audit(event, args)
            return None
        except BaseException as e:  # noqa: BLE001
            return type(e).__name__

    other = object()
    assert answer("object.__setattr__", (type(u), "fallback", "raise")) is not None  # a sealed class: refused
    assert answer("object.__delattr__", (type(u), "fallback")) is not None
    assert answer("object.__setattr__", (u, "__class__", E.WasmUdf)) == "TypeError"  # a sealed class's instance
    assert answer("object.__setattr__", (u, "fallback", "raise")) is None  # (its own `__setattr__` refuses that)
    assert answer("object.__setattr__", (R._HOOK_PROBE, "__class__", object)) == "_SealHookLive"
    assert answer("object.__delattr__", (R._HOOK_PROBE, "__class__")) == "_SealHookLive"
    assert answer("object.__setattr__", (other, "__class__", object)) is None  # not ours
    assert answer("object.__setattr__", (u,)) is None  # (a malformed event: too few arguments)
    assert answer("pythscribe.data.remote.seal_confirm", ()) is None  # the earlier private event: gone
    assert answer("open", ("f", "r", 0)) is None


def test_673_a_sealed_instance_class_swap_is_refused_by_the_hook():
    from pythscribe.data import remote as R

    class Plain:
        pass

    x = Plain()
    ids = R._SEALED_IDS
    try:
        R._SEALED_IDS = ids | {id(Plain)}
        with pytest.raises(TypeError, match="__class__ assignment only supported"):
            R._seal_audit("object.__setattr__", (x, "__class__", object))
        assert R._seal_audit("object.__setattr__", (x, "name", 1)) is None  # (only `__class__` of an instance)
    finally:
        R._SEALED_IDS = ids


# ------------------------------------------------------------------------------------------------ paired controls
def test_control_673_the_first_copys_hook_answering_any_copy_is_red_on_n1():
    """The confirmation matched by class object again: the first copy's hook answers the second copy's probe (a
    module-independent marker) with its own `_SealHookLive`, which the second copy's `except` does not match."""
    rows = run_child(AUDIT, "fresh", ANY_COPY_ANSWERS)
    assert sealed_problems(rows["first"], "audit") == []
    assert n1_problems(rows, "audit"), rows
    assert "audit hook unconfirmed" in rows["second"]["why"], rows


@pytest.mark.parametrize("row", ["n1", "n3"])
def test_control_673_the_private_event_confirmation_is_red(row):
    """The earlier confirmation (a private event, answered by any copy's hook, refused by an allow-list) planted back."""
    if row == "n1":
        rows = run_child(AUDIT, "fresh", PRIVATE_EVENT)
        assert n1_problems(rows, "audit"), rows
    else:
        rows = run_child(f"allow-list,{AUDIT}", "", PRIVATE_EVENT)
        assert sealed_problems(rows["first"], "audit"), rows


def test_control_673_a_plant_whose_anchor_moved_fails_the_child():
    with pytest.raises(AssertionError, match="plant anchor"):
        run_child(AUDIT, "", [("this anchor is in no source\n", "")])


# ------------------------------------------------- #674 N4: what docs/known-limitations.md says about the seal, pinned
# (the #638 paragraph): which raw class-level setters each mode accepts, and which BaseException hooks stop the import
SETTERS_CHILD = r"""
import json, os, sys

def hook(event, args):
    if os.environ.get("N4_AUDIT") == "1" and event == "ctypes.cdata":
        raise PermissionError("raw address access denied")

sys.addaudithook(hook)
from pythscribe.data import remote as R

cls, res = R.WorkerUdf, []
for name, d in sorted(vars(type).items()):
    if not hasattr(d, "__set__") or name in ("__dict__", "__weakref__"):
        continue
    for how in ("set", "delete"):
        val = {"__abstractmethods__": frozenset(), "__annotations__": {}, "__annotate__": None}.get(name)
        if val is None and name not in ("__annotate__",):
            try:
                val = d.__get__(cls, type)
            except Exception:  # noqa: BLE001
                val = None
        try:
            d.__set__(cls, val) if how == "set" else d.__delete__(cls)
            res.append(f"{name}.{how}")
        except Exception:  # noqa: BLE001
            pass
print("N4" + json.dumps({"mode": R._SEAL_MODE, "accepted": res, "answer": R.Shipment(abs).udf.python_fn(-2)}))
"""

KILL_CHILD = r"""
import os, sys

class Kill(BaseException):
    pass

KILL = os.environ["N4_KILL"]

def hook(event, args):
    if event == "ctypes.cdata" and KILL != "ctypes.cdata":
        raise PermissionError("raw address access denied")  # (the audit seal is used)
    if event == KILL or (KILL == "confirmation" and event == "object.__setattr__"
                         and type(args[0]).__name__ == "_HookProbe"):
        raise Kill(event)

sys.addaudithook(hook)
try:
    from pythscribe.data import remote
except Kill as e:
    print(f"N4 stopped: {e}")
else:
    print(f"N4 imported: {remote._SEAL_MODE}")
"""

# the documented sets, read from docs/known-limitations.md (the #638 paragraph), so the rows pin the shipped text
DOCS = os.path.join(HERE, os.pardir, os.pardir, os.pardir, "docs", "known-limitations.md")
_RAW = re.compile(r"raw `(__\w+__)` (setter and deleter|setter|deleter)(?: \(Python (\d+)\.(\d+)\))?")


def _docs_text() -> str:
    with open(DOCS, encoding="utf-8") as fh:
        return " ".join(fh.read().split())


def _raw_setters(segment: str) -> set:
    out = set()
    for name, what, major, minor in _RAW.findall(segment):
        if major and sys.version_info[:2] < (int(major), int(minor)):
            continue
        out |= {f"{name}.{h}" for h in ("set", "delete") if (h == "set" and "setter" in what)
                or (h == "delete" and "deleter" in what)}
    return out


def documented_sets(text: str) -> dict:
    """{mode: the raw setters the docs say it does not refuse}: the sentence from "In both modes" names both modes'
    setters, the clause from "in the audit-hook mode" up to "none of them" names the audit mode's extra ones."""
    i = text.index("In both modes the raw")
    j = text.index("in the audit-hook mode", i)
    k = text.index("none of them", j)
    both = _raw_setters(text[i:j])
    return {"flag": both, "audit": both | _raw_setters(text[j:k])}


def documented_stops(text: str) -> str:
    """The sentence that says where a `BaseException` from an audit hook stops the import."""
    i = text.index("An audit hook that raises a `BaseException`")
    return text[i:text.index(". ", i)]


STOP_PHRASE = {"ctypes.cdata": "on `ctypes` address access", "sys.addaudithook": "on `sys.addaudithook`",
               "confirmation": "`object.__setattr__` event", "pythscribe.data.remote.seal_confirm": "seal_confirm"}


def _n4_child(src: str, **env) -> str:
    e = os.environ | dict(PYTHONPATH=os.pathsep.join([HERE, os.getcwd(), os.environ.get("PYTHONPATH", "")]), **env)
    p = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True, env=e, timeout=300)
    out = [ln[2:].strip() for ln in p.stdout.splitlines() if ln.startswith("N4")]
    assert p.returncode == 0 and out, (p.returncode, p.stdout[-800:], p.stderr[-2000:])
    return out[-1]


def accepted_problems(mode: str, accepted: set, documented: dict) -> list[str]:
    want = documented.get(mode)
    if want is None:
        return [f"no documented set for {mode}"]
    return [f"accepted, not documented: {sorted(accepted - want)}"] * bool(accepted - want) + \
           [f"documented, refused: {sorted(want - accepted)}"] * bool(want - accepted)


@pytest.mark.parametrize("audit", ["0", "1"])
def test_674_n4_the_raw_setters_each_mode_accepts_are_the_documented_ones(audit):
    got = json.loads(_n4_child(SETTERS_CHILD, N4_AUDIT=audit))
    assert got["answer"] == 2 and (audit == "0" or got["mode"] == "audit"), got
    assert accepted_problems(got["mode"], set(got["accepted"]), documented_sets(_docs_text())) == [], got


@pytest.mark.parametrize("drop", ["__annotations__.set", "__annotate__.set", "__abstractmethods__.delete"])
def test_control_674_n4_a_documented_set_missing_an_accepted_setter_is_red(drop):
    audit = set(documented_sets(_docs_text())["audit"]) | {"__annotate__.set"}
    assert accepted_problems("audit", audit, {"audit": audit - {drop}})


@pytest.mark.parametrize("kill,want", [("ctypes.cdata", "stopped: ctypes.cdata"),
                                       ("sys.addaudithook", "stopped: sys.addaudithook"),
                                       ("confirmation", "stopped: object.__setattr__"),
                                       ("pythscribe.data.remote.seal_confirm", "imported: audit")])
def test_674_n4_a_base_exception_hook_stops_the_import_where_documented(kill, want):
    """A hook raising a BaseException (not an Exception) on `ctypes` address access, or, with the audit seal in use,
    on `sys.addaudithook` or on the confirming `object.__setattr__` event, stops the import; the earlier private event
    no longer exists, so a hook killing it changes nothing. The docs' sentence names exactly the stopping events."""
    assert _n4_child(KILL_CHILD, N4_KILL=kill) == want
    assert (STOP_PHRASE[kill] in documented_stops(_docs_text())) == want.startswith("stopped"), documented_stops(
        _docs_text())


@pytest.mark.parametrize("old,new,mode", [
    ("raw `__annotations__` setter and deleter", "raw `__annotations__` setter", "audit"),
    ("In both modes the raw `__abstractmethods__` setter and deleter", "In both modes the raw `__abstractmethods__` setter",
     "flag"),
    ("the raw `__annotate__` setter (Python 3.14)", "the raw `__annotate__` setter (Python 3.99)", "audit")])
def test_control_674_n4_docs_missing_an_accepted_setter_are_red(old, new, mode):
    """The docs parser is live: the shipped text with one accepted setter dropped is RED against the accepted set the
    shipped text documents (on 3.10-3.13 the `__annotate__` plant changes nothing, since that setter is 3.14's)."""
    text = _docs_text()
    assert text.count(old) == 1, old
    shipped, planted = documented_sets(text)[mode], documented_sets(text.replace(old, new))[mode]
    want_red = not (sys.version_info < (3, 14) and "__annotate__" in old)
    assert bool(accepted_problems(mode, shipped, {mode: planted})) == want_red, (shipped, planted)


def test_control_674_n4_docs_dropping_a_stopping_event_is_red():
    text = _docs_text()
    old = "on `sys.addaudithook` or on that"
    assert text.count(old) == 1
    assert STOP_PHRASE["sys.addaudithook"] not in documented_stops(text.replace(old, "on that"))
