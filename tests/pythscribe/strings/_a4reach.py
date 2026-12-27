"""The MUTANT-REACHABILITY rule of validation.md (preamble, r2; codex r1 B1/B2) as a failing check -- V-A4-0.

"A pairing is valid only if its named witness executes the code its mutant changes." Every mutant/witness pairing
of validation.md section G is listed in PAIRINGS below, keyed per (lowering, arm) (section T item 25):

  arm "walk"        the mutant sits in the code-point walk (or changes behaviour only on non-ASCII input): at least
                    one RED witness must run that lowering on a NON-ASCII view, and the pairing must name an ASCII
                    twin of the same lowering, GREEN (the non-ASCII input is the discriminator).
  arm "shared"      code both arms share (binding, counting, padding arithmetic, the raise primitive): a RED witness
                    on EACH arm (an ASCII and a non-ASCII receiver) of that lowering.
  arm "output"      a producer's finish (the flag / cplen it writes): a RED witness of that lowering whose OUTPUT is
                    non-ASCII (the propagated flag is wrong only then).
  arm "probe"       a state no correct build creates (a flag outside {0, 1}, an unwritten header field over non-zero
                    memory): the pairing must name the test-only probe or heap poison that creates it.
  arm "any"         reached on either arm by construction (an address-0 read, a call-target change): one RED witness.
  arm "structural"  no flag arm at all (a seal / provenance scan, the codec, the ABI layout, an admission leg, the
                    version legs, the number codec): the pairing names its reason.

THE A4-0 FORM. Until the A4-O test-faults build exists, the arm a witness reaches is PREDICTED from R-A4-50 ("a
lowering tests the view's flag once per operation and takes the byte arm for the whole operation only when it is 1";
the flag is 1 iff the view's bytes are all ASCII): a receiver that is all-ASCII reaches the fast arm, any other the
walk. A4-O replaces `reached_arm` with the MEASURED per-(lowering, arm) counters of the unmutated run; the table and
the rule stay. The witness's lowering is read from its expression (the method name / subscript / slice / comparison /
`len` / `+`), so a witness of `find` can never satisfy a pairing on `index` (section T item 25).
"""
from __future__ import annotations

import ast

WITNESS_DOES_NOT_REACH = "witness does not reach mutant"


def _w(expr, lowering=None, receiver=None, out=None):
    return {"expr": expr, "lowering": lowering, "receiver": receiver, "out": out}


def _p(row, mutant, lowering, arm, red=(), green=(), probe=None, reason=None):
    return {"row": row, "mutant": mutant, "lowering": lowering, "arm": arm,
            "red": [x if isinstance(x, dict) else _w(x) for x in red],
            "green": [x if isinstance(x, dict) else _w(x) for x in green], "probe": probe, "reason": reason}


PAIRINGS = [
    # V-A4-0 (the generator mutants are the harness's own controls)
    _p("V-A4-0", "ascii-only-generator", "*", "structural", reason="the generator's branch-count assertion"),
    _p("V-A4-0", "shrunk-corpus", "*", "structural", reason="the pinned per-family row count"),
    # V-A4-1
    _p("V-A4-1", "missing-finish", "replace", "probe", red=[_w("k('éb')", "replace", "éb")], probe="heap-poison"),
    _p("V-A4-1", "loose-flag-test", "*", "probe", red=["'éx'[1]", "'éx'.find('x')"], probe="walk-flag-probe"),
    _p("V-A4-1", "lying-flag", "getitem", "walk", red=["'éx'[1]"], green=["'ax'[1]"]),
    _p("V-A4-1", "lying-cplen", "len", "walk", red=["len('é')"], green=["len('a')"]),
    _p("V-A4-1", "finish-before-fill", "*", "probe", red=[_w("k('éb') (call 2)", "replace", "éb")],
       probe="heap-poison"),
    _p("V-A4-1", "propagated-flag", "replace", "output", red=[_w("'a'.replace('a', 'é')[0]", "replace", "a", "é")]),
    # V-A4-2
    _p("V-A4-2", "forge-plant", "*", "structural", reason="the in-crate syn seal scan"),
    _p("V-A4-2", "forge-behind-merge/call/list/local", "*", "structural", reason="the converse provenance test"),
    _p("V-A4-2", "derive-Clone", "*", "structural", reason="the seal scan"),
    _p("V-A4-2", "unnarrowed-use", "len", "any", red=[_w("k2('')", "len", "")]),
    # V-A4-3
    _p("V-A4-3", "call-the-wrapper", "*", "any", red=[_w("k('aab')", "slice", "aab")]),
    _p("V-A4-3", "literal-in-global", "concat", "probe", red=[_w("lit('b') (poisoned)", "concat", "b")],
       probe="heap-poison"),
    _p("V-A4-3", "lone-surrogate-literal-admitted", "*", "structural", reason="the admission unit leg"),
    # V-A4-4 / V-A4-5 (codec and layout: no flag arm)
    *[_p("V-A4-4", m, "*", "structural", reason="the scalar host codec (no flag arm)")
      for m in ("replacement-encoder", "lenient-decoder", "copy-drift", "zero-is-empty", "bom-stripped")],
    _p("V-A4-5", "host-skips-str-field", "*", "structural", reason="the per-host layout check"),
    _p("V-A4-5", "history-unappended", "*", "structural", reason="the ABI-history pin"),
    # V-A4-6
    _p("V-A4-6", "byte-index", "getitem", "walk", red=["'éx'[1]"], green=["'ax'[1]"]),
    _p("V-A4-6", "utf16-offset", "find", "walk", red=["'\U0001d538x'.find('x')"], green=["'ax'.find('x')"]),
    _p("V-A4-6", "no-convert", "find", "walk", red=["'éx'.find('x')"], green=["'ax'.find('x')"]),
    _p("V-A4-6", "utf16-order", "compare", "walk", red=["'￿' < '\U0001d538'"], green=["'a' < 'b'"]),
    _p("V-A4-6", "naive-center", "center", "shared", red=["'ab'.center(5)", "'éb'.center(5)"]),
    _p("V-A4-6", "maxsplit-dropped", "split", "shared", red=["'a,b,,c'.split(',', 2)", "'é,b,,c'.split(',', 2)"]),
    # V-A4-7 (T-26: M1 and M2 name the ASCII twin too)
    _p("V-A4-7", "M1", "find", "walk", red=["'éx'.find('x')"], green=["'abx'.find('x')"]),
    _p("V-A4-7", "M2", "find", "walk", red=["'éx'.find('x')"], green=["'abx'.find('x')"]),
    _p("V-A4-7", "M4", "find", "walk", red=["'éax'.find('x')"], green=["'abx'.find('x')"]),
    _p("V-A4-7", "pin-dropped", "*", "structural", reason="the #guard pin count"),
    # V-A4-8
    _p("V-A4-8", "kw-dropped", "split", "shared",
       red=["'a,b,c'.split(',', maxsplit=1)", "'é,b,c'.split(',', maxsplit=1)"]),
    _p("V-A4-8", "dict-positional-admitted", "*", "structural", reason="the admission leg"),
    _p("V-A4-8", "positional-only-accepts-kw", "*", "structural", reason="the admission leg"),
    # V-A4-9
    _p("V-A4-9", "version-specific-admitted", "*", "structural", reason="the per-minor CPython legs"),
    # V-A4-10 (number mutants have no flag arm; byte-width is a walk mutant)
    *[_p("V-A4-10", m, "*", "structural", reason="the number codec (no flag arm)")
      for m in ("half-away", "17-digit-repr", "exp-threshold")],
    _p("V-A4-10", "byte-width", "format_spec", "walk", red=[_w("f'{\"é\":>3}'", "format_spec", "é")],
       green=[_w("f'{\"a\":>3}'", "format_spec", "a")]),
    # V-A4-11 / 12 / 13 (slot, result-column and memory mutants: no flag arm)
    *[_p("V-A4-11", m, "*", "structural", reason="the engine slot desugarer (no flag arm)")
      for m in ("annotation-trust", "missing-is-falsy", "nan-as-none", "operand-collapsed", "over-refusal")],
    *[_p("V-A4-12", m, "*", "structural", reason="the utf8 result column (no flag arm)")
      for m in ("always-fast-path", "generic-none", "offset-unrebased", "all-null-as-Null")],
    _p("V-A4-13", "no-row-reset", "*", "structural", reason="the per-row memory bound"),
    _p("V-A4-13", "reset-over-result", "*", "structural", reason="the per-row memory bound"),
    # V-A4-14 ... V-A4-17
    _p("V-A4-14", "auto-admits-str", "*", "structural", reason="the routing SPOT + the corpus routing table"),
    _p("V-A4-15", "always-emit-str", "*", "structural", reason="byte identity of the numeric corpus"),
    _p("V-A4-16", "name-dropped", "*", "structural", reason="G-A1's _LOWERED_NAMES"),
    _p("V-A4-17", "arm-restored", "*", "structural", reason="the planted-admission ICE leg"),
    # V-A4-18
    _p("V-A4-18", "literal-derived", "*", "structural", reason="the message text table across minors"),
    _p("V-A4-18", "type-collapsed", "getitem", "shared", red=["'ab'[9]", "'éb'[9]"]),
    # V-A4-20 ... V-A4-23
    _p("V-A4-20", "emit-all-helpers", "*", "structural", reason="the per-kernel helper-set assertion"),
    _p("V-A4-21", "byte-index (mask_s)", "flagship", "walk", red=[_w("mask_s('555-123-456é7')", "flagship", "555-123-456é7")],
       green=[_w("mask_s('(555) 123-4567')", "flagship", "(555) 123-4567")]),
    _p("V-A4-21", "ascii-corpus", "*", "structural", reason="the corpus pin"),
    _p("V-A4-22", "no-grow", "*", "probe", red=[_w("append x1000", "list", "é,é")], probe="heap-poison"),
    _p("V-A4-22", "list-forge", "*", "structural", reason="the provenance test (+ its poisoned first call)"),
    _p("V-A4-22", "loop-var-forge", "*", "structural", reason="the provenance test (+ its poisoned first call)"),
    _p("V-A4-23", "status-drop (per host)", "*", "structural", reason="the V-X1 comparator"),
]

# The selftests of the rule (V-A4-0): each must be REJECTED.
SELFTEST_PAIRINGS = {
    # r1's pairing, kept as the rule's own negative control: an ASCII witness never runs the walk M4 is planted in
    "unreachable-witness": _p("selftest", "M4 x 'abx'", "find", "walk", red=["'abx'.find('x')"]),
    # section T item 25: a witness reaching the walk of `find` does not satisfy a pairing on `index`
    "cross-lowering-witness": _p("selftest", "M4 on index", "index", "walk", red=["'éax'.find('x')"],
                                 green=["'abx'.index('x')"]),
}

_CMP = {ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq}


def parse_witness(expr: str) -> tuple[str | None, str | None]:
    """(lowering, receiver) of a plain witness expression; (None, None) when it is not a plain string operation."""
    try:
        node = ast.parse(expr, mode="eval").body
    except SyntaxError:
        return None, None

    def const(n):
        return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and const(node.func.value) is not None:
        return node.func.attr, const(node.func.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len" and node.args:
        return "len", const(node.args[0])
    if isinstance(node, ast.Subscript) and const(node.value) is not None:
        return ("slice" if isinstance(node.slice, ast.Slice) else "getitem"), const(node.value)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _CMP:
        a, b = const(node.left), const(node.comparators[0])
        if a is not None and b is not None:
            return "compare", a + b    # the comparison reads both views
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = const(node.left), const(node.right)
        if a is not None and b is not None:
            return "concat", a + b
    return None, None


def witness_facts(w: dict) -> tuple[str | None, str | None]:
    low, recv = parse_witness(w["expr"])
    return (w.get("lowering") or low), (w["receiver"] if w.get("receiver") is not None else recv)


def reached_arm(receiver: str) -> str:
    """THE A4-0 arm predictor (R-A4-50): the flag is 1 iff every byte is ASCII; flag 1 -> the fast arm."""
    return "fast" if all(c < "\x80" for c in receiver) else "walk"


def pairing_problems(p: dict) -> list[str]:
    tag = f"{p['row']} {p['mutant']} [{p['lowering']}/{p['arm']}]"
    arm = p["arm"]
    if arm == "structural":
        return [] if p.get("reason") else [f"{tag}: a structural pairing must name its reason"]
    if arm == "probe":
        if not p.get("probe"):
            return [f"{tag}: needs a state no correct build creates; the pairing must name its probe / heap poison"]
        return [] if p["red"] else [f"{tag}: no RED witness"]
    probs = []
    facts = []
    for w in p["red"]:
        low, recv = witness_facts(w)
        if low is None or recv is None:
            probs.append(f"{tag}: witness {w['expr']!r} names no lowering / receiver")
            continue
        if p["lowering"] != "*" and low != p["lowering"]:
            probs.append(f"{tag}: {WITNESS_DOES_NOT_REACH}: {w['expr']!r} runs `{low}`, the mutant is in "
                         f"`{p['lowering']}` (per-(lowering, arm) key, section T item 25)")
            continue
        facts.append((w, reached_arm(recv)))
    if not p["red"]:
        probs.append(f"{tag}: no RED witness")
    arms = {a for _, a in facts}
    if arm == "walk":
        if "walk" not in arms:
            probs.append(f"{tag}: {WITNESS_DOES_NOT_REACH}: no RED witness reaches the walk arm "
                         f"(reached: {sorted(arms) or 'none'}; the fast arm never runs the walk's code)")
        twins = [witness_facts(w) for w in p["green"]]
        if not twins:
            probs.append(f"{tag}: a walk-arm (non-ASCII-only) mutant must name its ASCII twin, GREEN")
        for (low, recv), w in zip(twins, p["green"]):
            if recv is None or reached_arm(recv) != "fast" or (p["lowering"] != "*" and low != p["lowering"]):
                probs.append(f"{tag}: the twin {w['expr']!r} is not an ASCII run of `{p['lowering']}`")
    elif arm == "shared":
        for need in ("fast", "walk"):
            if need not in arms:
                probs.append(f"{tag}: {WITNESS_DOES_NOT_REACH}: a shared-code mutant needs a RED witness on the "
                             f"{need} arm too")
    elif arm == "output":
        if not any(w.get("out") and not all(c < "\x80" for c in w["out"]) for w, _ in facts):
            probs.append(f"{tag}: {WITNESS_DOES_NOT_REACH}: no RED witness produces a non-ASCII output")
    elif arm == "any":
        if not facts:
            probs.append(f"{tag}: no RED witness of the lowering")
    else:
        probs.append(f"{tag}: unknown arm {arm!r}")
    return probs


def check(pairings=None) -> list[str]:
    out = []
    for p in (PAIRINGS if pairings is None else pairings):
        out += pairing_problems(p)
    return out
