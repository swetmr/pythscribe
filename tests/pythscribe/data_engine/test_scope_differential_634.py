"""#634: the compiler's binding inventory (`pyths compile --engine-bindings`, the `pyths.bindings` section every module
carries) against CPython 3.14.7, over a generated scope corpus.

The oracle is what CPython's compiler EMITS for the same text (`Python/symtable.c` decides, `Python/codegen.c`
emits): every name loaded through the globals in a code object that runs when the kernel runs (`LOAD_GLOBAL`; in a
class body `LOAD_NAME` / `LOAD_FROM_DICT_OR_GLOBALS`, which fall through to the globals and builtins), i.e. every
code object of the unit except the module's own and the `__annotate__` functions (an annotation is never evaluated
when the function runs). Plus the #493a `Array` rule (any spelling of `Array`), every `math.<attr>` spelling, and the
`nonascii` flag (any identifier whose NFKC normal form is outside ASCII).

The corpus is the cross product of READ SITES (where a read of `zork` sits: each a `symtable.c` / `codegen.c`
branch -- function body, nested function, lambda, each comprehension part, class body, method, defaults,
decorators, annotations, f-string, match class pattern, except type, with item, augmented assignment, ...) and
BINDERS (how the kernel binds `zork`: each `symtable_add_def` source -- parameter, assignment before / after the read,
`global`, every import form, for / with / except targets, `del`, def / class names, walrus (plain and in a
comprehension), comprehension target, match capture / as, bare annotation). A source CPython rejects is not a case;
a source the pyths parser rejects is counted (the compiler then refuses the kernel: no module, no inventory).

Equality is required (rows where they differ are listed, and must be none). Every planted mutant of the pass
(`bindings.rs`, `--test-fault bindings_*`, a `test-faults` build) turns at least one row RED.
"""
from __future__ import annotations

import ast
import io
import os
import subprocess
import tokenize
import unicodedata
from pathlib import Path

import pytest

from conftest import gate

from m3_common import release_pyths  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
N = "zork"

READS = {
    "body": "    return {N}\n",
    "nested_def": "    def g():\n        return {N}\n    return g\n",
    "nested_own_binding": "    def g():\n        {N} = 1\n        return {N}\n    return g\n",
    "nested_global": "    def g():\n        global {N}\n        return {N}\n    return g\n",
    "nested_nonlocal": "    def g():\n        nonlocal {N}\n        return {N}\n    return g\n",
    "nested_twice": "    def g():\n        def h():\n            return {N}\n        return h\n    return g\n",
    "lambda_body": "    return lambda: {N}\n",
    "lambda_param": "    return lambda {N}: {N}\n",
    "lambda_default": "    return lambda a={N}: a\n",
    "lambda_default_names_param": "    return lambda {N}={N}: {N}\n",
    "nested_default_names_param": "    def g({N}={N}):\n        return {N}\n    return g\n",
    "nested_decorator_names_param": "    @{N}\n    def g({N}):\n        return {N}\n    return g\n",
    "nested_decorator_names_local": "    @{N}\n    def g():\n        {N} = 1\n        return {N}\n    return g\n",
    "listcomp_elt": "    return [{N} for _i in x]\n",
    "setcomp_elt": "    return {{{N} for _i in x}}\n",
    "dictcomp_key": "    return {{{N}: _i for _i in x}}\n",
    "genexp_elt": "    return list({N} for _i in x)\n",
    "comp_first_iter": "    return [_i for _i in {N}]\n",
    "comp_later_iter": "    return [_j for _i in x for _j in {N}]\n",
    "comp_if": "    return [_i for _i in x if {N}]\n",
    "comp_target": "    return [{N} for {N} in x]\n",
    "comp_nested": "    return [[{N} for _j in _i] for _i in x]\n",
    "walrus_in_comp_then_read": "    y = [({N} := _i) for _i in x]\n    return {N}\n",
    "walrus_in_comp_read_inside": "    return [({N} := _i) + {N} for _i in x]\n",
    "class_body": "    class C:\n        y = {N}\n    return C\n",
    "class_binds_then_reads": "    class C:\n        y = {N}\n        {N} = 1\n    return C\n",
    "class_binds_method_reads": "    class C:\n        {N} = 1\n        def f(self):\n            return {N}\n    return C\n",
    "class_comp": "    class C:\n        {N} = 1\n        y = [{N} for _i in x]\n    return C\n",
    "class_comp_first_iter": "    class C:\n        {N} = 1\n        y = [_i for _i in {N}]\n    return C\n",
    "class_base": "    class C({N}):\n        pass\n    return C\n",
    "method_body": "    class C:\n        def f(self):\n            return {N}\n    return C\n",
    "nested_default": "    def g(a={N}):\n        return a\n    return g\n",
    "nested_decorator": "    @{N}\n    def g():\n        return 1\n    return g\n",
    "class_decorator": "    @{N}\n    class C:\n        pass\n    return C\n",
    "param_annotation": "    def g(a: {N}):\n        return a\n    return g\n",
    "return_annotation": "    def g() -> {N}:\n        return 1\n    return g\n",
    "local_annotation": "    y: {N} = 1\n    return y\n",
    "class_annotation": "    class C:\n        y: {N} = 1\n    return C\n",
    "fstring": "    return f\"{{{N}}}\"\n",
    # the f-string constructs the parser lowers to a runtime-helper call (`$rt:pyStr` / `pyRepr` / `pyAscii` /
    # `pyFormatSpec` / `pyFixed` / `pyFormatDynamic`): the helper is no read (CPython: `CONVERT_VALUE`,
    # `FORMAT_SIMPLE` / `FORMAT_WITH_SPEC`), its arguments are
    "fstring_conv_s": "    return f\"{{{N}!s}}\"\n",
    "fstring_conv_r": "    return f\"{{{N}!r}}\"\n",
    "fstring_conv_a": "    return f\"{{{N}!a}}\"\n",
    "fstring_spec_static": "    return f\"{{{N}:>8}}\"\n",
    "fstring_spec_fixed": "    return f\"{{{N}:.2f}}\"\n",
    "fstring_spec_dynamic": "    return f\"{{x:{{{N}}}}}\"\n",
    "fstring_spec_dynamic_value": "    return f\"{{{N}:{{x}}}}\"\n",
    "fstring_conv_spec": "    return f\"{{{N}!r:>8}}\"\n",
    "fstring_conv_dynamic": "    return f\"{{x!s:{{{N}}}}}\"\n",
    "fstring_nested": "    return f\"{{f'{{{N}!r}}'!s}}\"\n",
    "fstring_call_arg": "    return f\"{{len({N})!s:.3}}\"\n",
    "fstring_debug": "    return f\"{{{N}=}}\"\n",
    "match_class": "    match x:\n        case {N}():\n            return 1\n    return 0\n",
    "match_value": "    match x:\n        case {N}.v:\n            return 1\n    return 0\n",
    "except_type": "    try:\n        pass\n    except {N}:\n        pass\n    return 0\n",
    "with_item": "    with {N}:\n        pass\n    return 0\n",
    "augassign": "    {N} += 1\n    return 0\n",
    "subscript_store": "    {N}[0] = 1\n    return 0\n",
    "attr_store": "    {N}.a = 1\n    return 0\n",
    "call_kw": "    return x(a={N})\n",
    "starred": "    return [*{N}]\n",
    "slice": "    return x[{N}:]\n",
    "math_attr": "    return math.{N}(x)\n",
    "array_annotation": "    def g(a: Array[{N}]):\n        return a\n    return g\n",
}
BINDERS = {
    "none": ("", ""),
    "param": ("PARAM", ""),
    "assign_before": ("    {N} = 1\n", ""),
    "assign_after": ("", "    {N} = 1\n"),
    "global": ("    global {N}\n", ""),
    "global_assign": ("    global {N}\n    {N} = 1\n", ""),
    "import": ("    import {N}\n", ""),
    "import_dotted": ("    import {N}.sub\n", ""),
    "import_as": ("    import os as {N}\n", ""),
    "from_import": ("    from os import {N}\n", ""),
    "from_import_as": ("    from os import path as {N}\n", ""),
    "for_target": ("    for {N} in x:\n        pass\n", ""),
    "for_tuple_target": ("    for _a, *{N} in x:\n        pass\n", ""),
    "with_as": ("    with x as {N}:\n        pass\n", ""),
    "except_as": ("    try:\n        pass\n    except Exception as {N}:\n        pass\n", ""),
    "del": ("    del {N}\n", ""),
    "def": ("    def {N}():\n        pass\n", ""),
    "class": ("    class {N}:\n        pass\n", ""),
    "walrus": ("    if ({N} := 1):\n        pass\n", ""),
    "walrus_in_comp": ("    [({N} := _i) for _i in x]\n", ""),
    "comp_target_only": ("    [{N} for {N} in x]\n", ""),
    "match_capture": ("    match x:\n        case {N}:\n            pass\n", ""),
    "match_as": ("    match x:\n        case [1] as {N}:\n            pass\n", ""),
    "match_star": ("    match x:\n        case [*{N}]:\n            pass\n", ""),
    "annassign_bare": ("    {N}: int\n", ""),
    "lambda_assign": ("    {N} = lambda: 1\n", ""),
}
# a few spellings outside ASCII (CPython NFKC-normalizes them; the compiler marks the unit and the runtime refuses)
NONASCII = [
    "def k(x):\n    \u03c0 = 1\n    return \u03c0\n",
    "def k(x):\n    return x.\u00e9\n",
    "def k(\u00e9):\n    return 1\n",
    "def k(x):\n    return \uff52ound(x)\n",
]


def corpus() -> list[tuple[str, str]]:
    out = []
    for rname, rt in READS.items():
        for bname, (pre, post) in BINDERS.items():
            params = "x" if pre != "PARAM" else f"x, {N}"
            pre = "" if pre == "PARAM" else pre
            body = pre.format(N=N) + rt.format(N=N) + post.format(N=N)
            src = ("import math\n\n\n" if rname == "math_attr" else "") + f"def k({params}):\n" + body
            out.append((f"{rname}/{bname}", src))
    for i, src in enumerate(NONASCII):
        out.append((f"nonascii/{i}", src))
    out.extend(fstring_corpus())
    return out


# Every construct that introduces a runtime-helper reference, crossed with argument shapes that read builtins and
# `math` (and one that reads nothing global): the helper must add no name, its argument's reads must all be there.
FSTRING_CONSTRUCTS = {
    "conv_s": "f\"{{{A}!s}}\"", "conv_r": "f\"{{{A}!r}}\"", "conv_a": "f\"{{{A}!a}}\"",
    "spec_static": "f\"{{{A}:>12}}\"", "spec_fixed": "f\"{{{A}:.3f}}\"", "spec_grouping": "f\"{{{A}:,}}\"",
    "spec_exp": "f\"{{{A}:08.2e}}\"", "spec_dynamic": "f\"{{{A}:{{w}}}}\"",
    "spec_dynamic_nested": "f\"{{{A}:>{{w}}.{{p}}}}\"", "conv_spec": "f\"{{{A}!r:^9}}\"",
    "conv_dynamic": "f\"{{{A}!s:{{w}}}}\"", "nested": "f\"{{f'{{{A}!r}}'!s:>4}}\"",
    "two_parts": "f\"{{{A}!s}}-{{{A}:.1f}}\"", "debug": "f\"{{{A}=}}\"",
}
FSTRING_ARGS = {
    "param": "x", "builtin": "len(x)", "math": "math.exp(x)", "math_const": "math.pi * x", "round": "round(x, 2)",
    "abs_float": "abs(float(x))", "comp": "[str(_i) for _i in x]", "lambda": "(lambda: max(x))()",
}


def fstring_corpus() -> list[tuple[str, str]]:
    out = []
    for cname, ct in FSTRING_CONSTRUCTS.items():
        for aname, a in FSTRING_ARGS.items():
            expr = ct.format(A=a)
            out.append((f"fstring/{cname}/{aname}", f"import math\n\n\ndef k(x, w=8, p=2):\n    return {expr}\n"))
    return out


def _code_objects(co, top=True):
    if not top and co.co_name == "__annotate__":
        return
    if not top:
        yield co
    for c in co.co_consts:
        if hasattr(c, "co_code"):
            yield from _code_objects(c, False)


def oracle(src: str) -> dict | None:
    """CPython's inventory of `src` (None when CPython rejects the text)."""
    import dis

    try:
        top = compile(src, "<k>", "exec")
        tree = ast.parse(src)
    except SyntaxError:
        return None
    names = set()
    for co in _code_objects(top):
        for ins in dis.get_instructions(co):
            if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS"):
                names.add(ins.argval)
    # the class-body prologue's `__module__ = __name__` and annotation set-up (`__annotations__`): loads CPython's
    # compiler generates, not reads the program spells
    names = {n for n in names if not (n.startswith("__") and n.endswith("__") and n not in src)}
    nodes = list(ast.walk(tree))
    if any(isinstance(n, ast.Name) and n.id == "Array" for n in nodes):
        names.add("Array")
    attrs = {n.attr for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
             and n.value.id == "math"}
    attrs |= {n.cls.attr for n in nodes if isinstance(n, ast.MatchClass) and isinstance(n.cls, ast.Attribute)
              and isinstance(n.cls.value, ast.Name) and n.cls.value.id == "math"}
    # the flag is about the identifiers the compiler's pass SEES: the pyths lexer NFKC-normalizes every identifier
    # (n621d, CPython's `Parser/pegen.c:_PyPegen_new_identifier`), so a spelling whose normal form is ASCII
    # (`\uff52ound` -> `round`) reaches the pass as the very name CPython binds, and is not marked (RCA_sweep18 A39)
    toks = tokenize.generate_tokens(io.StringIO(src).readline)
    nonascii = any(t.type == tokenize.NAME and not unicodedata.normalize("NFKC", t.string).isascii() for t in toks)
    return {"globals": sorted(names), "math": sorted(attrs), "nonascii": nonascii}


def compiler(pyths: Path, src: str, tmp: Path, fault: str | None = None) -> dict | None:
    """The compiler's record of `src` (None when the pyths parser rejects the text)."""
    ps = tmp / "k.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    pre = ["--test-fault", fault] if fault else []
    p = subprocess.run([str(pyths), *pre, "compile", str(ps), "--target", "wasm", "--engine-bindings"],
                       capture_output=True)
    if p.returncode != 0:
        return None
    head, _, rest = p.stdout.partition(b"\nsource ")
    lines = head.decode("utf-8").split("\n")
    assert lines[0] == "pyths.bindings v2" and lines[1].startswith("digest ")
    n, _, body = rest.partition(b"\n")
    assert body == src.encode("utf-8") and int(n) == len(body)
    return {"globals": sorted(x[7:] for x in lines if x.startswith("global ")),
            "math": sorted(x[5:] for x in lines if x.startswith("math ")),
            "nonascii": lines[2] == "nonascii 1"}


def run(pyths: Path, tmp: Path, fault: str | None = None) -> dict:
    rows = {"cases": 0, "cpython_rejects": 0, "pyths_rejects": 0, "equal": 0, "differ": []}
    for cid, src in corpus():
        want = oracle(src)
        if want is None:
            rows["cpython_rejects"] += 1
            continue
        rows["cases"] += 1
        got = compiler(pyths, src, tmp, fault)
        if got is None:
            rows["pyths_rejects"] += 1
            continue
        if want["nonascii"] and got["nonascii"]:
            rows["equal"] += 1  # (CPython NFKC-normalizes; the runtime refuses the unit, whatever it lists)
        elif got == want:
            rows["equal"] += 1
        else:
            rows["differ"].append((cid, got, want))
    return rows


def _test_faults_pyths() -> Path | None:
    env = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    for c in ([Path(env)] if env else []) + [ROOT / "target" / "test-faults" / "release" / "pyths"]:
        if c.is_file():
            return c
    return None


def test_the_compilers_inventory_is_cpythons(tmp_path):
    pyths = release_pyths()
    gate(pyths is not None, "a release `pyths` is required")
    r = run(pyths, tmp_path)
    print(f"SCOPE-634: cases {r['cases']} | equal {r['equal']} | differ {len(r['differ'])} | "
          f"pyths rejects {r['pyths_rejects']} | cpython rejects {r['cpython_rejects']}")
    assert r["cases"] > 1000 and r["equal"] > 900, r
    assert not r["differ"], r["differ"][:10]


def test_every_fstring_kernel_record_is_read_back_and_equals_cpython(tmp_path):
    """Each generated f-string row's record, as the compiler writes it, is ACCEPTED by the runtime reader (a supported
    kernel is not refused for a helper it never reads) and lists exactly CPython's obligation-carrying reads."""
    from pythscribe import _binding_proof as bp

    pyths = release_pyths()
    gate(pyths is not None, "a release `pyths` is required")
    n = 0
    for cid, src in fstring_corpus():
        if oracle(src) is None:
            continue
        ps = tmp_path / "f.ps"
        ps.write_text(src, encoding="utf-8", newline="\n")
        p = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "--engine-bindings"],
                           capture_output=True)
        if p.returncode != 0:
            continue
        inv = bp.parse_inventory(p.stdout, src)
        assert inv[0][:1] != (bp.REFUSED,), (cid, inv)
        want = tuple(x for x in oracle(src)["globals"] if bp.obligation(x) is not None)
        assert inv[0] == want, (cid, inv, want)
        n += 1
    print(f"N634B-FSTRING-READER: rows {n} of {len(fstring_corpus())}")
    assert n >= 0.8 * len(fstring_corpus()), n


BINDINGS_FAULTS = [
    "bindings_class_encloses", "bindings_comp_first_iter_inner", "bindings_walrus_binds_in_comprehension",
    "bindings_walrus_global_ignored",
    "bindings_global_decl_ignored", "bindings_class_local_dropped", "bindings_defaults_inner",
    "bindings_decorators_inner", "bindings_math_attr_dropped", "bindings_import_binds_dotted",
    "bindings_annotation_read", "bindings_enclosing_global_ignored", "bindings_augassign_no_read",
    "bindings_runtime_ref_recorded",
]


@pytest.mark.parametrize("fault", BINDINGS_FAULTS)
def test_control_every_planted_mutant_of_the_pass_is_red(tmp_path, fault):
    pyths = _test_faults_pyths()
    gate(pyths is not None, "a `test-faults` pyths (target/test-faults/release) is required for the mutant rows")
    r = run(pyths, tmp_path, fault)
    print(f"MUTANT-634 {fault}: rows killed {len(r['differ'])} of {r['cases'] - r['pyths_rejects']}")
    assert r["differ"], f"mutant {fault} survived the generated corpus"


def test_control_the_nonascii_flag_is_checked_after_normalization(tmp_path):
    """RCA_sweep18 A39 paired control. The raw-token oracle (pre-fix) marks `\uff52ound` non-ASCII while the compiler,
    which sees the NFKC-normalized `round`, does not: under it that row is RED. The fixed oracle still requires the flag
    on every spelling whose normal form stays outside ASCII: a record with the flag dropped on such a row is RED."""
    pyths = release_pyths()
    gate(pyths is not None, "a release `pyths` is required")

    def raw(src):
        return any(t.type == tokenize.NAME and not t.string.isascii()
                   for t in tokenize.generate_tokens(io.StringIO(src).readline))

    stale, kept = 0, 0
    for src in NONASCII:
        want, got = oracle(src), compiler(pyths, src, tmp_path)
        if want is None or got is None:
            continue
        if raw(src) and not want["nonascii"]:
            # the pre-fix oracle's verdict on this row: it wants the flag, the record lacks it -> RED
            assert not got["nonascii"] and {**want, "nonascii": True} != got, (src, got, want)
            stale += 1
        if want["nonascii"]:
            # the planted record (flag dropped) is neither "both marked" nor equal -> RED
            dropped = {**got, "nonascii": False}
            assert got["nonascii"] and dropped != want, (src, got, want)
            kept += 1
    assert stale and kept, (stale, kept)
