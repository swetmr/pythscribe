#!/usr/bin/env python3
"""gate_receipts.py -- the ONE authority for gate RECEIPTS (opus r7 B-2): format, writer, expected set, verifier.

A release driver's GREEN used to mean "no skip mechanism we know of fired" -- and every review round found a new
bash mechanism (invocation spellings, npm indirection, status swallowing, stubbed probes, `command -v` builtins that
are never logged, `exec true` that no EXIT lint sees). Static and stub interception cannot enumerate bash. This
module inverts the obligation: every registered gate, at its OWN success point, writes a receipt (gate id, driver,
SITE file:line, this run's nonce, rc, its output log) into a per-run receipt dir; the driver's GREEN is a receipt
CHECK -- receipts present == the (gate, site) set DECLARED for that driver in scripts/gate_manifest.json (r13), each
carrying this run's nonce. Missing / extra / stale-nonce / unallowlisted-skip -> RED naming the gate. ANY skip
mechanism yields a missing receipt, so none has to be named.

THE RUN CONTEXT IS A HANDOFF, NEVER AMBIENT (opus r8 B-1/B-2/S-5; PLAN Addendum 9 class 1). The context (nonce, dir,
tree root, top driver) lives in a single-use TOKEN FILE in the receipt dir (`mint` / `consume` here, `_gate_mint` /
`_gate_consume` in scripts/gate_lib.sh -- the same format). The ONLY thing that enters an environment is
HANDOFF_VAR=<token path>, on the ONE command the token was minted for (`expect` = that driver's file name); the
consumer loads it into process-local state (`_CTX` here, unexported `_GATE_*` in the shell) and removes HANDOFF_VAR
before anything else runs. A process that finds ANY run-context name (CTX_NS) but the handoff REFUSES: an inherited
variable never makes a process a nested driver, so a test skeleton or a drill skeleton spawned by a gate's pytest
cannot leak receipts into the real run, cannot forge (no nonce), and starts its own fresh run.

THE EXPECTED SET IS THE TRANSITIVE CLOSURE (opus r8 B-4/S-1; Addendum 9 class 2): `expected(root, D)` = D's own sites
(the resolver follows `bash scripts/x.sh` into shell sub-drivers) UNION the gate-level rows of every Python driver the
resolver reaches from D (pretag_gate.py under release.sh), recursively, UNION the CONTROL sites (a registered row's
`("selftest", needle)` command, wrapped `gate_control <id>` in the driver: a `control` receipt). A skip receipt is
accepted only if the manifest's `skips` allowlists its reason for (the VERIFYING driver, gate) -- pretag's diagnostic
`skip-wheel-build` is RED inside a release.sh run; its one legitimate deferral (`ci`, enforced by release.yml) is an
explicit allowlisted SKIP.

Writers: scripts/gate_lib.sh (`gate` / `gate_control` / `gate_skip`, the shell drivers) and `record_argv` / `skip`
here (the Python driver scripts/pretag_gate.py). Runner: `gate_run_enter` (shell) / `enter_python` (Python) -- the
driver is re-run as a CHILD under a fresh nonce and the PARENT verifies after the child exits, so the driver text
cannot skip the check. A.16 "count, don't time": a row that declares `count` has the count regex applied to its
receipt log and compared with scripts/expected_counts.json for this platform.

Trust boundary (stated, not hidden): the receipt writer runs in the driver's process, so a driver TEXT that forged
receipts could pass. That is closed statically -- gate_registry.py check R8 refuses a driver that names the handoff /
context / writer, runs a registered command outside `gate <id>`, or an irreversible step outside `gate_publish` --
and behaviourally: scripts/gate_fault_injection.py runs the real drivers under this library, proves fault -> no
receipt -> RED, and catches a library mutant that writes the receipt BEFORE the check (its GREEN-DESPITE arm).

CLI:  gate_receipts.py verify --driver <ep key> --dir <receipt dir> --nonce <nonce> [--root <repo>]
      gate_receipts.py expect --driver <ep key> [--root <repo>]          (diagnostic: print the expected set)
Exit: 0 = every expected site has a PASS (or allowlisted SKIP) receipt with this nonce and nothing else; 1 = RED.
"""
from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
REPO = HERE.parent

PASS_LINE = "GATE-RECEIPTS: PASS"
RED_LINE = "GATE-RECEIPTS: RED"
KEYS = ("gate", "kind", "site", "driver", "nonce", "rc", "reason", "log", "instance")   # instance: codex r9 B-2
SELF_ROW = "gate-receipts"                  # the verifier's own row: its run IS the proof, it leaves no receipt
# the handoff (the ONLY environment variable that ever carries a run context)
HANDOFF_VAR = "GATE_RUN_CTX"
# legacy AMBIENT spellings of the context -- examples only: every one is inside CTX_NS, which is the authority
RUN_ENV_VARS = ("GATE_RUN_NONCE", "GATE_RECEIPT_DIR", "GATE_RUN_ROOT", "GATE_RUN_DRIVER", "GATE_RUN_MIRROR")


def _ctx_namespace():
    """THE run-context namespace (codex r9 B-1), PARSED from its ONE definition -- scripts/gate_lib.sh `_gate_ns_re`
    (both prefixes: `GATE_*` and the library's private `_GATE_*`). No second list: this module, the shell library and
    tools/evidence/core.clean_git_env all decide membership by this pattern. Missing/unparseable -> fail closed."""
    import re
    m = re.search(r"^_gate_ns_re='([^']+)'$", (HERE / "gate_lib.sh").read_text(encoding="utf-8"), re.M)
    if not m:
        raise RuntimeError("scripts/gate_lib.sh has no `_gate_ns_re='...'` line -- the run-context namespace is undefined")
    return re.compile(m.group(1))


CTX_NS = _ctx_namespace()


def in_ctx_ns(name: str) -> bool:
    """Is `name` a run-context variable (the handoff included)?"""
    return bool(CTX_NS.match(name))
TOKEN_KEYS = ("nonce", "dir", "root", "driver", "expect", "gate", "site")
_CTX: dict = {}                             # this process's run context (from the consumed handoff); never the env


class Refused(Exception):
    """A run-context refusal (fail closed): an ambient variable, a foreign or spent handoff, a missing root."""


# ------------------------------------------------------------------------------------------ format
def write(dir_: Path | str, gate: str, kind: str, site: str, driver: str, nonce: str, rc, reason: str = "",
          log: str = "", instance: str = "") -> Path:
    """ONE format, the same the shell writer (scripts/gate_lib.sh `_gate_write`) emits: `key=value` lines."""
    d = Path(dir_)
    while True:
        n = f"{os.getpid()}.{random.randrange(10 ** 9)}"
        if not (d / f"{n}.receipt").exists() and not (d / f"{n}.log").exists():
            break
    body = "".join(f"{k}={v}\n" for k, v in zip(KEYS, (gate, kind, site, driver, nonce, rc, reason, log, instance)))
    tmp = d / f"{n}.tmp"
    tmp.write_text(body, encoding="utf-8", newline="\n")
    tmp.replace(d / f"{n}.receipt")
    return d / f"{n}.receipt"


def read_all(dir_: Path | str) -> list[dict]:
    out = []
    d = Path(dir_)
    for f in sorted(d.glob("*.receipt")):
        r: dict = {"_file": f.name}
        try:
            for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                k, _, v = ln.partition("=")
                if k in KEYS:
                    r[k] = v
            missing = [k for k in KEYS if k not in r]
            if missing:
                r["_error"] = f"missing field(s) {missing}"
        except OSError as e:
            r["_error"] = str(e)
        out.append(r)
    return out


# ------------------------------------------------------------------------------------------ handoff
def mint(dir_: Path | str, nonce: str, root: str, driver: str, expect: str, gate: str = "", site: str = "") -> Path:
    """ONE mint (the twin of gate_lib.sh `_gate_mint`): a single-use token bound to the driver FILE NAME `expect`
    and to the tree root the consumer sites its receipts against."""
    d = Path(dir_)
    while True:
        n = f"{os.getpid()}.{random.randrange(10 ** 9)}"
        if not (d / f"handoff.{n}.tok").exists() and not (d / f"handoff.{n}.used").exists():
            break
    body = "".join(f"{k}={v}\n" for k, v in zip(TOKEN_KEYS, (nonce, str(d), root, driver, expect, gate, site)))
    tmp = d / f"handoff.{n}.tmp"
    tmp.write_text(body, encoding="utf-8", newline="\n")
    tok = d / f"handoff.{n}.tok"
    tmp.replace(tok)
    return tok


def consume(token: str, expect: str) -> dict:
    """Consume a handoff (atomic rename; a second consumer finds nothing) and return its context; refuse a token not
    minted for `expect` (an inherited handoff never makes a process nested) or an incomplete one."""
    t = Path(token)
    used = t.with_suffix(".used")
    try:
        t.replace(used)
    except OSError:
        raise Refused(f"handoff token '{token}' is missing or already consumed (a run context is single-use, never ambient)")
    ctx: dict = {}
    for ln in used.read_text(encoding="utf-8", errors="replace").splitlines():
        k, _, v = ln.partition("=")
        if k in TOKEN_KEYS:
            ctx[k] = v
    used.unlink(missing_ok=True)                      # read once; the context now lives only in this process
    if ctx.get("expect") != expect:
        raise Refused(f"handoff token was minted for driver '{ctx.get('expect')}', not for '{expect}' (an inherited handoff "
                      f"never makes a process nested)")
    if not (ctx.get("nonce") and ctx.get("root") and ctx.get("driver") and Path(ctx.get("dir", "")).is_dir()):
        raise Refused(f"handoff token '{token}' is incomplete (nonce/dir/root/driver)")
    return ctx


def refuse_ambient(env: dict | None = None, who: str = "") -> None:
    """Refuse ANY run-context name (CTX_NS, either prefix, set or EMPTY) but the one handoff -- the twin of
    gate_lib.sh's entry check (codex r9 B-1: presence, not a non-empty value, is what an inherited export needs)."""
    env = os.environ if env is None else env
    bad = sorted(k for k in env if in_ctx_ns(k) and k != HANDOFF_VAR)
    if bad:
        raise Refused(f"{' '.join(bad)}: run-context name(s) in the environment of {who or 'this driver'} (namespace "
                      f"{CTX_NS.pattern}; only a {HANDOFF_VAR} handoff may enter): a run context is never ambient (an "
                      f"inherited variable does not make this process a nested driver; unset it)")


def scrub(env: dict) -> dict:
    """Drop the WHOLE run-context namespace (CTX_NS: the handoff, the legacy names, `_GATE_*`) from an environment copy
    -- THE scrub authority; tools/evidence/core.clean_git_env, the temp-repo helper, calls this."""
    for k in [k for k in env if in_ctx_ns(k)]:
        env.pop(k, None)
    return env


# ------------------------------------------------------------------------------------------ expected set
def expected(root: Path | str, driver: str, gates: list | None = None, manifest: dict | None = None,
             _seen: frozenset = frozenset()) -> dict:
    """The (gate, site) obligations of `driver`, read from the DECLARED manifest (scripts/gate_manifest.json; #498/#482
    r13, never re-derived by modelling bash): `required` = unconditional declared sites (a PASS receipt each), `cond` =
    conditional ones (PASS or a skip the site's `excused_by` names), `gate_only` = a Python driver's declared gates
    (>= 1 PASS or an allowlisted SKIP), `nested` = (gate, nested Python driver FILE) for every declared nested Python
    driver, transitively (a PASS sited in that file, or an allowlisted SKIP from it), `control` / `control_cond` = the
    declared `gate_control` sites, `when` = {site: (VAR, value)}, the unconditional sites of one switch (relfast0210: verify
    drops them in a run without it), `deferred` = {(gate, site): reason} of each skip line. A nested SHELL driver's declared sites join this driver's own. Each declared shell
    site's line is spelled by gate_registry.manifest_sites (the k-th declared site of a key is the k-th such COMMAND
    WORD); a declared site with no command word, or an undeclared command word, is a `problems` entry (RED)."""
    import gate_registry as gr
    root = Path(root)
    gates = gr.GATES if gates is None else gates
    m = gr.load_manifest(root) if manifest is None else manifest
    if driver not in m["drivers"]:
        raise ValueError(f"driver {driver!r} is not declared in {gr.MANIFEST} (declared: {sorted(m['drivers'])})")
    out = {k: set() for k in ("required", "cond", "gate_only", "nested", "control", "control_cond")}
    out.update(ids={g["id"]: g for g in gates}, param={}, excuse={}, when={}, deferred={}, problems=[], skips=m["skips"])
    inst_cache: dict = {}

    def shell(d: str, seen: frozenset) -> None:
        sites, probs = gr.manifest_sites(root, m, d)
        out["problems"].extend(probs)
        for s in sites:
            if s["kind"] == "skip":
                out["deferred"][(s["gate"], f"{s['file']}:{s['line']}")] = s["reason"]
            if s["kind"] == "skip" or s["gate"] == SELF_ROW:
                continue
            if s["gate"] not in out["ids"]:
                out["problems"].append(f"MANIFEST {d}: declares {s['gate']!r}, which is not a registry row -- its "
                                       f"receipt could not be checked")
                continue
            key = (s["gate"], f"{s['file']}:{s['line']}")
            ctl = s["kind"] == "control"
            out[("control_cond" if ctl else "cond") if s.get("cond") else ("control" if ctl else "required")].add(key)
            out["excuse"][key] = tuple(s.get("excused_by", ()))
            if "when" in s:
                out["when"][key] = tuple(s["when"])
            if s.get("looped"):
                pk = (s["gate"], d)
                if pk not in inst_cache:
                    try:
                        inst_cache[pk] = gr.param_instances(root, pk)
                    except gr.Prereq as e:
                        inst_cache[pk] = str(e)
                out["param"][key] = inst_cache[pk]
        for n in m["drivers"][d].get("nested", []):
            if n in seen:
                continue
            spec = m["drivers"][n]
            if spec.get("python"):
                out["nested"] |= {(g, spec["file"]) for g in spec["gates"] if g != SELF_ROW}
            else:
                shell(n, seen | {n})
    spec = m["drivers"][driver]
    if spec.get("python"):
        out["gate_only"] |= {g for g in spec["gates"] if g != SELF_ROW}
    else:
        shell(driver, _seen | {driver})
    return out


# ------------------------------------------------------------------------------------------ verify
def verify(root: Path | str, driver: str, dir_: Path | str, nonce: str, env: dict | None = None,
           gates: list | None = None) -> tuple[list[str], str]:
    """-> (problems, summary line). Empty problems == PASS. `driver` is the VERIFYING driver: skips are accepted only
    under gate_registry.SKIP_OK[(gate, driver)] (opus r8 B-4: never under the file that happened to write them)."""
    import re
    import gate_registry as gr
    env = dict(os.environ) if env is None else env
    root = Path(root)
    try:
        exp = expected(root, driver, gates)
    except gr.ManifestError as e:
        return [f"MANIFEST: {e} -- with no declared gate set there is nothing to verify against (fail closed)"], RED_LINE
    probs: list[str] = []
    if not (exp["required"] or exp["cond"] or exp["gate_only"] or exp["nested"]):
        probs.append(f"VACUOUS: the manifest declares NO registered gate site for driver {driver!r} -- a receipt "
                     f"check with nothing to check cannot be GREEN")
    probs += exp["problems"]
    off = {key for key, (var, value) in exp["when"].items() if env.get(var) != value}      # a receipt there is EXTRA
    exp = dict(exp, required=exp["required"] - off, control=exp["control"] - off)
    skipped_at: set = set()                   # (gate, site) of every legitimate skip receipt
    recs = read_all(dir_)
    passed: set = set()
    passed_gates: set = set()
    controls: set = set()
    passed_i: set = set()                     # (gate, site, instance) -- codex r9 B-2
    controls_i: set = set()
    skips: dict = {}                          # (gate, site file, instance) -> SKIP_OK rule ("" = the whole site)
    param = exp["param"]
    for (g, s), inst in sorted(param.items()):
        if isinstance(inst, str):
            probs.append(f"PARAMETRIZED {g} at {s}: {inst} -- its per-instance obligations cannot be derived")
        elif not inst:
            probs.append(f"VACUOUS: PARAMETRIZED {g} at {s} has an EMPTY registered instance set")
    for r in recs:
        if "_error" in r:
            probs.append(f"MALFORMED receipt {r['_file']}: {r['_error']}")
            continue
        g, kind, site = r["gate"], r["kind"], r["site"]
        if r["nonce"] != nonce:
            probs.append(f"STALE receipt {r['_file']} ({g} at {site}): nonce {r['nonce']!r} is not this run's "
                         f"{nonce!r} -- a receipt from another run proves nothing here")
            continue
        if g not in exp["ids"]:
            probs.append(f"EXTRA receipt for UNREGISTERED gate {g!r} at {site} (not a registry row)")
            continue
        inst = r["instance"]
        if kind == "skipped" and (g, site) not in param:
            # opus r10 N-1: gate_skip sites its receipt at ITS OWN line, never at the looped `gate` line, so a skip's
            # instance is checked against the REGISTERED instances of THAT gate's looped sites in the SAME file;
            # which of those sites it may excuse is decided below (skips key on the file; `sites` needles + cond)
            f_ = site.rpartition(":")[0]
            regs = [v for (pg, ps), v in param.items() if pg == g and ps.rpartition(":")[0] == f_]
            if inst and not any(isinstance(v, list) and inst in v for v in regs):
                probs.append(f"EXTRA receipt {r['_file']} ({g} at {site}): SKIP instance {inst!r} is not a REGISTERED "
                             f"instance of any looped site of {g} in {f_} ({regs or 'no looped site'})")
                continue
        elif (g, site) in param or inst:
            regd = param.get((g, site))
            if not inst or not isinstance(regd, list) or inst not in regd:
                probs.append(f"EXTRA receipt {r['_file']} ({g} at {site}): instance {inst!r} is not a REGISTERED instance "
                             f"of that site ({regd if isinstance(regd, list) else ('its instance set could not be derived' if regd else 'the site is not parametrized')}) -- a "
                             f"looped site's receipt names its instance; a non-looped site's never does")
                continue
        if kind in ("pass", "control"):
            if r["rc"] != "0":
                probs.append(f"receipt {g} at {site} is kind={kind} with rc={r['rc']!r} -- not a pass")
                continue
            if kind == "control":
                controls.add((g, site))
                controls_i.add((g, site, inst))
                continue
            passed.add((g, site))
            passed_i.add((g, site, inst))
            passed_gates.add(g)
            cnt = exp["ids"][g].get("count")
            if cnt:
                logp = Path(dir_) / r["log"]
                text = logp.read_text(encoding="utf-8", errors="replace") if logp.is_file() else ""
                n = sum(int(m.group(1)) for m in re.finditer(cnt["re"], text))
                try:
                    want = gr.expected_count(root, cnt["pin"])
                except gr.Prereq as e:
                    probs.append(f"COUNT for {g} at {site}: {e}")
                    continue
                if n != want:
                    probs.append(f"COUNT MISMATCH for {g} at {site}: the receipt log sums to {n}, the pin "
                                 f"{cnt['pin']!r} is {want} (A.16 count, don't time: a NARROWED run, or tests were "
                                 f"added/removed without a reviewed pin update)")
        elif kind == "skipped":
            file = site.rpartition(":")[0]
            rule = exp["skips"].get(driver, {}).get(g, {}).get(r["reason"])
            if rule is None:
                probs.append(f"SKIP receipt for {g} at {site} with reason {r['reason']!r} is NOT allowlisted for the "
                             f"verifying driver ({gr.MANIFEST} skips[{driver!r}][{g!r}]) -- an unreasoned skip is RED")
                continue
            pre = rule.get("env")
            if pre and env.get(pre[0]) != pre[1]:
                probs.append(f"SKIP receipt for {g} ({r['reason']}) but its precondition {pre[0]}={pre[1]!r} does not "
                             f"hold in this run ({pre[0]}={env.get(pre[0])!r}) -- the skip is not legitimate here")
                continue
            want_rc = rule.get("rc")
            if want_rc is not None and r["rc"] != want_rc:
                probs.append(f"SKIP receipt for {g} at {site} ({r['reason']}) carries rc={r['rc']!r}, but its rule "
                             f"requires the library-OBSERVED exit {want_rc} of the same gate@instance run immediately "
                             f"before it (opus r10 N-2) -- a skip not bound to an observed exit is RED")
                continue
            skips[(g, file, r["instance"])] = (r["reason"], rule)
            skipped_at.add((g, site))
        else:
            probs.append(f"receipt {r['_file']} has unknown kind {kind!r}")
    covered = {f for _r, rule in skips.values() for f in rule.get("covers") or ()}

    def excused(g: str, site: str, cond: bool = True, inst: str = "") -> bool:
        """A `covers` file excuses every site inside it (the deferred sub-driver); a gate's own SKIP receipt excuses
        only a CONDITIONAL site whose manifest entry lists that reason in `excused_by` (the Phase-5b emission skip
        stands in for the emission site, never for the Phase-3 ratchet site of the same gate)."""
        f = site.rpartition(":")[0]
        if f in covered:
            return True
        hit = skips.get((g, f, inst)) or skips.get((g, f, ""))     # an instance's skip, or the whole site's
        if hit is None or not cond:
            return False
        return hit[0] in exp["excuse"].get((g, site), ())       # the DECLARED site names the reasons that excuse it

    def missing_instances(g: str, s: str, got: set, cond: bool) -> list:
        """The REGISTERED instances of a looped site with neither a receipt (in `got`) nor an allowlisted skip."""
        return [i for i in param[(g, s)] if (g, s, i) not in got and not excused(g, s, cond, i)]

    for (g, s), inst in sorted(param.items()):
        if not isinstance(inst, list):
            continue
        is_ctl = (g, s) in exp["control"] | exp["control_cond"]
        is_cond = (g, s) in exp["cond"] | exp["control_cond"]
        for i in missing_instances(g, s, controls_i if is_ctl else passed_i, is_cond):
            probs.append(f"MISSING receipt: {'control of ' if is_ctl else ''}gate {g} at {s} instance {i} -- the looped "
                         f"site ran for other registered instances but left no {'control' if is_ctl else 'PASS'} receipt "
                         f"(nor an allowlisted SKIP) for {i!r}: one iteration cannot stand in for the loop")
    for g, s in sorted(exp["required"]):
        if (g, s) in param:
            continue
        if (g, s) not in passed and not excused(g, s, cond=False):
            probs.append(f"MISSING receipt: gate {g} at {s} left no PASS receipt -- the driver reached its end without "
                         f"proof that this gate ran and passed (skipped, swallowed, or never reached)")
    for g, s in sorted(exp["cond"]):
        if (g, s) in param:
            continue
        if (g, s) not in passed and not excused(g, s):
            probs.append(f"MISSING receipt: conditional gate site {g} at {s} has neither a PASS receipt nor an "
                         f"allowlisted SKIP receipt (a gate that does not run must say so with a reasoned skip)")
    for g in sorted(exp["gate_only"]):
        if g not in passed_gates and not any(k[0] == g for k in skips):
            probs.append(f"MISSING receipt: gate {g} (run by {driver}) left no PASS receipt")
    for g, f in sorted(exp["nested"]):
        if not any(pg == g and ps.rpartition(":")[0] == f for pg, ps in passed) and (g, f, "") not in skips:
            probs.append(f"MISSING receipt: gate {g} run by the nested driver {f} (under {driver}) left no PASS receipt "
                         f"sited in that driver, and no allowlisted SKIP from it")
    for g, s in sorted(exp["control"]):
        if (g, s) in param:
            continue
        if (g, s) not in controls and not excused(g, s, cond=False):
            probs.append(f"MISSING receipt: control of gate {g} at {s} (its paired selftest) left no control receipt -- "
                         f"the run reached its end without proof that the gate's negative control ran")
    for g, s in sorted(exp["control_cond"]):
        if (g, s) in param:
            continue
        if (g, s) not in controls and not excused(g, s):
            probs.append(f"MISSING receipt: conditional control of gate {g} at {s} has neither a control receipt nor "
                         f"an allowlisted SKIP receipt")
    # relfast0210: a skip excuses by file, so one receipt would stand for several skip lines of a gate: with the switch of
    # a deferral set, each of its lines must have left its own
    for (g, s), reason in sorted(exp["deferred"].items()):
        rule = exp["skips"].get(driver, {}).get(g, {}).get(reason) or {}
        if rule.get("defer") and env.get(rule["env"][0]) == rule["env"][1] and (g, s) not in skipped_at and s.rpartition(":")[0] not in covered:
            probs.append(f"MISSING receipt: the skip of {g} at {s} ({reason}) left no SKIP receipt under {'='.join(rule['env'])} -- "
                         f"each line that leaves a check out says so")
    known = exp["required"] | exp["cond"]
    for g, s in sorted(passed):
        if (g, s) in known or g in exp["gate_only"] or (g, s.rpartition(":")[0]) in exp["nested"]:
            continue
        probs.append(f"EXTRA receipt: {g} at {s} is not an expected site of driver {driver} (a receipt from a line "
                     f"the manifest does not declare -- a forged, duplicated or mis-wrapped gate)")
    for g, s in sorted(controls):
        if (g, s) not in exp["control"] | exp["control_cond"]:
            probs.append(f"EXTRA receipt: control of {g} at {s} is not a registered selftest site of driver {driver}")
    summary = (f"{PASS_LINE} ({len(recs)} receipts: {len(exp['required'])} required site(s), {len(exp['cond'])} "
               f"conditional, {len(exp['gate_only'])} gate-level, {len(exp['nested'])} nested, "
               f"{len(exp['control']) + len(exp['control_cond'])} control; driver {driver}; nonce {nonce[:16]})")
    return probs, summary


# ------------------------------------------------------------------------------------------ Python drivers
def _site_in(driver_file: str) -> str:
    f, lines = sys._getframe(1), []
    while f is not None:
        fn = f.f_code.co_filename.replace("\\", "/")
        if fn == driver_file or fn.endswith("/" + driver_file):
            lines.append(str(f.f_lineno))
        f = f.f_back
    return f"{driver_file}:{'<'.join(lines)}" if lines else driver_file


def record_argv(driver: str, argv, rc: int) -> list[str]:
    """A Python driver's subprocess wrapper calls this after EVERY subprocess: the registered rows of `driver`
    whose command needle is in the argv get a PASS receipt iff rc == 0. Returns the ids written."""
    if not _CTX:
        return []
    import gate_registry as gr
    joined = " ".join(str(a).replace("\\", "/") for a in argv)
    out = []
    for g in gr.GATES:
        if driver in g["entrypoints"] and gr._gate_cmd(g, driver) in joined and rc == 0:
            write(_CTX["dir"], g["id"], "pass", _site_in(gr.EP[driver]), _CTX["driver"], _CTX["nonce"], 0)
            out.append(g["id"])
    return out


def skip(driver: str, gate: str, reason: str) -> None:
    if not _CTX:
        return
    import gate_registry as gr
    write(_CTX["dir"], gate, "skipped", _site_in(gr.EP[driver]), _CTX["driver"], _CTX["nonce"], "", reason)


def enter_python(driver: str, verify_run: bool = True) -> None:
    """The Python runner (the twin of gate_lib.sh `gate_run_enter`). With a handoff minted for THIS driver file:
    consume it into `_CTX`, drop it from the environment, return (the CHILD, or a nested run under a shell driver's
    `gate` line). Without one: mint a fresh run + a handoff for this file, re-run this process as a child with only
    that added, then verify its receipts -- the PARENT exits here."""
    import gate_registry as gr
    me = Path(gr.EP[driver]).name
    tok = os.environ.pop(HANDOFF_VAR, None)
    try:
        refuse_ambient(os.environ, me)
        if tok:
            _CTX.update(consume(tok, me))
            return
    except Refused as e:
        print(f"GATE-RUN: REFUSED -- {e}", file=sys.stderr)
        sys.exit(2)
    nonce = f"{os.getpid()}.{int(time.time())}.{random.randrange(10 ** 9)}"
    d = tempfile.mkdtemp(prefix="gate-receipts-")
    t = mint(d, nonce, str(REPO), driver, me)
    env = {**os.environ, HANDOFF_VAR: str(t)}
    try:
        rc = subprocess.Popen([sys.executable, *sys.argv], env=env).wait()
        if rc != 0:
            print(f"GATE-RECEIPTS: driver {driver} exited {rc} -- receipts not verified (the run is RED already)",
                  file=sys.stderr)
            sys.exit(rc)
        if t.exists():
            print(f"{RED_LINE} -- {driver} exited 0 but never entered the runner (its handoff is unconsumed)", file=sys.stderr)
            sys.exit(1)
        if not verify_run:
            print("GATE-RECEIPTS: NOT VERIFIED (a diagnostic subset run; not release-authorizing)")
            sys.exit(0)
        probs, summary = verify(REPO, driver, d, nonce, env)
        for p in probs:
            print("RED  " + p, file=sys.stderr)
        if probs:
            print(f"{RED_LINE} -- {driver} exited 0 but {len(probs)} receipt problem(s) (see above)", file=sys.stderr)
            sys.exit(1)
        print(summary)
        sys.exit(0)
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", allow_abbrev=False)
    v.add_argument("--driver", required=True)
    v.add_argument("--dir", required=True)
    v.add_argument("--nonce", required=True)
    v.add_argument("--root", default=None)
    e = sub.add_parser("expect", allow_abbrev=False)
    e.add_argument("--driver", required=True)
    e.add_argument("--root", default=None)
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else REPO
    if a.cmd == "expect":
        exp = expected(root, a.driver)
        for g, s in sorted(exp["required"]):
            print(f"required   {g:32} {s}")
        for g, s in sorted(exp["cond"]):
            print(f"cond       {g:32} {s}")
        for g in sorted(exp["gate_only"]):
            print(f"gate-level {g}")
        for g, f in sorted(exp["nested"]):
            print(f"nested     {g:32} {f}")
        for g, s in sorted(exp["control"]):
            print(f"control    {g:32} {s}")
        for g, s in sorted(exp["control_cond"]):
            print(f"ctl-cond   {g:32} {s}")
        return 0
    d = Path(a.dir)
    if not d.is_dir():
        print(f"RED  receipt dir {a.dir} does not exist", file=sys.stderr)
        print(f"{RED_LINE} -- no receipt dir", file=sys.stderr)
        return 1
    probs, summary = verify(root, a.driver, d, a.nonce)
    for p in probs:
        print("RED  " + p, file=sys.stderr)
    if probs:
        print(f"{RED_LINE} -- {len(probs)} problem(s) for driver {a.driver}", file=sys.stderr)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
