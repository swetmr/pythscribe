"""K2NS witnesses (engine-synthesised names vs user bindings): kernels whose own bindings SPELL an identifier the
engine used to synthesise in the user namespace -- the K2 field variable `__pyths_f<i>`, the hidden kind parameter
`__pyths_k` / `__pyths_k<i>`, and the engine helpers `__pyths_<helper>_<T>`. Each is a plain module-level def (the
engine reads and BINDS its source, R-A1-9). CPython runs each with its own local; the engine must agree or refuse
loudly. Nothing here imports the engine."""
import math  # noqa: F401  (the kernels' module context)


# ---- K2 row kernels: the projected field variable `__pyths_f0`
def r_assign(row) -> int:
    """codex r2's witness: the body local shadowed the projected field (7 -> 200, CPython 107)."""
    __pyths_f0 = 100
    return row["a"] + __pyths_f0


def r_assign_second(row) -> int:
    """the SECOND field's variable (`__pyths_f1`)."""
    __pyths_f1 = 1000
    return row["a"] + row["b"] + __pyths_f1


def r_augassign(row) -> int:
    __pyths_f0 = 1
    __pyths_f0 += 99
    return row["a"] + __pyths_f0


def r_annassign(row) -> int:
    __pyths_f0: int = 100
    return row["a"] + __pyths_f0


def r_for_target(row) -> int:
    t = 0
    for __pyths_f0 in range(3):
        t += __pyths_f0
    return row["a"] + t * 100


def r_while_rebind(row) -> int:
    __pyths_f0 = 0
    while __pyths_f0 < 100:
        __pyths_f0 += 50
    return row["a"] + __pyths_f0


def r_branch(row) -> int:
    if row["a"] > 0:
        __pyths_f0 = 100
    else:
        __pyths_f0 = 5
    return row["a"] + __pyths_f0


def r_walrus(row) -> int:
    if (__pyths_f0 := 100) > 0:
        return row["a"] + __pyths_f0
    return 0


def r_comprehension(row) -> int:
    return row["a"] + sum([__pyths_f0 for __pyths_f0 in range(3)])


def r_except_target(row) -> int:
    try:
        raise ValueError()
    except ValueError as __pyths_f0:  # noqa: F841
        return row["a"] + 100


def r_with_target(row) -> int:
    with open("k2ns-never") as __pyths_f0:
        return row["a"] + 100


def r_nested_def(row) -> int:
    def __pyths_f0() -> int:
        return 100

    return row["a"] + __pyths_f0()


def r_global(row) -> int:
    global __pyths_f0
    __pyths_f0 = 100
    return row["a"] + __pyths_f0


def r_alias_named(row) -> int:
    """a row-field ALIAS spelled like the field variable (the alias pass removes its statement)."""
    __pyths_f0 = row["a"]
    return __pyths_f0 + 100


def r_kind_slot(row) -> int:
    """the K2 hidden kind of a slot field (`__pyths_k0`): a None row must take the `is None` arm."""
    __pyths_k0 = 0
    if row["x"] is None:
        return -1
    return row["x"] + __pyths_k0


def r_helper_local(row) -> int:
    """a local spelled like the helper the slot desugarer calls (`__pyths_val_int`)."""
    __pyths_val_int = 100
    if row["x"] is None:
        return -1
    return row["x"] + __pyths_val_int


def r_helper_call(row) -> int:
    """an UNBOUND helper-spelled call: CPython raises NameError; the engine must not resolve it to a helper."""
    return __pyths_retplain_int(row["a"], 0)  # noqa: F821


# ---- K1 element kernels: the hidden kind parameter `__pyths_k`
def e_kind(x: int | None) -> int:
    __pyths_k = 0
    if x is None:
        return -1
    return x + __pyths_k


def e_helper_local(x: int | None) -> int:
    __pyths_val_int = 100
    if x is None:
        return -1
    return x + __pyths_val_int


def e_helper_call(x: int) -> int:
    return __pyths_retplain_int(x, 0)  # noqa: F821


def e_none_ret_local(x: int) -> int | None:
    __pyths_none_ret_int = 5
    if x < 0:
        return None
    return x + __pyths_none_ret_int


# ---- non-colliding twins (the controls' baseline: the same shape, an ordinary name)
def r_assign_plain(row) -> int:
    k = 100
    return row["a"] + k


def e_kind_plain(x: int | None) -> int:
    k = 0
    if x is None:
        return -1
    return x + k
