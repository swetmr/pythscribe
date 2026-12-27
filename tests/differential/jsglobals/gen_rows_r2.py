#!/usr/bin/env python3
"""#730 round 2: the rename of a module-level binding (round 1) applies to that binding and its references only,
never to another namespace that spells the same identifier. One row per (emitter site, name, host), against
CPython (PYTHS_ORACLE_PYTHON); the name axis, the hosts, the batching and the verdicts are gen_rows.py's (the
1308 names derived from a bundle). Every program binds each name at module level (`NAME = ('m', i)`, or a module
`def NAME` for `def_beside_method`), so the round-1 escape is active, then uses the same identifier in the site's
own namespace and reads the module binding back.

Usage: gen_rows_r2.py --bin LABEL=PATH[@FAULT] ... --out DIR   (the flags of gen_rows.py)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_rows as g  # noqa: E402


def site(kind, n, i, host):
    mod = f"{n} = ('m', {i})\n"
    c = f"_C{i}"
    if kind == "method":
        return mod + (
            f"class {c}:\n    def {n}(self):\n        \"\"\"A doc {i}.\"\"\"\n        return {i}\n"
            f"class {c}b({c}):\n    def {n}(self):\n        \"\"\"B doc.\n\n        more.\n        \"\"\"\n"
            f"        return super().{n}() + 1\n"
            f"print({i}, {c}.{n}.__doc__, {c}b.{n}.__doc__, {c}b().{n}(), {c}.{n}.__name__, {c}b.{n}.__qualname__,"
            f" getattr({c}(), '{n}')(), hasattr({c}, '{n}'), {n})\n")
    if kind == "def_beside_method":
        return (f"def {n}(s):\n    \"\"\"F {i}.\"\"\"\n    return ('f', s)\n"
                f"class {c}:\n    def {n}(self):\n        \"\"\"M {i}.\"\"\"\n        return {n}({i})\n"
                f"print({i}, {c}.{n}.__doc__, {n}.__doc__, {c}().{n}(), {n}.__name__)\n")
    if kind == "static_class_method":
        return mod + (
            f"class {c}:\n    @staticmethod\n    def {n}(a):\n        \"\"\"S {i}.\"\"\"\n        return ('s', a)\n"
            f"class {c}k:\n    @classmethod\n    def {n}(cls, a):\n        \"\"\"K {i}.\"\"\"\n"
            f"        return (cls.__name__, a)\n"
            f"print({i}, {c}.{n}.__doc__, {c}k.{n}.__doc__, {c}.{n}(1), {c}k.{n}(2), {c}().{n}(3),"
            f" {c}k().{n}(4), {c}k().{n}.__doc__, {n})\n")
    if kind == "property":
        return mod + (
            f"class {c}:\n    def __init__(self):\n        self._v = {i}\n"
            f"    @property\n    def {n}(self):\n        \"\"\"P {i}.\"\"\"\n        return self._v\n"
            f"    @{n}.setter\n    def {n}(self, v):\n        \"\"\"Setter doc.\"\"\"\n        self._v = v\n"
            f"_o{i} = {c}()\n_o{i}.{n} = 7\n"
            f"print({i}, _o{i}.{n}, {c}.{n}.__doc__, type({c}.{n}).__name__, {n})\n")
    if kind == "class_attr":
        return mod + (
            f"class {c}:\n    {n} = 5\n    def get(self):\n        return self.{n}\n"
            f"print({i}, {c}.{n}, {c}().get(), getattr({c}, '{n}'), {n})\n")
    if kind == "instance_attr":
        return mod + (
            f"class {c}:\n    def __init__(self):\n        self.{n} = {i}\n"
            f"_o{i} = {c}()\nsetattr(_o{i}, '{n}', getattr(_o{i}, '{n}') + 1)\n"
            f"print({i}, _o{i}.{n}, hasattr(_o{i}, '{n}'), vars(_o{i}), {n})\n")
    if kind == "kwarg":
        return mod + (
            f"def _f{i}(a, {n}=0):\n    return (a, {n})\n"
            f"def _k{i}(**kw):\n    return sorted(kw.items())\n"
            f"print({i}, _f{i}(1), _f{i}(1, {n}=2), _f{i}(1, **{{'{n}': 3}}), _k{i}({n}=4), dict({n}=5), {n})\n")
    if kind == "dict_key_string":
        return mod + f"_d{i} = {{'{n}': 1, {n}: 2}}\nprint({i}, _d{i}['{n}'], _d{i}[{n}], '{n}', len('{n}'), {n})\n"
    if kind == "nonlocal_global":
        return mod + (
            f"def _o{i}():\n    {n} = 1\n    def inner():\n        nonlocal {n}\n        {n} += 1\n"
            f"    inner()\n    return {n}\n"
            f"def _g{i}():\n    global {n}\n    return {n}\n"
            f"print({i}, _o{i}(), _g{i}(), {n})\n")
    # (a function-local `def NAME` and a class `NAME` elsewhere in one module are two rows: a call of the def
    # becomes `new NAME` on the base whatever the name -- "Found, not fixed")
    if kind == "nested_def":
        return mod + (
            f"def _o{i}():\n    def {n}():\n        \"\"\"N.\"\"\"\n        return 'inner'\n"
            f"    return {n}(), {n}.__name__, {n}.__doc__\n"
            f"print({i}, _o{i}(), {n})\n")
    if kind == "nested_class":
        return mod + (
            f"def _p{i}():\n    class {n}:\n        pass\n    return {n}.__name__, {n}.__qualname__, repr({n}())[:20]\n"
            f"class {c}:\n    class {n}:\n        v = {i}\n"
            f"print({i}, _p{i}(), {c}.{n}.v, {c}.{n}.__qualname__, {n})\n")
    if kind == "comprehension":
        return mod + (
            f"_l{i} = [{n} * 2 for {n} in range(3)]\n_s{i} = {{{n}: 1 for {n} in 'ab'}}\n"
            f"_g{i} = sum({n} for {n} in range(4))\nprint({i}, _l{i}, _s{i}, _g{i}, {n})\n")
    if kind == "except_var":
        return mod + (
            f"def _e{i}():\n    try:\n        raise ValueError('v{i}')\n    except ValueError as {n}:\n"
            f"        return repr({n})\n"
            f"print({i}, _e{i}(), {n})\n")
    if kind == "import_alias":
        # (a bundle links a sibling module, never the standard library: the keyed `BUNDLE:M` refusal; `run` and
        # `compile` link the standard library, never a sibling module in this harness)
        m = "helper730" if host == "bundle" else "math"
        return mod + (f"def _i{i}():\n    from {m} import floor as {n}\n    return {n}(2.5)\n"
                      f"import {m} as _h{i}\nprint({i}, _i{i}(), _h{i}.floor(3.5), {n})\n")
    if kind == "decorator":
        return (f"_t{i} = []\ndef {n}(f):\n    _t{i}.append(f.__name__)\n    return f\n"
                f"@{n}\ndef _d{i}():\n    \"\"\"D.\"\"\"\n    return 'd'\n"
                f"class {c}:\n    @{n}\n    def m(self):\n        return 'm'\n"
                f"print({i}, _d{i}(), _t{i}, _d{i}.__doc__, {c}().m(), {n}.__name__)\n")
    if kind == "annotation":
        return mod + (
            f"def _a{i}(x: {n}) -> {n}:\n    y: {n} = x\n    return y\n"
            f"class {c}:\n    f: {n} = 3\n"
            f"print({i}, _a{i}(5), {c}.f, {n})\n")
    if kind == "del_name":
        return mod + (
            f"def _l{i}():\n    {n} = 1\n    del {n}\n    try:\n        return {n}\n"
            f"    except NameError as e:\n        return type(e).__name__\n"
            f"print({i}, _l{i}(), {n})\n"
            f"del {n}\n"
            f"try:\n    print({n})\nexcept NameError as e:\n    print({i}, type(e).__name__, e)\n")
    if kind == "match_capture":
        return mod + (
            f"def _m{i}(v):\n    match v:\n        case [1, {n}]:\n            return ('pair', {n})\n"
            f"        case {n}:\n            return ('cap', {n})\n"
            f"print({i}, _m{i}([1, 2]), _m{i}(9), {n})\n")
    raise ValueError(kind)


SITES = ["method", "def_beside_method", "static_class_method", "property", "class_attr", "instance_attr", "kwarg",
         "dict_key_string", "nonlocal_global", "nested_def", "nested_class", "comprehension", "except_var", "import_alias",
         "decorator", "annotation", "del_name", "match_capture"]


_names_program = g.program


def program(kind, names, host):
    if kind not in SITES:  # the name-derivation bundle (gen_rows.main)
        return _names_program(kind, names, host)
    out = []
    for i, n in enumerate(names):
        # each read-back `print(i, ...)` line runs in its own `try` (a private name `__x` is mangled in a class
        # body, so CPython raises AttributeError for it: one name must not decide its batch); the bindings stay
        # at module level, where the round-1 escape applies
        lines = []
        for line in site(kind, n, i, host).splitlines():
            if line.startswith(f"print({i}, "):
                lines += ["try:", "    " + line, "except Exception as _e:",
                          f"    print({i}, 'EXC', type(_e).__name__, _e)"]
            else:
                lines.append(line)
        out.append("\n".join(lines) + "\n")
    out.append(g.work(host))
    return "".join(out)


if __name__ == "__main__":
    g.BINDINGS = SITES
    g.program = program
    sys.exit(g.main())
