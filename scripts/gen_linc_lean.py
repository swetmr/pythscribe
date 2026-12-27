#!/usr/bin/env python3
"""gen_linc_lean -- the recorded LINC data as Lean (plans/PLAN_LINC.md §4; schema: plans/LINC_LEAN_status.md).

Reads FOUR json files and writes verification/LincData.lean + verification/LincObserved*.lean:
  admission/inclusion.json        the inclusion table            -> Linc.table
  admission/cpython_names.json    CPython's names                -> Linc.cnames
  tests/linc/manifest.json        the sweep manifest (pre-run)   -> Linc.manifest, Linc.lanes
  tests/linc/observed.json        the DIFFKIT run                -> Linc.observed
as ONE co-located world (`Linc.Chunk` / `Linc.Row`: each name with its table entry, whether it is CPython's, its
manifest rows and its observed cells), with one small `decide +kernel` per chunk (`Linc.chunkOK`). The statements of
verification/LincAdmission.lean (L3, L4, L5, L7, sampling, table ⊆ CPython) then follow at the world's projections
`Linc.table`, `Linc.cnames`, `Linc.manifest`, `Linc.observed` by the PROVED theorem `Linc.world_sound`.

THIS SCRIPT IS NOT A JUDGE. It interns strings, groups cells with the same (lane, name, kind) and head shape into
parts, counts them and hashes ids and observation lists. It never compares a head observation with CPython's and never
decides admission: Lean does, in `lake build`. (`--explain` prints a PREDICTION of which cells Lean will reject, as a
debugging aid; nothing reads its exit status.)

Until the real files exist the inputs are the committed fixture verification/linc_fixture/*.json (the generated
headers say which inputs were used).

  --write           regenerate the Lean files
  --check           the paired control first (an edited generated row must be RED, an edited input cell must be RED,
                    the pristine regeneration GREEN), then: the committed files equal a fresh regeneration, byte for byte
  --selftest-lean   (minutes; runs Lean) plant each data-level false world into a copy of the inputs, regenerate into
                    a throwaway lake package and require `lake build` RED for each, GREEN for the pristine copy
  --selftest-checker (a minute; runs Lean) weaken the checker `chunkOK` of verification/LincAdmission.lean one conjunct
                    at a time; each weakened copy must FAIL to build (the proof `world_sound` no longer goes through)
  --explain         print, by class, what the Lean build is predicted to reject (diagnostic only)
Exit codes: 0 ok; 1 a check or control failed; 2 usage, schema or environment error.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VERIF = REPO / "verification"
FIXTURE = VERIF / "linc_fixture"
REAL = {"inclusion": REPO / "admission" / "inclusion.json",
        "cpython_names": REPO / "admission" / "cpython_names.json",
        "manifest": REPO / "tests" / "linc" / "manifest.json",
        "observed": REPO / "tests" / "linc" / "observed.json"}

AXES = ["M", "A", "B", "T", "K", "D", "X"]
LANES = ["js", "wasm", "py"]
KINDS = ["read", "call", "object", "presence", "base", "define", "construct"]
LANE_KINDS = {"js": ["lowered", "refused", "absent"], "wasm": ["lowered", "refused", "absent"],
              "py": ["lowered", "routed", "absent"]}
SHAPES = ["ran_compiled", "ran_cpython", "compile_refused", "run_refused", "not_compiled", "other"]

# Sizes of one generated unit. One chunk = one `decide +kernel` under `set_option maxHeartbeats 10000 in`
# (verification/lean_ram_gate.py); never raise the limit, lower these.
ROWS_PER_CHUNK = 8        # names (rows of the world) per Chunk
CHUNKS_PER_FILE = 24      # Chunks per LincObservedNN.lean (one Lean process each)
GROUP = 16                # list-glue fan-out
CODE_BASE = 1 << 20       # Linc.Name.code's base (verification/LincAdmission.lean): owner and string ids stay below it
DIGEST_BITS = 128         # of sha256, per digest


class SchemaError(Exception):
    pass


def h128(s: str) -> int:
    """The first 128 bits of sha256 of the utf-8 string."""
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest()[:DIGEST_BITS // 4], 16)


def digest_list(pairs: list[tuple[str, str]]) -> int:
    return h128(json.dumps(sorted(pairs), ensure_ascii=False, separators=(",", ":")))


def key_string(n: tuple[str, str, str, str]) -> str:
    """THE key of a name, as the shipped refusal spells it."""
    axis, owner, name, dom = n
    return f"LINC:{axis}:{owner}.{name}" + (f"#{dom}" if dom else "")


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise SchemaError(msg)


def name_of(d: dict, where: str) -> tuple[str, str, str, str]:
    need(isinstance(d, dict), f"{where}: a name must be an object")
    axis, owner, name = d.get("axis"), d.get("owner", "-"), d.get("name")
    dom = d.get("domain", "") or ""
    need(axis in AXES, f"{where}: axis {axis!r} not in {AXES}")
    need(isinstance(owner, str) and owner, f"{where}: owner must be a non-empty string ('-' for none)")
    need(isinstance(name, str) and name, f"{where}: name must be a non-empty string")
    need(isinstance(dom, str), f"{where}: domain must be a string")
    return (axis, owner, name, dom)


# ---- reading -------------------------------------------------------------------------------------------
def read_inputs(paths: dict[str, Path]) -> dict:
    raw = {k: json.loads(Path(p).read_text(encoding="utf-8")) for k, p in paths.items()}
    return parse_inputs(raw)


def parse_inputs(raw: dict) -> dict:
    # the table
    table: dict[tuple, dict] = {}
    complement_domains: list[tuple] = []
    inc = raw["inclusion"]
    need(isinstance(inc, dict) and isinstance(inc.get("entries"), list), "inclusion.json: {'entries': [...]} expected")
    for i, e in enumerate(inc["entries"]):
        n = name_of(e, f"inclusion.json entries[{i}]")
        need(n not in table, f"inclusion.json: duplicate entry {key_string(n)}")
        need(isinstance(e.get("callable"), bool), f"inclusion.json {key_string(n)}: 'callable' must be true/false")
        lanes = e.get("lanes")
        need(isinstance(lanes, dict), f"inclusion.json {key_string(n)}: 'lanes' must map a lane to its admitted kinds")
        kinds = {}
        for lane in LANES:
            ks = lanes.get(lane, [])
            need(isinstance(ks, list) and all(k in KINDS for k in ks) and len(set(ks)) == len(ks),
                 f"inclusion.json {key_string(n)}: lanes.{lane} must be a list of distinct kinds from {KINDS}")
            kinds[lane] = [k for k in KINDS if k in ks]
        need(set(lanes) <= set(LANES), f"inclusion.json {key_string(n)}: unknown lane in {sorted(lanes)}")
        table[n] = {"callable": e["callable"], "kinds": kinds}
        for d in e.get("refused_domains", []) or []:
            need(isinstance(d, str) and d and not n[3], f"inclusion.json {key_string(n)}: bad refused_domains")
            complement_domains.append((n[0], n[1], n[2], d))
    # CPython's names
    cpy: set[tuple] = set()
    cn = raw["cpython_names"]
    if isinstance(cn, dict) and isinstance(cn.get("names"), list):
        for i, d in enumerate(cn["names"]):
            cpy.add(name_of(d, f"cpython_names.json names[{i}]"))
    else:
        need(isinstance(cn, dict) and cn and set(cn) <= set(AXES),
             "cpython_names.json: {'names': [...]} or {axis: {owner: [name, ...]}} expected")
        for axis, owners in cn.items():
            need(isinstance(owners, dict), f"cpython_names.json {axis}: owner map expected")
            for owner, names in owners.items():
                need(isinstance(names, list), f"cpython_names.json {axis}.{owner}: list expected")
                for nm in names:
                    cpy.add(name_of({"axis": axis, "owner": owner, "name": nm}, f"cpython_names.json {axis}.{owner}"))
    for n in complement_domains:
        need(n not in table, f"{key_string(n)} is both a refused domain and a table entry")
        cpy.add(n)
    # the manifest
    man = raw["manifest"]
    need(isinstance(man, dict) and man.get("schema") == "linc-manifest/1", "manifest.json: schema linc-manifest/1 expected")
    lanes = man.get("lanes")
    need(isinstance(lanes, list) and lanes and all(x in LANES for x in lanes) and len(set(lanes)) == len(lanes),
         f"manifest.json: 'lanes' must be a non-empty list of distinct lanes from {LANES}")
    mcells = []
    seen_ids = set()
    for i, c in enumerate(man.get("cells", [])):
        cid = c.get("id")
        need(isinstance(cid, str) and cid and cid not in seen_ids, f"manifest.json cells[{i}]: id missing or duplicate")
        seen_ids.add(cid)
        need(c.get("lane") in LANES and c.get("kind") in KINDS, f"manifest.json cell {cid}: bad lane or kind")
        mcells.append({"id": cid, "lane": c["lane"], "name": name_of(c.get("name"), f"manifest.json cell {cid}"),
                       "kind": c["kind"]})
    # the observations
    obs = raw["observed"]
    need(isinstance(obs, dict) and obs.get("schema") == "linc-observed/1", "observed.json: schema linc-observed/1 expected")
    ocells = []
    for i, c in enumerate(obs.get("cells", [])):
        cid = c.get("id")
        need(isinstance(cid, str) and cid, f"observed.json cells[{i}]: id missing")
        need(c.get("lane") in LANES and c.get("kind") in KINDS, f"observed.json cell {cid}: bad lane or kind")
        head, cp = c.get("head"), c.get("cpython")
        need(isinstance(head, dict) and isinstance(cp, dict) and isinstance(cp.get("obs"), str),
             f"observed.json cell {cid}: 'head' and 'cpython': {{'obs': str}} expected")
        out = head.get("outcome")
        if out == "ran":
            need(head.get("via") in ("compiled", "cpython") and isinstance(head.get("obs"), str),
                 f"observed.json cell {cid}: a 'ran' head needs via compiled|cpython and obs")
            shape = ("ran_" + head["via"], None)
        elif out in ("compile_refused", "run_refused"):
            need(isinstance(head.get("key"), str) and head["key"], f"observed.json cell {cid}: a refusal needs its key")
            shape = (out, head["key"])
        elif out in ("not_compiled", "other"):
            shape = (out, None)
        else:
            raise SchemaError(f"observed.json cell {cid}: unknown head outcome {out!r}")
        ocells.append({"id": cid, "lane": c["lane"], "name": name_of(c.get("name"), f"observed.json cell {cid}"),
                       "kind": c["kind"], "shape": shape, "head_obs": head.get("obs", ""), "cpy_obs": cp["obs"]})
    return {"table": table, "cpy": cpy, "lanes": lanes, "mcells": mcells, "ocells": ocells,
            "run": obs.get("run", {})}


# ---- the model, mirrored ONLY to pick sample blocks and for --explain (Lean is the judge) ----------------
def route_kind(data: dict, lane: str, n: tuple, kind: str) -> str:
    e = data["table"].get(n)
    if e is not None and kind in e["kinds"][lane]:
        return "lowered"
    if n in data["cpy"]:
        return "routed" if lane == "py" else "refused"
    return "absent"


def predicted_reject(data: dict, c: dict) -> str | None:
    rk = route_kind(data, c["lane"], c["name"], c["kind"])
    shape, key = c["shape"]
    want_key = key_string(c["name"])
    if c["lane"] == "wasm":
        shows = "ran_compiled" if rk == "lowered" else "not_compiled"
    elif rk in ("lowered", "absent"):
        shows = "ran_compiled" if (rk == "lowered" or c["lane"] == "js") else "ran_cpython"
    elif rk == "routed":
        shows = "ran_cpython"
    else:
        shows = "refused"
    got = "refused" if shape in ("compile_refused", "run_refused") else shape
    if got != shows:
        return f"L4: route is {rk}, the lane shows {shows}, the head shows {shape}"
    if got == "refused" and key != want_key:
        return f"L4: refusal key {key!r}, the name's key is {want_key!r}"
    if shape.startswith("ran_") and c["head_obs"] != c["cpy_obs"]:
        return "L7: the head observation differs from CPython's"
    return None


# ---- folding and interning -----------------------------------------------------------------------------
def chunks(seq, size):
    return [seq[i:i + size] for i in range(0, len(seq), size)]


def build(data: dict) -> dict:
    """Everything the Lean text is printed from. Deterministic: every order is a sorted order.

    The WORLD: one row per name of (table ∪ CPython's names ∪ the manifest's names ∪ the observed names), holding
    the name's facts (is it CPython's; its table entry), ITS manifest rows and ITS observed cells; rows in
    increasing `Name.code` order, cut into chunks of one (axis, owner)."""
    names_univ = set(data["table"]) | set(data["cpy"])
    names_univ |= {c["name"] for c in data["mcells"]} | {c["name"] for c in data["ocells"]}
    by_key: dict[str, tuple] = {}
    for n in sorted(names_univ):
        k = key_string(n)
        need(k not in by_key, f"two names share the key {k}: {by_key.get(k)} and {n}")
        by_key[k] = n
    unknown_keys = sorted({c["shape"][1] for c in data["ocells"]
                           if c["shape"][0] in ("compile_refused", "run_refused") and c["shape"][1] not in by_key})
    owners = sorted({n[1] for n in names_univ} - {"-"})
    strings = sorted({n[2] for n in names_univ} | {n[3] for n in names_univ if n[3]} | set(unknown_keys))
    owner_id = {"-": 0, **{o: i + 1 for i, o in enumerate(owners)}}
    str_id = {"": 0, **{s: i + 1 for i, s in enumerate(strings)}}
    need(len(owners) + 1 < CODE_BASE and len(strings) + 1 < CODE_BASE,
         f"more than {CODE_BASE} owners or strings: Linc.Name.code (verification/LincAdmission.lean) needs a wider base")

    def nid(n):  # (axis, owner id, name id, dom id)
        return (n[0], owner_id[n[1]], str_id[n[2]], str_id[n[3]])

    def code(n):  # Linc.Name.code
        x = nid(n)
        return ((AXES.index(x[0]) * CODE_BASE + x[1]) * CODE_BASE + x[2]) * CODE_BASE + x[3]

    def keyid(k: str):
        # an observed key that is no name's key becomes a key no name has: (X, 0, <the raw string>, 0)
        return nid(by_key[k]) if k in by_key else ("X", 0, str_id[k], 0)

    def fold(cells, observed: bool) -> dict[tuple, list]:
        """name -> its (lane, kind) rows, in (lane, kind) order."""
        groups: dict[tuple, list] = {}
        for c in cells:
            groups.setdefault((c["name"], LANES.index(c["lane"]), KINDS.index(c["kind"])), []).append(c)
        out: dict[tuple, list] = {}
        for k in sorted(groups, key=lambda k: (code(k[0]), k[1], k[2])):
            cs = groups[k]
            row = {"name": k[0], "lane": LANES[k[1]], "kind": KINDS[k[2]], "n": len(cs),
                   "ids": sum(h128(c["id"]) for c in cs)}
            if observed:
                shapes: dict[tuple, list] = {}
                for c in cs:
                    shapes.setdefault((SHAPES.index(c["shape"][0]), c["shape"][1] or ""), []).append(c)
                row["parts"] = []
                for sk in sorted(shapes):
                    ps = shapes[sk]
                    row["parts"].append({
                        "shape": SHAPES[sk[0]], "key": sk[1], "n": len(ps), "ids": sum(h128(c["id"]) for c in ps),
                        "head": digest_list([(c["id"], c["head_obs"]) for c in ps]),
                        "cpy": digest_list([(c["id"], c["cpy_obs"]) for c in ps])})
            out.setdefault(k[0], []).append(row)
        return out

    ocells, mrows = fold(data["ocells"], True), fold(data["mcells"], False)
    by_owner: dict[tuple, list] = {}
    for n in sorted(names_univ, key=code):
        by_owner.setdefault((n[0], n[1]), []).append(
            {"name": n, "code": code(n), "cpy": n in data["cpy"], "entry": data["table"].get(n),
             "mrows": mrows.get(n, []), "cells": ocells.get(n, [])})
    wchunks = []
    for (axis, owner), rows in by_owner.items():   # insertion order = increasing code
        for part in chunks(rows, ROWS_PER_CHUNK):
            wchunks.append({"axis": axis, "owner": owner, "rows": part, "lo": part[0]["code"] - 1,
                            "hi": part[-1]["code"]})
    for a, b2 in zip(wchunks, wchunks[1:]):
        need(a["hi"] <= b2["lo"], "internal: the chunks are not in increasing code order")

    # sample chunks: for each swept lane and decision kind, the first chunk with an observed cell that shows it
    samples: list[int] = []
    for lane in data["lanes"]:
        for dk in LANE_KINDS[lane]:
            for i, ch in enumerate(wchunks):
                if any(c["lane"] == lane and c["parts"] and route_kind(data, lane, c["name"], c["kind"]) == dk
                       for r in ch["rows"] for c in r["cells"]):
                    if i not in samples:
                        samples.append(i)
                    break
    return {"owners": owners, "strings": strings, "nid": nid, "keyid": keyid, "owner_id": owner_id, "str_id": str_id,
            "wchunks": wchunks, "samples": sorted(samples), "lanes": data["lanes"], "unknown_keys": unknown_keys}


# ---- printing ------------------------------------------------------------------------------------------
def lean_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def wrap_strings(items: list[str], per: int = 6) -> str:
    lines = [", ".join(lean_str(x) for x in items[i:i + per]) for i in range(0, len(items), per)]
    return "[\n  " + ",\n  ".join(lines) + "]" if lines else "[]"


def kinds_lit(ks: list[str]) -> str:
    return "[" + ", ".join("." + k for k in ks) + "]"


def key_lit(k: tuple) -> str:
    return f"⟨.{k[0]}, {k[1]}, {k[2]}, {k[3]}⟩"


def head_lit(b: dict, p: dict) -> str:
    s = p["shape"]
    if s == "ran_compiled":
        return f".ran .compiled {hex(p['head'])}"
    if s == "ran_cpython":
        return f".ran .cpython {hex(p['head'])}"
    if s == "compile_refused":
        return f".compileRefused {key_lit(b['keyid'](p['key']))}"
    if s == "run_refused":
        return f".runRefused {key_lit(b['keyid'](p['key']))}"
    return ".notCompiled" if s == "not_compiled" else ".other"


def lines_lit(items: list[str], indent: str) -> str:
    """A Lean list literal, one item per line. The closing bracket is never on a line that could end in a comment."""
    return "[" + (",\n" + indent + " ").join(items) + "]"


def nest(parts: list[str], op: str) -> str:
    """`a op (b op (c))`."""
    term = parts[-1]
    for p in reversed(parts[:-1]):
        term = f"{p}{op}({term})"
    return term


def fold_terms(lemma: str, terms: list[str]) -> str:
    """`lemma t0 (lemma t1 (... tn))`: the proof for `l0 ++ (l1 ++ (... ln))`."""
    term = terms[-1]
    for t in reversed(terms[:-1]):
        term = f"{lemma} ({t}) ({term})"
    return term


def cons_terms(cons: str, nil: str, terms: list[str]) -> str:
    term = nil
    for t in reversed(terms):
        term = f"{cons} ({t}) ({term})" if term != nil else f"{cons} ({t}) {nil}"
    return term


def glued_list(name: str, ty: str, items: list[str]) -> list[str]:
    """`name : List ty`, the constants `items` in groups of GROUP, appended."""
    groups = chunks(items, GROUP) or [[]]
    out = [f"def {name}_g{gi} : List {ty} := [" + ", ".join(g) + "]" for gi, g in enumerate(groups)]
    out.append(f"def {name} : List {ty} := " + nest([f"{name}_g{gi}" for gi in range(len(groups))], " ++ "))
    return out


def glued_proof(thm: str, stmt: str, name: str, items: list[str], proof_of, nil: str, cons: str, app: str) -> list[str]:
    """The proof of `stmt` (a format string in `{l}`) over the glued list `name`, following its grouping."""
    groups = chunks(items, GROUP) or [[]]
    out = []
    for gi, g in enumerate(groups):
        out.append(f"theorem {thm}_g{gi} : {stmt.format(l=f'{name}_g{gi}')} :=\n  "
                   + cons_terms(cons, nil, [proof_of(x) for x in g]))
    out.append(f"theorem {thm} : {stmt.format(l=name)} :=\n  "
               + fold_terms(app, [f"{thm}_g{gi}" for gi in range(len(groups))]))
    return out


def glued_mem(i: int, total: int) -> str:
    """`items[i] ∈ <glued list>`, by position."""
    gi, k = divmod(i, GROUP)
    ngroups = max(1, -(-total // GROUP))
    t = "List.Mem.head _"
    for _ in range(k):
        t = f"List.Mem.tail _ ({t})"
    if gi < ngroups - 1:
        t = f"List.mem_append_left _ ({t})"
    for _ in range(gi):
        t = f"List.mem_append_right _ ({t})"
    return t


HB = "set_option maxHeartbeats 10000 in"
ALL = ("all_nil", "all_cons", "all_append")
LINK = "linkedTo_append _ _ _ _ _"


def render(data: dict, source: str) -> dict[str, str]:
    b = build(data)
    nid, oid = b["nid"], b["owner_id"]
    files: dict[str, str] = {}
    run = data["run"]
    run_line = ", ".join(f"{k}={run[k]}" for k in sorted(run) if isinstance(run[k], str)) or "-"
    gen = ("@generated by scripts/gen_linc_lean.py -- do not edit, regenerate:\n"
           "     py -3.14 scripts/gen_linc_lean.py --write\n"
           f"   INPUTS: {source}\n   RUN: {run_line}")

    # ---- LincData.lean ------------------------------------------------------------------------------
    L = [f"/- {gen}\n"
         "   The interning of the LINC data and the swept lanes. Owner id `i + 1` names `ownerNames[i]` (0 = `-`),\n"
         "   string id `i + 1` names `stringNames[i]` (0 = the empty domain). The table, CPython's names, the manifest\n"
         "   and the observations themselves are the chunks `w_<i>` of LincObservedNN.lean. -/",
         "import LincAdmission", "", "namespace Linc", "",
         "/-- The inverse of the owner interning. -/",
         f"def ownerNames : List String := {wrap_strings(b['owners'])}", "",
         "/-- The inverse of the string interning (names, domains, and observed keys that are no name's key). -/",
         f"def stringNames : List String := {wrap_strings(b['strings'])}", "",
         "/-- The lanes the sweep covers (tests/linc/manifest.json `lanes`). -/",
         "def lanes : List Lane := [" + ", ".join("." + x for x in b["lanes"]) + "]", "", "end Linc", ""]
    files["LincData.lean"] = "\n".join(L)

    # ---- LincObservedNN.lean: the chunks of the world, one decision per chunk ---------------------------
    wch = b["wchunks"]
    nw = len(wch)
    nfiles = max(1, -(-nw // CHUNKS_PER_FILE))
    file_bounds: list[tuple[int, int]] = []   # (the code bound before the file's first chunk, after its last)
    for fi in range(nfiles):
        lo, hi = fi * CHUNKS_PER_FILE, min((fi + 1) * CHUNKS_PER_FILE, nw)
        L = [f"/- {gen}\n   A part of LincObserved.lean (see there): the chunks {lo}..{hi - 1} of the world. One row per name:\n"
             "   ⟨name, domain, is it CPython's, its table entry, ITS manifest rows, ITS observed cells⟩. -/",
             "import LincData", "", "namespace Linc", ""]
        wn = []
        for i in range(lo, hi):
            ch = wch[i]
            rows = []
            for r in ch["rows"]:
                x = nid(r["name"])
                e = r["entry"]
                ent = "none" if e is None else (
                    f"some ⟨{x[2]}, {x[3]}, {'true' if e['callable'] else 'false'}, {kinds_lit(e['kinds']['js'])}, "
                    f"{kinds_lit(e['kinds']['wasm'])}, {kinds_lit(e['kinds']['py'])}⟩")
                ms = [f"⟨.{m['lane']}, {x[2]}, {x[3]}, .{m['kind']}, {m['n']}, {hex(m['ids'])}⟩" for m in r["mrows"]]
                cs = []
                for c in r["cells"]:
                    parts = ", ".join(f"⟨{p['n']}, {hex(p['ids'])}, {head_lit(b, p)}, {hex(p['cpy'])}⟩" for p in c["parts"])
                    cs.append(f"⟨.{c['lane']}, {x[2]}, {x[3]}, .{c['kind']}, [{parts}]⟩")
                rows.append(f"  -- {key_string(r['name'])}\n"
                            f"  ⟨{x[2]}, {x[3]}, {'true' if r['cpy'] else 'false'}, {ent},\n"
                            f"    {lines_lit(ms, '    ')},\n    {lines_lit(cs, '    ')}⟩")
            L.append(f"def w_{i} : Chunk := ⟨.{ch['axis']}, {oid[ch['owner']]}, {ch['lo']}, {ch['hi']}, [\n"
                     + ",\n".join(rows) + "\n  ]⟩")
            L.append(f"{HB}\ntheorem ok_{i} : chunkOK lanes w_{i} = true := by decide +kernel")
            L.append("")
            wn.append(f"w_{i}")
        L += glued_list(f"chunks_{fi}", "Chunk", wn)
        L += glued_proof(f"chunks_{fi}_ok", "∀ ch ∈ {l}, chunkOK lanes ch = true", f"chunks_{fi}", wn,
                         lambda x: "ok_" + x[2:], *ALL)
        # the chunk order, group by group: the code bound before the group and after it
        before = wch[lo - 1]["hi"] if lo > 0 else 0
        file_before = before
        groups = chunks(list(range(lo, hi)), GROUP) or [[]]
        for gi, g in enumerate(groups):
            after = wch[g[-1]]["hi"] if g else before
            L.append(f"{HB}\ntheorem chunks_{fi}_link_g{gi} : linkedTo {before} chunks_{fi}_g{gi} = some {after} := by\n"
                     "  decide +kernel")
            before = after
        L.append(f"theorem chunks_{fi}_link : linkedTo {file_before} chunks_{fi} = some {before} :=\n  "
                 + fold_terms(LINK, [f"chunks_{fi}_link_g{gi}" for gi in range(len(groups))]))
        file_bounds.append((file_before, before))
        L += ["", "end Linc", ""]
        files[f"LincObserved{fi:02d}.lean"] = "\n".join(L)

    def mem_term(i: int) -> str:
        """`w_<i> ∈ world`, by position (file, then the glued position in the file)."""
        fi = i // CHUNKS_PER_FILE
        n_in_file = min(CHUNKS_PER_FILE, nw - fi * CHUNKS_PER_FILE)
        t = glued_mem(i - fi * CHUNKS_PER_FILE, n_in_file)
        if fi < nfiles - 1:
            t = f"List.mem_append_left _ ({t})"
        for _ in range(fi):
            t = f"List.mem_append_right _ ({t})"
        return t

    # ---- LincObserved.lean (the root) ----------------------------------------------------------------
    fl = list(range(nfiles))
    L = [f"/- {gen}\n"
         "   The shipping binding of LincAdmission (plans/PLAN_LINC.md §4; verification/LINC_STATEMENTS.md), decided\n"
         "   over the DIFFKIT run of the shipped binary (tests/linc/observed.json) against the independent manifest\n"
         "   (tests/linc/manifest.json), the table (admission/inclusion.json) and CPython's names\n"
         "   (admission/cpython_names.json):\n"
         "   * `ok_<i>` (LincObservedNN): chunk `i` of the world passes `chunkOK`: its names are in strictly increasing\n"
         "     order, and each row's cells satisfy L4 and L7 at the row's own facts, ARE the row's manifest rows, and\n"
         "     the row's manifest rows hold what L5 owes the name;\n"
         "   * `chunks_<f>_link*`: the chunks are in increasing order, so no name has two rows;\n"
         "   * here: `table`, `cnames`, `manifest`, `observed` are the PROJECTIONS of the world, and `L4`, `L7`, `L3`,\n"
         "     `L5`, `samples`, `table_sub_cpython`, `linc_sound` follow by `Linc.world_sound` (LincAdmission.lean),\n"
         "     the proof that a checked world satisfies the statements at its own projections. -/"]
    L += [f"import LincObserved{fi:02d}" for fi in fl]
    L += ["", "namespace Linc", "",
          "/-- Every chunk. -/",
          "def world : List Chunk := " + nest([f"chunks_{fi}" for fi in fl], " ++ "),
          "theorem world_chunks : ∀ ch ∈ world, chunkOK lanes ch = true :=\n  "
          + fold_terms("all_append", [f"chunks_{fi}_ok" for fi in fl]),
          f"theorem world_linked : linkedTo 0 world = some {file_bounds[-1][1]} :=\n  "
          + fold_terms(LINK, [f"chunks_{fi}_link" for fi in fl]),
          "theorem world_ok : WorldOK lanes world := ⟨⟨_, world_linked⟩, world_chunks⟩", "",
          "/-- The inclusion table: the entries of the world's rows. -/",
          "def table : Table := tableOf world",
          "/-- CPython's names: the names of the world's rows marked as CPython's. -/",
          "def cnames : CpyNames := cnamesOf world",
          "/-- The independent manifest: the manifest rows of the world's rows. -/",
          "def manifest : List MBlock := manifestOf world",
          "/-- The observations: the observed cells of the world's rows. -/",
          "def observed : List Block := observedOf world", ""]
    if nw:
        L.append(f"theorem world_ne : world ≠ [] :=\n  List.ne_nil_of_mem (a := w_0) ({mem_term(0)})")
    else:
        L.append("theorem world_ne : world ≠ [] := by decide")
    L += ["theorem lanes_js : lanes.contains .js = true := by decide", "",
          "/-- Chunks that show, on every swept lane, every decision kind the lane can show. -/",
          "def sampleChunks : List Chunk := [" + ", ".join(f"w_{i}" for i in b["samples"]) + "]",
          "theorem sample_mem : ∀ ch ∈ sampleChunks, ch ∈ world :=\n  "
          + cons_terms("mem_cons_sub", "mem_nil_sub", [mem_term(i) for i in b["samples"]]),
          f"{HB}\ntheorem sample_cover : sampleCoverW lanes sampleChunks = true := by decide +kernel", "",
          "/-- **L4**: on every observed cell, what the shipped binary did IS what the lane shows of `route table cnames`. -/",
          "theorem L4 : Binds table cnames observed := world_binds world_ok",
          "/-- **L7**: every observed cell is CPython's observation or the refusal with the name's key. -/",
          "theorem L7 : ExactOrRefused observed := world_exact world_ok",
          "/-- **L3**: every observed cell of an admitted (name, lane, kind) observed CPython's outcome. -/",
          "theorem L3 : Faithful table observed := faithful_of_binds_exact _ _ _ L4 L7",
          "/-- **L5**: the observations are the independent manifest, and the manifest owes its cells. -/",
          "theorem L5 : ObsComplete table cnames lanes manifest observed := world_complete world_ok world_ne lanes_js",
          "/-- Every decision kind is observed on every swept lane. -/",
          "theorem samples : SamplesEvery table cnames lanes observed := world_samples world_ok sample_cover sample_mem",
          "/-- Every table entry outside axis X is a CPython name (G4, decided in Lean). -/",
          "theorem table_sub_cpython : TableSubCpy table cnames := world_sub world_ok",
          "theorem linc_sound : LincSound table cnames lanes manifest observed :=",
          "  ⟨L4, L7, L5, samples, table_sub_cpython⟩", "", "end Linc", ""]
    files["LincObserved.lean"] = "\n".join(L)
    return files


# ---- commands ------------------------------------------------------------------------------------------
def pick_inputs(args) -> tuple[dict[str, Path], str]:
    explicit = {k: getattr(args, k) for k in REAL}
    if any(explicit.values()):
        if not all(explicit.values()):
            raise SchemaError("give all of --inclusion --cpython-names --manifest --observed, or none")
        return {k: Path(v) for k, v in explicit.items()}, "explicit paths"
    have = [p.exists() for p in REAL.values()]
    if all(have) and not args.fixture:
        return dict(REAL), "admission/inclusion.json, admission/cpython_names.json, tests/linc/manifest.json, tests/linc/observed.json"
    if any(have) and not args.fixture:
        missing = [str(p.relative_to(REPO)) for p in REAL.values() if not p.exists()]
        raise SchemaError(f"some real inputs exist but not all (missing: {missing}); pass --fixture to use the fixture")
    return ({k: FIXTURE / (k + ".json") for k in REAL},
            "the FIXTURE verification/linc_fixture/*.json (the real files do not exist yet)")


def roots_line(files: dict[str, str]) -> str:
    """THE `roots` line of the LincObserved library in verification/lakefile.toml: one Lean process per part."""
    mods = sorted(n[:-5] for n in files if n.startswith("LincObserved"))
    return "roots = [" + ", ".join(f'"{m}"' for m in mods) + "]"


ROOTS_MARK = "# gen_linc_lean: the next line is GENERATED (the part files of LincObserved); --check compares it"


def lakefile_roots(out: Path) -> str | None:
    lf = out / "lakefile.toml"
    if not lf.exists():
        return None
    lines = lf.read_text(encoding="utf-8").split("\n")
    return next((lines[i + 1] for i, ln in enumerate(lines[:-1]) if ln == ROOTS_MARK), None)


def set_lakefile_roots(out: Path, line: str) -> bool:
    lf = out / "lakefile.toml"
    if not lf.exists():
        return False
    lines = lf.read_text(encoding="utf-8").split("\n")
    for i, ln in enumerate(lines[:-1]):
        if ln == ROOTS_MARK:
            lines[i + 1] = line
            lf.write_text("\n".join(lines), encoding="utf-8", newline="\n")
            return True
    return False


NOT_GENERATED_HERE = ("LincAdmission.lean", "LincCall.lean", "LincCallObserved.lean")


def generated_names(out: Path) -> list[Path]:
    # every `Linc*.lean` is this generator's (a stray one is a defect, see the paired control) EXCEPT the hand-written
    # modules and the module `gen_linc_call_lean.py` generates
    return sorted(p for p in out.glob("Linc*.lean") if p.name not in NOT_GENERATED_HERE)


def write_files(files: dict[str, str], out: Path) -> None:
    for old in generated_names(out):
        if old.name not in files:
            old.unlink()
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")


def compare(files: dict[str, str], out: Path) -> list[str]:
    bad = []
    on_disk = {p.name for p in generated_names(out)}
    for name in sorted(on_disk - set(files)):
        bad.append(f"{name}: on disk, not generated")
    for name, text in sorted(files.items()):
        p = out / name
        if not p.exists():
            bad.append(f"{name}: missing")
        elif p.read_bytes() != text.encode("utf-8"):
            bad.append(f"{name}: differs from the regeneration")
    return bad


def check_controls(raw: dict, source: str) -> list[str]:
    """The paired control of --check, on a temp copy: pristine GREEN; an edited generated row RED; an edited input RED."""
    bad = []
    files = render(parse_inputs(raw), source)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        write_files(files, out)
        if compare(files, out):
            bad.append("control: a pristine regeneration is not byte-equal to itself")
        target = out / "LincObserved00.lean"
        text = target.read_text(encoding="utf-8")
        i = text.index("⟨.", text.index("def w_0"))
        j = text.index("0x", i)
        flipped = text[:j + 2] + ("1" if text[j + 2] != "1" else "2") + text[j + 3:]
        target.write_text(flipped, encoding="utf-8", newline="\n")
        if not compare(files, out):
            bad.append("control: an edited generated row was NOT detected")
        target.write_text(text, encoding="utf-8", newline="\n")
        (out / "LincStray.lean").write_text("-- stray\n", encoding="utf-8")
        if not compare(files, out):
            bad.append("control: a stray generated file was NOT detected")
        (out / "LincStray.lean").unlink()
        raw2 = copy.deepcopy(raw)
        cell = next(c for c in raw2["observed"]["cells"] if c["head"].get("outcome") == "ran")
        cell["head"]["obs"] += " "
        if not compare(render(parse_inputs(raw2), source), out):
            bad.append("control: an edited input observation was NOT detected")
    return bad


FAULTS = {
    # name: (what it plants, a function raw -> None)
    "obs_nan_flip": "one admitted cell's head observation differs from CPython's (L3/L7)",
    "obs_overrefuse": "the head refuses an admitted cell with its own key (L4)",
    "obs_lowers_off_table": "the head runs a complement name's cell, with CPython's outcome (L4)",
    "obs_wrong_key": "a refusal carries another name's key (L4/L7)",
    "obs_admitted_only": "a refused cell answers instead, not with CPython's answer (L4/L7)",
    "obs_other": "one cell's head is a third outcome (L4/L7)",
    "obs_dropped": "one observed cell missing (L5)",
    "obs_extra": "one observed cell the manifest lacks (L5)",
    "obs_dup": "one cell observed twice (L5)",
    "obs_empty": "no observation (L5)",
    "route_extra": "one complement name added to the table (L4)",
    "table_drop": "one table entry deleted: its lowered cells are now a refused name's (L4)",
    "zero_call_cells": "a callable entry's call cells removed from manifest AND observations (L5 owed)",
    "callable_uncalled": "a callable entry that does NOT admit call loses its call cells in manifest AND observations (L5 owed)",
    "complement_unobserved": "a complement name's cells removed from manifest AND observations (L5 owed)",
    "decision_field": "every head carries a recorded decision equal to the table's, next to a head that refuses (L4)",
    "table_host_name": "a non-CPython name on the table (table ⊆ CPython)",
    "sample_missing": "every absent cell on js removed from manifest AND observations (sampling)",
}


def plant(raw: dict, fault: str) -> None:
    data = parse_inputs(copy.deepcopy(raw))
    cells = raw["observed"]["cells"]
    mcells = raw["manifest"]["cells"]

    def rk(c):
        return route_kind(data, c["lane"], name_of(c["name"], "x"), c["kind"])

    def first(pred):
        return next(c for c in cells if pred(c))

    js = lambda c: c["lane"] == "js"
    if fault == "obs_nan_flip":
        first(lambda c: js(c) and rk(c) == "lowered")["head"]["obs"] += "-flip"
    elif fault == "obs_overrefuse":
        c = first(lambda c: js(c) and rk(c) == "lowered")
        c["head"] = {"outcome": "run_refused", "key": key_string(name_of(c["name"], "x"))}
    elif fault == "obs_lowers_off_table":
        c = first(lambda c: js(c) and rk(c) == "refused")
        c["head"] = {"outcome": "ran", "via": "compiled", "obs": c["cpython"]["obs"]}
    elif fault == "obs_wrong_key":
        c = first(lambda c: js(c) and rk(c) == "refused")
        other = first(lambda d: js(d) and rk(d) == "lowered")
        c["head"] = {"outcome": "run_refused", "key": key_string(name_of(other["name"], "x"))}
    elif fault == "obs_admitted_only":
        c = first(lambda c: js(c) and rk(c) == "refused")
        c["head"] = {"outcome": "ran", "via": "compiled", "obs": "the table's view"}
    elif fault == "obs_other":
        first(lambda c: js(c) and rk(c) == "lowered")["head"] = {"outcome": "other", "detail": "host TypeError"}
    elif fault == "obs_dropped":
        cells.pop(0)
    elif fault == "obs_extra":
        c = copy.deepcopy(cells[0])
        c["id"] += "#extra"
        cells.append(c)
    elif fault == "obs_dup":
        cells.append(copy.deepcopy(cells[0]))
    elif fault == "obs_empty":
        cells.clear()
    elif fault == "route_extra":
        c = first(lambda c: js(c) and rk(c) == "refused" and not c["name"].get("domain")
                  and name_of(c["name"], "x") not in data["table"])
        raw["inclusion"]["entries"].append({**{k: c["name"][k] for k in ("axis", "owner", "name")}, "callable": False,
                                            "lanes": {"js": [c["kind"]]}})
    elif fault == "table_drop":
        c = first(lambda c: js(c) and rk(c) == "lowered")
        raw["inclusion"]["entries"] = [e for e in raw["inclusion"]["entries"]
                                       if name_of(e, "x") != name_of(c["name"], "x")]
    elif fault == "decision_field":
        # a recorded decision is not read: the head observation decides (plan review, finding 1)
        for c in cells:
            c["head"]["decision"] = rk(c)
            c["decision"] = rk(c)
        c = first(lambda c: js(c) and rk(c) == "lowered")
        c["head"] = {"outcome": "run_refused", "key": key_string(name_of(c["name"], "x")), "decision": "lowered"}
    elif fault in ("zero_call_cells", "callable_uncalled", "complement_unobserved", "sample_missing"):
        if fault == "callable_uncalled":
            e = next(e for e in raw["inclusion"]["entries"]
                     if e["callable"] and e["lanes"].get("js") and "call" not in e["lanes"]["js"])
            gone = lambda c: js(c) and c["kind"] == "call" and name_of(c["name"], "x") == name_of(e, "x")
        elif fault == "zero_call_cells":
            e = next(e for e in raw["inclusion"]["entries"] if e["callable"] and "call" in e["lanes"].get("js", []))
            gone = lambda c: js(c) and c["kind"] == "call" and name_of(c["name"], "x") == name_of(e, "x")
        elif fault == "complement_unobserved":
            n = name_of(first(lambda c: js(c) and rk(c) == "refused" and name_of(c["name"], "x") not in data["table"])["name"], "x")
            gone = lambda c: name_of(c["name"], "x") == n
        else:
            gone = lambda c: js(c) and rk(c) == "absent"
        raw["observed"]["cells"] = [c for c in cells if not gone(c)]
        raw["manifest"]["cells"] = [c for c in mcells if not gone(c)]
    elif fault == "table_host_name":
        raw["inclusion"]["entries"].append({"axis": "A", "owner": "math", "name": "entries", "callable": True,
                                            "lanes": {"js": []}})
    else:
        raise SchemaError(f"unknown fault {fault}")


def lake_build(pkg: Path, files: dict[str, str]) -> tuple[int, str]:
    write_files(files, pkg)
    lf = pkg / "lakefile.toml"
    base = lf.read_text(encoding="utf-8").split("# -- observed --")[0]
    lf.write_text(base + '# -- observed --\n[[lean_lib]]\nname = "LincObserved"\n' + roots_line(files) + "\n",
                  encoding="utf-8")
    p = subprocess.run(["lake", "build", "LincObserved"], cwd=pkg, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800)
    return p.returncode, p.stdout + p.stderr


def cmd_selftest_lean(raw: dict, source: str, only: list[str]) -> int:
    bad = []
    with tempfile.TemporaryDirectory() as td:
        pkg = Path(td)
        shutil.copy(VERIF / "LincAdmission.lean", pkg)
        shutil.copy(VERIF / "lean-toolchain", pkg)
        (pkg / "lakefile.toml").write_text(
            'name = "LincSelftest"\ndefaultTargets = ["LincObserved"]\nleanOptions = { maxHeartbeats = 60000 }\n'
            '[[lean_lib]]\nname = "LincAdmission"\n[[lean_lib]]\nname = "LincData"\n', encoding="utf-8")
        rc, out = lake_build(pkg, render(parse_inputs(raw), source))
        print(f"selftest-lean: pristine: rc={rc}")
        if rc != 0:
            print(out[-3000:])
            bad.append("pristine inputs do not build")
        for fault in (only or list(FAULTS)):
            raw2 = copy.deepcopy(raw)
            try:
                plant(raw2, fault)
                files = render(parse_inputs(raw2), source)
            except (SchemaError, StopIteration) as e:
                bad.append(f"{fault}: could not plant ({e!r})")
                continue
            rc, out = lake_build(pkg, files)
            errs = [ln for ln in out.splitlines() if "error" in ln][:2]
            print(f"selftest-lean: {fault}: rc={rc} ({'RED' if rc else 'GREEN'}) {FAULTS[fault]}")
            for ln in errs:
                print("    " + ln[:200])
            if rc == 0:
                bad.append(f"{fault}: the planted fault built GREEN")
    for x in bad:
        print("selftest-lean FAILED: " + x)
    print("selftest-lean: " + ("FAILED" if bad else f"OK: pristine GREEN, every planted fault RED"))
    return 1 if bad else 0

def cmd_explain(data: dict, show: int) -> int:
    """A PREDICTION of what `lake build` will reject, by class (diagnostic only; Lean is the judge)."""
    classes: dict[tuple, list[str]] = {}

    def add(axis: str, why: str, what: str):
        classes.setdefault((why, axis), []).append(what)

    for c in data["ocells"]:
        why = predicted_reject(data, c)
        if why:
            add(c["name"][0], f"{why.split(':')[0]} ({c['kind']}): " + why.split(": ", 1)[1].split(", the head shows")[0]
                + (", the head shows " + c["shape"][0] if ", the head shows" in why else ""), c["id"])
    mrows: dict[tuple, int] = {}
    for c in data["mcells"]:
        mrows[(c["lane"], c["name"], c["kind"])] = mrows.get((c["lane"], c["name"], c["kind"]), 0) + 1
    have_js = {k[1] for k in mrows if k[0] == "js"}
    for n, e in data["table"].items():
        for lane in data["lanes"]:
            for k in e["kinds"][lane]:
                if (lane, n, k) not in mrows:
                    add(n[0], f"L5: an admitted kind has no cell ({k})", f"{key_string(n)} [{lane}]")
            if e["callable"] and e["kinds"][lane] and (lane, n, "call") not in mrows and "call" not in e["kinds"][lane]:
                add(n[0], "L5: a callable entry that does not admit call has no call cell", f"{key_string(n)} [{lane}]")
        if n[0] != "X" and n not in data["cpy"]:
            add(n[0], "table ⊆ CPython: a table entry is not a CPython name", key_string(n))
    for n in data["cpy"]:
        if n not in have_js:
            add(n[0], "L5: a CPython name has no js cell", key_string(n))
    mids = {c["id"] for c in data["mcells"]}
    oids: dict[str, int] = {}
    for c in data["ocells"]:
        oids[c["id"]] = oids.get(c["id"], 0) + 1
    for i in sorted(mids - set(oids)):
        add(i.split(":")[0], "L5: a manifest cell was not observed", i)
    for i in sorted(set(oids) - mids):
        add(i.split(":")[0], "L5: an observed cell is not in the manifest", i)
    for i in sorted(i for i, k in oids.items() if k > 1):
        add(i.split(":")[0], "L5: a cell was observed twice", i)
    total = 0
    for (why, axis), items in sorted(classes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        total += len(items)
        print(f"{len(items):7d}  axis {axis}  {why}")
        for x in items[:show]:
            print(f"             {x}")
    print(f"explain (PREDICTION only; `lake build` is the judge): {total} predicted rejections in {len(classes)} "
          f"classes; {len(data['table'])} table entries, {len(data['cpy'])} CPython names, {len(data['mcells'])} "
          f"manifest cells, {len(data['ocells'])} observed cells")
    return 0


# Mutants of the CHECKER (`chunkOK` and what it calls, verification/LincAdmission.lean). The checker is trusted for
# nothing: `Linc.world_sound` proves that it implies the statements. So each weakening must make LincAdmission.lean
# FAIL TO COMPILE (the soundness proof, or a false world of the checker, no longer goes through).
CHECKER_MUTANTS = [
    ("entry_name", "Nat.beq e.name r.name && Nat.beq e.dom r.dom && (decide (a = .X) || r.cpy)",
     "Nat.beq e.dom r.dom && (decide (a = .X) || r.cpy)", "an entry may carry another name"),
    ("entry_cpython", "Nat.beq e.dom r.dom && (decide (a = .X) || r.cpy) && entryOwedRow L r.rows e",
     "Nat.beq e.dom r.dom && entryOwedRow L r.rows e", "a table entry need not be CPython's"),
    ("entry_owed", "(decide (a = .X) || r.cpy) && entryOwedRow L r.rows e", "(decide (a = .X) || r.cpy)",
     "a table entry is owed no cell"),
    ("cpy_owed", "  (!r.cpy || rowHasAny r.rows .js) &&\n", "", "a CPython name is owed no js cell"),
    ("mrow_name", "  r.rows.all (fun m => Nat.beq m.name r.name && Nat.beq m.dom r.dom) &&\n", "",
     "a manifest row may carry another name"),
    ("cell_name", "r.cells.all (fun c => Nat.beq c.name r.name && Nat.beq c.dom r.dom &&\n    c.parts.all",
     "r.cells.all (fun c =>\n    c.parts.all", "a cell may carry another name"),
    ("parts", "Nat.beq c.dom r.dom &&\n    c.parts.all (partOKd (routeOf (r.admits c.lane c.kind) r.cpy c.lane ⟨a, o, r.name, r.dom⟩) c.lane\n      ⟨a, o, r.name, r.dom⟩)) &&",
     "Nat.beq c.dom r.dom) &&", "the parts are not checked (L4, L7)"),
    ("summary", "      ⟨a, o, r.name, r.dom⟩)) &&\n  decide (r.cells.map Cell.summary = r.rows)", "      ⟨a, o, r.name, r.dom⟩))",
     "the cells need not be the manifest rows (L5)"),
    ("unsorted", "  (match sortedFrom ch.lo ch.codes with\n   | some h => Nat.beq h ch.hi\n   | none => false) &&\n  ch.rows.all",
     "  ch.rows.all", "the names of a chunk need not be in order"),
    ("nonstrict", "| lo, x :: xs => if Nat.blt lo x then sortedFrom x xs else none",
     "| lo, x :: xs => if Nat.ble lo x then sortedFrom x xs else none", "equal neighbours pass the order check"),
    ("unlinked", "| b, c :: W => if Nat.ble b c.lo then linkedTo c.hi W else none",
     "| b, c :: W => if Nat.ble 0 c.lo then linkedTo c.hi W else none", "the chunk order is not checked"),
    ("call_owed", "    (!e.callable || (e.kindsOn ℓ).isEmpty || rowHas ms ℓ .call))", "    true)",
     "a callable entry is owed no CALL cell"),
    ("kind_owed", "    (e.kindsOn ℓ).all (fun k => rowHas ms ℓ k) &&\n    (!e.callable", "    (!e.callable",
     "an admitted kind is owed no cell"),
    ("empty_row", "  ms.any (fun m => decide (m.lane = ℓ) && decide (m.kind = k) && Nat.ble 1 m.cells)",
     "  ms.any (fun m => decide (m.lane = ℓ) && decide (m.kind = k))", "a manifest row with zero cells counts"),
    ("kind_blind", "  | some e => (e.kindsOn ℓ).contains k\n  | none => false\n\ndef rowHas",
     "  | some e => !(e.kindsOn ℓ).isEmpty\n  | none => false\n\ndef rowHas", "the row's admission forgets the kind"),
    ("part_l7", "  decide (shipped p.head = shows ℓ d) && (faithful p || isRefusal ℓ (keyOf n) p.head)\n\ntheorem partOK_eq",
     "  decide (shipped p.head = shows ℓ d)\n\ntheorem partOK_eq", "a part need not be exact or refused (L7)"),
]


def cmd_selftest_checker(only: list[str]) -> int:
    src = (VERIF / "LincAdmission.lean").read_text(encoding="utf-8")
    bad = []
    with tempfile.TemporaryDirectory() as td:
        pkg = Path(td)
        shutil.copy(VERIF / "lean-toolchain", pkg)
        (pkg / "lakefile.toml").write_text(
            'name = "LincMutants"\ndefaultTargets = ["LincAdmission"]\nleanOptions = { maxHeartbeats = 60000 }\n'
            '[[lean_lib]]\nname = "LincAdmission"\n', encoding="utf-8")

        def build(text: str) -> tuple[int, str]:
            (pkg / "LincAdmission.lean").write_text(text, encoding="utf-8", newline="\n")
            p = subprocess.run(["lake", "build", "LincAdmission"], cwd=pkg, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800)
            return p.returncode, p.stdout + p.stderr

        rc, out = build(src)
        print(f"selftest-checker: pristine: rc={rc}")
        if rc != 0:
            print(out[-3000:])
            bad.append("the pristine LincAdmission.lean does not build")
        for name, old, new, what in CHECKER_MUTANTS:
            if only and name not in only:
                continue
            if src.count(old) != 1:
                bad.append(f"{name}: the mutated text occurs {src.count(old)} times in LincAdmission.lean (expected 1)")
                continue
            rc, out = build(src.replace(old, new))
            errs = [ln for ln in out.splitlines() if "error" in ln][:1]
            print(f"selftest-checker: {name}: rc={rc} ({'RED' if rc else 'GREEN'}) {what}")
            for ln in errs:
                print("    " + ln[:160])
            if rc == 0:
                bad.append(f"{name}: the weakened checker still builds")
    for x in bad:
        print("selftest-checker FAILED: " + x)
    print("selftest-checker: " + ("FAILED" if bad else "OK: pristine GREEN, every weakened checker RED"))
    return 1 if bad else 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--selftest-lean", action="store_true")
    g.add_argument("--selftest-checker", action="store_true")
    g.add_argument("--explain", action="store_true")
    ap.add_argument("--fixture", action="store_true", help="use verification/linc_fixture even when real inputs exist")
    ap.add_argument("--inclusion")
    ap.add_argument("--cpython-names", dest="cpython_names")
    ap.add_argument("--manifest")
    ap.add_argument("--observed")
    ap.add_argument("--out", default=str(VERIF))
    ap.add_argument("--show", type=int, default=2, help="--explain: examples per class")
    ap.add_argument("--fault", action="append", default=[], help="--selftest-lean / --selftest-checker: only these")
    args = ap.parse_args()
    if args.selftest_checker:
        return cmd_selftest_checker(args.fault)
    try:
        paths, source = pick_inputs(args)
        raw = {k: json.loads(Path(p).read_text(encoding="utf-8")) for k, p in paths.items()}
        data = parse_inputs(raw)
        if args.explain:
            return cmd_explain(data, args.show)
        if args.selftest_lean:
            return cmd_selftest_lean(raw, source, args.fault)
        files = render(data, source)
        out = Path(args.out)
        if args.write:
            write_files(files, out)
            if out.resolve() == VERIF.resolve() and not set_lakefile_roots(out, roots_line(files)):
                print("gen_linc_lean: lakefile.toml has no LincObserved roots marker", file=sys.stderr)
                return 1
            nb = len([f for f in files if f.startswith("LincObserved") and f != "LincObserved.lean"])
            print(f"gen_linc_lean: wrote {len(files)} files to {out} from {source}: "
                  f"{len(data['table'])} table entries, {len(data['cpy'])} CPython names, "
                  f"{len(data['mcells'])} manifest cells, {len(data['ocells'])} observed cells, {nb} part file(s)")
            return 0
        bad = check_controls(raw, source)
        bad += compare(files, out)
        if out.resolve() == VERIF.resolve() and lakefile_roots(out) != roots_line(files):
            bad.append("lakefile.toml: the LincObserved roots line is not " + roots_line(files))
        for x in bad:
            print("gen_linc_lean --check FAILED: " + x)
        print("gen_linc_lean --check: " + ("FAILED" if bad else
              f"OK ({len(files)} files byte-equal to the regeneration from {source}; paired controls RED)"))
        return 1 if bad else 0
    except SchemaError as e:
        print(f"gen_linc_lean: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
