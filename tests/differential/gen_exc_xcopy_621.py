"""Generated rows for the two-copy runtime harness `exc_xcopy_621.mjs`: an exception class line built ENTIRELY in one
runtime copy, observed through the OTHER copy's matchers (the shape `pyths run` produces when a stdlib module's copy
builds the class), with CPython 3.14.7 as the oracle.

    python3.14 tests/differential/gen_exc_xcopy_621.py     # writes exc_xcopy_621.cases.json
    node tests/differential/exc_xcopy_621.mjs               # runs every case through both copies; exit 1 on a mismatch

CPython: `Python/errors.c:PyErr_GivenExceptionMatches` -> `Objects/typeobject.c:PyType_IsSubtype` over the complete
`tp_mro` (C3, `mro_implementation`); `getattr(o, n, d)` / `hasattr` clear an AttributeError only.

Axes: the copy that built the class line (the observing copy itself, the other copy) x the base order (single;
two builtin bases, the probed class in the first or the second base; a diamond over two builtin-derived classes; a
subclass of a two-base class; a BaseException-only builtin alone, as the second base and as the first) x the metadata (none; `.name` spoofed to the other base's name) x the operation
(`getattr` with a default and `hasattr` through a raising accessor, the except-clause order both ways, `except
Exception`, isinstance / issubclass against every class in the probe list, the MRO names).
"""
import json
import pathlib

# shape -> (class specs [(name, [bases])], the class raised). Bases are builtin names or earlier specs.
SHAPES = {
    "single": ([("M", ["ValueError"])], "M"),
    "va": ([("M", ["ValueError", "AttributeError"])], "M"),
    "av": ([("M", ["AttributeError", "ValueError"])], "M"),
    "vk": ([("M", ["ValueError", "KeyError"])], "M"),
    "diamond": ([("L", ["ValueError"]), ("R", ["AttributeError", "ValueError"]), ("M", ["L", "R"])], "M"),
    "sub": ([("M0", ["ValueError", "AttributeError"]), ("M", ["M0"])], "M"),
    # a BaseException-only builtin on the line (`except Exception` must follow the complete MRO, not one chain)
    "ki": ([("M", ["KeyboardInterrupt"])], "M"),
    "vki": ([("M", ["ValueError", "KeyboardInterrupt"])], "M"),
    "kiv": ([("M", ["KeyboardInterrupt", "ValueError"])], "M"),
}
PROBES = ["ValueError", "AttributeError", "KeyError", "LookupError", "Exception", "BaseException", "TypeError"]
META = ("none", "spoof")


def resolve(ns, b):
    import builtins
    return ns[b] if b in ns else getattr(builtins, b)


def cpython_case(shape, meta):
    specs, raised = SHAPES[shape]
    ns = {}
    for name, bases in specs:
        ns[name] = type(name, tuple(resolve(ns, b) for b in bases), {})
    M = ns[raised]
    e = M("s")
    if meta == "spoof":
        e.name = "ValueError" if issubclass(M, AttributeError) and not issubclass(M, ValueError) else "AttributeError"

    class P:
        @property
        def x(self):
            raise e
    dflt = object()
    out = {}
    try:
        out["getattr_dflt"] = getattr(P(), "x", dflt) is dflt
    except BaseException as x:  # noqa: BLE001
        out["getattr_dflt"] = "raise:" + ("same" if x is e else type(x).__name__)
    try:
        out["hasattr"] = hasattr(P(), "x")
    except BaseException as x:  # noqa: BLE001
        out["hasattr"] = "raise:" + ("same" if x is e else type(x).__name__)
    for first, second in (("AttributeError", "ValueError"), ("ValueError", "AttributeError")):
        try:
            raise e
        except resolve(ns, first):
            got = first
        except resolve(ns, second):
            got = second
        except BaseException:  # noqa: BLE001
            got = "other"
        out[f"except_{first}_first"] = got
    try:
        raise e
    except Exception:
        out["except_exception"] = True
    except BaseException:  # noqa: BLE001
        out["except_exception"] = False
    out["isinstance"] = [isinstance(e, resolve(ns, c)) for c in PROBES]
    out["issubclass"] = [issubclass(M, resolve(ns, c)) for c in PROBES]
    out["mro_names"] = [c.__name__ for c in M.__mro__]
    return {"shape": shape, "specs": specs, "raised": raised, "meta": meta, "spoof": getattr(e, "name", None),
            "probes": PROBES, "expect": out}


def main():
    cases = [cpython_case(s, m) for s in SHAPES for m in META]
    dest = pathlib.Path(__file__).with_name("exc_xcopy_621.cases.json")
    dest.write_text(json.dumps(cases, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(cases)} cases -> {dest}")


if __name__ == "__main__":
    main()
