"""SPOTs of `exc_class_identity.py`: a fixed, small subset of its cells, committed to the differential corpus
(`diffkit commit` -> `corpus.d/exc_class_identity_spots.json`) so `run.mjs` holds them on every run.

The cells are the issue's own witnesses and one cell per mechanism: a builtin exception class NAME, in each position,
is the class of what the runtime raises (`max()`, `len(5)`, `1 + 'a'`, `1 / 0`), of what `raise X(...)` /
`raise X` / `X(...)` build, and of what an auto-routed raising function delivers; a context manager's `__exit__`
suppresses on it; a user binding of the name keeps its meaning. Every cell is taken VERBATIM from the full generator
(same setup and expression; the id with `.` for `/`) and must be unpinned there: a SPOT is a cell that equals CPython.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import exc_class_identity as full  # noqa: E402

SPOTS = (
    # the issue's program: `max()` caught as Exception, then `is` / isinstance / issubclass; the `with` suppression
    "TypeError/name/rt_max_noargs/type_is", "TypeError/name/rt_max_noargs/isinstance",
    "TypeError/name/rt_max_noargs/issubclass", "TypeError/name/rt_max_noargs/class_is",
    "TypeError/name/rt_max_noargs/exit_outcome", "TypeError/name/rt_max_noargs/exit_t_is",
    "TypeError/name/raise_inst/type_is",
    # the other positions of the name
    "TypeError/alias/rt_max_noargs/type_is", "TypeError/tuple/rt_chr_noargs/isinstance_tuple",
    "TypeError/default/rt_add_int_str/type_is", "TypeError/arg/rt_len_int/isinstance",
    "TypeError/attr/rt_iter_int/type_key", "TypeError/closure/raise_cls/type_is",
    "TypeError/lambda/construct/type_is", "TypeError/dict/rt_max_noargs/catch_var",
    "TypeError/list/rt_max_noargs/catch_tuple",
    # the exception alone
    "TypeError/rt_max_noargs/type_name", "TypeError/rt_len_int/type_twice", "TypeError/rt_max_noargs/static_type",
    "TypeError/rt_max_noargs/match", "TypeError/rt_max_noargs/args_type",
    # the base-class position and a user binding of the name
    "TypeError/base/issubclass", "TypeError/base/instance", "TypeError/base/name_is_name",
    "TypeError/shadow/local", "TypeError/shadow/class_is", "TypeError/shadow/rt_max_noargs/class_no_catch",
    # other classes: the runtime's arithmetic, and a raise inside a function the compiler may route to a kernel
    "ZeroDivisionError/name/rt_div0/type_is", "ZeroDivisionError/name/raise_inst/type_is",
    "OverflowError/name/rt_float_pow_ovf/isinstance", "ValueError/name/raise_inst/isinstance",
    "KeyError/name/raise_inst/exit_outcome", "IndexError/alias/raise_cls/type_is",
    # construction runs no argument hook (BaseException_new); str() runs the class's slot once, from the current
    # state (BaseException_str / KeyError_str / OSError_str / SyntaxError_str)
    "TypeError/ctor/msg_r/ctor", "ReferenceError/ctor/msg_p/ctor", "SyntaxError/ctor/kw_like/ctor",
    "ValueError/ctor/two_p/str", "KeyError/ctor/one_p/str", "KeyError/ctor/one_p/str_twice",
    "OSError/ctor/three/repr", "ZeroDivisionError/ctor/msg_p/reargs", "ValueError/ctor/msg_p/msg_attr",
    "KEYS/subclass_u", "KEYS/hash_p",
)


def cases():
    by_id = {c.id: c for c in full.cases()}
    missing = [i for i in SPOTS if i not in by_id]
    pinned = [i for i in SPOTS if i in by_id and by_id[i].pins]
    if missing or pinned:
        raise diffkit.DiffkitError(f"SPOT cells missing from the full generator: {missing}; pinned there: {pinned}")
    for i in SPOTS:
        c = by_id[i]
        # run.mjs names a row's work file after its id: the cell's id with `.` for `/`
        yield diffkit.case(c.id.replace("/", "."), c.expr, setup=c.setup, lanes=("compile",), group=c.group,
                           label=c.label)
