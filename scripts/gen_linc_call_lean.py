#!/usr/bin/env python3
"""gen_linc_call_lean -- the CALL contract of an admitted callable (verification/LincCall.lean, statement L8), at data.

    python3.14 scripts/gen_linc_call_lean.py --write            regenerate verification/LincCallObserved.lean
    python3.14 scripts/gen_linc_call_lean.py --check            byte equality with the regeneration + the paired controls
    python3.14 scripts/gen_linc_call_lean.py --explain --results R.json [R2.json ...]
                                                                 the SAME decision over a real DIFFKIT sweep (the `call`
                                                                 and `ports` shards): the tally, and every rejected
                                                                 cell by class and entry (exit 1 if one is rejected)
    python3.14 scripts/gen_linc_call_lean.py --real OUT.lean --results R.json [...]
                                                                 write the real sweep as a Lean module (not committed):
                                                                 `lake env lean OUT.lean` is the judge itself
    python3.14 scripts/gen_linc_call_lean.py --gate [--results R.json ...]
                                                                 THE real-sweep gate. The cells it demands are the
                                                                 CANONICAL MANIFEST (tests/linc/call_manifest.json,
                                                                 committed, pinned here by count and sha256): a
                                                                 generator filter in the environment is refused, the
                                                                 generator's enumeration must equal the manifest key by
                                                                 key, the `call` + `ports` shards run on the shipped
                                                                 binary (unless --results), every manifest key must
                                                                 have an oracle-checked result, and the KERNEL decides
                                                                 L8 and the per-entry coverage of the manifest
                                                                 (`lake env lean`): exit 0 iff all of it holds
    python3.14 scripts/gen_linc_call_lean.py --write-manifest    regenerate the canonical manifest from an UNFILTERED
                                                                 enumeration of the generator and print the count and
                                                                 sha256 to pin below (a reviewed change, never part of
                                                                 a gate run)

INPUT of --write / --check: the FIXTURE verification/linc_fixture/calls.json (schema linc-calls/1) and ITS manifest
verification/linc_fixture/calls_manifest.json (the ids owed, committed apart from the cells), until the real
observations are committed. A cell is `{axis, owner, name, lane, id, cpython, head}` with
    cpython  {"out": "ret", "obs": s} | {"out": "raise", "type_error": bool, "obs": s}
    head     {"out": "ret", "obs": s} | {"out": "raise", "obs": s} | {"out": "refused", "key": "LINC:..."}
             | {"out": "hang"} | {"out": "other"}
and `table` lists the callable entries the table admits for `call` on the lane `js`.

THIS SCRIPT IS NOT A JUDGE of the Lean build. It classifies what each side DID (returned, raised, refused with a key,
hung), interns strings, and folds the cells of one entry with the same outcome shape into one part whose digests
stand for the cells' observations in id order. Whether a part is acceptable is `Linc.callOK`, decided by the kernel.
`--explain` is a Python mirror of `callOK` for a sweep too large to commit; the mirror and the kernel are compared on
the fixture and on the planted faults by `--check`.
"""
from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VER = REPO / "verification"
FIXTURE = VER / "linc_fixture" / "calls.json"
OUT = VER / "LincCallObserved.lean"
ARITY = "arity"
STAR = "*"
AXES = ("M", "A", "B", "T", "K", "D", "X")
# the path ids of the call cells of a callable entry (tests/linc/verdicts.py::CALL)
CALL = ("C0", "C1.", "C2.", "C3.", "CT.", "CA.", "PS.", "PB.", "PG.", "PP.type", "PA.", "PX.")


IDMOD = 1 << 128


def h128(s: str) -> int:
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest()[:32], 16)


def canon(o) -> str:
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def parse_key(k: str):
    """`LINC:<axis>:<owner>.<name>[#<domain>]` -> (axis, owner, name, domain), or None."""
    if not k.startswith("LINC:") or k.count(":") < 2:
        return None
    axis, rest = k[5:].split(":", 1)
    body, _, dom = rest.partition("#")
    if axis not in AXES or "." not in body:
        return None
    owner, name = body.rsplit(".", 1)
    return axis, owner, name, dom


# ---- from a DIFFKIT results file ----------------------------------------------------------------------------
def refused_message(o: dict):
    """The message, when the observed value is the pair `("<refused>", message)` of the sweep's call helpers."""
    if o.get("kind") != "value" or not isinstance(o.get("deep"), str):
        return None
    try:
        d = json.loads(o["deep"])
        e = d.get("e")
        if not isinstance(e, list) or len(e) != 2 or ast.literal_eval(e[0]["r"]) != "<refused>":
            return None
        return ast.literal_eval(e[1]["r"])
    except (ValueError, SyntaxError, AttributeError, TypeError, KeyError):
        return None


def cpy_of(w: dict) -> dict:
    r = str(w.get("repr", ""))
    if r.startswith("('<raise>'"):
        return {"out": "raise", "type_error": r.startswith("('<raise>', 'TypeError'"), "obs": canon(w)}
    return {"out": "ret", "obs": canon(w)}


def head_of(h: dict) -> dict:
    if h.get("kind") in ("value", "raise") and h.get("proc") == "ok":
        msg = refused_message(h)
        if msg is not None:
            return {"out": "refused", "key": msg.split(": ")[0]}
        r = str(h.get("repr", ""))
        return {"out": "raise" if r.startswith("('<raise>'") else "ret", "obs": canon(h)}
    detail = str(h.get("detail", ""))
    if "TIMEOUT" in detail:
        return {"out": "hang"}
    line = detail.split(": ", 1)[1] if ": " in detail else ""
    if detail.startswith("pyths ") and line.startswith("error: LINC:"):
        return {"out": "refused", "key": line[len("error: "):].split(": ")[0]}
    return {"out": "other"}


def entry_of(cid: str):
    """`(axis, owner, name, path id)` of a call cell id, or None."""
    parts = cid.split(":")
    if len(parts) < 4 or parts[0] not in ("A", "B", "T"):
        return None
    pid = ":".join(parts[3:])
    if not pid.startswith(CALL):
        return None
    owner = "type:" + parts[1][5:] if parts[0] == "T" and parts[1].startswith("type_") else parts[1]
    return parts[0], owner, parts[2], pid


def owed_of(keys) -> dict:
    """The manifest as the Lean statement reads it: (axis, owner, name) -> [cells owed, sum of their ids' fingerprints
    mod 2^128]. `keys`: the (case id, lane) pairs of the manifest."""
    owed = collections.defaultdict(lambda: [0, 0])
    for cid, lane in keys:
        e = entry_of(cid)
        if e is None:
            raise SystemExit(f"[linc-call] the manifest holds a key that is not a call cell: {cid}")
        o = owed[e[:3]]
        o[0] += 1
        o[1] = (o[1] + h128(f"{cid} [{lane}]")) % IDMOD
    return dict(owed)


def from_results(paths, manifest=None) -> dict:
    """The neutral cells of a results file. With `manifest` (the gate): only the manifest's keys are cells, and the
    Lean table and the coverage owed come FROM THE MANIFEST, never from what was observed -- a missing observation
    stays owed. Without it (a paired control's partial sweep, `--explain`): the cells observed, and no coverage claim."""
    sys.path.insert(0, str(REPO / "tests" / "differential"))
    from diffkit import core  # noqa: E402
    cells = []
    for path in paths:
        for (cid, lane), r in core.load_results(path).items():
            if cid.endswith(core.STDOUT_SUFFIX):
                continue
            e = entry_of(cid)
            if e is None or not core.oracle_ok(r["cpython"]):
                continue
            if manifest is not None and (cid, lane) not in manifest:
                continue
            cells.append({"axis": e[0], "owner": e[1], "name": e[2], "lane": "js", "id": f"{cid} [{lane}]",
                          "cpython": cpy_of(r["cpython"]), "head": head_of(r["got"])})
    doc = {"schema": "linc-calls/1", "run": {"id": "real sweep"}, "cells": cells}
    if manifest is None:
        table = sorted({(c["axis"], c["owner"], c["name"]) for c in cells})
    else:
        owed = owed_of(manifest)
        table = sorted(owed)
        doc["owed"] = [{"axis": a, "owner": o, "name": n, "cells": v[0], "ids": v[1]} for (a, o, n), v in sorted(owed.items())]
    doc["table"] = [{"axis": a, "owner": o, "name": n} for a, o, n in table]
    return doc


# ---- THE real-sweep gate -------------------------------------------------------------------------------------
GEN = REPO / "tests" / "differential" / "generators" / "linc.py"
SHARDS = ("call", "ports")
# THE canonical manifest: every call cell KEY (case id, lane) the real sweep owes, committed apart from any run. The
# gate takes its coverage from this file, never from the environment it runs in or from the observations it judges.
# It is pinned here by count and digest, so a manifest edit is a two-file, reviewed change (`--write-manifest` prints
# both values). The count may grow, never shrink.
MANIFEST = REPO / "tests" / "linc" / "call_manifest.json"
CALL_MANIFEST_CELLS = 197887
CALL_MANIFEST_SHA256 = "a85869fb9fb3747121342ad6efea38f5e4ca8c4f017e4af5272f68788a1d0491"
# the generator's shard selector: the one variable a gate run sets itself
SHARD_VAR = "LINC_CELLS"


def generator_env_vars() -> list:
    """Every environment variable the generator reads (`os.environ.get(...)`, `os.environ[...]`, `os.getenv(...)`),
    read from its source: each one other than the shard selector NARROWS the sweep."""
    names = set()
    for n in ast.walk(ast.parse(GEN.read_text(encoding="utf-8"))):
        arg = None
        if isinstance(n, ast.Call) and n.args and isinstance(n.func, ast.Attribute):
            f = n.func
            env_get = f.attr == "get" and isinstance(f.value, ast.Attribute) and f.value.attr == "environ"
            getenv = f.attr == "getenv" and isinstance(f.value, ast.Name) and f.value.id == "os"
            arg = n.args[0] if env_get or getenv else None
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute) and n.value.attr == "environ":
            arg = n.slice
        if arg is not None:
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                raise SystemExit("[linc-call] the generator reads an environment variable by a computed name: "
                                 "the gate cannot tell whether the sweep is filtered")
            names.add(arg.value)
    return sorted(names)


def active_filters(env=None) -> dict:
    """The generator filters set in `env` (default: this process's environment)."""
    import os
    env = os.environ if env is None else env
    return {v: env[v] for v in generator_env_vars() if v != SHARD_VAR and env.get(v)}


def manifest_text(keys) -> str:
    """The canonical text of a manifest: per entry and lane, the path ids owed; entries that owe the same path ids
    share one group (the text stays small and a diff shows the entries and the path ids that changed)."""
    by = collections.defaultdict(list)
    for cid, lane in sorted(keys):
        e = cid.split(":")
        by[(":".join(e[:3]), lane)].append(":".join(e[3:]))
    groups, entries = {}, {}
    for (ent, lane), pids in sorted(by.items()):
        gid = "g" + hashlib.sha256("\n".join(pids).encode("utf-8")).hexdigest()[:12]
        groups[gid] = pids
        entries[f"{ent} [{lane}]"] = gid
    doc = {"schema": "linc-call-manifest/1", "cells": len(keys), "entries": entries,
           "groups": {g: groups[g] for g in sorted(groups)}}
    return json.dumps(doc, indent=0, ensure_ascii=False, sort_keys=True) + "\n"


def manifest_keys(text: str) -> set:
    doc = json.loads(text)
    out = set()
    for ent_lane, gid in doc["entries"].items():
        ent, lane = ent_lane.rsplit(" [", 1)
        for pid in doc["groups"][gid]:
            out.add((f"{ent}:{pid}", lane[:-1]))
    return out


def load_manifest(path: Path = MANIFEST, cells: int | None = None, sha: str | None = None):
    """(keys, problems): the committed manifest, checked against its pins."""
    cells = CALL_MANIFEST_CELLS if cells is None else cells
    sha = CALL_MANIFEST_SHA256 if sha is None else sha
    if not path.exists():
        return set(), [f"no canonical manifest at {path.relative_to(REPO).as_posix()} (run --write-manifest)"]
    data = path.read_bytes()
    keys = manifest_keys(data.decode("utf-8"))
    bad = []
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        bad.append(f"the canonical manifest's sha256 is {got}, the pin is {sha or '(none)'} (an unreviewed manifest edit)")
    if len(keys) != cells or json.loads(data)["cells"] != len(keys):
        bad.append(f"the canonical manifest holds {len(keys)} keys, the pin is {cells}")
    return keys, bad


def manifest_vs_generator(man: set, exp: set) -> list:
    """Key by key: the generator must enumerate exactly the manifest (a narrowed generator, or a grown one whose
    manifest was not regenerated, is RED)."""
    bad = []
    lost, new = sorted(man - exp), sorted(exp - man)
    if lost:
        by = collections.Counter(":".join(c.split(":")[:3]) for c, _ in lost)
        bad.append(f"the generator no longer enumerates {len(lost)} manifest keys ({len(by)} entries, e.g. "
                   + ", ".join(f"{e}={n}" for e, n in by.most_common(3)) + f"; first {lost[0]}): a narrowed sweep")
    if new:
        bad.append(f"the generator enumerates {len(new)} keys the manifest lacks (first {new[0]}): regenerate the "
                   "manifest in a reviewed change (--write-manifest)")
    return bad


def is_call_cell(cid: str) -> bool:
    parts = cid.split(":")
    return (len(parts) >= 4 and parts[0] in ("A", "B", "T") and ":".join(parts[3:]).startswith(CALL)
            and not cid.endswith("#stdout"))


def expected_cells(shards=SHARDS, env_extra=None) -> set:
    """The (id, lane) of every call cell the generator yields for these shards, enumerated BEFORE any run, with every
    generator filter of the environment REMOVED (`env_extra`: a paired control's own narrowing)."""
    import os
    sys.path.insert(0, str(REPO / "tests" / "differential"))
    import diffkit  # noqa: E402,F401  (the generator's `diffkit.case` builds the `core` module's Case: use THAT core)
    core = sys.modules["core"]
    out = set()
    old = dict(os.environ)
    try:
        for v in generator_env_vars():
            os.environ.pop(v, None)
        for sh in shards:
            os.environ.update(dict(env_extra or {}, LINC_CELLS=sh))
            _n, cases = core.load_generator(GEN)
            out |= {(c.id, lane) for c in cases if is_call_cell(c.id) and not c.id.endswith(core.STDOUT_SUFFIX)
                    for lane in c.lanes}
    finally:
        os.environ.clear()
        os.environ.update(old)
    return out


def run_shards(outdir: Path, shards=SHARDS, env_extra=None) -> list:
    import os
    import subprocess
    paths = []
    for sh in shards:
        out = outdir / f"{sh}.json"
        env = dict(os.environ, **(env_extra or {}), LINC_CELLS=sh)
        env.setdefault("DIFFKIT_PROGRAM_TIMEOUT", "40")
        subprocess.run([sys.executable, str(REPO / "tests" / "differential" / "diffkit"), "run", "--gen", str(GEN),
                        "--out", str(out)], env=env, cwd=REPO, capture_output=True, text=True)
        paths.append(out)
    return paths


def kernel_judge(doc: dict, workdir: Path, name: str = "LincCallReal") -> tuple[bool, str]:
    """`lake env lean` on the real cells as a module (every block's `blockCallOK` by `decide +kernel`, L8 itself, the
    kernel-checked tally with 0 rejected): True iff the kernel accepts it."""
    import subprocess
    f = fold(doc)
    if any(k.startswith("rejected") for k in tally(f)):
        # the tally theorem states 0 rejected: render it anyway, the kernel must refuse it
        pass
    mod = workdir / f"{name}.lean"
    mod.write_text(render(f, "a real DIFFKIT sweep (tests/linc/controls.py, scripts/gen_linc_call_lean.py --gate)",
                          glue=True, zero_rejected=True), encoding="utf-8", newline="\n")
    r = subprocess.run(["lake", "env", "lean", str(mod)], cwd=VER, capture_output=True, text=True)
    ok = r.returncode == 0 and "error" not in (r.stdout + r.stderr)
    return ok, (r.stdout + r.stderr).strip()[-2000:]


def gate(results, show: int, keep: dict | None = None) -> int:
    import tempfile
    sys.path.insert(0, str(REPO / "tests" / "differential"))
    from diffkit import core  # noqa: E402
    flt = active_filters()
    if flt:
        # a production sweep is the whole manifest: nothing is enumerated, run or judged under a filter
        print(f"[linc-call-gate] RED a generator filter is set ({', '.join(f'{k}={v!r}' for k, v in sorted(flt.items()))}): "
              "the real-sweep gate refuses a narrowed sweep")
        print("[linc-call-gate] RED")
        return 1
    man, bad = load_manifest()
    exp = expected_cells()
    print(f"[linc-call-gate] canonical manifest: {len(man)} call cell keys in "
          f"{len({(':'.join(c.split(':')[:3]), l) for c, l in man})} entries (committed; pinned by count and sha256); "
          f"the generator enumerates {len(exp)} over {len(SHARDS)} shards")
    bad += manifest_vs_generator(man, exp)
    if bad:
        for b in bad:
            print(f"[linc-call-gate] RED {b}")
        print("[linc-call-gate] RED")
        return 1
    with tempfile.TemporaryDirectory(prefix="linc-call-gate-") as td:
        td = Path(td)
        paths = results or run_shards(td)
        got = {}
        for pth in paths:
            got.update(core.load_results(pth))
        missing = sorted(k for k in man if k not in got)
        noracle = sorted(k for k in man if k in got and not core.oracle_ok(got[k]["cpython"]))
        extra = sorted(k for k in got if is_call_cell(k[0]) and k not in man)
        if missing:
            bad.append(f"{len(missing)} manifest keys have no result, e.g. {missing[:3]}")
        if noracle:
            bad.append(f"{len(noracle)} manifest keys have no oracle observation, e.g. {noracle[:3]}")
        if extra:
            bad.append(f"{len(extra)} call cells of the results are not in the manifest, e.g. {extra[:3]}")
        doc = from_results(paths, man)
        if keep is not None:
            keep["doc"] = doc
        n = len(doc["cells"])
        print(f"[linc-call-gate] judged: {n} call cells (manifest {len(man)})")
        f = fold(doc)
        gaps = manifest_gaps(f)
        if gaps:
            bad.append(f"{len(gaps)} manifest entries are not covered key by key, e.g. {gaps[:3]}")
        rc = explain(f, show)
        if rc:
            bad.append("the mirror of Linc.callOK rejects cells (above)")
        ok, out = kernel_judge(doc, td)
        print(f"[linc-call-gate] kernel (lake env lean, L8 + tally with 0 rejected + the manifest's coverage on {n} cells): "
              + ("ACCEPTED" if ok else "REJECTED"))
        if not ok:
            bad.append("the Lean kernel rejects the real call cells:\n" + out)
    for b in bad:
        print(f"[linc-call-gate] RED {b}")
    print("[linc-call-gate] " + ("RED" if bad else "GREEN: L8 holds on the real sweep (0 rejected) and every manifest key "
                                 "was observed, decided by the kernel"))
    return 1 if bad else 0


# ---- the mirror of Linc.callOK / Linc.classOf ----------------------------------------------------------------
def own_key(cell: dict, k) -> bool:
    return (k is not None and k[0] == cell["axis"] and k[1] == cell["owner"]
            and (k[2] == cell["name"] or (k[2] == STAR and k[3] != "")))


def class_of(cell: dict, same: bool) -> str:
    """`same`: the two digests are equal (only read where both sides returned)."""
    c, h = cell["cpython"], cell["head"]
    if h["out"] == "ret":
        return "equal" if c["out"] == "ret" and same else ("rejected:wrong-value" if c["out"] == "ret"
                                                             else "rejected:silent-accept")
    if h["out"] == "raise":
        return "valLoud" if c["out"] == "ret" else "errDiffers"
    if h["out"] == "refused":
        k = parse_key(h["key"])
        if not own_key(cell, k):
            return "rejected:foreign-key"
        if k[3] == ARITY:
            if c["out"] == "ret":
                return "rejected:arity-on-return"
            return "refusedArity" if c["type_error"] else "rejected:arity-not-typeerror"
        return "refused"
    return "rejected:" + h["out"]


# ---- folding -------------------------------------------------------------------------------------------------
def fold(doc: dict) -> dict:
    """Blocks -> cells -> parts. A part is the cells of one (axis, owner, name, lane) with the same outcome SHAPE:
    (cpython out, type_error, head out, head key); its digests are over the cells' observations in id order."""
    owed = doc.get("owed")
    owners = sorted({c["owner"] for c in doc["cells"]} | {e["owner"] for e in doc["table"]}
                    | {e["owner"] for e in owed or ()})
    strings = ({c["name"] for c in doc["cells"]} | {e["name"] for e in doc["table"]} | {e["name"] for e in owed or ()}
               | {ARITY, STAR})
    keys = {}
    for c in doc["cells"]:
        if c["head"]["out"] == "refused":
            k = parse_key(c["head"]["key"])
            keys[c["head"]["key"]] = k
            if k is not None:
                owners_k = k[1]
                if owners_k not in owners:
                    owners.append(owners_k)
                strings |= {k[2], k[3]} - {""}
    owners = sorted(set(owners))
    strings = sorted(strings)
    oid = {o: i + 1 for i, o in enumerate(owners)}
    sid = {s: i + 1 for i, s in enumerate(strings)}
    sid[""] = 0
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for c in doc["cells"]:
        h, w = c["head"], c["cpython"]
        shape = (w["out"], bool(w.get("type_error")), h["out"], h.get("key", ""))
        groups[(c["axis"], c["owner"], c["name"], c["lane"])][shape].append(c)
    blocks = collections.defaultdict(list)
    for (axis, owner, name, lane), shapes in sorted(groups.items()):
        parts = []
        for shape, cs in sorted(shapes.items()):
            cs.sort(key=lambda c: c["id"])
            dc = h128(canon([c["cpython"].get("obs", "") for c in cs]))
            dh = h128(canon([c["head"].get("obs", "") for c in cs]))
            # (the id fingerprint of a part is a SUM mod 2^128: the parts of an entry add up to the manifest's sum)
            parts.append({"cells": len(cs), "ids": sum(h128(c["id"]) for c in cs) % IDMOD, "shape": shape, "dc": dc,
                          "dh": dh, "sample": cs[0]["id"],
                          "class": class_of(cs[0], dc == dh)})
        blocks[(axis, owner)].append({"lane": lane, "name": name, "parts": parts})
    return {"owners": owners, "strings": strings, "oid": oid, "sid": sid, "keys": keys, "blocks": blocks,
            "table": doc["table"], "run": doc.get("run", {}), "owed": owed}


def manifest_gaps(f: dict) -> list:
    """The mirror of `Linc.ManifestCovered` / `Linc.ManifestOnly`: the entries whose observed cells (count, id sum)
    are not what the manifest owes, and the observed entries the manifest does not list."""
    if f.get("owed") is None:
        return ["no manifest: coverage is not claimed"]
    got = collections.defaultdict(lambda: [0, 0])
    for (axis, owner), cells in f["blocks"].items():
        for c in cells:
            g = got[(axis, owner, c["name"])]
            for p in c["parts"]:
                g[0] += p["cells"]
                g[1] = (g[1] + p["ids"]) % IDMOD
    gaps = []
    owed = {(e["axis"], e["owner"], e["name"]): [e["cells"], e["ids"]] for e in f["owed"]}
    for k, v in sorted(owed.items()):
        if got.get(k, [0, 0]) != v:
            gaps.append(f"{k[0]}:{k[1]}.{k[2]} owes {v[0]} cells, observed {got.get(k, [0, 0])[0]}"
                        + ("" if got.get(k, [0, 0])[0] != v[0] else " (other ids)"))
    gaps += [f"{k[0]}:{k[1]}.{k[2]} observed, not in the manifest" for k in sorted(got) if k not in owed]
    return gaps


def tally(f: dict) -> collections.Counter:
    t = collections.Counter()
    for cells in f["blocks"].values():
        for c in cells:
            for p in c["parts"]:
                t[p["class"]] += p["cells"]
    return t


# ---- rendering -----------------------------------------------------------------------------------------------
def key_lit(f: dict, key: str) -> str:
    k = f["keys"][key]
    if k is None:   # not a key of the table's grammar: a key no entry owns (axis X, owner 0, name 0)
        return "⟨.X, 0, 0, 0⟩"
    return f"⟨.{k[0]}, {f['oid'][k[1]]}, {f['sid'][k[2]]}, {f['sid'][k[3]]}⟩"


def part_lit(f: dict, p: dict) -> str:
    w, te, h, key = p["shape"]
    cpy = f".ret {p['dc']}" if w == "ret" else f".raise {'true' if te else 'false'} {p['dc']}"
    head = {"ret": f".ret {p['dh']}", "raise": f".raise {p['dh']}", "hang": ".hang", "other": ".other"}.get(h) \
        or f".refused {key_lit(f, key)}"
    return f"⟨{p['cells']}, {p['ids']}, {cpy}, {head}⟩"


def wrap(items, per=6) -> str:
    rows = [", ".join(json.dumps(x, ensure_ascii=False) for x in items[i:i + per]) for i in range(0, len(items), per)]
    return ",\n  ".join(rows)


def render(f: dict, source: str, chunk: int = 24, glue: bool = True, zero_rejected: bool = False) -> str:
    t = tally(f)
    L = ["/- @generated by scripts/gen_linc_call_lean.py -- do not edit, regenerate:",
         "     python3.14 scripts/gen_linc_call_lean.py --write",
         f"   INPUTS: {source}",
         "   The CALL contract (verification/LincCall.lean, L8) at data: the call cells of the callables the table",
         "   admits, folded into parts; `calls_ok_<i>`: block `i` satisfies `Linc.callOK` on every part;",
         "   `call_contract`: L8; `call_tally`: how many cells are equal, refused, refused for their arity, loud where",
         "   CPython returns, raising where CPython raises (the reported, accepted classes), and rejected (0);",
         "   `calls_admitted` / `calls_cover`: the cells are the cells of the table's callables, and every one has cells;",
         "   `calls_manifest` / `calls_manifest_only`: entry by entry, the cells observed are the cells the canonical",
         "   manifest owes (their number and the sum of their ids' fingerprints), and nothing else was observed. -/",
         "import LincCall", "", "namespace Linc", "",
         "/-- The inverse of the owner interning (id `i + 1` names `callOwnerNames[i]`). -/",
         "def callOwnerNames : List String := [\n  " + wrap(f["owners"]) + "]", "",
         "/-- The inverse of the string interning (names and refused domains; 0 = no domain). -/",
         "def callStringNames : List String := [\n  " + wrap(f["strings"]) + "]", "",
         "/-- The arity domain and the owner-wide name `*`, as interned. -/",
         f"def callCodes : CallCodes := ⟨{f['sid'][ARITY]}, {f['sid'][STAR]}⟩", ""]
    names = []
    for (axis, owner), cells in sorted(f["blocks"].items()):
        for i in range(0, len(cells), chunk):
            n = f"cb_{len(names)}"
            names.append(n)
            body = ",\n    ".join(
                f"⟨.{c['lane']}, {f['sid'][c['name']]}, [" + ", ".join(part_lit(f, p) for p in c["parts"]) + "]⟩"
                for c in cells[i:i + chunk])
            L += [f"/-- `{axis}:{owner}`, cells {i}..{min(i + chunk, len(cells)) - 1}. -/",
                  f"def {n} : CallBlock := ⟨.{axis}, {f['oid'][owner]}, [\n    {body}]⟩",
                  "set_option maxHeartbeats 10000 in",
                  f"theorem calls_ok_{len(names) - 1} : blockCallOK callCodes {n} = true := by decide +kernel", ""]
    L += ["/-- The observed call cells. -/",
          "def observedCalls : List CallBlock := [" + ", ".join(names) + "]", ""]
    if glue:
        tab = collections.defaultdict(list)
        for e in f["table"]:
            tab[(e["axis"], e["owner"])].append(e["name"])
        rows = ",\n  ".join(
            f"⟨.{a}, {f['oid'][o]}, [" + ", ".join(f"⟨{f['sid'][n]}, 0, true, [.call], [], []⟩" for n in sorted(ns)) + "]⟩"
            for (a, o), ns in sorted(tab.items()))
        mem = " | ".join(["rfl"] * len(names))
        proof = ("  intro b hb\n  simp only [observedCalls, List.mem_cons, List.mem_nil_iff, or_false] at hb\n"
                 f"  rcases hb with {mem}\n"
                 + "".join(f"  · exact calls_ok_{i}\n" for i in range(len(names))))
        L += ["/-- The callables the table admits for `call` on `js`. -/",
              f"def callTable : Table := [\n  {rows}]", "",
              "theorem calls_blocks : ∀ b ∈ observedCalls, blockCallOK callCodes b = true := by", proof.rstrip("\n"), "",
              "/-- **L8** at the observed call cells. -/",
              "theorem call_contract : CallContract callCodes observedCalls := callContract_of_blocks calls_blocks", "",
              "set_option maxHeartbeats 10000 in",
              "/-- THE report (equal, refused, refusedArity, valLoud, errDiffers, rejected). -/",
              f"theorem call_tally : tally callCodes observedCalls = ⟨{t['equal']}, {t['refused']}, {t['refusedArity']}, "
              f"{t['valLoud']}, {t['errDiffers']}, 0⟩ := by decide +kernel", "",
              "set_option maxHeartbeats 10000 in",
              "theorem calls_admitted : CallsAdmitted callTable observedCalls := by decide +kernel", "",
              "set_option maxHeartbeats 10000 in",
              "theorem calls_cover : CallsCover callTable observedCalls := by decide +kernel", ""]
        if f.get("owed") is not None:
            orows = ",\n  ".join(
                f"⟨.{e['axis']}, {f['oid'][e['owner']]}, .js, {f['sid'][e['name']]}, {e['cells']}, {e['ids']}⟩"
                for e in f["owed"])
            L += ["/-- The canonical manifest: per callable, the call cells owed (how many, and the sum of their ids'",
                  "    fingerprints mod 2^128). Generated from the manifest file, never from the observations. -/",
                  f"def callManifest : List Owed := [\n  {orows}]", "",
                  "set_option maxHeartbeats 10000 in",
                  "/-- Every cell the manifest owes was observed. -/",
                  "theorem calls_manifest : ManifestCovered callManifest observedCalls := by decide +kernel", "",
                  "set_option maxHeartbeats 10000 in",
                  "/-- Nothing was observed that the manifest does not list. -/",
                  "theorem calls_manifest_only : ManifestOnly callManifest observedCalls := by decide +kernel", ""]
    L += ["end Linc", ""]
    return "\n".join(L)


# ---- commands ------------------------------------------------------------------------------------------------
def explain(f: dict, show: int) -> int:
    t = tally(f)
    n = sum(t.values())
    print(f"[linc-call] {n} cells, {sum(len(c['parts']) for cs in f['blocks'].values() for c in cs)} parts, "
          f"{sum(len(cs) for cs in f['blocks'].values())} entries")
    for k in ("equal", "refused", "refusedArity", "valLoud", "errDiffers"):
        print(f"[linc-call]   {k}: {t[k]}")
    rej = collections.defaultdict(lambda: collections.Counter())
    samples = {}
    for (axis, owner), cells in sorted(f["blocks"].items()):
        for c in cells:
            for p in c["parts"]:
                if p["class"].startswith("rejected"):
                    rej[p["class"]][f"{axis}:{owner}.{c['name']}"] += p["cells"]
                    samples.setdefault(p["class"], p["sample"])
    total = sum(sum(v.values()) for v in rej.values())
    print(f"[linc-call]   REJECTED by L8: {total} cells in {len({e for v in rej.values() for e in v})} entries")
    for cls, by in sorted(rej.items()):
        print(f"[linc-call]     {cls}: {sum(by.values())} cells, {len(by)} entries (e.g. {samples[cls]}): "
              + " ".join(f"{e}={k}" for e, k in sorted(by.items(), key=lambda x: -x[1])[:show]))
    print("[linc-call] L8 on these cells: " + ("REJECTED" if total else "holds"))
    return 1 if total else 0


def plant(doc: dict, fault: str) -> dict:
    d = json.loads(json.dumps(doc))
    c = next(c for c in d["cells"] if c["cpython"]["out"] == "ret" and c["head"]["out"] == "ret")
    r = next(c for c in d["cells"] if c["cpython"]["out"] == "raise" and c["cpython"]["type_error"]
             and c["head"]["out"] == "raise")
    if fault == "wrong_value":
        c["head"]["obs"] += " (another value)"
    elif fault == "silent_accept":
        r["head"] = {"out": "ret", "obs": "1"}
    elif fault == "hang":
        c["head"] = {"out": "hang"}
    elif fault == "arity_on_return":
        c["head"] = {"out": "refused", "key": f"LINC:{c['axis']}:{c['owner']}.{c['name']}#{ARITY}"}
    elif fault == "foreign_key":
        c["head"] = {"out": "refused", "key": f"LINC:{c['axis']}:{c['owner']}.not_this_name"}
    elif fault == "cell_deleted":
        d["cells"].remove(c)
    elif fault == "entry_deleted":
        d["cells"] = [x for x in d["cells"] if (x["axis"], x["owner"], x["name"]) != (c["axis"], c["owner"], c["name"])]
    elif fault == "cell_replaced":
        c["id"] += " (another cell)"
    else:
        raise SystemExit(f"unknown fault {fault}")
    return d


# the coverage faults: the cells stay acceptable to L8, the MANIFEST is what they break
COVERAGE_FAULTS = ("cell_deleted", "entry_deleted", "cell_replaced")
FIXTURE_MANIFEST = VER / "linc_fixture" / "calls_manifest.json"


def fixture_doc() -> dict:
    """The fixture's cells with ITS manifest (a committed list of the ids owed, apart from the cells)."""
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ids = json.loads(FIXTURE_MANIFEST.read_text(encoding="utf-8"))["cells"]
    owed = collections.defaultdict(lambda: [0, 0])
    for cid in ids:
        e = entry_of(cid)
        owed[e[:3]][0] += 1
        owed[e[:3]][1] = (owed[e[:3]][1] + h128(cid)) % IDMOD
    doc["owed"] = [{"axis": a, "owner": o, "name": n, "cells": v[0], "ids": v[1]} for (a, o, n), v in sorted(owed.items())]
    return doc


FAULTS = {"wrong_value": "rejected:wrong-value", "silent_accept": "rejected:silent-accept", "hang": "rejected:hang",
          "arity_on_return": "rejected:arity-on-return", "foreign_key": "rejected:foreign-key"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--explain", action="store_true")
    g.add_argument("--real", metavar="OUT.lean")
    g.add_argument("--gate", action="store_true")
    g.add_argument("--write-manifest", action="store_true")
    ap.add_argument("--results", nargs="+")
    ap.add_argument("--dump", metavar="OUT.json", help="with --explain / --real: also write the neutral cells")
    ap.add_argument("--show", type=int, default=12)
    a = ap.parse_args()
    if a.gate:
        return gate(a.results, a.show)
    if a.write_manifest:
        flt = active_filters()
        if flt:
            print(f"[linc-call] RED --write-manifest under a generator filter ({sorted(flt)}): refused")
            return 1
        text = manifest_text(expected_cells())
        MANIFEST.write_text(text, encoding="utf-8", newline="\n")
        print(f"[linc-call] wrote {MANIFEST.relative_to(REPO).as_posix()}; pin in scripts/gen_linc_call_lean.py:\n"
              f"CALL_MANIFEST_CELLS = {len(manifest_keys(text))}\n"
              f"CALL_MANIFEST_SHA256 = \"{hashlib.sha256(text.encode('utf-8')).hexdigest()}\"")
        return 0
    if a.explain or a.real:
        if not a.results:
            ap.error("--results is required")
        doc = from_results(a.results)
        if a.dump:
            Path(a.dump).write_text(json.dumps(doc), encoding="utf-8")
        f = fold(doc)
        if a.real:
            Path(a.real).write_text(render(f, "a real DIFFKIT sweep: " + " ".join(Path(p).name for p in a.results),
                                           glue=False), encoding="utf-8", newline="\n")
            print(f"[linc-call] wrote {a.real}: {len([1 for cs in f['blocks'].values() for _ in cs])} entries")
        return explain(f, a.show)
    doc = fixture_doc()
    src = ("the FIXTURE verification/linc_fixture/calls.json and its manifest calls_manifest.json (the real "
           "observations are not committed)")
    text = render(fold(doc), src)
    if a.write:
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"[linc-call] wrote {OUT.relative_to(REPO).as_posix()} ({len(text.splitlines())} lines)")
        return 0
    bad = []
    if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
        bad.append("verification/LincCallObserved.lean is not the regeneration from the fixture (run --write)")
    if any(k.startswith("rejected") for k in tally(fold(doc))):
        bad.append("the fixture itself has a rejected cell")
    if manifest_gaps(fold(doc)):
        bad.append(f"the fixture does not cover its manifest: {manifest_gaps(fold(doc))[:3]}")
    for fault, cls in FAULTS.items():
        t = tally(fold(plant(doc, fault)))
        if not t[cls]:
            bad.append(f"paired control `{fault}`: the planted cell is not rejected as {cls} ({dict(t)})")
    # the coverage controls: an observation deleted, an entry deleted, a cell replaced by another -- L8 still accepts
    # the cells that remain, the manifest must not
    for fault in COVERAGE_FAULTS:
        f = fold(plant(doc, fault))
        if any(k.startswith("rejected") for k in tally(f)) or not manifest_gaps(f):
            bad.append(f"paired control `{fault}`: the manifest's coverage did not see it ({manifest_gaps(f)})")
    # the filter controls: every variable the generator reads narrows the sweep and is seen; a narrowed enumeration
    # differs from a manifest key by key
    fv = [v for v in generator_env_vars() if v != SHARD_VAR]
    if not fv or any(not active_filters({v: "x"}) for v in fv) or active_filters({SHARD_VAR: "call"}):
        bad.append(f"paired control `filters`: the generator's filter variables are not all seen ({fv})")
    some = {("A:m:f:C0", "run"), ("A:m:f:C1.0", "run"), ("A:m:g:C0", "run")}
    if (not manifest_vs_generator(some, some - {("A:m:f:C0", "run")}) or not manifest_vs_generator(some - {("A:m:g:C0", "run")}, some)
            or manifest_vs_generator(some, some) or manifest_keys(manifest_text(some)) != some):
        bad.append("paired control `manifest_vs_generator`: a narrowed or a grown enumeration was not seen")
    for b in bad:
        print(f"[linc-call] RED {b}")
    if bad:
        return 1
    print(f"[linc-call] --check: OK (byte-equal to the regeneration from the FIXTURE; {len(FAULTS)} planted faults, "
          f"each rejected by the mirror with its class; {len(COVERAGE_FAULTS)} coverage faults, each seen by the "
          f"manifest; {len(fv)} generator filters and a narrowed enumeration, each seen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
