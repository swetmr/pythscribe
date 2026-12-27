"""Generate THE builtin type attribute table (J2a round 3, #530) from CPython 3.14 introspection.

For each builtin type the runtime models, every PUBLIC name (no leading underscore) of `dir(T)` and, per
name, the CPython KIND of the object found on the first class of `T.__mro__` whose `vars()` holds it:

  md  method_descriptor           (`bytes.hex`, `list.append`: one object per (type, name))
  cm  classmethod_descriptor      (`float.fromhex`, `int.from_bytes`, `dict.fromkeys`: bound per read)
  sm  staticmethod                (`str.maketrans`, `bytes.maketrans`: the one function)
  gs  getset_descriptor           (`int.real`, `float.imag`: a data descriptor)
  mb  member_descriptor           (`range.start`, `complex.real`: a data descriptor)

plus the OWNER (the type whose `vars()` defines it; `bool.real` is `int.real`). Any other kind is a
generator error (the runtime has no model for it).

A second generated block is the DUNDER table (`__pyTypeDunderTable`): per builtin class -- the types above, the
metatype `type`, every builtin exception class, and the classes of the other values a program holds (`types`'
function / generator / method / module / NoneType ..., the dict views, the builtin iterators) -- the dunder names of its OWN `vars()` with the CPython kind of
each (the kinds above, and `wd` wrapper_descriptor, a slot wrapper; `bn` builtin_function_or_method, `__new__`;
`no` a slot set to None, `list.__hash__`; for a class written in Python, `collections.Counter`, a function is
`md`, a `classmethod` object `cm`, a `property` `gs`). It is what CPython's type lookup walks: the runtime answers a dunder its
representation does not carry by the first row on the receiver's MRO that holds the name, then the metatype's row. The table is written as a marked, generated block
into runtime/src/runtime.js -- the runtime reads it (`__pyTypeAttrTable`), and so does the exhaustive
differential generator (tests/differential/gen_j2a_r3_spots.py). The vendored pip copy follows through
`scripts/prepare_release_payloads.py --vendor`.

    python3.14 scripts/gen_type_attr_table.py          # rewrite the block
    python3.14 scripts/gen_type_attr_table.py --check  # exit 1 when the committed block is stale
"""
import json
import pathlib
import re
import sys

TYPES = ["str", "bytes", "bytearray", "int", "float", "bool", "list", "tuple", "dict", "set", "frozenset",
         "complex", "range", "object"]
KINDS = {
    "method_descriptor": "md",
    "classmethod_descriptor": "cm",
    "staticmethod": "sm",
    "getset_descriptor": "gs",
    "member_descriptor": "mb",
}
ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime" / "src" / "runtime.js"
DUNDER_KINDS = dict(KINDS, wrapper_descriptor="wd", builtin_function_or_method="bn", NoneType="no",
                    # a class written in Python (`collections.Counter`): a function binds like a method descriptor,
                    # a `classmethod` object like a classmethod descriptor, a `property` is a data descriptor
                    function="md", classmethod="cm", property="gs")
BEGIN_D = "// BEGIN GENERATED: builtin type dunder table"
END_D = "// END GENERATED: builtin type dunder table"
BEGIN = "// BEGIN GENERATED: builtin type attribute table"
END = "// END GENERATED: builtin type attribute table"


def build():
    if sys.version_info[:2] != (3, 14):
        sys.exit(f"[gen_type_attr_table] needs CPython 3.14 (the pinned oracle), got {sys.version.split()[0]}")
    table = {}
    for t in TYPES:
        T = eval(t)
        row = {}
        for n in sorted(dir(T)):
            if n.startswith("_"):
                continue
            owner = next(B for B in T.__mro__ if n in vars(B))
            k = type(vars(owner)[n]).__name__
            if k not in KINDS:
                sys.exit(f"[gen_type_attr_table] {t}.{n}: unmodelled kind {k}")
            row[n] = [KINDS[k], owner.__name__]
        table[t] = row
    return table


def dunder_classes():
    """The classes with a dunder row: the modelled types, the metatype, every builtin exception class, and the
    classes of the other builtin values."""
    import builtins
    excs = sorted((v for v in vars(builtins).values() if isinstance(v, type) and issubclass(v, BaseException)),
                  key=lambda c: (len(c.__mro__), c.__name__))
    seen, out = set(), []
    import collections
    import types
    # the classes of the values a program holds that are not named in `builtins`: the `types` module's (function,
    # generator, coroutine, method, module, NoneType, ...), the dict views, the builtin iterators, deque
    others = sorted((v for v in vars(types).values() if isinstance(v, type) and v.__module__ == "builtins"),
                    key=lambda c: c.__name__)
    others += [type(x) for x in ({}.keys(), {}.values(), {}.items(), iter([]), iter(()), iter(""), iter(b""), iter({}),
                                 iter(set()), iter(range(0)), reversed([]), enumerate([]), zip(), map(len, []),
                                 filter(None, []), slice(0), collections.deque(), iter(collections.deque()))]
    others += [collections.defaultdict, collections.OrderedDict, collections.Counter, collections.ChainMap]
    for c in [eval(t) for t in TYPES] + [type] + excs + others:
        if c not in seen:  # (an alias: `IOError is OSError`)
            seen.add(c)
            out.append(c)
    return out


def build_dunders():
    table = {}
    for T in dunder_classes():
        row = {}
        for n, v in sorted(vars(T).items()):
            if not (len(n) > 4 and n.startswith("__") and n.endswith("__")):
                continue
            k = type(v).__name__
            if k == "NoneType" and n != "__hash__" or k in ("str", "tuple", "int", "dict", "mappingproxy", "frozenset"):
                continue  # (class metadata: `__doc__`, `__module__`, `__match_args__`)
            if k not in DUNDER_KINDS:
                sys.exit(f"[gen_type_attr_table] {T.__name__}.{n}: unmodelled dunder kind {k}")
            row[n] = DUNDER_KINDS[k]
        table[T.__name__] = row
    return table


def block_dunders(table):
    lines = [f"{BEGIN_D} (scripts/gen_type_attr_table.py from CPython "
             f"{sys.version.split()[0]}; do not edit -- regenerate)",
             "// Per builtin class: every dunder of its own vars() -> kind (wd slot wrapper, md method_descriptor,",
             "// cm classmethod_descriptor, bn builtin __new__, gs getset_descriptor, mb member_descriptor, no None).",
             "function __pyTypeDunderTable() { return __pyTypeDunderTable.t ??= {"]
    for t, row in table.items():
        lines.append(f"    {json.dumps(t)}: {json.dumps(row, separators=(',', ':'))},")
    lines.append("}; }")
    lines.append("// Per builtin class with a base other than `object`: the names of its MRO after itself, `object` left out")
    lines.append("// (what the walk reads for a class the runtime holds no MRO of).")
    mros = {T.__name__: [B.__name__ for B in T.__mro__[1:-1]] for T in dunder_classes() if len(T.__mro__) > 2}
    lines.append("function __pyTypeDunderMro() { return __pyTypeDunderMro.t ??= "
                 + json.dumps(mros, separators=(',', ':')) + "; }")
    lines.append(END_D)
    return "\n".join(lines)


def parse_dunders(text):
    """The committed dunder table, parsed back out of runtime.js (read by the differential generator)."""
    m = re.search(re.escape(BEGIN_D) + r".*?\n(.*?)\n" + re.escape(END_D), text, re.S)
    if m is None:
        raise SystemExit("[gen_type_attr_table] no generated dunder block in runtime.js")
    rows = re.findall(r'^    ("[^"]+"): (\{.*\}),$', m.group(1), re.M)
    return {json.loads(k): json.loads(v) for k, v in rows}


def block(table):
    lines = [f"{BEGIN} (scripts/gen_type_attr_table.py from CPython "
             f"{sys.version.split()[0]}; do not edit -- regenerate)",
             "// Per builtin type: every public name -> [kind, owner] (md method_descriptor, cm classmethod_descriptor,",
             "// sm staticmethod, gs getset_descriptor, mb member_descriptor; owner = the type whose vars() defines it).",
             "// (a function-cached literal: the type objects install their accessors at load, before a module-level",
             "// const here would be initialized)",
             "function __pyTypeAttrTable() { return __pyTypeAttrTable.t ??= {"]
    for t, row in table.items():
        lines.append(f"    {json.dumps(t)}: {json.dumps(row, separators=(',', ':'))},")
    lines.append("}; }")
    lines.append(END)
    return "\n".join(lines)


def parse(text):
    """The committed table, parsed back out of runtime.js (also used by the differential generator)."""
    m = re.search(re.escape(BEGIN) + r".*?\n(.*?)\n" + re.escape(END), text, re.S)
    if m is None:
        raise SystemExit("[gen_type_attr_table] no generated block in runtime.js")
    body = m.group(1)
    rows = re.findall(r'^    ("[a-z]+"): (\{.*\}),$', body, re.M)
    return {json.loads(k): json.loads(v) for k, v in rows}


def main():
    text = RUNTIME.read_text(encoding="utf-8")
    new = block(build())
    m = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), text, re.S)
    if m is None:
        sys.exit("[gen_type_attr_table] runtime.js has no BEGIN/END GENERATED markers")
    out = text[:m.start()] + new + text[m.end():]
    md = re.search(re.escape(BEGIN_D) + r".*?" + re.escape(END_D), out, re.S)
    if md is None:
        sys.exit("[gen_type_attr_table] runtime.js has no BEGIN/END GENERATED markers for the dunder table")
    out = out[:md.start()] + block_dunders(build_dunders()) + out[md.end():]
    if "--check" in sys.argv:
        if out != text:
            print("[gen_type_attr_table] STALE: runtime.js's builtin type attribute table differs from CPython "
                  "3.14 introspection (run scripts/gen_type_attr_table.py)")
            sys.exit(1)
        print(f"[gen_type_attr_table] OK: {sum(len(r) for r in parse(text).values())} names over {len(TYPES)} types; "
              f"{sum(len(r) for r in parse_dunders(text).values())} dunders over {len(parse_dunders(text))} classes")
        return
    RUNTIME.write_text(out, encoding="utf-8", newline="\n")
    print(f"[gen_type_attr_table] wrote {sum(len(r) for r in build().values())} names over {len(TYPES)} types")


if __name__ == "__main__":
    main()
