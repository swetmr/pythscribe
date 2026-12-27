"""The identity of a builtin exception class: the NAME a program writes, in every position, denotes the class the
runtime raises and `type()` returns.

The case space is generated from CPython, never from a list:

  CLASSES     every name of `builtins` bound to a BaseException subclass (introspection, at generation).
  POSITIONS   the ways a program refers to the class: the bare name, a module alias, a tuple element, a list
              element, a dict value, a parameter default, an argument, a class attribute, a lambda's result, a
              closure cell, the type of a constructed instance; and the base of a subclass, in a program of its
              own (so that no position is resolved by another one's side effect on the module).
  SOURCES     how the exception object comes to exist: `raise X(...)`, `raise X` (the bare class), a construction
              that is never raised, and every TRIGGER whose exception CPython itself raises with that class (the
              trigger table below is bucketed by running each trigger on the generating CPython; an exception of
              a standard-library SUBCLASS is filed under its nearest builtin base, whose cells then record that
              its type is NOT the base).
  OBSERVABLES `is`, `==`, `isinstance`, `issubclass`, `type(e)`, `e.__class__`, `__name__`, `__mro__`, `repr`, `str`,
              membership and dict-key identity, catching through a variable, a tuple and the static clause, a class
              pattern, and a context manager's `__exit__` (the arguments it receives and the suppression).
  SHADOWS     a user binding of the name (a local variable, a parameter, a class statement) keeps CPython's
              meaning: the user's object, and a clause naming it does not catch the builtin.

Every cell is one case; a class's cases share one program per lane (`compile`: the package runtime; `run`: the
inline runtime). The catalogue's value axis (`diffkit.catalogue`) does not apply: the surface is a set of classes,
not of values.

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/exc_class_identity.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/exc_class_identity.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: cells where the build is KNOWN to differ from CPython carry the exact observation and a reason.
`exc_class_identity.pins.json` holds them as RULES over (class, cell, lane): one rule is one reason and one exact
observation (the class name spelled with the file's placeholder), for the classes and cells it lists. Every rule is
expanded here into per-case pins, and `diffkit run` replays each one value for value (a pinned cell that now equals
CPython is RED, so a rule cannot outlive its mechanism). A rule that names no generated cell is refused.
"""
import builtins
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "exc_class_identity.pins.json"
LANES = ("compile", "run")


# PEP 654's classes: no runtime; every program naming one is refused at compile time (`boundary:exception-group`)
GROUP_NAMES = ("BaseExceptionGroup", "ExceptionGroup")


def classes():
    """Every builtin exception class NAME of the generating CPython (aliases included: `IOError` is a name)."""
    return sorted(n for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException))


def cargs_of(name):
    """The argument list of `ctor(name)` (a subclass is constructed with the same arguments)."""
    return ctor(name)[len(name) + 1:-1]


def ctor(name):
    """A construction CPython accepts for the class (its required arguments, read from the class's family)."""
    c = getattr(builtins, name)
    if issubclass(c, UnicodeDecodeError):
        return f'{name}("utf-8", b"x", 0, 1, "r")'
    if issubclass(c, UnicodeEncodeError):
        return f'{name}("utf-8", "x", 0, 1, "r")'
    if issubclass(c, UnicodeTranslateError):
        return f'{name}("x", 0, 1, "r")'
    if issubclass(c, BaseExceptionGroup):
        return f'{name}("g", [ValueError(1)])'
    return f'{name}("m")'


# Expressions that make the RUNTIME raise. The class each one raises is not written here: `trigger_classes` runs
# every trigger on the generating CPython and files it under the class CPython raised.
TRIGGERS = {
    "max_noargs": "max()", "min_noargs": "min()", "chr_noargs": "chr()", "ord_noargs": "ord()",
    "ord_long": "ord('ab')", "len_int": "len(5)", "format_bad": "format(2, 3)", "round_nd": "round(0, 0.0)",
    "bool_ni": "bool(NotImplemented)", "extend_int": "[].extend(3)", "list_int": "list(1)",
    "iter_int": "[x for x in _one]", "sub_int": "_one[0]", "call_none": "_none()", "none_attr": "_none.x",
    "int_attr": "_one.nope", "hash_list": "hash([])", "set_list": "{[]}", "dict_unhash": "{[]: 1}",
    "add_int_str": "1 + 'a'", "str_mul": "'a' * 'b'", "neg_str": "-'a'", "and_float": "1 & 1.5",
    "invert_float": "~1.5", "lshift_float": "1 << 0.1", "lt_str_int": "'a' < 1", "list_lt_int": "[] < 1",
    "bytes_gt": "bytes() > 2", "div0": "1 / 0", "floordiv0": "1 // 0", "mod0": "1 % 0", "fdiv0": "1.5 / 0.0",
    "float_mod0": "1.0 % 0", "divmod0": "divmod(1, 0)", "pow0neg": "0 ** -1", "pow_mod0": "pow(2, 3, 0)",
    "float_pow_ovf": "2.0 ** 10000", "int_too_big_float": "float(10 ** 400)", "int_inf": "int(float('inf'))",
    "exp_ovf": "math.exp(1000)", "int_str": "int('x')", "float_str": "float('x')", "int_nan": "int(float('nan'))",
    "str_index": "'a'.index('b')", "shift_neg": "1 << -1", "chr_neg": "chr(-1)", "int_base": "int('1', 99)",
    "range0": "range(1, 2, 0)", "sqrt_neg": "math.sqrt(-1)", "list_idx": "[][0]", "tuple_idx": "(1,)[5]",
    "str_idx": "'a'[5]", "list_pop": "[].pop()", "dict_key": "{}['k']", "dict_popitem": "{}.popitem()",
    "del_key": "_del_key()", "name_undef": "undefined_name_xyz", "unbound_local": "_unbound_local()",
    "next_empty": "next(iter([]))", "stopiter_gen": "next(x for x in [])", "assert_false": "_assert_false()",
    "bytes_decode": "b'\\xff'.decode()", "gen_throw": "_gen_throw()", "recursion": "_recurse()",
    # raised by standard-library modules (under `pyths run` they load their own copy of the runtime)
    "factorial_neg": "math.factorial(-1)", "td_lt_int": "datetime.timedelta(1) < 1",
    "json_bad": "json.loads('{')",  # a SUBCLASS of a builtin class: filed under its nearest builtin base
    "od_popitem": "collections.OrderedDict().popitem()", "deque_pop": "collections.deque().pop()",
    # an attribute read / write on None through a parameter (the write is the ENGINE's own error), and a closure
    # cell read before its assignment (the engine's TDZ error)
    "param_none_attr": "_attr_of(None)", "param_none_setattr": "_set_attr(None)", "free_var_unbound": "_free_var()",
}

TRIGGER_SETUP = '''import math
import json
import datetime
import collections
_one = 1
_none = None
def _del_key():
    d = {}
    del d['k']
def _unbound_local():
    print(q)
    q = 1
def _assert_false():
    assert False, 'm'
def _gen():
    yield 1
def _gen_throw():
    g = _gen()
    next(g)
    g.throw(TypeError)
def _recurse():
    return _recurse()
def _attr_of(o):
    return o.x
def _set_attr(o):
    o.x = 1
def _free_var():
    def inner():
        return v
    r = inner()
    v = 1
    return r
'''


def trigger_classes():
    """{class name: [trigger tag]}: each trigger filed under the class the generating CPython raises for it."""
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(300)
    out = {}
    try:
        for tag, expr in TRIGGERS.items():
            ns = {}
            exec(TRIGGER_SETUP, ns)
            try:
                eval(expr, ns)
            except BaseException as e:  # noqa: BLE001 (the class is the datum)
                base = next(c for c in type(e).__mro__ if vars(builtins).get(c.__name__) is c)
                out.setdefault(base.__name__, []).append(tag)
            else:
                raise diffkit.DiffkitError(f"trigger {tag!r} ({expr}) does not raise on CPython")
    finally:
        sys.setrecursionlimit(old)
    return out


# ---------------------------------------------------------------------------------------------------- the program
SUB_CLASS = '''class _S({name}):
    pass
'''
SUB_HELPERS = '''def _sub_raise():
    raise _S({cargs})
def _sub_caught():
    try:
        _sub_raise()
    except {name} as e:
        return type(e) is _S
    except BaseException:
        return 'missed'
    return 'no-raise'
'''


def setup_of(name, tags, with_subclass=False):
    """The program of one class. The subclass `class _S(X)` (the BASE-CLASS position) is in a program of its own
    (`with_subclass`): a base-class reference is one more way to name the class, and it must not be what makes
    the other positions of the same module resolve."""
    c = ctor(name)
    cargs = cargs_of(name)
    sub_class = SUB_CLASS.format(name=name) if with_subclass else ""
    sub_helpers = SUB_HELPERS.format(name=name, cargs=cargs) if with_subclass else ""
    trig = "".join(f"def _t_{t}():\n    return {TRIGGERS[t]}\n" for t in tags)
    return TRIGGER_SETUP + f'''
_Root = BaseException
def _raise_inst():
    raise {c}
def _raise_cls():
    raise {name}
def _construct():
    return {c}
{trig}
def _caught(f):
    try:
        f()
    except BaseException as e:
        return e
    return None
def _made(f):
    return f() if f is _construct else _caught(f)

_A = {name}
_T = ({name}, int)
_L = [{name}]
_D = {{'k': {name}}}
def _dflt(c={name}):
    return c
def _arg(c):
    return c
class _Holder:
    K = {name}
def _closure():
    c = {name}
    def inner():
        return c
    return inner
{sub_class}
def _catch_var(c, f):
    try:
        f()
    except c as e:
        return type(e) is c or issubclass(type(e), c)
    except BaseException:
        return 'missed'
    return 'no-raise'
def _catch_tuple(c, f):
    try:
        f()
    except (KeyboardInterrupt, c) as e:
        return isinstance(e, c)
    except BaseException:
        return 'missed'
    return 'no-raise'
def _catch_static(f, i):
    try:
        f()
    except {name} as e:
        return (type(e) is {name}, e.__class__ is {name}, isinstance(e, {name}))[i]
    except BaseException:
        return 'missed'
    return 'no-raise'
def _match(f):
    e = _made(f)
    match e:
        case {name}():
            return True
    return False
class _W:
    def __init__(self, c):
        self.c = c
        self.seen = None
    def __enter__(self):
        return self
    def __exit__(self, t, v, tb):
        if t is None:
            self.seen = ('no-raise',) * 4
            return False
        self.seen = (t is self.c, t is type(v), isinstance(v, self.c), issubclass(t, self.c))
        return issubclass(t, self.c)
def _ctx(c, f, i):
    w = _W(c)
    try:
        with w:
            f()
    except BaseException:
        return ('escaped',) + w.seen
    return (('suppressed',) + w.seen)[i]
{sub_helpers}

def _shadow_local():
    {name} = _Other
    return {name}
def _shadow_param({name}, i):
    try:
        raise {name}("u")
    except {name} as e:
        return (type(e) is {name}, type(e) is _Other)[i]
class _Other(Exception):
    pass
def _shadow_class(i):
    class {name}(Exception):
        marker = 'user'
    try:
        raise {name}("u")
    except {name} as e:
        return (type(e) is {name}, type(e).marker, {name} is _A, e.args)[i]
def _shadow_class_rt(f):
    class {name}(Exception):
        pass
    try:
        f()
    except {name}:
        return 'caught-by-user-class'
    except _Root as e:
        return type(e).__name__
    return 'no-raise'
'''


POSITIONS = {
    "name": "{N}", "alias": "_A", "tuple": "_T[0]", "list": "_L[0]", "dict": "_D['k']", "default": "_dflt()",
    "arg": "_arg({N})", "attr": "_Holder.K", "lambda": "(lambda: {N})()", "closure": "_closure()()",
}

# the BASE-CLASS position: the name inside `class _S(X)`, observed through the subclass
BASE_OBS = {
    "issubclass": "issubclass(_S, {N})", "instance": "isinstance(_S({A}), {N})", "type": "type(_S({A})) is _S",
    "not_exact": "type(_S({A})) is {N}", "caught": "_sub_caught()", "bases_is": "_S.__bases__[0] is {N}",
    "mro_is": "_S.__mro__[1] is {N}", "base_is": "_S.__base__ is {N}",
    "raised_instance": "isinstance(_made(_sub_raise), {N})",
}

# observables of the class object R alone
CLASS_OBS = {
    "is_name": "{R} is {N}", "eq_name": "{R} == {N}", "name": "{R}.__name__",
    "qualname": "{R}.__qualname__", "str": "str({R})", "repr": "repr({R})", "is_type": "type({R}) is type",
    "mro": "[c.__name__ for c in {R}.__mro__]", "sub_self": "issubclass({R}, {R})",
    "sub_base": "issubclass({R}, BaseException)",
    "hash": "{{{R}: 1}}[{N}]", "in": "{N} in ({R}, int)",
}

# observables of the class object R against an exception e that source F produced
EXC_OBS = {
    "type_is": "type(_made({F})) is {R}", "type_eq": "type(_made({F})) == {R}",
    "class_is": "_made({F}).__class__ is {R}", "isinstance": "isinstance(_made({F}), {R})",
    "isinstance_tuple": "isinstance(_made({F}), (int, {R}))", "issubclass": "issubclass(type(_made({F})), {R})",
    "type_in": "type(_made({F})) in ({R},)", "type_key": "{{{R}: 'hit'}}.get(type(_made({F})), 'miss')",
    "catch_var": "_catch_var({R}, {F})", "catch_tuple": "_catch_tuple({R}, {F})",
    "exit_outcome": "_ctx({R}, {F}, 0)", "exit_t_is": "_ctx({R}, {F}, 1)", "exit_t_type_v": "_ctx({R}, {F}, 2)",
    "exit_isinstance": "_ctx({R}, {F}, 3)", "exit_issubclass": "_ctx({R}, {F}, 4)",
}

# observables of the exception alone (no position)
SOURCE_OBS = {
    "type_name": "type(_made({F})).__name__", "type_repr": "repr(type(_made({F})))",
    "type_twice": "type(_made({F})) is type(_made({F}))",
    "type_self": "(lambda e: type(e) is type(e))(_made({F}))",
    "type_class": "(lambda e: type(e) is e.__class__)(_made({F}))",
    "static_type": "_catch_static({F}, 0)", "static_class": "_catch_static({F}, 1)",
    "static_isinstance": "_catch_static({F}, 2)", "match": "_match({F})",
    "args_type": "type(_made({F}).args).__name__", "args": "_made({F}).args",
    "base_caught": "isinstance(_made({F}), BaseException)",
}

SHADOW_OBS = {
    "local": "_shadow_local() is _Other", "param_is": "_shadow_param(_Other, 0)",
    "param_other": "_shadow_param(_Other, 1)",
    "after": "{N} is _A",  # the module's own meaning of the name is untouched by a function's binding
    "class_is": "_shadow_class(0)", "class_marker": "_shadow_class(1)", "class_not_builtin": "_shadow_class(2)",
    "class_args": "_shadow_class(3)",
}


# ------------------------------------------------------------------------------- the boundaries (#619)
# An exception object reaches Python-visible code at more boundaries than a compiled `except`: a value handed back
# by `asyncio.gather(..., return_exceptions=True)` (no catch ran), the same object re-raised through other handlers
# after its type was taken (a RETAINED alias: its class must not change under it, whichever runtime copy raised it;
# under `pyths run` the stdlib modules raise through the package copy while the program holds the inline copy), a
# generator's `throw`, and a context manager. Every BOUNDARY_TRIGGER crosses every boundary; the class each one
# raises is read on the generating CPython (never written here).
BOUNDARY_TRIGGERS = {
    "floordiv0": "1 // 0", "max_noargs": "max()", "int_str": "int('x')", "list_idx": "[][0]", "dict_key": "{}['k']",
    "sqrt_neg": "math.sqrt(-1)", "json_bad": "json.loads('{')", "len_int": "len(5)", "add_int_str": "1 + 'a'",
    "none_attr": "_none.x", "raise_value": "_raise(ValueError('v'))", "raise_type": "_raise(TypeError('t'))",
    "raise_syntax": "_raise(SyntaxError('s'))", "raise_reference": "_raise(ReferenceError('r'))",
    "raise_tab": "_raise(TabError('t'))", "raise_unienc": "_raise(UnicodeEncodeError('utf-8', 'x', 0, 1, 'r'))",
    "od_popitem": "collections.OrderedDict().popitem()", "name_undef": "undefined_name_xyz",
}
BOUNDARY_SETUP = '''import asyncio
import math
import json
import collections
_none = None
def _raise(e):
    raise e
def _caught(f):
    try:
        f()
    except BaseException as e:
        return e
    return None
async def _co(f):
    return f()
async def _gmain(fs):
    return await asyncio.gather(*[_co(f) for f in fs], return_exceptions=True)
def _retain(f, i):
    e = _caught(f)
    t = type(e)
    try:
        raise e
    except BaseException:
        pass
    try:
        raise e
    except Exception as e2:
        same = e2 is e
    return (type(e) is t, same, isinstance(e, t), type(e).__name__, issubclass(type(e), t))[i]
def _recv():
    try:
        yield 1
    except BaseException as x:
        yield x
def _thrown(f, i):
    e = _caught(f)
    g = _recv()
    next(g)
    r = g.throw(e)
    return (r is e, type(r) is type(e), type(r).__name__)[i]
class _CM:
    def __enter__(self):
        return self
    def __exit__(self, t, v, tb):
        self.seen = (t is type(v), isinstance(v, t), t.__name__)
        return True
def _mt(v, c):
    match v:
        case c():
            return True
    return False
def _dyn(f, c):
    try:
        f()
    except c:
        return 'caught'
    except BaseException as e:
        return type(e).__name__
    return 'no-raise'
def _with(f, i):
    m = _CM()
    with m:
        f()
    return m.seen[i]
'''

# the SyntaxError surface the new class carries (CPython's SyntaxError_init / SyntaxError_str)
SYNTAX_OBS = {
    "str_details": "str(SyntaxError('m', ('dir/f.py', 3, 1, 't')))", "str_noline": "str(SyntaxError('m', ('f', None, 1, 't')))",
    "str_nofile": "str(SyntaxError('m', (None, 3, 1, 't')))", "str_bool_line": "str(SyntaxError('m', ('f', True, 1, 't')))",
    "str_empty": "str(SyntaxError())", "str_three": "str(SyntaxError('a', 'b', 'c'))", "str_int": "str(SyntaxError(5))",
    "attrs": "(lambda e: (e.msg, e.filename, e.lineno, e.offset, e.text, e.end_lineno, e.end_offset, e.print_file_and_line))(SyntaxError('m'))",
    "attrs6": "(lambda e: (e.msg, e.filename, e.lineno, e.offset, e.text, e.end_lineno, e.end_offset, e.args))(SyntaxError('m', ('f', 1, 2, 't', 3, 4)))",
    "short_info": "_caught(lambda: SyntaxError('m', (1, 2)))", "long_info": "_caught(lambda: SyntaxError('m', (1, 2, 3, 4, 5, 6, 7, 8)))",
    "int_info": "_caught(lambda: SyntaxError('m', 5))", "end_no_offset": "_caught(lambda: SyntaxError('m', (1, 2, 3, 4, 5)))",
    "indent_str": "str(IndentationError('m', ('f', 2, 1, 't')))", "tab_mro": "[c.__name__ for c in TabError.__mro__]",
    "ref_repr": "repr(ReferenceError('r'))", "incomplete_base": "issubclass(_IncompleteInputError, SyntaxError)",
}


def boundary_cases(mk):
    ns = {}
    exec(BOUNDARY_SETUP, ns)
    tags = list(BOUNDARY_TRIGGERS)
    setup = BOUNDARY_SETUP + "_FS = [" + ", ".join(f"lambda: {BOUNDARY_TRIGGERS[t]}" for t in tags) + "]\n"
    setup += "_G = asyncio.run(_gmain(_FS))\n"
    exec(setup, ns)
    for i, t in enumerate(tags):
        e = ns["_G"][i]
        if not isinstance(e, BaseException):
            raise diffkit.DiffkitError(f"boundary trigger {t!r} does not raise on CPython")
        base = next(c for c in type(e).__mro__ if vars(builtins).get(c.__name__) is c).__name__
        f = f"_FS[{i}]"
        g = f"_G[{i}]"
        obs = {
            "gather/type_name": f"type({g}).__name__", "gather/type_is": f"type({g}) is {base}",
            "gather/isinstance": f"isinstance({g}, {base})", "gather/isinstance_tuple": f"isinstance({g}, (int, {base}))",
            "gather/is_exception": f"isinstance({g}, Exception)", "gather/type_twice": f"type({g}) is type({g})",
            "gather/class_is": f"{g}.__class__ is type({g})",
            "retain/type_kept": f"_retain({f}, 0)", "retain/same_object": f"_retain({f}, 1)",
            "retain/isinstance_kept": f"_retain({f}, 2)", "retain/type_name": f"_retain({f}, 3)",
            "retain/issubclass_kept": f"_retain({f}, 4)", "retain/type_is": f"type(_caught({f})) is {base}",
            "gather/match_base": f"_mt({g}, {base})", "gather/match_reference": f"_mt({g}, ReferenceError)",
            "gather/match_stop": f"_mt({g}, StopIteration)", "gather/match_exception": f"_mt({g}, Exception)",
            "dyn/no_match": f"_dyn({f}, StopIteration)", "dyn/reference": f"_dyn({f}, ReferenceError)",
            "dyn/base": f"_dyn({f}, {base})",
            "throw/same_object": f"_thrown({f}, 0)", "throw/type_kept": f"_thrown({f}, 1)",
            "throw/type_name": f"_thrown({f}, 2)",
            "with/t_is_type_v": f"_with({f}, 0)", "with/isinstance_v_t": f"_with({f}, 1)", "with/t_name": f"_with({f}, 2)",
        }
        for k, expr in obs.items():
            yield mk(f"BOUNDARY/{t}/{k}", expr, setup, "BOUNDARY")
    for k, expr in SYNTAX_OBS.items():
        yield mk(f"SYNTAX/{k}", expr, setup, "BOUNDARY")


# CONSTRUCTION (#619): CPython's BaseException_new / BaseException_init keep the arguments and run no hook of
# theirs; str() / repr() run them when an observer asks (BaseException_str, KeyError_str, OSError_str, SyntaxError_str,
# BaseException_repr). Every class is constructed with argument shapes whose hooks are user code that COUNTS its calls
# (or raises), and the hook log is observed after construction, after str(), after repr(), and str() after `e.args` is
# reassigned. A class's own constructor that does run a hook in CPython (BlockingIOError's characters_written reads
# `__index__`, SyntaxError's details tuple iterates) is in the space too: the log records exactly what ran.
CTOR_SETUP = """_LOG = []
class _P:
    def __init__(self, tag):
        self.tag = tag
    def __repr__(self):
        _LOG.append('repr' + self.tag)
        return 'P' + self.tag
    def __str__(self):
        _LOG.append('str' + self.tag)
        return 'S' + self.tag
    def __index__(self):
        _LOG.append('index' + self.tag)
        return 7
    def __hash__(self):
        _LOG.append('hash' + self.tag)
        return 1
    def __eq__(self, other):
        _LOG.append('eq' + self.tag)
        return self is other
    def __iter__(self):
        _LOG.append('iter' + self.tag)
        return iter(('f', 1, 2, 't'))
class _R:
    def __repr__(self):
        raise RuntimeError('repr hook')
    def __str__(self):
        raise RuntimeError('str hook')
def _run(f):
    try:
        return ('ok', f())
    except BaseException as x:
        return ('raised', type(x).__name__)
def _ctor(f):
    del _LOG[:]
    r = _run(f)
    return (r[0], type(r[1]).__name__ if r[0] == 'ok' else r[1], list(_LOG))
def _obs(f, g):
    try:
        e = f()
    except BaseException as x:
        return ('ctor-raised', type(x).__name__)
    del _LOG[:]
    r = _run(lambda: g(e))
    return (r, list(_LOG))
def _reargs(e):
    e.args = ('a', _P('9'))
    return str(e)
"""
CTOR_SHAPES = {
    "one_p": "_P('1')", "msg_p": "'m', _P('1')", "two_p": "_P('1'), _P('2')", "one_r": "_R()", "msg_r": "'m', _R()",
    "none": "", "three": "1, 's', _P('3')", "five": "2, 's', _P('3'), _P('4'), _P('5')", "kw_like": "'m', 'x', _R()",
}
CTOR_OBS = {
    "ctor": "_ctor(lambda: {N}({A}))", "str": "_obs(lambda: {N}({A}), str)", "repr": "_obs(lambda: {N}({A}), repr)",
    "args": "_obs(lambda: {N}({A}), lambda e: len(e.args))", "str_twice": "_obs(lambda: {N}({A}), lambda e: str(e) == str(e))",
    "reargs": "_obs(lambda: {N}({A}), _reargs)",
    # an assigned `message` attribute is an attribute: str(e) stays the tp_str slot
    "msg_attr": "_obs(lambda: {N}({A}), lambda e: (setattr(e, 'message', 'zz'), str(e), e.message)[1:])",
}


# the wrapping of a key's hash failure (dictobject.c dict_unhashable_type: an EXACT TypeError raised while hashing a
# key becomes "cannot use 'T' as a dict key (%S)", the original formatted ONCE), observed with the hook log
KEYS_SETUP = CTOR_SETUP + """import re
class _U:
    def __str__(self):
        _LOG.append('strU')
        return "unhashable type: 'U'"
    def __repr__(self):
        _LOG.append('reprU')
        return 'U'
class _H:
    def __init__(self, a):
        self.a = a
    def __hash__(self):
        raise TypeError(self.a)
class _TS(TypeError):
    pass
class _HS:
    def __init__(self, a):
        self.a = a
    def __hash__(self):
        raise _TS(self.a)
class _SH(str):
    def __hash__(self):
        raise TypeError(_U())
class _HT:
    def __init__(self, t):
        self.t = t
    def __hash__(self):
        raise self.t
def _rewrap():
    t = TypeError(_U())
    a = _keyerr(lambda: {_HT(t): 1})
    t.args = ("unhashable type: 'V'",)
    return (a, _keyerr(lambda: {_HT(t): 1}))
def _keyerr(f):
    del _LOG[:]
    try:
        f()
    except BaseException as x:
        s = str(x)
        return (type(x).__name__, s, list(_LOG))
    return ('no-raise', list(_LOG))
"""
KEYS_OBS = {
    "dict_display_u": "_keyerr(lambda: {_H(_U()): 1})", "dict_display_p": "_keyerr(lambda: {_H(_P('h')): 1})",
    "dict_set_u": "_keyerr(lambda: dict().__setitem__(_H(_U()), 1))", "dict_get_p": "_keyerr(lambda: {}.get(_H(_P('h'))))",
    "dict_in_p": "_keyerr(lambda: _H(_P('h')) in {1: 2})", "set_display_u": "_keyerr(lambda: {_H(_U())})",
    "set_add_p": "_keyerr(lambda: set().add(_H(_P('h'))))", "subclass_u": "_keyerr(lambda: {_HS(_U()): 1})",
    "hash_p": "_keyerr(lambda: hash(_H(_P('h'))))", "keyerror_missing_p": "_keyerr(lambda: {}[_P('k')])",
    # the same exception object wrapped twice, its args reassigned in between: the str is the CURRENT state's
    "rewrap_after_args": "_rewrap()",
    # re's pattern cache hashes (type(pattern), pattern, flags): the wrap formats the user's TypeError once
    "re_cache_u": "_keyerr(lambda: re.compile(_SH('a')))",
    # the runtime's own unhashable error, wrapped
    "list_key": "_keyerr(lambda: {[1]: 2})", "list_elt": "_keyerr(lambda: {[1]})",
}
# str() itself (the one runtime function every exception str goes through) on its other arms, and bytearray()'s
# rewrite of the bytes() constructor's messages (which reads the str slot of the error it rewrites)
STRS_SETUP = CTOR_SETUP + """class _BA(bytearray):
    pass
class _TS:
    def __str__(self):
        _LOG.append('strT')
        return 'T'
"""
STRS_OBS = {
    "str_noargs": "str()", "str_decode": "str(b'ab', 'utf-8')", "str_decode_errors": "str(b'a\\xff', 'ascii', 'replace')",
    "str_float": "str(1.5)", "str_user": "_obs(lambda: _TS(), str)",
    "bytearray_float": "_keyerr(lambda: bytearray(1.5))", "bytearray_str": "_keyerr(lambda: bytearray('a'))",
    "bytearray_ok": "bytearray(b'ab')", "bytearray_neg": "_keyerr(lambda: bytearray(-1))",
    "bytearray_sub_float": "_keyerr(lambda: _BA(1.5))", "bytearray_sub_args": "_keyerr(lambda: _BA(1, 2, 3, 4))",
    "bytearray_sub_ok": "len(_BA(b'ab'))", "bytearray_sub_neg": "_keyerr(lambda: _BA(-1))", "bytearray_sub_empty": "len(_BA())",
    "bytearray_sub_enc": "len(_BA('ab', 'utf-8'))", "bytearray_sub_kw": "len(_BA('ab', encoding='utf-8'))",
    "str_float_int": "str(2.0)", "str_enc_type": "_keyerr(lambda: str(b'a', 5))", "str_errors_type": "_keyerr(lambda: str(b'a', 'utf-8', 5))",
    "str_decode_str": "_keyerr(lambda: str('a', 'utf-8'))", "str_decode_int": "_keyerr(lambda: str(5, 'utf-8'))",
    "str_four": "_keyerr(lambda: str(b'a', 'utf-8', 'strict', 1))", "str_float_var": "str((lambda x: x)(2.0))",
    "bytearray_sub_badkw": "_keyerr(lambda: _BA(b'a', foo=1))",
    "str_int_int": "_keyerr(lambda: str(1, 2))", "str_errors_only": "str(b'ab', errors='strict')",
    "ctor_kw": "_keyerr(lambda: ValueError(1, k=2))",
}
# The Unicode errors' __init__ / str (Objects/exceptions.c *_init, *_str): every arm of the str formatting, the
# argument parsing (arity, types, `__index__`, ssize overflow), the bytes conversion, attributes reassigned after
# construction, an uninitialised subclass, and the runtime's own raise sites
UNICODE_SETUP = KEYS_SETUP + """class _IX:
    def __init__(self, v):
        self.v = v
    def __index__(self):
        _LOG.append('index')
        return self.v
class _UEsub(UnicodeEncodeError):
    def __init__(self):
        pass
def _uerr(f):
    del _LOG[:]
    try:
        e = f()
    except BaseException as x:
        return ('raised', type(x).__name__, str(x), list(_LOG))
    return (type(e).__name__, str(e), list(_LOG))
def _uattrs(e):
    return (e.encoding if not isinstance(e, UnicodeTranslateError) else None, e.object, e.start, e.end, e.reason, repr(e))
def _reset(e, k, v):
    setattr(e, k, v)
    return _uerr(lambda: str(e))
"""
UNICODE_OBS = {
    "enc_x": "_uerr(lambda: UnicodeEncodeError('utf-8', 'a\\xe9', 1, 2, 'bad'))",
    "enc_u": "_uerr(lambda: UnicodeEncodeError('utf-8', 'a\\u1234', 1, 2, 'bad'))",
    "enc_U": "_uerr(lambda: UnicodeEncodeError('utf-8', 'a\\U0001f600', 1, 2, 'bad'))",
    "enc_range": "_uerr(lambda: UnicodeEncodeError('utf-8', 'abc', 0, 2, 'bad'))",
    "enc_out": "_uerr(lambda: UnicodeEncodeError('utf-8', 'abc', 5, 9, 'bad'))",
    "enc_empty": "_uerr(lambda: UnicodeEncodeError('utf-8', '', 0, 0, 'bad'))",
    "enc_index": "_uerr(lambda: UnicodeEncodeError('u', 'ab', _IX(1), _IX(2), 'r'))",
    "enc_big": "_uerr(lambda: UnicodeEncodeError('u', 'ab', 2**60, 2**60 + 1, 'r'))",
    "enc_huge": "_uerr(lambda: UnicodeEncodeError('u', 'a', 2**70, 1, 'r'))",
    "enc_arity": "_uerr(lambda: UnicodeEncodeError('m'))", "enc_arity6": "_uerr(lambda: UnicodeEncodeError('u', 'a', 0, 1, 'r', 'x'))",
    "enc_type1": "_uerr(lambda: UnicodeEncodeError(1, 'a', 0, 1, 'r'))", "enc_type2": "_uerr(lambda: UnicodeEncodeError('u', 1, 0, 1, 'r'))",
    "enc_type_n": "_uerr(lambda: UnicodeEncodeError('u', 'a', '0', 1, 'r'))", "enc_type5": "_uerr(lambda: UnicodeEncodeError('u', 'a', 0, 1, 5))",
    "enc_attrs": "_uattrs(UnicodeEncodeError('utf-8', 'a\\xe9', 1, 2, 'bad'))",
    "enc_reason_int": "_reset(UnicodeEncodeError('utf-8', 'abc', 0, 1, 'r'), 'reason', 5)",
    "enc_object_int": "_reset(UnicodeEncodeError('utf-8', 'abc', 0, 1, 'r'), 'object', 5)",
    "enc_start_moved": "_reset(UnicodeEncodeError('utf-8', 'abc', 0, 1, 'r'), 'start', 1)",
    "dec_byte": "_uerr(lambda: UnicodeDecodeError('utf-8', b'\\xff', 0, 1, 'bad'))",
    "dec_range": "_uerr(lambda: UnicodeDecodeError('utf-8', bytearray(b'ab'), 0, 2, 'bad'))",
    "dec_bytearray_type": "type(UnicodeDecodeError('utf-8', bytearray(b'ab'), 0, 2, 'bad').object).__name__",
    "dec_str": "_uerr(lambda: UnicodeDecodeError('utf-8', 'str', 0, 1, 'r'))", "dec_int": "_uerr(lambda: UnicodeDecodeError('utf-8', 5, 0, 1, 'r'))",
    "dec_attrs": "_uattrs(UnicodeDecodeError('utf-8', b'a\\xff', 1, 2, 'bad'))",
    "dec_object_str": "_reset(UnicodeDecodeError('utf-8', b'ab', 0, 1, 'r'), 'object', 'ab')",
    "tr_x": "_uerr(lambda: UnicodeTranslateError('a\\xe9', 1, 2, 'bad'))", "tr_range": "_uerr(lambda: UnicodeTranslateError('abc', 0, 3, 'bad'))",
    "tr_arity": "_uerr(lambda: UnicodeTranslateError('abc'))", "tr_type": "_uerr(lambda: UnicodeTranslateError(5, 0, 1, 'r'))",
    "tr_attrs": "_uattrs(UnicodeTranslateError('a\\xe9', 1, 2, 'bad'))",
    "sub_uninit": "_uerr(lambda: _UEsub())",
    "rt_encode": "(lambda e: (str(e), e.start, e.end, e.reason, e.object))(_caught(lambda: 'a\\xe9\\xe8b'.encode('ascii')))",
    "rt_decode": "(lambda e: (str(e), e.start, e.end, e.reason, e.object))(_caught(lambda: b'a\\xff'.decode('utf-8')))",
    "rt_decode_ascii": "(lambda e: (str(e), e.start, e.end, e.object))(_caught(lambda: b'ab\\xfe\\xff'.decode('ascii')))",
}
# `except*` (PEP 654): refused at compile time like the two class names (boundary:exception-group)
EGSTAR_SETUP = """def _star():
    got = None
    try:
        raise ValueError(1)
    except* ValueError as eg:
        got = eg.exceptions
    return got
"""
EGSTAR_OBS = {"handled": "_star()"}
# CPython's scope rule for the two names (LEGB): a binding in ANOTHER function, or in a class body for its methods,
# does not make a read the user's; each program is refused at compile time like any other read of the builtin
EGSCOPE = {
    "EGSCOPE_FN": ("def _other(ExceptionGroup):\n    return ExceptionGroup\ndef _read():\n    return ExceptionGroup.__name__\n",
                   {"read": "_read()"}),
    "EGSCOPE_CLS": ("class _K:\n    ExceptionGroup = 1\n    def m(self):\n        return ExceptionGroup.__name__\n",
                    {"read": "_K().m()"}),
}


def ctor_cases(mk, name):
    """The construction axis of one class: its own program (one class's hooks never run in another's)."""
    for sk, a in CTOR_SHAPES.items():
        for ok, oe in CTOR_OBS.items():
            yield mk(f"{name}/ctor/{sk}/{ok}", oe.format(N=name, A=a), CTOR_SETUP, f"{name}.ctor")


def _subst(obj, placeholder, name):
    if isinstance(obj, str):
        return obj.replace(placeholder, name)
    if isinstance(obj, list):
        return [_subst(x, placeholder, name) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst(v, placeholder, name) for k, v in obj.items()}
    return obj


def load_pins():
    """{(class, cell): {lane: {reason, obs}}} from the rule file, and the rules themselves (for the unused check)."""
    if not PINS.is_file():
        return {}, []
    doc = json.loads(PINS.read_text(encoding="utf-8"))
    out = {}
    for i, rule in enumerate(doc["rules"]):
        for name in rule["classes"]:
            for cell in rule["tails"]:
                lanes = out.setdefault((name, cell), {})
                if rule["lane"] in lanes:
                    raise diffkit.DiffkitError(f"pin rules: two rules pin {name}/{cell} on {rule['lane']}")
                lanes[rule["lane"]] = {"reason": rule["reason"], "obs": _subst(rule["obs"], doc["placeholder"], name)}
    return out, doc["rules"]


def cases():
    pins, rules = load_pins()
    used = set()
    by_class = trigger_classes()
    names = classes()
    unknown = sorted(set(by_class) - set(names))
    if unknown:
        raise diffkit.DiffkitError(f"a trigger raised a class that is not a builtin exception: {unknown}")

    def mk(cid, expr, setup, group):
        key = tuple(cid.split("/", 1))
        used.add(key)
        return diffkit.case(cid, expr, setup=setup, lanes=LANES, group=group, label=f"{cid} {expr}",
                            pins=pins.get(key, {}))

    for name in names:
        tags = by_class.get(name, [])
        setup = setup_of(name, tags)
        sources = {"raise_inst": "_raise_inst", "raise_cls": "_raise_cls", "construct": "_construct"}
        sources.update({f"rt_{t}": f"_t_{t}" for t in tags})
        for pk, pe in POSITIONS.items():
            ref = pe.format(N=name)
            for ok, oe in CLASS_OBS.items():
                yield mk(f"{name}/{pk}/{ok}", oe.format(R=ref, N=name), setup, name)
            for sk, f in sources.items():
                for ok, oe in EXC_OBS.items():
                    yield mk(f"{name}/{pk}/{sk}/{ok}", oe.format(R=ref, F=f), setup, name)
        # the base-class position: its own program, which also holds every other position's reference
        bsetup = setup_of(name, tags, with_subclass=True)
        for ok, oe in BASE_OBS.items():
            yield mk(f"{name}/base/{ok}", oe.format(N=name, A=cargs_of(name)), bsetup, f"{name}.base")
        for pk, pe in POSITIONS.items():
            yield mk(f"{name}/base/sub_{pk}", f"issubclass(_S, {pe.format(N=name)})", bsetup, f"{name}.base")
            yield mk(f"{name}/base/{pk}_is_name", f"{pe.format(N=name)} is {name}", bsetup, f"{name}.base")
        for sk, f in sources.items():
            for ok, oe in SOURCE_OBS.items():
                yield mk(f"{name}/{sk}/{ok}", oe.format(F=f), setup, name)
        for ok, oe in SHADOW_OBS.items():
            yield mk(f"{name}/shadow/{ok}", oe.format(N=name), setup, name)
        # a clause naming the user's class does not catch what the runtime (or a `raise` of the builtin) raises
        for sk, f in sources.items():
            if sk != "construct":
                yield mk(f"{name}/shadow/{sk}/class_no_catch", f"_shadow_class_rt({f})", setup, name)
        if name not in GROUP_NAMES:
            yield from ctor_cases(mk, name)

    # every trigger in ONE program: the class of what each one raises, whatever class files it. One program per
    # lane runs every shape an exception object can have when it reaches a handler.
    all_tags = sorted(t for tags in by_class.values() for t in tags)
    # the exception-group classes are refused at compile time (`boundary:exception-group`): they have their own
    # programs above, each pinned to that refusal; naming them here would refuse the shared program
    names = [n for n in names if n not in GROUP_NAMES]
    asetup = TRIGGER_SETUP + "".join(f"def _t_{t}():\n    return {TRIGGERS[t]}\n" for t in all_tags) + \
        "".join(f"def _r_{n}():\n    raise {n}\n" for n in names) + '''
def _caught(f):
    try:
        f()
    except BaseException as e:
        return e
    return None
'''
    for t in all_tags:
        yield mk(f"ALL/rt_{t}/type_name", f"type(_caught(_t_{t})).__name__", asetup, "ALL")
        yield mk(f"ALL/rt_{t}/is_exception", f"isinstance(_caught(_t_{t}), Exception)", asetup, "ALL")
        yield mk(f"ALL/rt_{t}/args_type", f"type(_caught(_t_{t}).args).__name__", asetup, "ALL")
    for n in names:  # `raise X` of every class, the name resolved when the function runs
        yield mk(f"ALL/raise_{n}/type_name", f"type(_caught(_r_{n})).__name__", asetup, "ALL")
        yield mk(f"ALL/raise_{n}/is_exception", f"isinstance(_caught(_r_{n}), Exception)", asetup, "ALL")

    yield from boundary_cases(mk)
    for k, expr in KEYS_OBS.items():
        yield mk(f"KEYS/{k}", expr, KEYS_SETUP, "KEYS")
    for k, expr in UNICODE_OBS.items():
        yield mk(f"UNICODE/{k}", expr, UNICODE_SETUP + "def _caught(f):\n    try:\n        f()\n    except BaseException as e:\n        return e\n", "UNICODE")
    for k, expr in STRS_OBS.items():
        yield mk(f"STRS/{k}", expr, KEYS_SETUP + STRS_SETUP[len(CTOR_SETUP):], "STRS")
    for k, expr in EGSTAR_OBS.items():
        yield mk(f"EGSTAR/{k}", expr, EGSTAR_SETUP, "EGSTAR")
    for g, (setup, obs) in EGSCOPE.items():
        for k, expr in obs.items():
            yield mk(f"{g}/{k}", expr, setup, g)

    stale = sorted(set(pins) - used)
    if stale:
        raise diffkit.DiffkitError(f"pin rules name {len(stale)} cells the generator does not produce: {stale[:5]}")
