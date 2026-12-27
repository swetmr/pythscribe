"""THE exact three-way judge of the aliasing generator (CPython, main's shim, head's shim), over DIFFKIT's raw
observations.

Each JS side records what V8 holds through `tests/sweep_judge/v8_observe.mjs` (`observe` for a returned value,
`observeError` for a thrown one: the value's typeof, boxing and f64 bits; the error's name, its FULL message and its
args), never a string made from the value. The CPython side records `sweep_judge.observe(value)`. Equality:

- head (or main) against CPython: `sweep_judge.compare(cpython, decode_v8(raw))`, every field (type, repr, bits, ...);
- head against main: the raw V8 records, exactly (every key, the full message), and every extra observation the case
  records (hook runs, nested calls' raw results, what the caller's objects hold after the call).

The owner's contract (v0.2.10): a case whose plan puts the data of an argument (top level, or a row of a 2-D argument,
or a row the write-back re-reads) in the called kernel's own linear memory expects THE keyed refusal (`expected_refusal`):
a `RangeError` whose message is exactly the shim's text for that argument, `finding` / `key`
`arg-aliases-linear-memory`, and the proof that the refusal came first: no allocation of the outer call, no kernel
call, no caller code after the refusal point, the aliasing bytes unchanged, no growth caused by the call.

The rule per case:
- aliasing case: head equals the expected refusal and its proof -> REFUSED-BY-KEY (listed); anything else WRONG;
- other case: head equals CPython -> RIGHT; main equals CPython and head's raw observation differs from main's ->
  REGRESSION (and WRONG); head raises where main returns CPython's value -> NEWLY REFUSED (also a REGRESSION);
  head differs from CPython where main does too -> WRONG unless head's observation is main's own, or head raises
  main's exact refusal (the same raw record) with CPython's hook / nested-call observations (PRE-EXISTING: listed with
  main's observation, never counted right); head raises main's exact refusal before a LATER argument's caller code ran,
  where main ran it (REFUSED-EARLIER-THAN-MAIN: listed, never counted right).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))
import sweep_judge as J  # noqa: E402 -- THE shared exact judge (DIFFKIT); never forked

KEY = "arg-aliases-linear-memory"


def refusal_message(fn: str, where: str) -> str:
    """The shim's exact refusal text for argument `where` (`param <i>` or `param <i> row <r>`) of `fn`."""
    return (f"pythscribe ffi: {fn} {where}: {KEY}: the argument views the kernel's own linear memory (a live view of "
            f"storage the call allocates in); refused before anything was allocated")


def expected_refusal(case: dict) -> dict:
    return {"js": "error", "name": "RangeError", "message": refusal_message(case["fn"], case["alias_where"]), "args": None}


def _cp_equal(cp: dict, raw: dict) -> bool:
    return raw is not None and J.compare(cp, J.decode_v8(raw)) == []


def _side(o: dict) -> dict:
    """The whole observation of one JS side that two sides are compared on (raw record + every extra)."""
    return {k: o[k] for k in sorted(o) if k not in ("proof",)}


def reached_by_hook(case: dict) -> bool:
    """Round 8: whether a caller hook runs before the aliasing datum is decided. An argument itself is decided from its
    slots before anything is read (no hook); a deeper datum (a 2-D row) is decided at its read, in the read phase's
    order (parameter order, rows in order): a hook at an earlier position (`before`) or the row's own accessor
    (`self`) has run once by then."""
    h = case.get("hook")
    return h is not None and h.get("where") in ("self", "before") and case["target"][1] != "top"


def free_heap_residual(case: dict) -> bool:
    """RCA R8.3's stated residual: a refused view of the FREE heap just past the heap pointer (`mem-heap`) that comes
    after an earlier argument, or after earlier rows of its own 2-D argument, in the read phase: those were written into
    the free heap at their block's offset before the view was read, so the view's bytes (owned by no allocation) may
    hold them. Nothing was allocated, called
    or grown."""
    t = case["target"]
    return case.get("carrier") == "mem-heap" and not case.get("wb") and (t[0] > 0 or (t[1] != "top" and t[1] > 0))


def proof_ok(case: dict, head: dict) -> list[str]:
    """Round 8: nothing of the call is allocated before the refusal (every argument is read and decided before the
    first allocation); the hooks run before it are exactly the read phase's (`reached_by_hook`); none after it."""
    p = head.get("proof") or {}
    bad = []
    if head.get("finding") != KEY or head.get("key") != KEY:
        bad.append("finding/key")
    if not case.get("wb"):
        if p.get("outerAllocs") != 0:
            bad.append(f"outerAllocs={p.get('outerAllocs')} want 0")
        want_hooks = 1 if reached_by_hook(case) else 0
        if head.get("hookRuns") != want_hooks:
            bad.append(f"hooksBefore={head.get('hookRuns')} want {want_hooks}")
    if p.get("kernelCalls") != case["expect_kernel_calls"]:
        bad.append(f"kernelCalls={p.get('kernelCalls')}")
    if p.get("hooksAfter") != 0:
        bad.append(f"hooksAfter={p.get('hooksAfter')}")
    if p.get("bytesSame") is not True and not free_heap_residual(case):
        bad.append("bytesSame")
    if p.get("callGrew") is not False:
        bad.append("callGrew")
    return bad


def judge(cases: list[dict]) -> dict:
    """cases: [{id, alias (bool), fn, alias_where, expect_kernel_calls, cp, main, head, ...}]; `cp` is CPython's
    observation dict (`sweep_judge.observe`) plus its extras, `main` / `head` the JS sides' records."""
    out = {"cases": len(cases), "right": 0, "refused_by_key": [], "wrong": [], "regressions": [], "newly_refused": [],
           "pre_existing": [], "refused_earlier_than_main": [], "aliasing": 0, "non_aliasing": 0, "main_right": 0,
           "free_heap_bytes": []}
    for c in cases:
        cp, main, head = c["cp"], c["main"], c["head"]
        if c["alias"]:
            out["aliasing"] += 1
            want = expected_refusal(c)
            bad = proof_ok(c, head)
            if head.get("raw") == want and not bad:
                out["refused_by_key"].append(c["id"])
                if (head.get("proof") or {}).get("bytesSame") is not True:
                    out["free_heap_bytes"].append(c["id"])
            else:
                out["wrong"].append((c["id"], "ALIASING-NOT-REFUSED-BY-KEY", want, head.get("raw"), bad))
            continue
        out["non_aliasing"] += 1
        main_right = _cp_equal(cp["obs"], main["raw"]) and main.get("extra") == cp["extra"]
        head_right = _cp_equal(cp["obs"], head["raw"]) and head.get("extra") == cp["extra"]
        out["main_right"] += main_right
        if main_right and _side(head) != _side(main):
            out["regressions"].append((c["id"], cp, main, head))
            if head["raw"].get("js") == "error":
                out["newly_refused"].append(c["id"])
        if head_right:
            out["right"] += 1
        elif _side(head) == _side(main) or (head["raw"] == main["raw"] and head["raw"].get("js") == "error"
                                             and head.get("extra") == cp["extra"]):
            # main's own observation; or main's exact refusal (the same raw record), with CPython's hook / nested-call
            # observations where main's differ (main reads a row more than once)
            out["pre_existing"].append((c["id"], cp, main))
        elif head["raw"] == main["raw"] and head["raw"].get("js") == "error" and head["hookRuns"] < main["hookRuns"]:
            # main's exact refusal of an argument, raised before the caller code of a LATER argument runs (the
            # boundary checks arguments in parameter order; main marshals every list before any Array): listed
            out["refused_earlier_than_main"].append((c["id"], cp, main, head))
        else:
            out["wrong"].append((c["id"], "WRONG", cp, main, head))
    return out


def line(tag: str, r: dict, **more) -> str:
    extra = "".join(f" {k}={v}" for k, v in more.items())
    return (f"{tag} cases={r['cases']} aliasing={r['aliasing']} refused-by-key={len(r['refused_by_key'])} "
            f"non-aliasing={r['non_aliasing']} right={r['right']} wrong={len(r['wrong'])} "
            f"regressions={len(r['regressions'])} newly-refused={len(r['newly_refused'])} "
            f"pre-existing={len(r['pre_existing'])} refused-earlier-than-main={len(r['refused_earlier_than_main'])} "
            f"main-right={r['main_right']} free-heap-residual={len(r.get('free_heap_bytes', []))}{extra}")


def load_jsonl(path: Path) -> list[dict]:
    import gzip
    text = gzip.decompress(path.read_bytes()).decode("utf-8") if path.suffix == ".gz" else path.read_text(encoding="utf-8")
    return [json.loads(x) for x in text.splitlines() if x.strip()]


# ------------------------------------------------------------------------------------------- the older generators
# Round 7 (review r6 blocker 3): the generators of rounds 1-5 are judged HERE, on the same raw records. A JS side's
# observation is `{"raw": <v8_observe record>, ...extras}`; CPython's is `{"obs": sweep_judge.observe(value), ...}` or,
# where the boundary's contract stands in for CPython's value, `{"err": {"name", "message"}}` (the FULL message), plus
# the same extras. Equality is exact: a value through `sweep_judge.compare` (type, repr, bits, ...), an error by name and
# full message, every extra key equal; head against main by the raw record and every extra.
import os as _os  # noqa: E402

PINS = Path(__file__).resolve().parent / "e29d5_residual_pins.json"
ALIAS_KEY = KEY


def alias_message(fn: str, where: str) -> str:
    return refusal_message(fn, where)


def err_of(raw: dict | None) -> dict | None:
    return None if raw is None or raw.get("js") != "error" else {"name": raw.get("name"), "message": raw.get("message")}


def matches(want: dict, got: dict | None) -> bool:
    """`got` (a JS side) equals `want` (CPython's observation, or a contract's) exactly."""
    if got is None or "raw" not in got:
        return False
    raw = got["raw"]
    if "obs" in want:
        if raw.get("js") == "error" or J.compare(want["obs"], J.decode_v8(raw)) != []:
            return False
    elif "err" in want:
        if err_of(raw) != want["err"]:
            return False
    elif "raw" in want:
        if raw != want["raw"]:
            return False
    else:
        raise AssertionError(f"an expected observation without a value or an error: {want}")
    return all(k in got and got[k] == v for k, v in want.items() if k not in ("obs", "err", "raw"))


def _core(o: dict | None):
    return None if o is None else o.get("raw")


def judge_exact(cases: list[dict], residual=None, pins: dict | None = None, equal_main: bool = False) -> dict:
    """cases: [{"id", "cp", "main" (or None), "head", ...}]. RIGHT: head matches CPython. REGRESSION: main matches CPython
    and head's raw record differs from main's. A residual (`residual(case)` over the PLAN) is admitted only when head's
    raw record is main's own and every extra of CPython's observation holds (`equal_main`), or is the pinned record.
    NEWLY REFUSED: head raises where main returns CPython's value."""
    right, wrong, regress, resid, refused, loud, contract = 0, [], [], [], [], [], []
    for c in cases:
        cp, head, main = c["cp"], c["head"], c.get("main")
        if "raw" not in head:
            wrong.append((c["id"], "no observation", cp, head, main))
            continue
        main_right = main is not None and matches(cp, main)
        if main is not None and "raw" in main and main["raw"].get("js") != "error":
            if "err" in cp:
                contract.append(c["id"])
            elif head["raw"].get("js") == "error":
                (refused if main_right else loud).append(c["id"])
        if matches(cp, head):
            right += 1
            continue
        if main_right:
            regress.append((c["id"], cp, head, main))
            wrong.append((c["id"], "REGRESSION", cp, head, main))
            continue
        pinned = pins.get(str(c["id"])) if pins is not None else None
        extras_cp = all(head.get(k) == v for k, v in cp.items() if k not in ("obs", "err", "raw"))
        if main is not None and residual is not None and residual(c):
            if (equal_main and _core(head) == _core(main) and extras_cp) or \
                    (not equal_main and (_core(head) == _core(main) or (pinned is not None and _core(head) == pinned))):
                resid.append(c["id"])
                continue
        wrong.append((c["id"], "WRONG", cp, head, main))
    return {"cases": len(cases), "right": right, "wrong": wrong, "regressions": regress, "residual": resid,
            "newly_refused": refused, "loud_where_main_wrong": loud, "contract_where_main_returns": contract,
            "contract": [c["id"] for c in cases if "err" in c["cp"]]}


def alias_want(fn: str, where: str, **extra) -> dict:
    """The expected observation of an aliasing case: THE refusal's COMPLETE raw record (the full message naming
    `where`), key and finding, and the plan's extras (`hookRuns`: the caller hooks run before the refusal)."""
    return {"key": KEY, "finding": KEY, **extra,
            "raw": {"js": "error", "name": "RangeError", "message": refusal_message(fn, where), "args": None}}


def alias_ok(want: dict, head: dict | None) -> bool:
    if head is None or "raw" not in head:
        return False
    return matches(want, head)


def judge_contract(cases: list[dict], residual=None, pins: dict | None = None, equal_main: bool = False) -> dict:
    ali = [c for c in cases if c["alias"]]
    r = judge_exact([c for c in cases if not c["alias"]], residual=residual, pins=pins, equal_main=equal_main)
    r["non_aliasing"] = r["cases"]
    r["aliasing"] = len(ali)
    r["cases"] = len(cases)
    r["refused_by_key"] = []
    for c in cases:
        if "aliasAt" in c["head"] or c["alias"]:
            if bool(c["head"].get("aliasAt")) != c["alias"]:
                r["wrong"].append((c["id"], "ALIAS-PLAN-MISMATCH", c["alias"], c["head"].get("aliasAt")))
    for c in ali:
        if alias_ok(c["alias_want"], c["head"]):
            r["refused_by_key"].append(c["id"])
        else:
            r["wrong"].append((c["id"], "ALIASING-NOT-REFUSED-BY-KEY", c["alias_want"], c["head"], c.get("main")))
    return r


def line_exact(tag: str, r: dict, **more) -> str:
    extra = "".join(f" {k}={v}" for k, v in more.items())
    ali = (f"aliasing={r['aliasing']} refused-by-key={len(r['refused_by_key'])} non-aliasing={r['non_aliasing']} "
           if "aliasing" in r else "")
    return (f"{tag} cases={r['cases']} {ali}right={r['right']} wrong={len(r['wrong'])} regressions={len(r['regressions'])} "
            f"residual-pinned={len(r['residual'])} newly-refused={len(r['newly_refused'])} "
            f"loud-where-main-wrong={len(r['loud_where_main_wrong'])} contract-refusals={len(r['contract'])} "
            f"contract-where-main-returns={len(r['contract_where_main_returns'])}{extra}")


def load_pins(family: str) -> dict:
    data = json.loads(PINS.read_text(encoding="utf-8")) if PINS.exists() else {}
    return {k: v["raw"] for k, v in data.get(family, {}).items()}


def pin_table(cases: list[dict], is_residual) -> dict:
    out = {}
    for c in cases:
        if is_residual(c) and not matches(c["cp"], c["head"]):
            out[str(c["id"])] = {"case": c.get("tag", ""), "raw": c["head"]["raw"]}
    return out


ABOUT = {
    "class": "a caller hook (a later row's getter, or a call nested in it) writes into a 2-D row on the JS heap that was "
             "already read; the kernel sees the write (main's reading: the rows are copied after the last row's read)",
    "kind": "silent, main's reading (equal to main)",
    "owner": "the owner (open contract question: copy each JS-heap row at its read, at the cost of staging every 2-D "
             "row, or accept main's reading)",
    "remedy": "port (stage rows) or documented contract",
    "gone-by": "v0.3",
    "closed-by": "e29d8: every 2-D row is copied into its block at its read (CPython evaluates a row once, when it is "
                 "read), at no staging cost (the free heap at the block's offset); a later hook's write into a row "
                 "already read is not seen: the rows of this class are CPython-right and no pin remains"}


def check_pins(family: str, cases: list[dict], is_residual) -> None:
    """The committed pins (raw records) are exactly what this run produces. `E29D5_REPIN=1` rewrites them."""
    now = pin_table(cases, is_residual)
    data = json.loads(PINS.read_text(encoding="utf-8")) if PINS.exists() else {}
    if _os.environ.get("E29D5_REPIN") == "1":
        data["about"] = ABOUT
        data[family] = now
        PINS.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return
    assert data.get(family, {}) == now, f"{family}: the residual pins moved ({len(data.get(family, {}))} pinned, {len(now)} now)"
    about = data.get("about", {})
    assert about == ABOUT and all(about.get(k) for k in ("owner", "remedy", "gone-by"))


def _bits(x: float) -> str:
    import struct
    return struct.pack(">d", x).hex()


def matches_declared(rt: str, value, raw: dict | None) -> bool:
    """A JS side's raw record against CPython's value of a DECLARED return / element type (the JS caller's contract: a
    `float` crosses as a Number, or the runtime's float box, of exactly CPython's bits; an `int` as a Number when it is a
    safe integer, else a BigInt, exactly; a `bool` as a boolean; a `str` as the same string; `None` as undefined)."""
    if raw is None or raw.get("js") == "error":
        return False
    if rt == "float":
        return raw.get("js") == "number" and raw.get("bits") == _bits(float(value)) and isinstance(value, float)
    if rt == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if abs(value) <= 2 ** 53 - 1:
            return raw.get("js") == "number" and raw.get("boxed") is False and raw.get("bits") == _bits(float(value))
        return raw.get("js") == "bigint" and raw.get("digits") == str(value)
    if rt == "bool":
        return raw.get("js") == "boolean" and raw.get("v") is value
    if rt == "str":
        return raw.get("js") == "string" and raw.get("v") == value
    if rt == "None":
        return raw.get("js") == "undefined" and value is None
    raise AssertionError(f"no declared compare for {rt}")
