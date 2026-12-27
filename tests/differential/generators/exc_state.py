"""The handled-exception state: `sys.exception()`, `sys.exc_info()`, a bare `raise` and implicit `__context__`, at
every point where CPython's compiler and interpreter change or read that state.

The case space is the product of four axes, each derived from the CPython 3.14 code that decides the behaviour:

  SITES        where the code under test runs (`Include/cpython/pystate.h _PyErr_StackItem`: which item is current,
               and what its chain holds): at the bottom of the chain; lexically in a handler; in a callee of a
               handler; in an exceptional `finally`; in `__exit__` on an exception; nested two handlers deep; in a
               generator resumed inside its own handler; in a generator with an empty item resumed inside the
               caller's handler (`Objects/genobject.c gen_send_ex2`: the link, and its undoing at the yield); in a
               `yield from` delegate; in a class body; in a comprehension; in a native coroutine.
  CONSTRUCTS   the statements whose compilation places PUSH_EXC_INFO / POP_EXCEPT (`Python/codegen.c
               codegen_try_except`, `codegen_try_finally`, `codegen_with_except_finish`): `except` with one class,
               a tuple, a bare clause, several clauses, no matching clause; `finally` entered by an exception, by
               normal completion, by `return` / `break` / `continue`; `with` and `async with` on an exception, with
               each truth value of the exit result; and every way of leaving them.
  RAISES       the branches of `Python/ceval.c do_raise` and `Python/errors.c _PyErr_SetObject`: a class, an
               instance, a user class, `from` an instance / a class / None / the handled exception / a non-exception,
               a bare `raise`, the handled exception raised again, an exception already on the handled one's context
               chain (the cut), a context cycle that was already there, an operand that is not an exception, a class
               whose call does not return one, `assert`, and errors the runtime itself raises.
  OBSERVABLES  at every observation point, one probe reads all four: `sys.exception()` as a graph (type, args,
               `__suppress_context__`, `__cause__`, `__context__`, with object identity as node numbers),
               `sys.exc_info()` against it, what a bare `raise` raises, and the `__context__` a fresh raise gets.

Every cell is one case; the cases of one site share one program per lane (`compile`: the package runtime; `run`: the
inline runtime).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/exc_state.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/exc_state.py \\
      --main-pyths <main pyths> --main-repo <main tree>
"""
import json
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "exc_state.pins.json"
LANES = ("compile", "run")
# PINS: a cell where the build is KNOWN to differ from CPython carries the exact observation and a reason
# (`exc_state.pins.json`, case id -> lane -> {reason, obs}); `diffkit run` replays each one value for value, and a
# pinned cell that now equals CPython is RED. The file holds only cells matched by one of these rules
# (id pattern, lanes, reason); `write_pins` rewrites it from a head run and refuses any other differing cell.
PIN_RULES = (
    (r"\.except_alias_deleted_(normal|exceptional)\.", LANES,
     "name binding, not exception state: a name bound before the `try` in the same scope is not unbound when the "
     "handler that rebinds it with `as` exits (CPython deletes it: UnboundLocalError / NameError on the next read). "
     "Silent; owner: the name-binding pre-pass; remedy: port (symtable.c / codegen.c `codegen_try_except` cleanup "
     "`name = None; del name`); due v0.2.11"),
    (r"^exc_state\.exc_info_class_identity$", ("run",),
     "class identity across runtime copies: under `pyths run` the `sys` module's runtime copy returns its own class "
     "object for `sys.exc_info()[0]` (the instance, its name and its MRO are the program's). Silent; owner: the "
     "cross-copy subtype authority; remedy: port (one class identity per realm); due v0.2.11"),
    (r"^exc_state\.refused\.", LANES, "declared refusal (boundary:object-model-dunder)"),
    (r"\.gen\.\w+\.engine_close_", LANES,
     "a generator the engine closes (`break` out of a `for`) is a return completion; CPython throws GeneratorExit in. "
     "In its `finally`, `sys.exception()` shows the closing frame's handled exception (CPython: GeneratorExit), an "
     "exception raised there has no generator-side context and a bare `raise` is RuntimeError (docs/known-limitations.md, "
     "\"Handled exceptions and an eager start\"). Silent; owner: the generator close protocol; remedy: port "
     "(genobject.c gen_close at the loop exit); due v0.2.11"),
    (r"\.await_non_awaitable\.known$", LANES,
     "pre-existing: `await` of a value that is not awaitable returns the value (CPython: TypeError). Silent; owner: the "
     "await authority; remedy: port (genobject.c _PyCoro_GetAwaitableIter); due v0.2.11"),
    (r"^exc_state\.interleave\.", LANES,
     "pre-existing (main the same, observation for observation): every engine `await` takes at least one microtask, "
     "where CPython's `await` of a coroutine that completes never yields to the loop and its `sleep(0)` yields once "
     "per loop pass, so two tasks' steps interleave differently. Silent; owner: the asyncio scheduling shim; remedy: "
     "port (tasks.py Task.__step over a loop queue); due v0.2.11"),
    (r"^exc_state\.interop\.awaited_again$", LANES,
     "pre-existing (main the same): a coroutine awaited a second time, or handed to an entry point after it ran, "
     "gives its result again (CPython: RuntimeError: cannot reuse already awaited coroutine). Silent; owner: the "
     "coroutine object's state; remedy: port (genobject.c gen_send_ex2's FRAME_COMPLETED check); due v0.2.11"),
    (r"^exc_state\.interop\.then_called_in_a_handler$", LANES,
     "JavaScript interop: a coroutine object is a JavaScript Promise, so `c.then(...)` is its Promise method "
     "(CPython: AttributeError); main the same. Owner: the coroutine object's attribute surface; remedy: documented"),
    (r"^exc_state\.call_value\.no_callable_class\.class_through_value$", LANES,
     "pre-existing (main the same): a class called through a parameter in a module with no callable class is called "
     "raw, and the engine refuses a class constructor without `new` (TypeError; CPython constructs it). Owner: the "
     "emitter's raw call of a callee whose value is unknown; remedy: construct through the class-object memo "
     "(`__pyCall`'s first test) on that path too; due v0.2.11"),
)


def write_pins(results):
    """Rewrite the pins file from head result documents (`diffkit run --out`): every cell that differs from CPython
    must match a rule; a refused program is pinned as that refusal."""
    import re
    pins, stray = {}, []
    for doc in results:
        for r in json.loads(Path(doc).read_text(encoding="utf-8"))["records"]:
            cid, lane, got = r["id"], r["lane"], r["got"]
            if cid.endswith("#stdout") or got == r["cpython"]:
                continue
            rule = next((x for x in PIN_RULES if re.search(x[0], cid) and lane in x[1]), None)
            if rule is None:
                stray.append(f"{cid}[{lane}]")
                continue
            if got.get("kind") == "<program error>":
                stage, _, rest = got["detail"].partition(" rc=")
                obs = {"kind": "<refused>", "stage": stage, "message": rest.split(": ", 1)[1]}
            else:
                obs = got
            pins.setdefault(cid, {})[lane] = {"reason": rule[2], "obs": obs}
    if stray:
        raise SystemExit(f"cells that differ from CPython and match no pin rule ({len(stray)}): {stray[:8]}")
    PINS.write_text(json.dumps(pins, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return pins

# The observer. `_g(e)`: the exception graph reachable from `e` through `__cause__` / `__context__`, one entry per
# object in first-visit order, links as entry numbers (identity, cycles included). `_probe()`: the four observables.
HEAD = '''import sys
class E(Exception):
    pass
class P_(Exception):
    pass
def _g(e):
    seen = []
    out = []
    def w(x):
        if x is None:
            return None
        i = 0
        for s in seen:
            if s is x:
                return i
            i += 1
        seen.append(x)
        out.append(None)
        c = w(x.__cause__)
        k = w(x.__context__)
        out[i] = (type(x).__name__, x.args, x.__suppress_context__, c, k)
        return i
    w(e)
    return out
def _probe():
    x = sys.exception()
    i = sys.exc_info()
    info = (None if i[0] is None else i[0].__name__, i[1] is x, len(i))
    try:
        raise
    except BaseException as r:
        rr = (type(r).__name__, r is x, r.args if r is not x else None)
    try:
        raise P_()
    except P_ as p:
        ctx = (p.__context__ is x, p.__suppress_context__, p.__cause__ is None)
    back = sys.exception() is x
    return (_g(x), info, rr, ctx, back)
'''


def ind(block, n=1):
    return textwrap.indent(textwrap.dedent(block).strip("\n") + "\n", "    " * n)


# ---- SITES: each wraps the block under test (which appends to L) --------------------------------------------------
# `{CALL}` is `inner()` (the block in a function of its own: a callee of the site) or the block itself (lexical).
def site_bottom(call):
    return ("try:\n" + ind(call) + "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_handler(call):
    return ("try:\n    try:\n        raise KeyError('outer')\n    except KeyError:\n" + ind(call, 2)
            + "        L.append(('outer after', _probe()))\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_nested(call):
    return ("try:\n    try:\n        raise KeyError('outer')\n    except KeyError:\n        try:\n"
            "            raise IndexError('mid')\n        except IndexError:\n" + ind(call, 3)
            + "            L.append(('mid after', _probe()))\n        L.append(('outer after', _probe()))\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_finally(call):
    return ("try:\n    try:\n        raise KeyError('outer')\n    finally:\n" + ind(call, 2)
            + "        L.append(('finally after', _probe()))\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_exit(call):
    return ("class M_:\n    def __enter__(self):\n        return self\n    def __exit__(self, t, v, tb):\n"
            + ind(call, 2) + "        L.append(('exit after', _probe()))\n        return False\n"
            "try:\n    with M_():\n        raise KeyError('outer')\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_gen_own(call):
    # a generator resumed while its OWN item holds an exception; the caller handles another one
    return ("def gen_():\n    try:\n        raise KeyError('gen')\n    except KeyError:\n        yield 1\n"
            + ind(call, 2) + "        L.append(('gen after', _probe()))\n        yield 2\n    yield 3\n"
            "it_ = gen_()\nnext(it_)\nL.append(('caller between', _probe()))\n"
            "try:\n    try:\n        raise LookupError('caller')\n    except LookupError:\n        next(it_)\n"
            "        L.append(('caller after resume', _probe()))\n    next(it_)\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_gen_caller(call):
    # a generator whose item is EMPTY, resumed inside the caller's handler: the walk reaches the caller's
    return ("def gen_():\n    yield 1\n" + ind(call, 1) + "    L.append(('gen after', _probe()))\n    yield 2\n"
            "it_ = gen_()\nnext(it_)\n"
            "try:\n    try:\n        raise LookupError('caller')\n    except LookupError:\n        next(it_)\n"
            "        L.append(('caller after resume', _probe()))\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_yield_from(call):
    return ("def sub_():\n    yield 1\n" + ind(call, 1) + "    L.append(('sub after', _probe()))\n    yield 2\n"
            "def gen_():\n    try:\n        raise KeyError('gen')\n    except KeyError:\n        yield from sub_()\n"
            "it_ = gen_()\nnext(it_)\n"
            "try:\n    try:\n        raise LookupError('caller')\n    except LookupError:\n        next(it_)\n"
            "        L.append(('caller after resume', _probe()))\n"
            "except BaseException as e_:\n    L.append(('escaped', _g(e_)))\n")


def site_coro(call):
    # a native coroutine awaited inside its awaiter's handler, resumed after a real suspension (the case function
    # is itself a coroutine: see `fn`)
    return ("async def co_():\n    await asyncio.sleep(0)\n" + ind(call, 1)
            + "    L.append(('coro after', _probe()))\n"
            "try:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
            "    try:\n        await co_()\n    except BaseException as e_:\n"
            "        L.append(('escaped', _g(e_)))\n    L.append(('awaiter after', _probe()))\n")


SITES = {
    "bottom": site_bottom, "handler": site_handler, "nested": site_nested, "finally": site_finally,
    "exit": site_exit, "gen_own": site_gen_own, "gen_caller": site_gen_caller, "yield_from": site_yield_from,
    "coro": site_coro,
}
# sites where the block can also stand lexically in the site (no function of its own)
LEXICAL = ("bottom", "handler", "nested", "finally", "exit", "gen_own", "gen_caller", "coro")

# ---- CONSTRUCTS: the bracket placement ----------------------------------------------------------------------------
SEL = "def sel_(c):\n    L.append(('selector', _probe()))\n    return c\n"
CM = '''class R_:
    def __init__(self, v, boom):
        self.v = v
        self.boom = boom
    def __bool__(self):
        L.append(('bool', _probe()))
        if self.boom:
            raise OSError('bool')
        return self.v
class C_:
    def __init__(self, v, boom=False, xboom=False):
        self.r = R_(v, boom)
        self.xboom = xboom
    def __enter__(self):
        L.append(('enter', _probe()))
        return self
    def __exit__(self, t, v, tb):
        L.append(('exit', t is None, _probe()))
        if self.xboom:
            raise OSError('exit')
        return self.r
    async def __aenter__(self):
        return self
    async def __aexit__(self, t, v, tb):
        L.append(('aexit', t is None, _probe()))
        if self.xboom:
            raise OSError('aexit')
        return self.r
'''

CONSTRUCTS = {
    # except: one class, the selector evaluated with the exception being matched as the handled one
    "except_one": SEL + '''
try:
    raise ValueError('body')
except sel_(ValueError):
    L.append(('in', _probe()))
L.append(('after', _probe()))
''',
    "except_tuple": SEL + '''
try:
    raise ValueError('body')
except (sel_(TypeError), sel_(ValueError)):
    L.append(('in', _probe()))
L.append(('after', _probe()))
''',
    "except_bare": '''
try:
    raise ValueError('body')
except:
    L.append(('in', _probe()))
L.append(('after', _probe()))
''',
    "except_second_clause": SEL + '''
try:
    raise ValueError('body')
except sel_(TypeError):
    L.append(('wrong', 0))
except sel_(ValueError) as e:
    L.append(('in', _probe(), e is sys.exception()))
L.append(('after', _probe()))
''',
    "except_no_match": SEL + '''
try:
    try:
        raise ValueError('body')
    except sel_(TypeError):
        L.append(('wrong', 0))
    except sel_(OSError):
        L.append(('wrong', 1))
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "except_selector_raises": '''
def bad_():
    L.append(('selector', _probe()))
    raise OSError('selector')
try:
    try:
        raise ValueError('body')
    except bad_():
        L.append(('wrong', 0))
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "except_selector_not_a_class": '''
try:
    try:
        raise ValueError('body')
    except 1:
        L.append(('wrong', 0))
except TypeError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "except_else": '''
try:
    L.append(('try', _probe()))
except ValueError:
    L.append(('wrong', 0))
else:
    L.append(('else', _probe()))
L.append(('after', _probe()))
''',
    "except_alias_deleted_normal": '''
e = 'before'
try:
    raise ValueError('body')
except ValueError as e:
    L.append(('in', type(e).__name__))
try:
    L.append(('alias', e))
except NameError as n:
    L.append(('alias unbound', type(n).__name__))
L.append(('after', _probe()))
''',
    "except_alias_deleted_exceptional": '''
e = 'before'
try:
    try:
        raise ValueError('body')
    except ValueError as e:
        raise OSError('leaving')
except OSError:
    pass
try:
    L.append(('alias', e))
except NameError as n:
    L.append(('alias unbound', type(n).__name__))
L.append(('after', _probe()))
''',
    "except_del_alias_inside": '''
try:
    raise ValueError('body')
except ValueError as e:
    del e
    L.append(('in after del', _probe()))
L.append(('after', _probe()))
''',
    "except_nested_same_alias": '''
try:
    raise ValueError('a')
except ValueError as e:
    try:
        raise TypeError('b')
    except TypeError as e:
        L.append(('inner', _probe(), e is sys.exception()))
    L.append(('outer again', _probe()))
L.append(('after', _probe()))
''',
    "except_inner_handler_exit": '''
try:
    raise ValueError('a')
except ValueError as a:
    try:
        raise TypeError('b')
    except TypeError:
        pass
    L.append(('outer again', _probe(), a is sys.exception()))
    try:
        pass
    finally:
        L.append(('normal finally in handler', _probe()))
L.append(('after', _probe()))
''',
    "except_leave_by_raise": '''
try:
    try:
        raise ValueError('body')
    except ValueError:
        raise OSError('new')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "except_leave_by_bare_raise": '''
try:
    try:
        raise ValueError('body')
    except ValueError:
        raise
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "except_leave_by_return": '''
def f_():
    try:
        raise ValueError('body')
    except ValueError:
        return _probe()
L.append(('returned', f_()))
L.append(('after', _probe()))
''',
    "except_leave_by_break_continue": '''
for i in range(3):
    try:
        raise ValueError(i)
    except ValueError:
        if i == 0:
            continue
        L.append(('in', i, _probe()))
        break
    finally:
        L.append(('finally', i, _probe()))
L.append(('after', _probe()))
''',
    "except_runtime_error_in_body": '''
try:
    try:
        raise ValueError('body')
    except ValueError:
        [][1]
except IndexError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    # finally
    "finally_exceptional": '''
try:
    try:
        raise ValueError('body')
    finally:
        L.append(('finally', _probe()))
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "finally_normal": '''
try:
    L.append(('try', _probe()))
finally:
    L.append(('finally', _probe()))
L.append(('after', _probe()))
''',
    "finally_after_handler": '''
try:
    raise ValueError('body')
except ValueError:
    L.append(('in', _probe()))
finally:
    L.append(('finally', _probe()))
L.append(('after', _probe()))
''',
    "finally_raises": '''
try:
    try:
        raise ValueError('body')
    finally:
        raise OSError('finally')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "finally_return_swallows": '''
def f_():
    try:
        raise ValueError('body')
    finally:
        L.append(('finally', _probe()))
        return 'swallowed'
L.append(('returned', f_()))
L.append(('after', _probe()))
''',
    "finally_break_continue_swallow": '''
for i in range(3):
    try:
        raise ValueError(i)
    finally:
        L.append(('finally', i, _probe()))
        if i < 2:
            continue
        break
L.append(('after', _probe()))
''',
    "finally_on_return": '''
def f_():
    try:
        return 'r'
    finally:
        L.append(('finally', _probe()))
L.append(('returned', f_()))
L.append(('after', _probe()))
''',
    "finally_handler_inside": '''
try:
    try:
        raise ValueError('body')
    finally:
        try:
            raise TypeError('inner')
        except TypeError as t:
            L.append(('inner', _probe(), _g(t)))
        L.append(('finally again', _probe()))
except ValueError:
    pass
L.append(('after', _probe()))
''',
    # with: the exit call, the truth conversion and the re-raise are one bracket
    "with_normal": CM + '''
with C_(False):
    L.append(('body', _probe()))
L.append(('after', _probe()))
''',
    "with_suppress": CM + '''
with C_(True):
    raise ValueError('body')
L.append(('after', _probe()))
''',
    "with_propagate": CM + '''
try:
    with C_(False):
        raise ValueError('body')
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "with_exit_raises": CM + '''
try:
    with C_(False, xboom=True):
        raise ValueError('body')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "with_bool_raises": CM + '''
try:
    with C_(True, boom=True):
        raise ValueError('body')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "with_two_managers": CM + '''
try:
    with C_(False), C_(False):
        raise ValueError('body')
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "with_return_in_body": CM + '''
def f_():
    with C_(False):
        return _probe()
L.append(('returned', f_()))
L.append(('after', _probe()))
''',
}

# `async with` runs in a native coroutine: the exit protocol spans an `await`
ASYNC_CONSTRUCTS = {
    "async_with_suppress": CM + '''
async with C_(True):
    await asyncio.sleep(0)
    raise ValueError('body')
L.append(('after', _probe()))
''',
    "async_with_propagate": CM + '''
try:
    async with C_(False):
        raise ValueError('body')
except ValueError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "async_with_exit_raises": CM + '''
try:
    async with C_(False, xboom=True):
        raise ValueError('body')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "async_with_bool_raises": CM + '''
try:
    async with C_(True, boom=True):
        raise ValueError('body')
except OSError as e:
    L.append(('outer in', _probe(), _g(e)))
L.append(('after', _probe()))
''',
    "async_with_normal": CM + '''
async with C_(False):
    await asyncio.sleep(0)
    L.append(('body', _probe()))
L.append(('after', _probe()))
''',
}

# ---- RAISES: do_raise x _PyErr_SetObject ----------------------------------------------------------------------------
# Each is a statement list that raises; the row observes the graph of what was raised, and the state afterwards.
RAISES = {
    "class": "raise ValueError",
    "instance": "raise ValueError('new')",
    "user_class": "raise E",
    "user_instance": "raise E('u', 2)",
    "from_instance": "raise ValueError('new') from TypeError('cause')",
    "from_class": "raise ValueError('new') from TypeError",
    "from_none": "raise ValueError('new') from None",
    "from_handled": "raise ValueError('new') from sys.exception()",
    "from_not_exception": "raise ValueError('new') from 1",
    "from_class_class": "raise ValueError from TypeError",
    "bare": "raise",
    "handled_again": "h_ = sys.exception()\nif h_ is None:\n    h_ = ValueError('fresh')\nraise h_",
    "not_exception": "raise 1",
    "not_exception_class": "raise int",
    "ctor_raises": "class B_(Exception):\n    def __init__(self):\n        raise OSError('ctor')\nraise B_",
    "assert": "assert False, 'msg'",
    "assert_bare": "assert 0",
    "rt_zero_div": "1 // 0",
    "rt_key": "{}['k']",
    "rt_index": "[][1]",
    "rt_value": "int('x')",
    "rt_attr_none": "None.attr",
    "rt_name": "undefined_name_",
    "rt_type": "len(5)",
    "rt_stop_iteration": "next(iter([]))",
    "rt_unpack": "a_, b_ = [1]",
    "rt_callee": "def r_():\n    raise ValueError('callee')\nr_()",
    # the exception raised is already on the handled one's context chain: the chain is cut there
    "cut_direct": ("a_ = ValueError('a')\ntry:\n    try:\n        raise a_\n    except ValueError:\n"
                   "        raise TypeError('b')\nexcept TypeError as b_:\n    raise a_"),
    "cut_deep": ("a_ = ValueError('a')\ntry:\n    try:\n        try:\n            raise a_\n"
                 "        except ValueError:\n            raise TypeError('b')\n    except TypeError:\n"
                 "        raise OSError('c')\nexcept OSError:\n    raise a_"),
    # a context cycle that was already there (it does not hold the raised exception): the walk must end
    "old_cycle": ("a_ = ValueError('a')\nb_ = TypeError('b')\na_.__context__ = b_\nb_.__context__ = a_\n"
                  "try:\n    raise a_\nexcept ValueError:\n    raise OSError('c')"),
    "old_self_cycle": ("a_ = ValueError('a')\na_.__context__ = a_\n"
                       "try:\n    raise a_\nexcept ValueError:\n    raise OSError('c')"),
    # an explicit context is replaced by the raise; an explicit one survives when nothing is handled
    "explicit_context": "x_ = ValueError('new')\nx_.__context__ = TypeError('explicit')\nraise x_",
    "suppress_then_raise": ("x_ = ValueError('new')\nx_.__suppress_context__ = True\nraise x_"),
    "cause_set_by_hand": "x_ = ValueError('new')\nx_.__cause__ = TypeError('cause')\nraise x_",
    # a second raise of one object under another handled exception rewrites its context
    "reraise_under_other": ("x_ = ValueError('x')\ntry:\n    raise x_\nexcept ValueError:\n    pass\n"
                            "try:\n    raise TypeError('other')\nexcept TypeError:\n    raise x_"),
}

# ---- generators: throw / close ------------------------------------------------------------------------------------
GEN_ROWS = {
    # throw(): chained to the generator's OWN handled exception only (genobject.c:254, errors.c:736)
    "throw_empty_item": '''
def gen_():
    try:
        yield 1
    except ValueError as e:
        L.append(('thrown', _g(e), _probe()))
    yield 2
it_ = gen_()
next(it_)
try:
    raise KeyError('caller')
except KeyError:
    it_.throw(ValueError('thrown'))
    L.append(('caller after', _probe()))
''',
    "throw_own_item": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        try:
            yield 1
        except ValueError as e:
            L.append(('thrown', _g(e), _probe()))
        L.append(('own again', _probe()))
    yield 2
it_ = gen_()
next(it_)
try:
    raise LookupError('caller')
except LookupError:
    it_.throw(ValueError('thrown'))
    L.append(('caller after', _probe()))
''',
    "throw_not_caught": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        yield 1
it_ = gen_()
next(it_)
try:
    try:
        raise LookupError('caller')
    except LookupError:
        it_.throw(ValueError('thrown'))
except ValueError as e:
    L.append(('came back', _g(e), _probe()))
''',
    "throw_class": '''
def gen_():
    try:
        yield 1
    except ValueError as e:
        L.append(('thrown', _g(e), _probe()))
    yield 2
it_ = gen_()
next(it_)
it_.throw(ValueError)
''',
    "throw_unstarted": '''
def gen_():
    yield 1
it_ = gen_()
try:
    try:
        raise KeyError('caller')
    except KeyError:
        it_.throw(ValueError('thrown'))
except ValueError as e:
    L.append(('came back', _g(e), _probe()))
''',
    # close(): GeneratorExit is created in the caller (chained to the caller's handled exception), then the
    # generator's own handled exception replaces that context
    "close_caller_context": '''
def gen_():
    try:
        yield 1
    except GeneratorExit as e:
        L.append(('closing', _g(e), _probe()))
        raise
it_ = gen_()
next(it_)
try:
    raise ValueError('caller')
except ValueError:
    it_.close()
    L.append(('caller after', _probe()))
''',
    "close_own_context": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        try:
            yield 1
        except GeneratorExit as e:
            L.append(('closing', _g(e), _probe()))
            raise
it_ = gen_()
next(it_)
try:
    raise ValueError('caller')
except ValueError:
    it_.close()
    L.append(('caller after', _probe()))
''',
    "close_no_context": '''
def gen_():
    try:
        yield 1
    except GeneratorExit as e:
        L.append(('closing', _g(e), _probe()))
        raise
it_ = gen_()
next(it_)
it_.close()
L.append(('caller after', _probe()))
''',
    "close_finally_runs": '''
def gen_():
    try:
        yield 1
    finally:
        L.append(('finally', _probe()))
it_ = gen_()
next(it_)
try:
    raise ValueError('caller')
except ValueError:
    it_.close()
L.append(('after', _probe()))
''',
    "close_ignored": '''
def gen_():
    try:
        yield 1
    except GeneratorExit:
        yield 2
it_ = gen_()
next(it_)
try:
    it_.close()
except RuntimeError as e:
    L.append(('ignored', _g(e)))
''',
    "close_returns_a_value": '''
def gen_():
    try:
        yield 1
    except GeneratorExit:
        return 5
it_ = gen_()
next(it_)
L.append(('close', it_.close(), _probe()))
''',
    "close_returns_none": '''
def gen_():
    try:
        yield 1
    except GeneratorExit:
        return
it_ = gen_()
next(it_)
L.append(('close', it_.close(), _probe()))
''',
    "close_raises_another_exception": '''
def gen_():
    try:
        yield 1
    except GeneratorExit:
        raise OSError('during close')
it_ = gen_()
next(it_)
try:
    try:
        raise KeyError('caller')
    except KeyError:
        it_.close()
except OSError as e:
    L.append(('out', _g(e), _probe()))
''',
    "close_raises_a_new_generator_exit": '''
def gen_():
    try:
        yield 1
    except GeneratorExit:
        raise GeneratorExit('mine')
it_ = gen_()
next(it_)
L.append(('close', it_.close(), _probe()))
''',
    "close_unstarted_and_finished": '''
def gen_():
    yield 1
a_ = gen_()
L.append(('unstarted', a_.close()))
b_ = gen_()
L.append(list(b_))
L.append(('finished', b_.close(), _probe()))
''',
    "throw_non_exception": '''
def gen_():
    try:
        yield 1
    except BaseException as e:
        L.append(('in generator', _g(e)))
        raise
it_ = gen_()
next(it_)
try:
    it_.throw(1)
except TypeError as e:
    L.append(('throw', _g(e), _probe()))
''',
    # a generator the loop leaves early is closed while it handles an exception
    "engine_close_in_own_handler": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        try:
            yield 1
            yield 2
        finally:
            L.append(('generator finally', _n(sys.exception())))
try:
    raise ValueError('caller')
except ValueError:
    for v_ in gen_():
        break
    L.append(('caller after', _probe()))
''',
    "engine_close_raises_in_finally": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        try:
            yield 1
            yield 2
        finally:
            try:
                raise OSError('in finally')
            except OSError as e:
                L.append(('raised in the finally', _n(e.__context__)))
            try:
                raise
            except BaseException as r_:
                L.append(('bare raise in the finally', type(r_).__name__))
try:
    raise ValueError('caller')
except ValueError:
    for v_ in gen_():
        break
''',
    "engine_close_plain_generator": '''
def gen_():
    try:
        yield 1
        yield 2
    finally:
        try:
            raise OSError('in finally')
        except OSError as e:
            L.append(('raised in the finally', _n(e.__context__)))
try:
    raise ValueError('caller')
except ValueError:
    for v_ in gen_():
        break
    L.append(('caller after', _probe()))
''',
    "native_error_fields": '''
for trigger_ in (lambda: len(5), lambda: None.missing, lambda: (1).real.nope):
    try:
        trigger_()
    except (TypeError, AttributeError) as e:
        L.append((type(e).__name__, e.args, e.__context__, e.__cause__, e.__suppress_context__))
        e.args = ('changed', 2)
        L.append(e.args)
try:
    raise TypeError()
except TypeError as e:
    L.append(('no args', e.args, str(e)))
try:
    raise TypeError('a', 2)
except TypeError as e:
    L.append(('two args', e.args))
''',
    # suspension keeps each generator's handled exception in its own item
    "interleave": '''
def gen_(tag):
    try:
        raise KeyError(tag)
    except KeyError:
        yield _probe()
        yield _probe()
    yield _probe()
a_ = gen_('a')
b_ = gen_('b')
L.append(next(a_))
L.append(next(b_))
L.append(('caller', _probe()))
L.append(next(a_))
L.append(next(b_))
L.append(next(a_))
L.append(('caller', _probe()))
''',
    "gen_exhausted_in_handler": '''
def gen_():
    try:
        raise KeyError('own')
    except KeyError:
        yield 1
try:
    raise ValueError('caller')
except ValueError:
    L.append(list(gen_()))
    L.append(('caller', _probe()))
L.append(('after', _probe()))
''',
    "gen_raises_out": '''
def gen_():
    yield 1
    raise OSError('from gen')
it_ = gen_()
next(it_)
try:
    try:
        raise ValueError('caller')
    except ValueError:
        next(it_)
except OSError as e:
    L.append(('out', _g(e), _probe()))
''',
    # an exception first raised with nothing handled, re-raised out of an activation into a frame that handles
    # another one: a bare `raise` never chains, and a second catch entry is not a second raise
    "gen_bare_reraise_out": '''
def gen_():
    try:
        raise OSError('own')
    except OSError:
        yield 1
        raise
it_ = gen_()
next(it_)
try:
    try:
        raise ValueError('caller')
    except ValueError:
        next(it_)
except OSError as e:
    L.append(('out', _g(e), _probe()))
''',
    "gen_runtime_error_through_finally_out": '''
def gen_():
    yield 1
    try:
        [][1]
    finally:
        L.append(('gen finally', _probe()))
it_ = gen_()
try:
    try:
        raise ValueError('caller')
    except ValueError:
        for _ in it_:
            pass
except IndexError as e:
    L.append(('out', _g(e), _probe()))
''',
    "saved_exception_reraised_through_handlers": '''
try:
    raise OSError('first')
except OSError as e:
    saved_ = e
def again_():
    try:
        raise saved_
    except OSError:
        raise
try:
    try:
        raise ValueError('caller')
    except ValueError:
        again_()
except OSError as e:
    L.append(('out', _g(e), e is saved_, _probe()))
''',
    "bare_reraise_through_outer_handlers": '''
def inner_():
    try:
        raise OSError('inner')
    except OSError:
        raise
try:
    try:
        raise ValueError('a')
    except ValueError:
        try:
            raise TypeError('b')
        except TypeError:
            inner_()
except OSError as e:
    L.append(('out', _g(e), _probe()))
''',
    "genexp_in_handler": '''
try:
    raise ValueError('caller')
except ValueError:
    L.append(list(_probe() for _ in range(2)))
    L.append([_probe() for _ in range(1)])
L.append(('after', _probe()))
''',
    "class_body_in_handler": '''
try:
    raise ValueError('caller')
except ValueError:
    class K_:
        seen = _probe()
    L.append(K_.seen)
''',
    "lambda_closure_after_handler": '''
try:
    raise ValueError('gone')
except ValueError:
    def later_():
        raise
    look_ = lambda: _probe()
try:
    later_()
except RuntimeError as e:
    L.append(('later', _g(e)))
L.append(look_())
try:
    raise TypeError('current')
except TypeError:
    try:
        later_()
    except TypeError as e:
        L.append(('later in a handler', _g(e)))
''',
}


# A class whose call does not return an exception (do_raise: "calling %R should have returned an instance of
# BaseException") needs `__new__` or a metaclass, which are refused at compile time: one program of its own.
# `sys.exc_info()[0]` against the class the program names, by identity (one row: the probe compares names)
IDENTITY = ("def f_():\n    try:\n        raise ValueError('b')\n    except ValueError:\n"
            "        i = sys.exc_info()\n        x = sys.exception()\n"
            "        return (i[0] is type(x), i[0] is ValueError, type(x) is ValueError, i[1] is x)\n")

# an exception class the program only CALLS (never names in a `raise` / `except`): the object it builds
NATIVE_CTOR = ("def f_():\n    e = TypeError()\n    d = TypeError('a', 2)\n"
               "    return (e.args, str(e), e.__context__, e.__cause__, e.__suppress_context__, d.args, type(e).__name__)\n")

REFUSED = {
    "ctor_returns_other": ("class B_(Exception):\n    def __new__(cls):\n        return 1\n"
                           "def f_():\n    try:\n        raise B_\n    except TypeError as e:\n        return _g(e)\n"),
}


# ---- the host stack limit: a deep unwind through each bracket kind leaves no handled exception --------------------
# (a restore that needs a call cannot run where the stack is exhausted; CPython's POP_EXCEPT is an instruction)
DEEP = {
    "handler": "def g_(n):\n    try:\n        raise KeyError(n)\n    except KeyError:\n        g_(n + 1)\n",
    "finally": "def g_(n):\n    try:\n        raise KeyError(n)\n    finally:\n        g_(n + 1)\n",
    "with_exit": ("class D_:\n    def __init__(self, n):\n        self.n = n\n    def __enter__(self):\n        return self\n"
                  "    def __exit__(self, t, v, tb):\n        g_(self.n + 1)\n"
                  "def g_(n):\n    with D_(n):\n        raise KeyError(n)\n"),
    "handler_in_generator": ("def g_(n):\n    try:\n        raise KeyError(n)\n    except KeyError:\n"
                             "        for _ in h_(n + 1):\n            pass\n"
                             "def h_(n):\n    g_(n)\n    yield n\n"),
}
DEEP_BODY = '''
for attempt in range(3):
    try:
        g_(0)
    except BaseException:
        pass
    L.append(('after attempt', attempt, _probe()))
try:
    raise ValueError('new')
except ValueError:
    L.append(('in a new handler', _probe()))
L.append(('after the new handler', _probe()))
'''


# ---- kernels (`@wasm`): the error channel carries a class code, no state ---------------------------------------------
# An exception a kernel raises is chained where it enters JS, to what its CALLER handles; a kernel that handles its own
# exception leaves the caller's state alone. (A kernel that would read the state, or raise while handling, is not
# admitted: the compiler's own admission tests cover that.)
KERNEL_ROWS = ("def k(n: int) -> int:\n    if n > 1:\n        raise ValueError\n    return n\n"
               "def q(n: int) -> int:\n    try:\n        if n > 1:\n            raise ValueError\n"
               "    except ValueError:\n        return -1\n    return n\n"
               "def f_caller_handles():\n    try:\n        try:\n            raise KeyError('caller')\n"
               "        except KeyError:\n            k(2)\n    except ValueError as e:\n        return (_g(e), _probe())\n"
               "def f_nothing_handled():\n    try:\n        k(2)\n    except ValueError as e:\n        return (_g(e), _probe())\n"
               "def f_handled_inside():\n    try:\n        raise KeyError('caller')\n    except KeyError:\n"
               "        return (q(2), q(1), _probe())\n")


# ---- native coroutines: who sends (Objects/genobject.c gen_send_ex2 at the FIRST send) -----------------------------
# A native coroutine starts at its call (docs/known-limitations.md D10); CPython runs it at its first send, on the
# sender's chain. The axes:
#   SUBJECTS   what the coroutine does before its first suspension and after its first resume: read the state, raise
#              with nothing handled, raise inside its own handler, `raise .. from ..`, a bare `raise`, write and read
#              exception fields, call a helper / a generator / another coroutine that does.
#   CREATIONS  how it is created and first sent: the operand of an `await`; stored and awaited later (each side in a
#              handler or not); the argument of `asyncio.gather` / `ensure_future`; stored and gathered; returned by
#              a plain function that is awaited; awaited after it has already run past its first suspension; never
#              awaited.
# A cell where the coroutine READS something its future sender decides, while nothing has sent into it, has no
# CPython value on this target: it is refused (`reads` below marks the subjects, `UNSENT` the creations); every
# other cell equals CPython.
NAME = "def _n(e):\n    return None if e is None else (type(e).__name__, e.args)\n"

# (first segment, after the first resume, reads the sender's state in the first segment, .. after the resume)
SUBJECTS = {
    "probe": ("L.append(('first', _probe()))", "L.append(('resumed', _probe()))", True, True),
    "read_state": ("L.append(('first', _n(sys.exception()), _n(sys.exc_info()[1])))",
                   "L.append(('resumed', _n(sys.exception())))", True, True),
    "bare_raise": ("try:\n    raise\nexcept RuntimeError as r_:\n    L.append(('nothing to re-raise', r_.args))", "pass", True, False),
    "field_read": ("L.append(('field', SH_.__context__, SH_.__cause__, SH_.__suppress_context__))", "pass", True, False),
    "own_handler": ("try:\n    raise OSError('own')\nexcept OSError:\n    L.append(('own', _n(sys.exception()), _n(sys.exc_info()[1])))\n"
                    "    try:\n        raise\n    except OSError as r_:\n        L.append(('bare', _n(r_)))",
                    "try:\n    raise OSError('own2')\nexcept OSError:\n    L.append(('own after resume', _probe()))", False, False),
    "raise_first": ("raise E('first')", "pass", False, False),
    "raise_in_own_handler": ("try:\n    raise OSError('own')\nexcept OSError:\n    raise E('second')", "pass", False, False),
    "raise_from": ("raise E('first') from TypeError('cause')", "pass", False, False),
    "raise_from_none": ("raise E('first') from None", "pass", False, False),
    "runtime_error_first": ("[][1]", "pass", False, False),
    "assert_first": ("assert False, 'a'", "pass", False, False),
    "caught_and_returned": ("try:\n    raise OSError('inner')\nexcept OSError as x_:\n    OUT_.append(x_)", "pass", False, False),
    "raise_after_resume": ("pass", "raise E('late')", False, False),
    "raise_in_handler_after_resume": ("pass", "try:\n    raise OSError('own')\nexcept OSError:\n    raise E('late')", False, False),
    "caught_after_resume": ("pass", "try:\n    raise OSError('inner')\nexcept OSError as x_:\n    OUT_.append(x_)", False, False),
    "helper_raises": ("def h_():\n    raise E('helper')\nh_()", "pass", False, False),
    "generator_raises": ("def g_():\n    yield 1\n    raise E('gen')\nfor _ in g_():\n    pass", "pass", False, False),
    "awaited_callee_raises": ("async def sub_():\n    raise E('sub')\nawait sub_()", "pass", False, False),
    "awaited_callee_reads": ("async def sub_():\n    L.append(('sub', _n(sys.exception())))\nawait sub_()", "pass", True, False),
    "field_write_then_raise": ("SH_.__context__ = OTHER_\ntry:\n    raise SH_\nexcept ValueError:\n    pass", "pass", False, False),
    "raise_then_field_write": ("try:\n    raise SH_\nexcept ValueError:\n    pass\nSH_.__context__ = None\nSH_.__suppress_context__ = True",
                               "pass", False, False),
    "cause_write": ("SH_.__cause__ = OTHER_", "pass", False, False),
    "throw_into_generator": ("def g_():\n    try:\n        yield 1\n    except ValueError as t_:\n        OUT_.append(t_)\n    yield 2\n"
                             "i_ = g_()\nnext(i_)\ntry:\n    raise OSError('own')\nexcept OSError:\n    i_.throw(ValueError('thrown'))",
                             "pass", False, False),
    "close_generator": ("def g_():\n    try:\n        yield 1\n    except GeneratorExit as t_:\n        OUT_.append(t_)\n        raise\n"
                        "i_ = g_()\nnext(i_)\ni_.close()", "pass", False, False),
}

# How the subject `co_()` is created and first sent. `{AW}` stands where the awaiter observes the outcome.
# (creation text, the creation is UNSENT: nothing is known to send into it at its call)
CREATIONS = {
    "await_in_handler": ("try:\n    raise KeyError('awaiter')\nexcept KeyError:\n    {OBS}", "await co_()", False),
    "await_plain": ("{OBS}", "await co_()", False),
    "wrapper_awaited_in_handler": ("def mk_():\n    return co_()\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n    {OBS}", "await mk_()", False),
    "gather_in_handler": ("try:\n    raise KeyError('awaiter')\nexcept KeyError:\n    {OBS}", "(await asyncio.gather(co_()))[0]", False),
    "ensure_future_in_handler": ("try:\n    raise KeyError('creator')\nexcept KeyError:\n    t_ = asyncio.ensure_future(co_())\n{OBS}", "await t_", False),
    "stored_in_handler_awaited_in_handler": ("try:\n    raise KeyError('creator')\nexcept KeyError:\n    c_ = co_()\n"
                                             "try:\n    raise ValueError('awaiter')\nexcept ValueError:\n    {OBS}", "await c_", True),
    "stored_plain_awaited_in_handler": ("c_ = co_()\ntry:\n    raise ValueError('awaiter')\nexcept ValueError:\n    {OBS}", "await c_", True),
    "stored_in_handler_awaited_plain": ("try:\n    raise KeyError('creator')\nexcept KeyError:\n    c_ = co_()\n{OBS}", "await c_", True),
    "stored_plain_awaited_plain": ("c_ = co_()\n{OBS}", "await c_", True),
    "stored_in_handler_gathered": ("try:\n    raise KeyError('creator')\nexcept KeyError:\n    cs_ = [co_()]\n{OBS}", "(await asyncio.gather(*cs_))[0]", True),
    "stored_ran_on_then_awaited_in_handler": ("try:\n    raise KeyError('creator')\nexcept KeyError:\n    c_ = co_()\n"
                                              "await asyncio.sleep(0)\nawait asyncio.sleep(0)\n"
                                              "try:\n    raise ValueError('awaiter')\nexcept ValueError:\n    {OBS}", "await c_", True),
}
RAN_ON_SUBJECTS = ("caught_and_returned", "caught_after_resume", "cause_write", "field_write_then_raise",
                   "raise_then_field_write", "throw_into_generator", "close_generator")
OBS = ("try:\n    r_ = {AW}\n    L.append(('returned', r_))\nexcept BaseException as e_:\n"
       "    L.append(('escaped', _g(e_), type(e_).__name__))\n"
       "L.append(('awaiter state', _probe()))\n")
SHARED = "SH_ = ValueError('shared')\nOTHER_ = KeyError('other')\nOUT_ = []\n"


def _place(shape, obs):
    """`{OBS}` is written at the indentation of the line it stands on."""
    out = []
    for line in shape.split("\n"):
        if line.strip() == "{OBS}":
            out.append(ind(obs, (len(line) - len(line.lstrip())) // 4).rstrip("\n"))
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def coroutine_rows():
    rows = []
    for sname, (first, after, reads_first, reads_after) in SUBJECTS.items():
        for cname, (shape, aw, unsent) in CREATIONS.items():
            co = "async def co_():\n" + ind(first) + "    await asyncio.sleep(0)\n" + ind(after) + "    return 'done'\n"
            tail = ("L.append(('shared', _g(SH_), [_g(x_) for x_ in OUT_]))\n")
            body = SHARED + co + _place(shape, OBS.replace("{AW}", aw)) + tail
            if cname == "stored_ran_on_then_awaited_in_handler" and sname not in RAN_ON_SUBJECTS:
                continue
            cid = f"exc_state.coro.{cname}.{sname}"
            rows.append((cid, f"f_{cname}_{sname}", fn(f"f_{cname}_{sname}", body, True)))
    return rows


# ---- the field log: what an unsent span does to exception fields happens at its first send, in order ----------------
FIELD_LOG = {
    # a raise with nothing handled in the span: _PyErr_SetObject against the SENDER's handled exception
    "sender_is_the_context": '''
async def co_():
    try:
        raise OSError('inner')
    except OSError as x_:
        return x_
try:
    raise KeyError('creator')
except KeyError:
    c_ = co_()
try:
    raise ValueError('awaiter')
except ValueError:
    r_ = await c_
L.append(_g(r_))
''',
    # PyException_SetCause's two stores come AFTER what other code wrote before the send
    "cause_after_the_creators_writes": '''
e_ = ValueError('e')
cause_ = KeyError('cause')
async def co_():
    try:
        raise e_ from cause_
    except ValueError:
        pass
c_ = co_()
e_.__cause__ = None
e_.__suppress_context__ = False
await c_
L.append((e_.__cause__ is cause_, e_.__suppress_context__, _g(e_)))
''',
    # a field write of the span before its first raise is not visible before the send
    "owner_write_not_visible_before_the_send": '''
e_ = ValueError('e')
other_ = KeyError('other')
async def co_():
    e_.__context__ = other_
    try:
        raise e_
    except ValueError:
        pass
c_ = co_()
L.append(('before the send', e_.__context__))
await c_
L.append(('after the send', e_.__context__ is other_, _g(e_)))
''',
    "owner_write_through_a_helper": '''
e_ = ValueError('e')
other_ = KeyError('other')
def w_():
    e_.__context__ = other_
    e_.__suppress_context__ = True
async def co_():
    w_()
c_ = co_()
L.append(('before the send', e_.__context__, e_.__suppress_context__))
await c_
L.append(('after the send', e_.__context__ is other_, e_.__suppress_context__))
''',
    "owner_write_through_a_generator": '''
e_ = ValueError('e')
other_ = KeyError('other')
def w_():
    e_.__context__ = other_
    yield 1
async def co_():
    for _ in w_():
        pass
c_ = co_()
L.append(('before the send', e_.__context__))
await c_
L.append(('after the send', e_.__context__ is other_))
''',
    "owner_write_through_an_awaited_callee": '''
e_ = ValueError('e')
other_ = KeyError('other')
async def w_():
    e_.__context__ = other_
async def co_():
    await w_()
c_ = co_()
L.append(('before the send', e_.__context__))
await c_
L.append(('after the send', e_.__context__ is other_))
''',
    # the cut _PyErr_SetObject makes on ANOTHER object is not undone by a later write of the span
    "cut_then_clear": '''
e_ = ValueError('e')
h_ = KeyError('h')
h_.__context__ = e_
async def co_():
    try:
        raise e_
    except ValueError:
        pass
    e_.__context__ = None
c_ = co_()
try:
    raise h_
except KeyError:
    await c_
L.append((h_.__context__ is None, e_.__context__, _g(h_), _g(e_)))
''',
    # two transitions that do not commute: chain h -> e1 -> b -> e2, raises of e1 then e2, sent under h
    "noncommuting_transitions": '''
h_ = KeyError('h')
e1_ = ValueError('e1')
b_ = TypeError('b')
e2_ = RuntimeError('e2')
h_.__context__ = e1_
e1_.__context__ = b_
b_.__context__ = e2_
async def co_():
    try:
        raise e1_
    except ValueError:
        pass
    try:
        raise e2_
    except RuntimeError:
        pass
c_ = co_()
try:
    raise h_
except KeyError:
    await c_
L.append((b_.__context__ is e2_, h_.__context__ is None, e1_.__context__ is h_, e2_.__context__ is h_))
''',
    # the no-write branches: the sender handles nothing; the sender handles the raised exception itself
    "prior_context_kept_when_the_sender_handles_nothing": '''
old_ = KeyError('old')
e_ = ValueError('e')
e_.__context__ = old_
async def co_():
    try:
        raise e_
    except ValueError:
        pass
c_ = co_()
await c_
L.append((e_.__context__ is old_, _g(e_)))
''',
    "sender_handles_the_raised_exception": '''
e_ = ValueError('e')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
c_ = co_()
try:
    raise e_
except ValueError:
    await c_
L.append((e_.__context__, _g(e_)))
''',
    "context_cut_at_the_send": '''
e_ = ValueError('e')
h_ = KeyError('h')
m_ = OSError('m')
h_.__context__ = m_
m_.__context__ = e_
async def co_():
    try:
        raise e_
    except ValueError:
        pass
c_ = co_()
try:
    raise h_
except KeyError:
    await c_
L.append((_g(e_), m_.__context__))
''',
    # other code's write before the send is the state the transition sees
    "creator_write_then_send": '''
e_ = ValueError('e')
x_ = KeyError('x')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
c_ = co_()
e_.__context__ = x_
try:
    raise OSError('awaiter')
except OSError:
    await c_
L.append(_g(e_))
''',
    # two unsent coroutines raise one exception: each transition at its own send
    "two_unsent_in_send_order": '''
e_ = ValueError('e')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
a_ = co_()
b_ = co_()
try:
    raise KeyError('first sender')
except KeyError:
    await b_
L.append(('after b', _g(e_)))
try:
    raise OSError('second sender')
except OSError:
    await a_
L.append(('after a', _g(e_)))
''',
    "never_sent": '''
e_ = ValueError('e')
other_ = KeyError('other')
async def co_():
    e_.__context__ = other_
    try:
        raise e_ from other_
    except ValueError:
        pass
try:
    raise OSError('creator')
except OSError:
    c_ = co_()
await asyncio.sleep(0)
L.append(('never sent so far', e_.__context__, e_.__cause__, e_.__suppress_context__))
await c_
L.append(('sent with nothing handled', _g(e_)))
''',
    "seventeen_raises": '''
es_ = [ValueError(i) for i in range(17)]
async def co_():
    for x_ in es_:
        try:
            raise x_
        except ValueError:
            pass
c_ = co_()
try:
    raise KeyError('awaiter')
except KeyError:
    await c_
L.append([_g(x_) for x_ in es_])
''',
    # an unsent coroutine first sent by another unsent one: its effects continue that one's, at that point
    "unsent_sent_by_unsent": '''
e1_ = ValueError('e1')
e2_ = TypeError('e2')
async def inner_():
    try:
        raise e2_
    except TypeError:
        pass
async def outer_():
    i_ = inner_()
    try:
        raise e1_
    except ValueError:
        await i_
c_ = outer_()
L.append(('before', e1_.__context__, e2_.__context__))
try:
    raise KeyError('awaiter')
except KeyError:
    await c_
L.append(('after', _g(e1_), _g(e2_)))
''',
    "raise_in_own_handler_source": '''
e_ = ValueError('e')
async def co_():
    try:
        raise OSError('own')
    except OSError:
        try:
            raise e_
        except ValueError:
            pass
c_ = co_()
try:
    raise KeyError('awaiter')
except KeyError:
    await c_
L.append(_g(e_))
''',
    # a coroutine an async generator's body creates and awaits is sent by the generator, not by the `async for`
    # step that resumed it; one it only stores stays unsent
    "created_inside_an_async_generator": '''
e_ = ValueError('e')
later_ = []
async def helper_():
    try:
        raise e_
    except ValueError:
        pass
    return 'helped'
async def ag_():
    try:
        raise OSError('in the generator')
    except OSError:
        c_ = helper_()
        later_.append(helper_())
        yield await c_
    yield 2
out_ = []
try:
    raise KeyError('consumer')
except KeyError:
    async for v_ in ag_():
        out_.append(v_)
L.append((out_, _g(e_)))
L.append(await later_[0])
''',
    # the same through `__anext__` written as a coroutine: the step's claim is that coroutine's
    "anext_coroutine_reads_the_consumers_exception": '''
class It_:
    def __init__(self):
        self.n = 0
    def __aiter__(self):
        return self
    async def __anext__(self):
        self.n += 1
        if self.n > 2:
            raise StopAsyncIteration
        return (self.n, _n(sys.exception()))
out_ = []
try:
    raise KeyError('consumer')
except KeyError:
    async for v_ in It_():
        out_.append(v_)
    out_.append([v_ async for v_ in It_()])
L.append(out_)
''',
    # an unsent coroutine first sent by another unsent one keeps running in that one's span
    "unsent_sent_by_unsent_runs_on": '''
e1_ = ValueError('e1')
e2_ = TypeError('e2')
e3_ = OSError('e3')
async def callee_():
    await asyncio.sleep(0)
    e1_.__context__ = e3_
async def inner_():
    try:
        raise e2_
    except TypeError:
        try:
            raise e3_
        except OSError:
            pass
    await callee_()
async def outer_():
    i_ = inner_()
    await i_
c_ = outer_()
await asyncio.sleep(0)
await asyncio.sleep(0)
L.append(('before', e1_.__context__, e2_.__context__, e3_.__context__))
try:
    raise KeyError('awaiter')
except KeyError:
    await c_
L.append(('after', _g(e1_), _g(e2_), _g(e3_)))
''',
    # a claimed call that raises before any coroutine takes its claim: the claim ends with the call
    "awaited_call_raises_synchronously": '''
def plain_():
    raise OSError('plain')
async def stored_():
    try:
        raise ValueError('stored')
    except ValueError as x_:
        return x_
async def no_handler_():
    await plain_()
try:
    await plain_()
except OSError as e:
    L.append(('direct', _g(e)))
c_ = stored_()
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await no_handler_()
    except OSError as e:
        L.append(('through a coroutine', _g(e)))
    d_ = stored_()
    L.append(_g(await c_))
L.append(_g(await d_))
try:
    await asyncio.gather(plain_())
except OSError as e:
    L.append(('entry point argument', _g(e)))
L.append(_g(await stored_()))
''',
    # a future's exception that leaves the awaiting coroutine with no handler of its own is raised in THAT frame
    "future_result_through_a_frame": '''
async def bad_():
    raise OSError('task')
async def mid_():
    await asyncio.gather(bad_())
async def top_():
    await mid_()
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await top_()
    except OSError as e:
        L.append(_g(e))
try:
    await top_()
except OSError as e:
    L.append(_g(e))
''',
    # one coroutine handed to two entry points
    "adopted_twice": '''
e_ = ValueError('e')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
    await asyncio.sleep(0)
    return _n(sys.exception())
try:
    raise KeyError('awaiter')
except KeyError:
    t_ = asyncio.ensure_future(co_())
    L.append(await asyncio.gather(t_))
L.append(_g(e_))
''',
    # a quiet coroutine an awaited call created and handed to an entry point: the loop sends
    "quiet_stray_adopted_as_a_task": '''
async def co_():
    await asyncio.sleep(0)
    return _n(sys.exception())
def mk_():
    c_ = co_()
    return asyncio.ensure_future(c_)
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await mk_())
''',
    # an `__anext__` coroutine that suspends, one that raises, and an iterator that is not one
    "anext_shapes": '''
class It_:
    def __init__(self, bad):
        self.n = 0
        self.bad = bad
    def __aiter__(self):
        return self
    async def __anext__(self):
        self.n += 1
        await asyncio.sleep(0)
        if self.n > 2:
            if self.bad:
                raise OSError('anext')
            raise StopAsyncIteration
        return (self.n, _n(sys.exception()))
out_ = []
try:
    raise KeyError('consumer')
except KeyError:
    async for v_ in It_(False):
        out_.append(v_)
    try:
        async for v_ in It_(True):
            out_.append(v_)
    except OSError as e:
        out_.append(_g(e))
L.append(out_)
''',
    # (known differences, pinned: an `await` of a value that is not awaitable; a coroutine function the host requires as an engine `async function`)
    "await_non_awaitable.known": '''
out_ = []
try:
    out_.append(await None)
except TypeError as e:
    out_.append(type(e).__name__)
L.append(out_)
''',
    "async_for_non_iterable": '''
class NoNext_:
    def __aiter__(self):
        return 5
for src_ in (None, 5, NoNext_()):
    try:
        async for v_ in src_:
            pass
    except TypeError as e:
        L.append((type(e).__name__, _g(e)[0][4]))
''',
    # a coroutine function the host may call directly (the `"use server"` directive: the emitter keeps an engine
    # `async function`): called from Python code, the claim of the `await` / the entry point names its sender; with
    # no claim it runs on the chain of the frame that calls it (a synchronous callee's rule)
    "host_called.awaited": '''
async def act_():
    "use server"
    return _n(sys.exception())
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await act_())
L.append(await act_())
''',
    "host_called.stored_awaited_in_its_handler": '''
async def act_():
    "use server"
    return _n(sys.exception())
try:
    raise KeyError('awaiter')
except KeyError:
    c_ = act_()
    L.append(await c_)
''',
    "host_called.made_by_a_plain_function": '''
async def act_():
    "use server"
    return _n(sys.exception())
def mk_():
    return act_()
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await mk_())
''',
    "host_called.raise_is_chained": '''
async def act_():
    "use server"
    raise ValueError('in act')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await act_()
    except ValueError as v_:
        L.append(_g(v_))
''',
    "host_called.bare_reraise": '''
async def act_():
    "use server"
    try:
        raise
    except BaseException as r_:
        return _g(r_)
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await act_())
''',
    "host_called.task": '''
async def act_():
    "use server"
    return _n(sys.exception())
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await asyncio.ensure_future(act_()))
    L.append(await asyncio.gather(act_(), act_()))
''',
    "host_called.in_an_unsent_span": '''
async def act_(e):
    "use server"
    e.__context__ = None
    return 1
async def co_(e):
    p_ = act_(e)
    return await p_
h_ = ValueError('h')
e_ = KeyError('e')
e_.__context__ = h_
c_ = co_(e_)
L.append(e_.__context__ is h_)
L.append(await c_)
L.append(e_.__context__ is None)
''',
    # an `async for` step is an `await` of what `__anext__` returned (bytecodes.c GET_ANEXT, SEND): a future's
    # exception is re-raised in the awaiting frame (asyncio Future.__await__ -> result()), and one that left a
    # coroutine / async generator with no handler of its own was raised on a chain topped by the awaiting frame
    "step_future.anext_coroutine_awaits_a_failed_task": '''
async def boom_():
    raise ValueError('task')
class It_:
    def __aiter__(self):
        return self
    async def __anext__(self):
        await asyncio.ensure_future(boom_())
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in It_():
            pass
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.anext_returns_a_failed_task": '''
async def boom_():
    raise ValueError('task')
class It_:
    def __aiter__(self):
        return self
    def __anext__(self):
        return asyncio.ensure_future(boom_())
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in It_():
            pass
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.async_generator_awaits_a_failed_task": '''
async def boom_():
    raise ValueError('task')
async def ag_():
    yield 0
    await asyncio.ensure_future(boom_())
    yield 1
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in ag_():
            L.append(v_)
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.async_generator_handles_it_itself": '''
async def boom_():
    raise ValueError('task')
async def ag_():
    try:
        raise OSError('own')
    except OSError:
        await asyncio.ensure_future(boom_())
    yield 1
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in ag_():
            pass
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.async_generator_raises_in_its_handler": '''
async def ag_():
    await asyncio.sleep(0)
    try:
        raise OSError('own')
    except OSError:
        raise ValueError('step')
    yield 1
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in ag_():
            pass
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.anext_raises_itself": '''
class It_:
    def __aiter__(self):
        return self
    async def __anext__(self):
        await asyncio.sleep(0)
        raise ValueError('step')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in It_():
            pass
    except ValueError as x_:
        L.append(_g(x_))
''',
    "step_future.anext_handles_the_failed_task": '''
async def boom_():
    raise ValueError('task')
class It_:
    def __aiter__(self):
        return self
    async def __anext__(self):
        try:
            await asyncio.ensure_future(boom_())
        except ValueError:
            raise TypeError('step')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in It_():
            pass
    except TypeError as x_:
        L.append(_g(x_))
''',
    # a pending task's exception enters the awaiting stack by the task's wakeup (`coro.throw(exc)`): each frame it
    # passes chains it to that frame's OWN handled exception only (_gen_throw -> _PyErr_ChainStackItem)
    "throw_in.caught_inside_the_coroutine": '''
async def boom_():
    raise ValueError('task')
async def co_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError as v_:
        return _g(v_)
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await co_())
''',
    "throw_in.caught_inside_its_handler": '''
async def boom_():
    raise ValueError('task')
async def co_():
    try:
        raise OSError('own')
    except OSError:
        try:
            await asyncio.ensure_future(boom_())
        except ValueError as v_:
            return _g(v_)
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await co_())
''',
    "throw_in.new_exception_leaves_the_segment": '''
async def boom_():
    raise ValueError('task')
async def co_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        raise TypeError('new')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await co_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.a_later_segment_is_a_send": '''
async def boom_():
    raise ValueError('task')
async def co_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    await asyncio.sleep(0)
    try:
        raise OSError('own')
    except OSError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await co_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.async_generator_yields_after_it": '''
async def boom_():
    raise ValueError('task')
async def ag_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    yield 1
    try:
        raise OSError('own')
    except OSError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        async for v_ in ag_():
            L.append(v_)
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_goes_on_through_a_completed_await": '''
async def boom_():
    raise ValueError('task')
async def one_():
    return 1
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    L.append(await one_())
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_ends_at_an_await_that_suspends": '''
async def boom_():
    raise ValueError('task')
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    await asyncio.sleep(0)
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_goes_on_through_a_coroutine_that_raises": '''
async def boom_():
    raise ValueError('task')
async def raiser_():
    raise OSError('r')
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    try:
        await raiser_()
    except OSError:
        pass
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_goes_on_through_a_plain_step": '''
async def boom_():
    raise ValueError('task')
async def ag_():
    yield 1
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    async for v_ in ag_():
        L.append(v_)
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_ends_at_a_step_that_suspends": '''
async def boom_():
    raise ValueError('task')
async def ag_():
    await asyncio.sleep(0)
    yield 1
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    async for v_ in ag_():
        L.append(v_)
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_goes_on_through_a_plain_anext": '''
async def boom_():
    raise ValueError('task')
class It_:
    def __init__(self):
        self.n = 0
    def __aiter__(self):
        return self
    async def __anext__(self):
        self.n += 1
        if self.n > 1:
            raise StopAsyncIteration
        return self.n
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    async for v_ in It_():
        L.append(v_)
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_goes_on_through_an_async_comprehension": '''
async def boom_():
    raise ValueError('task')
async def one_():
    return 1
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    L.append([await one_() for _ in range(2)])
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.segment_left_through_an_await_that_raises": '''
async def boom_():
    raise ValueError('task')
async def raiser_():
    try:
        raise IndexError('own')
    except IndexError:
        raise TypeError('later')
async def mid_():
    try:
        await asyncio.ensure_future(boom_())
    except ValueError:
        pass
    await raiser_()
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except TypeError as t_:
        L.append(_g(t_))
''',
    "throw_in.two_frames_without_handlers": '''
async def boom_():
    raise ValueError('task')
async def inner_():
    await asyncio.ensure_future(boom_())
async def mid_():
    await inner_()
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mid_()
    except ValueError as v_:
        L.append(_g(v_))
''',
    # gen.throw() in an unsent span: the thrown exception's chaining to the generator's own item
    # (_PyErr_ChainStackItem) happens when the span runs in CPython, after its first send
    "gen_throw_in_an_unsent_span": '''
def g_():
    try:
        raise OSError('own')
    except OSError:
        yield 1
async def co_(gen, e):
    try:
        gen.throw(e)
    except ValueError:
        pass
    return 1
gen_ = g_()
next(gen_)
e_ = ValueError('t')
c_ = co_(gen_, e_)
L.append(_g(e_))
L.append(await c_)
L.append(_g(e_))
''',
    "host_called.a_failing_task_passes_through_it": '''
async def boom_():
    raise ValueError('task')
async def act_():
    "use server"
    try:
        raise OSError('own')
    except OSError:
        await asyncio.ensure_future(boom_())
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await act_()
    except ValueError as v_:
        L.append(_g(v_))
''',
    "host_called.stored_awaited_elsewhere.known": '''
async def act_():
    "use server"
    return _n(sys.exception())
c_ = act_()
try:
    raise KeyError('later')
except KeyError:
    L.append(await c_)
''',
    "gather_unexpected_keyword": '''
async def co_():
    return 1
c_ = co_()
try:
    await asyncio.gather(c_, return_exceptions=True, wrong=1)
except TypeError as e:
    L.append((type(e).__name__, e.args))
L.append(await c_)
''',
    # a task: the loop sends, with nothing handled
    "gathered_under_a_handler": '''
e_ = ValueError('e')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
cs_ = [co_()]
try:
    raise KeyError('awaiter')
except KeyError:
    await asyncio.gather(*cs_)
L.append(_g(e_))
''',
}

# ---- every shape of the call that is an `await`'s operand ------------------------------------------------------------
# CPython sends into the coroutine at the `await`, whatever expression produced it, so its first statement runs on
# the awaiter's chain and receives exactly the arguments written. `sub_` reports both.
CALL_SETUP = '''
async def sub_(*a, **k):
    return (a, sorted(k.items()), _n(sys.exception()))
async def two_(x, y=5, *, z=7):
    return (x, y, z, _n(sys.exception()))
def plain_(*a):
    return sub_(*a)
class K_:
    def __init__(self):
        self.inner = self
        self.fn = sub_
    async def m(self, *a, **k):
        return ('m', a, sorted(k.items()), _n(sys.exception()))
    alias = m
    @staticmethod
    async def s(*a):
        return ('s', a, _n(sys.exception()))
    @classmethod
    async def c(cls, *a):
        return ('c', cls.__name__, a, _n(sys.exception()))
    async def __call__(self, *a):
        return ('call', a, _n(sys.exception()))
    @property
    def prop(self):
        return sub_
    def sync_returns(self, *a):
        return self.m(*a)
class S_(K_):
    async def m(self, *a, **k):
        return ('sub', await super().m(*a, **k))
k_ = K_()
s_ = S_()
args_ = (1, 2)
kw_ = {'p': 1, 'q': 2}
box_ = [sub_, k_.m]
def get_():
    return sub_
async def outer_():
    return 'arg'
'''
CALL_SHAPES = {
    "name_no_args": "sub_()",
    "name_args": "sub_(1, 'a')",
    "name_keywords": "sub_(1, p=2, q=3)",
    "name_star": "sub_(*args_)",
    "name_star_star": "sub_(*args_, **kw_)",
    "name_star_mixed": "sub_(0, *args_, 9, r=1, **kw_)",
    "defaults": "two_(1)",
    "defaults_keyword_only": "two_(1, z=2)",
    "defaults_all": "two_(1, 2, z=3)",
    "method": "k_.m(1)",
    "method_no_args": "k_.m()",
    "method_keywords": "k_.m(1, p=2)",
    "method_star": "k_.m(*args_, **kw_)",
    "method_alias": "k_.alias(1)",
    "static_on_instance": "k_.s(1)",
    "static_on_class": "K_.s(1, 2)",
    "classmethod_on_instance": "k_.c(1)",
    "classmethod_on_class": "K_.c()",
    "unbound_method": "K_.m(k_, 1)",
    "callable_object": "k_(1)",
    "attribute_chain": "k_.inner.inner.m(1)",
    "attribute_holding_function": "k_.fn(1)",
    "property_returning_function": "k_.prop(1)",
    "subscript_callee": "box_[0](1)",
    "subscript_bound_method": "box_[1](1)",
    "call_result_callee": "get_()(1)",
    "lambda_callee": "(lambda *a: sub_(*a))(1)",
    "plain_function_returning_it": "plain_(1)",
    "method_returning_it": "k_.sync_returns(1)",
    "super_method": "s_.m(1, p=2)",
    "nested_call_argument": "sub_(len([1, 2]), max(1, 2))",
    "awaited_argument": "sub_(await outer_())",
    "conditional_callee": "(sub_ if True else two_)(1)",
    "getattr_callee": "getattr(k_, 'm')(1)",
}


# the same call shapes as the argument of a task entry point: the loop sends, with nothing handled
ENTRY_SHAPES = ("name_no_args", "name_args", "name_keywords", "name_star_star", "defaults_keyword_only", "method",
                "method_keywords", "method_star", "static_on_class", "callable_object", "plain_function_returning_it",
                "super_method")
ENTRIES = {
    "gather": "(await asyncio.gather({C}))[0]",
    "gather_two": "await asyncio.gather({C}, {C})",
    "ensure_future": "await asyncio.ensure_future({C})",
    "gather_return_exceptions": "await asyncio.gather({C}, return_exceptions=True)",
}


def call_shape_rows():
    rows = []
    for ename, entry in ENTRIES.items():
        for name in ENTRY_SHAPES:
            use = entry.replace("{C}", CALL_SHAPES[name])
            body = (CALL_SETUP + "L.append(('plain', " + use + "))\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                    "    L.append(('in a handler', " + use + "))\n")
            rows.append((f"exc_state.entry_shape.{ename}.{name}", f"f_{ename}_{name}", fn(f"f_{ename}_{name}", body, True)))
    for name, call in CALL_SHAPES.items():
        body = (CALL_SETUP + "L.append(('plain', await " + call + "))\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                "    L.append(('in a handler', await " + call + "))\n")
        rows.append((f"exc_state.call_shape.{name}", f"f_{name}", fn(f"f_{name}", body, True)))
    return rows


# a coroutine created inside an awaited call that is not what the call returns: nothing sends into it
MISCLAIM = {
    # the stray coroutine does nothing with exception state and is still running: it is simply unsent
    "quiet_orphan_suspends": '''
kept_ = []
e_ = ValueError('e')
async def side_():
    await asyncio.sleep(0)
    try:
        raise e_
    except ValueError:
        pass
    return 'side'
async def real_():
    return 'real'
def mk_():
    kept_.append(side_())
    return real_()
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await mk_())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
L.append(('before its await', e_.__context__))
try:
    raise OSError('second awaiter')
except OSError:
    L.append(await kept_[0])
L.append(_g(e_))
''',
    # the orphan does nothing with exception state: nothing depended on the claim it took
    "quiet_orphan": '''
kept_ = []
async def side_():
    return 'side'
async def real_():
    raise E('real')
def mk_():
    kept_.append(side_())
    return real_()
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        await mk_()
    except E as e_:
        L.append(_g(e_))
L.append(await kept_[0])
''',
    # the same factory, the coroutine raising before the factory hands it to the entry point: it ran under the
    # awaiting frame, and the loop is what sends into a task
    "raised_then_adopted_as_a_task": '''
e_ = ValueError('e')
async def co_():
    try:
        raise e_
    except ValueError:
        pass
    await asyncio.sleep(0)
    return 'done'
def mk_():
    c_ = co_()
    return asyncio.ensure_future(c_)
try:
    raise KeyError('awaiter')
except KeyError:
    try:
        L.append(await mk_())
    except BaseException as x_:
        L.append(('escaped', type(x_).__name__, x_.args))
L.append(_g(e_))
''',
    # the orphan raised as if the `await` had sent into it, and is still running: refused where it resumes
    "orphan_raised": '''
kept_ = []
async def side_():
    try:
        raise OSError('side')
    except OSError as x_:
        pass
    await asyncio.sleep(0)
    return 'side'
async def real_():
    return 'real'
def mk_():
    kept_.append(side_())
    return real_()
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await mk_())
try:
    L.append(await kept_[0])
except BaseException as e_:
    L.append(('escaped', type(e_).__name__, e_.args))
''',
}


# ---- a coroutine created by the code that makes an awaited call's callee or its result -------------------------
# (`genobject.c gen_send_ex2`: a coroutine's frame first runs, and links `previous_item`, at its FIRST send;
# `bytecodes.c RETURN_GENERATOR`: the call runs nothing of it.) The awaited call runs a plain function, a getter, a
# decorator's wrapper, a callable object, ... that creates a SIDE coroutine before it returns the awaited one; the side
# coroutine is then sent from somewhere else, or never. Observed: what the side coroutine's first segment sees
# (`sys.exception()`, a bare `raise`, the `__context__` of a raise, after its first suspension), WHEN it runs
# (`ORDER_`), and what the awaited coroutine sees.
FACTORY_SETUP = """
ORDER_ = []
kept_ = []
async def side_():
    ORDER_.append('side starts')
    r_ = [_n(sys.exception())]
    try:
        raise
    except RuntimeError:
        r_.append('bare raise: nothing')
    except BaseException as b_:
        r_.append(('bare raise', _n(b_)))
    try:
        raise E('side')
    except E as x_:
        r_.append(('context', _n(x_.__context__)))
    await asyncio.sleep(0)
    r_.append(('resumed', _n(sys.exception())))
    return r_
async def target_(*a):
    return ('target', a, _n(sys.exception()))
def mk_():
    kept_.append(side_())
    return target_()
class Getter_:
    @property
    def fn(self):
        kept_.append(side_())
        return target_
    @property
    def co(self):
        kept_.append(side_())
        return target_()
    def method(self):
        kept_.append(side_())
        return target_()
    @staticmethod
    def static():
        kept_.append(side_())
        return target_()
    @classmethod
    def klass(cls):
        kept_.append(side_())
        return target_()
getter_ = Getter_()
def deco_(f):
    def w_(*a):
        kept_.append(side_())
        return f(*a)
    return w_
@deco_
async def decorated_():
    return ('decorated', _n(sys.exception()))
class Callable_:
    def __call__(self):
        kept_.append(side_())
        return target_()
callable_ = Callable_()
lam_ = lambda: (kept_.append(side_()), target_())[1]
def closure_():
    def inner_():
        kept_.append(side_())
        return target_()
    return inner_
def arg_():
    kept_.append(side_())
    return 'arg'
"""
FACTORY_CREATORS = {
    "plain_function": "mk_()",
    "property_returning_the_function": "getter_.fn()",
    "property_returning_the_coroutine": "getter_.co",
    "sync_method": "getter_.method()",
    "staticmethod": "Getter_.static()",
    "classmethod": "getter_.klass()",
    "decorator_wrapper": "decorated_()",
    "callable_object": "callable_()",
    "lambda": "lam_()",
    "closure": "closure_()()",
    "argument_of_the_awaited_call": "target_(arg_())",
}
# where (and whether) the side coroutine is sent: its first send decides its chain
FACTORY_SENDS = {
    "awaited_after_the_handler": ("", "L.append(('side', await kept_[-1]))\n"),
    "awaited_in_the_same_handler": ("    L.append(('side', await kept_[-1]))\n", ""),
    "awaited_in_another_handler": ("", "try:\n    raise OSError('second')\nexcept OSError:\n"
                                       "    L.append(('side', await kept_[-1]))\n"),
    "task_in_a_handler": ("    L.append(('side', await asyncio.ensure_future(kept_[-1])))\n", ""),
    "gathered_in_a_handler": ("    L.append(('side', (await asyncio.gather(kept_[-1]))[0]))\n", ""),
    "never_sent": ("", ""),
}


def factory_rows():
    rows = []
    for cname, expr in FACTORY_CREATORS.items():
        for sname, (inside, after) in FACTORY_SENDS.items():
            name = f"f_{cname}_{sname}"
            body = ("ORDER_.clear()\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                    f"    L.append(('awaited', await {expr}))\n    ORDER_.append('awaited call done')\n"
                    + inside + "ORDER_.append('handler left')\n" + after + "L.append(('order', list(ORDER_)))\n")
            rows.append((f"exc_state.factory.{cname}.{sname}", name, fn(name, body, True)))
    return rows


# ---- a call whose callee is SPELLED like an asyncio entry point: the entry point's semantics follow the binding ----
# the name resolves to (the loop sends into a task: no handled exception; any other callee is an ordinary call, and
# the coroutine it returns is sent by the `await`). `leaf_` is a native coroutine, `act_` one the host may call
# directly (an engine `async function`, which takes the call's sender claim at its call).
SHADOW_SETUP = """
import asyncio as aio_
from asyncio import ensure_future, gather
from asyncio import ensure_future as ef_alias_
def identity_(x):
    return x
def gather_one_(*xs):
    return xs[0]
class NotAsyncio_:
    def ensure_future(self, x):
        return x
    def gather(self, *xs):
        return xs[0]
not_asyncio_ = NotAsyncio_()
async def leaf_():
    return _n(sys.exception())
async def act_():
    "use server"
    return _n(sys.exception())
"""
SHADOWS = {
    # (binding of the callee, the awaited expression with {C} = the coroutine call, extra parameters, prologue)
    "parameter": ("ensure_future", "await ensure_future({C})", "ensure_future=identity_", ""),
    "parameter_gather": ("gather", "await gather({C})", "gather=gather_one_", ""),
    "local_assignment": ("ensure_future", "await ensure_future({C})", "", "ensure_future = identity_\n"),
    "local_assigned_after_use_elsewhere": ("ensure_future", "await ensure_future({C})", "",
                                           "if False:\n    ensure_future = None\nensure_future = identity_\n"),
    "for_target": ("ensure_future", "await ensure_future({C})", "", "for ensure_future in (identity_,):\n    pass\n"),
    "with_target": ("ensure_future", "await ensure_future({C})", "",
                    "class W_:\n    def __enter__(self):\n        return identity_\n    def __exit__(self, *a):\n"
                    "        return False\nwith W_() as ensure_future:\n    pass\n"),
    "nested_def": ("ensure_future", "await ensure_future({C})", "", "def ensure_future(x):\n    return x\n"),
    "walrus": ("ensure_future", "await ensure_future({C})", "", "(ensure_future := identity_)\n"),
    "import_alias_parameter": ("ef_alias_", "await ef_alias_({C})", "ef_alias_=identity_", ""),
    "namespace_receiver_parameter": ("aio_", "await aio_.ensure_future({C})", "aio_=not_asyncio_", ""),
    "namespace_receiver_local": ("aio_", "await aio_.gather({C})", "", "aio_ = not_asyncio_\n"),
    "asyncio_parameter": ("asyncio", "await asyncio.ensure_future({C})", "asyncio=not_asyncio_", ""),
    # the controls: the callee IS asyncio's entry point (a task: CPython reads nothing handled)
    "unshadowed": ("ensure_future", "await ensure_future({C})", "", ""),
    "unshadowed_alias": ("ef_alias_", "await ef_alias_({C})", "", ""),
    "unshadowed_namespace": ("aio_", "await aio_.ensure_future({C})", "", ""),
    "unshadowed_gather": ("gather", "(await gather({C}))[0]", "", ""),
    "parameter_bound_to_the_entry_point": ("ensure_future", "await ensure_future({C})",
                                           "ensure_future=aio_.ensure_future", ""),
}


# ---- task interleaving: the order in which two tasks' steps run (`tasks.py Task.__step`; `bytecodes.c _SEND`: an
# `await` of a coroutine that completes does not yield to the loop, a pending future does). Each task logs after each
# of its three awaits of one SHAPE; the observation is the merged log. The microtask schedule is the engine's on main
# and on the head alike (the head's `await` of a coroutine receives the body's own Promise), so a row that differs
# from CPython differs the same way on main.
INTERLEAVE_SETUP = """
async def done_():
    return 1
async def nested_():
    return await done_()
async def slept_():
    await asyncio.sleep(0)
    return 1
"""
INTERLEAVE_SHAPES = {
    "coroutine_that_completes": "await done_()",
    "nested_coroutine": "await nested_()",
    "coroutine_that_sleeps": "await slept_()",
    "sleep_zero": "await asyncio.sleep(0)",
    "task_of_a_coroutine": "await asyncio.ensure_future(done_())",
    "gather_of_a_coroutine": "await asyncio.gather(done_())",
    "stored_coroutine": "c_ = done_()\n    await c_",
}
INTERLEAVE_DRIVERS = {
    "gather": "await asyncio.gather(a_(), b_())",
    "ensure_future_then_await": "t_ = asyncio.ensure_future(a_())\nawait b_()\nawait t_",
}


def interleave_rows():
    rows = []
    shapes = list(INTERLEAVE_SHAPES.items())
    for dname, drive in INTERLEAVE_DRIVERS.items():
        for an, a in shapes:
            for bn, b in shapes:
                if dname != "gather" and an != bn and bn not in ("coroutine_that_completes", "sleep_zero"):
                    continue
                name = f"f_{dname}_{an}_{bn}"
                body = ("LOG_ = []\n"
                        f"async def a_():\n    for i_ in range(3):\n        {a.replace(chr(10), chr(10) + '    ')}\n"
                        "        LOG_.append(('a', i_))\n"
                        f"async def b_():\n    for i_ in range(3):\n        {b.replace(chr(10), chr(10) + '    ')}\n"
                        "        LOG_.append(('b', i_))\n"
                        + drive + "\nL.append(LOG_)\n")
                rows.append((f"exc_state.interleave.{dname}.{an}.{bn}", name, fn(name, body, True)))
    return rows


# ---- JavaScript interop with a coroutine object, and a host-called coroutine call as a keyword argument
INTEROP = {
    # a coroutine object's `then` (a JavaScript Promise method; CPython: AttributeError): JavaScript code taking the
    # coroutine's result sends into it as the loop does, whatever the calling frame handles
    "then_called_in_a_handler": """
async def leaf_():
    return _n(sys.exception())
c_ = leaf_()
try:
    raise KeyError('caller')
except KeyError:
    try:
        c_.then(lambda v_: L.append(('then', v_)))
    except AttributeError as e_:
        L.append(('attribute error', str(e_)))
await asyncio.sleep(0)
""",
    # a coroutine awaited a second time, and one awaited after an entry point ran it: CPython refuses both
    # (genobject.c: "cannot reuse already awaited coroutine"); here the same Promise is received again, and the
    # sender of the first send stays the coroutine's
    "awaited_again": """
async def leaf_():
    return _n(sys.exception())
c_ = leaf_()
try:
    raise KeyError('first')
except KeyError:
    L.append(await c_)
for again_ in (lambda: c_, lambda: asyncio.ensure_future(c_)):
    try:
        raise OSError('again')
    except OSError:
        try:
            L.append(await again_())
        except RuntimeError as e_:
            L.append(('runtime error', str(e_)))
""",
    # a host-called coroutine function called with keyword arguments as an entry point's argument: the keyword
    # binder sets the loop's claim, so it runs as a task with nothing handled
    "host_called_keyword_call_as_a_task": """
async def act_(p=0, *, q=0):
    "use server"
    return (p, q, _n(sys.exception()))
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await asyncio.ensure_future(act_(1, q=2)))
    L.append(await act_(p=3))
""",
    # a host-called coroutine function's call in a keyword argument of an awaited call: the await's claim is set
    # after the keyword value exists, so the argument's call runs on the running frame's chain
    "host_called_keyword_argument": """
async def act_():
    "use server"
    L.append(('act runs', _n(sys.exception())))
async def take_(k=None):
    return 'took'
try:
    raise KeyError('awaiter')
except KeyError:
    L.append(await asyncio.ensure_future(take_(k=act_())))
""",
}


# ---- every coroutine path: coroutine KIND x creation PATH x where it is SENT x what runs before its first read --------
# (`bytecodes.c RETURN_GENERATOR`: a coroutine function's call runs nothing, whatever kind of function it is;
# `genobject.c gen_send_ex2`: the frame first runs, and links `previous_item`, at its FIRST send.) The KINDS are the
# declarations the host may call directly (an engine `async function`: a server action by its body's directive, a
# Next.js export by its name, every coroutine function of a `"use server"` module) and the native one. The PATHS are
# the factory creators above (a plain function, a getter, a decorator's wrapper, a callable object, ...) and the
# calls of the side coroutine's FUNCTION through a value: a parameter, a local, an attribute, a container element.
# SUSPENSIONS: what the side coroutine does before its reads: nothing, an awaited coroutine that completes, a
# `sleep(0)`. Observed as in the factory family: what its first segment sees, when it runs, what the awaited one sees.
HOST_KINDS = {
    # (the side function's declaration header, its name, a module-level directive)
    "native": ("async def {S}():\n", "side_", ""),
    "server_action": ('async def {S}():\n    "use server"\n', "side_", ""),
    "nextjs_export": ("async def {S}():\n", "GET", ""),
    "use_server_module": ("async def {S}():\n", "side_", '"use server"\n'),
}
HOST_SUSPENSIONS = {
    "reads_first": "",
    "quiet_await_first": "    await quiet_()\n",
    "sleep_first": "    await asyncio.sleep(0)\n",
}
HOST_SETUP = """
ORDER_ = []
kept_ = []
async def quiet_():
    return 'quiet'
{DECL}    ORDER_.append('side starts')
{SUSP}    r_ = [_n(sys.exception())]
    try:
        raise
    except RuntimeError:
        r_.append('bare raise: nothing')
    except BaseException as b_:
        r_.append(('bare raise', _n(b_)))
    try:
        raise E('side')
    except E as x_:
        r_.append(('context', _n(x_.__context__)))
    await asyncio.sleep(0)
    r_.append(('resumed', _n(sys.exception())))
    return r_
async def target_(*a):
    return ('target', a, _n(sys.exception()))
def mk_():
    kept_.append({S}())
    return target_()
class Getter_:
    @property
    def fn(self):
        kept_.append({S}())
        return target_
    @property
    def co(self):
        kept_.append({S}())
        return target_()
    def method(self):
        kept_.append({S}())
        return target_()
    @staticmethod
    def static():
        kept_.append({S}())
        return target_()
    @classmethod
    def klass(cls):
        kept_.append({S}())
        return target_()
getter_ = Getter_()
def deco_(f):
    def w_(*a):
        kept_.append({S}())
        return f(*a)
    return w_
@deco_
async def decorated_():
    return ('decorated', _n(sys.exception()))
class Callable_:
    def __call__(self):
        kept_.append({S}())
        return target_()
callable_ = Callable_()
lam_ = lambda: (kept_.append({S}()), target_())[1]
def closure_():
    def inner_():
        kept_.append({S}())
        return target_()
    return inner_
def arg_():
    kept_.append({S}())
    return 'arg'
def through_parameter_(f):
    kept_.append(f())
    return target_()
def through_local_():
    g_ = {S}
    kept_.append(g_())
    return target_()
class Holder_:
    pass
holder_ = Holder_()
holder_.f = {S}
def through_attribute_():
    kept_.append(holder_.f())
    return target_()
fs_ = [{S}]
def through_container_():
    kept_.append(fs_[0]())
    return target_()
"""
_HOST_VALUE_START = HOST_SETUP.index("async def target_(*a):")
HOST_VALUE_SETUP = (HOST_SETUP[:_HOST_VALUE_START] + """async def target_(*a):
    return ('target', a, _n(sys.exception()))
def through_parameter_(f):
    kept_.append(f())
    return target_()
def through_local_():
    g_ = {S}
    kept_.append(g_())
    return target_()
fs_ = [{S}]
def through_container_():
    kept_.append(fs_[0]())
    return target_()
""")
HOST_CREATORS = dict(FACTORY_CREATORS, **{
    "through_parameter": "through_parameter_({S})",
    "through_local": "through_local_()",
    "through_attribute": "through_attribute_()",
    "through_container": "through_container_()",
})


def host_kind_groups():
    """group -> (setup, rows): one program per (kind, suspension)."""
    out = {}
    for kname, (decl, sname, directive) in HOST_KINDS.items():
        for uname, susp in HOST_SUSPENSIONS.items():
            setup = HOST_SETUP.replace("{DECL}", decl).replace("{SUSP}", susp).replace("{S}", sname)
            rows = []
            for cname, expr in HOST_CREATORS.items():
                expr = expr.replace("{S}", sname)
                for wname, (inside, after) in FACTORY_SENDS.items():
                    name = f"f_{cname}_{wname}"
                    body = ("ORDER_.clear()\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                            f"    L.append(('awaited', await {expr}))\n    ORDER_.append('awaited call done')\n"
                            + inside + "ORDER_.append('handler left')\n" + after
                            + "L.append(('order', list(ORDER_)))\n")
                    rows.append((f"exc_state.host_kind.{kname}.{uname}.{cname}.{wname}", name, fn(name, body, True)))
            out[f"hostk_{kname}_{uname}"] = (directive, setup, rows)
            # (the value paths again in a module with no `__call__`: there the emitter's own routing of a callee
            # whose value is unknown decides, not the dynamic call authority a callable class brings)
            vsetup = HOST_VALUE_SETUP.replace("{DECL}", decl).replace("{SUSP}", susp).replace("{S}", sname)
            vrows = []
            for cname in ("through_parameter", "through_local", "through_container"):
                expr = HOST_CREATORS[cname].replace("{S}", sname)
                for wname, (inside, after) in FACTORY_SENDS.items():
                    name = f"f_{cname}_{wname}"
                    body = ("ORDER_.clear()\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                            f"    L.append(('awaited', await {expr}))\n    ORDER_.append('awaited call done')\n"
                            + inside + "ORDER_.append('handler left')\n" + after
                            + "L.append(('order', list(ORDER_)))\n")
                    vrows.append((f"exc_state.host_kind.{kname}.{uname}.no_callable_class.{cname}.{wname}", name,
                                  fn(name, body, True)))
            out[f"hostv_{kname}_{uname}"] = (directive, vsetup, vrows)
    return out


# The BINDING FORMS of a callee name (`symtable.c symtable_visit_stmt`'s binders; `codegen.c codegen_function` stores a
# decorated `def`'s LAST decorator's result): a name whose value the module does not prove is called through the
# callable-value authority, so a host-called function it holds starts at its first send. Each form calls the side
# coroutine's function through a name in an `except` handler (the coroutine is created there, not awaited there) and
# sends it as in the factory family; the suspensions add an `async for` over an async generator. Every form is one
# program per (coroutine kind, suspension point).
BINDING_SUSPENSIONS = dict(HOST_SUSPENSIONS, agen_first="    async for v_ in agen_():\n        ORDER_.append(('agen', v_))\n")
BINDING_SETUP_EXTRA = """async def agen_():
    yield 1
def deco_side_(f):
    return {S}
def deco_ident_(f):
    return f
def deco_wrap_(f):
    def w_(*a):
        return {S}(*a)
    return w_
def make_deco_():
    return deco_side_
class Deco_:
    pass
deco_holder_ = Deco_()
deco_holder_.side = deco_side_
@deco_side_
def alias_deco_():
    pass
@deco_ident_
@deco_side_
def alias_stack_():
    pass
@make_deco_()
def alias_decocall_():
    pass
@deco_holder_.side
def alias_decoattr_():
    pass
@deco_wrap_
def alias_wrap_():
    pass
@deco_side_
async def alias_adeco_():
    return 'never'
def alias_asg_():
    pass
alias_asg_ = {S}
alias_one_ = {S}
def alias_glob_():
    pass
def rebind_glob_():
    global alias_glob_
    alias_glob_ = {S}
rebind_glob_()
def alias_del_():
    pass
del alias_del_
alias_del_ = {S}
if len(kept_) == 0:
    alias_cond_ = {S}
else:
    def alias_cond_():
        pass
(alias_wal_ := {S})
def alias_imp_():
    pass
from asyncio import sleep as alias_imp_
def alias_plain_():
    return {S}()
"""
# form -> (the statements before the handler, the creating call); `{S}` is the side function
BINDING_FORMS = {
    "decorator_returns_side": ("", "alias_deco_()"),
    "decorator_stack": ("", "alias_stack_()"),
    "decorator_call": ("", "alias_decocall_()"),
    "decorator_attribute": ("", "alias_decoattr_()"),
    "decorator_wrapper": ("", "alias_wrap_()"),
    "decorated_coroutine_def": ("", "alias_adeco_()"),
    "def_then_assignment": ("", "alias_asg_()"),
    "assignment_only": ("", "alias_one_()"),
    "global_rebinding": ("", "alias_glob_()"),
    "del_then_assignment": ("", "alias_del_()"),
    "conditional_binding": ("", "alias_cond_()"),
    "walrus": ("", "alias_wal_()"),
    "for_target": ("for local_ in [{S}]:\n    pass\n", "local_()"),
    "import_rebinding": ("", "alias_imp_(0)"),
    "plain_def_calling_side": ("", "alias_plain_()"),
    "nonlocal_rebinding": ("def local_():\n    pass\ndef set_():\n    nonlocal local_\n    local_ = {S}\nset_()\n",
                           "local_()"),
    "local_decorated_def": ("@deco_side_\ndef local_():\n    pass\n", "local_()"),
}


def binding_groups():
    """group -> (directive, setup, rows): one program per (kind, suspension), every binding form in it."""
    out = {}
    for kname, (decl, sname, directive) in HOST_KINDS.items():
        for uname, susp in BINDING_SUSPENSIONS.items():
            setup = (HOST_SETUP[:_HOST_VALUE_START] + BINDING_SETUP_EXTRA).replace("{DECL}", decl).replace(
                "{SUSP}", susp).replace("{S}", sname)
            rows = []
            for fname, (prologue, call) in BINDING_FORMS.items():
                prologue, call = prologue.replace("{S}", sname), call.replace("{S}", sname)
                for wname, (inside, after) in FACTORY_SENDS.items():
                    name = f"f_{fname}_{wname}"
                    body = (prologue + "ORDER_.clear()\ntry:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                            f"    kept_.append({call})\n    ORDER_.append('created')\n"
                            + inside + "ORDER_.append('handler left')\n" + after
                            + "L.append(('order', list(ORDER_)))\n")
                    rows.append((f"exc_state.binding.{kname}.{uname}.{fname}.{wname}", name, fn(name, body, True)))
            out[f"bind_{kname}_{uname}"] = (directive, setup, rows)
    return out


# The call authorities on values that are not host-called (a class, a builtin type, an instance whose own attribute is
# named `__call__`, a non-callable), in a module that defines a host-called function (its value calls are routed): with
# a callable class (the dynamic call authority `__pyCall` decides) and without one (`__pyExcHost` returns the value as it
# is). Each row observes the call's value, or the type of the TypeError CPython raises.
CALL_VALUE_SETUP = """async def act_():
    "use server"
    return ('act', _n(sys.exception()))
class K_:
    def __init__(self, v=0):
        self.v = v
def through_(f, *a):
    return f(*a)
class H_:
    pass
h_ = H_()
h_.c = K_
own_ = H_()
own_.__call__ = lambda: 'own'
"""
CALL_VALUE_CALLABLE = """class C_:
    def __call__(self, *a):
        return ('called', a)
"""
CALL_VALUE_ROWS = {
    "class_through_value": "k_ = through_(K_, 3)\nL.append((type(k_).__name__, k_.v))\n",
    "builtin_type_through_value": "L.append(through_(int, '7'))\n",
    "class_held_as_attribute": "L.append(h_.c(5).v)\n",
    "own_call_attribute_is_not_callable": ("try:\n    through_(own_)\nexcept TypeError as e:\n"
                                           "    L.append(type(e).__name__)\n"),
    "non_callable_through_value": "try:\n    through_(7)\nexcept TypeError as e:\n    L.append(type(e).__name__)\n",
    "host_called_through_value": ("try:\n    raise KeyError('aw')\nexcept KeyError:\n"
                                  "    L.append(await through_(act_))\n"),
}


def call_value_groups():
    """group -> (directive, setup, rows): the call authorities on values, with and without a callable class."""
    out = {}
    for mname, extra in (("callable_class", CALL_VALUE_CALLABLE), ("no_callable_class", "")):
        rows = []
        for rname, body in CALL_VALUE_ROWS.items():
            name = f"f_{rname}"
            rows.append((f"exc_state.call_value.{mname}.{rname}", name, fn(name, body, True)))
        out[f"callv_{mname}"] = ("", CALL_VALUE_SETUP + extra, rows)
    return out


GROUP_SETUP = {"factory": FACTORY_SETUP, "shadow": SHADOW_SETUP, "interleave": INTERLEAVE_SETUP}


def shadow_rows():
    rows = []
    for sname, (_, use, params, prologue) in SHADOWS.items():
        for coro in ("leaf_", "act_"):
            name = f"f_{sname}_{coro.rstrip('_')}"
            u = use.replace("{C}", coro + "()")
            body = (prologue + "try:\n    raise KeyError('awaiter')\nexcept KeyError:\n"
                    f"    L.append(('in a handler', {u}))\nL.append(('plain', {u}))\n")
            src = fn(name, body, True)
            if params:
                src = src.replace(f"async def {name}():", f"async def {name}({params}):", 1)
            rows.append((f"exc_state.shadow.{sname}.{coro.rstrip('_')}", name, src))
    return rows


def fn(name, body, is_async=False):
    return (f"{'async ' if is_async else ''}def {name}():\n    L = []\n" + ind(body)
            + "    L.append(('end', _probe()))\n    return L\n")


# A program of coroutine case functions: one module-level `asyncio.run` drives them all, each result (or the graph
# of what escaped) under its function's name.
def driver(names):
    return ("RES = {}\ntry:\n    raise KeyError('module level')\nexcept KeyError:\n    pass\nasync def all_():\n"
            + "".join(f"    try:\n        RES['{n}'] = await {n}()\n    except BaseException as e:\n"
                      f"        RES['{n}'] = ('escaped the case', _g(e))\n" for n in names)
            + "asyncio.run(all_())\n")


def block_in_site(site, block, lexical):
    block = textwrap.dedent(block).strip("\n") + "\n"
    if lexical:
        return SITES[site](block)
    return "def inner():\n" + ind(block) + SITES[site]("inner()\n")


def raise_block(stmts):
    # the raise, observed where it is caught (its graph, the state there) and after
    return ("try:\n" + ind(stmts) + "    L.append(('no raise', 0))\nexcept BaseException as x_:\n"
            "    L.append(('raised', _g(x_), type(x_).__name__, str(x_), repr(x_), _probe()))\n"
            "L.append(('after', _probe()))\n")


def programs():
    """group -> (is_async, [(case id, function name, function source)])"""
    out = {}
    for site in SITES:
        co = site == "coro"
        rows = out.setdefault(f"bracket_{site}", (co, []))[1]
        for cname, block in CONSTRUCTS.items():
            rows.append((f"exc_state.bracket.{site}.{cname}.callee", f"f_{cname}", fn(f"f_{cname}", block_in_site(site, block, False), co)))
            if site in LEXICAL and "return" not in block and "def " not in block.replace("def sel_", "").replace("def __", ""):
                rows.append((f"exc_state.bracket.{site}.{cname}.lexical", f"x_{cname}", fn(f"x_{cname}", block_in_site(site, block, True), co)))
        rows = out.setdefault(f"raise_{site}", (co, []))[1]
        for rname, stmts in RAISES.items():
            block = raise_block(stmts)
            rows.append((f"exc_state.raise.{site}.{rname}.callee", f"f_{rname}", fn(f"f_{rname}", block_in_site(site, block, False), co)))
            if site in LEXICAL and "def " not in stmts and "class " not in stmts:
                rows.append((f"exc_state.raise.{site}.{rname}.lexical", f"x_{rname}", fn(f"x_{rname}", block_in_site(site, block, True), co)))
    rows = out.setdefault("async_with", (True, []))[1]
    for cname, block in ASYNC_CONSTRUCTS.items():
        for site in ("bottom", "handler", "nested", "finally", "coro"):
            rows.append((f"exc_state.bracket.{site}.{cname}", f"f_{site}_{cname}", fn(f"f_{site}_{cname}", block_in_site(site, block, True), True)))
    by_creation = {}
    for cid, name, src in coroutine_rows():
        by_creation.setdefault(cid.split(".")[2], []).append((cid, name, src))
    for cname, rows_ in by_creation.items():
        out[f"coro_{cname}"] = (True, rows_)
    out["call_shapes"] = (True, call_shape_rows())
    out["factory"] = (True, factory_rows())
    out["shadow"] = (True, shadow_rows())
    out["interleave"] = (True, interleave_rows())
    for name, block in INTEROP.items():
        out[f"interop_{name}"] = (True, [(f"exc_state.interop.{name}", "f_", fn("f_", block, True))])
    rows = out.setdefault("field_log", (True, []))[1]
    for name, block in FIELD_LOG.items():
        fname = "f_" + name.replace(".", "_")
        rows.append((f"exc_state.field_log.{name}", fname, fn(fname, block, True)))
    for name, block in MISCLAIM.items():
        # (a refusal that no frame receives ends the program: each row is a program of its own)
        out[f"claim_{name}"] = (True, [(f"exc_state.claim.{name}", "f_", fn("f_", block, True))])
    rows = out.setdefault("generators", (False, []))[1]
    for gname, block in GEN_ROWS.items():
        for site in ("bottom", "handler"):
            rows.append((f"exc_state.gen.{site}.{gname}", f"f_{site}_{gname}", fn(f"f_{site}_{gname}", block_in_site(site, block, False))))
    for dname, defs in DEEP.items():
        for site in ("bottom", "handler"):
            out[f"deep_{dname}_{site}"] = (False, [(f"exc_state.deep.{site}.{dname}", "f_",
                                                   defs + fn("f_", block_in_site(site, DEEP_BODY, False)))])
    return out


# ---- module level: code outside every activation, after one suspended inside its own handler -----------------
# (a suspension point makes the context that was current when the activation was resumed current again:
# genobject.c gen_send_ex2 / YIELD_VALUE; nothing else repairs it for code that no activation resumes)
MODULE = {
    "task_suspended_in_its_handler": '''
async def holder_():
    await asyncio.sleep(0)
    try:
        raise ValueError('held')
    except ValueError:
        await asyncio.sleep(0.05)
async def main_():
    t_ = asyncio.ensure_future(holder_())
    await asyncio.sleep(0)
    return 1
asyncio.run(main_())
R = [_probe()]
''',
    "async_generator_suspended_in_its_handler": '''
async def ag_():
    await asyncio.sleep(0)
    try:
        raise ValueError('held')
    except ValueError:
        yield 1
        yield 2
async def holder_():
    async for v_ in ag_():
        await asyncio.sleep(0.05)
async def main_():
    t_ = asyncio.ensure_future(holder_())
    await asyncio.sleep(0)
    return 1
R = [asyncio.run(main_()), _probe()]
''',
    "task_completed_in_its_handler": '''
async def holder_():
    await asyncio.sleep(0)
    try:
        raise ValueError('held')
    except ValueError:
        await asyncio.sleep(0)
        return sys.exception() is not None
async def main_():
    return await asyncio.ensure_future(holder_())
R = [asyncio.run(main_()), _probe()]
''',
}


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    yield diffkit.case("exc_state.exc_info_class_identity", "f_()", setup=HEAD + IDENTITY, lanes=LANES,
                       group="identity", label="sys.exc_info()[0] is type(sys.exception())",
                       pins=pins.get("exc_state.exc_info_class_identity"))
    yield diffkit.case("exc_state.constructed_not_raised", "f_()", setup=NATIVE_CTOR, lanes=LANES, group="native_ctor",
                       label="an exception class that is only called", pins=pins.get("exc_state.constructed_not_raised"))
    for name, src in REFUSED.items():
        cid = f"exc_state.refused.{name}"
        yield diffkit.case(cid, "f_()", setup=HEAD + src, lanes=LANES, group=f"refused_{name}", label=cid,
                           pins=pins.get(cid))
    for name in ("f_caller_handles", "f_nothing_handled", "f_handled_inside"):
        cid = f"exc_state.kernel.{name[2:]}"
        yield diffkit.case(cid, f"{name}()", setup=HEAD + KERNEL_ROWS, lanes=("compile", "run", "wasm"),
                           wasm=("k", "q"), group="kernel_rows", label=cid, pins=pins.get(cid))
    for name, src in MODULE.items():
        cid = f"exc_state.module.{name}"
        yield diffkit.case(cid, "R", setup=HEAD + NAME + "import asyncio\n" + src, lanes=LANES, group=f"module_{name}",
                           label=cid, pins=pins.get(cid))
    for group, (directive, gsetup, rows) in {**host_kind_groups(), **call_value_groups(), **binding_groups()}.items():
        # (a module-level directive is the module's first statement)
        setup = (directive + HEAD + NAME + "import asyncio\n" + gsetup + "".join(src for _, _, src in rows)
                 + driver([name for _, name, _ in rows]))
        for cid, name, _ in rows:
            yield diffkit.case(cid, f"RES['{name}']", setup=setup, lanes=LANES, group=group, label=cid,
                               pins=pins.get(cid))
    for group, (is_async, rows) in programs().items():
        setup = (HEAD + NAME + ("import asyncio\n" if is_async else "") + GROUP_SETUP.get(group, "")
                 + "".join(src for _, _, src in rows))
        if is_async:
            setup += driver([name for _, name, _ in rows])
        for cid, name, _ in rows:
            yield diffkit.case(cid, f"RES['{name}']" if is_async else f"{name}()", setup=setup, lanes=LANES,
                               group=group, label=cid, pins=pins.get(cid))
