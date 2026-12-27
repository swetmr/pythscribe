#!/usr/bin/env python3
"""linc_real_inputs -- the builder's ACTUAL LINC files, as the four inputs of scripts/gen_linc_lean.py.

The builder (branch cloud/linc-rt, plans/LINC_V1_status.md) does not write the schema of plans/LINC_LEAN_status.md.
It writes:
  admission/inclusion.json        {"A": {module: [names]}, "B": [...], "B_value_refused": [...], "T": {owner: [names]},
                                   "K": [...], "M": [...], "M_extra": [...], "D": {...}, "dir_refused": [...], ...}
  admission/cpython_names.json    {"modules": {m: {"dir", "callables", ...}}, "owners": {o: {"names", "callables"}},
                                   "builtins": {...}, "module_type_dir": [...], "platform_variant": {...}}
  tests/differential/generators/linc.py    the sweep GENERATOR (DIFFKIT cases; no run needed to list them)
  DIFFKIT results files           `diffkit run --gen .../linc.py --out R.json` (schema diffkit.results/1): per
                                   (case, lane) the RAW observations `cpython` and `got`
This script turns them into `inclusion.json`, `cpython_names.json`, `manifest.json` (linc-manifest/1) and
`observed.json` (linc-observed/1) in --out, for `gen_linc_lean.py --inclusion ... --cpython-names ... --manifest ...
--observed ...`.

IT IS NOT A JUDGE. It never reads a pin, a verdict or an expectation, and never compares a head observation with
CPython's. The head is classified from what the head DID (plans/LINC_LEAN_status.md "Rules for the builder"):
  * `got.kind` is `value` / `raise` with `proc = ok`: the program RAN. If the value is the pair
    `("<refused>", message)` that the sweep's `linc_obs` / `linc_exc` helpers return when they catch
    `PythscribeRefused`, the head is `run_refused` with key = the message up to the first ": ". Otherwise it is
    `ran compiled` with obs = the canonical json of `got`.
  * `got` is a harness failure whose first error line is `error: LINC:...`: `compile_refused`, key = that token.
  * anything else: `other`.
The manifest is written from the GENERATOR's case list alone (every case, every lane it names), never from a results
file.

THE MAPPING BELOW IS A PROPOSAL (the builder's table has no observation kinds; the Lean unit is (name, lane, kind)).
It is the part of this script a reviewer must read:
  * lanes: DIFFKIT's `compile` and `run` lanes are both the Lean lane `js`; the DIFFKIT lane is in the cell id.
  * a table entry of axis A, B or T admits, on `js`: read, presence, object, and call when CPython's object is
    callable (`callables` of cpython_names.json). A `B_value_refused` builtin admits call ONLY, and its value read is
    the complement name with domain `value` (key `LINC:B:builtins.<n>#value`).
  * `dir_refused` lists the T owners whose `dir()` refuses with key `LINC:T:<owner>.__dir__`. Every OTHER owner's
    `dir()` is CPython's list: a presence-only entry (T, owner, `__dir__`), unless `__dir__` is a table entry already.
  * an instance of a `T_genclass` class (a standard-library class the runtime implements as a generator) is the owner
    `instance:<m>.<C>`: CPython's names are the class row's (`type:<m>.<C>`), the admitted ones are those the
    `generator` row admits (without this the owner has no CPython names here, and every refusal of it is a
    predicted L4 rejection).
  * a table entry of axis M (`M` and `M_extra`) admits read and object. A table entry of axis K admits base.
  * CPython's names: axis A = dir(m) ∪ dir(ModuleType) ∪ platform_variant[m]; axis B = dir(builtins) ∪
    platform_variant minus the module globals; axis T = the owner's names ∪ platform_variant; axis K = the classes of
    the table's modules that the table admits on axis A, non-exceptions (the sweep's K surface) ∪ the table's K;
    axis M = `sys.stdlib_module_names` of the interpreter running this script (NOT in cpython_names.json: flagged).
  * axis D is two inverted lists: every `refused_defs` / `refused_attrs` name is a complement name of owner `def` /
    `attr`; axis D and axis X (empty) contribute no entry. The `XC` cells (`o.__class__` lowered to
    `type(o)`) are cells of the name (X, -, attr-read:__class__), kind construct.
  * the observation kind of a cell, from the generator's path id (the last field of the case id):
      read       P1 P1p P2 P2c P3 P14 P6s S1 S1a S6 S6s S6fn S6later S6prior S1v E1 E2, S0 on axis A
      presence   P4 P5 P5in P13 P13in
      object     P7 P11 O.type O.typed O.typeis O.repr O.str O.fmt O.name O.is O.isdict
      call       C0 C1.* C2.* C3.* CT.* (the result type of a call) S1c S1k (a static call, positional / with a
                 keyword) PM (a method call) N (next())
      base       P0 P8 P9 P10 S0 KS1-KS3 KI1-KI9 KB1-KB6 (axis K)
      define     S1 of `D:def:<name>` (the name (D, def, <name>), key `LINC:D:def.<name>`); S1 of `D:attr:<name>` is
                 a READ of the name (D, attr, <name>)
      construct  XC
    (`host:` and `stored:` prefixes mark a name CPython's type does not have; `nostamp:`, `bound:`, `nodoc:`, `sub:`
    mark a variant of the probe value. None changes the kind.)
Exit codes: 0 written; 2 usage / schema error.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import os
import sys
from pathlib import Path

KIND_OF = {"P1": "read", "P1p": "read", "P2": "read", "P2c": "read", "P3": "read", "P14": "read", "P6s": "read",
           "S1": "read", "S1a": "read", "S6": "read", "S6s": "read", "S1v": "read", "E1": "read", "E2": "read",
           "P4": "presence", "P5": "presence", "P5in": "presence", "P13": "presence", "P13in": "presence",
           "P7": "object", "P11": "object", "O.type": "object", "O.repr": "object", "O.is": "object",
           "O.fmt": "object", "O.name": "object", "O.str": "object", "O.typed": "object", "O.isdict": "object",
           "O.typeis": "object", "S6fn": "read", "S6later": "read", "S6prior": "read",
           "P4b": "presence", "P4i": "presence", "P2u": "read", "P2g": "read",
           "C0": "call", "P0": "base", "P8": "base", "P9": "base", "P10": "base", "S0": "base", "XC": "construct"}
REFUSED = "<refused>"
STDOUT_SUFFIX = "#stdout"


class Bad(Exception):
    pass


STAR_CROSSING = ("S6prior", "S6later", "S6fn")   # the generator's star-import-crossing-a-binding cells
STAR_SETS: dict = {}   # module -> CPython's `from m import *` set (cpython_names.json modules[m].star)
PROBE_READ: dict = {}   # owner -> the name its unbuildable probe expression reads (filled by probe_reads)


def probe_reads(table: dict, names: dict) -> dict:
    """For every T_unbuildable owner: the first module attribute off the table its probe expression names, else the
    first builtin off the table (exactly the generator's order). Owners with neither (a dict view: #543) get none."""
    out = {}
    bdir = set(names["builtins"]["dir"])
    for o in table.get("T_unbuildable", ()):
        row = names["owners"].get(o)
        if row is None:
            continue
        expr = row["expr"]
        for m, a in re.findall(r"\b([a-z]+)\.([A-Za-z_]\w*)", expr):
            if m in names["modules"] and a not in table["A"].get(m, ()):
                out[o] = {"axis": "A", "owner": m, "name": a, "domain": ""}
                break
        else:
            for w in re.findall(r"(?<![.\w'])([A-Za-z_]\w*)", expr):
                if w in bdir and w not in table["B"]:
                    out[o] = {"axis": "B", "owner": "builtins", "name": w, "domain": ""}
                    break
    return out


def cell_of(cid: str) -> tuple[dict, str]:
    """(name, kind) of a sweep case id `<axis>:<owner>:<name>:<path id>` (the id spelling of verdicts.py::entry)."""
    parts = cid.split(":")
    if len(parts) < 4 or parts[0] not in ("A", "T", "B", "K", "M", "D"):
        raise Bad(f"case id {cid!r}: not <axis>:<owner>:<name>:<path>")
    axis, owner, name = parts[0], parts[1], parts[2]
    pid = ":".join(parts[3:])
    if pid.startswith(("host:", "stored:", "nostamp:", "bound:", "nodoc:", "sub:", "sib:", "rep:")):
        pid = pid.split(":", 1)[1]
    if axis == "T" and owner.startswith("type_"):   # the generator's id spelling of an owner `type:<T>`
        owner = "type:" + owner[5:]
    if axis == "T" and owner.startswith("instance_"):   # ... and of an owner `instance:<m>.<C>`
        owner = "instance:" + owner[9:]
    if axis == "D":   # `D:def:<name>:S1` / `D:attr:<name>:S1`: a class-body dunder definition / attribute write
        if pid != "S1" or owner not in ("def", "attr"):
            raise Bad(f"case id {cid!r}: unknown axis-D cell")
        return {"axis": "D", "owner": owner, "name": name, "domain": ""}, ("define" if owner == "def" else "read")
    # (lincint: `S1k` is the keyword-call form of the static call cell `S1c`, added by the run-time session after
    # this adapter's last run; `C1.z<i>` -- the complex arguments of `cmath` -- is already a `C1.` id)
    if pid.startswith(("C1.", "C2.", "C3.", "CT.", "CA.")) or pid in ("S1c", "S1k", "PM", "N"):
        kind = "call"
    elif axis == "K" and (pid[:2] in ("KS", "KI", "KB")) and pid[2:].isdigit():
        kind = "base"
    elif axis == "A" and (pid == "S0" or pid.startswith("X2.")):   # `X2.<m>`: a module read after another module's
        kind = "read"
    else:
        kind = KIND_OF.get(pid)
    if kind is None:
        raise Bad(f"case id {cid!r}: unknown path id {pid!r}")
    if pid == "XC":
        return {"axis": "X", "owner": "-", "name": "attr-read:__class__", "domain": ""}, kind
    if axis == "T" and name == "__probe__" and pid == "S0":
        # an owner whose probe VALUE cannot be built: the cell observes the READ of the off-table name its
        # expression names (the generator's own rule, tests/differential/generators/linc.py::unbuildable_cases),
        # decided from the expression and the table alone -- never from the head observation
        read = PROBE_READ.get(owner)
        if read is not None:
            return read, "read"
    if axis == "A" and pid in STAR_CROSSING and name in STAR_SETS.get(owner, ()):
        # the cell binds `name` in the module AND star-imports it from `owner`: the read is the domain `star` of the
        # name (decided from the path and CPython's star set, never from the head)
        return {"axis": axis, "owner": owner, "name": name, "domain": "star"}, kind
    return {"axis": axis, "owner": owner, "name": name, "domain": "value" if pid == "S1v" else ""}, kind


def canon(o: dict) -> str:
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _pair_message(e) -> str | None:
    if not isinstance(e, list) or len(e) != 2 or any(x.get("t") != "builtins.str" for x in e) \
            or ast.literal_eval(e[0]["r"]) != REFUSED:
        return None
    return ast.literal_eval(e[1]["r"])


def refused_pair(o: dict) -> str | None:
    """The message, when the observed VALUE is the pair `("<refused>", message)` of the sweep's helpers."""
    if o.get("kind") != "value" or o.get("type") != "builtins.tuple" or not isinstance(o.get("deep"), str):
        return None
    try:
        d = json.loads(o["deep"])
        e = d.get("e")
        if d.get("t") != "builtins.tuple" or not isinstance(e, list) or len(e) != 2:
            return None
        if all(x.get("t") == "builtins.tuple" for x in e):
            # the `X2` cells read the refused name TWICE: a pair of refusal pairs with one message is that refusal
            msgs = {_pair_message(x.get("e")) for x in e}
            return msgs.pop() if len(msgs) == 1 and None not in msgs else None
        return _pair_message(e)
    except (ValueError, SyntaxError, AttributeError, TypeError):
        return None


def head_of(got: dict) -> dict:
    if got.get("kind") in ("value", "raise"):
        if got.get("proc") != "ok":
            return {"outcome": "other", "detail": f"ran, process {got.get('proc')!r}"}
        msg = refused_pair(got)
        if msg is not None:
            return {"outcome": "run_refused", "key": msg.split(": ")[0]}
        return {"outcome": "ran", "via": "compiled", "obs": canon(got)}
    detail = got.get("detail")
    if isinstance(detail, str):
        # `<stage> rc=<n>: <first error line>`
        line = detail.split(": ", 1)[1] if ": " in detail else ""
        if detail.startswith("pyths ") and line.startswith("error: LINC:"):
            return {"outcome": "compile_refused", "key": line[len("error: "):].split(": ")[0]}
        return {"outcome": "other", "detail": detail[:200]}
    return {"outcome": "other", "detail": canon(got)[:200]}


def table_and_names(table: dict, names: dict) -> tuple[dict, dict]:
    entries, cpy = [], []
    full = ["read", "presence", "object"]

    def entry(axis, owner, name, callable_, kinds, domains=()):
        entries.append({"axis": axis, "owner": owner, "name": name, "callable": bool(callable_),
                        "lanes": {"js": kinds}, "refused_domains": list(domains)})

    variant = names.get("platform_variant", {})
    for m, ns in sorted(table.get("A", {}).items()):
        row = names["modules"][m]
        call = set(row["callables"])
        for n in ns:
            entry("A", m, n, n in call, full + (["call"] if n in call else []))
    for m, row in sorted(names["modules"].items()):
        for n in sorted(set(row["dir"]) | set(names["module_type_dir"]) | set(variant.get(m, ()))
                        | set(table.get("A", {}).get(m, ()))):
            cpy.append({"axis": "A", "owner": m, "name": n})
        # the compile tier's decision `#star` (crates/pyths_codegen_js/src/linc.rs, linc2): `from m import *` that
        # rebinds a name the module also binds is refused; each name of m's CPython star set has that refused domain
        for n in sorted(set(row.get("star", ()))):
            cpy.append({"axis": "A", "owner": m, "name": n, "domain": "star"})
    b = names["builtins"]
    bcall = set(b["callables"])
    value_refused = set(table.get("B_value_refused", ()))
    for n in table.get("B", ()):
        if n in value_refused:
            entry("B", "builtins", n, True, ["call"], ["value"])
        else:
            entry("B", "builtins", n, n in bcall, full + (["call"] if n in bcall else []))
    for n in sorted((set(b["dir"]) | set(variant.get("builtins", ())) | set(table.get("B", ())))
                    - set(b["module_globals"])):
        cpy.append({"axis": "B", "owner": "builtins", "name": n})
    for o, ns in sorted(table.get("T", {}).items()):
        call = set(names["owners"][o]["callables"]) if o in names["owners"] else set()
        for n in ns:
            entry("T", o, n, n in call, full + (["call"] if n in call else []))
    # `dir_refused` lists the owners whose dir() refuses (key `LINC:T:<owner>.__dir__`); every other owner's dir()
    # is CPython's list: a presence-only entry for `__dir__`, unless `__dir__` is a table entry already
    dir_refused = set(table.get("dir_refused", ()))
    for o in sorted(names["owners"]):
        if o not in dir_refused and "__dir__" not in table.get("T", {}).get(o, ()):
            entry("T", o, "__dir__", "__dir__" in names["owners"][o]["callables"], ["presence"])
    for o, row in sorted(names["owners"].items()):
        for n in sorted(set(row["names"]) | set(variant.get("T:" + o, ())) | set(table.get("T", {}).get(o, ()))):
            cpy.append({"axis": "T", "owner": o, "name": n})
    # an INSTANCE of a standard-library class the runtime implements as a generator (`T_genclass`) is governed as the
    # owner `instance:<m>.<C>`: its CPython names are the names of the class's row (`type:<m>.<C>`, what the runtime
    # asks), and it admits the ones the `generator` row admits (the generator protocol answers them). Every other
    # name of the class refuses with `LINC:T:instance:<m>.<C>.<name>`.
    gen_adm = set(table.get("T", {}).get("generator", ()))
    for qual in sorted(table.get("T_genclass", ())):
        row = names["owners"].get("type:" + qual)
        if row is None:
            continue
        o = "instance:" + qual
        for n in sorted(row["names"]):
            cpy.append({"axis": "T", "owner": o, "name": n})
            if n in gen_adm:
                entry("T", o, n, n in set(row["callables"]), full + (["call"] if n in set(row["callables"]) else []))
    mods = list(table.get("M", ())) + [m for m in table.get("M_extra", ()) if m not in table.get("M", ())]
    for m in mods:
        entry("M", "-", m, False, ["read", "object"])
    for m in sorted(set(sys.stdlib_module_names) | set(mods)):
        cpy.append({"axis": "M", "owner": "-", "name": m})
    ksurface = set(table.get("K", ()))
    for m in table.get("M", ()):
        row = names["modules"].get(m)
        if row:
            ksurface |= {f"{m}.{c}" for c in row["classes"]
                         if c not in row["exceptions"] and c in table.get("A", {}).get(m, ())}
    for k in table.get("K", ()):
        entry("K", "-", k, False, ["base"])
    for k in sorted(ksurface):
        cpy.append({"axis": "K", "owner": "-", "name": k})
    # axis D is two INVERTED lists: every listed name is refused (a complement name); nothing is admitted
    for owner, key in (("def", "refused_defs"), ("attr", "refused_attrs")):
        for n in sorted(table.get("D", {}).get(key, ())):
            cpy.append({"axis": "D", "owner": owner, "name": n})
    return {"entries": entries}, {"names": cpy}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="a checkout of the builder's branch (its admission/ and its generator)")
    ap.add_argument("--results", nargs="+", required=True, help="DIFFKIT results files of the sweep")
    ap.add_argument("--cells", default="dyn,static,obj,call", help="the generator shards of the run (LINC_CELLS)")
    ap.add_argument("--owners", default="", help="LINC_OWNERS of the run, when the run was a shard of a shard")
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--binary-sha256", default="")
    a = ap.parse_args()
    repo = Path(a.repo).resolve()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        table = json.loads((repo / "admission" / "inclusion.json").read_text(encoding="utf-8"))
        names = json.loads((repo / "admission" / "cpython_names.json").read_text(encoding="utf-8"))
        PROBE_READ.update(probe_reads(table, names))
        STAR_SETS.update({m: set(r.get("star", ())) for m, r in names["modules"].items()})
        inc, cn = table_and_names(table, names)
        # the manifest: from the GENERATOR alone
        os.environ["LINC_CELLS"] = a.cells
        if a.owners:
            os.environ["LINC_OWNERS"] = a.owners
        # the builder's checkout: its toolkit loads its generator (imported as `core`, as diffkit/__main__.py does)
        sys.path.insert(0, str(repo / "tests" / "differential" / "diffkit"))
        import core  # noqa: E402
        _, cases = core.load_generator(repo / "tests" / "differential" / "generators" / "linc.py")
        mcells = []
        for c in cases:
            n, k = cell_of(c.id)
            for lane in c.lanes:
                mcells.append({"id": f"{c.id}|{lane}", "lane": "js", "name": n, "kind": k})
        ocells = []
        for path in a.results:
            for (cid, lane), r in core.load_results(path).items():
                if cid.endswith(STDOUT_SUFFIX):
                    continue
                n, k = cell_of(cid)
                ocells.append({"id": f"{cid}|{lane}", "lane": "js", "name": n, "kind": k, "head": head_of(r["got"]),
                               "cpython": {"obs": canon(r["cpython"])}})
    except Bad as e:
        print(f"linc_real_inputs: {e}", file=sys.stderr)
        return 2

    def w(name, obj):
        (out / name).write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8",
                                newline="\n")

    w("inclusion.json", inc)
    w("cpython_names.json", cn)
    w("manifest.json", {"schema": "linc-manifest/1", "lanes": ["js"], "cells": mcells})
    w("observed.json", {"schema": "linc-observed/1",
                        "run": {"id": a.run_id or "-", "binary_sha256": a.binary_sha256 or "-",
                                "cpython": names.get("python", "-"), "runtime_sha256": "-"},
                        "cells": ocells})
    shapes: dict[str, int] = {}
    for c in ocells:
        shapes[c["head"]["outcome"]] = shapes.get(c["head"]["outcome"], 0) + 1
    print(f"linc_real_inputs: {len(inc['entries'])} table entries, {len(cn['names'])} CPython names, "
          f"{len(mcells)} manifest cells, {len(ocells)} observed cells; heads: "
          + ", ".join(f"{k}={v}" for k, v in sorted(shapes.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
