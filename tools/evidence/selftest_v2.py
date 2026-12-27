"""The v2 paired controls and positive SPOTs (spec 19-11-26 validation.md), run through the one repository
factory and the one control runner (``tools.evidence.factory``).

    python -E -s -S -m tools.evidence.selftest_v2 [--only V3a G4 ...] [--keep]

Each control declares its setup kind, its exact reason-code set and its GREEN twin; the runner passes it only
when the reported set equals the declared set and the twin reports none (T18). ``tools.evidence.selftest``
runs this module as its ``V2`` control group, so ``evidence_gate.sh`` runs every control on every profile.
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

from tools.evidence import closure, core, factory as fac, v2, write
from tools.evidence.factory import refusal, write_ok

UNKNOWN, NA = v2.UNKNOWN, v2.NA
POLICY = dict(v2.POLICY_1)
CONTROLS = []
#: V30b's validator arm: the exact, unfiltered report of the dev validator on an emitted, unrendered tree whose
#: last pending closure index line has its blob digest edited: the pending-delta rule (the line is not the
#: writer's derivation), the closure-vs-git check (the line differs from git's object), and the two states of
#: any unpublished, unrendered emission (not published; the rendering differs from the ledger), which the
#: restored tree reports alone (V30B_RESTORED)
V30B_VALIDATOR = frozenset({"INV-30:pending-delta", "INV-21:closure-git", "INV-30:not-published",
                            "INV-8:rendering-differs"})
V30B_RESTORED = {"INV-30:not-published", "INV-8:rendering-differs"}
#: V30m's validator arm: the edited migration line is still a migration record, but not at HEAD (the
#: migration-mode delta rule), on an unpublished tree (the migration fixture's rendering is current)
V30M_VALIDATOR = frozenset({"INV-30:pending-delta", "INV-30:not-published"})


def control(cid, inv, setup, profile="dev"):
    def deco(fn):
        CONTROLS.append((cid, inv, setup, profile, fn))
        return fn
    return deco


def sha(b):
    return hashlib.sha256(b).hexdigest()


def recompute(rec):
    r = {k: v for k, v in rec.items() if k != "record_id"}
    r["record_id"] = core.record_id(r)
    return r


def deep(rec):
    return json.loads(json.dumps(rec))


def setp(rec, dotted, value, drop=False):
    r = deep(rec)
    cur = r
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    if drop:
        cur.pop(parts[-1], None)
    else:
        cur[parts[-1]] = value
    return r


# ---------------------------------------------------------------- draft builders (the production shapes)
PLATFORM = {"os": "linux", "arch": "x86_64", "js_engine": "node v22.23.5", "oracle_build": "CPython 3.14.7 (fixture)"}
LIMITS = {"memory_mb": 2048, "output_bytes": 1048576, "repetitions": 1}


def base_scope(kind, subjects, oracle=None, h=None, count=1, **over):
    cell = lambda m: NA if v2.scope_cell(m, kind) == "na" else UNKNOWN
    s = {m: cell(m) for m in v2.SCOPE_TABLE}
    s.update({"subjects": subjects, "assumptions": [], "platform": dict(PLATFORM), "external": [],
              "versions": {"subject_build": {"implementation": {"name": "pythscribe", "version": f"{fac.V}+g{h[:12]}"},
                                             "subject_commit": h},
                           "analyser": h, "oracle": oracle or UNKNOWN, "dependencies": []}})
    if kind in ("DIFFERENTIAL_TEST", "STATISTICAL_ESTIMATE"):
        s["inputs"] = {"set": "subjects", "count": count, "time_limit": 30, "limits": dict(LIMITS)}
    if kind == "DIFFERENTIAL_TEST":
        s["oracle_statement"] = v2.oracle_statement(oracle)
    s.update(over)
    return s


def repro(h, digest, config="c"):
    return {"source": {"commit": h, "digest": digest}, "dependencies": sha(b"deps"),
            "configuration": sha(config.encode())}


def strip_v1(r):
    return {k: v for k, v in r.items() if k not in ("record_id", "schema_version", "record_hash", "prev_hash")}


def zz_producer(base_root, pid="zz-diff", mechanism="differential", verdicts=("diverges", "inconclusive", "match"),
                classes=("advisory", "deterministic"), binding="binary", oracle=None, label=None, kinds=None):
    """A control producer registered like conformance-harness, with the verdicts/classes a control needs."""
    reg = json.loads((Path(base_root) / core.REGISTRY).read_text())
    e = copy.deepcopy(reg["producers"]["conformance-harness"])
    e.update({"mechanism": mechanism, "ceiling": label or v2.RELATION[mechanism]["label"],
              "authorship_allowed": ["external", "internal"],
              "finding_verdicts": sorted(verdicts), "classes": sorted(classes),
              "description": f"control producer {pid} (selftest_v2)", "source_paths": ["tests/conformance/harness.py"]})
    e["subjects"] = []
    e["paths"] = {"js": dict(e["paths"]["js"], subject_binding=binding)}
    if oracle is not None:
        e["oracles"] = [oracle]
    if binding == "tree":
        e["paths"]["js"]["implementations"] = ["pythscribe"]
    return {pid: e}


def zz_outputs(pid="zz-diff"):
    return {"outputs": {f"{pid}/js": [{"listing": "tests/conformance/{corpus}/MANIFEST.json",
                                        "pattern": "tests/conformance/{corpus}/baseline.json",
                                        "projection": {"id": "baseline", "version": 1}}]}}


def as_producer(d, pid, repo):
    """A conformance-harness draft re-targeted at control producer ``pid`` (same claim text)."""
    d = dict(d, producer=pid)
    return d


def harness_finding(repo, corpus, prog, path, establish=True):
    """A fresh P1 finding draft: kind DIFFERENTIAL_TEST, scope from the run, a reproducer of its own baseline."""
    from tools.evidence import selftest
    h = repo.head()
    reg = core.load_registry(repo.path)
    r = strip_v1(selftest.finding(reg, corpus, prog, path, h))
    ext = selftest._UP[corpus][3]
    key = prog + ext
    pin = selftest.content_sha(corpus, prog)
    art = f"tests/conformance/{corpus}/baseline.json"
    r.update({"evidence_kind": "DIFFERENTIAL_TEST",
              "scope": base_scope("DIFFERENTIAL_TEST", {"path": key, "sha256": pin}, r["oracle"], h),
              "repro": repro(h, pin, f"{corpus}/{path}"),
              "provenance": [{"ref": "conformance-harness", "source": "tool"}], "establishes": [],
              "establishing": [], "guarantee": None})
    if establish:
        st = selftest.PROGRAMS[corpus][prog][path]
        r["establishing"] = [{"form": "reproducer", "produced_by": "self", "ref": {
            "command": f"python tests/conformance/harness.py {corpus}", "input": {"path": key, "sha256": pin},
            "result": {"artifact": art, "artifact_sha256": sha((repo.path / art).read_bytes()), "commit": h,
                       "status": st}}}]
    return r


def harness_batch(repo, corpus, path, establish=True):
    """Diverging findings + their summary (findings referenced by batch placeholders)."""
    from tools.evidence import selftest
    h = repo.head()
    reg = core.load_registry(repo.path)
    fs1, s1 = selftest.corpus_batch(reg, corpus, path, h)
    fs = [harness_finding(repo, corpus, f["subject"]["id"].split("/", 1)[1], path, establish) for f in fs1]
    s = strip_v1(s1)
    man = f"tests/conformance/{corpus}/MANIFEST.json"
    mb = (repo.path / man).read_bytes()
    n = len(json.loads(mb)["programs"])
    s["findings"] = [f"@{i}" for i in range(len(fs))]
    s.update({"evidence_kind": "DIFFERENTIAL_TEST",
              "scope": base_scope("DIFFERENTIAL_TEST", {"ref": man, "count": n, "digest": sha(mb)}, s["oracle"], h,
                                  count=n),
              "repro": repro(h, sha(mb), f"{corpus}/{path}/summary"),
              "provenance": [{"ref": "conformance-harness", "source": "tool"}], "establishes": [],
              "establishing": [], "guarantee": None})
    return fs + [s]


def case_of(corpus, path, progs):
    """A registered control case: the corpus subject set + each named program's subject (INV-10)."""
    from tools.evidence import selftest
    out = []
    man = f"tests/conformance/{corpus}/MANIFEST.json"
    mb = json.dumps({"upstream": {"repo": selftest._UP[corpus][0], "commit": "8" * 40, "path": selftest._UP[corpus][1],
                                  "license": selftest._UP[corpus][2]},
                     "programs": {p + selftest._UP[corpus][3]: selftest.content_sha(corpus, p)
                                  for p in selftest.PROGRAMS[corpus]}}, indent=1, sort_keys=True).encode() + b"\n"
    out.append({"count": len(selftest.PROGRAMS[corpus]), "digest": sha(mb), "ref": man})
    for p in progs:
        out.append({"path": p + selftest._UP[corpus][3], "sha256": selftest.content_sha(corpus, p)})
    return out


NUITKA = ("nuitka_basics", "js", ["AssertsTest", "AssignmentsTest"])


class S:
    """Cached base trees shared by the controls."""

    def __init__(self, F):
        self.F = F
        self._c = {}

    def published(self, kind, name="base", control=None, emit=None, **kw):
        key = (kind, name)
        if key not in self._c:
            r = self.F.repo(kind, name, control=control, **kw)
            if emit is not None:
                r.emit(emit(r))
                r.publish()
            self._c[key] = r
        return self._c[key]

    def nuitka(self, kind="fixture"):
        """A tree with P1's nuitka_basics/js batch written and published (the honest production path)."""
        ctl = ("nuitka-js", case_of(*NUITKA)) if kind == "control" else None
        return self.published(kind, "nuitka", control=ctl, emit=lambda r: harness_batch(r, "nuitka_basics", "js"))

    def clone_of(self, kind, name, control=None, emit=None, **kw):
        """A fresh (uncached) tree, so a control can append without disturbing the shared base."""
        r = self.F.repo(kind, name, control=control, **kw)
        if emit is not None:
            r.emit(emit(r))
            r.publish()
        return r

    def nuitka_fresh(self, kind="control", name="n"):
        ctl = ("nuitka-js", case_of(*NUITKA)) if kind == "control" else None
        return self.clone_of(kind, name, control=ctl, emit=lambda r: harness_batch(r, "nuitka_basics", "js"))


def find(repo, kind=None, pred=None):
    for r in repo.records():
        if (kind is None or r.get("record_kind") == kind) and (pred is None or pred(r)):
            return r
    return None


def appended(repo, rec, profile="dev"):
    """Hand-append ``rec`` (id recomputed), commit, validate: the reported code set."""
    repo.hand_append(recompute(rec))
    return repo.validate(profile)[0]


# ================================================================ positive SPOTs
@control("G4", "P1 emits v2", "fixture")
def g4(R, s):
    r = s.nuitka("fixture")
    codes, lines = r.validate("dev")
    recs = [x for x in r.records() if x.get("schema_version") == 2]
    ok = bool(recs) and all(x["scope"]["platform"]["os"] != UNKNOWN and UNKNOWN not in json.dumps(x["repro"])
                            for x in recs)
    R.green("G4 P1 nuitka_basics/js batch through the one writer, published: dev GREEN", codes, lines)
    R.expect("G4 scope.platform recorded and the repro key fully pinned", ok, True)
    codes, lines = r.validate("public")
    R.green("G4 the same tree under public", codes, lines)


@control("G13", "INV-25 production artifact provenance", "fixture")
def g13(R, s):
    r = s.nuitka("fixture")
    f = find(r, "finding", lambda x: x.get("schema_version") == 2)
    R.green("G13 the fixture tree under dev", *r.validate("dev"))
    R.expect("G13 finding cites its own run's registered baseline, RED by row 3",
             (f["severity"]["level"], f["establishing"][0]["produced_by"]) if f else None, ("RED", "self"))


@control("G12", "INV-6 one establishment rule (fresh summary)", "fixture")
def g12(R, s):
    r = s.nuitka("fixture")
    sm = find(r, "summary", lambda x: x.get("schema_version") == 2)
    R.green("G12 the fixture tree under dev", *r.validate("dev"))
    R.expect("G12 fresh summary: empty stored set, RED by aggregation over its established findings",
             (sm["establishing"], sm["severity"]["level"]) if sm else None, ([], "RED"))


@control("G5r", "INV-30 same-HEAD re-emission is a no-op", "fixture")
def g5r(R, s):
    r = s.clone_of("fixture", "reemit")
    drafts = harness_batch(r, "nuitka_basics", "js")
    r.emit(drafts)
    before = (r.path / core.EVIDENCE).read_bytes(), closure.read_index(r.path)
    a, sk = r.emit(harness_batch(r, "nuitka_basics", "js"))
    after = (r.path / core.EVIDENCE).read_bytes(), closure.read_index(r.path)
    R.expect("G5 second emission at the same HEAD before publish: no byte appended", (a, after), ([], before))
    s.F.render(r)
    codes, lines = r.validate("dev")
    r.publish()
    R.check("V30-pending the unpublished emission is RED under dev", {"INV-30:not-published"}, codes,
            r.validate("dev")[0])


# ================================================================ INV-1, INV-3 (shape, scope)
def _fault_on_finding(R, s, cid, declared, mutate, kind="control"):
    r = s.nuitka_fresh(kind, cid)
    f = find(r, "finding", lambda x: x.get("schema_version") == 2)
    twin = r.validate("dev")[0]
    fault = appended(r, mutate(f))
    return R.check(cid, declared, fault, twin)


@control("V1a", "INV-1", "control")
def v1a(R, s):
    _fault_on_finding(R, s, "V1a severity removed", {"INV-1:missing-field"}, lambda f: setp(f, "severity", None, True))


@control("V1b", "INV-1", "control")
def v1b(R, s):
    _fault_on_finding(R, s, "V1b extra top-level key confidence", {"INV-1:unknown-key"},
                      lambda f: setp(f, "confidence", 1))


@control("V3a", "INV-3", "control")
def v3a(R, s):
    _fault_on_finding(R, s, "V3a ★ a record missing scope", {"INV-1:missing-field"},
                      lambda f: setp(f, "scope", None, True))


@control("V3b", "INV-3", "control")
def v3b(R, s):
    _fault_on_finding(R, s, "V3b scope.inputs absent", {"INV-3:scope-member-absent"},
                      lambda f: setp(f, "scope.inputs", None, True))


@control("V3c", "INV-3", "control")
def v3c(R, s):
    _fault_on_finding(R, s, "V3c oracle statement reworded", {"INV-3:oracle-statement"},
                      lambda f: setp(f, "scope.oracle_statement", "CPython 3.14.7 proves coverage."))


@control("V3d", "INV-3", "control")
def v3d(R, s):
    _fault_on_finding(R, s, "V3d scope.platform.os = n/a", {"INV-3:not-value-or-unknown"},
                      lambda f: setp(f, "scope.platform.os", "n/a"))
    _fault_on_finding(R, s, "V3d scope.platform.os = ''", {"INV-3:not-value-or-unknown"},
                      lambda f: setp(f, "scope.platform.os", ""))


@control("V3e", "INV-3", "control")
def v3e(R, s):
    _fault_on_finding(R, s, "V3e scope.constructs absent", {"INV-3:scope-member-absent"},
                      lambda f: setp(f, "scope.constructs", None, True))
    _fault_on_finding(R, s, "V3e oracle_statement NOT_APPLICABLE on DIFFERENTIAL_TEST", {"INV-3:na-not-permitted"},
                      lambda f: setp(f, "scope.oracle_statement", NA))


# ================================================================ severity, establishment (INV-5/6/15/23)
def zz_repo(s, name, kind="control", case=None, extra_policies=None, verdicts=None, **kw):
    """A control (default) repository with zz-diff registered and its outputs."""
    pols = fac.merge_registry(zz_outputs(), extra_policies or {})
    ctl = ("zz", case or case_of(*NUITKA)) if kind == "control" else None
    prod = zz_producer(s.F.real, verdicts=verdicts) if verdicts else zz_producer(s.F.real)
    return s.F.repo(kind, name, control=ctl, producers=prod, policies=pols, **kw)


def zz_finding(r, prog="AssertsTest", establish=True, **over):
    d = as_producer(harness_finding(r, "nuitka_basics", prog, "js", establish), "zz-diff", r)
    d.update(over)
    return d


def codes_in(msg):
    import re
    return set(re.findall(r"\[((?:INV|IMM|ANC|V1|W)[^\]]*)\]", msg))


def refusal_codes(fn):
    try:
        fn()
    except (write.WriteRefused, fac.SetupError) as e:
        return fac.Reported(codes_in(str(e)) or {"W:refused"})
    return fac.Reported()


def emitted(r, drafts):
    r.emit(drafts)
    r.publish()
    return r


@control("V5a", "INV-5", "control")
def v5a(R, s):
    _fault_on_finding(R, s, "V5a stored info where policy/1 computes RED", {"INV-5:severity-differs"},
                      lambda f: setp(f, "severity.level", "info"))


@control("V5b", "INV-5", "control")
def v5b(R, s):
    def m(f):
        f = setp(f, "severity.policy", {"id": "policy", "version": 9})
        return setp(f, "repro.policy", {"id": "policy", "version": 9})
    _fault_on_finding(R, s, "V5b severity names policy/9 (unregistered)", {"INV-5:unregistered-policy"}, m)


@control("V5c", "INV-5", "control")
def v5c(R, s):
    r = s.nuitka_fresh("control", "v5c")
    twin = r.validate("dev")[0]
    pol = json.loads((r.path / v2.POLICIES).read_text())
    pol["policies"]["policy"]["1"][4]["level"] = "info"           # row 5 (finding inconclusive) edited in place
    r.plant(v2.POLICIES, (json.dumps(pol, indent=2, sort_keys=True) + "\n").encode())
    R.check("V5c policy/1 edited in place (same version)", {"IMM:registry-changed"}, r.validate("dev")[0], twin)


@control("V5d", "INV-5", "control")
def v5d(R, s):
    r = emitted(zz_repo(s, "v5d"), lambda: None) if False else zz_repo(s, "v5d")
    emitted(r, [zz_finding(r, **{"class": "advisory"})])
    f = find(r, "finding")
    R.expect("V5d twin: the honest advisory-class record is stored advisory", f["severity"]["level"], "advisory")
    twin = r.validate("dev")[0]
    R.check("V5d advisory-class record stored RED with a validated reproducer",
            {"INV-5:advisory-red", "INV-5:severity-differs"}, appended(r, setp(f, "severity.level", "RED")), twin)


@control("V5e", "INV-5", "control")
def v5e(R, s):
    r = s.nuitka_fresh("control", "v5e")
    d = harness_finding(r, "nuitka_basics", "AssignmentsTest", "js")
    d["establishing"] = []
    orig = write._derive_severity
    write._derive_severity = lambda ck, rec: {"level": "RED", "policy": dict(v2.POLICY_1)}   # stores what it is told
    try:
        fault = refusal_codes(lambda: r.emit([d]))
    finally:
        write._derive_severity = orig
    R.check("V5e writer mutant that stores a producer-typed severity (raised at write time)",
            {"INV-5:severity-differs", "INV-6:red-without-established"}, fault, write_ok(lambda: r.emit([d])))


@control("V6a", "INV-6", "control")
def v6a(R, s):
    def m(f):
        f = setp(f, "establishing", [])
        return setp(f, "provenance", [{"ref": "model:proposal", "source": "model"}])
    _fault_on_finding(R, s, "V6a ★ a RED record whose evidence is model judgment only",
                      {"INV-6:red-without-established", "INV-5:severity-differs"}, m)


@control("V6b", "INV-6", "control")
def v6b(R, s):
    r = zz_repo(s, "v6b")
    p = zz_finding(r, establish=False, provenance=[{"ref": "model:proposal", "source": "model"}])
    emitted(r, [p])
    P = find(r, "finding")
    d = zz_finding(r, "AssertsTest", establish=False, verdict="match", divergence=None,
                   provenance=[{"ref": "conformance-harness", "source": "tool"},
                               {"ref": "model:proposal", "source": "model"}],
                   establishes=[P["record_id"]], detail={"harness_status": "pass"})
    d["repro"] = dict(d["repro"], configuration=sha(b"reproducer-run"))
    emitted(r, [d])
    Rr = find(r, "finding", lambda x: x["verdict"] == "match")
    R.expect("V6b twin: the non-reproducing reproducer is stored info", Rr["severity"]["level"], "info")
    twin = r.validate("dev")[0]
    R.check("V6b a reproducer that fails to reproduce, RED copied from the proposal",
            {"INV-5:severity-differs", "INV-6:red-without-established"},
            appended(r, setp(Rr, "severity.level", "RED")), twin)


@control("V6c", "INV-6", "control")
def v6c(R, s):
    r = zz_repo(s, "v6c")
    emitted(r, [zz_finding(r, establish=False, provenance=[{"ref": "model:proposal", "source": "model"}])])
    P = find(r, "finding")
    d = zz_finding(r, provenance=[{"ref": "conformance-harness", "source": "tool"},
                                  {"ref": "model:proposal", "source": "model"}], establishes=[P["record_id"]])
    d["repro"] = dict(d["repro"], configuration=sha(b"reproducer-run"))
    emitted(r, [d])
    Rr = find(r, "finding", lambda x: x["establishes"])
    R.expect("G6 model then reproducer: R RED, P advisory, both provenances kept",
             (Rr["severity"]["level"], P["severity"]["level"]), ("RED", "advisory"))
    twin = r.validate("dev")[0]
    R.check("V6c the reproducer drops the model provenance of the proposal it establishes",
            {"INV-6:established-provenance-dropped"},
            appended(r, setp(Rr, "provenance", [{"ref": "conformance-harness", "source": "tool"}])), twin)
    R.green("G6 the same tree under dev before the fault", twin)


def _findings_only(s, name, establish):
    """A control repository where only nuitka/js's findings were written (no summary yet); returns the summary
    draft built in the same batch (same HEAD as its findings)."""
    keep = {}

    def em(r):
        batch = harness_batch(r, "nuitka_basics", "js", establish)
        keep["sm"] = batch[-1]
        fs = batch[:-1]
        if not establish:
            for f in fs:
                f["provenance"] = [{"ref": "model:proposal", "source": "model"}]
        return fs
    r = s.clone_of("control", name, control=("nuitka-js", case_of(*NUITKA)), emit=em)
    ids = [x["record_id"] for x in r.records() if x["record_kind"] == "finding"]
    return r, keep["sm"], ids


def _summary_rec(r, sm, ids, level, establishing=()):
    d = dict(sm, findings=sorted(ids), establishing=list(establishing), schema_version=2, record_hash=None, external=[],
             prev_hash=None, origin=v2.derive_origin(r.marker),
             severity={"level": level, "policy": POLICY})
    d["repro"] = dict(d["repro"], analyser=sm["producer_version"], rules={"registry_version": core.load_registry(r.path).version,
                                                           "assumptions_version": 1}, policy=POLICY, external=[])
    return recompute(d)


@control("V6e", "INV-6", "control")
def v6e(R, s):
    r, sm, ids = _findings_only(s, "v6e", establish=False)
    twin = r.validate("dev")[0]
    orig = v2.own_level
    v2.own_level = lambda rows, inp: "RED" if inp["record_kind"] == "summary" and inp["verdict"] == "diverges" \
        else orig(rows, inp)
    try:
        r.hand_append(_summary_rec(r, sm, ids, "RED"))
        fault = r.validate("dev")[0]
    finally:
        v2.own_level = orig
    R.check("V6e summary over unestablished children, stored RED, under an agreeing policy mutant",
            {"INV-6:red-without-established"}, fault, twin)
    r2, sm2, ids2 = _findings_only(s, "g12b", establish=True)
    r2.hand_append(_summary_rec(r2, sm2, ids2, "RED"))
    R.green("G12 twin: the same summary over established children, RED by aggregation", *r2.validate("dev"))


@control("V6g", "INV-6", "control")
def v6g(R, s):
    r, sm, ids = _findings_only(s, "v6g", establish=True)
    twin = r.validate("dev")[0]
    bad = _summary_rec(r, sm, ids, "RED", [{"form": "aggregated", "produced_by": "self", "ref": sorted(ids)[0]}])
    r.hand_append(bad)
    R.check("V6g a stored aggregated entry", {"INV-6:form-not-storable"}, r.validate("dev")[0], twin)


# ================================================================ links, provenance (INV-19, 24, 25)
def _second_entry(f, mutate):
    """f with a second, corrupted copy of its valid reproducer entry (the valid one keeps it accepted, so only
    the entry's own reason fires)."""
    e2 = mutate(deep(f["establishing"][0]))
    return setp(f, "establishing", v2.as_set(f["establishing"] + [e2]))


@control("V19a", "INV-19", "control")
def v19a(R, s):
    _fault_on_finding(R, s, "V19a establishes names no record", {"INV-19:unresolved"},
                      lambda f: setp(f, "establishes", ["ev2-" + "0" * 64]))


@control("V19b", "INV-19", "control")
def v19b(R, s):
    _fault_on_finding(R, s, "V19b complete_path on a DIFFERENTIAL_TEST record", {"INV-19:form-not-accepted"},
                      lambda f: _second_entry(f, lambda e: {"form": "complete_path", "produced_by": "self",
                                                            "ref": {"steps": []}}))


@control("V19c", "INV-19", "control")
def v19c(R, s):
    _fault_on_finding(R, s, "V19c reproducer result status pass", {"INV-19:payload"},
                      lambda f: _second_entry(f, lambda e: setp(e, "ref.result.status", "pass")))
    _fault_on_finding(R, s, "V19c reproducer input pin differs", {"INV-19:payload"},
                      lambda f: _second_entry(f, lambda e: setp(e, "ref.input.sha256", "e" * 64)))


@control("V24a", "INV-24", "control")
def v24a(R, s):
    r = s.nuitka_fresh("control", "v24a")
    f = find(r, "finding")
    twin = r.validate("dev")[0]
    b = recompute(setp(f, "repro.configuration", sha(b"later")))
    a = recompute(setp(setp(f, "establishes", [b["record_id"]]), "repro.configuration", sha(b"earlier")))
    r.hand_append(a, b)
    R.check("V24a establishes names a record on a later line", {"INV-24:forward-link"}, r.validate("dev")[0], twin)


@control("V24b", "INV-24", "control")
def v24b(R, s):
    _fault_on_finding(R, s, "V24b self in establishes", {"INV-24:self-misplaced"},
                      lambda f: setp(f, "establishes", ["self"]))


@control("V25b", "INV-25", "control")
def v25b(R, s):
    _fault_on_finding(R, s, "V25b reproducer produced_by absent", {"INV-25:produced-by-missing"},
                      lambda f: _second_entry(f, lambda e: {k: v for k, v in e.items() if k != "produced_by"}))
    _fault_on_finding(R, s, "V25b reproducer produced_by UNKNOWN", {"INV-25:produced-by-unknown"},
                      lambda f: _second_entry(f, lambda e: setp(e, "produced_by", UNKNOWN)))


@control("V25c", "INV-25", "control")
def v25c(R, s):
    r = s.nuitka_fresh("control", "v25c")
    fs = [x for x in r.records() if x["record_kind"] == "finding"]
    twin = r.validate("dev")[0]
    other = setp(setp(fs[0], "raw_ref.artifact", "tests/conformance/micropython/baseline.json"),
                 "repro.configuration", sha(b"other run"))
    other = recompute(setp(other, "establishing", []) | {"severity": {"level": "advisory", "policy": POLICY}})
    bad = _second_entry(fs[1], lambda e: setp(e, "produced_by", other["record_id"]))
    bad = recompute(setp(bad, "repro.configuration", sha(b"citing")))
    r.hand_append(other, bad)
    R.check("V25c produced_by names a run whose raw_ref.artifact is another corpus's baseline",
            {"INV-25:run-mismatch"}, r.validate("dev")[0], twin)


@control("V25f", "INV-25", "control")
def v25f(R, s):
    r = s.nuitka_fresh("control", "v25f")
    d = harness_finding(r, "nuitka_basics", "AssertsTest", "js")
    d["establishing"][0]["ref"]["result"]["artifact_sha256"] = sha(b"bytes the run produced")
    d["repro"] = dict(d["repro"], configuration=sha(b"v25f"))
    fault = refusal_codes(lambda: r.emit([d]))
    d2 = harness_finding(r, "nuitka_basics", "AssertsTest", "js")
    d2["repro"] = dict(d2["repro"], configuration=sha(b"v25f"))
    R.check("V25f producer-reported artifact digest differs from the committed blob (write refused)",
            {"INV-25:artifact-digest"}, fault, refusal_codes(lambda: r.emit([d2])))
    r.publish()
    f = find(r, "finding", lambda x: x["repro"]["configuration"] == sha(b"v25f"))
    twin = r.validate("dev")[0]
    R.check("V25f hand-appended arm: forged digest", {"INV-25:artifact-digest"},
            appended(r, _second_entry(f, lambda e: setp(e, "ref.result.artifact_sha256", "f" * 64))), twin)


# ================================================================ repro (INV-11)
@control("V11a", "INV-11", "control")
def v11a(R, s):
    r = zz_repo(s, "v11a")
    emitted(r, [zz_finding(r)])
    f = find(r, "finding")
    twin = r.validate("dev")[0]
    m = setp(setp(setp(setp(f, "verdict", "match"), "divergence", None), "establishing", []),
             "severity.level", "info")
    m = setp(m, "detail", {"harness_status": "pass"})
    R.check("V11a two records with one reproducibility key, match vs diverges", {"INV-11:nondeterministic"},
            appended(r, m), twin)


@control("V11b", "INV-11", "control")
def v11b(R, s):
    _fault_on_finding(R, s, "V11b repro.dependencies = latest", {"INV-11:not-pinned"},
                      lambda f: setp(f, "repro.dependencies", "latest"))


# ================================================================ origin (INV-10, INV-18)
@control("V10b", "INV-10", "control")
def v10b(R, s):
    case = case_of("nuitka_basics", "js", ["AssertsTest"])[1:]
    r = s.clone_of("control", "v10b", control=("one", case),
                   emit=lambda r: [harness_finding(r, "nuitka_basics", "AssertsTest", "js")])
    f = find(r, "finding")
    twin = r.validate("dev")[0]
    man = case_of(*NUITKA)[0]
    bad = setp(setp(f, "scope.subjects", man), "repro.configuration", sha(b"corpus"))
    R.check("V10b a control record whose scope names the corpus, not its registered case",
            {"INV-10:outside-case"}, appended(r, bad), twin)


@control("V18a", "INV-18", "control")
def v18a(R, s):
    _fault_on_finding(R, s, "V18a origin rewritten to production in a control repository",
                      {"INV-18:production-in-control"}, lambda f: setp(f, "origin", {"control_id": None,
                                                                                    "kind": "production"}))


@control("V18c", "INV-18", "control")
def v18c(R, s):
    _fault_on_finding(R, s, "V18c origin absent", {"INV-1:missing-field"}, lambda f: setp(f, "origin", None, True))


@control("V18d", "INV-18", "control")
def v18d(R, s):
    r = s.nuitka_fresh("control", "v18d")
    d = harness_finding(r, "nuitka_basics", "AssertsTest", "js")
    d["repro"] = dict(d["repro"], configuration=sha(b"v18d"))
    orig = write._prepare_v2

    def mutant(root, draft, h, origin, reg, batch_ids=()):
        rec, fs = orig(root, {k: v for k, v in draft.items() if k != "origin"}, h, origin, reg, batch_ids)
        rec["origin"] = {"control_id": None, "kind": "production"}          # accepts the typed origin
        return rec, fs
    write._prepare_v2 = mutant
    try:
        fault = refusal_codes(lambda: r.emit([d]))
    finally:
        write._prepare_v2 = orig
    R.check("V18d writer mutant that accepts an origin argument", {"INV-18:production-in-control"}, fault,
            write_ok(lambda: r.emit([d])))


@control("V18e", "INV-18", "mutated-copy")
def v18e(R, s):
    src = s.nuitka("control")
    m = src.mutated_copy("v18e")
    twin = m.validate("dev")[0]
    m.plant(v2.MARKER, b"unregistered@1\n")
    R.check("V18e marker names an unregistered control id", {"INV-18:unregistered-control",
                                                            "INV-18:control-id-mismatch"}, m.validate("dev")[0], twin)


# ================================================================ assumptions (INV-16)
NCM = "no-concurrent-mutation@1"


@control("V16a", "INV-16", "control")
def v16a(R, s):
    r = zz_repo(s, "v16a", assumptions={"assumptions": {"no-concurrent-mutation": {"1": "No other writer mutates the "
                                                                                    "inputs during the run."}},
                                        "required": {"zz-diff/js/DIFFERENTIAL_TEST": {"1": [NCM]}}})
    d = zz_finding(r)
    d["scope"] = dict(d["scope"], assumptions=[NCM])
    emitted(r, [d])
    f = find(r, "finding")
    twin = r.validate("dev")[0]
    R.check("V16a the record omits its registered required assumption", {"INV-16:required-missing"},
            appended(r, setp(f, "scope.assumptions", [])), twin)


@control("V16c", "INV-16", "control")
def v16c(R, s):
    _fault_on_finding(R, s, "V16c scope.assumptions absent", {"INV-3:scope-member-absent"},
                      lambda f: setp(f, "scope.assumptions", None, True))
    _fault_on_finding(R, s, "V16c scope.assumptions NOT_APPLICABLE", {"INV-3:na-not-permitted"},
                      lambda f: setp(f, "scope.assumptions", NA))


@control("V16d", "INV-16", "control")
def v16d(R, s):
    _fault_on_finding(R, s, "V16d DIFFERENTIAL_TEST record with assumptions UNKNOWN", {"INV-16:unknown-on-resolved"},
                      lambda f: setp(f, "scope.assumptions", UNKNOWN))


@control("V16e", "INV-16", "control")
def v16e(R, s):
    r = s.nuitka_fresh("control", "v16e")
    twin = r.validate("dev")[0]
    a = json.loads((r.path / v2.ASSUMPTIONS).read_text())
    a["required"]["zz-x/js/DIFFERENTIAL_TEST"] = {"1": []}
    a["required"]["engine-differential/pandas:engine=wasm/DIFFERENTIAL_TEST"]["1"] = [NCM]
    r.plant(v2.ASSUMPTIONS, (json.dumps(a, indent=2, sort_keys=True) + "\n").encode())
    R.check("V16e assumptions.json edits a registered required set in place", {"IMM:registry-changed"},
            r.validate("dev")[0], twin)


@control("V16f", "INV-16", "control")
def v16f(R, s):
    _fault_on_finding(R, s, "V16f repro.rules.assumptions_version names a later version than the closure's",
                      {"INV-16:version-differs"}, lambda f: setp(f, "repro.rules.assumptions_version", 2))


# ================================================================ v1 frozen (INV-13)
@control("V13b", "INV-13", "control")
def v13b(R, s):
    from tools.evidence import selftest
    r = s.nuitka_fresh("control", "v13b")
    v1rec = selftest.finding(core.load_registry(r.path), "nuitka_basics", "AssertsTest", "js", r.head())
    fault = refusal(lambda: r.emit([v1rec]), "v1 write after cutover")
    R.check("V13b after the cutover, the writer asked to write a schema_version 1 record", {"W:refused"}, fault,
            write_ok(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1])))


@control("V13c", "INV-13", "mutated-copy")
def v13c(R, s):
    m = s.nuitka("control").mutated_copy("v13c")
    twin = m.validate("dev")[0]
    b = (m.path / core.SCHEMA).read_bytes().replace(b"PythScribe evidence record", b"PythScribe evidence recorD", 1)
    m.plant(core.SCHEMA, b)
    R.check("V13c one byte changed in evidence.schema.json", {"INV-13:schema-pin"}, m.validate("dev")[0], twin)


@control("V13d", "INV-13", "mutated-copy")
def v13d(R, s):
    m = s.nuitka("control").mutated_copy("v13d")
    twin = m.validate("dev")[0]
    d = json.loads((m.path / v2.SCHEMA_V2).read_text())
    d["$defs"]["v1_record"]["required"] = d["$defs"]["v1_record"]["required"] + ["evidence_kind"]
    m.plant(v2.SCHEMA_V2, (json.dumps(d, indent=2) + "\n").encode())
    R.check("V13d the v2 schema made to reject a v1 fixture-corpus line", {"INV-13:fixture"}, m.validate("dev")[0], twin)


# ================================================================ the transaction (INV-30)
@control("V30a", "INV-30", "control")
def v30a(R, s):
    r = s.F.repo("control", "v30a", control=("nuitka-js", case_of(*NUITKA)))
    fs = harness_batch(r, "nuitka_basics", "js")
    r.emit(fs[:1])
    fac.put(r.path / "tests/conformance/nuitka_basics/programs/AssertsTest.py", b"edited")
    fault = refusal(lambda: r.emit(fs[1:2]), "tree not clean")
    r.git("checkout", "--", "tests/conformance/nuitka_basics/programs/AssertsTest.py")
    R.check("V30a a producer input edited between two emissions at one HEAD", {"W:refused"}, fault,
            write_ok(lambda: r.emit(fs[1:2])))


@control("V30b", "INV-30", "control")
def v30b(R, s):
    r = s.F.repo("control", "v30b", control=("nuitka-js", case_of(*NUITKA)))
    fs = harness_batch(r, "nuitka_basics", "js")
    r.emit(fs[:1])
    ip = r.path / closure.INDEX
    good = ip.read_bytes()
    lines = good.split(b"\n")
    e = core.parse_line(lines[-2])
    e["blob_sha256"] = "0" * 64
    fac.put(ip, b"\n".join(lines[:-2] + [core.canonical(e), b""]))
    fault = refusal(lambda: r.emit(fs[1:2]), "pending closure delta differs")
    vcodes = r.validate("dev")[0]
    fac.put(ip, good)
    vtwin = r.validate("dev")[0]
    R.check("V30b a pending closure index line edited (write refused)", {"W:refused"}, fault,
            write_ok(lambda: r.emit(fs[1:2])))
    # the validator's UNFILTERED report on the edited tree against a fixed expectation; the twin is the same
    # tree with the line restored, published (an unpublished tree is RED by INV-30:not-published alone)
    r.publish()
    R.check("V30b validator arm: the edited pending index line", V30B_VALIDATOR, vcodes, r.validate("dev")[0])
    R.expect("V30b the restored, unpublished tree reports only its unpublished state", set(vtwin), V30B_RESTORED)


@control("V30c", "INV-30", "control")
def v30c(R, s):
    r = s.F.repo("control", "v30c", control=("nuitka-js", case_of(*NUITKA)))
    fs = harness_batch(r, "nuitka_basics", "js")
    r.emit(fs[:1])
    stray = r.path / closure.PROJ_DIR / sha(b"stray\n")
    fac.put(stray, b"stray\n")
    fault = refusal(lambda: r.emit(fs[1:2]), "pending file not referenced by the delta")
    stray.unlink()
    R.check("V30c an untracked projection file no index line references", {"W:refused"}, fault,
            write_ok(lambda: r.emit(fs[1:2])))


@control("V30e", "INV-30", "control")
def v30e(R, s):
    r = s.F.repo("control", "v30e", control=("nuitka-js", case_of(*NUITKA)))
    fs = harness_batch(r, "nuitka_basics", "js")
    r.emit(fs[:1])
    fac.put(r.path / "unrelated.txt", "x\n")
    r.git("add", "unrelated.txt")
    r.git("commit", "-q", "-m", "unrelated", "--", "unrelated.txt")
    fault = refusal(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[1:2]), "pending record not written")
    t = s.F.repo("control", "v30et", control=("nuitka-js", case_of(*NUITKA)))
    t.emit(harness_batch(t, "nuitka_basics", "js")[:1])
    R.check("V30e HEAD moved before publish; emission 2 at the new HEAD", {"W:refused"}, fault,
            write_ok(lambda: t.emit(harness_batch(t, "nuitka_basics", "js")[1:2])))


@control("V30h", "INV-30", "control")
def v30h(R, s):
    r = s.F.repo("control", "v30h", control=("nuitka-js", case_of(*NUITKA)))
    r.emit(harness_batch(r, "nuitka_basics", "js")[:1])
    fault = refusal(lambda: write.migrate(root=r.path), "migration requires an empty pending delta")
    r.publish()
    R.check("V30h migration mode invoked with a pending evidence delta", {"W:refused"}, fault,
            write_ok(lambda: write.migrate(root=r.path)))


@control("V30j", "INV-30", "control")
def v30j(R, s):
    r = s.F.repo("control", "v30j", control=("nuitka-js", case_of(*NUITKA)))
    fs = harness_batch(r, "nuitka_basics", "js")
    r.emit(fs[:1])
    s.F.render(r)
    fault = refusal(lambda: r.emit(fs[1:2]), "tree not clean: TRUST.md")
    r.git("checkout", "-q", "HEAD", "--", core.TRUST, core.REPORT)
    R.check("V30j an emission after a render at the same HEAD", {"W:refused"}, fault, write_ok(lambda: r.emit(fs[1:2])))


@control("V30k", "INV-30", "control")
def v30k(R, s):
    r = s.F.repo("control", "v30k", control=("nuitka-js", case_of(*NUITKA)))
    fac.put(r.path / ".gitignore", "assurance/closure/\n", append=True)
    r.commit("ignore")
    fault = refusal(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1]), "matched by an ignore rule")
    r.git("revert", "--no-edit", "HEAD")
    R.check("V30k an ignore rule matching an evidence output path", {"W:refused"}, fault,
            write_ok(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1])))
    t = _first_emitted(s, "v30k2")
    tw = s.F.control_copy(t, "v30k2t")
    new = _new_projections(t)[0]
    fac.put(t.path / ".git" / "info" / "exclude", f"/{new}\n", append=True)
    d = closure.Delta(t.path)
    R.expect("V30k an exact-path rule on one pending projection: the delta still holds it, and the rule is named",
             (new in d.untracked, d.empty(), d.ignored), (True, False, [new]))
    R.check("V30k an exact-path rule on one pending projection refuses publish", {"W:refused"},
            refusal(lambda: write.publish(root=t.path), "matched by an ignore rule: " + new),
            write_ok(lambda: write.publish(root=tw.path)))


# ================================================================ guarantees (INV-4): P2's shape
LEAN_FILES = {"verification/lean-toolchain": b"leanprover/lean4:v4.31.0\n",
              "verification/modules.json": json.dumps({"members": {"A.lean": "a" * 64, "B.lean": "b" * 64,
                                                                   "C.lean": "c" * 64}}, sort_keys=True).encode() + b"\n"}
LEAN_CONSTRUCT = {"theorems": ["A.t1", "B.t2", "C.t3"]}


def lean_model():
    return {"files": [{"path": "verification/lean-toolchain", "sha256": sha(LEAN_FILES["verification/lean-toolchain"])}],
            "toolchain": "leanprover/lean4:v4.31.0"}


def ident(id_, ver, body):
    return {"digest": v2.sha256_obj(body), "id": id_, "version": ver}


def lean_regs():
    return {"models": {"lean-core": {"1": lean_model()}}, "constructs": {"lean-tree": {"1": {"definition": LEAN_CONSTRUCT}}}}


LEAN_CASE = [{"count": 3, "digest": sha(LEAN_FILES["verification/modules.json"]), "ref": "verification/modules.json"}]


def lean_draft(repo, supported=("self",), guarantee=True, **over):
    """P2's v2 summary: FORMAL_PROOF over its registered model, a guarantee supported by itself (S10)."""
    from tools.evidence import selftest
    h = repo.head()
    r = strip_v1(selftest.lean_summary(h, n=3))
    lb = (repo.path / "verification/modules.json").read_bytes()
    sc = base_scope("FORMAL_PROOF", {"count": 3, "digest": sha(lb), "ref": "verification/modules.json"}, None, h,
                    constructs=[ident("lean-tree", 1, LEAN_CONSTRUCT)], model=ident("lean-core", 1, lean_model()))
    sc["versions"]["oracle"] = r["oracle"]
    r.update({"evidence_kind": "FORMAL_PROOF", "scope": sc, "repro": repro(h, sha(lb), "lean"),
              "provenance": [{"ref": "lean-whole-tree-gate", "source": "tool"}], "establishes": [], "establishing": [],
              "guarantee": None})
    if guarantee:
        r["guarantee"] = {"assumptions": [], "model": sc["model"], "property": r["claim"],
                          "scope_digest": v2.guarantee_scope_digest(sc), "supported_by": sorted(supported)}
    r.update(over)
    return r


def lean_repo(s, kind, name):
    ctl = ("lean", LEAN_CASE) if kind == "control" else None
    r = s.F.repo(kind, name, control=ctl, policies=lean_regs(), files=LEAN_FILES)
    r.emit([lean_draft(r)], subject=None)
    r.publish()
    return r, find(r, "summary")


def later(r, tag):
    fac.put(r.path / f"later-{tag}.txt", tag + "\n")
    return r.commit("later " + tag)


def honest_at_later(r, tag, drafts_fn, subject=None):
    """Move HEAD, then the honest writer output for drafts_fn(r) at the new HEAD (nothing written)."""
    later(r, tag)
    return r.honest(drafts_fn(r), subject=subject)


def plant_check(R, cid, declared, r, recs, profile="dev"):
    twin = r.validate(profile)[0]
    r.hand_append(*[recompute(x) for x in recs])
    return R.check(cid, declared, r.validate(profile)[0], twin)


@control("G5", "INV-4/INV-24 P2 emits a guarantee", "fixture")
def g5(R, s):
    r = s.F.repo("fixture", "g5", policies=lean_regs(), files=LEAN_FILES)
    r.emit([lean_draft(r)], subject=None)
    a, _ = r.emit([lean_draft(r)], subject=None)
    R.expect("G5 a second emit at the same HEAD before publishing is a no-op", a, [])
    r.publish()
    g = find(r, "summary")
    ok = g and g["guarantee"]["supported_by"] == ["self"] and g["guarantee"]["property"] == g["claim"]
    R.green("G5 a production FORMAL_PROOF summary, guarantee supported_by [self], published: dev GREEN",
            *r.validate("dev"))
    R.expect("G5 the guarantee is supported_by [self] and states the claim", bool(ok), True)
    R.green("G5 the same tree under public", r.validate("public")[0])


@control("G5b", "INV-4 support by an earlier record", "fixture")
def g5b(R, s):
    r, first = lean_repo(s, "fixture", "g5b")
    later(r, "g5b")
    r.emit([lean_draft(r, supported=("self", first["record_id"]))], subject=None)
    r.publish()
    R.green("G5b a later P2 summary supported by [self, G5's id]: GREEN", *r.validate("dev"))


def _lean_fault(R, s, cid, declared, mutate, supported=("self",)):
    r, g = lean_repo(s, "control", cid[:6])
    rec = honest_at_later(r, cid[:6], lambda rr: [lean_draft(rr, supported=supported)])[0]
    return plant_check(R, cid, declared, r, [mutate(rec, g)])


@control("V4a", "INV-4", "control")
def v4a(R, s):
    r = s.nuitka_fresh("control", "v4a")
    sm = honest_at_later(r, "v4a", lambda rr: harness_batch(rr, "nuitka_basics", "js"), subject="auto")
    g = {"assumptions": [], "model": UNKNOWN, "property": sm[-1]["claim"], "supported_by": ["self"],
         "scope_digest": v2.guarantee_scope_digest(sm[-1]["scope"])}
    plant_check(R, "V4a a DIFFERENTIAL_TEST summary carrying a guarantee", {"INV-4:guarantee-kind"}, r,
                sm[:-1] + [setp(sm[-1], "guarantee", g)])


@control("V4b", "INV-4", "control")
def v4b(R, s):
    def m(rec, g):
        wider = dict(rec["scope"], subjects={"count": 4, "digest": "9" * 64, "ref": "verification/modules.json"})
        return setp(rec, "guarantee.scope_digest", v2.guarantee_scope_digest(wider))
    _lean_fault(R, s, "V4b guarantee scope digest of a module set wider than scope.subjects",
                {"INV-4:guarantee-scope-digest"}, m)


@control("V4c", "INV-4", "control")
def v4c(R, s):
    _lean_fault(R, s, "V4c guarantee absent (instead of null)", {"INV-1:missing-field"},
                lambda rec, g: setp(rec, "guarantee", None, True))


@control("V4d", "INV-4", "control")
def v4d(R, s):
    _lean_fault(R, s, "V4d supported_by empty", {"INV-4:support-empty"},
                lambda rec, g: setp(rec, "guarantee.supported_by", []))
    r = exh_repo(s, "control", "v4d3")
    r.emit([exh_draft(r, guarantee=False, verdict="inconclusive")], subject=None)
    inc = find(r, "finding")
    c = exh_draft(r, supported=("self", inc["record_id"]))
    c["repro"] = dict(c["repro"], configuration=sha(b"carrier"))
    fault = refusal_codes(lambda: r.emit([c], subject=None))
    honest = exh_draft(r, supported=("self",))
    honest["repro"] = dict(honest["repro"], configuration=sha(b"v4d twin"))
    R.check("V4d a supporter with verdict inconclusive (write refused)", {"INV-4:supporter-not-match"}, fault,
            write_ok(lambda: r.emit([honest], subject=None)))


@control("V4e", "INV-4", "control")
def v4e(R, s):
    _lean_fault(R, s, "V4e property not a registered claim (self's claim then differs too)",
                {"INV-4:property-not-registered", "INV-4:supporter-property"},
                lambda rec, g: setp(rec, "guarantee.property", "An unregistered property."))
    _lean_fault(R, s, "V4e guarantee assumptions differ from scope.assumptions",
                {"INV-4:assumptions-differ"}, lambda rec, g: setp(rec, "guarantee.assumptions", ["x@1"]))


@control("V4f", "INV-4/INV-24", "control")
def v4f(R, s):
    r, g = lean_repo(s, "control", "v4f")
    rec = honest_at_later(r, "v4f", lambda rr: [lean_draft(rr, supported=())])[0] if False else None
    later(r, "v4f")
    d = lean_draft(r, supported=("self",))
    base = r.honest([d], subject=None)[0]
    b = setp(base, "guarantee.supported_by", [])
    own = core.record_id({k: v for k, v in b.items() if k != "record_id"})
    b = setp(b, "guarantee.supported_by", [own])
    b["record_id"] = own
    twin = r.validate("dev")[0]
    r.hand_append(b)
    R.check("V4f self-support by the computed id (the id is then not the record's own)",
            {"INV-19:unresolved", "INV-24:id-recompute"}, r.validate("dev")[0], twin)


@control("V4h", "INV-4", "control")
def v4h(R, s):
    _lean_fault(R, s, "V4h only guarantee.model changed", {"INV-4:model-differs"},
                lambda rec, g: setp(rec, "guarantee.model.digest", "0" * 64))


@control("V27b", "INV-27", "control")
def v27b(R, s):
    _lean_fault(R, s, "V27b scope.model names an unregistered model", {"INV-27:unregistered", "INV-4:model-differs"},
                lambda rec, g: setp(setp(rec, "scope.model.id", "nope"), "guarantee.scope_digest",
                                    v2.guarantee_scope_digest(dict(rec["scope"], model=dict(rec["scope"]["model"], id="nope")))))


@control("V24c", "INV-24", "mutated-copy")
def v24c(R, s):
    r, g = lean_repo(s, "control", "v24c")
    later(r, "v24c")
    r.emit([lean_draft(r, supported=("self", g["record_id"]))], subject=None)
    r.publish()
    m = r.mutated_copy("v24c")
    twin = m.validate("public")[0]
    lines = (m.path / core.EVIDENCE).read_bytes().split(b"\n")
    last = core.parse_line(lines[-2])
    last["guarantee"]["supported_by"] = sorted([g["record_id"], g["record_id"].replace("ev2-", "ev2-")])[:1]
    lines[-2] = core.canonical(last)
    m.plant(core.EVIDENCE, b"\n".join(lines))
    R.check("V24c the self entry replaced by an earlier supporter's id, id not recomputed (public)",
            {"INV-24:id-recompute"}, m.validate("public")[0], twin)


# ================================================================ exhaustive (INV-4, INV-27, G16)
D01 = {"construct": {"id": "fragment", "version": 1}, "definition": {"form": "members", "members": [0, 1]}}
D23 = {"construct": {"id": "fragment", "version": 1}, "definition": {"form": "members", "members": [2, 3]}}
FRAG = {"rules": ["r1"]}
FRAG_FILE = {"fragment/r1.py": b"rule r1\n",
             "fragment/MANIFEST.json": json.dumps({"programs": {"r1.py": sha(b"rule r1\n")}}).encode() + b"\n"}


def exh_regs():
    return {"constructs": {"fragment": {"1": {"definition": FRAG}}},
            "domains": {"D01": {"1": D01}, "D23": {"1": D23}}}


def exh_producer(F):
    return zz_producer(F.real, "zz-exh", "exhaustive-check", verdicts=("diverges", "inconclusive", "match"),
                       classes=("deterministic",), binding="tree")


def exh_draft(repo, dom="D01", supported=("self",), enumerated=None, guarantee=True, **over):
    from tools.evidence import selftest
    h = repo.head()
    reg = core.load_registry(repo.path)
    r = strip_v1(selftest.finding(reg, "nuitka_basics", "AssertsTest", "js", h))
    d = D01 if dom == "D01" else D23
    r.update({"producer": "zz-exh", "subject": {"kind": "program", "id": "fragment/r1",
                                                "content_sha256": sha(FRAG_FILE["fragment/r1.py"]),
                                                "implementation": {"name": "pythscribe", "version": f"{fac.V}+g{h[:12]}"},
                                                "subject_commit": h, "release": None},
              "verdict": "match", "divergence": None, "detail": {"harness_status": "pass"},
              "authorship": {"kind": "internal"}, "raw_ref": {"artifact": "fragment/results.json",
                                                              "command": "python check.py", "ledger": None}})
    sp = {"domain": ident(dom, 1, d["definition"]), "size": 2, "enumerated": 2 if enumerated is None else enumerated}
    sc = base_scope("EXHAUSTIVE_FINITE_CHECK", {"path": "fragment/r1.py", "sha256": sha(FRAG_FILE["fragment/r1.py"])},
                    None, h, constructs=[ident("fragment", 1, FRAG)], space=sp)
    sc["versions"]["oracle"] = r["oracle"]
    r.update({"evidence_kind": "EXHAUSTIVE_FINITE_CHECK", "scope": sc, "repro": repro(h, sha(b"frag"), f"exh-{dom}"),
              "provenance": [{"ref": "zz-exh", "source": "tool"}], "establishes": [], "establishing": [], "guarantee": None})
    if guarantee:
        r["guarantee"] = {"assumptions": [], "model": {"space": sp, "subject_build": sc["versions"]["subject_build"]},
                          "property": r["claim"], "scope_digest": v2.guarantee_scope_digest(sc),
                          "supported_by": sorted(supported)}
    r.update(over)
    return r


def exh_repo(s, kind, name):
    ctl = ("exh", [{"path": "fragment/r1.py", "sha256": sha(FRAG_FILE["fragment/r1.py"])}]) if kind == "control" else None
    return s.F.repo(kind, name, control=ctl, producers=exh_producer(s.F), policies=exh_regs(), files=FRAG_FILE)


@control("G16", "INV-4/INV-27 exhaustive guarantee over an identified domain", "fixture")
def g16(R, s):
    r = exh_repo(s, "fixture", "g16")
    r.emit([exh_draft(r)], subject=None)
    first = find(r, "finding")
    d2 = exh_draft(r, supported=("self", first["record_id"]))
    d2["repro"] = dict(d2["repro"], configuration=sha(b"second"))
    r.emit([d2], subject=None)
    r.publish()
    R.green("G16 two match records over D01 at one commit, the second supported by [self, first]: GREEN",
            *r.validate("dev"))


@control("V4j", "INV-4/INV-27", "control")
def v4j(R, s):
    r = exh_repo(s, "control", "v4j")
    d = exh_draft(r, dom="D23", guarantee=False)
    r.emit([d], subject=None)
    sup = find(r, "finding")
    c = exh_draft(r, supported=("self", sup["record_id"]))
    c["repro"] = dict(c["repro"], configuration=sha(b"carrier"))
    fault = refusal_codes(lambda: r.emit([c], subject=None))
    R.check("V4j equal size, different domain (supporter over D23, carrier over D01; write refused)",
            {"INV-4:model-differs", "INV-4:guarantee-scope-digest"}, fault,
            write_ok(lambda: r.emit([exh_draft(r, supported=("self",))], subject=None)))


@control("V4i", "INV-4", "control")
def v4i(R, s):
    r = exh_repo(s, "control", "v4i")
    R.check("V4i an exhaustive guarantee whose space is not fully enumerated (write refused)",
            {"INV-4:model-incomplete"}, refusal_codes(lambda: r.emit([exh_draft(r, enumerated=1)], subject=None)),
            write_ok(lambda: r.emit([exh_draft(r)], subject=None)))


@control("V27a", "INV-27", "control")
def v27a(R, s):
    r = exh_repo(s, "control", "v27a")
    base = r.honest([exh_draft(r, guarantee=False)], subject=None)[0]
    arms = [("unregistered domain id", {"INV-27:unregistered"}, lambda x: setp(x, "scope.space.domain.id", "DXX")),
            ("domain digest differs", {"INV-27:digest"}, lambda x: setp(x, "scope.space.domain.digest", "1" * 64)),
            ("size 3 on D01", {"INV-27:size"}, lambda x: setp(x, "scope.space.size", 3)),
            ("domain construct not in scope.constructs", {"INV-27:construct-not-in-scope"},
             lambda x: setp(x, "scope.constructs", [])),
            ("space with no domain", {"INV-3:scope-member-absent"}, lambda x: setp(x, "scope.space.domain", None, True))]
    for i, (name, decl, mut) in enumerate(arms):
        rr = exh_repo(s, "control", f"v27a{i}")
        b = rr.honest([exh_draft(rr, guarantee=False)], subject=None)[0]
        plant_check(R, f"V27a {name}", decl, rr, [setp(mut(b), "repro.configuration", sha(name.encode()))])
    _ = base


@control("V27f", "INV-27", "control")
def v27f(R, s):
    r = exh_repo(s, "control", "v27f")
    b = r.honest([exh_draft(r, guarantee=False)], subject=None)[0]
    plant_check(R, "V27f a construct whose stored digest differs from the registered definition's",
                {"INV-27:digest", "INV-27:construct-not-in-scope"}, r,
                [setp(b, "scope.constructs", [dict(b["scope"]["constructs"][0], digest="2" * 64)])])


@control("V27e", "INV-27", "control")
def v27e(R, s):
    r = exh_repo(s, "control", "v27e")
    twin = r.validate("dev")[0]
    pol = json.loads((r.path / v2.POLICIES).read_text())
    pol["domains"]["D23"]["1"]["definition"]["members"] = [2, 4]
    r.plant(v2.POLICIES, (json.dumps(pol, indent=2, sort_keys=True) + "\n").encode())
    R.check("V27e a registered domain's definition edited in place", {"IMM:registry-changed"}, r.validate("dev")[0], twin)


# ================================================================ statistical (INV-14, S15), UNKNOWN kind (INV-15)
def stat_producer(F):
    return zz_producer(F.real, "zz-stat", "statistical", verdicts=("diverges", "inconclusive", "match"),
                       classes=("deterministic",), binding="binary")


def stat_draft(repo, n=10, rate=(1, 10), bound=(2, 10), level=(95, 100), pop="D01", **over):
    d = zz_finding(repo, establish=False, verdict="match", divergence=None, detail={"harness_status": "pass"})
    d["producer"] = "zz-stat"
    h = repo.head()
    pin = d["scope"]["subjects"]
    sc = base_scope("STATISTICAL_ESTIMATE", pin, d["oracle"], h, oracle_statement=v2.oracle_statement(d["oracle"]),
                    sample={"population": ident(pop, 1, (D01 if pop == "D01" else D23)["definition"]), "n": n,
                            "rate": {"num": rate[0], "den": rate[1]}, "bound": {"num": bound[0], "den": bound[1]},
                            "level": {"num": level[0], "den": level[1]}})
    sc["inputs"] = {"set": "subjects", "count": 1, "time_limit": 30, "limits": dict(LIMITS)}
    d.update({"evidence_kind": "STATISTICAL_ESTIMATE", "scope": sc})
    d.update(over)
    return d


def stat_repo(s, name):
    return s.F.repo("control", name, control=("stat", case_of(*NUITKA)), producers=stat_producer(s.F),
                    policies=exh_regs())


@control("V14a", "INV-14", "control")
def v14a(R, s):
    r = stat_repo(s, "v14a")
    good = write_ok(lambda: r.emit([stat_draft(r)]))
    R.green("V14a twin: a valid sample at info in a control repository (S15)", good)
    for name, kw in (("n = 0", {"n": 0}), ("den = 0", {"rate": (1, 0)}), ("bound > 1", {"bound": (11, 10)}),
                     ("level = 1", {"level": (100, 100)})):
        rr = stat_repo(s, "v14a" + name[:3])
        fault = refusal_codes(lambda: rr.emit([stat_draft(rr, **kw)]))
        R.check(f"V14a a sample with {name} (write refused)", {"INV-14:sample"}, fault,
                write_ok(lambda: rr.emit([stat_draft(rr)])))


@control("V14c", "INV-14", "control")
def v14c(R, s):
    r = stat_repo(s, "v14c")
    b = r.honest([stat_draft(r)])[0]
    plant_check(R, "V14c a STATISTICAL_ESTIMATE stored RED with no establishing evidence",
                {"INV-6:red-without-established", "INV-5:severity-differs"}, r,
                [setp(setp(b, "severity.level", "RED"), "repro.configuration", sha(b"v14c"))])


@control("V27d", "INV-27", "control")
def v27d(R, s):
    r = stat_repo(s, "v27d")
    f1 = refusal_codes(lambda: r.emit([setp(stat_draft(r), "scope.sample.population", None, True)]))
    f2 = refusal_codes(lambda: r.emit([setp(stat_draft(r), "scope.sample.population.id", "DZZ")]))
    twin = write_ok(lambda: r.emit([stat_draft(r)]))
    R.check("V27d a sample with no population (write refused)", {"INV-3:scope-member-absent"}, f1, twin)
    R.check("V27d a sample naming an unregistered domain (write refused)", {"INV-27:unregistered"}, f2, twin)


@control("V14b", "INV-14", "mutated-copy")
def v14b(R, s):
    m = s.nuitka("fixture").mutated_copy("v14b")
    twin = m.validate("dev")[0]
    twin_pub = m.validate("public")[0]
    reg = json.loads((m.path / core.REGISTRY).read_text())
    reg["producers"].update(stat_producer(s.F))
    reg["registry_version"] += 1
    m.f.n += 0
    m.kind = "control"            # the copy's planted bytes: a new registry version (an append, section 0)
    m.plant(core.REGISTRY, (json.dumps(reg, indent=2, sort_keys=True) + "\n").encode())
    m.kind = "mutated-copy"
    R.check("V14b a statistical producer registered before the cutover, in a tree without a marker (dev)",
            {"INV-14:reserved-early"}, m.validate("dev")[0], twin)
    R.check("V14b the same under public (the HEAD-registry arm)", {"INV-14:reserved-early"},
            m.validate("public")[0], twin_pub)


def unk_draft(repo, **over):
    d = zz_finding(repo, establish=False, verdict="inconclusive", divergence=None,
                   detail={"harness_status": "inconclusive"})
    sc = {m: UNKNOWN for m in v2.SCOPE_TABLE}
    sc.update({"subjects": d["scope"]["subjects"], "platform": dict(PLATFORM), "external": [],
               "oracle_statement": NA, "sample": NA})
    d.update({"evidence_kind": "UNKNOWN", "scope": sc})
    d.update(over)
    return d


@control("V15", "INV-15", "control")
def v15(R, s):
    r = zz_repo(s, "v15")
    r.emit([unk_draft(r)])
    r.publish()
    u = find(r, "finding")
    R.green("V15 twin: the published UNKNOWN-kind tree under dev", *r.validate("dev"))
    R.expect("V15 twin: an UNKNOWN-kind record is advisory", u["severity"]["level"], "advisory")
    rr = zz_repo(s, "v15a")
    b = rr.honest([unk_draft(rr)])[0]
    plant_check(R, "V15a an UNKNOWN-kind record stored info", {"INV-5:severity-differs"}, rr,
                [setp(b, "severity.level", "info")])
    rr = zz_repo(s, "v15b")
    b = rr.honest([unk_draft(rr)])[0]
    plant_check(R, "V15b an UNKNOWN-kind record stored RED with an empty establishing set",
                {"INV-5:severity-differs", "INV-6:red-without-established"}, rr, [setp(b, "severity.level", "RED")])


@control("V22d", "INV-22", "control")
def v22d(R, s):
    r = zz_repo(s, "v22d")
    fault = refusal_codes(lambda: r.emit([unk_draft(r, verdict="diverges", divergence="silent",
                                                   detail={"harness_status": "diverge"})]))
    R.check("V22d a new UNKNOWN-kind record with verdict diverges (write refused)", {"INV-22:verdict-not-allowed"},
            fault, write_ok(lambda: r.emit([unk_draft(r)])))


@control("V2a", "INV-2", "control")
def v2a(R, s):
    r = zz_repo(s, "v2a")
    d = zz_finding(r, establish=False)
    d["evidence_kind"] = "FORMAL_PROOF"
    d["scope"] = base_scope("FORMAL_PROOF", d["scope"]["subjects"], d["oracle"], r.head())
    fault = refusal_codes(lambda: r.emit([d]))
    R.check("V2a a differential producer writes FORMAL_PROOF (write refused)", {"INV-2:kind-not-allowed"}, fault,
            write_ok(lambda: r.emit([zz_finding(r, establish=False)])))
    # PBT over every kind x every mechanism: exactly the 5.1 cells accept (the relation restated here)
    accept = {("differential", "DIFFERENTIAL_TEST"), ("differential", "UNKNOWN")}
    bad = []
    for k in v2.KINDS:
        allowed = k in v2.RELATION["differential"]["kinds"]
        if allowed != (("differential", k) in accept):
            bad.append(k)
    R.expect("V2a PBT: the differential row accepts exactly its section 5.1 cells", bad, [])


@control("V22e", "INV-22", "mutated-copy")
def v22e(R, s):
    m = s.nuitka("control").mutated_copy("v22e")
    twin = m.validate("dev")[0]
    orig = copy.deepcopy(v2.RELATION)
    v2.RELATION["exhaustive-check"]["label"] = "machine-checked"
    try:
        fault = m.validate("dev")[0]
    finally:
        v2.RELATION.clear()
        v2.RELATION.update(orig)
    R.check("V22e the relation widened by one cell in the code (exhaustive-check allowed machine-checked)",
            {"INV-22:relation-fixture"}, fault, twin)


@control("V2b", "INV-2", "mutated-copy")
def v2b(R, s):
    m = s.nuitka("control").mutated_copy("v2b")
    twin = m.validate("dev")[0]
    orig = list(v2.RELATION["differential"]["kinds"])
    v2.RELATION["differential"]["kinds"].append("STATIC_FINDING")
    try:
        fault = m.validate("dev")[0]
    finally:
        v2.RELATION["differential"]["kinds"][:] = orig
    R.check("V2b the kind map widened (differential may emit STATIC_FINDING)", {"INV-22:relation-fixture"}, fault, twin)


@control("V28b", "INV-28", "mutated-copy")
def v28b(R, s):
    m = s.nuitka("control").mutated_copy("v28b")
    twin = m.validate("public")[0]
    orig = v2.CHECKS["closure-git"]
    v2.CHECKS["closure-git"] = (orig[0], True, True, orig[3])
    try:
        fault = m.validate("public")[0]
    finally:
        v2.CHECKS["closure-git"] = orig
    R.check("V28b the check registry places closure-vs-git on public", {"INV-28:check-table"}, fault, twin)


# ================================================================ external evidence (INV-7, 17, 25, 29)
import http.server
import threading


class Responder:
    """A loopback responder a test serves (an input, like a corpus program): path -> (status, delay, headers).
    A route with a ``delay`` never answers within any client deadline: it holds its response past the hang guard
    (``core.HANG_GUARD_S``), so a client observes a timeout however loaded the host is (a fixed sleep raced the
    client's deadline: a starved client could wake to a buffered answer). Every other route answers at once, and
    its client waits under the hang guard (``timeout_for``), so a completed exchange never depends on host speed."""

    #: the client deadline for a route that never answers (any value below the hold works; short keeps it cheap)
    HELD_CLIENT_TIMEOUT = 1.0

    def __init__(self):
        self.routes = {}
        self.hits = []                       # every request path served, in order (what the client actually sent)
        self._never = threading.Event()      # never set: a held route waits on it until the guard passes
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                st, delay, hd = outer.routes.get(self.path, (500, 0, {}))
                if delay:
                    outer._never.wait(core.HANG_GUARD_S)
                self.send_response(st)
                for k, v in hd.items():
                    self.send_header(k, v)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def set(self, canonical, status, delay=0, headers=None):
        self.routes[f"/pkg/{canonical}"] = (status, delay, headers or {})

    def timeout_for(self, canonical):
        """The client deadline for ``canonical``'s route: short for a held route (the timeout IS the observation),
        the hang guard for every route that answers (the completed exchange is)."""
        held = self.routes.get(f"/pkg/{canonical}", (500, 0, {}))[1]
        return self.HELD_CLIENT_TIMEOUT if held else core.HANG_GUARD_S


REG_CLS = {"headers": ["x-registry"], "rules": [
    {"outcome": "confirmed_absence", "when": {"status": [404], "transport": ["completed"]}},
    {"outcome": "confirmed_presence", "when": {"status": [200], "transport": ["completed"]}},
    {"outcome": "auth_failure", "when": {"status": [401, 403], "transport": ["completed"]}},
    {"outcome": "timeout", "when": {"transport": ["connect_timeout", "read_timeout"]}},
    {"outcome": "error", "when": {}}]}
LENIENT = {"headers": ["x-registry"], "rules": [
    {"outcome": "confirmed_absence", "when": {"status": [404, 410], "transport": ["completed"]}},
    {"outcome": "error", "when": {}}]}


def lookup_rule(ver=1, endpoints=(("loop", 1),)):
    return {"classification": {"id": "reg-cls", "version": 1}, "derive": {"form": "subject_id"},
            "endpoints": [{"id": i, "version": v} for i, v in endpoints],
            "wire": {"method": "GET", "target": "/pkg/{canonical}"}}


def ext_regs(services=("pkg",), extra_rule=None):
    return {"classifications": {"reg-cls": {"1": REG_CLS}, "lenient": {"1": LENIENT}},
            "endpoints": {"loop": {"1": {"base": "http://127.0.0.1"}}, "staging": {"1": {"base": "http://127.0.0.1"}}},
            "lookups": {"zz-diff/js": {svc: {"1": lookup_rule()} for svc in services}}, **zz_outputs()}


def ext_repo(s, kind, name, services=("pkg",)):
    ctl = ("ext", case_of(*NUITKA)) if kind == "control" else None
    return s.F.repo(kind, name, control=ctl, producers=zz_producer(s.F.real), policies=ext_regs(services))


def ext_finding(r, resp, prog="AssertsTest", establish_ext=True, service="pkg", reproduce=False):
    d = zz_finding(r, prog, establish=reproduce)
    canon = f"nuitka_basics/{prog}"
    obs = lookup_lib().observe(r.path, "zz-diff", "js", service, canon, port=resp.port,
                               timeout=resp.timeout_for(canon))
    d["_lookups"] = [{"service": service, "observation": obs}]
    if establish_ext:
        d["establishing"] = d["establishing"] + [{"form": "external", "produced_by": "self", "ref": {"lookup": canon}}]
    return d


def lookup_lib():
    from tools.evidence import lookup
    return lookup


def plant_envelope(r, env):
    data = closure.stored_bytes(env)
    h = sha(data)
    r.plant(f"{closure.EXT_DIR}/{h}", data, commit=False)
    return h


def with_entry(rec, entry, establish=True):
    """rec with its external field (and scope/repro lists, and an external establishing entry) replaced."""
    entry = dict(entry)
    entry["id"] = v2.ext_id(entry)
    r = setp(rec, "external", [entry])
    r = setp(r, "scope.external", [entry["id"]])
    r = setp(r, "repro.external", [entry["id"]])
    est = [x for x in r["establishing"] if x.get("form") != "external"]
    if establish:
        est.append({"form": "external", "produced_by": "self", "ref": entry["id"]})
    return setp(r, "establishing", v2.as_set(est))


def envelope_of(r, rec):
    e = rec["external"][0]
    return core.parse_line((r.path / e["envelope_ref"]).read_bytes().rstrip(b"\n"))


@control("G15", "INV-25 production external evidence", "fixture")
def g15(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 404)
    r = ext_repo(s, "fixture", "g15")
    r.emit([ext_finding(r, resp)])
    r.publish()
    f = find(r, "finding")
    R.green("G15 a production lookup (404) cited by an external establishing entry: dev GREEN", *r.validate("dev"))
    R.expect("G15 the 404 lookup is confirmed_absence and the record RED by row 3",
             (f["severity"]["level"], f["external"][0]["outcome"]), ("RED", "confirmed_absence"))
    s._c[("g15", "tree")] = r


@control("G17", "INV-29 two requests in one execution", "fixture")
def g17(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 200)
    resp.set("nuitka_basics/AssignmentsTest", 404)
    r = ext_repo(s, "fixture", "g17")
    a = ext_finding(r, resp, "AssertsTest", establish_ext=False)
    b = ext_finding(r, resp, "AssignmentsTest")
    r.emit([a, b])
    # same-HEAD re-derivation before publish: the client replays the stored observation (INV-30), so the
    # observation is identical and no request reaches the service
    n_hits = len(resp.hits)
    a2 = ext_finding(r, resp, "AssertsTest", establish_ext=False)
    R.expect("G17 replay: a re-derived observation at the same HEAD equals the stored one, no request sent",
             (a2["_lookups"][0]["observation"], len(resp.hits) - n_hits), (a["_lookups"][0]["observation"], 0))
    r.publish()
    fa = find(r, "finding", lambda x: x["subject"]["id"].endswith("AssertsTest"))
    fb = find(r, "finding", lambda x: x["subject"]["id"].endswith("AssignmentsTest"))
    R.green("G17 B (404) and A (200) published: dev GREEN", *r.validate("dev"))
    R.expect("G17 B (404) RED by row 3, A (200, confirmed_presence) advisory",
             (fb["severity"]["level"], fa["severity"]["level"]), ("RED", "advisory"))
    R.green("G17 the same tree under public", r.validate("public")[0])
    s._c[("g17", "tree")] = (r, resp)


def _g17_ctl(s, name):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 200)
    resp.set("nuitka_basics/AssignmentsTest", 404)
    r = ext_repo(s, "control", name)
    a = ext_finding(r, resp, "AssertsTest", establish_ext=False)
    b = ext_finding(r, resp, "AssignmentsTest")
    r.emit([a, b])
    r.publish()
    fa = find(r, "finding", lambda x: x["subject"]["id"].endswith("AssertsTest"))
    fb = find(r, "finding", lambda x: x["subject"]["id"].endswith("AssignmentsTest"))
    return r, resp, fa, fb


def _later_honest(r, resp, prog, status, establish=True, name="x"):
    later(r, name)
    resp.set(f"nuitka_basics/{prog}", status)
    return r.honest([ext_finding(r, resp, prog, establish_ext=establish)])[0]


@control("G7", "INV-7 external outcomes", "control")
def g7(R, s):
    resp = Responder()
    r = ext_repo(s, "control", "g7")
    outs = {}
    for i, (st, delay) in enumerate(((404, 0), (200, 0), (200, 2), (401, 0), (500, 0))):
        later(r, f"g7-{i}")
        resp.set("nuitka_basics/AssertsTest", st, delay)
        d = ext_finding(r, resp, establish_ext=(st == 404 and not delay))
        d["repro"] = dict(d["repro"], configuration=sha(f"g7-{i}".encode()))
        r.emit([d])
        r.publish()
        rec = r.records()[-1]
        outs[rec["external"][0]["outcome"]] = rec["severity"]["level"]
    want = {"confirmed_absence": "RED", "confirmed_presence": "advisory", "timeout": "advisory",
            "auth_failure": "advisory", "error": "advisory"}
    R.green("G7 one envelope per outcome, published: dev GREEN", *r.validate("dev"))
    R.expect("G7 one envelope per outcome; only confirmed_absence makes a record RED", outs, want)
    s._c[("g7", "tree")] = r


@control("V7a", "INV-7/INV-17", "control")
def v7a(R, s):
    resp = Responder()
    r = ext_repo(s, "control", "v7a")
    rec = _later_honest(r, resp, "AssertsTest", 200, establish=False, name="v7a") if False else None
    later(r, "v7a")
    resp.set("nuitka_basics/AssertsTest", 200, 2)
    rec = r.honest([ext_finding(r, resp, establish_ext=False)])[0]
    twin = r.validate("dev")[0]
    e = dict(rec["external"][0], outcome="confirmed_absence")
    e.pop("id")
    bad = with_entry(rec, e)
    r.plant(f"{closure.EXT_DIR}/{rec['external'][0]['envelope_sha256']}",
            closure.stored_bytes(dict(envelope_of(r, rec) if False else
                                      {"execution": {"commit": rec["producer_version"], "origin": rec["origin"],
                                                     "path": "js", "producer": "zz-diff"}})), commit=False) if False else None
    _ = bad
    # the honest record's envelope is not yet on disk (dry run): store the observation the client made
    obs = lookup_lib().observe(r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", port=resp.port,
                               timeout=resp.timeout_for("nuitka_basics/AssertsTest"))
    env = {"execution": {"commit": rec["producer_version"], "origin": rec["origin"], "path": "js",
                         "producer": "zz-diff"}, **obs}
    h = plant_envelope(r, env)
    e = dict(rec["external"][0], envelope_ref=f"{closure.EXT_DIR}/{h}", envelope_sha256=h,
             observed_at=env["observed_at"], outcome="confirmed_absence")
    e.pop("id")
    r.hand_append(recompute(setp(with_entry(rec, e), "severity.level", "advisory")))
    R.check("V7a ★ a registry timeout used as confirmed absence", {"INV-17:outcome-differs"},
            r.validate("dev")[0], twin)


def _planted_variant(R, s, cid, declared, env_mut=None, entry_mut=None, status=404, establish=True, delay=0,
                     corrupt_file=False):
    """An honest lookup record at a fresh HEAD, its envelope stored, then one member of the envelope and/or
    the entry perturbed (ids and hashes recomputed); the planted envelope and line committed by the runner."""
    resp = Responder()
    r = ext_repo(s, "control", cid[:8])
    later(r, cid[:8])
    resp.set("nuitka_basics/AssertsTest", status, delay)
    rec = r.honest([ext_finding(r, resp, establish_ext=establish and status == 404 and not delay)])[0]
    twin = r.validate("dev")[0]
    obs = lookup_lib().observe(r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", port=resp.port,
                               timeout=resp.timeout_for("nuitka_basics/AssertsTest"))
    env = {"execution": {"commit": rec["producer_version"], "origin": rec["origin"], "path": "js",
                         "producer": "zz-diff"}, **obs}
    if env_mut:
        env = env_mut(deep(env))
    h = plant_envelope(r, env)
    e = dict(rec["external"][0], envelope_ref=f"{closure.EXT_DIR}/{h}", envelope_sha256=h,
             observed_at=env.get("observed_at", rec["external"][0]["observed_at"]))
    e.pop("id")
    if entry_mut:
        e = entry_mut(e)
    if corrupt_file:
        fac.put(r.path / closure.EXT_DIR / h, closure.stored_bytes(dict(env, observed_at="2000-01-01T00:00:00Z")))
    # the stored level is the one policy/1 computes once the faulty entry is not accepted (validation V25i/V29a)
    bad = setp(with_entry(rec, e, establish), "severity.level", "advisory")
    r.hand_append(recompute(bad))
    return R.check(cid, declared, r.validate("dev")[0], twin)


@control("V7b", "INV-7", "control")
def v7b(R, s):
    _planted_variant(R, s, "V7b an outcome timeout cited toward RED", {"INV-7:only-absence-supports-red"},
                     status=200, delay=2, entry_mut=lambda e: dict(e, outcome="timeout"))


@control("V7c", "INV-7/INV-17", "control")
def v7c(R, s):
    _planted_variant(R, s, "V7c an envelope whose bytes do not hash to envelope_sha256", {"INV-17:envelope-hash"},
                     corrupt_file=True)
    _planted_variant(R, s, "V7c an envelope storing a body reference (third-party bytes)", {"INV-17:envelope-member"},
                     env_mut=lambda env: dict(env, body_ref="assurance/external/body"))


@control("V7f", "INV-7/INV-25", "control")
def v7f(R, s):
    def em(env):
        env["request"]["canonical"] = "nuitka_basics/Unrelated"
        env["request"]["wire"]["target"] = "/pkg/nuitka_basics/Unrelated"
        return env
    _planted_variant(R, s, "V7f a confirmed_absence entry whose request is an unrelated name",
                     {"INV-7:request-not-derived"}, env_mut=em, entry_mut=lambda e: dict(e, request="nuitka_basics/Unrelated"))


@control("V17a", "INV-17", "control")
def v17a(R, s):
    _planted_variant(R, s, "V17a an empty-body 401 envelope stored as confirmed_absence", {"INV-17:outcome-differs"},
                     status=401, entry_mut=lambda e: dict(e, outcome="confirmed_absence"))


@control("V17b", "INV-17", "control")
def v17b(R, s):
    _planted_variant(R, s, "V17b transport completed with response null", {"INV-17:response-null"},
                     env_mut=lambda env: dict(env, response=None))


@control("V17c", "INV-17", "control")
def v17c(R, s):
    def em(env):
        env["response"]["headers"] = {}
        return env
    _planted_variant(R, s, "V17c a registered header omitted (not null)", {"INV-17:header-absent"}, env_mut=em)


@control("V17d", "INV-17", "control")
def v17d(R, s):
    r = ext_repo(s, "control", "v17d")
    twin = r.validate("dev")[0]
    pol = json.loads((r.path / v2.POLICIES).read_text())
    pol["classifications"]["no-default"] = {"1": {"headers": [], "rules": REG_CLS["rules"][:-1]}}
    pol["policies_version"] += 1
    r.plant(v2.POLICIES, (json.dumps(pol, indent=2, sort_keys=True) + "\n").encode())
    R.check("V17d a classification registered without its default row", {"INV-17:classification-not-total"},
            r.validate("dev")[0], twin)


@control("V25i", "INV-25", "mutated-copy")
def v25i(R, s):
    if ("g7", "tree") not in s._c or ("g15", "tree") not in s._c:
        g7(R, s) if ("g7", "tree") not in s._c else None
        g15(R, s) if ("g15", "tree") not in s._c else None
    g7r, g15r = s._c[("g7", "tree")], s._c[("g15", "tree")]
    ctl = next(x for x in g7r.records() if x.get("external") and x["external"][0]["outcome"] == "confirmed_absence")
    prod = find(g15r, "finding")
    m = g15r.mutated_copy("v25i")
    twin = m.validate("dev")[0]
    cenv = (g7r.path / ctl["external"][0]["envelope_ref"]).read_bytes()
    h = sha(cenv)
    m.plant(f"{closure.EXT_DIR}/{h}", cenv, commit=False)
    e = dict(prod["external"][0], envelope_ref=f"{closure.EXT_DIR}/{h}", envelope_sha256=h,
             observed_at=ctl["external"][0]["observed_at"])
    e.pop("id")
    bad = with_entry(setp(prod, "repro.configuration", sha(b"v25i")), e)
    bad = setp(bad, "severity.level", "advisory")
    m.hand_append(recompute(bad))
    R.check("V25i ★ a control envelope copied into a production tree (the control record not copied)",
            {"INV-25:execution-header"}, m.validate("dev")[0], twin)


@control("V25j", "INV-25", "control")
def v25j(R, s):
    for name, mut, decl in (("absent", lambda x: {k: v for k, v in x.items() if k != "produced_by"},
                             {"INV-25:produced-by-missing"}),
                            ("null", lambda x: dict(x, produced_by=None), {"INV-25:run-mismatch"})):
        resp = Responder()
        r = ext_repo(s, "control", "v25j" + name)
        rec = _later_honest(r, resp, "AssertsTest", 404, name="v25j")
        twin = r.validate("dev")[0]
        obs = lookup_lib().observe(r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", port=resp.port)
        env = {"execution": {"commit": rec["producer_version"], "origin": rec["origin"], "path": "js",
                             "producer": "zz-diff"}, **obs}
        h = plant_envelope(r, env)
        e = dict(rec["external"][0], envelope_ref=f"{closure.EXT_DIR}/{h}", envelope_sha256=h,
                 observed_at=env["observed_at"])
        e.pop("id")
        b = with_entry(rec, e)
        b = setp(b, "establishing", [mut(x) if x["form"] == "external" else x for x in b["establishing"]])
        b = setp(b, "severity.level", "advisory")
        r.hand_append(recompute(b))
        R.check(f"V25j an external establishing entry with produced_by {name}", decl, r.validate("dev")[0], twin)


@control("V25k", "INV-25", "control")
def v25k(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 404)
    r = ext_repo(s, "control", "v25k")
    d = ext_finding(r, resp)
    orig = write._store_external

    def mutant(root, rec, lookups, h, origin):
        return orig(root, rec, lookups, h, {"control_id": None, "kind": "production"})   # a producer-typed header
    write._store_external = mutant
    try:
        fault = refusal_codes(lambda: r.emit([d]))
    finally:
        write._store_external = orig
    R.check("V25k a writer mutant that accepts an execution header from the producer", {"INV-25:execution-header"},
            fault, write_ok(lambda: r.emit([d])))


@control("V29a", "INV-29", "control")
def v29a(R, s):
    r, resp, fa, fb = _g17_ctl(s, "v29a")
    twin = r.validate("dev")[0]
    eb = fb["external"][0]
    e = dict(fa["external"][0], envelope_ref=eb["envelope_ref"], envelope_sha256=eb["envelope_sha256"],
             observed_at=eb["observed_at"], outcome="confirmed_absence")
    e.pop("id")
    bad = setp(with_entry(setp(fa, "repro.configuration", sha(b"v29a")), e), "severity.level", "advisory")
    r.hand_append(recompute(bad))
    R.check("V29a ★ A's finding cites B's unchanged 404 envelope (same execution header)",
            {"INV-29:request-differs"}, r.validate("dev")[0], twin)


@control("V29b", "INV-29", "control")
def v29b(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 200)
    resp.set("nuitka_basics/AssignmentsTest", 404)
    r = ext_repo(s, "control", "v29b")
    a = ext_finding(r, resp, "AssertsTest", establish_ext=False)
    b = ext_finding(r, resp, "AssignmentsTest")
    honest_a = copy.deepcopy(a)
    a["_lookups"] = b["_lookups"]
    fault = refusal(lambda: r.emit([a]), "observation request differs from the entry's request")
    R.check("V29b the writer handed B's observation for A's entry (write refused)", {"W:refused"}, fault,
            write_ok(lambda: r.emit([honest_a])))


@control("V29c", "INV-29", "control")
def v29c(R, s):
    _planted_variant(R, s, "V29c an envelope with no request identity", {"INV-29:request-absent"},
                     env_mut=lambda env: {k: v for k, v in env.items() if k != "request"})
    _planted_variant(R, s, "V29c an envelope without observed_at", {"INV-29:request-absent"},
                     env_mut=lambda env: {k: v for k, v in env.items() if k != "observed_at"})


@control("V29d", "INV-29", "control")
def v29d(R, s):
    def em(e):
        t = e["observed_at"]
        return dict(e, observed_at=t[:-3] + f"{(int(t[-3:-1]) + 1) % 60:02d}Z")
    _planted_variant(R, s, "V29d the entry's observed_at differs from its envelope's by one second",
                     {"INV-29:time-differs"}, entry_mut=em)


@control("V29e", "INV-29", "control")
def v29e(R, s):
    def em(env):
        env["request"]["wire"]["target"] = "/pkg/nuitka_basics/Other"
        return env
    _planted_variant(R, s, "V29e the envelope's wire request is another canonical request's",
                     {"INV-29:wire-differs"}, env_mut=em)


@control("V29g", "INV-29/INV-17", "control")
def v29g(R, s):
    _planted_variant(R, s, "V29g an entry names a lenient registered classification, not the rule's",
                     {"INV-29:classification-not-rule"}, status=404,
                     entry_mut=lambda e: dict(e, classification={"id": "lenient", "version": 1}))


@control("V29h", "INV-29", "control")
def v29h(R, s):
    resp = Responder()
    r = ext_repo(s, "control", "v29h", services=("pkg", "pkg2"))
    later(r, "v29h")
    resp.set("nuitka_basics/AssertsTest", 404)
    rec = r.honest([ext_finding(r, resp)])[0]
    twin = r.validate("dev")[0]
    obs = lookup_lib().observe(r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", port=resp.port)
    env = {"execution": {"commit": rec["producer_version"], "origin": rec["origin"], "path": "js",
                         "producer": "zz-diff"}, **obs}
    h = plant_envelope(r, env)
    e = dict(rec["external"][0], envelope_ref=f"{closure.EXT_DIR}/{h}", envelope_sha256=h,
             observed_at=env["observed_at"], service="pkg2")
    e.pop("id")
    r.hand_append(recompute(setp(with_entry(rec, e), "severity.level", "advisory")))
    R.check("V29h an entry naming S2 whose envelope's request.service is S1", {"INV-29:service-differs"},
            r.validate("dev")[0], twin)


@control("V29i", "INV-29", "control")
def v29i(R, s):
    resp = Responder()
    r = ext_repo(s, "control", "v29i")
    fault = refusal(lambda: _raise_lookup(lambda: lookup_lib().observe(
        r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", base="http://staging.invalid")),
        "lookup endpoint not registered")
    R.check("V29i the recording client configured with an unregistered base URL (refused, nothing stored)",
            {"W:refused"}, fault, write_ok(lambda: _raise_lookup(lambda: lookup_lib().observe(
                r.path, "zz-diff", "js", "pkg", "nuitka_basics/AssertsTest", port=resp.port))))

    def em(env):
        env["request"]["endpoint"] = {"id": "staging", "version": 1}
        return env
    _planted_variant(R, s, "V29i an envelope endpoint registered but not listed by the rule",
                     {"INV-29:endpoint-not-listed"}, env_mut=em)


def _arm2(r, c1_rec, e):
    """V29f arm 2 in a mutated copy, so arm 1's planted line is not in the tree."""
    m = r.mutated_copy("v29f2")
    lines = (m.path / core.EVIDENCE).read_bytes().split(b"\n")
    m.git("checkout", "HEAD~1", "--", core.EVIDENCE)            # drop arm 1's planted line (an edit of the copy)
    m.git("commit", "-q", "-am", "drop arm 1")
    _ = lines
    bad = setp(with_entry(setp(c1_rec, "repro.configuration", sha(b"arm2")), e), "severity.level", "advisory")
    m.kind = "control"
    m.hand_append(recompute(bad))
    m.kind = "mutated-copy"
    return m.validate("public")[0]


def _raise_lookup(fn):
    try:
        return fn()
    except Exception as e:                    # the client's refusal, reported through the writer's channel
        if type(e).__name__ == "LookupRefused":
            raise write.WriteRefused(str(e))
        raise


@control("V29f", "INV-29", "control")
def v29f(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 404)
    r = ext_repo(s, "control", "v29f")
    c1_rec = r.honest([ext_finding(r, resp)])[0]
    r.emit([ext_finding(r, resp)])
    r.publish()
    c1_rec = r.records()[-1]
    pol = json.loads((r.path / v2.POLICIES).read_text())
    pol["lookups"]["zz-diff/js"]["pkg"]["2"] = lookup_rule()
    pol["policies_version"] += 1
    r.plant(v2.POLICIES, (json.dumps(pol, indent=2, sort_keys=True) + "\n").encode())
    resp.set("nuitka_basics/AssertsTest", 404)
    d = ext_finding(r, resp)
    d["repro"] = dict(d["repro"], configuration=sha(b"c2"))
    r.emit([d])
    r.publish()
    twin = r.validate("dev")[0]
    c2_rec = r.records()[-1]
    e = dict(c2_rec["external"][0], lookup={"version": 1})
    e.pop("id")
    R.check("V29f arm 1: a record at C2 naming lookup version 1 (superseded at C2)", {"INV-29:version-not-in-force"},
            appended(r, setp(with_entry(setp(c2_rec, "repro.configuration", sha(b"arm1")), e), "severity.level",
                             "advisory")), twin)
    e = dict(c1_rec["external"][0], lookup={"version": 2})
    e.pop("id")
    m = r.mutated_copy("v29f2t")
    m.git("checkout", "HEAD~1", "--", core.EVIDENCE)            # the copy without arm 1's planted line
    m.git("commit", "-q", "-am", "drop arm 1")
    R.check("V29f arm 2: a record at C1 naming version 2 (registered only after C1)",
            {"INV-29:version-not-in-force"}, _arm2(r, c1_rec, e), m.validate("public")[0])


# ================================================================ migration (INV-12, INV-13, INV-20, INV-21, INV-25)
def v1_era(corpus="nuitka_basics", path="js", extra_files=None):
    """The v1-era history of a migration control: the v1 writer emits a corpus batch, rendered and committed."""
    def fn(repo):
        from tools.evidence import selftest
        if extra_files:
            for rel, b in extra_files.items():
                fac.put(repo.path / rel, b)
            repo.commit("v1-era input")
        h = repo.head()
        fs, sm = selftest.corpus_batch(core.load_registry(repo.path), corpus, path, h)
        write.append(fs + [sm], subject=repo.subject(), root=repo.path)
        repo.f.render(repo)
        repo.commit("evidence: v1 era")
    return fn


def mig_tree(s, kind="control", name="mig", migrate=True, extra_files=None, publish=True):
    ctl = ("mig", case_of(*NUITKA)) if kind == "control" else None
    r = s.F.repo(kind, name, control=ctl, v1_history=v1_era(extra_files=extra_files))
    if migrate:
        write.migrate(root=r.path)
        if publish:
            r.publish("evidence: migration batch")
    return r


def mig_records(r):
    return [x for x in r.records() if x.get("record_kind") == "migration"]


def with_migrate_mutant(fn_mut, target):
    """A migration-mode writer mutant: migrate_v1 altered for the v1 record ``target`` (the writer's own check
    uses the same mutated rule, so the batch is written; the honest validator then judges it)."""
    orig = v2.migrate_v1

    def mut(ck, v1):
        out = orig(ck, v1)
        return fn_mut(out) if v1["record_id"] == target else out
    v2.migrate_v1 = mut
    return orig


def mig_mutant(R, s, cid, declared, fn_mut, pick="summary", profile="dev"):
    r = mig_tree(s, name=cid[:6], migrate=False)
    v1s = [x for x in r.records() if x.get("schema_version") == 1]
    target = next(x for x in v1s if x["record_kind"] == pick)["record_id"]
    orig = with_migrate_mutant(fn_mut, target)
    lc = write._ledger_check

    def unchecked(*a, **k):                             # the mutant also skips the writer's own post-check
        rep, recs, ck, reg = lc(*a, **k)
        return v2.Reporter(), recs, ck, reg
    write._ledger_check = unchecked
    try:
        write.migrate(root=r.path)
    finally:
        v2.migrate_v1 = orig
        write._ledger_check = lc
    # INV-30 (round 2): publish refuses a batch the validator rejects, in migration mode too
    refused = refusal(lambda: r.publish("evidence: migration batch (mutant)"), "publish refused (migration mode")
    t = mig_tree(s, name=cid[:5] + "t", publish=False)
    R.check(f"{cid.split()[0]} publish arm: publish refuses the mutant migration batch", {"W:refused"}, refused,
            write_ok(lambda: t.publish("evidence: migration batch")))
    r.commit_planted("planted: migration batch (mutant)")
    twin = t.validate(profile)[0]
    return R.check(cid, declared, r.validate(profile)[0], twin)


def public_edit(R, s, cid, declared, edit, profile="public"):
    """A mutated copy of a published migration tree with one committed line edited (an edit: public, section 0)."""
    src = s._c.get(("mig", "pub"))
    if src is None:
        src = s._c[("mig", "pub")] = mig_tree(s, name="migpub")
    m = src.mutated_copy(cid[:6])
    twin = m.validate(profile)[0]
    lines = (m.path / core.EVIDENCE).read_bytes().split(b"\n")
    recs = [core.parse_line(x) for x in lines if x]
    i, new = edit(recs)
    lines[i] = core.canonical(new)
    m.kind = "control"
    m.plant(core.EVIDENCE, b"\n".join(lines))
    m.kind = "mutated-copy"
    return R.check(cid, declared, m.validate(profile)[0], twin)


def _first(recs, pred):
    return next(i for i, x in enumerate(recs) if pred(x))


@control("Gm", "INV-12/INV-20 a migration control's GREEN twin", "control")
def gm(R, s):
    r = mig_tree(s, name="gm")
    ms = mig_records(r)
    ok = len(ms) == 3 and all(x["origin"]["kind"] == "control" for x in ms)
    R.green("Gm v1-era history, cutover, migration batch published: dev GREEN", *r.validate("dev"))
    R.expect("Gm three migration records, origin control (M11)", ok, True)
    R.green("Gm the same tree under public", r.validate("public")[0])
    sm = next(x for x in ms if x["scope"]["subjects"].get("ref"))
    R.expect("G12 migrated arm: the migrated summary's stored set is empty and it is RED by aggregation",
             (sm["establishing"], sm["severity"]["level"]), ([], "RED"))


@control("V12a", "INV-12", "control")
def v12a(R, s):
    mig_mutant(R, s, "V12a ★ a migration that guesses a kind (FORMAL_PROOF on a differential summary)",
               {"INV-12:migration-differs", "INV-2:kind-not-allowed"},
               lambda o: dict(o, evidence_kind="FORMAL_PROOF"))


@control("V12b", "INV-12", "control")
def v12b(R, s):
    mig_mutant(R, s, "V12b scope.platform.os = linux where M5 yields UNKNOWN", {"INV-12:migration-differs"},
               lambda o: dict(o, scope=dict(o["scope"], platform=dict(o["scope"]["platform"], os="linux"))),
               pick="finding")


@control("V12e", "INV-12", "control")
def v12e(R, s):
    mig_mutant(R, s, "V12e scope.assumptions [] where M10 yields UNKNOWN",
               {"INV-12:migration-differs", "INV-16:version-differs"},
               lambda o: dict(o, scope=dict(o["scope"], assumptions=[])), pick="finding")
    mig_mutant(R, s, "V12e establishing empty for a diverging finding where M9 yields a reproducer",
               {"INV-12:migration-differs"}, lambda o: dict(o, establishing=[]), pick="finding")


@control("V12c", "INV-12", "control")
def v12c(R, s):
    r = mig_tree(s, name="v12c", migrate=False)
    target = next(x for x in r.records() if x["record_kind"] == "finding")["record_id"]
    orig = write.migrate
    real = v2.migrate_v1
    # mutant: the batch skips one v1 record (the writer writes no migration record for it)
    class Skip(Exception):
        pass
    ck_orig = v2.Checker.record

    def migrate_skip(root=None, today=None):
        v2.Checker._skip = target
        return orig(root=root, today=today)
    import types
    wsrc = write.migrate.__code__
    _ = (wsrc, Skip, types, real, ck_orig)
    recs = r.records()
    write.migrate(root=r.path)
    r.publish("evidence: migration batch")
    lines = (r.path / core.EVIDENCE).read_bytes().split(b"\n")
    m = r.mutated_copy("v12c")
    twin = m.validate("public")[0]
    keep = [ln for ln in lines if not (ln and core.parse_line(ln).get("migrates") == target)]
    m.kind = "control"
    m.plant(core.EVIDENCE, b"\n".join(keep))
    m.kind = "mutated-copy"
    R.check("V12c one v1 record with no migration record (public)", {"INV-12:incomplete"},
            m.validate("public")[0], twin)
    _ = recs
    r2 = mig_tree(s, name="v12c2")
    twin2 = r2.validate("dev")[0]
    dup = mig_records(r2)[0]
    r2.hand_append(dup)
    R.check("V12c a second migration record for one v1 record (a duplicated line)", {"INV-19:duplicate"},
            r2.validate("dev")[0], twin2)


@control("V12d", "INV-12/INV-19", "control")
def v12d(R, s):
    r = mig_tree(s, name="v12d")
    twin = r.validate("dev")[0]
    m = setp(mig_records(r)[0], "migrates", "ev1-" + "0" * 64)
    r.hand_append(recompute(m))
    R.check("V12d a migration record whose migrates names no v1 record", {"INV-19:unresolved"}, r.validate("dev")[0],
            twin)
    r2 = mig_tree(s, name="v24bm")
    twin2 = r2.validate("dev")[0]
    r2.hand_append(recompute(setp(mig_records(r2)[0], "migrates", "self")))
    R.check("V24b self in migrates", {"INV-24:self-misplaced"}, r2.validate("dev")[0], twin2)


@control("V20a", "INV-20", "mutated-copy")
def v20a(R, s):
    def ed(recs):
        i = _first(recs, lambda x: x.get("record_kind") == "migration")
        v1 = next(x for x in recs if x["record_id"] == recs[i]["migrates"])
        return i, recompute(dict(recs[i], producer=v1["producer"], producer_version=v1["producer_version"]))
    public_edit(R, s, "V20a a migration record carrying the historical producer and producer_version",
                {"INV-20:field-not-allowed"}, ed)


@control("V20b", "INV-20", "mutated-copy")
def v20b(R, s):
    def ed(recs):
        i = _first(recs, lambda x: x.get("record_kind") == "migration")
        v1 = next(x for x in recs if x["record_id"] == recs[i]["migrates"])
        return i, recompute(dict(recs[i], producer="conformance-harness", producer_version=recs[i]["operation"]["commit"],
                                 subject=v1["subject"]))
    public_edit(R, s, "V20b a migration record relabelled as a cutover-commit conformance-harness record",
                {"INV-20:field-not-allowed"}, ed)


@control("V20c", "INV-20", "control")
def v20c(R, s):
    r = mig_tree(s, name="v20c", migrate=False)
    tree = core.git_text(r.path, "rev-parse", "HEAD^{tree}")
    orphan = core.git(r.path, "commit-tree", tree, "-m", "orphan", input=b"").stdout.decode().strip()
    orig_head = write.head
    write.head = lambda root: orphan if Path(root) == r.path else orig_head(root)
    try:
        write.migrate(root=r.path)
    finally:
        write.head = orig_head
    R.check("V20c publish refuses the batch (its operation.commit is not HEAD)", {"W:refused"},
            refusal(lambda: r.publish("evidence: migration batch"), "publish refused (migration mode"),
            write_ok(lambda: mig_tree(s, name="v20ct", migrate=True)))
    r.commit_planted("planted: migration batch with a foreign operation.commit")
    t = mig_tree(s, name="v20ct2")
    R.check("V20c (dev) operation.commit not an ancestor of HEAD", {"INV-20:ancestry"}, r.validate("dev")[0],
            t.validate("dev")[0])


@control("V20d", "INV-20", "control")
def v20d(R, s):
    r = mig_tree(s, name="v20d")
    m = {k: v for k, v in mig_records(r)[0].items() if k not in ("record_id", "severity", "origin", "schema_version",
                                                                  "record_hash", "prev_hash")}
    fault = refusal(lambda: r.emit([m]), "migration record outside migration mode")
    R.check("V20d the writer asked to write a migration record in evidence mode", {"W:refused"}, fault,
            write_ok(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1])))


@control("V25h", "INV-25/INV-12", "mutated-copy")
def v25h(R, s):
    def ed(recs):
        i = _first(recs, lambda x: x.get("record_kind") == "migration" and x["establishing"])
        e = deep(recs[i]["establishing"][0])
        src = s._c[("mig", "pub")]
        idx = closure.parse_index(closure.read_index(src.path))[0]
        ent = next(x for x in idx if x["path"] == e["ref"]["result"]["artifact"])
        e["ref"]["result"]["artifact_sha256"] = ent["projection_sha256"]
        return i, recompute(dict(recs[i], establishing=[e]))
    public_edit(R, s, "V25h a migrated reproducer whose artifact_sha256 is the projection's digest",
                {"INV-25:artifact-digest", "INV-12:migration-differs", "INV-6:red-without-established"}, ed)


@control("V6f", "INV-6/INV-12", "mutated-copy")
def v6f(R, s):
    def ed(recs):
        ms = [x for x in recs if x.get("record_kind") == "migration"]
        child = next(x for x in ms if x["establishing"])
        i = _first(recs, lambda x: x.get("record_kind") == "migration" and x["scope"]["subjects"] != UNKNOWN
                   and "ref" in x["scope"]["subjects"])
        return i, recompute(dict(recs[i], establishing=deep(child["establishing"])))
    public_edit(R, s, "V6f the migrated summary given a stored reproducer copied from a child",
                {"INV-12:migration-differs"}, ed)


@control("V13e", "INV-13/INV-28", "mutated-copy")
def v13e(R, s):
    def ed(recs):
        i = _first(recs, lambda x: x.get("schema_version") == 1 and x["record_kind"] == "finding")
        r = deep(recs[i])
        r["detail"]["issues"] = ["#546"]
        return i, r
    public_edit(R, s, "V13e one byte of a v1 line's detail prose changed (public)", {"INV-24:id-recompute"}, ed)
    public_edit(R, s, "V13a the same v1 line rewritten in place (dev: the history walk)",
                {"INV-13:history", "INV-24:id-recompute"}, ed, profile="dev")


@control("V21b", "INV-21", "mutated-copy")
def v21b(R, s):
    src = s._c.get(("mig", "pub")) or s._c.setdefault(("mig", "pub"), mig_tree(s, name="migpub"))
    m = src.mutated_copy("v21b")
    twin = m.validate("dev")[0]
    f = sorted((m.path / closure.PROJ_DIR).iterdir())[0]
    b = f.read_bytes()
    m.kind = "control"
    m.plant(str(f.relative_to(m.path)), b[:-2] + (b"0" if b[-2:-1] != b"0" else b"1") + b"\n")
    m.kind = "mutated-copy"
    R.check("V21b a closure projection with one byte changed", {"INV-21:projection-hash"}, m.validate("dev")[0], twin)


@control("V21c", "INV-21", "mutated-copy")
def v21c(R, s):
    src = s._c.get(("mig", "pub")) or s._c.setdefault(("mig", "pub"), mig_tree(s, name="migpub"))
    m = src.mutated_copy("v21c")
    twin = m.validate("public")[0]
    ip = m.path / closure.INDEX
    lines = [ln for ln in ip.read_bytes().split(b"\n") if ln]
    drop = next(ln for ln in lines if b"corpus.json" in ln)
    m.kind = "control"
    m.plant(closure.INDEX, b"".join(ln + b"\n" for ln in lines if ln != drop))
    m.kind = "mutated-copy"
    R.check("V21c the closure missing a (commit, corpus.json) pair a rule read (public)", {"INV-21:missing-pair"},
            m.validate("public")[0], twin)
    m2 = src.mutated_copy("v21c2")
    twin = m2.validate("dev")[0]
    e, pb = closure.build_entry(m2.path, m2.head(), "README.md", "digest", 1)
    m2.kind = "control"
    closure.write_content_file(m2.path, closure.PROJ_DIR, pb)
    m2.plant(closure.INDEX, core.canonical(e) + b"\n", append=True)
    m2.kind = "mutated-copy"
    R.check("V21c an extra closure pair no rule reads (dev)", {"INV-21:extra-pair"}, m2.validate("dev")[0], twin)


@control("V21d", "INV-21", "control")
def v21d(R, s):
    r = mig_tree(s, name="v21d", migrate=False)
    orig = closure.project

    def mutant(pid, version, raw):
        p = orig(pid, version, raw)
        if pid == "manifest":
            k = sorted(p["programs"])[-1]               # a program no record of the case is about
            p["programs"][k] = "0" * 64                  # the stored projection differs from git's (self-consistent)
        return p
    closure.project = mutant
    try:
        try:
            write.migrate(root=r.path)
            r.publish("evidence: migration batch (mutant)")
        except write.WriteRefused as e:
            R.check("V21d", {"INV-21:closure-git"}, refusal_codes(lambda: (_ for _ in ()).throw(e)),
                    mig_tree(s, name="v21dt").validate("dev")[0])
            return
    finally:
        closure.project = orig
    R.check("V21d (dev) a self-consistent projection that differs from the git object's", {"INV-21:closure-git"},
            r.validate("dev")[0], mig_tree(s, name="v21dt").validate("dev")[0])
    R.green("V21d the same tree under public is GREEN (the stated trust boundary, 6.2)", r.validate("public")[0])


@control("V21e", "INV-21", "mutated-copy")
def v21e(R, s):
    src = s._c.get(("mig", "pub")) or s._c.setdefault(("mig", "pub"), mig_tree(s, name="migpub"))
    m = src.mutated_copy("v21e")
    twin = m.validate("public")[0]
    orig = v2.migrate_v1

    def mut(ck, v1):
        out = orig(ck, v1)
        st, bl, _ = ck.read(v1["producer_version"], v1["raw_ref"]["artifact"], "baseline")
        if st == "ok":
            bl.get("boundaries")                        # a member the baseline projection does not carry
        return out
    v2.migrate_v1 = mut
    try:
        fault = m.validate("public")[0]
    finally:
        v2.migrate_v1 = orig
    R.check("V21e a rule mutant that reads a member outside its file type's projection", {"INV-21:member-outside"},
            fault, twin)


@control("V21f", "INV-21", "control")
def v21f(R, s):
    from tools.evidence import selftest
    progs = dict(selftest.PROGRAMS["nuitka_basics"])
    progs[selftest.SYNTH_TERM] = {"wasm": "match"}
    b = json.loads(fac.fixture_corpus_files()["tests/conformance/nuitka_basics/baseline.json"])
    b["programs"] = progs
    r = mig_tree(s, name="v21f", migrate=False,
                 extra_files={"tests/conformance/nuitka_basics/baseline.json":
                              json.dumps(b, indent=1, sort_keys=True).encode() + b"\n"})
    t = mig_tree(s, name="v21ft", migrate=False)
    R.check("V21f migration mode where a historical baseline carries a scrub term in a selected member (refused)",
            {"W:refused"}, refusal(lambda: write.migrate(root=r.path), "scrub term in a closure projection"),
            write_ok(lambda: write.migrate(root=t.path)))


@control("V30h2", "INV-30", "control")
def v30h2(R, s):
    r = mig_tree(s, name="v30h2", publish=False)
    fault = refusal(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1]), "pending record not written in "
                    "evidence mode at HEAD")
    r.publish()
    R.check("V30h evidence mode invoked with a pending (unpublished) migration batch", {"W:refused"}, fault,
            write_ok(lambda: r.emit(harness_batch(r, "nuitka_basics", "js")[:1])))


@control("V25e", "INV-25", "mutated-copy")
def v25e(R, s):
    src = s._c.get(("mig", "pub")) or s._c.setdefault(("mig", "pub"), mig_tree(s, name="migpub"))
    m = src.mutated_copy("v25e")
    twin = m.validate("public")[0]
    orig = v2.Checker.eff

    def mut(self, rec):
        return rec if rec.get("record_kind") == "migration" else orig(self, rec)   # reads its own absent fields
    v2.Checker.eff = mut
    try:
        fault = m.validate("public")[0]
    finally:
        v2.Checker.eff = orig
    R.check("V25e a validator mutant resolving a migrated reproducer without migrates (killed)",
            {"INV-25:run-mismatch"}, fault, twin)


# ================================================================ artifact forms (G14), static analysis, G9
PROOF_FILES = {"proofs/A.lean": b"theorem A.t1 : False := sorry\n",
               "proofs/MANIFEST.json": json.dumps({"programs": {"A.lean": sha(b"theorem A.t1 : False := sorry\n")}}).encode() + b"\n",
               "proofs/results.json": json.dumps({"results": [{"result": "counterexample", "theorem": "A.t1"}]}).encode() + b"\n",
               **LEAN_FILES}
STATIC_FILES = {"src/a.py": b"x = input()\neval(x)\n",
                "src/MANIFEST.json": json.dumps({"programs": {"a.py": sha(b"x = input()\neval(x)\n")}}).encode() + b"\n",
                "src/report.json": json.dumps({"results": []}).encode() + b"\n"}
EXH_RESULTS = {"fragment/results.json": json.dumps({"results": [{"case": 1, "status": "fail"},
                                                                {"case": 2, "status": "fail"}]}).encode() + b"\n"}
TAINT = {"rules": ["input-to-eval"]}


def forms_regs():
    out = {"outputs": {"zz-proof/js": [{"listing": "proofs/MANIFEST.json", "pattern": "proofs/results.json",
                                        "projection": {"id": "artifact", "version": 1}}],
                       "zz-exh/js": [{"listing": "fragment/MANIFEST.json", "pattern": "fragment/results.json",
                                      "projection": {"id": "artifact", "version": 1}}]},
           "constructs": {"taint": {"1": {"definition": TAINT}}}}
    return fac.merge_registry(fac.merge_registry(lean_regs(), exh_regs()), out)


def forms_producers(F):
    p = {}
    p.update(zz_producer(F.real, "zz-proof", "kernel-replay", classes=("deterministic",), binding="tree",
                         oracle={"name": "lean4-kernel", "version": "4.31.0"}))
    p.update(exh_producer(F))
    p.update(zz_producer(F.real, "zz-static", "static-analysis", classes=("deterministic",), binding="tree",
                         oracle={"name": "pyths-static-analyser", "version": "1"}))
    return p


def forms_repo(s, name, kind="control"):
    case = [{"path": "A.lean", "sha256": sha(PROOF_FILES["proofs/A.lean"])},
            {"path": "fragment/r1.py", "sha256": sha(FRAG_FILE["fragment/r1.py"])},
            {"path": "src/a.py", "sha256": sha(STATIC_FILES["src/a.py"])}]
    return s.F.repo(kind, name, control=("forms", case) if kind == "control" else None, producers=forms_producers(s.F),
                    policies=forms_regs(), files={**PROOF_FILES, **FRAG_FILE, **EXH_RESULTS, **STATIC_FILES})


def proof_draft(r, theorem="A.t1"):
    from tools.evidence import selftest
    h = r.head()
    d = strip_v1(selftest.finding(core.load_registry(r.path), "nuitka_basics", "AssertsTest", "js", h))
    pin = sha(PROOF_FILES["proofs/A.lean"])
    d.update({"producer": "zz-proof", "binding_strength": "machine-checked", "authorship": {"kind": "internal"},
              "oracle": {"name": "lean4-kernel", "version": "4.31.0"}, "detail": {"harness_status": "diverge"},
              "subject": dict(d["subject"], id="proofs/A", content_sha256=pin),
              "raw_ref": {"artifact": "proofs/results.json", "command": "lake build", "ledger": None}})
    sc = base_scope("FORMAL_PROOF", {"path": "A.lean", "sha256": pin}, None, h,
                    constructs=[ident("lean-tree", 1, LEAN_CONSTRUCT)], model=ident("lean-core", 1, lean_model()))
    sc["versions"]["oracle"] = d["oracle"]
    art = "proofs/results.json"
    d.update({"evidence_kind": "FORMAL_PROOF", "scope": sc, "repro": repro(h, pin, "proof"),
              "provenance": [{"ref": "zz-proof", "source": "tool"}], "establishes": [], "guarantee": None,
              "establishing": [{"form": "counterexample", "produced_by": "self", "ref": {
                  "artifact": art, "artifact_sha256": sha((r.path / art).read_bytes()), "commit": h,
                  "theorem": theorem}}]})
    return d


def failed_draft(r, case=1):
    d = exh_draft(r, guarantee=False, verdict="diverges", divergence="silent", detail={"harness_status": "diverge"})
    art = "fragment/results.json"
    d["establishing"] = [{"form": "failed_case", "produced_by": "self", "ref": {
        "artifact": art, "artifact_sha256": sha((r.path / art).read_bytes()), "case": case, "commit": r.head()}}]
    return d


def static_draft(r, resolved=True, pin=None, strength="trusted"):
    from tools.evidence import selftest
    h = r.head()
    d = strip_v1(selftest.finding(core.load_registry(r.path), "nuitka_basics", "AssertsTest", "js", h))
    p = pin or sha(STATIC_FILES["src/a.py"])
    d.update({"producer": "zz-static", "binding_strength": strength, "authorship": {"kind": "internal"},
              "oracle": {"name": "pyths-static-analyser", "version": "1"}, "detail": {"harness_status": "diverge"},
              "subject": dict(d["subject"], id="src/a", content_sha256=p),
              "raw_ref": {"artifact": "src/report.json", "command": "pyths analyse src", "ledger": None}})
    sc = base_scope("STATIC_FINDING", {"path": "src/a.py", "sha256": p}, None, h, constructs=[ident("taint", 1, TAINT)])
    sc["versions"]["oracle"] = d["oracle"]
    d.update({"evidence_kind": "STATIC_FINDING", "scope": sc, "repro": repro(h, p, "static"),
              "provenance": [{"ref": "zz-static", "source": "tool"}], "establishes": [], "guarantee": None,
              "establishing": [{"form": "complete_path", "produced_by": "self", "ref": {"steps": [
                  {"location": {"path": "src/a.py", "sha256": p, "span": [1, 2]}, "resolved": True},
                  {"location": {"path": "src/a.py", "sha256": p, "span": [2, 2]}, "resolved": resolved}]}}]})
    return d


@control("G14", "INV-25 one GREEN record per establishing form", "control")
def g14(R, s):
    r = forms_repo(s, "g14")
    r.emit([proof_draft(r), failed_draft(r), static_draft(r)], subject=None)
    r.publish()
    lv = {x["evidence_kind"]: x["severity"]["level"] for x in r.records()}
    R.green("G14 counterexample, failed_case and complete_path records validate (dev)", *r.validate("dev"))
    R.expect("G14 the three forms are RED by row 3", lv, {"FORMAL_PROOF": "RED", "EXHAUSTIVE_FINITE_CHECK": "RED",
                                                          "STATIC_FINDING": "RED"})
    R.green("G14 the same tree under public", r.validate("public")[0])


@control("V19e", "INV-19/INV-27", "control")
def v19e(R, s):
    r = forms_repo(s, "v19e")
    b = r.honest([failed_draft(r)], subject=None)[0]
    plant_check(R, "V19e a failed_case with case 2 on a D01 record (artifact records case 2 failing)",
                {"INV-19:failed-case-domain"}, r, [_second_entry(b, lambda e: setp(e, "ref.case", 2))])


@control("V19f", "INV-19/INV-28", "control")
def v19f(R, s):
    r = forms_repo(s, "v19f")
    fac.put(r.path / "src/a.py", b"x = 1\n")          # the program changes; the record keeps its pins
    r.commit("src/a.py edited")
    b = r.honest([static_draft(r)], subject=None)[0]
    twin = r.validate("dev")[0]
    r.hand_append(b)
    R.check("V19f (dev) complete_path step bytes do not hash to the step's pin", {"INV-19:input-bytes"},
            r.validate("dev")[0], twin)
    R.green("V19f under public the same tree is GREEN (a dev check, section 6.3)", r.validate("public")[0])


@control("V6d", "INV-6", "control")
def v6d(R, s):
    r = forms_repo(s, "v6d")
    b = r.honest([static_draft(r)], subject=None)[0]
    plant_check(R, "V6d a STATIC_FINDING stored RED with a reported path whose step is unresolved",
                {"INV-19:payload", "INV-6:red-without-established", "INV-5:severity-differs"}, r,
                [setp(b, "establishing.0.ref.steps.1.resolved", False)])


@control("V22a", "INV-22", "control")
def v22a(R, s):
    r = forms_repo(s, "v22a")
    fault = refusal_codes(lambda: r.emit([static_draft(r, strength="tested")], subject=None))
    R.check("V22a a static-analysis producer emits STATIC_FINDING with binding_strength tested (write refused)",
            {"INV-22:label"}, fault, write_ok(lambda: r.emit([static_draft(r)], subject=None)))


def _registry_plant(R, s, cid, declared, mutate):
    m = s.nuitka("control").mutated_copy(cid[:6])
    twin = m.validate("dev")[0]
    reg = json.loads((m.path / core.REGISTRY).read_text())
    mutate(reg)
    reg["registry_version"] += 1
    m.kind = "control"
    m.plant(core.REGISTRY, (json.dumps(reg, indent=2, sort_keys=True) + "\n").encode())
    m.kind = "mutated-copy"
    R.check(cid, declared, m.validate("dev")[0], twin)


@control("V22b", "INV-22", "mutated-copy")
def v22b(R, s):
    _registry_plant(R, s, "V22b an exhaustive-check producer registered with ceiling machine-checked",
                    {"INV-22:ceiling"},
                    lambda reg: reg["producers"].update({k: dict(v, ceiling="machine-checked")
                                                         for k, v in exh_producer(s.F).items()}))


@control("V22c", "INV-22", "mutated-copy")
def v22c(R, s):
    _registry_plant(R, s, "V22c a static-analysis producer whose oracle is CPython", {"INV-22:oracle-not-allowed"},
                    lambda reg: reg["producers"].update(zz_producer(s.F.real, "zz-st2", "static-analysis",
                                                                    binding="tree", classes=("deterministic",))))
    _registry_plant(R, s, "V22c a differential producer naming a reserved analyser name",
                    {"INV-22:oracle-not-allowed"},
                    lambda reg: reg["producers"].update(zz_producer(
                        s.F.real, "zz-d2", oracle={"name": "pyths-static-analyser", "version": "1"})))


G9_MECHS = {"kernel-replay": ("lean4-kernel", "tree"), "bounded-model-check": ("kani", "tree"),
            "audit": ("CPython", "tree"), "exhaustive-check": ("CPython", "tree"),
            "static-analysis": ("pyths-static-analyser", "tree"), "differential": ("CPython", "binary")}


@control("G9", "INV-22 every mechanism row has a GREEN record", "fixture")
def g9(R, s):
    for mech, (oracle, binding) in G9_MECHS.items():
        pid = "zz-g9-" + mech.split("-")[0]
        prod = zz_producer(s.F.real, pid, mech, verdicts=("inconclusive",), classes=("deterministic",),
                           binding=binding, oracle={"name": oracle, "version": "1"})
        r = s.F.repo("fixture", "g9" + mech[:4], producers=prod, policies=zz_outputs(pid))
        d = unk_draft(r)
        d.update({"producer": pid, "binding_strength": v2.RELATION[mech]["label"],
                  "oracle": {"name": oracle, "version": "1"}, "authorship": {"kind": "internal"}})
        r.emit([d], subject="auto" if binding == "binary" else None)
        r.publish()
        R.green(f"G9 {mech}: an UNKNOWN-kind record with the row's label {v2.RELATION[mech]['label']}",
                r.validate("dev")[0])
    R.expect("G9 translation-validation: its row reserves no checker name (a spec gap; no record is constructible)",
             sorted(v2.RELATION["translation-validation"].get("oracles") or []), [])


# ================================================================ policy totality (INV-23), statement map (INV-9)
@control("V23a", "INV-23", "control")
def v23a(R, s):
    r = s.nuitka_fresh("control", "v23a")
    twin = r.validate("dev")[0]
    pol = json.loads((r.path / v2.POLICIES).read_text())
    pol["policies"]["policy2"] = {"1": pol["policies"]["policy"]["1"][:-1]}
    pol["policies_version"] += 1
    r.plant(v2.POLICIES, (json.dumps(pol, indent=2, sort_keys=True) + "\n").encode())
    R.check("V23a a policy registered without its unconditional default row", {"INV-23:not-total"},
            r.validate("dev")[0], twin)


@control("V23b", "INV-23", "control")
def v23b(R, s):
    r = s.F.repo("control", "v23b", control=("nuitka-js", case_of(*NUITKA)),
                 producers=zz_producer(s.F.real, verdicts=("diverges", "match")), policies=zz_outputs())
    sm = as_producer(harness_batch(r, "nuitka_basics", "js")[-1], "zz-diff", r)
    sm.update({"findings": [], "verdict": "match", "divergence": None, "detail": {"status_counts": {}},
               "counts": {"n": 1, "match": 0, "refused": 0, "diverges_silent": 0, "diverges_loud": 0,
                          "inconclusive": 1}})
    b = r.honest([sm])[0]
    R.expect("V23b twin: the summary with an inconclusive program is advisory (row 7)", b["severity"]["level"],
             "advisory")
    plant_check(R, "V23b a summary with counts.inconclusive = 1 stored info", {"INV-5:severity-differs"}, r,
                [setp(b, "severity.level", "info")])


@control("V23c", "INV-23", "control")
def v23c(R, s):
    r = s.nuitka_fresh("control", "v23c")
    recs = honest_at_later(r, "v23c", lambda rr: harness_batch(rr, "nuitka_basics", "js"), subject="auto")
    plant_check(R, "V23c a summary counting a RED finding stored advisory (its own level)",
                {"INV-5:severity-differs"}, r, recs[:-1] + [setp(recs[-1], "severity.level", "advisory")])


@control("V23f", "INV-23", "control")
def v23f(R, s):
    r = s.nuitka("control")
    orig = v2.own_level
    v2.own_level = lambda rows, inp: orig(list(reversed(rows)), inp)          # last-match-wins
    try:
        fault = r.validate("dev")[0]
    finally:
        v2.own_level = orig
    R.check("V23f a decision-list evaluator mutant (last match wins)", {"INV-5:severity-differs",
                                                                         "INV-6:red-without-established"}, fault,
            r.validate("dev")[0])
    rr = zz_repo(s, "v23f2")
    emitted(rr, [zz_finding(rr, **{"class": "advisory"})])
    v2.own_level = lambda rows, inp: orig(rows[2:], inp)                      # skips rows 1-2
    try:
        fault = rr.validate("dev")[0]
    finally:
        v2.own_level = orig
    R.check("V23f a mutant that skips rows 1-2 (an advisory record computed RED)", {"INV-5:severity-differs"},
            fault, rr.validate("dev")[0])


@control("V9d", "INV-9", "mutated-copy")
def v9d(R, s):
    m = s.nuitka("control").mutated_copy("v9d")
    twin = m.validate("dev")[0]
    d = json.loads((m.path / v2.SCHEMA_V2).read_text())
    d["$defs"]["v2_evidence"]["properties"]["confidence"] = {"type": "integer"}
    m.kind = "control"
    m.plant(v2.SCHEMA_V2, (json.dumps(d, indent=2) + "\n").encode())
    m.kind = "mutated-copy"
    R.check("V9d a v2 schema field the statement map does not classify", {"INV-9:statement-map"},
            m.validate("dev")[0], twin)


# ================================================================ links and provenance, more arms
@control("V16b", "INV-16", "control")
def v16b(R, s):
    r = zz_repo(s, "v16b")
    a = json.loads((r.path / v2.ASSUMPTIONS).read_text())
    a["required"].pop("zz-diff/js/DIFFERENTIAL_TEST")
    a["assumptions_version"] += 1
    r.plant(v2.ASSUMPTIONS, (json.dumps(a, indent=2, sort_keys=True) + "\n").encode())
    fault = refusal_codes(lambda: r.emit([zz_finding(r)]))
    r.git("revert", "--no-edit", "HEAD")
    R.check("V16b a record whose (producer, path, kind) has no required entry (write refused)",
            {"INV-16:not-registered"}, fault, write_ok(lambda: r.emit([zz_finding(r)])))


@control("V19d", "INV-19", "control")
def v19d(R, s):
    _fault_on_finding(R, s, "V19d an external establishing entry naming an id not in scope.external",
                      {"INV-19:unresolved"},
                      lambda f: _second_entry(f, lambda e: {"form": "external", "produced_by": "self",
                                                            "ref": "ext-" + "0" * 64}))


@control("V24b2", "INV-24", "control")
def v24b2(R, s):
    _lean_fault(R, s, "V24b self twice in one supported_by", {"INV-1:set-order"},
                lambda rec, g: setp(rec, "guarantee.supported_by", ["self", "self"]))


@control("V25a", "INV-25", "control")
def v25a(R, s):
    base = fac.fixture_corpus_files()["tests/conformance/nuitka_basics/baseline.json"]
    r = s.F.repo("control", "v25a", control=("nuitka-js", case_of(*NUITKA)),
                 files={"tests/assurance/fixtures/ctl_baseline.json": base})
    d = harness_finding(r, "nuitka_basics", "AssertsTest", "js")
    d["establishing"][0]["ref"]["result"]["artifact"] = "tests/assurance/fixtures/ctl_baseline.json"
    d["establishing"][0]["ref"]["result"]["artifact_sha256"] = sha(base)
    R.check("V25a a control failure artifact kept as a fixture, cited with produced_by self (write refused)",
            {"INV-25:not-registered-output"}, refusal_codes(lambda: r.emit([d])),
            write_ok(lambda: r.emit([harness_finding(r, "nuitka_basics", "AssertsTest", "js")])))


@control("V25d", "INV-25", "control")
def v25d(R, s):
    r = zz_repo(s, "v25d")
    emitted(r, [harness_finding(r, "nuitka_basics", "AssertsTest", "js")])
    other = find(r, "finding")
    later(r, "v25d")
    d = zz_finding(r)
    d["establishing"][0]["produced_by"] = other["record_id"]
    fault = refusal_codes(lambda: r.emit([d]))
    R.check("V25d produced_by names an earlier record of another producer (write refused)", {"INV-25:run-mismatch"},
            fault, write_ok(lambda: r.emit([zz_finding(r)])))


# ================================================================ the no-history mirror (G11, INV-21, INV-28)
def g11_trees(s):
    if ("g11", "tree") in s._c:
        return s._c[("g11", "tree")]
    r = s.F.repo("fixture", "g11")
    r.emit(harness_batch(r, "nuitka_basics", "js"))
    r.publish()
    bp = r.path / "tests/conformance/nuitka_basics/baseline.json"
    b = json.loads(bp.read_text())
    b["programs"]["AssertsTest"]["js"] = "match"                   # C2: the baseline changes, the record does not
    fac.put(bp, json.dumps(b, indent=1, sort_keys=True) + "\n")
    r.commit("C2: AssertsTest passes now")
    m = r.mirror("g11")
    s._c[("g11", "tree")] = (r, m)
    return r, m


@control("G11", "INV-21 post-cutover evidence on a no-history mirror", "fixture")
def g11(R, s):
    r, m = g11_trees(s)
    R.green("G11 the fixture tree under dev (closure checked against git at C1)", r.validate("dev")[0])
    R.green("G11 the snapshot (no history) under public with the git-raising wrapper", *m.validate("public"))


@control("V21g", "INV-21", "mutated-copy")
def v21g(R, s):
    r, m0 = g11_trees(s)
    m = m0.mutated_copy("v21g") if False else s.F.mutated_copy(m0, "v21g")
    twin = m.validate("public")[0]
    ip = m.path / closure.INDEX
    lines = [ln for ln in ip.read_bytes().split(b"\n") if ln]
    keep = [ln for ln in lines if b"baseline.json" not in ln]
    m.kind = "control"
    m.plant(closure.INDEX, b"".join(x + b"\n" for x in keep))
    m.kind = "mutated-copy"
    R.check("V21g the mirror's closure entry for (C1, baseline) removed",
            {"INV-21:missing-pair", "INV-5:severity-differs", "INV-6:red-without-established"},
            m.validate("public")[0], twin)


@control("V21h", "INV-21/INV-19", "mutated-copy")
def v21h(R, s):
    r, m = g11_trees(s)
    twin = m.validate("public")[0]
    orig = v2.Checker.read

    def mut(self, commit, path, pid, version=1):
        if pid == "baseline":                       # reads the working tree, not the closure
            raw = (self.root / path).read_bytes()
            return "ok", closure.Projection(pid, closure.project(pid, version, raw)), \
                {"blob_sha256": closure.sha256(raw)}
        return orig(self, commit, path, pid, version)
    v2.Checker.read = mut
    try:
        fault = m.validate("public")[0]
    finally:
        v2.Checker.read = orig
    R.check("V21h a validator mutant that reads result.artifact from the working tree (no git call is made)",
            {"INV-19:payload", "INV-25:artifact-digest", "INV-5:severity-differs", "INV-6:red-without-established",
             "INV-21:extra-pair"}, fault, twin)


@control("V25g", "INV-25/INV-21", "mutated-copy")
def v25g(R, s):
    r, m0 = g11_trees(s)
    m = s.F.mutated_copy(m0, "v25g")
    twin = m.validate("public")[0]
    ip = m.path / closure.INDEX
    out = []
    for ln in [x for x in ip.read_bytes().split(b"\n") if x]:
        e = core.parse_line(ln)
        if e["path"].endswith("baseline.json"):
            e["blob_sha256"] = ("0" if e["blob_sha256"][0] != "0" else "1") + e["blob_sha256"][1:]
        out.append(core.canonical(e))
    m.kind = "control"
    m.plant(closure.INDEX, b"".join(x + b"\n" for x in out))
    m.kind = "mutated-copy"
    R.check("V25g the mirror's blob_sha256 for (C1, baseline) changed by one hex digit (public)",
            {"INV-25:artifact-digest", "INV-5:severity-differs", "INV-6:red-without-established"},
            m.validate("public")[0], twin)


@control("V28a", "INV-28", "mutated-copy")
def v28a(R, s):
    r, m = g11_trees(s)
    from tools.evidence import validate as V
    orig = V.run_v2

    def mut(root, profile, env=None):
        V.history_versions(root)                     # a dev-only read placed under public
        return orig(root, profile, env)
    V.run_v2 = mut
    try:
        fault = m.validate("public")[0]
    finally:
        V.run_v2 = orig
    R.check("V28a a validator mutant that runs the history walk under public (the git-raising wrapper)",
            {"INV-28:git-under-public"}, fault, m.validate("public")[0])


@control("V28c", "INV-28", "mutated-copy")
def v28c(R, s):
    r, m = g11_trees(s)
    from tools.evidence import validate as V
    good = V.ok_line_v2([], "public")
    bad = good.replace("successor, ", "")
    R.check("V28c a public output line that omits one dev-only check", {"INV-28:public-line"},
            fac.codes_of(f"[INV-28:public-line] {x}" for x in v2.public_line_errors(m.path, bad)),
            fac.codes_of(f"[INV-28:public-line] {x}" for x in v2.public_line_errors(m.path, good)))


# ================================================================ cross-origin copies (INV-10, INV-18)
def _copy_record(s, src, dst, rec):
    s.F.copy_closure(src, dst, rec["producer_version"])


@control("V18b", "INV-18", "mutated-copy")
def v18b(R, s):
    ctl = s.nuitka("control")
    m = s.F.mutated_copy(s.nuitka("fixture"), "v18b")
    twin = m.validate("public")[0]
    c = find(ctl, "finding")
    _copy_record(s, ctl, m, c)
    m.kind = "control"
    m.hand_append(c, with_closure=False)
    m.kind = "mutated-copy"
    R.check("V18b a control record copied into a production ledger (public)", {"INV-18:control-outside"},
            m.validate("public")[0], twin)


@control("V10c", "INV-10/INV-25", "mutated-copy")
def v10c(R, s):
    ctl = s.nuitka("control")
    src = s.nuitka_fresh("fixture", "v10csrc")
    later(src, "v10c")
    prod = src.honest([harness_finding(src, "nuitka_basics", "AssertsTest", "js")])[0]
    src.git("add", "-A")
    m = s.F.mutated_copy(src, "v10c")
    twin = m.validate("public")[0]
    c = find(ctl, "finding")
    _copy_record(s, ctl, m, c)
    bad = setp(setp(prod, "establishing.0.produced_by", c["record_id"]), "severity.level", "advisory")
    m.kind = "control"
    m.hand_append(c, with_closure=False)
    m.hand_append(recompute(bad))
    m.kind = "mutated-copy"
    R.check("V10c a production finding whose reproducer produced_by is a copied control record (public)",
            {"INV-25:cross-origin", "INV-18:control-outside"}, m.validate("public")[0], twin)


@control("V10a", "INV-10/INV-4", "mutated-copy")
def v10a(R, s):
    ctl, cg = lean_repo(s, "control", "v10actl")
    src, g = lean_repo(s, "fixture", "v10asrc")
    later(src, "v10a")
    carrier = src.honest([lean_draft(src)], subject=None)[0]
    m = s.F.mutated_copy(src, "v10a")
    twin = m.validate("public")[0]
    _copy_record(s, ctl, m, cg)
    bad = setp(carrier, "guarantee.supported_by", sorted(["self", cg["record_id"]]))
    m.kind = "control"
    m.hand_append(cg, with_closure=False)
    m.hand_append(recompute(bad))
    m.kind = "mutated-copy"
    R.check("V10a a production FORMAL_PROOF guarantee supported by a copied control record (public)",
            {"INV-10:cross-origin", "INV-18:control-outside"}, m.validate("public")[0], twin)


# ================================================================ the setup contract (INV-26, T9)
@control("V26", "INV-26", "fixture")
def v26(R, s):
    fx = s.nuitka("fixture")
    R.check("V26a a registered control's write phase handed a fixture tree (runner refused)", {"W:refused"},
            refusal(lambda: R.write_phase(fx, lambda: None), "control write phase outside a control repository"),
            write_ok(lambda: R.write_phase(s.nuitka("control"), lambda: None)))
    ctl = s.nuitka("control")
    R.check("V26b a test declared fixture that plants a fault (runner refused)", {"W:refused"},
            refusal(lambda: fx.hand_append(find(fx, "finding")), "planted fault in a fixture setup"),
            write_ok(lambda: ctl.mutated_copy("v26bt").plant("x.txt", b"x\n")))
    m = s.F.mutated_copy(fx, "v26c")
    c26 = s.F.repo("control", "v26ct", control=("nuitka-js", case_of(*NUITKA)))
    R.check("V26c the writer invoked on a mutated copy (runner refused)", {"W:refused"},
            refusal(lambda: m.emit(harness_batch(m, "nuitka_basics", "js")), "writer invoked on a mutated copy"),
            write_ok(lambda: c26.emit(harness_batch(c26, "nuitka_basics", "js")[:1])))
    R.check("V26c the writer itself refuses a mutated copy (its sentinel)", {"W:refused"},
            refusal(lambda: write.append_v2(harness_batch(m, "nuitka_basics", "js"), subject=m.subject(), root=m.path),
                    "writer invoked on a mutated copy"),
            write_ok(lambda: write.append_v2(harness_batch(c26, "nuitka_basics", "js")[1:2], subject=c26.subject(),
                                             root=c26.path)))
    roots = fac.audit_roots(s.F.real)
    R.expect("T9 audit: every temporary evidence tree comes from the one initialiser (every harness module)",
             fac.audit_sources(roots), [])
    # the release drills are in the development tree only, as the snapshot script that strips them is
    drills = {"release_drills.py"} if (Path(s.F.real) / core.SNAPSHOT_SCRIPT).is_file() else set()
    R.expect("T9 the audit covers the v1 selftest, the gate tree, the release drills and the v2 selftest",
             {"selftest.py", "_gatetree.py", "selftest_v2.py"} | drills <= {Path(x).name for x in roots}, True)
    planted = s.F.tmp / "second_factory.py"
    fac.put(planted, 'import subprocess\nsubprocess.run(["git", ' + '"in' + 'it", "x"])\n')
    clean = s.F.tmp / "uses_factory.py"
    fac.put(clean, "from tools.evidence import factory\nfactory.Factory('.').repo('control')\n")
    R.check("V26d a test that creates a temporary ledger with its own repository initialisation (T9 audit)", {"INV-26:setup"},
            fac.codes_of(f"[INV-26:setup] {x}" for x in fac.audit_sources([planted])),
            fac.codes_of(f"[INV-26:setup] {x}" for x in fac.audit_sources([clean])))


# ================================================================ P2: the Lean gate's v2 emission (G5 through the driver)
P2_FILES = {"verification/lean-toolchain": b"leanprover/lean4:v4.31.0\n", "verification/lakefile.toml": b"name = \"x\"\n",
            "verification/lake-manifest.json": b"{\"packages\": []}\n", "verification/model-manifest.txt": b"# m\n",
            "verification/formalization.yaml": b"project: fixture\n"}


def p2_regs():
    files = [{"path": p, "sha256": sha(P2_FILES[p])} for p in sorted(P2_FILES) if p != "verification/formalization.yaml"]
    return {"models": {"lean-verified-core": {"1": {"files": files, "toolchain": "leanprover/lean4:v4.31.0"}}},
            "constructs": {"lean-whole-tree": {"1": {"definition": {"covers": "fixture"}}}}}


def p2_driver():
    import importlib.util
    path = Path(fac.__file__).resolve().parents[2] / "verification" / "comparator" / "whole_tree_axiom_gate.py"
    spec = importlib.util.spec_from_file_location("wtag_v2", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.cmd_gate = lambda do_build=True: 0
    mod.lean_kernel_version = lambda: "4.31.0"
    mod.source_theorems = lambda: {"A": ["t1", "t2"], "B": ["t3"]}
    mod.covered_modules = lambda: ["A", "B"]
    return mod


@control("G5p2", "P2 emits a v2 FORMAL_PROOF summary with a guarantee (the real driver)", "fixture")
def g5p2(R, s):
    r = s.F.repo("fixture", "g5p2", policies=p2_regs(), files=P2_FILES)
    drv = p2_driver()
    rc = drv.cmd_emit(do_build=False, root=r.path)
    rc2 = drv.cmd_emit(do_build=False, root=r.path)              # the same HEAD: an identical re-emit, a no-op
    r.publish()
    g = find(r, "summary")
    ok = (rc == 0 and rc2 == 0 and g and g["evidence_kind"] == "FORMAL_PROOF" and g["guarantee"]["supported_by"] == ["self"]
          and g["guarantee"]["property"] == g["claim"] and g["guarantee"]["model"] == g["scope"]["model"]
          and g["severity"]["level"] == "info")
    R.green("G5 (P2) the driver emits one FORMAL_PROOF summary, published: dev GREEN", *r.validate("dev"))
    R.expect("G5 (P2) guarantee [self] over its registered model, info, both emits exit 0", bool(ok), True)
    fac.put(r.path / "verification/lean-toolchain", b"leanprover/lean4:v4.32.0\n")
    r.commit("toolchain bump")
    import contextlib
    err3 = io.StringIO()
    with contextlib.redirect_stderr(err3):              # the driver's refusal line is this control's expected output
        rc3 = drv.cmd_emit(do_build=False, root=r.path)
    refused = [ln for ln in err3.getvalue().splitlines() if ln.startswith("evidence: emit REFUSED: ")]
    R.expect("V27b (P2) after a toolchain change no registered model version pins HEAD: the emit exits 4", (rc3, [
        ln[len("evidence: emit REFUSED: "):][:63] for ln in refused]), (4, [
            "no registered lean-verified-core model version pins HEAD's Lean"]))
    R.note("V27b's expected refusal (a fixture tree whose lean-toolchain was bumped; not the tree under test): "
           + (refused[0] if refused else "(the driver printed no refusal line)"))
    r.git("revert", "--no-edit", "HEAD")
    R.expect("V27b twin: the toolchain restored, the emit exits 0", drv.cmd_emit(do_build=False, root=r.path), 0)


# ================================================================ merge mode (P6, T14)
def _merge(r, other, msg):
    r.git("merge", "--no-ff", "--no-commit", other, check=False)
    write.merge_from(other, root=r.path)
    r.f.render(r)
    r.git("add", "-A")
    r.git("commit", "-q", "-m", msg)


@control("T14", "INV-24/INV-30 merge preserves link order and closure entries", "fixture")
def t14(R, s):
    for order in ("ab", "ba"):
        r = s.F.repo("fixture", "t14" + order)
        base = r.head()
        r.git("checkout", "-q", "-b", "A")
        r.emit(harness_batch(r, "nuitka_basics", "js"))
        r.publish()
        r.git("checkout", "-q", base)
        r.git("checkout", "-q", "-b", "B")
        r.emit(harness_batch(r, "micropython", "js"))
        r.publish()
        first, second = ("A", "B") if order == "ab" else ("B", "A")
        r.git("checkout", "-q", first)
        _merge(r, second, f"merge {second} into {first}")
        recs = r.records()
        pos = {x["record_id"]: i for i, x in enumerate(recs)}
        backward = all(pos.get(f, 10 ** 9) < pos[x["record_id"]] for x in recs for f in x.get("findings") or [])
        idx = [ln for ln in closure.read_index(r.path).split(b"\n") if ln]
        R.green(f"T14 merge {second} into {first}: dev GREEN", *r.validate("dev"))
        R.expect(f"T14 merge {second} into {first}: links backward, closure lines once",
                 (backward, len(idx) - len(set(idx))), (True, 0))


# ================================================================ P3-P5: registered producers with no emitter yet
def _fake_engine(F, name="numba", version="0.61.2"):
    d = F.tmp / "_bin"
    py = d / "fake_engine.py"
    fac.put(py, "import json, sys\nif sys.argv[1:3] == ['-m', 'tools.evidence.engine_probe']:\n"
                  f"    print(json.dumps({{'name': {name!r}, 'version': {version!r}}}, sort_keys=True, separators=(',', ':')))\n"
                  "    sys.exit(0)\nsys.exit(2)\n")
    return fac.launcher(d, "fake_engine", py)


@control("P35", "P3-P5 every registered path accepts a v2 draft through the one writer", "fixture")
def p35(R, s):
    from tools.evidence import selftest
    lock = b"# fixture\nnumba==0.61.2\n"
    r = s.F.repo("fixture", "p35", files={"udfs/requirements.lock": lock})
    reg = core.load_registry(r.path)
    h = r.head()
    for pid, path in (("engine-differential", "pandas:engine=wasm"), ("engine-differential", "polars:engine=wasm"),
                      ("udf-divergence", "pythscribe:wasm"), ("udf-divergence-third-party", "numba:njit")):
        third = reg.producers[pid]["paths"][path]["subject_binding"] == "third-party"
        u = strip_v1(selftest.udf_finding(reg, h, impl_name="numba" if third else "pythscribe", path=path,
                                          producer=pid, detail={"env_lock": "udfs/requirements.lock",
                                                                "env_lock_sha256": sha(lock)} if third else {}))
        if not third:
            u["subject"] = dict(u["subject"], implementation={"name": "pythscribe", "version": f"{fac.V}+g{h[:12]}"},
                                subject_commit=h)
            u["authorship"] = {"kind": "external", "license": "MIT", "source": "https://example.invalid/udfs",
                               "upstream_commit": "8" * 40}
        sc = base_scope("DIFFERENTIAL_TEST", {"path": "u1.py", "sha256": "d" * 64}, u["oracle"], h)
        if third:
            sc["versions"]["subject_build"] = {"implementation": u["subject"]["implementation"], "subject_commit": None}
        u.update({"evidence_kind": "DIFFERENTIAL_TEST", "scope": sc,
                  "repro": {"source": {"commit": h, "digest": "d" * 64}, "dependencies": sha(lock) if third else sha(b"d"),
                            "configuration": sha(path.encode())},
                  "provenance": [{"ref": pid, "source": "tool"}], "establishes": [], "establishing": [], "guarantee": None})
        if third:
            subj = write.EngineRun.start(r.path, "numba", [str(_fake_engine(s.F))], "udfs/requirements.lock")
        else:
            subj = r.subject()
        got = []
        res = write_ok(lambda: got.extend(r.honest([u], subject=subj)))
        R.green(f"P35 {pid}/{path}: a v2 DIFFERENTIAL_TEST draft is written and the tree validates", res)
        R.expect(f"P35 {pid}/{path}: schema 2, advisory (no registered output)",
                 [(x["schema_version"], x["severity"]["level"]) for x in got], [(2, "advisory")])


# ================================================================ render rules (INV-8, INV-9, INV-15, INV-20, INV-23)
def clean_summary(r, unknown_os=False, findings=(), counts=None, **over):
    sm = as_producer(harness_batch(r, "nuitka_basics", "js")[-1], "zz-diff", r)
    sm.update({"findings": list(findings), "verdict": "match", "divergence": None, "detail": {"status_counts": {"pass": 3}},
               "counts": counts or {"n": 3, "match": 3, "refused": 0, "diverges_silent": 0, "diverges_loud": 0,
                                    "inconclusive": 0}})
    if unknown_os:
        sm["scope"] = dict(sm["scope"], platform=dict(sm["scope"]["platform"], os=UNKNOWN))
    sm.update(over)
    return sm


def clean_repo(s, name, unknown_os=True):
    r = zz_repo(s, name, case=case_of(*NUITKA), verdicts=("diverges",))
    r.emit([clean_summary(r, unknown_os)])
    r.publish()
    return r


def edit_report(R, s, cid, declared, edit, src=None):
    src = src or clean_repo(s, cid[:5])
    m = s.F.mutated_copy(src, cid[:6])
    twin = m.validate("dev")[0]
    t = (m.path / core.REPORT).read_text(encoding="utf-8")
    t2 = edit(t)
    assert t2 != t, f"{cid}: the edit did not apply"
    m.kind = "control"
    m.plant(core.REPORT, t2.encode())
    m.kind = "mutated-copy"
    return R.check(cid, declared, m.validate("dev")[0], twin)


def mutant_render(R, s, cid, declared, patch, src=None):
    """A renderer mutant: the views rendered by the mutant and committed; the honest validator judges them."""
    from tools.evidence import render
    src = src or clean_repo(s, cid[:5])
    m = s.F.mutated_copy(src, cid[:6])
    twin = m.validate("dev")[0]
    undo = patch(render)
    try:
        m.f.render(m)
    finally:
        undo()
    m.kind = "control"
    m.commit("mutant render")
    m.kind = "mutated-copy"
    return R.check(cid, declared, m.validate("dev")[0], twin)


def _swap(mod, name, fn):
    orig = getattr(mod, name)
    setattr(mod, name, fn(orig))
    return lambda: setattr(mod, name, orig)


RD = "INV-8:rendering-differs"
CLEAN = "info: no finding within this scope"


@control("V8a", "INV-8", "mutated-copy")
def v8a(R, s):
    edit_report(R, s, "V8a ★ a clean result rendered as safe (REPORT.md hand-edited)", {"INV-8:vocabulary", RD},
                lambda t: t.replace(f"| {CLEAN} |", "| safe |", 1))


@control("V8b", "INV-8", "mutated-copy")
def v8b(R, s):
    mutant_render(R, s, "V8b a renderer mutant that keeps v1's GREEN", {"INV-8:vocabulary", RD},
                  lambda rd: _swap(rd, "severity_cell", lambda o: lambda k, lv: "GREEN" if lv == "info" else o(k, lv)))


@control("V8c", "INV-8", "mutated-copy")
def v8c(R, s):
    mutant_render(R, s, "V8c a clean summary whose Unknowns cell is empty although its scope holds UNKNOWN",
                  {"INV-8:unknowns-cell", RD},
                  lambda rd: _swap(rd, "rows_v2", lambda o: lambda *a, **k: (
                      [tuple(list(x[:11]) + [""] + list(x[12:])) for x in o(*a, **k)[0]], o(*a, **k)[1])))


@control("V8d", "INV-8", "mutated-copy")
def v8d(R, s):
    for i, form in enumerate(("**info**: no finding within this scope", "Info: no finding within this scope",
                              "info (safe)")):
        edit_report(R, s, f"V8d the word restyled as {form!r}", {"INV-8:vocabulary", RD},
                    lambda t, f=form: t.replace(f"| {CLEAN} |", f"| {f} |", 1))


@control("V9a", "INV-9", "mutated-copy")
def v9a(R, s):
    def ed(t):
        lines = t.split("\n")
        for i, ln in enumerate(lines):
            if CLEAN in ln and "ev:" in ln:
                c = ln.split(" | ")
                c[6] = "RED"
                lines[i] = " | ".join(c)
                break
        return "\n".join(lines)
    edit_report(R, s, "V9a a rendering that puts the severity in the Analysis column", {"INV-9:cell-kind", RD}, ed)


@control("V9b", "INV-9", "mutated-copy")
def v9b(R, s):
    edit_report(R, s, "V9b a view that renders deterministic in the Guarantee column", {"INV-9:guarantee-cell", RD},
                lambda t: t.replace(f"| {CLEAN} |  |", f"| {CLEAN} | deterministic |", 1))


@control("V9c", "INV-9", "mutated-copy")
def v9c(R, s):
    def ed(t):
        out = []
        for ln in t.split("\n"):
            if ln.startswith("|"):
                c = ln.split(" | ") if not ln.startswith("|---") else None
                if c is None:
                    ln = "|" + "---|" * (ln.count("|") - 2)
                else:
                    i = next((k for k, x in enumerate(c) if x in ("Guarantee",)), None)
                    if i is None:
                        i = 10
                    c[9] = c[9] + " / " + c[i] if c[i] else c[9]
                    del c[i]
                    ln = " | ".join(c)
            out.append(ln)
        return "\n".join(out)
    edit_report(R, s, "V9c a view with the Guarantee and Severity columns merged into one",
                {"INV-9:column-missing", RD}, ed)


@control("V20e", "INV-20", "mutated-copy")
def v20e(R, s):
    src = s._c.get(("mig", "pub")) or s._c.setdefault(("mig", "pub"), mig_tree(s, name="migpub"))
    mutant_render(R, s, "V20e a renderer mutant that shows the migration operation.commit as the row's build",
                  {"INV-20:rendered-identity", RD},
                  lambda rd: _swap(rd, "rows_v2", lambda o: lambda recs, *a, **k: (
                      [tuple([x[0], "op:" + x[1]] + list(x[2:])) if "via" in x[-1] else x for x in o(recs, *a, **k)[0]],
                      o(recs, *a, **k)[1])), src=src)


@control("V23e", "INV-23", "mutated-copy")
def v23e(R, s):
    r = zz_repo(s, "v23e", case=case_of(*NUITKA))
    f = zz_finding(r, establish=False, verdict="match", divergence=None, detail={"harness_status": "pass"})
    f["scope"] = dict(f["scope"], platform=dict(f["scope"]["platform"], arch=UNKNOWN))
    sm = clean_summary(r, findings=["@0"], counts={"n": 1, "match": 1, "refused": 0, "diverges_silent": 0,
                                                    "diverges_loud": 0, "inconclusive": 0})
    r.emit([f, sm])
    r.publish()
    from tools.evidence import render
    mutant_render(R, s, "V23e an info summary's Unknowns cell omits a counted info finding's extra UNKNOWN",
                  {"INV-8:unknowns-cell", RD},
                  lambda rd: _swap(rd, "rows_v2", lambda o: lambda *a, **k: (
                      [tuple(list(x[:11]) + [x[11].replace("scope.platform.arch, ", "").replace(
                          ", scope.platform.arch", "").replace("scope.platform.arch", "")] + list(x[12:]))
                       for x in o(*a, **k)[0]], o(*a, **k)[1])), src=r)
    _ = render


@control("V15c", "INV-15/INV-23", "control")
def v15c(R, s):
    r = zz_repo(s, "v15c", case=case_of(*NUITKA))
    u = unk_draft(r)
    sm = clean_summary(r, findings=["@0"], counts={"n": 1, "match": 0, "refused": 0, "diverges_silent": 0,
                                                    "diverges_loud": 0, "inconclusive": 1})
    recs = r.honest([u, sm])
    R.expect("V15c twin: a summary counting an UNKNOWN-kind finding aggregates to advisory",
             recs[1]["severity"]["level"], "advisory")
    plant_check(R, "V15c the same summary stored info", {"INV-5:severity-differs"}, r,
                [recs[0], setp(recs[1], "severity.level", "info")])




# ================================================================ remaining constructible controls
CLAIM_A = "The boundary type of the site can be lowered (fixture claim A)."
CLAIM_B = "The boundary conversion of the site preserves values (fixture claim B)."


def two_claim_lean(s, name):
    p = zz_producer(s.F.real, "zz-lean", "kernel-replay", verdicts=("diverges",),
                    classes=("deterministic",), binding="tree", oracle={"name": "lean4-kernel", "version": "4.31.0"})
    p["zz-lean"]["paths"]["js"]["claims"] = sorted([CLAIM_A, CLAIM_B])
    p["zz-lean"]["record_kinds"] = ["finding", "summary"]
    p["zz-lean"]["subject_kinds"] = ["commit", "corpus", "program"]
    return s.F.repo("control", name, control=("lean", LEAN_CASE), producers=p, policies=lean_regs(), files=LEAN_FILES)


def zz_lean_draft(r, claim, supported=("self",), prop=None):
    d = lean_draft(r, supported=supported)
    d.update({"producer": "zz-lean", "path": "js", "claim": claim})
    d["guarantee"] = dict(d["guarantee"], property=prop or claim)
    d["provenance"] = [{"ref": "zz-lean", "source": "tool"}]
    return d


@control("V4g", "INV-4", "control")
def v4g(R, s):
    r = two_claim_lean(s, "v4g")
    r.emit([zz_lean_draft(r, CLAIM_A)], subject=None)
    r.publish()
    a = find(r, "summary")
    later(r, "v4g")
    bad = zz_lean_draft(r, CLAIM_A, supported=("self", a["record_id"]), prop=CLAIM_B)
    good = zz_lean_draft(r, CLAIM_A, supported=("self", a["record_id"]))
    R.check("V4g registered claim B on a carrier about A supported by an A record (write refused)",
            {"INV-4:supporter-property"}, refusal_codes(lambda: r.emit([bad], subject=None)),
            write_ok(lambda: r.emit([good], subject=None)))


# ---------------------------------------------------------------- round 2: the closed scope-value boundary (INV-3/27)
#: the scope members and nested members of spec 5.2 (restated; a member the validator's table drops is still
#: generated here, so the generator cannot shrink with the code under test)
SPEC_SCOPE_MEMBERS = ("subjects", "constructs", "inputs", "space", "model", "assumptions", "platform", "versions",
                      "oracle_statement", "external", "sample")
SPEC_NESTED = {"inputs": ("set", "count", "time_limit", "limits"), "space": ("domain", "size", "enumerated"),
               "platform": ("os", "arch", "js_engine", "oracle_build"),
               "versions": ("subject_build", "analyser", "oracle", "dependencies"),
               "sample": ("population", "n", "rate", "bound", "level")}
#: the wrong JSON values the V3f generator plants (canonical JSON has no floats, so none is listed)
WRONG_VALUES = (None, 0, -1, True, [], {}, "x", [None], {"zz": 1})


#: the scope members whose content (spec 5.2, restated here independently of the validator under test) is a set,
#: so the empty list is a legal value, and those whose content is free text, so "x" is a legal value
V3F_SET_MEMBERS = {("constructs", None), ("assumptions", None), ("external", None), ("versions", "dependencies")}
V3F_TEXT_MEMBERS = {("oracle_statement", None)} | {("platform", k) for k in ("os", "arch", "js_engine", "oracle_build")}


def _v3f_legal(member, nested, w):
    """Whether the spec admits ``w`` for this member (restated, never read from v2.SCOPE_VALUE)."""
    key = (member, nested)
    return (w == [] and key in V3F_SET_MEMBERS) or (w == "x" and key in V3F_TEXT_MEMBERS)


def _v3f_declared(member, nested, w):
    """The exact reason set of one V3f cell: the closed validator's reason, plus the co-reason a malformed
    value necessarily triggers where another rule reads it as an item (a null inside a set member) or where the
    control's registered case binds the member (subjects, INV-10)."""
    if nested is None and member in SPEC_NESTED and not isinstance(w, dict):
        out = {"INV-3:not-value-or-unknown"}
    elif nested is None and member in SPEC_NESTED:      # an object missing every nested member (and any extra key)
        out = {"INV-3:scope-member-absent"} | ({"INV-1:unknown-key"} if w else set())
    else:
        out = {"INV-3:scope-value"}
    if nested is None and member == "assumptions" and w == [None]:
        out.add("INV-16:unregistered-assumption")
    if nested is None and member == "external" and w == [None]:
        out.add("INV-19:unresolved")
    if nested is None and member == "subjects":
        out.add("INV-10:outside-case")
    return out


@control("V3f", "INV-3/INV-27", "control")
def v3f(R, s):
    """Every scope member and nested member x every wrong JSON type, generated from the scope table the
    validator reads (SCOPE_TABLE, NESTED), through the writer; each top-level member's null also through the
    validator on both profiles (hand-appended, committed)."""
    r = s.F.repo("control", "v3f", control=("lean", LEAN_CASE), policies=lean_regs(), files=LEAN_FILES)
    cells, bad = 0, []
    for m in SPEC_SCOPE_MEMBERS:
        for nested in [None] + list(SPEC_NESTED.get(m, ())):
            for w in WRONG_VALUES:
                if _v3f_legal(m, nested, w):
                    continue
                d = lean_draft(r, guarantee=False)
                if nested is None:
                    d["scope"][m] = w
                elif isinstance(d["scope"][m], dict):
                    d["scope"][m][nested] = w
                else:
                    continue
                cells += 1
                got = refusal_codes(lambda: r.emit([d], subject=None))
                want = _v3f_declared(m, nested, w)
                if set(got) != want:
                    bad.append((m, nested, w, sorted(got), sorted(want)))
    R.expect(f"V3f writer: every scope member x wrong JSON type refused with its exact reason set ({cells} cells)",
             bad, [])
    R.expect("V3f the generator covers every member (spec 5.2) and is not empty", (cells >= 4 * len(SPEC_SCOPE_MEMBERS),
             sorted(SPEC_SCOPE_MEMBERS) == sorted(v2.SCOPE_TABLE)), (True, True))
    twin = write_ok(lambda: r.emit([lean_draft(r, guarantee=False)], subject=None))
    r.publish()
    R.green("V3f twin: the honest FORMAL_PROOF draft is written and published", twin)
    base = find(r, "summary")
    for profile in ("dev", "public"):
        for m in SPEC_SCOPE_MEMBERS:
            t = s.F.repo("control", f"v3f{profile[0]}{m[:6]}", control=("lean", LEAN_CASE), policies=lean_regs(),
                         files=LEAN_FILES)
            t.emit([lean_draft(t, guarantee=False)], subject=None)
            t.publish()
            tw = t.validate(profile)[0]
            honest = honest_at_later(t, f"v3f{m}", lambda rr: [lean_draft(rr, guarantee=False)])[0]
            plant = setp(honest, f"scope.{m}", None)
            R.check(f"V3f ({profile}) scope.{m} = null, hand-appended", _v3f_declared(m, None, None),
                    appended(t, plant, profile), tw)
    _ = base


@control("V4k", "INV-4/INV-3/INV-27", "control")
def v4k(R, s):
    """The review's witness: G5's fresh Lean shape with scope.model and guarantee.model both null and the
    guarantee scope digest recomputed; refused at write time and RED on both validator profiles."""
    r = s.F.repo("control", "v4k", control=("lean", LEAN_CASE), policies=lean_regs(), files=LEAN_FILES)

    def witness(rr):
        d = lean_draft(rr)
        d["scope"]["model"] = None
        d["guarantee"] = dict(d["guarantee"], model=None, scope_digest=v2.guarantee_scope_digest(d["scope"]))
        return d
    want = {"INV-3:scope-value", "INV-4:model-incomplete"}
    fault = refusal_codes(lambda: r.emit([witness(r)], subject=None))
    R.check("V4k writer: scope.model = guarantee.model = null, digest recomputed (write refused)", want, fault,
            write_ok(lambda: r.emit([lean_draft(r)], subject=None)))
    r.publish()
    tw = {p_: r.validate(p_)[0] for p_ in ("dev", "public")}
    g = honest_at_later(r, "v4k", lambda rr: [lean_draft(rr)])[0]
    bad = setp(g, "scope.model", None)
    bad["guarantee"] = dict(bad["guarantee"], model=None, scope_digest=v2.guarantee_scope_digest(bad["scope"]))
    r.hand_append(recompute(bad))
    for profile in ("dev", "public"):
        R.check(f"V4k ({profile}) the same record hand-appended", want, r.validate(profile)[0], tw[profile])
    # the guarantee relation reads only a VALIDATED, registered model: a well-shaped but unregistered model
    r2 = s.F.repo("control", "v4k2", control=("lean", LEAN_CASE), policies=lean_regs(), files=LEAN_FILES)
    d = lean_draft(r2)
    unreg = ident("lean-core", 9, lean_model())
    d["scope"]["model"] = unreg
    d["guarantee"] = dict(d["guarantee"], model=unreg, scope_digest=v2.guarantee_scope_digest(d["scope"]))
    R.check("V4k an unregistered model on both sides (write refused)", {"INV-27:unregistered", "INV-4:model-incomplete"},
            refusal_codes(lambda: r2.emit([d], subject=None)), write_ok(lambda: r2.emit([lean_draft(r2)], subject=None)))


@control("V4l", "INV-4", "control")
def v4l(R, s):
    """The review's witness for the carrier: a B record published; at the next commit a carrier whose claim is A,
    whose guarantee property is B and whose support is ONLY the earlier B record (no ``self``). The relation
    applies to the carrier unconditionally."""
    r = two_claim_lean(s, "v4l")
    r.emit([zz_lean_draft(r, CLAIM_B)], subject=None)
    r.publish()
    b = find(r, "summary")
    later(r, "v4l")
    for sup, tag in (((b["record_id"],), "without self"), (("self", b["record_id"]), "with self")):
        if tag == "with self":
            r.publish()
            later(r, "v4l2")
        bad = zz_lean_draft(r, CLAIM_A, supported=sup, prop=CLAIM_B)
        good = zz_lean_draft(r, CLAIM_B, supported=sup)
        good["repro"] = dict(good["repro"], configuration=sha(f"v4l {tag}".encode()))
        R.check(f"V4l carrier claim A, guarantee B, supported_by [{tag}] the B record (write refused)",
                {"INV-4:supporter-property"}, refusal_codes(lambda: r.emit([bad], subject=None)),
                write_ok(lambda: r.emit([good], subject=None)))
    r.publish()
    R.green("V4l twin: carriers about B supported by an earlier B record, with and without self, published (dev)",
            *r.validate("dev"))
    R.green("V4l twin: the same tree (public)", *r.validate("public"))
    tw = r.validate("dev")[0]
    hon = find(r, "summary", lambda x: x["guarantee"] and x["guarantee"]["supported_by"] == [b["record_id"]])
    bad = setp(setp(hon, "claim", CLAIM_A), "repro.configuration", sha(b"v4l planted"))
    R.check("V4l (dev) the supporter-only carrier with its claim changed to A, hand-appended",
            {"INV-4:supporter-property"}, appended(r, bad), tw)


# ---------------------------------------------------------------- round 2: redirects (INV-29, 5.5)
def _v29j_run(s, name, mutant=False):
    """One lookup of A, which a real loopback HTTP server answers 302 -> B; B answers 404. Returns the observable
    (stored status, the paths the server saw, the stored outcome, the record's level) and the repository."""
    from tools.evidence import lookup
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 302, headers={"Location": "/pkg/nuitka_basics/AssignmentsTest"})
    resp.set("nuitka_basics/AssignmentsTest", 404)
    r = ext_repo(s, "control", name)
    orig = lookup._opener
    if mutant:                                    # round 1's opener: the default handler set follows redirects
        lookup._opener = lambda loopback: (urllib.request.build_opener(urllib.request.ProxyHandler({})) if loopback
                                           else urllib.request.build_opener())
    try:
        d = ext_finding(r, resp, "AssertsTest")
    finally:
        lookup._opener = orig
    status = (d["_lookups"][0]["observation"].get("response") or {}).get("status")
    hits = list(resp.hits)
    est = refusal_codes(lambda: r.emit([copy.deepcopy(d)]))        # the lookup cited as RED's establishment
    if est:                                                        # refused: store it as a cited observation
        d["establishing"] = [x for x in d["establishing"] if x.get("form") != "external"]
        r.emit([d])
    r.publish()
    f = find(r, "finding")
    return (status, hits, f["external"][0]["outcome"], sorted(est), f["severity"]["level"]), r


@control("V29j", "INV-29", "control")
def v29j(R, s):
    """A redirect never detaches a response from its request: the client records the 302 as A's answer and sends
    no second request; the round-1 client (following the redirect) stores B's 404 as A's, which classifies as
    confirmed_absence and makes A RED -- invisible to the validator (the envelope binds A), so the client is the
    one place this is enforced and the observable here is the stored envelope and the server's request log."""
    honest, r = _v29j_run(s, "v29j")
    R.expect("V29j a 302 is stored as A's answer (status 302, one request, outcome error; it cannot establish RED)",
             honest, (302, ["/pkg/nuitka_basics/AssertsTest"], "error", ["INV-7:only-absence-supports-red"],
                      "advisory"))
    R.green("V29j twin: the honest redirect observation published, dev GREEN", *r.validate("dev"))
    R.green("V29j twin: the same tree (public)", *r.validate("public"))
    fault, _ = _v29j_run(s, "v29jm", mutant=True)
    R.expect_red("V29j mutant client that follows the redirect: B's 404 stored under A, confirmed_absence, RED",
                 fault, (404, ["/pkg/nuitka_basics/AssertsTest", "/pkg/nuitka_basics/AssignmentsTest"],
                         "confirmed_absence", [], "RED"))
    direct = Responder()
    direct.set("nuitka_basics/AssertsTest", 404)
    t = ext_repo(s, "control", "v29jd")
    d = ext_finding(t, direct, "AssertsTest")
    t.emit([d])
    t.publish()
    f = find(t, "finding")
    R.expect("V29j direct-response twin: A answered 404 directly is confirmed_absence and RED (one request)",
             ((d["_lookups"][0]["observation"]["response"] or {}).get("status"), list(direct.hits),
              f["external"][0]["outcome"], f["severity"]["level"]),
             (404, ["/pkg/nuitka_basics/AssertsTest"], "confirmed_absence", "RED"))


@control("V7d", "INV-7/INV-8", "mutated-copy")
def v7d(R, s):
    resp = Responder()
    resp.set("nuitka_basics", 401)
    r = s.F.repo("control", "v7d", control=("ext", case_of(*NUITKA)),
                 producers=zz_producer(s.F.real, verdicts=("diverges",)), policies=ext_regs())
    sm = clean_summary(r)
    obs = lookup_lib().observe(r.path, "zz-diff", "js", "pkg", "nuitka_basics", port=resp.port)
    sm["_lookups"] = [{"service": "pkg", "observation": obs}]
    r.emit([sm])
    r.publish()
    t = (r.path / core.REPORT).read_text()
    R.expect("V7d twin: the clean summary's Unknowns cell lists the auth_failure lookup",
             "lookup pkg nuitka_basics: auth_failure" in t, True)
    mutant_render(R, s, "V7d an auth_failure entry on a clean record rendered with no unknowns",
                  {"INV-8:unknowns-cell", RD},
                  lambda rd: _swap(rd, "rows_v2", lambda o: lambda *a, **k: (
                      [tuple(list(x[:11]) + [", ".join(u for u in x[11].split(", ") if not u.startswith("lookup"))]
                             + list(x[12:])) for x in o(*a, **k)[0]], o(*a, **k)[1])), src=r)


class NetworkForbidden(RuntimeError):
    pass


class no_network:
    def __enter__(self):
        import socket
        self._s = socket.socket.connect
        self._c = socket.create_connection

        def deny(*a, **k):
            raise NetworkForbidden("network access attempted")
        socket.socket.connect = deny
        socket.create_connection = deny
        return self

    def __exit__(self, *exc):
        import socket
        socket.socket.connect = self._s
        socket.create_connection = self._c


@control("V7e", "INV-7", "control")
def v7e(R, s):
    from tools.evidence import render
    r, resp, fa, fb = _g17_ctl(s, "v7e")
    def denied(fn):
        """The shipped path's report under the network-deny harness; a network attempt is INV-7:network."""
        with no_network():
            try:
                return fn()
            except NetworkForbidden:
                return fac.Reported({"INV-7:network"})
            except Exception as e:                    # urllib wraps the denial
                if "network access attempted" in repr(e):
                    return fac.Reported({"INV-7:network"})
                raise
    twin_dev = denied(lambda: r.validate("dev")[0])
    R.green("V7e twin: the validator (dev) under a network-deny harness", twin_dev)
    R.green("V7e twin: the validator (public) under a network-deny harness", denied(lambda: r.validate("public")[0]))
    R.green("V7e twin: the renderer and policy under a network-deny harness",
            denied(lambda: (render.v2_state(r.path), fac.Reported())[1]))
    orig = v2.read_envelope

    def refetch(root, h, extra=None):
        import urllib.request
        urllib.request.urlopen(f"http://127.0.0.1:{resp.port}/pkg/x", timeout=1)   # re-fetches the registry
        return orig(root, h, extra)
    v2.read_envelope = refetch
    try:
        fault = denied(lambda: r.validate("dev")[0])
    finally:
        v2.read_envelope = orig
    R.check("V7e a validator mutant that re-fetches the registry (network access attempted)", {"INV-7:network"},
            fault, twin_dev)


@control("V17e", "INV-17", "control")
def v17e(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 401)
    r = ext_repo(s, "control", "v17e")
    d = ext_finding(r, resp, establish_ext=False)
    orig = write._store_external

    def mutant(root, rec, lookups, h, origin):
        ents, files = orig(root, rec, lookups, h, origin)
        out = []
        for e in ents:
            e = dict(e, outcome="confirmed_absence")          # the producer types the outcome from its own logic
            e.pop("id")
            e["id"] = v2.ext_id(e)
            out.append(e)
        return out, files
    write._store_external = mutant
    try:
        fault = refusal_codes(lambda: r.emit([d]))
    finally:
        write._store_external = orig
    R.check("V17e a mutant that types the outcome (raised at write time)", {"INV-17:outcome-differs"}, fault,
            write_ok(lambda: r.emit([d])))


@control("V21i", "INV-21", "control")
def v21i(R, s):
    r = s.F.repo("control", "v21i", control=("nuitka-js", case_of(*NUITKA)))
    r.git("rm", "-q", "--cached", "tests/conformance/nuitka_basics/baseline.json")
    r.git("commit", "-q", "-m", "baseline not committed")
    d = harness_finding(r, "nuitka_basics", "AssertsTest", "js")
    t = s.F.repo("control", "v21it", control=("nuitka-js", case_of(*NUITKA)))
    R.check("V21i a fresh finding whose cited baseline is not committed at HEAD (write refused)", {"INV-19:payload"},
            refusal_codes(lambda: r.emit([d])),
            write_ok(lambda: t.emit([harness_finding(t, "nuitka_basics", "AssertsTest", "js")])))


@control("V21j", "INV-21", "control")
def v21j(R, s):
    r = s.F.repo("control", "v21j", control=("nuitka-js", case_of(*NUITKA)))
    orig = closure.build_entry

    def mutant(root, commit, path, pid, version, env=None):
        e, pb = orig(root, commit, path, pid, version, env)
        if pid == "baseline" and e["blob"]:
            e = dict(e, blob_sha256=e["projection_sha256"])     # the projection's digest stored as the blob's
        return e, pb
    drafts = harness_batch(r, "nuitka_basics", "js")
    art = drafts[0]["establishing"][0]["ref"]["result"]["artifact"]
    closure.build_entry = mutant
    try:
        pd = closure.build_entry(r.path, r.head(), art, "baseline", 1)[0]["blob_sha256"]
        for d in drafts[:-1]:
            d["establishing"][0]["ref"]["result"]["artifact_sha256"] = pd
        r.emit(drafts)
        r.publish()
    finally:
        closure.build_entry = orig
    t = s.F.repo("control", "v21jt", control=("nuitka-js", case_of(*NUITKA)))
    t.emit(harness_batch(t, "nuitka_basics", "js"))
    t.publish()
    R.check("V21j (dev) a writer mutant whose blob_sha256 is the projection's digest (self-consistent tree)",
            {"INV-21:closure-git"}, r.validate("dev")[0], t.validate("dev")[0])
    R.green("V21j the same tree under public is GREEN (the stated trust boundary)", r.validate("public")[0])


@control("V27c", "INV-27/INV-21", "mutated-copy")
def v27c(R, s):
    src = s.nuitka("fixture")
    m = s.F.mutated_copy(src, "v27c")
    twin = m.validate("public")[0]
    lines = (m.path / core.EVIDENCE).read_bytes().split(b"\n")
    i = max(k for k, ln in enumerate(lines) if ln and core.parse_line(ln).get("record_kind") == "summary")
    sm = core.parse_line(lines[i])
    sm["scope"]["subjects"]["digest"] = "7" * 64
    sm = recompute(sm)
    lines[i] = core.canonical(sm)
    m.kind = "control"
    m.plant(core.EVIDENCE, b"\n".join(lines))
    m.kind = "mutated-copy"
    R.check("V27c a fresh summary whose scope.subjects.digest differs from the listing's blob_sha256 (public)",
            {"INV-27:subjects-digest"}, m.validate("public")[0], twin)


@control("V10d", "INV-10/INV-25", "mutated-copy")
def v10d(R, s):
    ctl = s.nuitka("control")
    src = s.nuitka_fresh("fixture", "v10dsrc")
    later(src, "v10d")
    recs = src.honest(harness_batch(src, "nuitka_basics", "js"))
    m = s.F.mutated_copy(src, "v10d")
    twin = m.validate("public")[0]
    c = find(ctl, "finding")
    _copy_record(s, ctl, m, c)
    sm = recompute(setp(recs[-1], "findings", sorted([c["record_id"]] + [x["record_id"] for x in recs[:-1]])))
    m.kind = "control"
    m.hand_append(c, with_closure=False)
    m.hand_append(*recs[:-1], sm)
    m.kind = "mutated-copy"
    R.check("V10d a production summary counting a copied control finding (public)",
            {"INV-18:control-outside", "V1:rule"}, m.validate("public")[0], twin)


# ================================================================ the transaction at release (G18, G19, V30d/f/g/l)
def _ctl_emitted(s, name, kind="control"):
    ctl = ("nuitka-js", case_of(*NUITKA) + case_of("micropython", "js", ["basics/array1"])[1:]) \
        if kind == "control" else None
    r = s.F.repo(kind, name, control=ctl)
    r.emit(harness_batch(r, "nuitka_basics", "js"))
    return r


@control("G18", "INV-30 many emissions at one HEAD, then publish", "fixture")
def g18(R, s):
    r = s.F.repo("fixture", "g18")
    h = r.head()
    r.emit(harness_batch(r, "nuitka_basics", "js"))
    r.emit(harness_batch(r, "micropython", "js"))
    before = (r.path / core.EVIDENCE).read_bytes(), closure.read_index(r.path)
    a, _ = r.emit(harness_batch(r, "nuitka_basics", "js"))
    R.expect("G18 a re-emission at the same HEAD is a no-op (the O_w bytes are unchanged)",
             (a, ((r.path / core.EVIDENCE).read_bytes(), closure.read_index(r.path))), ([], before))
    r.publish("evidence: v0.0.0")
    ok = r.git("rev-parse", "HEAD^").stdout.decode().strip() == h
    R.green("G18 publish: dev GREEN", *r.validate("dev"))
    R.expect("G18 publish commits the pending delta plus the renderings as C's child", ok, True)
    R.green("G18 the snapshot of the child under public (git-raising wrapper)", r.mirror("g18").validate("public")[0])


@control("G19", "INV-30 abort and recovery", "fixture")
def g19(R, s):
    r = s.F.repo("fixture", "g19")
    r.git("tag", "-a", "v0.0.1", "-m", "v0.0.1")
    r.emit(harness_batch(r, "nuitka_basics", "js"))
    first = [x["record_id"] for x in r.records()]
    write.discard(root=r.path)                       # release.sh entry: HEAD is the tag being cut -> discard
    st = closure._porcelain(r.path, "assurance")
    R.expect("G19 re-entry at the tag: discard leaves an empty delta and no untracked file under O_w",
             (closure.Delta(r.path).empty(), st), (True, []))
    r.emit(harness_batch(r, "nuitka_basics", "js"))
    again = [x["record_id"] for x in r.records()]
    r.publish("evidence: v0.0.1")
    R.green("G19 Phase 5b re-emits at the SAME tag commit: published tree dev GREEN", *r.validate("dev"))
    R.expect("G19 the re-emitted records are identical", again, first)


@control("V30d", "INV-30/INV-21", "control")
def v30d(R, s):
    r = _ctl_emitted(s, "v30d")
    s.F.render(r)
    r.git("add", "--", core.EVIDENCE, core.REPORT, core.TRUST)          # the mutant: v1's three files, no publish
    r.git("commit", "-q", "-m", "evidence: v0.0.0 (mutant)")
    t = _ctl_emitted(s, "v30dt")
    t.publish("evidence: v0.0.0")
    R.check("V30d (dev) a Phase 5b mutant staging v1's three files instead of publish",
            {"INV-30:not-published", "INV-30:pending-delta"}, r.validate("dev")[0], t.validate("dev")[0])
    R.check("V30d (public) the snapshot of that commit on a no-history mirror",
            {"INV-21:missing-pair", "INV-5:severity-differs", "INV-6:red-without-established"},
            r.mirror("v30d").validate("public")[0], t.mirror("v30dt").validate("public")[0])


@control("V30f", "INV-30", "control")
def v30f(R, s):
    r = _ctl_emitted(s, "v30f")
    r.git("checkout", "-q", "HEAD", "--", core.EVIDENCE, core.REPORT, core.TRUST)   # v1's hand-listed restore
    t = _ctl_emitted(s, "v30ft")
    write.discard(root=t.path)
    R.check("V30f a --recover mutant that restores v1's three files (closure lines and files left behind)",
            {"INV-30:not-published", "INV-30:pending-delta", "INV-21:extra-pair"}, r.validate("dev")[0],
            t.validate("dev")[0])


@control("V30g", "INV-30", "mutated-copy")
def v30g(R, s):
    from tools.evidence import validate as V
    src = s.nuitka("fixture")
    pub = s.F.mutated_copy(src, "v30gpub")
    dev = s.F.mutated_copy(src, "v30gdev")
    reg_schema = core.load_schema_file(src.path / core.REGISTRY_SCHEMA)
    ok = V.successor_errors(pub.path / "assurance", dev.path / "assurance", reg_schema)
    twin = fac.codes_of(ok)
    R.green("V30g twin: the unmodified pair", twin, ok)
    f = sorted((dev.path / closure.PROJ_DIR).iterdir())[0]
    f.unlink()
    e1 = V.successor_errors(pub.path / "assurance", dev.path / "assurance", reg_schema)
    R.check("V30g the dev tree lost a projection file the published mirror holds", {"INV-30:successor"},
            fac.codes_of(e1), twin)
    R.expect("V30g the successor reason names the removed file", any("content-addressed file removed" in x for x in e1),
             True)
    dev2 = s.F.mutated_copy(src, "v30gdev2")
    ip = dev2.path / closure.INDEX
    lines = ip.read_bytes().split(b"\n")
    lines[0] = lines[0].replace(b'"blob_sha256":"', b'"blob_sha256":"0', 1)[:len(lines[0])]
    fac.put(ip, b"\n".join(lines))
    e2 = V.successor_errors(pub.path / "assurance", dev2.path / "assurance", reg_schema)
    R.check("V30g one closure index line the mirror holds edited", {"INV-30:successor"}, fac.codes_of(e2), twin)
    R.expect("V30g the successor reason names the index prefix", any("not a byte-prefix successor" in x for x in e2),
             True)


@control("V30l", "INV-30", "control")
def v30l(R, s):
    resp = Responder()
    resp.set("nuitka_basics/AssertsTest", 404)
    r = ext_repo(s, "control", "v30l")
    r.emit(harness_batch(r, "nuitka_basics", "js")[:1])
    r.publish()                                            # the closure index is tracked from here on
    later(r, "v30l")
    r.emit([ext_finding(r, resp)])
    r.git("add", "-u")                                     # Phase-5-style: tracked ledger and index only
    r.git("commit", "-q", "-m", "partial")
    arm1 = r.validate("dev")[0]
    arm2 = refusal(lambda: write.discard(root=r.path), "HEAD references an untracked file")
    write.publish(root=r.path, repair=True)
    s.F.render(r)
    r.git("add", "-u")
    r.git("commit", "-q", "--allow-empty", "-m", "render")
    twin = r.validate("dev")[0]
    R.check("V30l arm 1: the dev gate on a HEAD that took the index and ledger without their files",
            {"INV-30:not-published", "INV-30:pending-delta"}, arm1, twin)
    R.check("V30l arm 2: discard refused (HEAD references an untracked file)", {"W:refused"}, arm2,
            write_ok(lambda: write.discard(root=r.path)))
    R.expect("V30l twin: after publish --repair, discard is a no-op", write.discard(root=r.path), [])


# ---------------------------------------------------------------- round 2: publication and discard (INV-30, 6.4)
def _rewrite_last(r, fn):
    """Replace the last ledger line by fn(record) with its id recomputed (a pending, unpublished edit)."""
    p = r.path / core.EVIDENCE
    lines = p.read_bytes().split(b"\n")
    rec = core.parse_line(lines[-2])
    lines[-2] = core.line_of(recompute(fn(rec))).rstrip(b"\n")
    fac.put(p, b"\n".join(lines))


def fs_vs_head(root):
    """The DIRECT judge of O_w ∪ O_r against HEAD, written independently of ``closure`` (an ``os.walk`` of the
    filesystem, HEAD's tree and blobs from git plumbing, the index entries): [] when the working tree holds exactly
    HEAD's files with HEAD's bytes and the index holds exactly HEAD's entries; otherwise what differs. Ignore rules
    play no part: the filesystem is read, not git's view of it."""
    root = Path(root)
    fixed = ("assurance/evidence.jsonl", "assurance/closure/index.jsonl", "assurance/REPORT.md", "TRUST.md")
    dirs = ("assurance/closure/projections", "assurance/external")
    on_disk = set()
    for f in fixed:
        if os.path.lexists(root / f):
            on_disk.add(f)
    for d in dirs:
        if os.path.lexists(root / d) and not (root / d).is_dir():
            on_disk.add(d)
        for top, subdirs, files in os.walk(root / d):
            rel = Path(top).relative_to(root).as_posix()
            on_disk |= {f"{rel}/{x}" for x in files}
            on_disk |= {f"{rel}/{x}" for x in subdirs if (Path(top) / x).is_symlink()}
    lst = lambda *a: [x for x in core.git(root, *a, check=False).stdout.decode("utf-8", "replace").split("\0") if x]
    head = {x.split("\t", 1)[1]: tuple(x.split("\t", 1)[0].split()[::2]) for x in lst("ls-tree", "-r", "-z", "HEAD", "--", *fixed, *dirs)}
    idx = {}
    for x in lst("ls-files", "-s", "-z", "--", *fixed, *dirs):
        meta, path = x.split("\t", 1)
        mode, oid, stage = meta.split()
        idx[path] = (mode, oid) if stage == "0" else (mode, oid, "stage " + stage)
    out = [f"on disk, not in HEAD: {p}" for p in sorted(on_disk - set(head))]
    out += [f"in HEAD, not on disk: {p}" for p in sorted(set(head) - on_disk)]
    out += [f"index differs from HEAD: {p}" for p in sorted(set(head) | set(idx)) if head.get(p) != idx.get(p)]
    for p in sorted(set(head) & on_disk):
        if (root / p).is_symlink():
            out.append(f"bytes differ from HEAD: {p}")
            continue
        wb = (root / p).read_bytes()
        if wb != head_checkout_bytes(root, p):
            out.append(f"bytes differ from HEAD: {p}")
        elif p.startswith("assurance/") and wb != core.git(root, "cat-file", "blob", head[p][1]).stdout:
            out.append(f"identity-set bytes differ from HEAD's blob: {p}")
    return out


def head_checkout_bytes(root, p):
    """The bytes a checkout of HEAD writes at ``p`` under the tree's checkout policy (git's smudge filter for the
    path: `cat-file --filters HEAD:<p>`; the blob itself where git converts nothing). The judge's own reading of
    git, in the checkout direction (the authority under test, ``closure``, reads the clean direction)."""
    return core.git(root, "cat-file", "--filters", f"HEAD:{p}").stdout


def ow_state(r):
    """The exact state of O_w and O_r against HEAD: (pending delta empty, `git status --porcelain --ignored` over
    O_w and O_r including untracked AND ignored files, the lock present, the direct filesystem judge)."""
    spec = [*closure.O_W_FILES, *[x.rstrip("/") for x in closure.O_W_DIRS], *closure.O_R]
    st = r.git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "--", *spec).stdout \
        .decode().splitlines()
    return closure.Delta(r.path).empty(), st, (r.path / core.LOCKFILE).exists(), fs_vs_head(r.path)


OW_CLEAN = (True, [], False, [])


def _publish_round1(root, message="evidence: publish"):
    """MUTANT: round 1's publish (drops the ledger report; clears every error when the first pending record is a
    migration), kept here so each publication control shows its own fault RED."""
    root = Path(root)
    d0 = closure.Delta(root)
    led, idx = d0.appended()
    pending = [core.parse_line(x) for x in led or []]
    errs = []
    if not (pending and pending[0].get("record_kind") == "migration"):
        rep, _, ck, _ = write._ledger_check(root, d0.wt_ledger)
        mode, pend, derived = closure.pending_derivation(root, ck, d0)
        errs = closure.delta_errors(root, "evidence", pend, derived, write.head(root), delta=d0)
    elif any(p_.get("record_kind") != "migration" for p_ in pending):
        errs = ["pending record not written in migration mode at HEAD"]
    if errs:
        raise write.WriteRefused("publish refused: " + errs[0])
    d, tracked, renders = write._delta_paths(root)
    paths = sorted(set(tracked + d.new_files + d.untracked + renders))
    core.git(root, "add", "--", *paths)
    core.git(root, "commit", "-q", "-m", message, "--", *paths)


def _publish_mutant_arm(R, s, cid, make):
    m = make()
    res = write_ok(lambda: _publish_round1(m.path))
    R.expect_red(f"{cid}: round 1's publish (mutant) commits the invalid delta", (set(res), ow_state(m)[0]),
                 (set(), True))


@control("V30m", "INV-30", "control")
def v30m(R, s):
    """The review's witness: after a migration emission, a migration's operation.commit edited away from HEAD and
    its id recomputed; publish refuses (migration mode), and the dev validator reports it."""
    r = mig_tree(s, name="v30m", publish=False)
    parent = r.git("rev-parse", "HEAD^").stdout.decode().strip()
    _rewrite_last(r, lambda m: dict(m, operation=dict(m["operation"], commit=parent)))
    fault = refusal(lambda: r.publish("evidence: migration batch"), "publish refused (migration mode")
    t = mig_tree(s, name="v30mt", publish=False)
    R.check("V30m migration operation.commit moved off HEAD, id recomputed: publish refused", {"W:refused"}, fault,
            write_ok(lambda: t.publish("evidence: migration batch")))
    R.check("V30m the dev validator on the same unpublished tree", V30M_VALIDATOR, r.validate("dev")[0],
            t.validate("dev")[0])

    def make():
        m = mig_tree(s, name="v30mm", publish=False)
        par = m.git("rev-parse", "HEAD^").stdout.decode().strip()
        _rewrite_last(m, lambda x: dict(x, operation=dict(x["operation"], commit=par)))
        return m
    _publish_mutant_arm(R, s, "V30m", make)


@control("V30n", "INV-30", "control")
def v30n(R, s):
    """An unreferenced content-addressed file appended after a migration emission: publish refused."""
    r = mig_tree(s, name="v30n", publish=False)
    stray = b"stray\n"
    fac.put(r.path / closure.PROJ_DIR / sha(stray), stray)
    fault = refusal(lambda: r.publish("evidence: migration batch"), "pending file not referenced by the delta")
    t = mig_tree(s, name="v30nt", publish=False)
    R.check("V30n an unreferenced projection file in a pending migration delta: publish refused", {"W:refused"},
            fault, write_ok(lambda: t.publish("evidence: migration batch")))

    def make():
        m = mig_tree(s, name="v30nm", publish=False)
        fac.put(m.path / closure.PROJ_DIR / sha(stray), stray)
        return m
    _publish_mutant_arm(R, s, "V30n", make)


@control("V30o", "INV-30/INV-5", "control")
def v30o(R, s):
    """An evidence record with a wrong stored severity in the pending delta: publish refused (ledger error)."""
    r = s.F.repo("control", "v30o", control=("nuitka-js", case_of(*NUITKA)))
    r.emit(harness_batch(r, "nuitka_basics", "js")[:1])
    _rewrite_last(r, lambda f: setp(f, "severity.level", "info"))
    fault = refusal(lambda: r.publish(), "ledger: [INV-5:severity-differs]")
    t = s.F.repo("control", "v30ot", control=("nuitka-js", case_of(*NUITKA)))
    t.emit(harness_batch(t, "nuitka_basics", "js")[:1])
    R.check("V30o a pending evidence record stored info where policy/1 derives RED: publish refused", {"W:refused"},
            fault, write_ok(lambda: t.publish()))

    def make():
        m = s.F.repo("control", "v30om", control=("nuitka-js", case_of(*NUITKA)))
        m.emit(harness_batch(m, "nuitka_basics", "js")[:1])
        _rewrite_last(m, lambda f: setp(f, "severity.level", "info"))
        s.F.render(m)
        return m
    _publish_mutant_arm(R, s, "V30o", make)


def _published_emitted(s, name):
    """A control tree with one published emission and a second emission pending (O_w has new files)."""
    r = s.F.repo("control", name, control=("nuitka-js", case_of(*NUITKA)))
    r.emit(harness_batch(r, "nuitka_basics", "js")[:1])
    r.publish()
    later(r, name)
    r.emit(harness_batch(r, "nuitka_basics", "js")[1:2])
    s.F.render(r)
    return r


def _new_projections(r):
    """The projection files on disk that HEAD lacks (the filesystem's view, ignored or not)."""
    head = set(r.git("ls-tree", "-r", "--name-only", "HEAD", "--", closure.PROJ_DIR).stdout.decode().splitlines())
    return sorted(p_ for p_ in closure.fs_outputs(r.path) if p_.startswith(closure.PROJ_DIR + "/") and p_ not in head)


def _first_emitted(s, name):
    """A control tree whose FIRST emission is pending: every O_w file under the content directories is new."""
    r = _ctl_emitted(s, name)
    s.F.render(r)
    return r


def _discard_round1(root):
    """MUTANT: round 1's discard (a hand-chosen restore list: the two append-only files and the renders that exist,
    plus ``Delta.untracked``), kept here so each discard control shows its own fault RED."""
    root = Path(root)
    d, tracked, renders = write._delta_paths(root)
    restore = [p_ for p_ in tracked + renders if closure.head_bytes(root, p_) is not None]
    if restore:
        core.git(root, "checkout", "HEAD", "--", *restore)
    for p_ in d.untracked:
        (root / p_).unlink()


def _discard_arm(R, s, cid, mutate, name, make=None, mutant=None):
    """``mutate`` the tree, discard, and require the EXACT post-discard state (empty delta, nothing in
    `git status --ignored` over O_w and O_r, no lock, the direct filesystem judge empty) and a dev-GREEN tree; the
    mutant arm runs an earlier round's discard (round 1's unless ``mutant`` names another) on the same state."""
    r = (make or _published_emitted)(s, name)
    mutate(r)
    res = write_ok(lambda: write.discard(root=r.path))
    R.expect(f"{cid}: discard leaves exactly HEAD's O_w and O_r", (set(res), ow_state(r)), (set(), OW_CLEAN))
    R.green(f"{cid}: the discarded tree is dev GREEN", *r.validate("dev"))
    m = (make or _published_emitted)(s, name + "m")
    mutate(m)
    try:
        (mutant or _discard_round1)(m.path)
    except (write.WriteRefused, core.GitError):
        pass
    which = "round 3's" if mutant is _discard_round3 else "round 1's"
    R.expect_red(f"{cid}: {which} discard (mutant) leaves O_w or O_r different from HEAD", ow_state(m) == OW_CLEAN,
                 False)


@control("V30p", "INV-30", "control")
def v30p(R, s):
    """Publication interrupted after `git add`, before the commit: the new content files are STAGED additions."""
    def staged(r):
        spec = [*closure.O_W_FILES, *[x.rstrip("/") for x in closure.O_W_DIRS], *closure.O_R]
        r.git("add", "-A", "--", *[p_ for p_ in spec if (r.path / p_).exists()])
    _discard_arm(R, s, "V30p staged additions (interrupted publish)", staged, "v30p", make=_first_emitted)

    def staged_stray(r):
        staged(r)
        stray = b"stray\n"
        (r.path / closure.EXT_DIR).mkdir(parents=True, exist_ok=True)
        fac.put(r.path / closure.EXT_DIR / sha(stray), stray)
        r.git("add", "--", f"{closure.EXT_DIR}/{sha(stray)}")
    _discard_arm(R, s, "V30p staged additions plus a staged unreferenced envelope", staged_stray, "v30p2",
                 make=_first_emitted)

    def staged_then_modified(r):
        staged(r)
        new = sorted(set(r.git("ls-files", "--cached", "--", closure.PROJ_DIR).stdout.decode().splitlines())
                     - set(r.git("ls-tree", "-r", "--name-only", "HEAD", "--", closure.PROJ_DIR).stdout.decode()
                           .splitlines()))
        fac.put(r.path / new[0], b"modified after staging\n")
    _discard_arm(R, s, "V30p staged additions, one staged projection then modified",
                 staged_then_modified, "v30p3", make=_first_emitted)
    def excluded_new(r):
        fac.put(r.path / ".git" / "info" / "exclude", ("/" + _new_projections(r)[0] + "\n").encode(), append=True)
    _discard_arm(R, s, "V30p a new unstaged projection named in .git/info/exclude (review r3 witness)",
                 excluded_new, "v30p4", make=_first_emitted, mutant=_discard_round3)

    def strays(r):
        fac.put(r.path / closure.EXT_DIR / "nested" / "deeper" / "x", b"a nested stray\n")
        link = r.path / closure.PROJ_DIR / "link"
        made = fac.symlink("../index.jsonl", link)
        if made is not True:                                # the arm's property is "an ignored stray": a plain one
            fac.put(link, b"a stray where a symlink could not be made\n")
            R.note(f"V30p: {closure.PROJ_DIR}/link is a plain stray here, not a symlink ({made.reason})")
        fac.put(r.path / ".git" / "info" / "exclude", f"/{closure.EXT_DIR}/nested/\n/{closure.PROJ_DIR}/link\n",
                append=True)
    _discard_arm(R, s, "V30p a nested stray and a symlink under the content directories, both ignored", strays,
                 "v30p5", make=_first_emitted, mutant=_discard_round3)
    u = _published_emitted(s, "v30p6")
    u.git("add", "--", core.EVIDENCE)
    fac.put(u.path / closure.EXT_DIR / sha(b"stray\n"), b"stray\n")
    kinds = lambda xs: sorted({x.split(":")[0] for x in xs})
    R.expect("V30p the discard postcondition names each kind of difference (paths, index, bytes, delta)",
             kinds(write.discard_postcondition(u.path)),
             ["index entries differ from HEAD", "the pending delta is not empty", "working bytes differ from HEAD",
              "working-tree paths differ from HEAD"])
    write.discard(root=u.path)
    R.expect("V30p the discard postcondition is empty after discard", write.discard_postcondition(u.path), [])
    t = _first_emitted(s, "v30pt")
    write.discard(root=t.path)
    R.expect("V30p twin: discard of an unstaged pending first emission is exact", ow_state(t), OW_CLEAN)


@control("V30q", "INV-30", "control")
def v30q(R, s):
    def deleted(r):
        (r.path / core.EVIDENCE).unlink()
        (r.path / closure.INDEX).unlink()
    _discard_arm(R, s, "V30q the tracked ledger and index deleted", deleted, "v30q")

    def staged_deletion(r):
        r.git("rm", "-q", "-f", "--", core.EVIDENCE)
    _discard_arm(R, s, "V30q the tracked ledger's deletion staged", staged_deletion, "v30q2")


@control("V30r", "INV-30", "control")
def v30r(R, s):
    def modified(r):
        f = sorted(x for x in r.git("ls-tree", "-r", "--name-only", "HEAD", "--", closure.PROJ_DIR).stdout.decode()
                   .splitlines())[0]
        fac.put(r.path / f, b"edited\n")
    _discard_arm(R, s, "V30r a tracked projection file modified", modified, "v30r")

    def staged_mod(r):
        modified(r)
        r.git("add", "-u")
    _discard_arm(R, s, "V30r a tracked projection file modified and staged", staged_mod, "v30r2")

    def lock(r):
        fac.put(r.path / core.LOCKFILE, "crash\n")
    _discard_arm(R, s, "V30r a crash's lock left behind", lock, "v30r3")


# ---------------------------------------------------------------- V30s: discard over git's whole state space (INV-30, 6.4)
#: The bytes a cell names: "A" HEAD's bytes, "B" the index's own bytes (differs from HEAD), "C" working bytes that
#: differ from both. A state is (HEAD, index, working tree) of ONE path, each None (absent) or such a name.
STATE_NAMES = {(None, "B", "C"): "staged-new then modified", (None, "B", "B"): "staged-new",
               (None, "B", None): "staged-new then deleted", (None, None, "C"): "untracked",
               ("A", "A", "C"): "tracked modified", ("A", "A", None): "tracked deleted",
               ("A", "B", "B"): "tracked staged", ("A", "B", "C"): "tracked staged then modified",
               ("A", "B", "A"): "tracked staged, working file back to HEAD", ("A", "B", None): "tracked staged then deleted",
               ("A", None, None): "staged deletion", ("A", None, "A"): "removed from the index (rm --cached)",
               ("A", None, "C"): "staged deletion, other bytes in the tree"}


def discard_cells():
    """Every dirty state of one path, GENERATED from git's three states: HEAD in {absent, A} x index in {absent,
    A, B} x working tree in {absent, A, B, C}, minus the non-states (a name without its referent: "A" with no
    HEAD entry, "B" with no index entry of its own) and the two clean states (absent everywhere; A everywhere)."""
    out = []
    for h in (None, "A"):
        for i in (None, "A", "B"):
            for w in (None, "A", "B", "C"):
                if h is None and "A" in (i, w):
                    continue
                if w == "B" and i != "B":
                    continue
                if (h, i, w) in ((None, None, None), ("A", "A", "A")):
                    continue
                out.append((h, i, w))
    return out


def _path_state(r, p, a):
    """(HEAD, index, working tree) of ``p`` named against HEAD's bytes ``a`` (None: absent; "A" = HEAD's bytes;
    "B"/"C" otherwise, "B" when the working bytes equal the index's)."""
    hb = closure.head_bytes(r.path, p)
    ls = r.git("ls-files", "-s", "--", p).stdout.decode().split()
    ib = r.git("cat-file", "blob", ls[1]).stdout if ls else None
    fp = r.path / p
    wb = fp.read_bytes() if fp.is_file() else None
    name = lambda b, other: None if b is None else ("A" if a is not None and b == a else other)
    hn, inn = name(hb, "?"), name(ib, "B")
    head_wt = head_checkout_bytes(r.path, p) if hb is not None else None
    wn = None if wb is None else ("A" if a is not None and wb in (a, head_wt) else
                                  ("B" if inn == "B" and wb == ib else "C"))
    return hn, inn, wn


def _build_cell(r, p, cell, a):
    """Put path ``p`` of tree ``r`` into ``cell`` (HEAD is the tree's; the index and the working file are set)."""
    _, i, w = cell
    data = {"A": a, "B": (a or b"") + b"staged bytes\n", "C": (a or b"") + b"working bytes\n"}
    fp = r.path / p
    fp.parent.mkdir(parents=True, exist_ok=True)
    if i is None:
        r.git("rm", "-q", "--cached", "--ignore-unmatch", "-f", "--", p)
    else:
        fac.put(fp, data[i])
        r.git("add", "-f", "--", p)
    if w is None:
        if fp.exists():
            fp.unlink()
    else:                       # working "A": HEAD's content as a checkout under the tree's policy writes it
        fac.put(fp, head_checkout_bytes(r.path, p) if w == "A" else data[w])


def discard_backgrounds(s):
    """The trees a cell is built in: a published tree (clean), the same with a second emission pending and
    rendered (the release recovery case), and a fresh control tree before its first emission (HEAD has no
    closure index and no content file)."""
    pub = s.F.repo("control", "v30s-pub", control=("nuitka-js", case_of(*NUITKA)))
    pub.emit(harness_batch(pub, "nuitka_basics", "js")[:1])
    pub.publish()
    _seed_content_dirs(pub)
    pend = s.F.control_copy(pub, "v30s-pend")
    later(pend, "v30s")
    pend.emit(harness_batch(pend, "nuitka_basics", "js")[1:2])
    s.F.render(pend)
    fresh = s.F.repo("control", "v30s-fresh", control=("nuitka-js", case_of(*NUITKA)))
    _seed_content_dirs(fresh)
    return {"published": pub, "pending": pend, "fresh": fresh}


def _seed_content_dirs(r):
    """A content directory of O_w whose HEAD has no file gets one committed (content-addressed), so its
    HEAD-present cells exist in every tree (a committed, unreferenced file: discard never reads its meaning)."""
    for d in closure.O_W_DIRS:
        d = d.rstrip("/")
        if not r.git("ls-tree", "-r", "--name-only", "HEAD", "--", d).stdout.strip():
            b = f"committed {d}\n".encode()
            r.plant(f"{d}/{sha(b)}", b)


def discard_classes(r):
    """Each path class of O_w ∪ O_r (closure's own sets) -> (a path HEAD has, or None; a path HEAD lacks, or None)."""
    out = {}
    for f in (*closure.O_W_FILES, *closure.O_R):
        hb = closure.head_bytes(r.path, f)
        out[f] = (f if hb is not None else None, None if hb is not None else f)
    for d in closure.O_W_DIRS:
        d = d.rstrip("/")
        have = sorted(r.git("ls-tree", "-r", "--name-only", "HEAD", "--", d).stdout.decode().splitlines())
        out[d + "/"] = (have[0] if have else None, f"{d}/{sha(b'a new content file' + chr(10).encode())}")
    return out


def _discard_round2(root):
    """MUTANT: round 2's discard (one porcelain command per classified state: `git rm --cached` for the index
    minus HEAD, `git checkout HEAD` for the changed or staged HEAD paths), kept so V30s shows its fault RED."""
    root = Path(root)
    head_p, index_p, work_p = closure.output_paths(root)
    staged_new = sorted(index_p - head_p)
    if staged_new:
        core.git(root, "rm", "-q", "--cached", "--", *staged_new)
    changed = sorted(p_ for p_ in head_p if not (root / p_).is_file()
                     or (root / p_).read_bytes() != (closure.head_bytes(root, p_) or b""))
    staged = core.git(root, "diff", "--cached", "--name-only", "HEAD", "--", *sorted(head_p), check=False) \
        .stdout.decode("utf-8", "replace").splitlines() if head_p else []
    restore = sorted(set(changed) | set(staged))
    if restore:
        core.git(root, "checkout", "HEAD", "--", *restore)
    for p_ in sorted((work_p | set(staged_new)) - head_p):
        if (root / p_).is_file():
            (root / p_).unlink()


def _output_paths_round3(root):
    """Round 3's inventory: the working set from git (`ls-files --cached` + `--others --exclude-standard`), so an
    ignored untracked output is invisible to it."""
    spec = closure.output_spec()
    head = set(core.git(root, "ls-tree", "-r", "--name-only", "HEAD", "--", *spec, check=False).stdout.decode()
               .splitlines())
    index = set(core.git(root, "ls-files", "--cached", "--", *spec).stdout.decode().splitlines())
    work = {p_ for p_ in index if (Path(root) / p_).exists()}
    work |= set(core.git(root, "ls-files", "--others", "--exclude-standard", "--", *spec).stdout.decode()
                .splitlines())
    return head, index, work


def _discard_round3(root):
    """MUTANT: round 3's discard (one restore from HEAD, but the inventory and the postcondition read git's
    ignore-filtered view of the working tree), kept so V30p and V30s show its fault RED."""
    root = Path(root)
    head_p, index_p, work_p = _output_paths_round3(root)
    write._restore_from_head(root, sorted(head_p | index_p))
    for p_ in sorted(work_p - head_p - index_p):
        if (root / p_).is_file() or (root / p_).is_symlink():
            (root / p_).unlink()
    lk = root / core.LOCKFILE
    if lk.exists():
        lk.unlink()
    head_p2, index_p2, work_p2 = _output_paths_round3(root)
    if index_p2 != head_p2 or work_p2 != head_p2:
        raise write.WriteRefused("discard incomplete (round 3)")


def _exact_after(r, p, a):
    """The exact post-discard judgement: O_w ∪ O_r clean (`git status` incl. untracked, empty delta, no lock) and
    path ``p`` equal to HEAD in the index and the tree (or absent from both when HEAD lacks it)."""
    return ow_state(r) == OW_CLEAN and _path_state(r, p, a) == (("A", "A", "A") if a is not None else (None, None, None))


#: The ignore axis, GENERATED from gitignore(5): the sources of patterns that `--exclude-standard` and `git status`
#: read for an untracked path (a per-directory `.gitignore`, `$GIT_DIR/info/exclude`, `core.excludesFile`), each
#: carrying the cell's exact anchored path (the review r3 witness form), and no rule at all.
IGNORE_SOURCES = (None, ".gitignore", "info/exclude", "core.excludesFile")


def _set_ignore(r, src, p):
    rule = ("/" + p + "\n").encode()
    if src == ".gitignore":
        fac.put(r.path / ".gitignore", rule, append=True)
    elif src == "info/exclude":
        fac.put(r.path / ".git" / "info" / "exclude", rule, append=True)
    elif src == "core.excludesFile":
        f = r.path / ".git" / "v30s-excludes"
        fac.put(f, rule)
        r.git("config", "core.excludesFile", str(f))


def _is_ignored(r, p):
    return r.git("check-ignore", "--no-index", "-q", "--", p, check=False).returncode == 0


def _snapshot(r):
    """The background's state a reused copy must return to: the output files on disk with their bytes, the index
    entries over O_w ∪ O_r, and the ignore sources."""
    spec = closure.output_spec()
    files = {p_: ((r.path / p_).read_bytes() if not (r.path / p_).is_symlink() else None)
             for p_ in closure.fs_outputs(r.path)}
    idx = r.git("ls-files", "-s", "-z", "--", *spec).stdout
    ex = r.path / ".git" / "info" / "exclude"
    return files, idx, (r.path / ".gitignore").read_bytes(), ex.read_bytes() if ex.exists() else None


def _reset_copy(r, snap):
    """Return a reused copy to its background (after a cell): clear the ignore sources, put the background's output
    files back, delete any other output; True iff the copy now equals the background exactly (else it is
    discarded and a fresh copy is made)."""
    files, idx, gi, ex = snap
    r.git("config", "--unset", "core.excludesFile", check=False)
    fac.put(r.path / ".gitignore", gi)
    if ex is not None:
        fac.put(r.path / ".git" / "info" / "exclude", ex)
    for p_ in sorted(closure.fs_outputs(r.path) - set(files)):
        (r.path / p_).unlink()
    for p_, b in files.items():
        if b is not None and (not (r.path / p_).is_file() or (r.path / p_).read_bytes() != b):
            fac.put(r.path / p_, b)
    return _snapshot(r) == snap and not (r.path / core.LOCKFILE).exists()


#: The checkout-policy axis, GENERATED from the inputs git's convert.c reads to decide a path's checkout
#: representation: ``core.autocrlf`` (crlf_action), ``core.eol`` (output_eol, for a path with the text
#: attribute; unset is the platform's native, LF here; crlf is the Windows native) and the path's ``text`` / ``eol``
#: attributes (convert_attrs). The attribute line names TRUST.md, the one output outside the -text identity set,
#: in ``$GIT_DIR/info/attributes`` (the highest-precedence gitattributes(5) source); every other output keeps the
#: product's -text pin. "No attribute" is written ``!text``: the repo's ``* -text`` would give TRUST.md one.
#: DEFAULT_POLICY is V30s's (git's default on posix).
AUTOCRLF = ("false", "true", "input")
CORE_EOL = (None, "crlf")
TRUST_ATTRS = (None, "text", "text=auto", "text eol=lf", "text eol=crlf", "-text")
CHECKOUT_POLICIES = tuple((a, e, t) for a in AUTOCRLF for e in CORE_EOL for t in TRUST_ATTRS)
DEFAULT_POLICY = ("false", None, None)


def policy_name(pol):
    a, e, t = pol
    return f"autocrlf={a} eol={e or 'unset'} attr={t or 'none'}"


def _smudge(r, p, data):
    """git's checkout bytes for the content ``data`` at ``p`` (hash it unfiltered, then `cat-file --filters`)."""
    oid = core.git(r.path, "hash-object", "-w", "--no-filters", "--stdin", input=data).stdout.decode().strip()
    return core.git(r.path, "cat-file", "--filters", f"--path={p}", oid).stdout


def _apply_policy(r, pol, native=None):
    """Put tree ``r`` under checkout policy ``pol`` as a checkout under it would be: set the config and the
    attribute line, then check out again (`checkout-index -f`) every output whose index entry and working file
    hold HEAD's blob, and rewrite each pending rendering (working bytes not HEAD's) as git's checkout of its
    content. ``native`` (None: this host's) simulates another platform: an unset core.eol is spelled as that
    platform's native ending, which is what unset means there (gitattributes(5)). Returns the outputs re-checked
    out."""
    a, e, t = pol
    spec = closure.output_spec()
    head, idx = {}, {}
    for ln in r.git("ls-tree", "-r", "-z", "HEAD", "--", *spec, check=False).stdout.split(b"\0"):
        if ln:
            meta, q = ln.split(b"\t", 1)
            head[q.decode()] = meta.decode().split()[2]
    for ln in r.git("ls-files", "-s", "-z", "--", *spec).stdout.split(b"\0"):
        if ln:
            meta, q = ln.split(b"\t", 1)
            idx[q.decode()] = meta.decode().split()[1]
    blob = lambda q: r.git("cat-file", "blob", head[q]).stdout
    clean = sorted(q for q in head if idx.get(q) == head[q] and (r.path / q).is_file()
                   and not (r.path / q).is_symlink() and (r.path / q).read_bytes() == blob(q))
    pending = [q for q in closure.O_R if q not in clean and (r.path / q).is_file()]
    content = {q: (r.path / q).read_bytes() for q in pending}
    r.git("config", "core.autocrlf", a)
    if e is None and native not in (None, HOST_NATIVE_EOL):
        r.git("config", "core.eol", native)
    elif e is None:
        r.git("config", "--unset", "core.eol", check=False)
    else:
        r.git("config", "core.eol", e)
    fac.put(r.path / ".git" / "info" / "attributes", f"/{core.TRUST} {t or '!text'}\n".encode())
    for q in clean:
        (r.path / q).unlink()
    if clean:
        r.git("checkout-index", "-f", "-q", "--", *clean)
    for q, b in content.items():
        fac.put(r.path / q, _smudge(r, q, b))
    r.git("update-index", "-q", "--refresh", check=False)
    return clean


def _matches_head_bytes(root, entries, env=None):
    """MUTANT: the byte-only comparison (every output byte for byte against its blob, whatever its checkout
    representation), substituted for ``closure.matches_head`` while ``write.discard`` runs."""
    root = Path(root)
    return {p_: (root / p_).is_file() and not (root / p_).is_symlink() and (root / p_).read_bytes() == want
            for p_, (_, want) in entries.items()}


def _discard_bytes_only(root):
    """MUTANT: discard with the byte-only postcondition (it compares raw bytes, so a correct restoration in a CRLF
    checkout is refused)."""
    saved = closure.matches_head
    closure.matches_head = _matches_head_bytes
    try:
        return write.discard(root=root)
    finally:
        closure.matches_head = saved


def discard_matrix(s, discard_fn, cells=None, ignores=IGNORE_SOURCES, policies=(DEFAULT_POLICY,), backgrounds=None,
                   only=None, native=None):
    """Run ``discard_fn`` on every (checkout policy, background, path class, cell, ignore source) the trees can hold
    (``cells``: default every generated cell; ``ignores``: default the whole ignore axis; ``policies``: default
    V30s's one policy; ``backgrounds``: trees already built by ``discard_backgrounds``; ``only``: {background:
    classes} to restrict to). Returns (rows, unreachable): rows = [dict(background, cls, path, cell, ignore, policy,
    built, hidden, exact, left, raised, trust_crlf)], unreachable = [(background, class, cell, ignore, policy)].
    ``built``: the cell IS the declared (HEAD, index, tree) state and the ignore rule matches iff one is declared;
    ``hidden``: git's untracked listing omits the path (an ignored untracked file); ``exact``: the post-discard
    judgement (``_exact_after``); ``left``: the direct judge's differences; ``raised``: the discard's refusal or git
    error, if any (an honest discard raises in no cell); ``trust_crlf``: TRUST.md holds a CRLF after the discard
    (the policy's checkout representation, observed). Each background is copied and put under the policy
    (``_apply_policy``, ``native`` passed on: None is this host); one copy of it is reused while it returns exactly
    to it; any doubt makes a fresh copy."""
    rows, unreach = [], []
    bgs = backgrounds if backgrounds is not None else discard_backgrounds(s)
    for pol in policies:
        for bname, base0 in bgs.items():
            if only is None or bname in only:
                _matrix_background(s, discard_fn, cells, ignores, pol, bname, base0,
                                   None if only is None else only[bname], rows, unreach, native)
    return rows, unreach


def _matrix_background(s, discard_fn, cells, ignores, pol, bname, base0, classes_only, rows, unreach, native=None):
    base = s.F.control_copy(base0, "v30t")
    _apply_policy(base, pol, native)
    classes = discard_classes(base)
    snap = _snapshot(base)
    w = None
    for cls, (present, absent) in classes.items():
        if classes_only is not None and cls not in classes_only:
            continue
        for cell in cells or discard_cells():
            for ign in ignores:
                p = present if cell[0] == "A" else absent
                if p is None:
                    unreach.append((bname, cls, cell, ign, policy_name(pol)))
                    continue
                if w is None:
                    w = s.F.control_copy(base, "v30s")
                a = closure.head_bytes(w.path, p)
                _build_cell(w, p, cell, a)
                _set_ignore(w, ign, p)
                hidden = p not in w.git("ls-files", "--others", "--exclude-standard", "--", p).stdout.decode() \
                    .splitlines()
                built = _path_state(w, p, a) == cell and _is_ignored(w, p) == (ign is not None)
                raised = None
                try:
                    discard_fn(w.path)
                except (write.WriteRefused, core.GitError) as e:
                    raised = str(e)[:200]
                tw = w.path / core.TRUST
                rows.append({"background": bname, "cls": cls, "path": p, "cell": list(cell), "ignore": ign,
                             "policy": policy_name(pol), "built": built, "hidden": hidden,
                             "exact": _exact_after(w, p, a), "left": fs_vs_head(w.path), "raised": raised,
                             "trust_crlf": tw.is_file() and b"\r\n" in tw.read_bytes()})
                if not _reset_copy(w, snap):
                    shutil.rmtree(w.path, ignore_errors=True)
                    w = None
    if w is not None:
        shutil.rmtree(w.path, ignore_errors=True)
    shutil.rmtree(base.path, ignore_errors=True)


@control("V30s", "INV-30", "control")
def v30s(R, s):
    """Discard restores the index AND the working tree from HEAD for the complete output set, whatever the index
    and the working files hold and whatever ignore rule names a path: the generated matrix (git's three states x
    every path class of O_w ∪ O_r x three trees x the ignore sources), each cell built, checked to BE that state,
    discarded and judged exactly against the filesystem."""
    cells = discard_cells()
    R.expect("V30s the generated state space of one path: 13 dirty cells", (len(cells), sorted(map(str, cells)) ==
             sorted(map(str, STATE_NAMES))), (13, True))
    R.expect("V30s the direct judge reads the output set closure defines",
             (tuple(sorted(closure.output_spec())),), (tuple(sorted(("assurance/evidence.jsonl",
             "assurance/closure/index.jsonl", "assurance/REPORT.md", "TRUST.md", "assurance/closure/projections",
             "assurance/external"))),))
    rows, unreach = discard_matrix(s, lambda root: write.discard(root=root))
    key = lambda x: (x["background"], x["cls"], tuple(x["cell"]), x["ignore"])
    R.expect("V30s every cell is built as declared (the state and the ignore rule)",
             [key(x) for x in rows if not x["built"]], [])
    R.expect("V30s every cell the trees can hold is exercised (6 path classes x 13 cells x 3 trees x 4 ignore "
             "sources, minus the fixed files HEAD always holds)", (len(rows), len(unreach)),
             (V30S_ROWS, V30S_UNREACHABLE))
    R.expect("V30s every ignore source hides each untracked cell from git's listing",
             sorted({x["ignore"] for x in rows if x["hidden"] and x["cell"][1] is None and x["cell"][2]}, key=str),
             sorted(IGNORE_SOURCES[1:]))
    R.expect("V30s discard succeeds and leaves exactly HEAD in every cell (filesystem, index, status --ignored)",
             [key(x) for x in rows if not x["exact"] or x["raised"]], [])
    R.expect("V30s the witness cell (a staged addition then modified) is exact in every content class and tree",
             sorted({x["background"] for x in rows if x["cell"] == [None, "B", "C"] and x["exact"]}),
             ["fresh", "pending", "published"])
    R.expect("V30s the r3 witness cell (an untracked file under an ignore rule) is exact in every class, tree and "
             "source", sorted({(x["background"], x["ignore"]) for x in rows if x["cell"] == [None, None, "C"]
                               and x["ignore"] and x["exact"]}),
             sorted((b, i) for b in ("fresh", "pending", "published") for i in IGNORE_SOURCES[1:]))
    rows2, _ = discard_matrix(s, _discard_round2, cells=[(None, "B", "C")], ignores=(None,))
    bad2 = sorted((x["background"], x["cls"]) for x in rows2 if not x["exact"])
    R.expect_red("V30s round 2's discard (mutant) leaves the staged-new-then-modified cell in every class and tree",
                 len(bad2), sum(1 for x in rows if x["cell"] == [None, "B", "C"] and x["ignore"] is None))
    rows3, _ = discard_matrix(s, _discard_round3, cells=[(None, None, "C")])
    bad3 = sorted((x["background"], x["cls"], x["ignore"]) for x in rows3 if not x["exact"])
    R.expect_red("V30s round 3's discard (mutant) leaves every ignored untracked output, in every class, tree and "
                 "source", bad3, sorted((x["background"], x["cls"], x["ignore"]) for x in rows
                                        if x["cell"] == [None, None, "C"] and x["ignore"]))


#: The V30s matrix size, pinned so a shrinking matrix is RED: 3 trees x 6 classes x 13 cells = 234 = 181 built +
#: 53 that no tree can hold: the 4 HEAD-absent cells of each fixed file every tree's HEAD carries (the ledger,
#: REPORT.md, TRUST.md in all three trees; the closure index in the two published trees) = 44, and the 9
#: HEAD-present cells of the closure index in the fresh tree (no publication yet, so HEAD has no index) = 9;
#: each crossed with the 4 ignore sources: 724 built + 212 unreachable = 936.
V30S_ROWS, V30S_UNREACHABLE = 724, 212


# ---------------------------------------------------------------- V30t: discard x checkout policy (INV-30, 6.4)
#: The policies under which git checks out TRUST.md's LF blob with CRLF (gitattributes(5)): ``eol=crlf`` always;
#: ``text`` / ``text=auto`` when core.autocrlf=true, or when core.autocrlf=false and core.eol (unset: the
#: platform's native ending) is crlf (autocrlf=input forces LF); no attribute only under core.autocrlf=true
#: (core.eol applies to text-attributed paths alone); ``-text`` and ``eol=lf`` never.
#: The rule lives in ``trust_checkout_crlf``: ``native`` is the platform's line ending an unset core.eol means
#: (gitattributes(5): core.eol defaults to ``native``; git ``convert.c:text_eol_is_crlf``: CRLF exactly when git is
#: built ``NATIVE_CRLF``, as Git for Windows is), so under an LF native 14 of the 36, under a CRLF native 16 (plus
#: ``autocrlf=false eol=unset attr=text`` and ``attr=text=auto``).
HOST_NATIVE_EOL = "crlf" if os.name == "nt" else "lf"
OTHER_NATIVE_EOL = "lf" if HOST_NATIVE_EOL == "crlf" else "crlf"


def trust_checkout_crlf(pol, native):
    """Does git check out TRUST.md's LF blob with CRLF under checkout policy ``pol`` on a platform whose native line
    ending is ``native`` ("lf" / "crlf")? gitattributes(5) / ``convert.c``: ``-text`` and ``eol=lf`` never;
    ``eol=crlf`` always; otherwise core.autocrlf=true gives CRLF (TRUST.md is text, so ``text=auto`` and no
    attribute too; core.eol is then ignored), core.autocrlf=input LF; core.autocrlf=false converts only a path with
    the text attribute, to core.eol, an unset core.eol being ``native``."""
    a, e, t = pol
    if t in ("-text", "text eol=lf"):
        return False
    if t == "text eol=crlf":
        return True
    if a in ("true", "input"):
        return a == "true"
    return t is not None and (e or native) == "crlf"


def crlf_policies(native):
    """The names of the policies under which ``trust_checkout_crlf`` gives CRLF on a ``native`` platform."""
    return sorted(policy_name(p) for p in CHECKOUT_POLICIES if trust_checkout_crlf(p, native))


CRLF_POLICIES = crlf_policies(HOST_NATIVE_EOL)
#: Round 9's literal list (posix's meaning of an unset core.eol), pinned: ``crlf_policies("lf")`` must equal it.
R9_CRLF_POLICIES = sorted(
    [policy_name((a, e, "text eol=crlf")) for a in AUTOCRLF for e in CORE_EOL]
    + [policy_name(("true", e, t)) for e in CORE_EOL for t in ("text", "text=auto", None)]
    + [policy_name(("false", "crlf", t)) for t in ("text", "text=auto")])
#: What an unset core.eol adds on a CRLF-native platform (the native gate log's observed-not-expected).
NATIVE_CRLF_EXTRA = [policy_name(("false", None, "text")), policy_name(("false", None, "text=auto"))]
#: V30t's gate slice of the full cross (the records tool runs all of it): on the published tree, every cell of
#: TRUST.md (the path git converts) and the tracked-deleted / untracked cell of every class, under every policy.
V30T_WITNESS = ("A", "A", None)


def _current_text_crlf_as_lf(root, rel, git, env=None):
    """MUTANT: the CRLF-as-LF ``render.current_text`` (REPORT.md raw; any other file with CRLF read as LF, whatever git
    would store)."""
    text = (Path(root) / rel).read_bytes().decode("utf-8", "replace")
    return text if Path(rel).as_posix() == core.REPORT else text.replace("\r\n", "\n")


def _delta_renders_bytes(root):
    """MUTANT: the byte-only publish render list (raw bytes against HEAD's blob)."""
    return [p_ for p_ in closure.O_R if (Path(root) / p_).exists()
            and (Path(root) / p_).read_bytes() != (closure.head_bytes(root, p_) or b"")]


def _rules_no_identity_set(root, paths, git, env=None):
    """MUTANT: the comparison rule from the attributes alone (the identity set's pin not enforced)."""
    saved = core.IDENTITY_SET
    core.IDENTITY_SET = ("\0never/",)
    try:
        return _RULES(root, paths, git, env)
    finally:
        core.IDENTITY_SET = saved


_RULES = closure.comparison_rules
_CLEAN = closure.clean_bytes


def _clean_bytes_eol_raw(root, path, git, env=None):
    """MUTANT: the git-free (public) arm of the comparison reads the raw bytes (no CRLF as LF)."""
    return (Path(root) / closure.repo_path(root, path)).read_bytes() if not git else _CLEAN(root, path, git, env)


_USE_GIT = closure.use_git


def _use_git_always(root, profile=None, env=None):
    """MUTANT: round 5's defaulted comparison context (every entrypoint may call git)."""
    return True


def _use_git_any_work_tree(root, profile=None, env=None):
    """MUTANT: the CLI's context from "is ``root`` inside any work tree" (a snapshot unpacked inside another
    repository is judged by that repository's checkout policy)."""
    if profile is not None:
        return _USE_GIT(root, profile, env)
    return core.git(root, "rev-parse", "--is-inside-work-tree", check=False, env=env).returncode == 0


def _render_cli(root, *argv):
    """The renderer CLI in-process (``render.main`` with cwd ``root``, as ``python -m tools.evidence.render`` runs
    it): (its return code, or the type name of the exception it raised; its stdout + stderr lines)."""
    import contextlib
    import io
    from tools.evidence import render
    out, cwd = io.StringIO(), os.getcwd()
    os.chdir(root)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = render.main(list(argv))
    except Exception as e:                              # the review's witness: a traceback, not a verdict
        rc = type(e).__name__
    finally:
        os.chdir(cwd)
    return rc, out.getvalue().splitlines()


def _validate_lines(root, profile):
    """The validator's report lines for ``root`` (``validate.run``), or the type name of what it raised."""
    from tools.evidence import validate
    try:
        return validate.run(Path(root), profile)[0]
    except Exception as e:
        return type(e).__name__


def _render_cli_process(s, root, *argv, no_git=False):
    """The real CLI process (``python -E -s -S -m tools.evidence.render``, cwd ``root``): (return code, the last
    output line, stdout then stderr). ``no_git``: PATH holds no git (an empty directory; checked)."""
    import subprocess
    env = core.clean_git_env()
    if no_git:
        d = s.F.tmp / "_no_git_on_path"
        d.mkdir(exist_ok=True)
        env["PATH"] = str(d)
        if shutil.which("git", path=env["PATH"]) is not None:
            raise fac.SetupError("no_git: git is still on PATH")
    p = subprocess.run([sys.executable, "-E", "-s", "-S", "-m", "tools.evidence.render", *argv], cwd=str(root),
                       env=env, capture_output=True, timeout=300)
    lines = (p.stdout + p.stderr).decode("utf-8", "replace").splitlines()
    return p.returncode, lines[-1:] if p.returncode else lines


_MATCHES = closure.matches_head


def _matches_head_follows_symlink(root, entries, env=None):
    """MUTANT: round 5's ``matches_head`` without its entry-type test: a symlink is judged by its target's bytes."""
    root = Path(root)
    out = {}
    for p, (oid, want) in entries.items():
        fp = root / p
        if fp.is_symlink() and fp.is_file():
            if closure.comparison_rules(root, [p], True, env)[p] == closure.EXACT:
                out[p] = fp.read_bytes() == want
            else:
                got = core.git(root, "hash-object", "--stdin", f"--path={p}", env=env, input=fp.read_bytes())
                out[p] = got.stdout.decode().strip() == oid
        else:
            out.update(_MATCHES(root, {p: (oid, want)}, env))
    return out


def _with(mod, name, fn, call):
    saved = getattr(mod, name)
    setattr(mod, name, fn)
    try:
        return call()
    finally:
        setattr(mod, name, saved)


@control("V30t", "INV-30", "control")
def v30t(R, s):
    """Discard recovers under every checkout policy: the V30s matrix crossed with the generated
    checkout-policy axis (core.autocrlf x core.eol x TRUST.md's text/eol attribute), each background checked out
    under the policy, each cell judged against git's checkout of HEAD (byte-exact for the identity set). The
    byte-only postcondition is the paired control, RED exactly where git checks TRUST.md out with CRLF. The render
    and publish consumers of the same comparison rule are crossed with the same axis."""
    pols = CHECKOUT_POLICIES
    R.expect("V30t the checkout-policy axis: 3 core.autocrlf x 2 core.eol x 6 TRUST.md attribute lines",
             (len(pols), len(set(pols)), len(crlf_policies("lf")), len(crlf_policies("crlf"))), (36, 36, 14, 16))
    bgs = discard_backgrounds(s)
    honest = lambda root: write.discard(root=root)
    rows, _ = discard_matrix(s, honest, ignores=(None,), policies=pols, backgrounds=bgs,
                             only={"published": {core.TRUST}})
    cls_rows, _ = discard_matrix(s, honest, cells=[V30T_WITNESS, (None, None, "C")], ignores=(None,), policies=pols,
                                 backgrounds=bgs, only={"published": set(discard_classes(bgs["published"]))})
    allrows = rows + cls_rows
    key = lambda x: (x["policy"], x["cls"], tuple(x["cell"]))
    R.expect("V30t every cell is built as declared under every policy", [key(x) for x in allrows if not x["built"]], [])
    R.expect("V30t every cell is exercised (TRUST.md's 9 HEAD-present cells; the tracked-deleted cell of each of the 6 "
             "classes and the untracked cell of each content directory; x 36 policies)",
             (len(rows), len(cls_rows)), (9 * 36, 8 * 36))
    R.expect("V30t the CRLF rule is one function of the policy and the platform's native ending (gitattributes(5)): "
             "an LF native gives round 9's 14 policies, a CRLF native those and autocrlf=false eol=unset attr=text / "
             "attr=text=auto (16)", (crlf_policies("lf") == R9_CRLF_POLICIES,
                                     sorted(set(crlf_policies("crlf")) - set(crlf_policies("lf"))),
                                     set(crlf_policies("lf")) <= set(crlf_policies("crlf")), len(crlf_policies("crlf"))),
             (True, sorted(NATIVE_CRLF_EXTRA), True, 16))
    R.expect("V30t the checkout representation is the policy's, host platform row (an unset core.eol is this "
             "host's native ending): TRUST.md holds CRLF after discard exactly under the policies gitattributes(5) "
             "gives CRLF", sorted({x["policy"] for x in allrows if x["trust_crlf"]}), crlf_policies(HOST_NATIVE_EOL))
    other, _ = discard_matrix(s, honest, cells=[V30T_WITNESS], ignores=(None,), policies=pols, backgrounds=bgs,
                              only={"published": {core.TRUST}}, native=OTHER_NATIVE_EOL)
    R.expect("V30t the checkout representation is the policy's, other platform row (simulated: an unset core.eol "
             "spelled as the other platform's native ending): TRUST.md holds CRLF after discard exactly under the "
             "policies gitattributes(5) gives CRLF there; every cell exact",
             (sorted({x["policy"] for x in other if x["trust_crlf"]}), len(other),
              [key(x) for x in other if not x["exact"] or x["raised"] or not x["built"]]),
             (crlf_policies(OTHER_NATIVE_EOL), 36, []))
    crlf_row = {HOST_NATIVE_EOL: allrows, OTHER_NATIVE_EOL: other}["crlf"]
    R.expect_red("V30t round 9's expected set (mutant: an unset core.eol is LF on every platform) misses exactly the "
                 "two autocrlf=false eol=unset text cells on the CRLF-native row",
                 sorted({x["policy"] for x in crlf_row if x["trust_crlf"]} - set(R9_CRLF_POLICIES)),
                 sorted(NATIVE_CRLF_EXTRA))
    R.expect("V30t discard succeeds and leaves exactly HEAD's checkout in every cell, class and policy "
             "(filesystem, index, status --ignored; identity set byte-exact)",
             [key(x) for x in allrows if not x["exact"] or x["raised"]], [])
    wit = [x for x in rows if x["policy"] == policy_name(("true", None, None)) and x["cell"] == list(V30T_WITNESS)]
    R.expect("V30t the CRLF witness (core.autocrlf=true, TRUST.md deleted) recovers, TRUST.md CRLF",
             [(x["exact"], x["raised"], x["trust_crlf"]) for x in wit], [(True, None, True)])
    rows4, _ = discard_matrix(s, _discard_bytes_only, cells=[V30T_WITNESS], ignores=(None,), policies=pols,
                              backgrounds=bgs, only={"published": {core.TRUST}})
    R.expect_red("V30t discard with the byte-only postcondition (mutant) refuses exactly the CRLF policies",
                 sorted(x["policy"] for x in rows4 if x["raised"] and "working bytes differ from HEAD: TRUST.md"
                        in x["raised"]), crlf_policies(HOST_NATIVE_EOL))
    rows4o, _ = discard_matrix(s, _discard_bytes_only, cells=[V30T_WITNESS], ignores=(None,), policies=pols,
                               backgrounds=bgs, only={"published": {core.TRUST}}, native=OTHER_NATIVE_EOL)
    R.expect_red("V30t discard with the byte-only postcondition (mutant) refuses exactly the CRLF policies, other "
                 "platform row (simulated)",
                 sorted(x["policy"] for x in rows4o if x["raised"] and "working bytes differ from HEAD: TRUST.md"
                        in x["raised"]), crlf_policies(OTHER_NATIVE_EOL))
    # an identity-set path whose -text pin is overridden: git restores CRLF, the exact rule refuses
    pin = s.F.control_copy(bgs["published"], "v30t-pin")
    fac.put(pin.path / ".git" / "info" / "attributes", f"/{core.REPORT} text eol=crlf\n".encode())
    (pin.path / core.REPORT).unlink()
    pin2 = s.F.control_copy(pin, "v30t-pin2")

    def refusal_of(fn, r):
        try:
            fn(r.path)
        except write.WriteRefused as e:
            return str(e)
        return None
    R.expect("V30t an identity-set file whose -text pin is overridden is refused, not accepted through git's filter",
             refusal_of(honest, pin), f"discard incomplete: working bytes differ from HEAD: {core.REPORT}")
    R.expect_red("V30t the comparison rule without the identity set (mutant) accepts the overridden pin",
                 _with(closure, "comparison_rules", _rules_no_identity_set, lambda: refusal_of(honest, pin2)), None)
    # render: --update then the two-sided check, under every policy, on the pending tree
    from tools.evidence import render
    # the prior file is in the policy's checkout representation, or LF / CRLF whatever the policy (a checkout made
    # under another policy, or an editor's line endings)
    bad_render, bad_bytes, n_render = [], [], 0
    for pol in pols:
        r = s.F.control_copy(bgs["pending"], "v30t-render")
        _apply_policy(r, pol)
        t = r.path / core.TRUST
        checkout = t.read_bytes()
        lf = checkout.replace(b"\r\n", b"\n")
        for prior, b in (("checkout", checkout), ("LF", lf), ("CRLF", lf.replace(b"\n", b"\r\n"))):
            fac.put(t, b)
            records, reg, ck, _ = render.v2_state(r.path)
            wt = closure.use_git(r.path)                # the CLI's context: a work tree
            render.update_file_v2(r.path, core.TRUST, records, reg, ck, wt)
            if render.check_file_v2(r.path, core.TRUST, records, reg, ck, wt):
                bad_render.append((policy_name(pol), prior))
            want = render.expected_text_v2(r.path, core.TRUST, records, reg, ck, wt).encode()
            if t.read_bytes() != _smudge(r, core.TRUST, want):
                bad_bytes.append((policy_name(pol), prior))
            n_render += 1
        shutil.rmtree(r.path, ignore_errors=True)
    R.expect("V30t render --update writes git's checkout of the rendering, and the check is GREEN, under every policy "
             "and prior representation (the policy's checkout, LF, CRLF)", (n_render, bad_render, bad_bytes),
             (3 * len(pols), [], []))
    # a CRLF TRUST.md that git stores as CRLF (core.autocrlf=false, no attribute: a content change) is not the rendering
    r = s.F.control_copy(bgs["published"], "v30t-crlf")
    _apply_policy(r, DEFAULT_POLICY)
    t = r.path / core.TRUST
    fac.put(t, t.read_bytes().replace(b"\n", b"\r\n"))
    records, reg, ck, _ = render.v2_state(r.path)
    diff = r.git("diff", "--quiet", "--", core.TRUST, check=False).returncode
    msg = f"{core.TRUST}: differs from its rendering"
    wt = closure.use_git(r.path)
    R.expect("V30t a CRLF TRUST.md git would commit as CRLF (autocrlf=false) is not the rendering",
             (diff, [m[:len(msg)] for m in render.check_file_v2(r.path, core.TRUST, records, reg, ck, wt)]), (1, [msg]))
    R.expect_red("V30t current_text reading CRLF as LF whatever git stores (mutant) accepts it",
                 _with(render, "current_text", _current_text_crlf_as_lf,
                       lambda: render.check_file_v2(r.path, core.TRUST, records, reg, ck, wt)), [])
    # the renderer CLI itself, on the work tree and on a source snapshot of it (git archive: no .git), per policy
    crlf_cli = {"work": _render_cli(r.path, "--check", core.TRUST)[0],
                "snapshot": _render_cli(s.F.snapshot(r, "v30t-crlf", work_tree=True), "--check", core.TRUST)[0]}
    cli_bad, cli_always, cli_n, sub_bad, val_snap = [], set(), 0, [], []
    # publish: a clean tree checked out with CRLF has no render to commit
    crlf_pub, codes, codes_raw, changed = [], set(), set(), []
    for pol in pols:
        q = s.F.control_copy(bgs["published"], "v30t-pub")
        _apply_policy(q, pol)
        snap = s.F.snapshot(q, "v30t-cli")
        for where, root_ in (("work", q.path), ("snapshot", snap)):
            got = _render_cli(root_, "--check", core.TRUST, "--check", core.REPORT)
            if got != (0, [f"evidence-render: {core.TRUST} OK", f"evidence-render: {core.REPORT} OK"]):
                cli_bad.append((policy_name(pol), where, got[0], got[1][-1:]))
            cli_n += 1
        cli_always.add(_with(closure, "use_git", _use_git_always,
                             lambda: _render_cli(snap, "--check", core.TRUST))[0])
        val_snap.append((policy_name(pol), _validate_lines(snap, "public")))
        if pol in (DEFAULT_POLICY, ("true", None, None)):
            got = _render_cli_process(s, snap, "--check", core.TRUST)
            if got != (0, [f"evidence-render: {core.TRUST} OK"]):
                sub_bad.append((policy_name(pol), got))
        shutil.rmtree(snap, ignore_errors=True)
        if policy_name(pol) in CRLF_POLICIES:
            codes |= {(prof, c) for prof in ("dev", "public") for c in q.validate(prof)[0]}
            codes_raw |= {("public", c) for c in _with(closure, "clean_bytes", _clean_bytes_eol_raw,
                                                        lambda: q.validate("public")[0])}
            crlf_pub.append((write._delta_paths(q.path)[2], _delta_renders_bytes(q.path), write.publish(root=q.path)))
        t = q.path / core.TRUST                     # a content change, in the policy's checkout representation
        fac.put(t, _smudge(q, core.TRUST, t.read_bytes().replace(b"\r\n", b"\n") + b"a changed line\n"))
        changed.append(tuple(write._delta_paths(q.path)[2]))
        shutil.rmtree(q.path, ignore_errors=True)
    R.expect("V30t publish lists a changed rendering under every policy", sorted(set(changed)), [(core.TRUST,)])
    # a snapshot unpacked inside another work tree (whose policy, autocrlf=false, would commit the snapshot's CRLF
    # TRUST.md as CRLF); the real CLI process with no git on PATH; --update in a snapshot
    host = s.F.control_copy(bgs["published"], "v30t-host")
    _apply_policy(host, DEFAULT_POLICY)
    crq = s.F.control_copy(bgs["published"], "v30t-crq")
    _apply_policy(crq, ("true", None, None))
    nested = s.F.snapshot(crq, "v30t-nested", parent=host.path / "vendor")
    ok_t = (0, [f"evidence-render: {core.TRUST} OK"])
    nested_cli = (_render_cli(nested, "--check", core.TRUST),
                  _render_cli_process(s, s.F.snapshot(crq, "v30t-nogit"), "--check", core.TRUST, no_git=True))
    nested_any = _with(closure, "use_git", _use_git_any_work_tree,
                       lambda: _render_cli(nested, "--check", core.TRUST))[0]
    up = s.F.snapshot(crq, "v30t-update")
    tu = up / core.TRUST
    good = tu.read_bytes().replace(b"\r\n", b"\n")
    edited = tu.read_bytes().replace(b"<!-- evidence:end", b"| a hand-edited row |\r\n<!-- evidence:end", 1)
    fac.put(tu, edited)
    update = (edited != good.replace(b"\n", b"\r\n"), _render_cli(up, "--update", core.TRUST),
              tu.read_bytes() == good, _render_cli(up, "--check", core.TRUST))
    R.expect("V30t the renderer CLI checks TRUST.md and REPORT.md OK on the work tree and on its source snapshot (git "
             "archive, no .git) under every policy; and as the real `python -m tools.evidence.render` process on the "
             "snapshot (default and autocrlf=true policies)", (cli_n, cli_bad, sub_bad), (2 * len(pols), [], []))
    R.expect("V30t the CLI's comparison context is the tree's: a CRLF TRUST.md git would commit as CRLF is RED on the "
             "work tree (git's rule) and OK on a snapshot of the same files (no git)", crlf_cli,
             {"work": 1, "snapshot": 0})
    R.expect("V30t the CLI is OK on a snapshot nested inside another work tree and, as a process, with no git on PATH",
             nested_cli, (ok_t, ok_t))
    R.expect("V30t render --update on a source snapshot rewrites a hand-edited TRUST.md as the LF rendering, and the "
             "check is then OK", update, (True, (0, [f"evidence-render: updated {core.TRUST}"]), True, ok_t))
    R.expect("V30t the validator's public profile is OK on the source snapshot under every policy (no git call)",
             [x for x in val_snap if x[1] != []], [])
    R.expect_red("V30t the CLI with round 5's defaulted context (mutant: git always) raises on every source snapshot",
                 sorted(cli_always), ["GitError"])
    R.expect_red("V30t the context 'inside any work tree' (mutant) reports the nested snapshot's TRUST.md as differing "
                 "from its rendering", nested_any, 1)
    for d in (host.path, crq.path, up):
        shutil.rmtree(d, ignore_errors=True)
    # an output replaced by a symlink to a file holding HEAD's bytes (the entry type, not the bytes, differs)
    # (a platform-capable arm: where this platform cannot make a symlink, both arms are recorded unavailable)
    sym, sym_mut, no_link = [], [], None
    bytes_of = lambda q: [x for x in write.discard_postcondition(q.path) if x.startswith("working bytes")]
    for rel in (core.TRUST, core.REPORT):
        q = s.F.control_copy(bgs["published"], "v30t-sym")
        _apply_policy(q, ("true", None, None))
        side = q.path / ".git" / "v30t-target"
        fac.put(side, (q.path / rel).read_bytes())
        (q.path / rel).unlink()
        made = fac.symlink(side, q.path / rel)
        if made is not True:
            no_link = made
            shutil.rmtree(q.path, ignore_errors=True)
            break
        sym.append(bytes_of(q))
        sym_mut.append(_with(closure, "matches_head", _matches_head_follows_symlink, lambda: bytes_of(q)))
        shutil.rmtree(q.path, ignore_errors=True)
    lab_sym = ("V30t the discard postcondition names an output replaced by a symlink to HEAD's bytes (git rule and "
               "exact rule)")
    lab_sym_red = "V30t matches_head judging a symlink by its target's bytes (mutant) accepts the symlinked outputs"
    if no_link is None:
        R.expect(lab_sym, sym, [[f"working bytes differ from HEAD: {core.TRUST}"],
                                [f"working bytes differ from HEAD: {core.REPORT}"]])
        R.expect_red(lab_sym_red, sym_mut, [[], []])
    else:
        R.unavailable(lab_sym, "green", no_link)
        R.unavailable(lab_sym_red, "red", no_link)
    R.expect("V30t the validator is GREEN on a clean tree checked out under every CRLF policy (dev: git's clean "
             "filter; public, no git call: CRLF read as LF)", sorted(codes), [])
    R.expect_red("V30t the public profile reading TRUST.md's raw bytes (mutant) reports the CRLF checkout as a "
                 "differing rendering", sorted(codes_raw), [("public", "INV-8:rendering-differs")])
    R.expect("V30t publish lists no rendering for a clean tree checked out with CRLF (every CRLF policy)",
             sorted({(tuple(a), tuple(c)) for a, _, c in crlf_pub}), [((), ())])
    R.expect_red("V30t the byte-only render list (mutant) lists TRUST.md under every CRLF policy",
                 sorted({tuple(b) for _, b, _ in crlf_pub}), [(core.TRUST,)])


# ---------------------------------------------------------------- G20: the one fixture-launcher authority (B5, T3/T17)
def _raise_no_privilege(src, dst, *a, **k):
    """The OSError CPython raises for ``os.symlink`` on Windows without the symlink privilege (``os_symlink_impl``:
    ``CreateSymbolicLinkW`` fails with ERROR_PRIVILEGE_NOT_HELD, carried as ``winerror`` 1314)."""
    import errno as _e
    e = OSError(_e.EINVAL, "A required privilege is not held by the client", str(src), None, str(dst))
    e.winerror = 1314
    raise e


def _raise_errno(code):
    def raise_(src, dst, *a, **k):
        raise OSError(code, os.strerror(code), str(src), None, str(dst))
    return raise_


def _raise_not_implemented(src, dst, *a, **k):
    raise NotImplementedError("symlink: dir_fd unavailable on this platform")


def _symlink_catch_all(target, link):
    """MUTANT: round 4's V30p handling as the builder: every OSError is taken for a platform without symlinks."""
    try:
        os.symlink(target, link)
    except OSError as e:
        return fac.Unavailable("symlink", str(e))
    return True


def _round3_factory_writes(root):
    """MUTANT: round 3's v2 factory writers of the three generated registries (``Path.write_text`` with no
    ``newline``: text mode, so the bytes are the host's), rewriting the same text."""
    for fn in ("producers.json", "policies.json", "assumptions.json"):
        f = Path(root) / "assurance" / fn
        f.write_text(f.read_bytes().decode("utf-8"))                      # the planted fault (no put)


def _text_mode_probe(d):
    """Text-mode writes (``Path.write_text``, ``open(..., "w")``) and ``put`` under the Windows emulation, in a
    scratch directory outside any tree: the emulation's own witness."""
    d.mkdir(parents=True, exist_ok=True)
    with fac.windows_text_mode():
        (d / "t.txt").write_text("a\nb\n")
        with open(d / "o.txt", "w") as fh:
            fh.write("é\n")
        fac.put(d / "p.txt", "a\nb\n")
        fac.put(d / "u.txt", "é\n")
    return d


def identity_cr(root):
    """Every file of the identity set (``core.IDENTITY_SET``) in ``root``'s working tree that carries a CR byte,
    read from the filesystem (tracked or not)."""
    out = []
    for pre in core.IDENTITY_SET:
        fp = Path(root) / pre.rstrip("/")
        files = [fp] if fp.is_file() else [x for x in sorted(fp.rglob("*")) if x.is_file()] if fp.is_dir() else []
        out += [x.relative_to(root).as_posix() for x in files if b"\r" in x.read_bytes()]
    return out


def windows_fixture_tree(s, name, mutate=None):
    """A fixture tree built, emitted, published and rendered with the Windows text-mode write in force
    (``factory.windows_text_mode``): every byte the factory and the shipped writer produce goes through the
    Windows rule. ``mutate``: a planted writer run under the same rule before the last commit."""
    with fac.windows_text_mode():
        r = s.F.repo("fixture", name)
        r.emit(harness_batch(r, "nuitka_basics", "js")[:1])
        r.publish()
        s.F.render(r)
        if mutate is not None:
            mutate(r.path)
        r.commit("windows text mode")
    return r


@control("G20", "the fixture launcher and the fixture bytes are host-independent (Windows and POSIX); the binary "
         "binding holds", "fixture")
def g20(R, s):
    import subprocess as _sp
    F = s.F
    # -- the fixture bytes (one writer, review r3 finding 2)
    import builtins
    import io as _io
    # "restored" is relative to the open in force before the probe: a process-wide emulation (winmode_run, or a
    # host's own wrapper) may already have replaced the stock io.open
    opens_before = (builtins.open, _io.open)
    probe = _text_mode_probe(F.tmp / "_g20_text")
    R.expect("G20 bytes: the emulated Windows text mode writes as CPython's writer does (CRLF, cp1252), put does not",
             ((probe / "t.txt").read_bytes(), (probe / "o.txt").read_bytes(), (probe / "p.txt").read_bytes(),
              (probe / "u.txt").read_bytes(), (builtins.open, _io.open) == opens_before),
             (b"a\r\nb\r\n", b"\xe9\r\n", b"a\nb\n", b"\xc3\xa9\n", True))
    R.expect("G20 bytes: the text-mode writers the whitelist admits are exactly the two planted ones (the emulation "
             "probe, round 3's mutant)", fac.PLANTED_TEXT_WRITERS,
             {"tools/evidence/selftest_v2.py": ("_round3_factory_writes", "_text_mode_probe")})
    R.expect("G20 bytes: every file write in the factory modules is the one writer (factory.put)",
             [w for m in fac.FACTORY_MODULES for w in fac.write_sites((F.real / m).read_text(encoding="utf-8"), m)], [])
    planted = (F.real / "tools/evidence/factory.py").read_text(encoding="utf-8").replace(
        'put(a / "producers.json", json.dumps(reg', '(a / "producers.json").write_text(json.dumps(reg', 1)
    planted += ("\n\ndef _planted(p, m):\n    p.write_bytes(b'')\n    with open(p, m) as fh:\n        fh.write('x')\n"
                "    with p.open('a') as fh:\n        fh.write('y')\n")
    R.expect_red("G20 bytes: round 3's registry writer (write_text) and planted write_bytes / open(mode) / Path.open "
                 "writes are each named by the whitelist", [w.split(": ", 1)[1] for w in fac.write_sites(planted, "factory.py")],
                 [".write_text(...)", ".write_bytes(...)", "open(..., m)", "open(..., 'a')"])
    # -- the fixture entry types (one platform-capable builder, review r5 finding 2)
    R.expect("G20 entry types: every symlink in the factory modules is made by the one builder (factory.symlink); the "
             "whitelist admits exactly the one planted mutant",
             ([w for m in fac.FACTORY_MODULES for w in fac.symlink_sites((F.real / m).read_text(encoding="utf-8"), m)],
              fac.PLANTED_SYMLINK_SITES), ([], {"tools/evidence/selftest_v2.py": ("_symlink_catch_all",)}))
    planted = (F.real / "tools/evidence/selftest_v2.py").read_text(encoding="utf-8").replace(
        "made = fac.symlink(side, q.path / rel)", "made = os.symlink(side, q.path / rel)", 1)
    planted += "\n\ndef _planted(p):\n    p.symlink_to('x')\n"
    R.expect_red("G20 entry types: round 5's raw os.symlink in V30t and a planted Path.symlink_to are each named",
                 [w.split(": ", 1)[1] for w in fac.symlink_sites(planted, "tools/evidence/selftest_v2.py")],
                 ["os.symlink(...)", "p.symlink_to(...)"])
    sd = F.tmp / "_g20_symlink"
    sd.mkdir(parents=True, exist_ok=True)
    fac.put(sd / "target", b"t\n")
    import errno as _errno

    def injected(builder, raise_):
        """``builder`` with ``os.symlink`` failing as ``raise_`` does (None: no ``os.symlink`` at all): the
        builder's verdict (its result's type and capability, or the exception's type) and whether a link exists."""
        link = sd / "link"
        saved = getattr(os, "symlink", None)
        if raise_ is None:
            del os.symlink
        else:
            os.symlink = raise_
        try:
            got = builder(sd / "target", link)
            verdict = (type(got).__name__, getattr(got, "capability", None))
        except Exception as e:
            verdict = (type(e).__name__, None)
        finally:
            os.symlink = saved
        return verdict + (os.path.lexists(link),)
    platform_cases = (("winerror 1314", _raise_no_privilege), ("EPERM", _raise_errno(_errno.EPERM)),
                      ("EOPNOTSUPP", _raise_errno(_errno.EOPNOTSUPP)), ("ENOSYS", _raise_errno(_errno.ENOSYS)),
                      ("NotImplementedError", _raise_not_implemented), ("no os.symlink", None))
    broken_cases = (("EEXIST", _raise_errno(_errno.EEXIST)), ("ENOENT", _raise_errno(_errno.ENOENT)),
                    ("EACCES", _raise_errno(_errno.EACCES)))
    R.expect("G20 entry types: the builder records the platform's lack of symlinks as Unavailable and makes nothing "
             "(Windows' missing privilege, WinError 1314; EPERM / EOPNOTSUPP / ENOSYS; NotImplementedError; no "
             "os.symlink); a broken fixture (EEXIST, ENOENT, EACCES) is raised",
             ([(n, injected(fac.symlink, f)) for n, f in platform_cases],
              [(n, injected(fac.symlink, f)[0]) for n, f in broken_cases]),
             ([(n, ("Unavailable", "symlink", False)) for n, _ in platform_cases],
              [("EEXIST", "FileExistsError"), ("ENOENT", "FileNotFoundError"), ("EACCES", "PermissionError")]))
    R.expect_red("G20 entry types: round 4's catch-all (every OSError is a missing symlink, mutant) records each "
                 "broken fixture as unavailable",
                 [(n, injected(_symlink_catch_all, f)[0]) for n, f in broken_cases],
                 [(n, "Unavailable") for n, _ in broken_cases])
    wt = windows_fixture_tree(s, "g20win")
    R.expect("G20 bytes: a tree built, emitted, published and rendered under Windows text mode has no CR byte in its "
             "identity set", identity_cr(wt.path), [])
    R.green("G20 bytes: that tree is dev GREEN through the real validator", *wt.validate("dev"))
    wm = windows_fixture_tree(s, "g20winm", mutate=_round3_factory_writes)
    R.expect_red("G20 bytes: round 3's writers under Windows text mode: the dev validator names each CR file",
                 sorted(ln for ln in wm.validate("dev")[1] if "byte hygiene" in ln),
                 sorted(f"[V1:rule] byte hygiene: assurance/{fn}: CR byte in the dev<->mirror identity set"
                        for fn in ("assumptions.json", "policies.json", "producers.json")))
    # -- the launcher (review r2 finding 3)
    d = F.tmp / "_bin_g20"
    d.mkdir(parents=True, exist_ok=True)
    py = d / "fake_pyths.py"
    fac.put(py, (F.fake.parent / "fake_pyths.py").read_text(encoding="utf-8"))
    nt, px = fac.launcher(d, "fake_pyths", py, "nt"), fac.launcher(d, "fake_pyths", py, "posix")
    R.expect("G20 the Windows launcher is a .cmd batch file; the POSIX one an executable #! file",
             (nt.suffix, nt.read_bytes().endswith(b" %*\r\n"), px.suffix, px.read_bytes()[:10]), (".cmd", True, "", b"#!/bin/sh\n"))
    R.expect("G20 the host's fixtures are built through the authority (fake pyths, fake engine)",
             sorted({F.fake.suffix, _fake_engine(F).suffix}), [".cmd" if os.name == "nt" else ""])
    R.expect("G20 the Windows command line CPython builds for the .cmd launcher, and how CreateProcess starts it",
             fac.windows_start([nt, "build-info"]), ("batch", _sp.list2cmdline([str(nt), "build-info"])))
    R.expect("G20 that command line parses back to the same argv (list2cmdline / CommandLineToArgvW round trip)",
             fac.win_argv(fac.windows_start([nt, "build-info"])[1]), [str(nt), "build-info"])
    rt = ["a b", 'q"x', "back\\\\", "tr\\", "", "\\\\\"", "tab\tx", "%PATH%"]
    R.expect("G20 the argv round trip over the quoting edge catalogue (space, quote, trailing backslashes, empty, tab)",
             fac.win_argv(_sp.list2cmdline(rt)), rt)
    red = []
    try:
        fac.windows_start([px, "build-info"])
    except OSError as e:
        red = [e.errno]
    R.expect_red("G20 round 2's launcher (an extensionless #! file) is refused by the Windows start rule", red, [193])
    r = s.published("fixture", "g20")
    reg = core.load_registry(r.path)
    h = r.head()

    def stamp(exe, commit=None, dirty=False):
        fac.put(exe.with_name("fake_pyths.json"), json.dumps(
            {"commit": commit or h, "dirty": dirty, "name": "pythscribe", "schema": 1, "version": fac.V}))
        return write.SubjectRun.start(exe, r.path)

    for plat, exe, run in (("windows", nt, fac.windows_run), ("host", F.fake, None)):
        R.green(f"G20 {plat}: the launcher stamp at HEAD binds (GREEN)",
                write_ok(lambda: write.check_binary_subject(r.path, stamp(exe), [], reg, run=run)))
        R.check(f"G20 {plat}: a stamp of another commit is refused", {"W:refused"},
                refusal(lambda: write.check_binary_subject(r.path, stamp(exe, "1" * 40), [], reg, run=run), "!= HEAD"),
                write_ok(lambda: write.check_binary_subject(r.path, stamp(exe), [], reg, run=run)))
        R.check(f"G20 {plat}: a dirty build is refused", {"W:refused"},
                refusal(lambda: write.check_binary_subject(r.path, stamp(exe, dirty=True), [], reg, run=run), "dirty"),
                write_ok(lambda: write.check_binary_subject(r.path, stamp(exe), [], reg, run=run)))
        sr = stamp(exe)
        orig = exe.read_bytes()
        fac.put(exe, orig.replace(b"-E -s -S", b"-E -s -S ", 1))
        changed = refusal(lambda: write.check_binary_subject(r.path, sr, [], reg, run=run), "bytes changed")
        fac.put(exe, orig)
        R.check(f"G20 {plat}: the launcher's bytes changed since the run started is refused", {"W:refused"}, changed,
                write_ok(lambda: write.check_binary_subject(r.path, sr, [], reg, run=run)))
        other = write.SubjectRun((str(py),), str(exe), h, write.sha256_file(exe))
        R.check(f"G20 {plat}: argv that is not [the bound launcher] is refused", {"W:refused"},
                refusal(lambda: write.check_binary_subject(r.path, other, [], reg, run=run), "argv must equal"),
                write_ok(lambda: write.check_binary_subject(r.path, stamp(exe), [], reg, run=run)))
    # -- the deadline is a hang guard, not a speed limit: a slow launcher is judged by its stamp, a launcher that never
    # answers is refused, and neither verdict depends on how loaded the host is (each fake is slower than ANY deadline
    # it is meant to pass or fail by a fixed margin, never by a race)
    R.expect("G20 the build-info deadline is the hang guard (>= 60 s, read at call time by every waiting site)",
             (core.HANG_GUARD_S >= 60, inspect.signature(write.build_info).parameters["timeout"].default,
              inspect.signature(write.engine_info).parameters["timeout"].default,
              inspect.signature(fac.windows_run).parameters["timeout"].default,
              inspect.signature(core.git).parameters["timeout"].default), (True, None, None, None, None))
    slow_s = 11                                    # past the 10 s limit a loaded host reached
    for tag, body in (("slow", f"time.sleep({slow_s})\n"), ("mute", "time.sleep(20)\nsys.exit(3)\n")):
        fac.put(d / f"fake_{tag}.py", "import json, pathlib, sys, time\n" + body +
                "ans = json.loads((pathlib.Path(__file__).parent / 'fake_pyths.json').read_text())\n"
                "if sys.argv[1:] == ['build-info']:\n    print(json.dumps(ans, sort_keys=True, separators=(',', ':')))\n"
                "    sys.exit(0)\nsys.exit(2)\n")
    slow, mute = fac.launcher(d, "fake_slow", d / "fake_slow.py"), fac.launcher(d, "fake_mute", d / "fake_mute.py")
    # the RED twin: the same slow launcher under a speed limit (any limit below its sleep refuses it; 2 s keeps it cheap)
    run_short = (lambda argv, timeout: (_sp.run([str(a) for a in argv], capture_output=True, timeout=2)))
    R.check(f"G20 host: a launcher slower than the replaced 10 s limit ({slow_s} s) binds through the hang guard; "
            "under a speed limit it is refused",
            {"W:refused"}, refusal(lambda: write.check_binary_subject(r.path, stamp(slow), [], reg, run=run_short),
                                   "timed out"),
            write_ok(lambda: write.check_binary_subject(r.path, stamp(slow), [], reg)))
    guard = core.HANG_GUARD_S
    try:
        core.HANG_GUARD_S = 2                      # the planted short guard: `mute` answers after 20 s, if ever
        mute_red = refusal(lambda: write.check_binary_subject(r.path, stamp(mute), [], reg), "timed out after 2")
    finally:
        core.HANG_GUARD_S = guard
    R.check("G20 host: a launcher that never answers is refused (the write cannot hang)", {"W:refused"}, mute_red,
            write_ok(lambda: write.check_binary_subject(r.path, stamp(F.fake), [], reg)))
    sr = stamp(px)
    R.check("G20 windows: round 2's #! launcher cannot start under the Windows rule (build-info refused)",
            {"W:refused"}, refusal(lambda: write.check_binary_subject(r.path, sr, [], reg, run=fac.windows_run),
                                   "build-info failed to run"),
            write_ok(lambda: write.check_binary_subject(r.path, stamp(nt), [], reg, run=fac.windows_run)))


# ================================================================ the runner's own property (T18, B5: a planted fault of ITS property)
@control("Gc", "T18 control completeness and reported-set provenance", "real tree (read-only)")
def gc(R, s):
    reg = fac.load_registry(s.F.real)
    full = [(k, arm, True) for k in {**reg["controls"], **reg.get("added", {})} if k not in reg["exempt"]
            for arm in ("red", "green")]
    R.expect("Gc twin: the registry's every control with both arms executed is complete", fac.completeness(full, reg), [])
    R.expect("Gc twin: the pinned registry equals the spec and covers every invariant",
             fac.registry_errors(s.F.real, reg), [])
    drop = [a for a in full if a[0] != "V3a"]
    R.expect("Gc1 a registered control that recorded nothing is named missing", fac.completeness(drop, reg),
             ["registered control V3a has no executed green/red arm"])
    no_green = [a for a in full if a != ("V6a", "green", True)]
    R.expect("Gc1b a control with no executed GREEN twin is named", fac.completeness(no_green, reg),
             ["registered control V6a has no executed green arm"])
    R.expect("Gc2 an empty result list is RED", fac.completeness([], reg), ["no control executed (empty result list)"])
    q = fac.Runner(s.F, verbose=False)
    verdicts = (q.check("Gc3 manufactured fault", {"INV-1:x"}, {"INV-1:x"}, fac.Reported()),
                q.check("Gc4 literal twin", {"INV-1:x"}, fac.Reported({"INV-1:x"}), set()),
                q.check("Gc5 empty report, declared reason", {"INV-1:x"}, fac.Reported(), fac.Reported()),
                q.check("Gc6 empty declared set", set(), fac.Reported(), fac.Reported()),
                q.check("Gc7 a filtered report", {"INV-1:x"}, fac.Reported({"INV-1:x", "INV-2:y"}) & {"INV-1:x"},
                        fac.Reported()),
                q.green("Gc8 a literal GREEN", set()),
                q.check("Gc twin: an executed exact report", {"INV-1:x"}, fac.Reported({"INV-1:x"}), fac.Reported()),
                q.green("Gc twin: an executed empty report", fac.Reported()))
    R.expect("Gc3-Gc8 the runner fails every manufactured, literal, filtered or empty set; passes the executed twin",
             verdicts, (False, False, False, False, False, False, True, True))
    bad = dict(reg, controls={k: v for k, v in reg["controls"].items() if k != "V29a"})
    # the spec is in the development tree only: a published tree has nothing to compare the registry with
    dev = (Path(s.F.real) / core.SNAPSHOT_SCRIPT).is_file()
    R.expect("Gc9 a registry missing a spec row differs from the spec", fac.registry_errors(s.F.real, bad),
             [f"control registry differs from {fac.SPEC_VALIDATION} section 1: ['V29a']"] if dev else [])
    lone = dict(reg, exempt=dict(reg["exempt"], **{k: "x" for k, v in reg["controls"].items() if "INV-14" in v}))
    R.expect("Gc10 exempting every control of an invariant leaves it uncovered",
             [x for x in fac.registry_errors(s.F.real, lone) if "INV-14" in x],
             ["invariant INV-14 has no registered (non-exempt) control"])

    # the execution manifest (B4: every execution and its exact arms), judged on the manifest's own full record
    man = fac.load_manifest(s.F.real)
    ex = man["executions"]
    ids = [c[0] for c in CONTROLS]
    rec = [(e, a[0], a[1], True) for e in ex for a in ex[e]]
    R.expect("Gc twin: every manifest execution with exactly its arms is complete", fac.execution_completeness(rec, man), [])
    R.expect("Gc twin: the manifest equals the runner's executions and covers the registry",
             fac.manifest_errors(man, reg, ids), [])
    R.expect("Gc11 each execution omitted alone (it returns without recording) is named, for every execution",
             [fac.execution_completeness([x for x in rec if x[0] != e], man) for e in ex],
             [[f"required execution {e} recorded nothing"] for e in ex])
    miss = [j for j, x in enumerate(rec)
            if not any(x[0] in m for m in fac.execution_completeness(rec[:j] + rec[j + 1:], man))]
    R.expect("Gc12 each required arm dropped alone is named under its execution, for every arm", (len(rec), miss),
             (sum(len(v) for v in ex.values()), []))
    j = next(i for i, x in enumerate(rec) if x[0] == "G5p2")
    moved = rec[:j] + [("V27b",) + rec[j][1:]] + rec[j + 1:]
    R.expect("Gc13 an arm credited to another execution (G5p2's arm recorded under V27b) fails both",
             sorted({m.split()[0] + " " + m.split()[1] + " " + m.split()[2] for m in fac.execution_completeness(moved, man)}),
             ["execution V27b recorded", "required execution G5p2"])
    R.expect("Gc14 an arm recorded outside any execution is named", fac.execution_completeness(
        rec + [(None, "V1a stray", "green", True)], man), ["execution None is not in the execution manifest"])
    R.expect("Gc15 a runner execution without a manifest row, and a row the runner does not run, are named",
             fac.manifest_errors(dict(man, executions={k: v for k, v in ex.items() if k != "P35"}), reg, ids + []) +
             fac.manifest_errors(man, reg, [i for i in ids if i != "T14"]),
             ["runner execution P35 has no execution-manifest row", "execution-manifest row T14 is not run by the runner"])
    # platform-capable arms (review r5 finding 2): unavailable only where declared, only with the builder's token
    decl = man.get("platform_arms") or []
    un = [(e, lab, kind, cap) for e, lab, kind, cap in decl]
    R.expect("Gc17 twin: the manifest declares platform-capable arms, each one of its execution's arms; recorded "
             "unavailable (with their capability) they are complete", (len(decl) > 0, fac.manifest_errors(man, reg, ids),
                                                                      fac.execution_completeness(rec, man, un)),
             (True, [], []))
    other = next(x for x in rec if (x[0], x[1], x[2]) not in {(e, lab, kind) for e, lab, kind, _ in decl})
    R.expect("Gc18 an arm recorded unavailable that the manifest does not declare, or under another capability, is "
             "named", (fac.execution_completeness(rec, man, [(other[0], other[1], other[2], "symlink")]),
                       fac.execution_completeness(rec, man, [un[0][:3] + ("other",)])),
             ([f"execution {other[0]} recorded the {other[2]} arm {other[1]!r} unavailable (symlink), which the "
               "manifest does not declare platform-capable"],
              [f"execution {un[0][0]} recorded the {un[0][2]} arm {un[0][1]!r} unavailable (other), which the "
               "manifest does not declare platform-capable"]))
    q2 = fac.Runner(s.F, verbose=False)
    q2.current = "Gc19"
    R.expect("Gc19 Runner.unavailable fails an arm marked unavailable without the builder's token, records one with it "
             "(not as passed: it is listed apart)",
             (q2.unavailable("Gc19 x", "green", "skipped"), q2.unavailable("Gc19 y", "green",
                                                                           fac.Unavailable("symlink", "test")),
              q2.unavailable_arms), (False, True, [("Gc19", "Gc19 y", "green", "symlink")]))
    R.expect("Gc20 a malformed platform-arm row is named (unknown execution, an arm the execution lacks, an unknown "
             "capability)", [m.split(" is not")[0] for m in fac.manifest_errors(
                 dict(man, platform_arms=[["NOPE", "x", "green", "symlink"], ["V30t", "x", "green", "symlink"],
                                          decl[0][:3] + ["other"]]), reg, ids)],
             ["execution-manifest platform arm ['NOPE', 'x', 'green', 'symlink']",
              "execution-manifest platform arm ['V30t', 'x', 'green', 'symlink']",
              f"execution-manifest platform arm {decl[0][:3] + ['other']!r}"])
    R.expect("Gc16 an empty or malformed manifest is RED", (fac.manifest_errors({}, reg, ids),
             fac.manifest_errors(dict(man, executions=dict(ex, G4=[])), reg, ids),
             fac.execution_completeness([], man)),
             (["execution manifest empty"], ["execution-manifest row G4 requires no arm"],
              ["no control executed (empty result list)"]))


# ================================================================ G21: fixture paths native Windows can hold
#: The edge catalogue of the naming authority, generated from CPython's own Windows rule tables
#: (``ntpath._reserved_chars``, ``ntpath._reserved_names``) plus the forms round 6 produced (a label slice ending in
#: a space, or in a space after a non-ASCII character), separators, dots, case, length and the empty label.
def _g21_labels():
    import ntpath
    out = ["V17a an empty-body 401"[:8], "V8a ★ a clean result"[:6], "V29c an envelope"[:8], "V8b a renderer"[:6],
           "x.", "x ", "x. .", " ", ".", "..", "", "a/b", "a\\b", "C:", "a:b", "c:x", "★", "★ ", "a" * 100, "b" * 300,
           "V16f repro.rules.assumptions_version names a later version than the closure's"]
    out += [f"a{c}b" for c in sorted(ntpath._reserved_chars)]
    for n in sorted(ntpath._reserved_names):
        out += [n, n.lower(), n + ".txt", n + " .x", n + " "]
    return out


#: The planted paths G21's audit must name, one per Windows rule, and the rule's text: round 7's seven, then the
#: review's variations (a trailing space / dot on a short name, device names with and without an extension, a
#: colon that ``ntpath.isreserved`` would read as a drive).
G21_PLANTED = [("planted-V17a an ", "ends in a space or a dot"), ("planted-V8a ★ ", "ends in a space or a dot"),
               ("planted.", "ends in a space or a dot"), ("pl:anted", "reserved character"),
               ("NUL.txt", "reserved device name"), ("con", "reserved device name"),
               ("tab\there", "reserved character"),
               ("x ", "ends in a space or a dot"), ("x.", "ends in a space or a dot"),
               ("AUX", "reserved device name"), ("PRN.txt", "reserved device name"),
               ("COM1", "reserved device name"), ("LPT1.txt", "reserved device name"),
               ("a:b", "reserved character")]
#: The kinds the planted arms must observe, in planting order (the names above, then a case-folded sibling pair, a
#: path over the budget, an invalid middle component).
G21_PLANTED_KINDS = [k for _, k in G21_PLANTED] + ["case", "budget", "ends in a space or a dot"]
#: A Windows root for the simulated-Windows arms (any host): the release host's temporary-directory shape.
G21_WIN_ROOT = "C:\\Users\\u\\AppData\\Local\\Temp\\evw-simulated"


def _g21_kind(t):
    return ("ends in a space or a dot" if "ends in a space" in t else "reserved character" if "reserved char" in t
            else "reserved device name" if "device name" in t else "case" if "(case)" in t
            else "budget" if "budget" in t else t)


def _g21_planted(root, flavour, cwd):
    """Note every planted path (without creating it: the host OS would refuse or silently rename it) under ``root``
    through a PathAudit reasoning in ``flavour`` with the cwd ``cwd``; the kinds it names, in planting order. The
    spellings vary the way callers write paths: the flavour's separator, ``/`` (both are separators on Windows), and
    one path relative to the cwd (the root)."""
    import ntpath
    a = fac.PathAudit(flavour=flavour, cwd=lambda: cwd)
    a.roots.append(root)
    sep = flavour.sep
    for i, (name, _) in enumerate(G21_PLANTED):
        if i % 3 == 1 and flavour is ntpath:
            a.note(root + "/001-control-x/" + name)
        elif i % 3 == 2:
            a.note("001-control-x" + sep + name)
        else:
            a.note(root + sep + "001-control-x" + sep + name)
    a.note(root + sep + "001-control-x" + sep + "Case")
    a.note(root + sep + "001-control-x" + sep + "case")
    a.note(sep.join([root, "d" * 60, "e" * 60, "f" * 70]))
    a.note(sep.join([root, "001-control-x", "mid ", "leaf"]))
    # not below the root, so never a problem of it: the root itself, a ``..`` out of it, a sibling sharing its prefix
    a.note(root)
    a.note(root + sep)
    a.note(sep.join([root, "..", "outside", "x "]))
    a.note(root + "X" + sep + "x ")
    return [_g21_kind(t) for _, t in a.problems]


def _win_full_path_name(path, cwd):
    """What native Windows' ``os.path.abspath`` returns for ``path`` (CPython 3.14.7 ``Lib/ntpath.py:abspath`` ->
    ``nt._getfullpathname`` -> Win32 ``GetFullPathNameW``), emulated on any host for round 7's mutant: the path made
    absolute and lexically normalised, then the LAST segment's trailing spaces and dots removed, and a last segment
    whose base (before the first dot, trailing spaces removed) is a DOS device name mapped to ``\\\\.\\<name>``
    (the device namespace, outside every root). A middle segment is kept as written."""
    import ntpath
    p = path if ntpath.isabs(path) else cwd.rstrip("\\/") + "\\" + path
    head, _, last = ntpath.normpath(p).rpartition("\\")
    if last not in (".", ".."):
        last = last.rstrip(" .")
    if last.partition(".")[0].rstrip(" ").upper() in ntpath._reserved_names:
        return "\\\\.\\" + last.partition(".")[0].rstrip(" ")
    return head + "\\" + last


def _r7_supplied_rel(path, root, flavour=os.path, cwd=os.getcwd):
    """Round 7's audit input (the mutant): the path through the platform's ``abspath`` first, then ``relpath``;
    under the Windows flavour, ``abspath`` is the emulated ``GetFullPathNameW``."""
    import ntpath
    s = os.fsdecode(os.fspath(path))
    a = _win_full_path_name(s, cwd()) if flavour is ntpath else os.path.abspath(s)
    if not a.startswith(root + flavour.sep):
        return None
    return flavour.relpath(a, root).replace("\\", "/")


def _r7_name_problem(name):
    """Round 7's component rule (the mutant): ``ntpath.isreserved``'s verdict, which reads ``a:b`` as a drive."""
    import ntpath
    if name in (".", ".."):
        return None
    if name == "" or "/" in name or "\\" in name:
        return "is empty or holds a path separator"
    if not ntpath.isreserved(name):
        return None
    return ("ends in a space or a dot" if name[-1:] in (" ", ".") else "holds the reserved character(s)"
            if set(name) & ntpath._reserved_chars else "is a reserved device name")


def _rel_as_parts(fn):
    """A ``supplied_rel``-shaped mutant (a ``/``-joined string or None) as the ``supplied_parts`` the audit calls."""
    def parts(path, root, flavour=os.path, cwd=os.getcwd):
        rel = fn(path, root, flavour, cwd)
        return None if rel is None else (rel.split("/"), False)
    return parts


def _r8_supplied_rel(path, root, flavour=os.path, cwd=os.getcwd):
    """Round 8's audit input (the mutant), as committed at ``f8b39b6a5``: a path that is not ``isabs`` is taken as
    relative to the cwd and concatenated to it, so a rooted (``\\x``, ``/x``), drive-relative (``C:x``) or device
    (``\\\\?\\C:``, read as a drive by ``splitroot``) path names a directory Windows does not mean."""
    try:
        s = os.fsdecode(os.fspath(path))
    except (TypeError, ValueError):
        return None
    seps = ("/", "\\") if flavour.sep == "\\" else ("/",)
    if not flavour.isabs(s):
        s = cwd().rstrip("".join(seps)) + flavour.sep + s
    nroot = flavour.normcase(flavour.normpath(root))
    whole = flavour.normcase(flavour.normpath(s))
    if not whole.startswith(nroot.rstrip(flavour.sep) + flavour.sep):
        return None
    drive, top, tail = flavour.splitroot(s)
    for sep in seps[1:]:
        tail = tail.replace(sep, seps[0])
    parts = tail.split(seps[0])
    prefix = drive + top
    for i in range(len(parts)):
        if flavour.normcase(flavour.normpath(prefix)) == nroot:
            return "/".join(c for c in parts[i:] if c != "")
        prefix = flavour.join(prefix, parts[i])
    return None


#: Review r8's table: native CPython 3.14.7 run from ``%TEMP%``, watching ``%TEMP%\evreview-virtual``; each row
#: must be (checked, problems) = (1, 1). Then the rows the cross product found of the same mechanism (a device
#: spelling of the drive), and a verbatim path's ``..`` and ``/`` (names a ``\\?\`` path does not resolve).
G21_REVIEW_CWD = "C:\\Users\\rev\\AppData\\Local\\Temp"
G21_REVIEW_ROOT = G21_REVIEW_CWD + "\\evreview-virtual"
G21_REVIEW_ROWS = ["\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\mid \\leaf",
                   "/Users/rev/AppData/Local/Temp/evreview-virtual/mid /leaf",
                   "C:evreview-virtual\\mid \\leaf",
                   "\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\PrN.txt",
                   "\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\x.",
                   "\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\a:b",
                   "\\\\?\\C:\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\x ",
                   "\\\\.\\C:\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\x ",
                   "//?/c:/users/rev/appdata/local/temp/evreview-virtual/x ",
                   "\\\\?\\C:\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\..\\y",
                   "\\\\?\\C:\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\a/b"]
#: The root's components on another volume (a drive, a share): not below the root, (0, 0).
G21_REVIEW_ELSEWHERE = ["D:\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\x ",
                        "\\\\srv\\share\\Users\\rev\\AppData\\Local\\Temp\\evreview-virtual\\x "]


def _g21_review():
    import ntpath
    out = []
    for p in G21_REVIEW_ROWS + G21_REVIEW_ELSEWHERE:
        a = fac.PathAudit(flavour=ntpath, cwd=lambda: G21_REVIEW_CWD)
        a.roots.append(a._root(G21_REVIEW_ROOT))
        a.note(p)
        out.append((a.seen, len(a.problems)))
    return out


#: Review r9's table (same host, cwd and root as r8's): the root's parent spelled ``Temp.``, which native Windows
#: resolves to ``Temp`` (a non-final segment loses one trailing period); absolute, rooted and drive-relative, then
#: the forward-slash and plain-relative variants. Each must be (checked, problems) = (1, 1): ``mid `` is named.
G21_R9_ROWS = ["C:\\Users\\rev\\AppData\\Local\\Temp.\\evreview-virtual\\mid \\leaf",
               "\\Users\\rev\\AppData\\Local\\Temp.\\evreview-virtual\\mid \\leaf",
               "C:..\\Temp.\\evreview-virtual\\mid \\leaf",
               "C:/Users/rev/AppData/Local/Temp./evreview-virtual/mid /leaf",
               "/Users/rev/AppData/Local/Temp./evreview-virtual/mid /leaf",
               "..\\Temp.\\evreview-virtual\\mid \\leaf"]


def _g21_review9():
    import ntpath
    out = []
    for p in G21_R9_ROWS:
        a = fac.PathAudit(flavour=ntpath, cwd=lambda: G21_REVIEW_CWD)
        a.roots.append(a._root(G21_REVIEW_ROOT))
        a.note(p)
        out.append((a.seen, len(a.problems)))
    return out


def _r9_win_volume(prefix, parts, verbatim):
    """MUTANT: round 9's resolver (``_win_volume`` without the non-final segment rule: ``Temp.`` kept as spelled)."""
    import ntpath
    if not verbatim:
        out = []
        for c in parts:
            if c == "..":
                if out:
                    out.pop()
            elif c not in ("", "."):
                out.append(c)
        parts = out
    elif parts and parts[-1] == "":
        parts = parts[:-1]
    if prefix in ("\\\\?", "\\\\."):
        if parts and len(parts[0]) == 2 and parts[0][1] == ":":
            prefix, parts = parts[0], parts[1:]
        elif len(parts) >= 3 and parts[0].upper() == "UNC":
            prefix, parts = "\\\\" + parts[1] + "\\" + parts[2], parts[3:]
    return ntpath.normcase(prefix), [ntpath.normcase(c) for c in parts]


def _win_segment_strip_all(c):
    """MUTANT: every trailing period AND space stripped from a non-final segment (native Windows keeps the spaces:
    review r9 observed ``mid `` retained; ``Temp..`` loses one period, not two)."""
    return c.rstrip(". ") or c


#: Ancestor aliases: spellings of the root's PARENT component ``c`` (``s``: the form's separator), as (alias, the
#: spelling, does native Windows resolve it to ``c`` (GetFullPathNameW: ``.`` / ``..`` resolved, then one trailing
#: period of a non-final segment removed, spaces kept, a periods-only segment a name), does round 9's resolver
#: (``.`` / ``..`` only) resolve it to ``c``, does the strip-every-period-and-space reading). A verbatim ``\\?\``
#: path is not normalised: there only the canonical spelling names ``c``.
G21_ALIASES = [
    ("as spelled", lambda c, s: c, True, True, True),
    ("Temp.", lambda c, s: c + ".", True, False, True),
    ("TEMP. (other case)", lambda c, s: c.upper() + ".", True, False, True),
    ("Temp  (a trailing space: kept, a sibling)", lambda c, s: c + " ", False, False, True),
    ("Temp.. (one period removed: a sibling)", lambda c, s: c + "..", False, False, True),
    ("Temp.  (period, space: kept, a sibling)", lambda c, s: c + ". ", False, False, True),
    ("Temp . (the period removed, the space kept: a sibling)", lambda c, s: c + " .", False, False, True),
    (".\\Temp", lambda c, s: "." + s + c, True, True, True),
    ("Temp\\.", lambda c, s: c + s + ".", True, True, True),
    ("Temp\\..\\x\\..\\Temp", lambda c, s: s.join([c, "..", "x", "..", c]), True, True, True),
    ("x\\..\\Temp.", lambda c, s: s.join(["x", "..", c + "."]), True, False, True),
    ("Temp.\\x.\\..", lambda c, s: s.join([c + ".", "x.", ".."]), True, False, True),
    ("Temp\\... (a periods-only segment is a name)", lambda c, s: s.join([c, "..."]), False, False, False),
]

#: The path forms for the alias cross: every ``_g21_path_forms`` form whose root spelling names the root's parent
#: component, plus the drive-relative and plain-relative forms that reach it through ``..`` (review r9's shapes).
_G21_PARENT = re.compile(r"^(.*[\\/])?([^\\/]+)([\\/]+)([^\\/]+[\\/]+)$")


def _g21_alias_forms():
    out = []
    extra = [("drive relative through the parent", G21_WIN_ROOT, G21_WIN_TEMP, "C:..\\Temp\\evw-simulated\\", "\\"),
             ("relative through the parent", G21_WIN_ROOT, G21_WIN_TEMP, "..\\Temp\\evw-simulated\\", "\\"),
             ("UNC relative through the parent", G21_UNC_ROOT, G21_UNC_TEMP, "..\\Temp\\evw-unc\\", "\\")]
    for form, root, cwd, head, sep in _g21_path_forms() + extra:
        m = _G21_PARENT.match(head)
        if m:
            out.append((form, root, cwd, m, head.startswith("\\\\?\\")))
    return out


def _g21_alias_cross(names, verdict, arm=2):
    """Note ``<form's root spelling, its parent component aliased> 001-control-x <name>`` (leaf) and ``... <name>
    <sep> leaf`` (middle) for every alias form x ancestor alias x name, through a PathAudit reasoning in ``ntpath``;
    the cell is expected below the root (``verdict(name, audit, rel)``) when the alias's column ``arm`` (2: native
    Windows) says the alias names the parent, and the form is not verbatim (or the alias is the canonical spelling);
    otherwise expected not checked at all (Windows creates it elsewhere). Returns (cells, below, {(form, alias):
    number of cells judged wrong})."""
    import ntpath
    cells, below, wrong = 0, 0, {}
    for form, root, cwd, m, verbatim in _g21_alias_forms():
        pre, parent, s, rest = m.group(1) or "", m.group(2), m.group(3)[0], m.group(4)
        sep = "/" if rest.endswith("/") else "\\"
        for al in G21_ALIASES:
            head = pre + al[1](parent, s) + s + rest
            same = al[arm] and (not verbatim or al[0] == "as spelled")
            for name in names:
                for parts in (["001-control-x", name], ["001-control-x", name, "leaf"]):
                    a = fac.PathAudit(log=True, flavour=ntpath, cwd=lambda c=cwd: c)
                    a.roots.append(a._root(root))
                    a.note(head + sep.join(parts))
                    cells += 1
                    below += same
                    ok = verdict(name, a, "/".join(parts)) if same else (a.seen == 0 and a.problems == [])
                    if not ok:
                        wrong[(form, al[0])] = wrong.get((form, al[0]), 0) + 1
    return cells, below, wrong


def _g21_alias_expected_wrong(names, arm):
    """The (form, alias) cells a resolver whose alias column is ``arm`` judges wrong against native Windows: every
    cell of each non-verbatim (form, alias) where the two columns differ."""
    return {(form, al[0]): 2 * len(names) for form, _, _, _, verbatim in _g21_alias_forms() for al in G21_ALIASES
            if not verbatim and al[2] != al[arm]}


#: Every Windows path type the audit resolves (``factory._win_parse``), as (form, watched root, cwd, the spelling of
#: the root's directory that a supplied path starts with, the separator it joins components with). A drive root
#: (the release host's temporary-directory shape) and a UNC root; the cwd is the root's parent, so the relative and
#: drive-relative forms name the root by its last component.
G21_WIN_TEMP = "C:\\Users\\u\\AppData\\Local\\Temp"
G21_UNC_TEMP = "\\\\srv\\share\\Temp"
G21_UNC_ROOT = G21_UNC_TEMP + "\\evw-unc"


def _g21_path_forms():
    R, T, U, UT = G21_WIN_ROOT, G21_WIN_TEMP, G21_UNC_ROOT, G21_UNC_TEMP
    tail = R[3:]
    fwd = lambda x: x.replace("\\", "/")
    return [("drive absolute", R, T, R + "\\", "\\"),
            ("drive absolute, slash", R, T, fwd(R) + "/", "/"),
            ("drive absolute, mixed separators", R, T, "C:/Users\\u/AppData\\Local/Temp\\evw-simulated/", "\\"),
            ("drive absolute, other case", R, T, "c:\\USERS\\u\\appdata\\local\\TEMP\\EVW-Simulated\\", "\\"),
            ("drive absolute, dotted and doubled root spelling", R, T,
             "C:\\Users\\.\\u\\AppData\\..\\AppData\\Local\\\\Temp\\evw-simulated\\\\", "\\"),
            ("rooted", R, T, "\\" + tail + "\\", "\\"),
            ("rooted, slash", R, T, "/" + fwd(tail) + "/", "/"),
            ("drive relative", R, T, "C:evw-simulated\\", "\\"),
            ("drive relative, lower-case drive, slash", R, T, "c:evw-simulated/", "/"),
            ("relative", R, T, "evw-simulated\\", "\\"),
            ("relative, dotted, slash", R, T, "./../Temp/evw-simulated/", "/"),
            ("drive relative to another drive (its root: no per-drive cwd)", "D:\\evw-d", T, "D:evw-d\\", "\\"),
            ("verbatim", R, T, "\\\\?\\" + R + "\\", "\\"),
            ("local device", R, T, "\\\\.\\" + R + "\\", "\\"),
            ("local device, slash", R, T, "//./" + fwd(R) + "/", "/"),
            ("local device, ? with slash", R, T, "//?/" + fwd(R) + "/", "/"),
            ("UNC absolute", U, UT, U + "\\", "\\"),
            ("UNC absolute, slash, other case", U, UT, "//SRV/Share/temp/EVW-UNC/", "/"),
            ("UNC rooted (cwd on the share)", U, UT, "\\Temp\\evw-unc\\", "\\"),
            ("UNC relative (cwd on the share)", U, UT, "evw-unc\\", "\\"),
            ("verbatim UNC", U, UT, "\\\\?\\UNC\\srv\\share\\Temp\\evw-unc\\", "\\"),
            ("local device UNC, slash", U, UT, "//./UNC/srv/share/Temp/evw-unc/", "/")]


def _g21_invalid_names():
    """The whole invalid-name catalogue, generated from CPython 3.14.7's own tables (``ntpath._reserved_names``,
    ``ntpath._reserved_chars``): every device name as is, lower-case, alternating case, with an extension, before
    `` .x`` and with a trailing space; every reserved character but the two separators inside a name; a trailing
    space or dot (round 7's planted names among them). Each must be rejected by CPython's own rule."""
    import ntpath
    out = []
    for n in sorted(ntpath._reserved_names):
        alt = "".join(c.lower() if i % 2 else c for i, c in enumerate(n))
        out += [n, n.lower(), alt, n + ".txt", alt + ".Txt", n + " .x", n + " "]
    out += [f"a{c}b" for c in sorted(ntpath._reserved_chars - {"/", "\\"})]
    out += ["x ", "x.", "x. .", "...", "planted-V17a an ", "planted-V8a \u2605 ", "planted.", "a:b", "C:"]
    assert all(ntpath._isreservedname(x) for x in out), [x for x in out if not ntpath._isreservedname(x)]
    return out


#: Ordinary names (Windows-valid; near misses of every rule): seen below the root, no problem, the supplied parts.
G21_ORDINARY_NAMES = ["leaf", "001-control-x", "a.b", "x y", "\u2605", "Case", "con-x", "NULL", "COM0", "COM10",
                      "LPT", "a..b", ".hidden", "x . y", "abc~1", "\u65e5\u672c", "x\u00a0", "CONIN", "a" * 100]


def _g21_cross(names, verdict):
    """Note ``<form's root spelling> 001-control-x <name>`` (leaf) and ``... <name> <sep> leaf`` (middle) for every
    path form and name under the form's root, through a PathAudit reasoning in ``ntpath``; ``verdict(name, audit,
    rel)`` judges each cell. Returns (cells, {form: number of cells judged wrong})."""
    import ntpath
    cells, wrong = 0, {}
    for form, root, cwd, head, sep in _g21_path_forms():
        for name in names:
            for parts in (["001-control-x", name], ["001-control-x", name, "leaf"]):
                a = fac.PathAudit(log=True, flavour=ntpath, cwd=lambda c=cwd: c)
                a.roots.append(a._root(root))
                a.note(head + sep.join(parts))
                cells += 1
                if not verdict(name, a, "/".join(parts)):
                    wrong[form] = wrong.get(form, 0) + 1
    return cells, wrong


def _g21_invalid_seen(name, a, rel):
    return a.seen == 1 and a.log == [(a.roots[0], rel)] and len(a.problems) == 1 and \
        f"component {name!r} " in a.problems[0][1]


def _g21_ordinary_seen(name, a, rel):
    return a.seen == 1 and a.log == [(a.roots[0], rel)] and a.problems == []


def _g21_entry_points(root):
    """Create one name through each creation entry point the fixtures use, under ``root``; returns the names."""
    import tarfile
    os.mkdir(root / "d_mkdir")
    os.makedirs(root / "d_makedirs" / "inner")
    fac.put(root / "f_put", b"x\n")
    fac.put(root / "f_tmp", b"x\n")
    os.replace(root / "f_tmp", root / "f_replaced")
    fac.put(root / "f_tmp2", b"x\n")
    os.rename(root / "f_tmp2", root / "f_renamed")
    shutil.copytree(root / "d_makedirs", root / "d_copytree")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"t\n"
        ti = tarfile.TarInfo("t_dir/t_file")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tf:
        tf.extractall(root / "d_tar", filter="data")
    fac.init_repo(root / "d_git", purpose="bare-remote", bare=True)
    return {"d_mkdir", "d_makedirs", "d_makedirs/inner", "f_put", "f_tmp", "f_replaced",
            "f_tmp2", "f_renamed", "d_copytree", "d_copytree/inner", "d_tar", "d_tar/t_dir", "d_tar/t_dir/t_file"}


@control("G21", "every fixture path the selftests create is one native Windows can hold (one naming authority + "
         "the creation audit)", "fixture")
def g21(R, s):
    import tempfile as _tf
    F = s.F
    PATH = fac.PATH_AUDIT
    PATH.sweep(F.tmp)                                   # names git made in the trees still on disk
    R.expect("G21 every path this process's selftests created (the v1 context's and every factory's: recorded at "
             "creation through CPython's audit events, swept for subprocess-made names) is valid on Windows: no "
             "reserved character, trailing space or dot, device name, case-folded sibling collision, or path over the "
             "budget", (PATH.seen > 0, len(PATH.problems), [t for _, t in PATH.problems][:8]), (True, 0, []))
    R.expect("G21 every temporary root made in this process is watched by the audit, or is a declared non-fixture "
             "root (UNWATCHED_TEMP_ROOTS); the factory's own root is among them",
             ([r for r in fac.PathAudit.temp_roots if r not in fac.PathAudit.watched_ever
               and not os.path.basename(r).startswith(tuple(fac.UNWATCHED_TEMP_ROOTS))],
              os.path.abspath(str(F.tmp)) in fac.PathAudit.temp_roots), ([], True))
    import ntpath
    labels = _g21_labels()
    R.expect("G21 the rule (windows_name_problem) rejects exactly what CPython's per-component rule "
             "(ntpath._isreservedname, over tables equal to ntpath's) rejects, plus the empty name, a separator inside "
             "a component and a component over 255 characters, on the generated catalogue; a colon is reserved on its "
             "own (a:b, C:), never read as a drive",
             ([x for x in labels if (fac.windows_name_problem(x) is not None) != (
                 x == "" or "/" in x or "\\" in x or len(x) > 255 or ntpath._isreservedname(x))],
              fac._WIN_RESERVED_CHARS == ntpath._reserved_chars, fac._WIN_RESERVED_NAMES == ntpath._reserved_names,
              [fac.windows_name_problem(x) for x in ("a:b", "C:")]),
             ([], True, True, ["holds the reserved character(s) ':'"] * 2))
    derived = [fac.fixture_label(x) for x in labels]
    R.expect("G21 the derivation (fixture_label) maps the generated edge catalogue (CPython's reserved characters and "
             "device names, round 6's slices, separators, dots, case, length, empty) to Windows-valid names of at most "
             "FIXTURE_LABEL_MAX characters, and keeps a valid short label unchanged",
             ([(x, d) for x, d in zip(labels, derived) if fac.windows_name_problem(d) or len(d) > fac.FIXTURE_LABEL_MAX
               + 1], [fac.fixture_label(x) for x in ("v30t-nested", "g5p2", "V8a ★")], len(labels) > 150),
             ([], ["v30t-nested", "g5p2", "V8a ★"], True))
    # the audit sees every creation entry point (anti-vacuity of the recorder)
    scratch = Path(_tf.mkdtemp(prefix="evw-"))
    try:
        probe = fac.PathAudit(log=True).watch(scratch)
        try:
            want = _g21_entry_points(scratch)
        finally:
            probe.unwatch()
        got = {rel for _, rel in probe.log if not rel.startswith("d_git/")}
        probe.sweep(scratch)
        swept = {rel for _, rel in probe.log if rel.startswith("d_git/")}
        R.expect("G21 the audit records a creation through each entry point (os.mkdir, os.makedirs, put (io.open), "
                 "os.replace, os.rename, shutil.copytree, tarfile extraction) and the sweep the names a git "
                 "subprocess made", (sorted(want - got), probe.problems, len(swept) > 5), ([], [], True))
        # paired negative controls: planted names, each rule, noted (not created) in the host's path flavour under
        # the real scratch root, and in the Windows flavour under a simulated Windows root (so a Linux run reasons
        # as native Windows does); the names are checked as supplied, before any normalisation
        import ntpath
        R.expect_red("G21 the audit names each planted Windows-invalid path, as supplied (trailing space, trailing "
                     "space after ★, trailing dot, reserved character, control character, device names, the review's "
                     "x / x. / AUX / PRN.txt / COM1 / LPT1.txt / a:b, a case-folded sibling collision, a path over the "
                     "budget, an invalid middle component), in this host's path flavour",
                     _g21_planted(os.path.abspath(str(scratch)), os.path, os.path.abspath(str(scratch))),
                     G21_PLANTED_KINDS)
        R.expect_red("G21 the same planted paths under Windows' path rules (ntpath, a simulated C:\\...\\Temp root, "
                     "backslash, slash and cwd-relative spellings): every one named, on every host",
                     _g21_planted(G21_WIN_ROOT, ntpath, G21_WIN_ROOT), G21_PLANTED_KINDS)
        def win_planted():
            return _g21_planted(G21_WIN_ROOT, ntpath, G21_WIN_ROOT)
        R.expect_red("G21 round 7's audit input (mutant: abspath before the check; native Windows' GetFullPathNameW "
                     "strips a trailing space or dot from the last component and maps a device name outside the root) "
                     "hides 11 of the 17 under Windows' rules",
                     _with(fac, "supplied_parts", _rel_as_parts(_r7_supplied_rel), win_planted),
                     ["reserved character", "reserved character", "reserved character", "case", "budget",
                      "ends in a space or a dot"])
        # every Windows path type (round 8's blocker: rooted, drive-relative and device paths were resolved as if
        # relative to the cwd, so their names were never checked)
        R.expect("G21 review r8's table under Windows' path rules (cwd %TEMP%, root %TEMP%\\evreview-virtual: rooted with "
                 "\\ and /, drive-relative C:evreview-virtual, rooted PrN.txt / x. / a:b), then the device spellings of "
                 "the drive and a verbatim path's .. and /: each (checked, problems) = (1, 1); the root's components "
                 "on another drive or share: (0, 0)",
                 _g21_review(), [(1, 1)] * len(G21_REVIEW_ROWS) + [(0, 0)] * len(G21_REVIEW_ELSEWHERE))
        r8 = _rel_as_parts(_r8_supplied_rel)
        R.expect_red("G21 round 8's audit input (mutant: a path that is not isabs concatenated to the cwd) checks none "
                     "of review r8's rows", _with(fac, "supplied_parts", r8, _g21_review),
                     [(0, 0)] * (len(G21_REVIEW_ROWS) + len(G21_REVIEW_ELSEWHERE)))
        # the root's ancestors in other spellings (round 9's blocker: Temp.\ is Temp\ on Windows, so these paths
        # reach the root and their names were never checked)
        R.expect("G21 review r9's table under Windows' path rules (the root's parent spelled Temp., which Windows "
                 "resolves to Temp: absolute, rooted and drive-relative C:..\\Temp.\\, with \\ and /, and plain "
                 "relative): each (checked, problems) = (1, 1)", _g21_review9(), [(1, 1)] * len(G21_R9_ROWS))
        R.expect_red("G21 round 9's resolver (mutant: a non-final segment's trailing period kept) checks none of review "
                     "r9's rows", _with(fac, "_win_volume", _r9_win_volume, _g21_review9), [(0, 0)] * len(G21_R9_ROWS))
        bad = _g21_invalid_names()
        nal = len(G21_ALIASES)
        nfo = len(_g21_alias_forms())
        R.expect("G21 every path form that spells the root's parent, with that ancestor aliased (Temp., TEMP., "
                 ".\\Temp, Temp\\., Temp\\..\\x\\..\\Temp, x\\..\\Temp., Temp.\\x.\\..; and the spellings Windows "
                 "resolves to a sibling: a trailing space, Temp.., period-space, space-period, Temp\\...) crossed with "
                 "the whole invalid-name catalogue, as the leaf and as a middle component: every cell Windows "
                 "resolves below the root is checked, as supplied, with exactly that component named; every other "
                 "cell (a sibling, any alias of a verbatim path) is not checked",
                 _g21_alias_cross(bad, _g21_invalid_seen)[::2], (nfo * nal * len(bad) * 2, {}))
        R.expect("G21 the same ancestor aliases with ordinary names: every cell Windows resolves below the root is "
                 "checked with the supplied components and no problem; every other cell is not checked",
                 _g21_alias_cross(G21_ORDINARY_NAMES, _g21_ordinary_seen)[::2],
                 (nfo * nal * len(G21_ORDINARY_NAMES) * 2, {}))
        R.expect_red("G21 round 9's resolver (mutant) misses exactly the cells whose ancestor carries a trailing "
                     "period Windows removes (Temp., TEMP., x\\..\\Temp., Temp.\\x.\\..) on every normalised form",
                     _with(fac, "_win_volume", _r9_win_volume, lambda: _g21_alias_cross(bad, _g21_invalid_seen)[2]),
                     _g21_alias_expected_wrong(bad, 3))
        R.expect_red("G21 the strip-every-trailing-period-and-space reading (mutant) checks the sibling directories "
                     "(Temp , Temp.., Temp. , Temp .) as if they were the root's",
                     _with(fac, "_win_segment", _win_segment_strip_all,
                           lambda: _g21_alias_cross(bad, _g21_invalid_seen)[2]), _g21_alias_expected_wrong(bad, 4))
        forms = [f for f, *_ in _g21_path_forms()]
        R.expect("G21 every Windows path type (drive absolute, rooted, drive-relative, relative, UNC, verbatim \\\\?\\ "
                 "and local device \\\\.\\, each with \\, / or mixed separators and other case) crossed with the whole "
                 "invalid-name catalogue (CPython's device names in every case, with and without an extension, its "
                 "reserved characters, control characters, a trailing space or dot), as the leaf and as a middle "
                 "component: every cell checked below the root, as supplied, with exactly that component named",
                 _g21_cross(bad, _g21_invalid_seen), (len(forms) * len(bad) * 2, {}))
        R.expect("G21 the same path types with ordinary names (near misses of every rule): every cell checked below "
                 "the root, the supplied components unchanged, no problem",
                 _g21_cross(G21_ORDINARY_NAMES, _g21_ordinary_seen), (len(forms) * len(G21_ORDINARY_NAMES) * 2, {}))
        r8_missed = ["rooted", "rooted, slash", "drive relative", "drive relative, lower-case drive, slash",
                     "drive relative to another drive (its root: no per-drive cwd)",
                     "verbatim", "local device", "local device, slash", "local device, ? with slash",
                     "UNC rooted (cwd on the share)", "verbatim UNC", "local device UNC, slash"]
        R.expect_red("G21 round 8's audit input (mutant) misses every invalid-name cell of the rooted, drive-relative "
                     "and device path types and none of the others",
                     _with(fac, "supplied_parts", r8, lambda: _g21_cross(bad, _g21_invalid_seen)),
                     (len(forms) * len(bad) * 2, {f: len(bad) * 2 for f in r8_missed}))
        R.expect_red("G21 round 7's rule (mutant: ntpath.isreserved's verdict, a: read as a drive) passes a:b",
                     _with(fac, "windows_name_problem", _r7_name_problem, win_planted),
                     G21_PLANTED_KINDS[:13] + G21_PLANTED_KINDS[14:])
        R.expect_red("G21 round 7's audit as committed (both mutants) sees only 5 of the 17 under Windows' rules, the "
                     "review's observation on the release host",
                     _with(fac, "windows_name_problem", _r7_name_problem,
                           lambda: _with(fac, "supplied_parts", _rel_as_parts(_r7_supplied_rel), win_planted)),
                     ["reserved character", "reserved character", "case", "budget", "ends in a space or a dot"])
        # round 6's derivation: the label slice used as the name
        def r6_names():
            out = []
            for lab in ("V8a ★ a clean result rendered as safe"[:6], "V17a an empty-body 401 envelope"[:8]):
                try:
                    fac.fixture_dir(scratch, 1, "mutated-copy", lab)
                    out.append(None)
                except fac.SetupError as e:
                    out.append(str(e))
            return out
        n0 = len(fac.FIXTURE_NAMES)
        R.expect("G21 twin: the authority names round 6's two slices validly", r6_names(), [None, None])
        names = [n for _, n in fac.FIXTURE_NAMES]
        R.expect("G21 every tree directory this process named went through the one authority (fixture_dir), is valid "
                 "and is recorded", ([n for n in names if fac.windows_name_problem(n)], fac.FIXTURE_NAMES[n0:]),
                 ([], [("V8a \u2605 ", "001-mutated-copy-V8a \u2605"), ("V17a an ", "001-mutated-copy-V17a an")]))
        R.expect_red("G21 round 6's derivation (mutant: the label slice used as it is) is refused at the site",
                     _with(fac, "fixture_label", lambda lab: str(lab), r6_names),
                     ["fixture directory name '001-mutated-copy-V8a ★ ' ends in a space or a dot (Windows cannot "
                      "hold it)",
                      "fixture directory name '001-mutated-copy-V17a an ' ends in a space or a dot (Windows cannot "
                      "hold it)"])
        # git discovery stops at the fixture root: a snapshot (no .git) directly under a factory root whose PARENT
        # is a work tree (a home-directory repository enclosing the temporary directory) is not a repository
        outer = scratch / "outer"
        outer.mkdir()
        fac.init_repo(outer, purpose="enclosing")
        froot = outer / "evf-root"
        snap = froot / "001-snapshot-x"
        snap.mkdir(parents=True)

        def top(env):
            r = core.git(snap, "rev-parse", "--show-toplevel", check=False, env=env)
            return r.returncode, Path(r.stdout.decode().strip()).name if r.returncode == 0 else ""
        R.expect("G21 the fixture git environment stops discovery at the factory root (GIT_CEILING_DIRECTORIES): a "
                 "snapshot under a root whose parent is a work tree is not a repository",
                 top(core.isolated_git_env(scratch / "_git", ceiling=froot.parent))[0], 128)
        R.expect_red("G21 round 6's fixture environment (mutant: no ceiling) takes the snapshot for part of the "
                     "enclosing repository", top(core.isolated_git_env(scratch / "_git")), (0, "outer"))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# ================================================================ BATCHES
# ================================================================ runner
def run(real_root, only=None, keep=False, runner_out=None):
    F = fac.Factory(real_root, keep=keep)
    R = fac.Runner(F)
    if runner_out is not None:
        runner_out.append(R)
    s = S(F)
    try:
        for cid, inv, setup, profile, fn in CONTROLS:
            if only and cid not in only:
                continue
            print(f"[{cid}] ({inv}; setup {setup})")
            R.current = cid                             # every arm recorded now belongs to this execution
            try:
                fn(R, s)
            except Exception as e:                      # a crash is a failed control, never a pass
                import traceback
                traceback.print_exc()
                R.results.append((cid, False, f"crashed: {e!r}"))
            finally:
                R.current = None
    finally:
        F.cleanup()
    if not only:
        # completeness from OUTSIDE the controls (T18, B4): the pinned execution manifest (every execution the
        # runner performs, with its exact arms) and the pinned registry (re-derived from the spec where it ships)
        # against what each execution recorded; an execution that returns without recording is missing here
        print("[completeness] (T18; the execution manifest and the registry vs the recorded arms)")
        try:
            reg = fac.load_registry(real_root)
            man = fac.load_manifest(real_root)
            errs = (fac.registry_errors(real_root, reg)
                    + fac.manifest_errors(man, reg, [c[0] for c in CONTROLS])
                    + fac.execution_completeness(R.recorded, man, R.unavailable_arms)
                    + fac.completeness(R.arms, reg))
        except (OSError, ValueError, KeyError, TypeError) as e:
            errs = [f"control registry or execution manifest unreadable: {e!r}"]
        R.results.append(("completeness", not errs, "GREEN" if not errs else "FAILED: " + "; ".join(errs[:12])))
        print(f"  completeness: {'GREEN' if not errs else 'FAILED'}")
        for m in errs:
            print(f"    {m}")
    for e, label, kind, cap in R.unavailable_arms:
        print(f"evidence-selftest-v2: UNAVAILABLE on this platform ({cap}): {e} {kind} arm {label!r}")
    for e, txt in R.notes:
        print(f"evidence-selftest-v2: note ({e}): {txt}")
    bad = [x for x in R.results if not x[1]]
    return R.results, bad


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    keep = "--keep" in argv
    only = argv[argv.index("--only") + 1:] if "--only" in argv else None
    if only:
        only = [x for x in only if not x.startswith("--")]
    runner = []
    results, bad = run(Path.cwd(), only, keep, runner_out=runner)
    for cid, ok, txt in bad:
        print(f"evidence-selftest-v2: FAILED {cid}: {txt}", file=sys.stderr)
    n_un = len(runner[0].unavailable_arms) if runner else 0
    print(f"evidence-selftest-v2: {'OK' if not bad else 'RED'} ({len(results) - len(bad) - n_un} of {len(results)} "
          f"controls and SPOTs as declared" + (f"; {n_un} arms unavailable on this platform, recorded, not run"
                                               if n_un else "") + ")")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
