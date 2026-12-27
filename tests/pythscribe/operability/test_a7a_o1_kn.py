"""A.7a O1: KN × {SS, GS} × W1-W4 through the ONE runner (class 1 rows), plus the O1 hard rows and controls:
V-M1 (knobs, fresh process each), V-M2 (sha from the instantiated bytes), V-E1 controls, V-W2 (UD-6/UD-8), V-F1
(state-dict witness), node-free (I7 leg)."""
from __future__ import annotations

from _a7a_fixtures import _no_jit_by_default  # noqa: F401  (fixtures; also puts this dir on sys.path)

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from _jit_cache import child_env, new_jit_cache  # noqa: E402 -- THE JIT cache root authority (+ the child env)

import kn_kernels as K
import a7a_matrix as M
import a7a_workflows as W
from a7a_matrix import Call, outcome, run_matrix
from pythscribe import decorators as dec
from pythscribe.decorators import binding_of

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("A7A_EVIDENCE_OUT", "")) if os.environ.get("A7A_EVIDENCE_OUT") else None


def want_key(b):
    from pythscribe._pin import COMPILER_VERSION
    from pythscribe.build.optimizer import resolve_wasm_opt
    return (b.source_sha256, COMPILER_VERSION, resolve_wasm_opt().id)


def want_sha(b):
    return M.sha256_file(b.artifact.wasm) if b.artifact is not None else None


def _calls(log):
    out = []
    for name, args, o, rec in log:
        b = binding_of(getattr(K, name))
        out.append(Call(args, o, outcome(b.python_fn, *args), rec, want_key(b), want_sha(b),
                        kernel_id=f"{b.python_fn.__module__}.{b.qualname}"))
    return out


_W1_REF: dict = {}


def _tuple(o, rec):
    return (o, {k: v for k, v in (rec or {}).items() if k != "compile_delta"})


def kn_evaluator(host, wf, runner=None):
    def ev():
        if wf in ("W2", "W3"):
            try:
                import langgraph  # noqa: F401
            except ImportError:
                raise M.MissingDependency("langgraph is not installed in this environment (env gap; I4/I5 on W2/W3 not evaluated)")
        if runner is None:
            res, log = W.run_in_host(host, wf)
        else:
            log = []
            res = runner(W.kernel_table(), log)
        calls, reds = _calls(log), []
        if wf == "W1":
            for name, args, o, rec in log:
                _W1_REF[(name, repr(args))] = _tuple(o, rec)
        else:  # I4: the (value, record) tuple equals W1's for the same (kernel, input)
            for name, args, o, rec in log:
                ref = _W1_REF.get((name, repr(args)))
                if ref is not None and ref != _tuple(o, rec):
                    reds.append(f"I4 {name}{args}: {_tuple(o, rec)} != W1 {ref}")
        if wf in ("W3", "W4"):  # I5: the real effect, against the undecorated oracle run
            ores = W.RUNNERS[wf](W.oracle_table(), [])
            if res["state"] != ores["state"] or res["store"] != ores["store"]:
                reds.append(f"I5 effect differs: {res['store']} vs oracle {ores['store']}")
            n_wasm = sum(1 for c in calls if c.rec and c.rec["lane"] == "wasm")
            n_exp = sum(W.KERNEL_STEPS.get(s, 0) for s in res["steps"])
            if n_wasm != n_exp:
                reds.append(f"I5 wasm-lane calls {n_wasm} != kernel-calling step calls {n_exp}")
        return calls, reds
    return ev


def live_evaluators():
    ev = {}
    for host in ("SS", "GS"):
        for wf in ("W1", "W2", "W3", "W4"):  # W1 first per host: it seeds the I4 reference
            ev[(host, "none", wf, "KN")] = kn_evaluator(host, wf)
    return ev


def node_free() -> bool:
    return shutil.which("node") is None


# ------------------------------------------------------------------------------------------------ the live run
def test_o1_live_matrix_run(monkeypatch, tmp_path):
    fake = tmp_path / "fakebin"; fake.mkdir()
    (fake / "node.exe").write_bytes(b""); (fake / "node").write_text("#!/bin/sh\n"); os.chmod(fake / "node", 0o755)
    monkeypatch.setenv("PATH", str(fake) + os.pathsep + os.environ["PATH"])
    assert not node_free()  # the node-free check is RED first (I7)
    monkeypatch.setenv("PATH", os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep)
                                               if p != str(fake) and not (Path(p) / "node.exe").exists() and not (Path(p) / "node").exists()))
    assert node_free()
    out = OUT or tmp_path / "a7a_rows.jsonl"
    res = run_matrix(M.TABLE, live_evaluators(), out=out)
    for r in res.rows:
        if r["kind"] == "verdict":
            print("A7A-ROW", r["cell"], r["effective"], r["verdict"], json.dumps(r["detail"])[:300])
    assert res.exit_code == 0, res.hard  # class 2 only (UD-7 silent mismatch, integrity, totality)


# ------------------------------------------------------------------------------------------------ V-E1 controls
def test_v_e1_controls_run_python_node_and_extra_store_write():  # V-E1 controls (fixture runs)
    def w4_runpy(kt, log):
        kt = dict(kt, per_unit=binding_of(K.per_unit).run_python)  # one call routed to the Python body
        return W.run_w4(kt, log)
    res = run_matrix(M.TABLE, {("SS", "none", "W4", "KN"): kn_evaluator("SS", "W4", runner=w4_runpy)})
    v = [r for r in res.rows if r["kind"] == "verdict"][0]
    assert v["verdict"] == "RED" and res.exit_code == 0

    def w4_extra_write(kt, log):
        r = W.run_w4(kt, log)
        r["store"] = r["store"] + [{"slot": -1, "total": 0.0}]
        return r
    res = run_matrix(M.TABLE, {("SS", "none", "W4", "KN"): kn_evaluator("SS", "W4", runner=w4_extra_write)})
    assert [r for r in res.rows if r["kind"] == "verdict"][0]["verdict"] == "RED"


# ------------------------------------------------------------------------------------------------ V-M2 sha leg
def test_v_m2_module_sha_is_from_the_instantiated_bytes(monkeypatch):  # V-M2 (H) + its mutant producer
    from pythscribe import runtime
    seen = {}
    orig = runtime.ServerKernel.__init__

    def spy(self, wasm_bytes, **kw):
        wasm_bytes = wasm_bytes + b"\x00\x05\x04a7ax"  # test-only: substitute other (valid) bytes at instantiation
        seen["sha"] = hashlib.sha256(wasm_bytes).hexdigest()
        return orig(self, wasm_bytes, **kw)
    monkeypatch.setattr(runtime.ServerKernel, "__init__", spy)
    b = binding_of(K.tax_total)
    b.mode, b.server = "fallback", None
    dec.resolve_mode(b, "auto") if b.artifact is not None else K.tax_total(1.0, 0.1)
    K.tax_total(2.0, 0.5)
    rec = dec.last_record()
    assert rec["lane"] == "wasm" and rec["module_sha256"] == seen["sha"]
    # mutant producer: the sha the call captures is COPIED from the on-disk artifact, not hashed from the bytes
    # the called kernel instantiated
    monkeypatch.setattr(b.server, "wasm_sha256", M.sha256_file(b.artifact.wasm))
    K.tax_total(2.0, 0.5)
    assert dec.last_record()["module_sha256"] != seen["sha"]  # the recomputation check goes RED


# ------------------------------------------------------------------------------------------------ fresh-process knobs
PROBE = r"""
import json, logging, sys
sys.path.insert(0, {here!r})
logs = []
class H(logging.Handler):
    def emit(self, r): logs.append((r.levelname, r.getMessage()))
lg = logging.getLogger("pythscribe"); lg.addHandler(H()); lg.setLevel(logging.INFO)
import kn_kernels as K
from pythscribe.decorators import last_record
for _ in range(3): K.price_cents(1250, 3, 10)
print("A7A-PROBE" + json.dumps({{"rec": last_record(), "logs": logs}}))
"""


def _probe(env_extra: dict, tmp_path) -> dict:
    env = child_env(new_jit_cache(), **env_extra)  # review r1 S2: the child imports THIS checkout
    p = subprocess.run([sys.executable, "-c", PROBE.format(here=str(HERE))], env=env, capture_output=True, text=True, timeout=300)
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("A7A-PROBE")]
    assert line, p.stderr[-2000:]
    return json.loads(line[0][len("A7A-PROBE"):])


@pytest.mark.parametrize("knob,reason", [({"PYTHSCRIBE_MODE": "fallback"}, "opt-out-mode-fallback"),
                                         ({"PYTHSCRIBE_DISABLE_ARTIFACTS": "1"}, "opt-out-artifacts-disabled"),
                                         ({"PYTHSCRIBE_NO_JIT": "1"}, "opt-out-no-jit")])
def test_v_m1_knobs_turn_the_verdict_red_and_v_w2_opt_outs_log_info_only(knob, reason, tmp_path):  # V-M1 control + V-W2 opt-outs
    got = _probe(knob, tmp_path)
    rec = got["rec"]
    b = binding_of(K.price_cents)
    assert M.record_red(rec, want_key(b), None) is not None  # identical values, Python body: the verdict is RED
    assert rec["lane"] == "python-fallback" and rec["reason"] == reason and rec["python_body_delta"] == 1
    assert not [m for lv, m in got["logs"] if lv == "WARNING" and "[reason=" in m]
    assert len([m for lv, m in got["logs"] if lv == "INFO" and f"[reason={reason}]" in m]) == 1


def test_v_m1_default_process_resolves_to_wasm(tmp_path):  # the V-M1 SPOT (paired with the knob controls above)
    got = _probe({}, tmp_path)
    b = binding_of(K.price_cents)
    assert M.record_red(got["rec"], want_key(b), None) is None, got


# ------------------------------------------------------------------------------------------------ V-W2 / V-F1
def _coded_warnings(caplog, name):
    return [r for r in caplog.records if r.levelno == logging.WARNING and f"`{name}`" in r.getMessage() and "[reason=" in r.getMessage()]


def test_v_w2_and_v_f1_state_dict_kernel_warns_once_with_its_code(caplog):  # V-W2 (H) + V-F1 state-dict witness
    caplog.set_level(logging.INFO, logger="pythscribe")
    import state_ref
    for _ in range(3):
        assert state_ref.price_from_state({"base": 2}) == 2.0
    ts = [threading.Thread(target=state_ref.price_from_state, args=({"base": 1},)) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    w = _coded_warnings(caplog, "price_from_state")
    assert len(w) == 1 and "[reason=not-compilable]" in w[0].getMessage(), [r.getMessage() for r in w]
    rec = dec.last_record()
    assert rec["lane"] == "python-fallback" and rec["reason"] == "not-compilable" and rec["python_body_delta"] == 1


def _fresh_binding(tmp_path, name, body, mode=None):
    src = tmp_path / f"{name}_{abs(hash(body)) % 10**8}.py"
    deco = "@wasm" if mode is None else f'@wasm(mode="{mode}")'
    src.write_text(f"from pythscribe import wasm\n\n\n{deco}\ndef {name}(state: dict) -> float:\n    {body}\n", encoding="utf-8")
    import importlib.util
    spec = importlib.util.spec_from_file_location(src.stem, src)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return getattr(mod, name)


def test_v_w2_strict_switch_and_key_controls(tmp_path, caplog):  # V-W2 controls
    caplog.set_level(logging.INFO, logger="pythscribe")
    with pytest.raises(dec.ModeError):
        _fresh_binding(tmp_path, "strict_k", "return 1.0", mode="server")  # mode="server" is fatal, never a fallback
    a = _fresh_binding(tmp_path, "same_name", "return state['a'] * 1.0")
    c = _fresh_binding(tmp_path, "same_name", "return state['b'] * 2.0")
    a({"a": 1}); c({"b": 1})
    assert len(_coded_warnings(caplog, "same_name")) == 2  # a name-keyed guard would silence the second (control)
    # a later DIFFERENT reason for the same source warns again
    b = binding_of(a)
    dec._set_fallback(b, "no-wasmtime"); a({"a": 1})
    assert len(_coded_warnings(caplog, "same_name")) == 3


def test_v_w2_controls_each_mutant_goes_red(monkeypatch, tmp_path, caplog):  # V-W2 paired controls
    caplog.set_level(logging.INFO, logger="pythscribe")
    orig = dec._note_fallback
    # (1) the warning demoted to INFO: no coded WARNING -> the V-W2 count check is RED
    monkeypatch.setattr(dec.log, "warning", dec.log.info)
    f = _fresh_binding(tmp_path, "demoted_k", "return 3.0"); f({})
    assert len(_coded_warnings(caplog, "demoted_k")) == 0
    monkeypatch.undo(); caplog.clear(); caplog.set_level(logging.INFO, logger="pythscribe")
    # (2) per-call warning (BOTH once-guards removed: the process key set and the binding's check-once
    # `_noted`): 3 calls -> 3 warnings, the "exactly one" check is RED
    monkeypatch.setattr(dec, "_FALLBACK_NOTED", type("S", (), {"__contains__": lambda s, k: False, "add": lambda s, k: None})())

    def forgetful(b, _orig=dec._note_fallback):
        _orig(b)
        b._noted = dec._UNNOTED
    monkeypatch.setattr(dec, "_note_fallback", forgetful)
    f = _fresh_binding(tmp_path, "percall_k", "return 4.0"); [f({}) for _ in range(3)]
    assert len(_coded_warnings(caplog, "percall_k")) == 3
    # (2b) the process key set alone removed: the binding's check-once still holds ONE binding to one warning,
    # but a second binding of the SAME source (a Streamlit rerun re-imports the script) warns again: RED
    monkeypatch.undo(); caplog.clear(); caplog.set_level(logging.INFO, logger="pythscribe")
    monkeypatch.setattr(dec, "_FALLBACK_NOTED", type("S", (), {"__contains__": lambda s, k: False, "add": lambda s, k: None})())
    f1 = _fresh_binding(tmp_path, "rerun_k", "return 6.0"); [f1({}) for _ in range(3)]
    assert len(_coded_warnings(caplog, "rerun_k")) == 1
    f2 = _fresh_binding(tmp_path, "rerun_k", "return 6.0"); f2({})  # same source, new binding
    assert len(_coded_warnings(caplog, "rerun_k")) == 2
    monkeypatch.undo(); caplog.clear(); caplog.set_level(logging.INFO, logger="pythscribe")
    f3 = _fresh_binding(tmp_path, "rerun_k", "return 6.0"); f3({})  # the real key set: first sight warns once ...
    f4 = _fresh_binding(tmp_path, "rerun_k", "return 6.0"); f4({})  # ... and a rerun's new binding stays silent
    assert len(_coded_warnings(caplog, "rerun_k")) == 1
    monkeypatch.undo(); caplog.clear(); caplog.set_level(logging.INFO, logger="pythscribe")
    # (3) an opt-out routed through the WARNING path: the NO_JIT branch with the reason field left unset
    monkeypatch.setattr(dec, "_set_fallback", lambda b, r: None if r == "opt-out-no-jit" else setattr(b, "fallback_reason", r))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    f = _fresh_binding(tmp_path, "nojit_k", "return 5.0"); f({})
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "`nojit_k`" in r.getMessage()]  # warns: RED
    assert orig is dec._note_fallback


# ------------------------------------------------------------------------------------------------ B3 (live witness)
def test_b3_pre_marshal_raise_on_a_bound_server_kernel_makes_no_false_record():  # V-M2 control (producer side)
    K.price_cents(1250, 3, 10)  # compile-on-first-call binds the server path
    b = binding_of(K.price_cents)
    assert b.mode == "server", (b.mode, b.mode_reason)
    assert dec.last_record()["lane"] == "wasm"
    with dec.observe_records() as recs:
        with pytest.raises(TypeError):
            K.price_cents(1, 2)  # arity: `bind_positional` raises before the lane is entered
    assert dec.last_record() is None and recs == []  # no record, and never the previous call's (S5)
    # the pre-fix producer's record for this call (`python-fallback`, body delta 0) fails V-M2 self-consistency:
    # that is the class-2 inversion of a loud user error this witness pins away
    assert M.record_inconsistent(dict(dec._resolution_record((b._wref, False, 0, 0, b.fallback_reason, None))))
    K.price_cents(1250, 3, 10)
    assert dec.last_record()["lane"] == "wasm"  # the next good call records normally


# ------------------------------------------------------------------------------------------------ S6 (no-wasmtime once)
def test_s6_no_wasmtime_warns_once_per_kernel_not_twice(monkeypatch, tmp_path, caplog):
    from conftest import REPO as R, gate, import_module_from
    from pythscribe import runtime as rt
    uc = R / "examples" / "wasm-use-cases"
    gate((uc / "__pythscribe__" / "edit_distance" / "manifest.json").is_file(), "use-case artifacts not built")
    d = tmp_path / "art"; d.mkdir()
    shutil.copy(uc / "kernels.py", d / "kernels.py"); shutil.copytree(uc / "__pythscribe__", d / "__pythscribe__")
    monkeypatch.setattr(rt, "wasmtime_available", lambda: False)
    monkeypatch.setattr(dec, "_warned_no_runtime", False)
    caplog.set_level(logging.INFO, logger="pythscribe")
    m = import_module_from(d / "kernels.py", "a7a_s6_kernels")
    first = binding_of(m.edit_distance)
    assert first.mode == "browser" and first.fallback_reason == "no-wasmtime"
    nw = lambda name: [r for r in caplog.records if r.levelno == logging.WARNING and f"`{name}`" in r.getMessage()]
    assert len(nw("edit_distance")) == 1 and "[reason=no-wasmtime]" in nw("edit_distance")[0].getMessage()
    m.edit_distance([1, 2], [1, 3], [0, 0, 0], [0, 0, 0])
    assert len(nw("edit_distance")) == 1  # S6: the first call adds no second WARNING
    assert nw("sum_squares") == []
    for _ in range(3):
        m.sum_squares([1.0, 2.0])
    assert len(nw("sum_squares")) == 1 and "[reason=no-wasmtime]" in nw("sum_squares")[0].getMessage()  # I6: once each
    # paired control: the pre-S6 runtime warning (it does not claim the kernel's once-key) -> two WARNINGs
    caplog.clear()
    monkeypatch.setattr(dec, "_warned_no_runtime", False)
    monkeypatch.setattr(dec, "_FALLBACK_NOTED", set())
    m2 = import_module_from(d / "kernels.py", "a7a_s6_kernels_ctl")
    b2 = binding_of(m2.edit_distance)
    dec._FALLBACK_NOTED.discard(dec._fallback_key(b2, "no-wasmtime")); b2._noted = dec._UNNOTED  # the mutant
    m2.edit_distance([1, 2], [1, 3], [0, 0, 0], [0, 0, 0])
    assert len(nw("edit_distance")) == 2


# ------------------------------------------------------------------------------------------------ B1 perf control (T8)
def _decorator_frames_per_call(fn, args, n=50) -> float:
    target = os.path.normcase(dec.__file__)
    cnt = [0]

    def prof(frame, event, arg):
        if event == "call" and os.path.normcase(frame.f_code.co_filename) == target and not frame.f_code.co_name.startswith("<"):
            cnt[0] += 1
    sys.setprofile(prof)
    try:
        for _ in range(n):
            fn(*args)
    finally:
        sys.setprofile(None)
    return cnt[0] / n


class _StubServer:
    wasm_sha256 = "ab" * 32

    def call(self, name, types, pos, read_back=None, return_type=None, fuel=None, frozen=None):  # #493a M2 `frozen`; spine 2.7a: read_back=None
        return type("R", (), {"value": 0})()


def test_b1_per_call_python_work_is_counted_and_capped(tmp_path, monkeypatch):  # B1 paired perf control (count, don't time)
    fb = _fresh_binding(tmp_path, "perf_fb", "return 1.0", mode="fallback")
    fb({})  # first call: the once-only paths (jit attempt, the INFO note) are out of the count
    sv = _fresh_binding(tmp_path, "perf_sv", "return 1.0", mode="fallback")
    b = binding_of(sv)
    b._jit_attempted, b.server, b.mode = True, _StubServer(), "server"
    sv({})
    # main 98df95a7 runs exactly wrapper -> run_python -> record_call (fallback) and wrapper -> run_server ->
    # record_server_call (server) in decorators.py; the check-once producer adds NO Python call per kernel call
    assert _decorator_frames_per_call(fb, ({},)) <= 3
    assert _decorator_frames_per_call(sv, ({},)) <= 3
    assert dec.last_record()["lane"] == "wasm"  # the record is still there, materialized on demand
    # planted per-call record work: a registered sink makes every call build the record dict -> over the cap (RED)
    with dec.observe_records():
        assert _decorator_frames_per_call(fb, ({},)) > 3 and _decorator_frames_per_call(sv, ({},)) > 3


# ------------------------------------------------------------------------------------------------ V-I1 (I1)
def identity_errors(fn) -> list:
    """V-I1 identity: the kernel is THE definition in kn_kernels (module, qualname, code file), not a copy."""
    b = binding_of(fn)
    errs = []
    if b.python_fn.__module__ != K.__name__:
        errs.append(f"module {b.python_fn.__module__}")
    ref = getattr(K, b.python_fn.__name__, None)
    if ref is None or binding_of(ref).python_fn is not b.python_fn:
        errs.append("not the kn_kernels definition object")
    if os.path.normcase(b.python_fn.__code__.co_filename) != os.path.normcase(K.__file__):
        errs.append(f"code file {b.python_fn.__code__.co_filename}")
    return errs


def test_v_i1_one_definition_by_identity_and_a_byte_identical_copy_goes_red(tmp_path):  # V-I1 + control
    kt = W.kernel_table()
    for name, fn in kt.items():
        assert identity_errors(fn) == [], name
    assert len({binding_of(f).source_sha256 for f in kt.values()}) == len(kt)  # one source per kernel
    copy_mod = tmp_path / "kn_copy.py"
    src = Path(K.__file__).read_text(encoding="utf-8")
    copy_mod.write_text(src, encoding="utf-8")
    import importlib.util
    spec = importlib.util.spec_from_file_location("kn_copy", copy_mod)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    assert binding_of(m.price_cents).source_sha256 == binding_of(K.price_cents).source_sha256  # the hash still matches
    assert identity_errors(m.price_cents)  # ... and the identity check is RED


DET_PROBE = r"""
import json, os, sys
sys.path.insert(0, {here!r})
if os.environ.get("A7A_PLANT_ALWAYS_BUILT"):  # the S-D control: the pre-fix "every JIT bind reports a compile" form
    from pythscribe import decorators as _d
    _orig_c2c = _d._compile_to_cache
    _d._compile_to_cache = lambda *a: (_orig_c2c(*a)[0], True)
if os.environ.get("A7A_PLANT_CACHE_PATH"):  # the control: a build step that embeds the cache path in the module
    from pythscribe import runtime
    orig = runtime.ServerKernel.__init__
    def planted(self, wasm_bytes, **kw):
        import hashlib
        tag = hashlib.sha256(os.environ["PYTHSCRIBE_CACHE"].encode()).digest()  # fixed 32 bytes: one-byte LEB size
        return orig(self, wasm_bytes + b"\x00" + bytes([len(tag) + 5]) + b"\x04a7ap" + tag, **kw)
    runtime.ServerKernel.__init__ = planted
import kn_kernels as K
from pythscribe.decorators import last_record
K.price_cents(1250, 3, 10)
r = last_record()
print("A7A-DET" + json.dumps({{"lane": r["lane"], "sha": r["module_sha256"], "compile": r["compile_delta"]}}))
"""


_DET_ROOTS: dict = {}


def _det(tmp_path, tag, extra=None) -> dict:
    key = (str(tmp_path), tag)  # one root per (test, tag): `_det(tmp_path, "shared")` twice is the SAME cache
    if key not in _DET_ROOTS:
        _DET_ROOTS[key] = new_jit_cache()
    env = child_env(_DET_ROOTS[key], **(extra or {}))  # review r1 S2: the child imports THIS checkout
    env.pop("PYTHSCRIBE_NO_JIT", None)
    p = subprocess.run([sys.executable, "-c", DET_PROBE.format(here=str(HERE))], env=env, capture_output=True, text=True, timeout=300)
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("A7A-DET")]
    assert line, p.stderr[-2000:]
    return json.loads(line[0][len("A7A-DET"):])


def test_v_i1_compile_determinism_two_processes_private_caches(tmp_path):  # V-I1 compile-determinism SPOT + control
    a, b = _det(tmp_path, "a"), _det(tmp_path, "b")
    assert a["lane"] == b["lane"] == "wasm" and a["compile"] == b["compile"] == 1, (a, b)  # each compiled privately
    assert a["sha"] == b["sha"]
    pa = _det(tmp_path, "pa", {"A7A_PLANT_CACHE_PATH": "1"})
    pb = _det(tmp_path, "pb", {"A7A_PLANT_CACHE_PATH": "1"})
    assert pa["lane"] == pb["lane"] == "wasm" and pa["sha"] != pb["sha"]  # the two-process comparison goes RED


# ------------------------------------------------------------------------------------------------ S-D compile delta
def test_s_d_second_process_same_cache_adopts_with_compile_delta_zero(tmp_path):  # S-D SPOT + control
    first, second = _det(tmp_path, "shared"), _det(tmp_path, "shared")  # the SAME private cache dir
    assert first["lane"] == second["lane"] == "wasm" and first["sha"] == second["sha"], (first, second)
    assert first["compile"] == 1 and second["compile"] == 0, (first, second)  # the second ADOPTED the published artifact
    # control: the old `_compile_to_cache` -> "ensure_compiled always returns 1" form reports a compile on the adopt
    planted = _det(tmp_path, "shared", {"A7A_PLANT_ALWAYS_BUILT": "1"})
    assert planted["lane"] == "wasm" and planted["compile"] == 1  # the SPOT above would go RED


# ------------------------------------------------------------------------------------------------ S-B no pinning
def _fresh_module(tmp_path, stem, text):
    src = tmp_path / f"{stem}.py"
    src.write_text(text, encoding="utf-8")
    import importlib.util
    spec = importlib.util.spec_from_file_location(stem, src)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def _dropped_server_ref(tmp_path, stem, plant_old_slot):
    import gc
    import weakref
    mod = _fresh_module(tmp_path, stem, "from pythscribe import wasm\n\n\n@wasm\ndef mul_k(a: float, b: float) -> float:\n"
                                        "    return a * b + 1.0\n")
    fn = mod.mul_k
    assert fn(2.0, 3.0) == 7.0
    b = binding_of(fn)
    assert b.mode == "server" and dec.last_record()["lane"] == "wasm", (b.mode, b.mode_reason, b._jit_reason)
    ref = weakref.ref(b.server)
    if plant_old_slot:  # the pre-S-B slot form: (binding, server_ran, body, compile, reason, ServerKernel)
        dec._tls.last = (b, True, 0, 0, None, b.server)
    del fn, mod, b
    gc.collect()
    return ref


def test_s_b_dropped_function_releases_its_server_kernel(tmp_path):  # S-B + paired control
    try:
        assert _dropped_server_ref(tmp_path, "sb_new", plant_old_slot=False)() is None  # collected
        assert dec.last_record() is None  # the slot's binding is gone: no record, no crash
        held = _dropped_server_ref(tmp_path, "sb_old", plant_old_slot=True)
        assert held() is not None  # control: the old strong 6-tuple pins the ServerKernel (RED)
    finally:
        dec._tls.last = None


# ------------------------------------------------------------------------------------------------ S-A recursion
def test_s_a_recursive_fallback_kernel_one_record_per_entry(tmp_path):  # S-A SPOT (I2 recursion contract)
    mod = _fresh_module(tmp_path, "sa_rec", "from pythscribe import wasm\n\n\n@wasm(mode=\"fallback\")\n"
                                            "def fact_k(n: int) -> int:\n    return 1 if n <= 1 else n * fact_k(n - 1)\n")
    b = binding_of(mod.fact_k)
    mod.fact_k(2)  # once-only paths (the INFO note) out of the window
    before = b.counts()
    with dec.observe_records() as recs:
        assert mod.fact_k(5) == 120
    after = b.counts()
    mine = [r for r in recs if r["kernel"].endswith("fact_k")]
    assert len(mine) == 5  # one record per wrapper ENTRY (depth 5)
    assert all(r["lane"] == "python-fallback" and r["python_body_delta"] == 1 for r in mine)
    assert sum(r["python_body_delta"] for r in mine) == after[0] - before[0] == 5
    assert after[1] == before[1]


# ------------------------------------------------------------------------------------------------ S-C S1 pins
REFUSAL_GOLDEN = frozenset({
    "argument-not-exact", "arrow-dtype-not-admitted", "batch-export-raw-args", "binding-not-modelled",
    "category-under-map", "column-element-not-exact", "column-not-a-label", "dict-index-out-of-range",
    "dtype-not-admitted", "duplicate-column-label", "entry-unregistered", "export-undeclared", "invalid-utf8",
    "list-element-not-exact", "multiindex-columns", "object-dtype", "object-int-out-of-range",
    "object-missing-mixed", "object-mixed", "output-int64-overflow", "output-unrepresentable",
    "param-types-mismatch", "read-back-mismatch", "return-type-mismatch", "role-undetermined",
    "row-conversion-not-exact", "row-dtype-not-admitted", "source-stale", "string-data-too-large",
    "table-missing", "timestamp-read", "uint64-out-of-range", "whole-object-slot",
    # spine M3 (plans/PLAN_spine_M3.md D-M3-5 + the engine compile refusals; this golden was not re-pinned then)
    "na-operation", "int-truediv-inexact", "kernel-not-compilable", "engine-op-not-admitted",
    "engine-import-not-admitted", "compiler-unavailable",
    # spine M4 (plans/PLAN_spine_M4.md D-M4-9: N-4 compile refusals + the DataFrame.apply admission refusals)
    "row-access-not-projected", "row-attribute-collision", "apply-axis-not-rows", "apply-raw",
    # the engine's in-kernel refusal of a float `**` whose CPython result is complex (wire id 1)
    "complex-result",
    # the remote-worker entries' own admission refusals (pythscribe/data/flink.py, pythscribe/data/spark.py)
    "flink-kind-not-numeric", "flink-multi-column", "flink-result-missing", "spark-kind-unsupported",
})


def test_s_c_refusal_and_fallback_registries_are_pinned():  # S-C: S1 holds under -O too (the import assert is stripped)
    assert len(REFUSAL_GOLDEN) == 48 and dec.REFUSAL_REASON_NAMES == REFUSAL_GOLDEN
    assert dec.FALLBACK_REASONS.isdisjoint(dec.REFUSAL_REASON_NAMES)
    for reason in sorted(dec.FALLBACK_REASONS):
        with pytest.raises(ValueError):
            dec._refusal(dec.WasmEngineRefusal, "m", reason=reason)
    with pytest.raises(ValueError):
        dec._refusal(dec.WasmEngineRefusal, "m", reason="no-artifact")
    assert dec._refusal(dec.WasmEngineRefusal, "m", reason="object-dtype").reason == "object-dtype"  # positive twin
