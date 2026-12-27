"""relprep3 (RCA_relprep3.md; the Codex astra review of RELPREP): the version route, as gates.

M1: under an unsupported pandas / polars the callback runs with EXACTLY the caller's exception state: no engine
exception in `sys.exception()`, none as `__context__`. M2: the route is validated by a GENERATED cross through THE
shared exact judge on diffkit's `routed` lane (`tests/differential/generators/version_route_relprep3.py`: every
entry of the engine's fallback table x the edge-value catalogue x the entry options and the caller's exception state
x the observables), never by `==`.

  * `test_the_generated_route_sweep_equals_cpython`: `diffkit run` over the whole generated space is GREEN, with a
    floor on the executed rows (a shrunk generator or a lane that stopped routing is RED).
  * `test_every_route_mutant_is_killed_by_a_generated_row`: the committed mutant table
    (`version_route_relprep3.mutants.json`: at least three per function the branch changed, the reviewed head's
    in-handler shapes, and on every oracle the sign of zero / the NaN sign / the NaN payload / the missing kind), run
    over the reference rows: every mutant is killed, and each judge mutant is killed by the rows that carry its value.
    relprep4 (RCA_relprep4.md M3; the Codex astra r3 review): the `const-*` mutants normalise a CONSTANT ARGUMENT
    (the sign of zero, the NaN sign, the missing kind, the object's identity) on the keyword or the positional path
    of each function that carries constants to the callback. Each is killed by every row of the generated argument
    cross that passes such a value on that path through that function, and by no row that does not.
    relprep5 (RCA_relprep5.md M5; the Codex astra r4 review): the generator owns no value table. Its cells and the
    REQUIRED kinds each axis is checked against are THE shared catalogue's (`tests/differential/diffkit/catalogue.py`);
    the `const-*-sub-*` mutants coerce a builtin-subclass constant to its base (type and identity) on both paths of
    every constant-carrying function, `const-kw-bytes-map-series` is the review's mutant verbatim, and the cells a
    `sub` mutant must be killed on are required to be the cells of the catalogue's six subclass kinds.
  * the handler gate (M1) lives in `test_engine_handler_gate.py` (#676): its static half covers every handler of
    `engine.py` and `remote.py`, including the version gate asked outside any `try` and `_FallBack` raised only
    from a handler's decision.
  * `test_control_the_projection_and_judge_tell_the_reviewers_twins_apart`: the comparator of the route tests (the
    generator's projection + the judge) is RED on the review's witnesses (`[0.0]` vs `[-0.0]`, a NaN of the other
    sign, as a Series, a DataFrame and a polars Series) and on a NaN payload, None / NaN / NA and a subclass element.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_import

pd = gate_import("pandas")

sys.path.insert(0, str(REPO / "tests"))
import sweep_judge as J  # noqa: E402 -- THE shared exact judge

GEN = REPO / "tests" / "differential" / "generators" / "version_route_relprep3.py"
MUTANTS = GEN.with_name("version_route_relprep3.mutants.json")
DIFFKIT = [sys.executable, str(REPO / "tests" / "differential" / "diffkit")]
# the generated space on the relprep5 run: 16022 rows; 12298 on relprep4 (the catalogue without the bytes / list /
# dict subclasses, five of the six protocols and the set / 1-element containers); 8374 before the argument cross
# (relprep3). A floor, not a pin: the generator may grow
ROW_FLOOR = 15500
# the rows the mutant control runs: every spelling and kernel of the first unsupported version of each library, on
# the two data families that carry every float edge and every missing kind, with the default options and with both
# kinds of constants, called normally and from inside the caller's handler (228 rows on the relprep3 run)
MUTANT_ROW_FLOOR = 250
# the rows the constant-mutant control runs: 74 (72 on polars) catalogue cells x the positional and the keyword path
# of every spelling that has it x the returning callback, on the first unsupported version of each library (1106)
ARG_MUTANT_ROW_FLOOR = 1000


def _generator():
    sys.path.insert(0, str(GEN.parent))
    try:
        import version_route_relprep3 as G
    finally:
        sys.path.pop(0)
    return G


def mutant_rows(part: str = "route") -> str:
    """The `--only` selection of a mutant control, from the generator's own first unsupported versions.
    "route": every spelling and kernel on the two data families that carry every float edge and every missing kind,
    with the default options and with both kinds of constants, called normally and from inside a handler; and
    (relprep5) on the family that carries every object cell, the builtin-subclass instances among them.
    "args" (relprep4): the argument cross of those versions, EVERY catalogue cell on the positional and on the
    keyword path, for the callback that logs the constant AND returns it (`argret`: its observation contains the
    logging callback's; the `ck` path is in the "route" rows). The committed table `MUTANTS_relprep4.md` is the run
    over the whole cross (both callbacks, all three paths)."""
    G = _generator()
    vs = G.versions(G._engine())
    libs = "|".join(f"{lib}-{re.escape(vs[lib][0][0])}" for lib in ("pandas", "polars"))
    if part == "route":
        return rf"^VR\.({libs})\.[a-z0-9_]+\.(f64|obj_missing|obj_objects)\.[a-z0-9_]+\.(d|ck)\.(plain|amb)$"
    arg = "|".join(sorted(set(G.ARG_DATA.values())))
    return rf"^VR\.({libs})\.[a-z0-9_]+\.({arg})\.argret\.(c|k)-[a-z0-9_]+\.plain$"


def _pyths() -> Path:
    p = Path(os.environ.get("PYTHSCRIBE_PYTHS") or (REPO / "target" / "release" / "pyths"))
    gate(p.is_file(), f"the release pyths is required ({p})")
    return p


def _diffkit(*args: str, timeout: int = 3000) -> subprocess.CompletedProcess:
    env = os.environ | dict(PYTHSCRIBE_PYTHS=str(_pyths()))
    env.setdefault("PYTHS_ORACLE_PYTHON", sys.executable)
    for k in ("PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_CACHE"):
        env.pop(k, None)
    return subprocess.run(DIFFKIT + list(args), capture_output=True, text=True, cwd=str(REPO), env=env,
                          timeout=timeout)


# ------------------------------------------------------------------------------------------ the generated sweep
def test_the_generated_route_sweep_equals_cpython(allow_fallback):
    r = _diffkit("run", "--gen", str(GEN), "--pyths", str(_pyths()), "--show", "5")
    line = [ln for ln in r.stdout.splitlines() if "vs CPython: executed" in ln]
    assert line, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])
    print(line[0])
    m = re.search(r"executed (\d+) case-lanes \(of (\d+) named\); (.*)$", line[0])
    counts = dict((k, int(v)) for k, v in (kv.split("=") for kv in m.group(3).split(", ")))
    executed, named = int(m.group(1)), int(m.group(2))
    assert r.returncode == 0, r.stdout[-6000:]
    assert executed == named >= ROW_FLOOR, (executed, named)
    assert {k: v for k, v in counts.items() if k != "equal"} == {
        "pinned": 0, "refused": 0, "red": 0, "not-executed": 0, "xpass": 0, "oracle-error": 0}, counts
    assert counts["equal"] > named  # the rows plus one stdout record per program


# -------------------------------------------------------------------------------------------- the mutant table
def _mutant_table(tmp_path, part: str, floor: int) -> dict:
    """{mutant id: the rows that kill it} for one part of the committed table (`const-*` = "args", the rest =
    "route"), run by `diffkit mutants` over that part's rows; every mutant of the part must be killed."""
    committed = json.loads(MUTANTS.read_text(encoding="utf-8"))["mutants"]
    mine = [m for m in committed if m["id"].startswith("const-") == (part == "args")]
    sub = tmp_path / f"{part}.mutants.json"
    sub.write_text(json.dumps({"mutants": mine}), encoding="utf-8")
    out = tmp_path / f"MUTANTS_{part}.md"
    r = _diffkit("mutants", "--gen", str(GEN), "--mutants", str(sub), "--pyths", str(_pyths()),
                 "--only", mutant_rows(part), "--out", str(out))
    tail = (r.stdout + r.stderr)[-4000:]
    assert out.with_suffix(".table.json").is_file(), tail
    table = {m["id"]: m["kills"] for m in json.loads(out.with_suffix(".table.json").read_text(encoding="utf-8"))}
    assert sorted(table) == sorted(m["id"] for m in mine), tail
    ran = re.search(r"\((\d+) cases, ", out.read_text(encoding="utf-8"))
    assert ran and int(ran.group(1)) >= floor, out.read_text(encoding="utf-8")[:300]
    assert r.returncode == 0 and all(table.values()), {k: len(v) for k, v in table.items() if not v} or tail
    return table


def test_every_route_mutant_is_killed_by_a_generated_row(tmp_path, allow_fallback):
    table = _mutant_table(tmp_path, "route", MUTANT_ROW_FLOOR)
    assert len(table) >= 40
    # M1: the reviewed head's shape at each dispatcher is killed through EVERY call spelling that dispatcher serves
    # (the callback's exception state is observed on each of them)
    served = {"rows-oracle-in-handler": {"wrapper_frame"}, "polars-oracle-in-handler": {"wrapper_polars", "map_batches"},
              "series-oracle-in-handler": {"series_map", "wrapper_series", "pipe"},
              "apply-oracle-in-handler": {"apply_rows", "apply_axis0", "apply_raw"}}
    for mid, spellings in served.items():
        seen = {k.split("[")[0].rsplit(".", 5)[1] for k in table[mid]}
        assert seen == spellings, (mid, sorted(seen))
    # M2: each judge mutant is killed by exactly the rows that carry its value. `obj_missing` holds NaNs and no zero;
    # `f64` holds both; a zero-sign mutant must not kill a row without a zero, and a NaN mutant must kill both families
    for mid, kills in table.items():
        if mid.startswith("judge-zero-sign-"):
            assert kills and not [k for k in kills if ".obj_missing." in k], (mid, kills[:5])
        if mid.startswith(("judge-nan-sign-", "judge-nan-payload-", "judge-missing-kind-")):
            assert [k for k in kills if ".f64." in k], (mid, kills[:5])
            if not mid.endswith("-polars-oracle"):  # (the polars rows have no object column)
                assert [k for k in kills if ".obj_missing." in k], (mid, kills[:5])
        # relprep5: a subclass ELEMENT coerced to its base is killed by the rows of the object family (the only
        # family here with subclass instances) and by no row of a family without one
        if mid.startswith("judge-subclass-"):
            assert kills and not [k for k in kills if ".obj_objects." not in k], (mid, kills[:5])
    # (a typed polars column holds no subclass instance: `polars_kind`; so there is no polars data-path mutant)
    assert {m for m in table if m.startswith("judge-subclass-")} == {
        f"judge-subclass-{o}" for o in ("series-oracle", "row-oracle", "replay")}


def test_every_constant_mutant_is_killed_by_exactly_the_rows_that_carry_its_value(tmp_path, allow_fallback):
    """M3 (relprep4; the Codex astra r3 review): a constant mutant is killed by EVERY argument-cross row that passes
    its value on its path through its function, and by NO row that does not pass such a value on that path."""
    table = _mutant_table(tmp_path, "args", ARG_MUTANT_ROW_FLOOR)
    G = _generator()
    carried = G.row_args()
    ran = [cid for cid in carried if re.match(mutant_rows("args"), cid)]
    assert len(table) >= 3 * len(CONST_SERVED) and {m.split("-", 3)[3] for m in table} == set(CONST_SERVED), sorted(table)
    assert {m.split("-", 3)[1] for m in table} == {"kw", "pos"} and {m.split("-", 3)[2] for m in table} == set(CONST_KINDS)
    for mid in table:
        _c, path, kind, fn = mid.split("-", 3)
        on = {"kw": "k", "pos": "c"}[path]
        target = const_cells(kind)
        kills = {k.split("[")[0] for k in table[mid]}
        false = sorted(k for k in kills if carried[k][on] not in target)
        assert not false, (mid, "killed by rows that do not carry its value on its path", false[:5])
        owed = {cid for cid in ran if carried[cid][on] in target and cid.rsplit(".", 5)[1] in CONST_SERVED[fn]}
        assert owed and owed <= kills, (mid, "survives rows that carry its value", sorted(owed - kills)[:5])
    # the r3 review's witness itself: `wasm(f)(s, k=-0.0)` with a callback that returns `k`
    witness = [k for k in table["const-kw-zero-map-series"] if ".wrapper_series." in k and ".argret.k-n0." in k]
    assert witness, table["const-kw-zero-map-series"][:5]
    # the r4 review's witness: `wasm(f)(s, k=B(b'a'))` (`class B(bytes)`) with a callback that returns `k`, killed
    # by the review's own mutant (`bytes(v)` on bytes-valued keyword constants) and by the generic coercion
    K = G.diffkit.catalogue
    (bsub,) = K.cells_of(["bytes-subclass"], G.PANDAS)
    for mid in ("const-kw-bytes-map-series", "const-kw-sub-map-series"):
        witness = [k for k in table[mid] if ".wrapper_series." in k and f".argret.k-{bsub}." in k]
        assert witness, (mid, table[mid][:5])
    # two derivations that must agree: the cells a `sub` mutant changes (computed from the VALUES by the mutant's own
    # condition) are exactly the cells of the catalogue's subclass kinds, and every one of those kinds has a cell
    assert const_cells("sub") == K.cells_of(K.SUBCLASS_KINDS, G.PANDAS)
    assert all(K.cells_of([kind], G.PANDAS) for kind in K.SUBCLASS_KINDS) and len(K.SUBCLASS_KINDS) == 6
    assert const_cells("bytes") == K.cells_of(["bytes-subclass"], G.PANDAS)
    for fn in CONST_SERVED:
        assert {f"const-kw-sub-{fn}", f"const-pos-sub-{fn}"} <= set(table), fn


# the call spellings each constant-carrying function serves on the version route
CONST_SERVED = {"map-series": {"wrapper_series", "pipe"}, "oracle-series": {"wrapper_series", "pipe"},
                "oracle-polars": {"wrapper_polars"}, "row-oracle": {"wrapper_frame"},
                "replay": {"series_map", "apply_rows", "apply_axis0", "apply_raw"}}
# what each kind of constant mutant changes, as a predicate over a catalogue VALUE (the mutants' own conditions)
CONST_KINDS = {
    "zero": lambda v: isinstance(v, float) and str(v) == "-0.0",
    "nansign": lambda v: isinstance(v, float) and v != v and math.copysign(1.0, v) < 0,
    "kind": lambda v: isinstance(v, float) and v != v,
    "ident": lambda v: type(v) is list,
    # relprep5: a builtin-subclass instance coerced to its base (`sub`), and the r4 review's `bytes(v)` (`bytes`: an
    # exact bytes object is returned as itself, so only a bytes subclass changes)
    "sub": lambda v: any(isinstance(v, b) and type(v) is not b and type(v) is not bool
                         for b in (int, float, str, bytes, list, dict)),
    "bytes": lambda v: isinstance(v, bytes) and type(v) is not bytes,
}


def const_cells(kind: str) -> set:
    """The catalogue cells a `kind` constant mutant changes: computed from the catalogue's own values."""
    G = _generator()
    ns = {"_SJ": J}
    exec(G.PANDAS_SETUP % {"version": pd.__version__}, ns)  # noqa: S102 -- the generator's setup, verbatim
    cells = {n for n, expr in G.CELLS.items() if CONST_KINDS[kind](eval(expr, ns))}  # noqa: S307
    assert cells, kind
    return cells


@pytest.mark.parametrize("lib,drop", [("pandas", "n0"), ("pandas", "o_list1"), ("polars", "nnan"), ("polars", "m_none"),
                                      ("pandas", "o_bytessub"), ("polars", "o_bytessub"), ("pandas", "o_dictsub"),
                                      ("pandas", "o_hash_none"), ("polars", "o_float_sub"), ("pandas", "m_nat")])
def test_control_an_argument_path_missing_a_catalogue_cell_is_a_generation_error(monkeypatch, lib, drop):
    """The argument cross carries the WHOLE catalogue on every path (RCA_relprep4.md M3): with one cell filtered out
    of what the cross reads, generation itself fails and names the cell; unfiltered, it carries every cell. The
    required set is THE shared catalogue's (RCA_relprep5.md M5), not a table of the generator."""
    G = _generator()
    K = G.diffkit.catalogue
    rows = G.arg_cross(lib)
    paths = {(sp, vname.split("-")[0]) for sp, _fn, _k, _kfn, vname, _o in rows}
    cells = set(K.cells(G.PANDAS if lib == "pandas" else ()))
    assert len(rows) == 2 * len(paths) * len(cells) and len(cells) >= 72 and len(paths) >= 3, (len(rows), len(paths))
    monkeypatch.setattr(G, "CELLS", {n: e for n, e in G.CELLS.items() if n != drop})
    monkeypatch.setattr(G, "POLARS_CELLS", [n for n in G.POLARS_CELLS if n != drop])
    with pytest.raises(G.diffkit.DiffkitError, match=rf"does not carry the whole catalogue.*'{drop}'"):
        G.arg_cross(lib)


def _generator_without(monkeypatch, G, cell):
    """The generator as it stood before relprep5 for one cell: its OWN tables (what its loops read and what its
    data families are built from) lack `cell`, exactly as ec8ba33's lacked the bytes subclass."""
    for name in ("FLOAT_BITS", "INTS", "BIG", "STRS", "MISSING", "OBJECTS", "CELLS"):
        monkeypatch.setattr(G, name, {n: e for n, e in getattr(G, name).items() if n != cell})
    monkeypatch.setattr(G, "POLARS_CELLS", [n for n in G.POLARS_CELLS if n != cell])


@pytest.mark.parametrize("kind", ["bytes-subclass", "list-subclass", "dict-subclass", "__float__-set-to-None",
                                  "__int__-set-to-None", "__index__-returning-a-subclass", "set-empty",
                                  "float-5e-324", "None"])
def test_control_a_generator_table_missing_a_required_kind_is_a_generation_error(monkeypatch, kind):
    """THE r4 review's finding as a control (RCA_relprep5.md M5): a generator whose own tables lack a kind the rules
    require (the reviewed head lacked the bytes subclass) fails at generation, on every axis: the argument paths of
    both libraries and the pandas data axis. The required kinds are the toolkit's manifest, which the generator's
    tables cannot shrink."""
    G = _generator()
    K = G.diffkit.catalogue
    (cell,) = K.cells_of([kind], ())  # these kinds have exactly one cell: dropping it drops the kind
    G.pandas_data(), G.arg_cross("pandas"), G.arg_cross("polars")  # unfiltered: every axis is complete
    _generator_without(monkeypatch, G, cell)
    for axis in (G.pandas_data, lambda: G.arg_cross("pandas"), lambda: G.arg_cross("polars")):
        with pytest.raises(G.diffkit.DiffkitError, match=rf"does not carry the whole catalogue.*'{cell}'.*{re.escape(kind)}"):
            axis()
    with pytest.raises(G.diffkit.DiffkitError):
        list(G.cases())


def test_control_a_catalogue_missing_a_required_kind_stops_the_generator(monkeypatch):
    """The other side of M5: with the bytes subclass removed from THE catalogue itself, the manifest still requires
    the kind, so the catalogue is INCOMPLETE and no axis of the generator can be generated."""
    G = _generator()
    K = G.diffkit.catalogue
    (cell,) = K.cells_of(["bytes-subclass"], ())
    monkeypatch.setitem(K.FAMILIES, "object", {n: e for n, e in K.FAMILIES["object"].items() if n != cell})
    for axis in (G.pandas_data, lambda: G.arg_cross("pandas"), lambda: G.arg_cross("polars")):
        with pytest.raises(G.diffkit.DiffkitError, match=r"INCOMPLETE.*bytes-subclass"):
            axis()


def test_no_constant_is_spelled_outside_the_catalogue():
    """Every constant a generated row passes is a catalogue expression (the hand-written `(2,)` / `{'k': 3}` of
    relprep3 are gone): each row's `const=` / `kw=` option is `arg_opts` of the cells `row_args` records for it."""
    G = _generator()
    carried = G.row_args()
    n = 0
    for case in G.cases():
        got = {k: re.search(rf", {k}=(.*?)(?:, [a-z_]+=|\)$)", case.expr) for k in ("const", "kw")}
        cells = carried[case.id]
        want = G.arg_opts(("c" if cells["c"] else "") + ("k" if cells["k"] else ""), cells["c"], cells["k"])
        assert {k: m.group(1) for k, m in got.items() if m} == want, (case.id, case.expr[-200:])
        n += bool(want)
    assert n >= 5000, n


# (the handler gate, #676: `test_engine_handler_gate.py`)


# -------------------------------------------------------------- the comparator of the route tests (RCA M2)
def projections() -> dict:
    """The generator's own projections (`shape`), one per library: the code every row of the sweep runs."""
    G = _generator()
    out = {}
    ns = {"_SJ": J}
    exec(G.PANDAS_SETUP % {"version": pd.__version__}, ns)  # noqa: S102 -- the generator's setup, verbatim
    out["pandas"] = ns["shape"]
    try:
        import polars as pl
    except ImportError:  # pragma: no cover - polars is a REQUIRED oracle under PYTHSCRIBE_REQUIRE_ORACLE
        return out
    ns = {"_SJ": J}
    exec(G.POLARS_SETUP % {"version": pl.__version__}, ns)  # noqa: S102
    out["polars"] = ns["shape"]
    return out


def same_result(got, want) -> list[str]:
    """THE comparison of two engine results: the fields the judge finds different between their projections
    (`[]` = identical: exact type, dtype, name, labels, every element's exact type, f64 bits and missing kind)."""
    p = projections()
    lib = "pandas" if isinstance(want, (pd.Series, pd.DataFrame)) else "polars"
    return J.compare(J.observe(p[lib](want)), J.observe(p[lib](got)))


def _nan(sign: int, payload: int = 0):
    import struct

    return struct.unpack(">d", struct.pack(">Q", (sign << 63) | (0x7FF8 << 48) | payload))[0]


def _twins():
    rows = [
        ("zero sign", [0.0], [-0.0]), ("nan sign", [_nan(0)], [_nan(1)]), ("nan payload", [_nan(0)], [_nan(0, 0x123)]),
        ("zero sign in a longer column", [1.5, 0.0, 2.5], [1.5, -0.0, 2.5]),
    ]
    out = []
    for name, a, b in rows:
        out.append((f"Series {name}", lambda a=a: pd.Series(a), lambda b=b: pd.Series(b)))
        out.append((f"DataFrame {name}", lambda a=a: pd.DataFrame({"a": a}), lambda b=b: pd.DataFrame({"a": b})))
        out.append((f"polars {name}", lambda a=a: gate_import("polars").Series("v", a),
                    lambda b=b: gate_import("polars").Series("v", b)))
    obj = lambda v: (lambda: pd.Series([v], dtype=object))  # noqa: E731
    out += [("None vs NaN", obj(None), obj(_nan(0))), ("NaN vs NA", obj(_nan(0)), obj(pd.NA)),
            ("None vs NA", obj(None), obj(pd.NA)), ("NaT vs None", obj(pd.NaT), obj(None)),
            ("1 vs True", obj(1), obj(True)), ("1 vs 1.0", obj(1), obj(1.0)),
            ("dtype", lambda: pd.Series([1, 2]), lambda: pd.Series([1, 2], dtype="Int64")),
            ("name", lambda: pd.Series([1], name="a"), lambda: pd.Series([1], name="b")),
            ("index", lambda: pd.Series([1], index=["p"]), lambda: pd.Series([1], index=["q"])),
            ("Series vs one-column frame", lambda: pd.Series([1]), lambda: pd.DataFrame({0: [1]}))]
    return out


TWINS = _twins()


@pytest.mark.parametrize("i", range(len(TWINS)), ids=[t[0] for t in TWINS])
def test_control_the_projection_and_judge_tell_the_reviewers_twins_apart(i):
    """Codex's witnesses (`_same(pd.Series([0.0]), pd.Series([-0.0]))` passed, and a negative NaN replaced by a
    positive one, as a Series and as a DataFrame) and their siblings: each twin pair is DIFFERENT for the route
    tests' comparator, and each side is identical to a fresh copy of itself (the comparator is not RED on everything)."""
    name, a, b = TWINS[i]
    assert same_result(a(), a()) == [] and same_result(b(), b()) == [], name
    assert same_result(a(), b()) != [], name


# ---------------------------------------- #676: `_ContentSeal._arm`'s cleanup runs after its handler, on every arm
@pytest.mark.parametrize("arm", ["raises", "arms"])
def test_the_content_seal_closes_a_channel_that_failed_to_arm(monkeypatch, tmp_path, arm):
    from pythscribe.data import engine as E

    closed = []
    f = tmp_path / "compiler"
    f.write_bytes(b"x")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(E._ContentSeal, "close", lambda self: closed.append(self.path))
    if arm == "raises":
        def boom(self):
            raise OSError("no inotify")

        monkeypatch.setattr(E._ContentSeal, "_arm_inotify", boom)
    else:
        monkeypatch.setattr(E._ContentSeal, "_arm_inotify", lambda self: setattr(self, "kind", "inotify"))
    seal = E._ContentSeal(f)
    assert closed == ([str(f)] if arm == "raises" else []), closed
    assert seal.kind == (None if arm == "raises" else "inotify")


@pytest.mark.parametrize("platform", ["win32", "darwin", "no-kqueue"])
def test_the_content_seal_arms_each_platforms_channel(monkeypatch, tmp_path, platform):
    from pythscribe.data import engine as E

    calls = []
    f = tmp_path / "compiler"
    f.write_bytes(b"x")
    monkeypatch.setattr(sys, "platform", "freebsd14" if platform == "no-kqueue" else platform)
    monkeypatch.setattr(E._ContentSeal, "close", lambda self: calls.append("close"))
    monkeypatch.setattr(E._ContentSeal, "_arm_win32", lambda self, k: calls.append("win32"))
    monkeypatch.setattr(E._ContentSeal, "_arm_kqueue", lambda self, sel: calls.append("kqueue"))
    import select

    if platform == "no-kqueue":
        monkeypatch.delattr(select, "kqueue", raising=False)
    elif not hasattr(select, "kqueue"):
        monkeypatch.setattr(select, "kqueue", lambda: None, raising=False)
    seal = E._ContentSeal(f)  # (kept: a seal closes itself when it is collected)
    assert calls == {"win32": ["win32"], "darwin": ["kqueue"], "no-kqueue": []}[platform], calls
    del seal


def test_the_content_seal_fault_control_arms_nothing(monkeypatch, tmp_path):
    from pythscribe.data import engine as E

    calls = []
    monkeypatch.setattr(E, "_status_fault", lambda: "compiler_seal_unavailable")
    monkeypatch.setattr(E._ContentSeal, "_arm_inotify", lambda self: calls.append("inotify"))
    monkeypatch.setattr(E._ContentSeal, "close", lambda self: calls.append("close"))
    (tmp_path / "c").write_bytes(b"x")
    seal = E._ContentSeal(tmp_path / "c")  # (kept: a seal closes itself when it is collected)
    assert calls == [] and seal.kind is None
