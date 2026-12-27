"""Lean-side observation for the V-L3 / V-L4 checks of `test_e11_lean.py` (the Lean leg): everything here asks LEAN (the
elaborator, the kernel and the whole-tree axiom gate `verification/AxiomGate.lean`), never the source text.

Every process is started through the command authority `lean_commands.py` (the platform's exe suffix; Python by
the interpreter).

  * `toolchain()`      the pinned `lean`, the two B1/B2 host modules compiled from their current source (once per
                       session), and the project build for everything else (refused when stale).
  * `compile(...)`     compiles module texts (a planted mutant of a host module, or a reference module) to `.olean`s in
                       a scratch directory that is put FIRST on `LEAN_PATH`, so a mutant shadows the built module.
  * `axiomgate(...)`   runs the built gate exe (or another authority `Cmd`) over a module set (kernel replay, footprint within the pinned trio, no
                       declared axiom, no `unsafe`, imports within the covered set).
  * `kernel_dump(...)` the kernel `Expr` of every constant under the B1/B2 namespaces, binder names and `mdata`
                       erased (the dump of `verification/spec_lean_drift_utf8.py`, re-targeted at two namespaces and
                       extended with each inductive's constructor list).
  * `reference_modules()` LEAN_B1_B2.md's Lean blocks as two modules Lean elaborates (RefB1 / RefB2), with the
                       pinned amendments (`AMENDED`) in place of the spec text the proved modules legitimately differ
                       from or that the spec leaves to wave 2.
"""
from __future__ import annotations

import functools
import hashlib
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import lean_commands as LC

REPO = LC.REPO
VERIF = LC.VERIF
SPEC_MD = REPO / "specs" / "23-09-26-lib-data-engine-spine" / "LEAN_B1_B2.md"
HOSTS = ("JsWasmMirror", "C2TypeRepr")  # the B1 host and the B2 host (namespace == module name)
REF_OF = {"JsWasmMirror": "RefB1", "C2TypeRepr": "RefB2"}


def elan_bin() -> str | None:
    return LC.tool("elan")


def gate_exe() -> Path:
    """The axiom gate exe `lake build` writes (`axiomgate.exe` on Windows)."""
    return LC.built_exe("axiomgate")


def prerequisites_missing() -> list[str]:
    """What the Lean leg lacks to observe Lean (empty = ready). The Lean leg treats any entry as RED, never a skip."""
    out = []
    if elan_bin() is None:
        out.append("elan (verification/lean-toolchain) is not on PATH or in ~/.elan/bin")
    if not gate_exe().is_file():
        out.append(f"no `lake build` of verification/: {gate_exe()} is missing")
    return out


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 1800):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


BUILD_LIB = VERIF / ".lake" / "build" / "lib" / "lean"
# An explicit worker-thread stack (16 MB, twice glibc's default): Lean's default is sized from the hard stack limit,
# which is unlimited here, and that reservation is refused under the registry child's 4 GB RLIMIT_DATA cap ("failed
# to create thread"); 64 MB still fails there for the dump (which imports `Lean`, so more threads).
LEAN_FLAGS = ("--tstack=16384",)


@dataclass(frozen=True)
class Toolchain:
    lean: LC.Cmd
    lean_path: str  # the two host modules compiled here from source, the project build, the toolchain's library
    sysroot: str
    gate: LC.Cmd  # the built axiomgate exe


def stale_build() -> list[str]:
    """Each project build product the checks take as given (the hosts' imports, the gate exe) that is missing or
    older than its source. `lake` is not run here: it cannot start under the registry child's RLIMIT_DATA cap (it
    reserves more than 6 GB of address space), so the build is the Lean gate's (`lake build`) and is refused stale."""
    deps = {m for h in HOSTS for m in project_imports(h)} - set(HOSTS)
    pairs = [(VERIF / f"{m}.lean", BUILD_LIB / f"{m}.olean") for m in sorted(deps)]
    pairs.append((VERIF / "AxiomGate.lean", gate_exe()))
    return [str(out) for src, out in pairs if not out.exists() or out.stat().st_mtime < src.stat().st_mtime]


_SESSION_DIRS: list[tempfile.TemporaryDirectory] = []


@functools.cache
def toolchain() -> Toolchain:
    """The pinned `lean` (elan resolves verification/lean-toolchain), and the two B1/B2 host modules compiled HERE
    from their current source (the object of both checks is never a possibly stale `.olean`)."""
    missing = prerequisites_missing()
    assert not missing, f"the Lean leg REQUIRES Lean (a missing prerequisite is RED, never a skip): {missing}"
    q = run(LC.native(elan_bin())("which", "lean"), VERIF)
    assert q.returncode == 0, q.stderr
    lean = LC.native(q.stdout.strip())
    sysroot = str(Path(lean.argv[0]).resolve().parent.parent)
    stale = stale_build()
    assert not stale, f"the Lean build is missing or stale (run `lake build` in verification/): {stale}"
    hosts = tempfile.TemporaryDirectory(prefix="e11lean_hosts_")
    _SESSION_DIRS.append(hosts)
    base = f"{BUILD_LIB}{os.pathsep}{Path(sysroot) / 'lib' / 'lean'}"
    env = dict(os.environ, LEAN_PATH=f"{hosts.name}{os.pathsep}{base}", LEAN_SYSROOT=sysroot)
    for mod in HOSTS:
        r = run(lean(*LEAN_FLAGS, "-R", str(VERIF), str(VERIF / f"{mod}.lean"), "-o", str(Path(hosts.name) / f"{mod}.olean")),
                VERIF, env=env)
        assert r.returncode == 0, f"{mod} does not compile:\n{r.stdout[-2500:]}\n{r.stderr[-1000:]}"
    return Toolchain(lean, f"{hosts.name}{os.pathsep}{base}", sysroot, LC.native(gate_exe()))


def lean_env(olean_dir: Path | None) -> dict[str, str]:
    tc = toolchain()
    path = tc.lean_path if olean_dir is None else f"{olean_dir}{os.pathsep}{tc.lean_path}"
    return dict(os.environ, LEAN_PATH=path, LEAN_SYSROOT=tc.sysroot, LEAN_ABORT_ON_PANIC="1")


def compile(texts: dict[str, str], work: Path) -> Path:
    """Compile `{module: source}` (in the given order) to `<work>/olean/<module>.olean`; returns that directory.
    A compile failure is an AssertionError naming the module (a mutant that does not build is not a verdict of
    the check under test, so callers plant only faults that compile)."""
    src_dir, olean_dir = work / "src", work / "olean"
    src_dir.mkdir(parents=True, exist_ok=True)
    olean_dir.mkdir(parents=True, exist_ok=True)
    for mod, text in texts.items():
        f = src_dir / f"{mod}.lean"
        f.write_text(text, encoding="utf-8")
        r = run(toolchain().lean(*LEAN_FLAGS, "-R", str(src_dir), str(f), "-o", str(olean_dir / f"{mod}.olean")), VERIF,
                env=lean_env(olean_dir))
        if r.returncode != 0:
            raise CompileError(f"{mod} does not compile:\n{r.stdout[-2500:]}\n{r.stderr[-1000:]}")
    return olean_dir


class CompileError(Exception):
    pass


def host_source(mod: str) -> str:
    return (VERIF / f"{mod}.lean").read_text(encoding="utf-8")


def project_imports(mod: str) -> list[str]:
    """The project modules `mod` imports, transitively, dependencies first, `mod` last (the gate's covered set
    must contain them: it refuses an import outside Init and the covered set, so a wrong derivation is RED)."""
    out: list[str] = []

    def visit(m: str) -> None:
        if m in out:
            return
        f = VERIF / f"{m}.lean"
        for dep in re.findall(r"^import\s+(\S+)", f.read_text(encoding="utf-8"), flags=re.M):
            if (VERIF / f"{dep}.lean").exists():
                visit(dep)
        out.append(m)

    visit(mod)
    return out


def axiomgate(mods: list[str], olean_dir: Path | None = None, exe: LC.Cmd | None = None) -> tuple[int, str, str]:
    """The gate's verdict on `mods`: the built exe, or `exe` (another authority command, e.g. a planted stub)."""
    r = run((exe or toolchain().gate)(*mods), VERIF, env=lean_env(olean_dir))
    return r.returncode, r.stdout, r.stderr


# ------------------------------------------------------------------------------------------------ the kernel dump
GENERATED_COMPONENT = re.compile(r"^(_.*|match_\d.*|eq_\d+|eq_def|eq_unfold|induct|splitter|else_eq)$")

DUMP_LEAN = r"""
namespace E11Dump
open Lean
partial def erase : Expr → Expr
  | .forallE _ t b bi => .forallE .anonymous (erase t) (erase b) bi
  | .lam _ t b bi => .lam .anonymous (erase t) (erase b) bi
  | .letE _ t v b nd => .letE .anonymous (erase t) (erase v) (erase b) nd
  | .app f a => .app (erase f) (erase a)
  | .mdata _ e => erase e
  | .proj s i e => .proj s i (erase e)
  | e => e
def fmt (e : Expr) : String := (repr (erase e)).pretty 1000000000
def userOf (n : Name) : Name := (privateToUserName? n).getD n
def hosts : List Name := [`JsWasmMirror, `C2TypeRepr]
def inMod (n : Name) : Bool := hosts.any fun h => h.isPrefixOf (userOf n) && userOf n != h
def kindOf : ConstantInfo → String
  | .thmInfo _ => "thm" | .defnInfo _ => "def" | .opaqueInfo _ => "opaque" | .axiomInfo _ => "axiom"
  | .inductInfo _ => "ind" | .ctorInfo _ => "ctor" | .recInfo _ => "rec" | .quotInfo _ => "quot"
def valueOf : ConstantInfo → Option Expr
  | .defnInfo d => some d.value | .opaqueInfo o => some o.value | _ => none
/-- An inductive's "value": its parameter / index counts and its constructors, in order (a widened or narrowed
    inductive keeps its type `Type` but changes this). -/
def shapeOf : ConstantInfo → String
  | .inductInfo i => s!"params={i.numParams} indices={i.numIndices} ctors={i.ctors.map (fun c => (userOf c).toString)}"
  | .ctorInfo c => s!"cidx={c.cidx} params={c.numParams} fields={c.numFields}"
  | _ => ""
end E11Dump
open Lean E11Dump in
#eval show CoreM Unit from do
  let env ← getEnv
  let mut rows : Array (String × String) := #[]
  for (nm, ci) in env.constants.toList do
    if inMod nm then
      -- universe parameters by POSITION: a hygienic name (`u._@.<Module>._hyg.5`) carries the module's name
      let lps := ci.levelParams
      let ps := (List.range lps.length).map (fun i => Level.param (Name.mkSimple s!"u{i}"))
      let canon := fun (e : Expr) => e.instantiateLevelParams lps ps
      let val := match valueOf ci with | some v => fmt (canon v) | none => shapeOf ci
      let valRefs : Array Name := match valueOf ci with | some v => v.getUsedConstants | none => #[]
      let ctorRefs : Array Name := match ci with | .inductInfo i => i.ctors.toArray | _ => #[]
      let usesSorry := valRefs.contains ``sorryAx
      let refs := ((ci.type.getUsedConstants ++ valRefs ++ ctorRefs).filter inMod).map (fun n => (userOf n).toString)
      let refs := (refs.qsort (· < ·)).toList.eraseDups
      rows := rows.push ((userOf nm).toString,
        s!"{kindOf ci}\t{lps.length}\t{fmt (canon ci.type)}\t{val}\t{usesSorry}\t{String.intercalate "," refs}")
  let sorted := rows.qsort (fun a b => a.1 < b.1)
  for (n, r) in sorted do
    IO.println s!"E11K\t{n}\t{r}"
  IO.println s!"E11K_END\t{sorted.size}"
"""


@dataclass(frozen=True)
class Const:
    kind: str
    levels: str
    type: str
    value: str
    uses_sorry: bool
    refs: tuple[str, ...]


def kernel_dump(mods: list[str], olean_dir: Path | None, work: Path) -> dict[str, Const]:
    """`import Lean` + `mods` (built or compiled `.olean`s), then the dump: every constant under the host
    namespaces of that environment."""
    f = work / f"dump_{'_'.join(mods)}.lean"
    f.write_text("import Lean\n" + "".join(f"import {m}\n" for m in mods) + DUMP_LEAN, encoding="utf-8")
    r = run(toolchain().lean(*LEAN_FLAGS, str(f)), VERIF, env=lean_env(olean_dir))
    assert r.returncode == 0, f"kernel dump of {mods} failed:\n{r.stdout[-2500:]}\n{r.stderr[-1000:]}"
    out: dict[str, Const] = {}
    end = None
    for ln in r.stdout.splitlines():
        if ln.startswith("E11K\t"):
            parts = ln.split("\t")
            assert len(parts) == 8, ln[:300]
            _, name, kind, lp, typ, val, sor, refs = parts
            out[name] = Const(kind, lp, typ, val, sor == "true", tuple(x for x in refs.split(",") if x))
        elif ln.startswith("E11K_END\t"):
            end = int(ln.split("\t")[1])
    assert end is not None and end == len(out) and out, f"dump truncated: footer {end}, parsed {len(out)}"
    return out


def user_visible(name: str) -> bool:
    comps = name.split(".")
    return len(comps) == 2 or not all(GENERATED_COMPONENT.match(c) for c in comps[2:])


def compared_set(ref: dict[str, Const]) -> list[str]:
    """Every user-visible reference constant, and every generated one (matcher, compiled body) reachable from a
    compared constant's type, value or constructors (THE RULE of `spec_lean_drift_utf8.py`)."""
    seen = {n for n in ref if user_visible(n)}
    stack = list(seen)
    while stack:
        for r in ref[stack.pop()].refs:
            if r in ref and r not in seen:
                seen.add(r)
                stack.append(r)
    return sorted(seen)


def statement_problems(ref: dict[str, Const], proved: dict[str, Const]) -> list[str]:
    """The proved environment must elaborate every reference constant to the same kernel term: a theorem by its
    TYPE (proofs are free), a WAVE-2 definition (`:= sorry` in the spec, the shipped implementation) by its TYPE, any
    other definition by TYPE and VALUE, an inductive / constructor by type and shape."""
    problems = []
    for n in compared_set(ref):
        r, p = ref[n], proved.get(n)
        if p is None:
            problems.append(f"MISSING: {n} ({r.kind}) is not a constant of the proved modules")
            continue
        if r.kind != p.kind:
            problems.append(f"KIND: {n} is a {p.kind} in the proved modules, a {r.kind} in the spec")
            continue
        type_only = r.kind == "thm" or r.uses_sorry
        if (r.levels, r.type) != (p.levels, p.type):
            what = "THEOREM STATEMENT" if r.kind == "thm" else "TYPE"
            problems.append(f"CHANGED {what}: {n} ({r.kind}): the elaborated type differs from LEAN_B1_B2.md's")
        elif not type_only and r.value != p.value:
            problems.append(f"CHANGED VALUE: {n} ({r.kind}): the elaborated definition differs from LEAN_B1_B2.md's")
    return problems


# ------------------------------------------------------------------------------------- the spec as Lean modules
def spec_blocks() -> list[str]:
    return re.findall(r"```lean\n(.*?)```", SPEC_MD.read_text(encoding="utf-8"), flags=re.S)


def spec_by_host() -> dict[str, str]:
    """The spec's Lean text per host namespace (each block continues the namespace the last `namespace` line
    opened)."""
    out = {h: "" for h in HOSTS}
    cur = None
    for b in spec_blocks():
        m = re.search(r"^namespace\s+(\S+)", b, flags=re.M)
        if m:
            cur = m.group(1)
        assert cur in out, f"a LEAN_B1_B2.md Lean block outside the two host namespaces: {b[:80]!r}"
        out[cur] += b
    return out


def spec_theorems() -> dict[str, list[str]]:
    """Fully qualified name of every theorem LEAN_B1_B2.md states, per host."""
    return {h: [f"{h}.{t}" for t in re.findall(r"^theorem\s+(\S+)", text, flags=re.M)]
            for h, text in spec_by_host().items()}


# The declarations whose proved text the reference takes from the amendment below instead of the spec, each pinned
# (sha256 of the comment- and whitespace-normalised text) for the owner's Stage-5 statement review: changing one is
# a deliberate edit of this table. `replaces` = the spec declaration it stands for; `before` = the spec declaration it
# is inserted ahead of (the spec gives no text for it).
AMENDED = {
    # the A0 table made total over `applyNumpy` for the masked sources (rows `cellAdmitted` refuses); the spec's
    # version is not total, so it does not elaborate (`Missing cases: (Src.maskedFloat64 _), Entry.applyNumpy, _`)
    "observeRef": dict(replaces="observeRef", sha="51c41272aa57e622cd7b4ff9ea2bc71ad2f563607290723e481d520b787ff096",
                       text="""def observeRef : Src → Entry → Nat → Option Obs
  | .npFloat64 cs, _, i          => cs[i]?.map .ofloat
  | .maskedFloat64 cs, .seriesMap, i => cs[i]?.map (fun c => .ofloat (c.getD nanBits))
  | .maskedFloat64 cs, .applyObject, i => cs[i]?.map (fun c => c.elim .ona .ofloat)
  | .maskedFloat64 cs, .applyMasked, i =>
      cs[i]?.map (fun c => c.elim .ona (fun b => if isNaNBits b then .ona else .ofloat b))
  | .maskedFloat64 cs, .applyNumpy, i => cs[i]?.map (fun c => c.elim .ona .ofloat)
  | .maskedInt64 cs, .seriesMap, i =>
      if cs.any Option.isNone
      then cs[i]?.map (fun c => .ofloat (c.elim nanBits intToF64Bits))
      else cs[i]?.map (fun c => .oint (c.getD 0))
  | .maskedInt64 cs, .applyObject, i => cs[i]?.map (fun c => c.elim .ona .oint)
  | .maskedInt64 cs, .applyMasked, i => cs[i]?.map (fun c => c.elim .ona .oint)
  | .maskedInt64 cs, .applyNumpy, i => cs[i]?.map (fun c => c.elim .ona .oint)
  | .objFloatNone cs, _, i       => cs[i]?.map (fun c => c.elim .onone .ofloat)
"""),
    # D-8: an object column of only None / NaN is refused by the pip reader, so it is outside the domain
    "objHasFloat": dict(before="cellAdmitted", sha=None,
                        text="def objHasFloat (cs : List (Option Nat)) : Bool := cs.any (fun c => c.any (fun b => !isNaNBits b))\n"),
    "cellAdmitted": dict(replaces="cellAdmitted",
                         sha="65f65f1b74aeffb9497962f370a0f7ccf1ba53982c5b5aa81c38a2e61c8820e1",
                         text="""def cellAdmitted : Src → Entry → Bool
  | .npFloat64 _, .applyMasked => false
  | .objFloatNone _, .applyMasked => false
  | .maskedFloat64 _, .applyNumpy => false
  | .maskedInt64 _, .applyNumpy => false
  | .objFloatNone _, .applyNumpy => false
  | .objFloatNone cs, _ => objHasFloat cs
  | _, _ => true
"""),
    # the spec leaves `observeAt` to wave 2 with no text ("locate row i's chunk/slot in `W.write s e k` and apply
    # `L.load`"); it is part of B2Preserves' meaning, so it is pinned here by value
    "flatRows": dict(before="B2Preserves", sha=None, text="""def flatRows (cs : List (WTag × MKind × List Slot)) : List (WTag × MKind × Slot) :=
  cs.flatMap (fun c => c.2.2.map (fun sl => (c.1, c.2.1, sl)))
"""),
    "observeAt": dict(before="B2Preserves", sha=None,
                      text="""def observeAt (W : Writer) (L : Loader) (s : Src) (e : Entry) (k i : Nat) : Option Obs :=
  (flatRows (W.write s e k))[i]?.map (fun r => L.load r.1 r.2.1 r.2.2)
"""),
}
def norm(t: str) -> str:
    t = re.sub(r"/-.*?-/", " ", t, flags=re.S)
    t = re.sub(r"--[^\n]*", " ", t)
    return " ".join(t.split())


def amended_table_sha() -> str:
    blob = "\n".join(f"{k}\n{norm(v['text'])}" for k, v in sorted(AMENDED.items()))
    return hashlib.sha256(blob.encode()).hexdigest()


_DECL = re.compile(r"^(?:/--(?:(?!-/).)*-/\s*)?(?:theorem|def|inductive|structure|abbrev)\s+(\S+)", re.M | re.S)


def _decl_span(text: str, name: str) -> tuple[int, int]:
    """The span of the spec declaration `name` (its doc comment included) up to the next declaration, a
    column-0 comment line or `end`. The SPEC is our own reference input, not the object under test."""
    starts = [(m.start(), m.group(1)) for m in _DECL.finditer(text)]
    hit = [i for i, (_, n) in enumerate(starts) if n == name]
    assert len(hit) == 1, f"spec declaration {name}: {len(hit)} matches"
    i = hit[0]
    begin = starts[i][0]
    stop = starts[i + 1][0] if i + 1 < len(starts) else len(text)
    m = re.search(r"^(?:--|end\b|#)", text[begin:stop], flags=re.M)
    return begin, begin + m.start() if m else stop


def reference_modules() -> dict[str, str]:
    """{RefB1: ..., RefB2: ...}: the spec's Lean text with the amendments applied, the imports and the namespace
    closers of the proved modules (B1's host imports PythExpandVerify, B2's imports nothing)."""
    texts = spec_by_host()
    b2 = texts["C2TypeRepr"]
    for name, a in AMENDED.items():
        if a.get("replaces"):
            s, e = _decl_span(b2, a["replaces"])
            b2 = b2[:s] + a["text"] + "\n" + b2[e:]
    for name, a in AMENDED.items():
        if a.get("before"):
            s, _ = _decl_span(b2, a["before"])
            b2 = b2[:s] + a["text"] + "\n" + b2[s:]
    return {"RefB1": "import PythExpandVerify\n" + texts["JsWasmMirror"] + "\nend JsWasmMirror\n",
            "RefB2": b2 + "\nend C2TypeRepr\n"}


# ------------------------------------------------------------------------------------------------ plants
def replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"the plant must land exactly once: {old[:80]!r} occurs {text.count(old)} times"
    return text.replace(old, new)


def replace_proof(text: str, header: str, new_proof: str) -> str:
    """Replace the tactic proof that follows `header` (which ends with `:= by\\n`) up to the next column-0 line."""
    assert text.count(header) == 1, f"{header[:60]!r}: {text.count(header)} matches"
    s = text.index(header) + len(header)
    m = re.compile(r"^\S", re.M).search(text, s)
    e = m.start() if m else len(text)
    return text[:s] + new_proof + "\n" + text[e:]


def drop_axiom_pin(text: str, ns: str, thm: str) -> str:
    """Remove `thm`'s `#guard_msgs in #print axioms` pin (its expected-message doc comment included): the
    planted footprint change would otherwise stop `lake build` at that pin before the gate ever sees it."""
    m = re.search(rf"^/-- info: '{re.escape(ns)}\.{re.escape(thm)}' .*?-/\n#guard_msgs in\n#print axioms {re.escape(thm)}\n",
                  text, flags=re.M)
    assert m, f"no `#print axioms {thm}` pin"
    return text[:m.start()] + text[m.end():]


def strip_axiom_pins(text: str) -> str:
    """Remove every `#guard_msgs in #print axioms` pin: a V-L4 plant changes a statement, and the pins are V-L3's
    (and `lake build`'s) business, so they must not stop the mutant from reaching the statement check."""
    return re.sub(r"^/-- info: [^\n]*-/\n#guard_msgs in\n#print axioms \S+\n", "", text, flags=re.M)


_COL0 = re.compile(r"^(theorem|example|#guard|#eval|def|abbrev|inductive|structure|instance)\b")
_DEF_HEADS = ("def", "abbrev", "inductive", "structure", "instance")


def compile_plant(mod: str, text: str, work: Path, rounds: int = 12) -> tuple[Path, list[str]]:
    """Compile a V-L4 plant (a weakened statement or definition of host `mod`). V-L4 judges statements, not proofs
    (V-L3 judges proofs), so: the `#print axioms` pins are stripped, and each column-0 theorem whose proof Lean
    reports broken gets a `sorry` proof (its statement untouched), each failing `#guard` / `example` is dropped.
    A plant that breaks a DEFINITION is refused (`CompileError`): its elaborated value would not be the planted
    one. Returns (the .olean dir, the declarations whose proofs were replaced or that were dropped)."""
    text = strip_axiom_pins(text)
    fixed: list[str] = []
    for _ in range(rounds):
        try:
            return compile({mod: text}, work), fixed
        except CompileError as e:
            bad = sorted({int(n) for n in re.findall(rf"{re.escape(mod)}\.lean:(\d+):\d+: error", str(e))})
            if not bad:
                raise
            lines = text.splitlines(keepends=True)
            starts = set()
            for ln in bad:
                i = ln - 1
                while i >= 0 and not _COL0.match(lines[i]):
                    i -= 1
                if i < 0 or lines[i].startswith(_DEF_HEADS):
                    raise CompileError(f"the plant breaks a definition (line {ln}): {lines[max(i, 0)].strip()}\n{e}")
                starts.add(i)
            for i in sorted(starts, reverse=True):
                j = i + 1
                while j < len(lines) and (not lines[j].strip() or lines[j][0] in " \t"):
                    j += 1
                head = lines[i]
                if head.startswith("theorem"):
                    decl = "".join(lines[i:j])
                    k = decl.index(":=")  # the statement ends at its first `:=` (no B1/B2 statement contains one)
                    lines[i:j] = [decl[:k] + ":= by\n  sorry\n\n"]
                    fixed.append(f"proof of {head.split()[1]}")
                else:
                    del lines[i:j]
                    fixed.append(f"dropped {head.strip()[:60]}")
            text = "".join(lines)
    raise CompileError(f"{mod}: the plant still does not compile after {rounds} rounds")


def scratch() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="e11lean_")
