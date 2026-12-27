"""Generated differential rows: "is this exception an instance of class C" is decided by C's place in the exception
class's COMPLETE Python MRO, whichever runtime copy built the class line, never by instance metadata.

    python3.14 tests/differential/gen_exc_mro_621.py

writes `corpus.d/exc_mro_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython: `Python/errors.c:PyErr_GivenExceptionMatches(err, exc)` -> `Objects/typeobject.c:PyType_IsSubtype(
PyExceptionInstance_Class(err), exc)`, which reads `tp_mro` (computed once by `mro_implementation`, C3 over each
base's own `tp_mro`); `except`, `getattr(o, n, d)` / `hasattr` (`PyObject_GetOptionalAttr` clears an AttributeError
only), `isinstance` / `issubclass` (`Objects/abstract.c`) reach the same test. Under `pyths run` the stdlib modules
load a second runtime copy, so a class line can cross copies: a stdlib exception class (`json.JSONDecodeError`, a
ValueError of the other copy) as a base, or an exception the stdlib itself raises.

Axes: the runtime copy that built the class line (same: a compiled `ValueError` subclass; other: `json.JSONDecodeError`;
other, raised by the stdlib itself) x the base order (single; two bases with the probed class in the first or the
second base's line; a diamond; a subclass of a two-base class) x the metadata (none; `.name` spoofed to another
builtin's name) x the operation (`getattr(o, "x", d)` and `hasattr` through a raising property, the `except` clause
order both ways, `except Exception`, `except LookupError`, `isinstance` / `issubclass` against each base line, the
MRO names, and `is` identity of the builtin entries of `__mro__`).

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ for a
reason outside this surface are pinned with `_xfail` from `generators/exc_mro_621.pins.json`.
"""
import json
import pathlib
import sys

# copy -> (prelude, the ValueError-line base F, constructor arguments)
COPIES = {
    "same": ("class F(ValueError):\n    pass\n", "('s',)"),
    "other": ("import json\nF = json.JSONDecodeError\n", "('s', 'doc', 0)"),
}
# shape -> class statements defining M (S is the second line's builtin)
SHAPES = {
    "single": "class M(F):\n    pass\n",
    "first": "class M(F, S):\n    pass\n",
    "second": "class M(S, F):\n    pass\n",
    "diamond": "class L(F):\n    pass\nclass R(S, F):\n    pass\nclass M(L, R):\n    pass\n",
    "sub": "class M0(F, S):\n    pass\nclass M(M0):\n    pass\n",
}
SECOND = {"attr": "AttributeError", "key": "KeyError"}
META = {"none": None, "spoof": "spoof"}
OPS = {
    "getattr_dflt": "_obs(lambda: getattr(P(), 'x', DFLT) is DFLT)",
    "hasattr": "_obs(lambda: hasattr(P(), 'x'))",
    "except_s_first": "_clause_s_first()",
    "except_v_first": "_clause_v_first()",
    "except_exception": "_clause_exc()",
    "except_lookup": "_clause_lookup()",
    "isinstance": "[isinstance(E, c) for c in (ValueError, S, Exception, LookupError, AttributeError, F, M)]",
    "issubclass": "[issubclass(type(E), c) for c in (ValueError, S, Exception, LookupError, AttributeError, F)]",
    "mro_names": "[c.__name__ for c in type(E).__mro__]",
    "mro_identity": "[any(c is k for c in type(E).__mro__) for k in (ValueError, S, Exception, BaseException, object)]",
    "type": "[type(E).__name__, type(E) is M]",
}

PRELUDE = (
    "DFLT = object()\n"
    "def _obs(f):\n"
    "    try:\n"
    "        return ['ok', f()]\n"
    "    except BaseException as e:\n"
    "        return ['raise', type(e).__name__, e is E]\n"
)
TAIL = (
    "class P:\n"
    "    @property\n"
    "    def x(self):\n"
    "        raise E\n"
    "def _clause_s_first():\n"
    "    try:\n        raise E\n"
    "    except S:\n        return 'S'\n"
    "    except ValueError:\n        return 'ValueError'\n"
    "    except BaseException:\n        return 'other'\n"
    "def _clause_v_first():\n"
    "    try:\n        raise E\n"
    "    except ValueError:\n        return 'ValueError'\n"
    "    except S:\n        return 'S'\n"
    "    except BaseException:\n        return 'other'\n"
    "def _clause_exc():\n"
    "    try:\n        raise E\n"
    "    except Exception:\n        return 'Exception'\n"
    "    except BaseException:\n        return 'BaseException'\n"
    "def _clause_lookup():\n"
    "    try:\n        raise E\n"
    "    except LookupError:\n        return 'LookupError'\n"
    "    except BaseException:\n        return 'other'\n"
)


def program(copy, shape, second, meta):
    pre, args = COPIES["same" if copy == "same" else "other"]
    s = SECOND[second]
    out = PRELUDE + pre + f"S = {s}\n"
    if copy == "raised":
        # the stdlib's own exception object (its class line is entirely the other copy's); the shape axis is single
        out += "import json\nM = json.JSONDecodeError\ntry:\n    json.loads('{')\nexcept BaseException as _e:\n    E = _e\n"
    else:
        out += SHAPES[shape] + f"E = M(*{args})\n"
    if meta == "spoof":
        # the writable `name` says the OTHER line's builtin (instance metadata never decides)
        out += f"E.name = '{'ValueError' if s == 'AttributeError' else 'AttributeError'}'\n"
    return out + TAIL


def rows():
    for copy in ("same", "other", "raised"):
        for shape in SHAPES:
            if copy == "raised" and shape != "single":
                continue
            for second in SECOND:
                for meta in META:
                    setup = program(copy, shape, second, meta)
                    for op, expr in OPS.items():
                        yield {"id": f"xm621__{copy}__{shape}__{second}__{meta}__{op}", "_setup": setup, "expr": expr}


def main():
    here = pathlib.Path(__file__).parent
    pins_path = here / "generators" / "exc_mro_621.pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {"reasons": {}, "rows": {}}
    reasons = pins["reasons"]
    out = []
    for row in rows():
        ns = {"__name__": "__main__"}
        exec(row["_setup"], ns)  # a CPython error here is a generator bug
        eval(row["expr"], ns)
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "exc_mro_621.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in out if "_xfail" in r]
    manifest_path = dest.with_name("MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["corpora"][dest.name] = {"rows": len(out), "skips": [], "xfails": xfails}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                             newline="\n")
    print(f"{len(out)} rows, {len(xfails)} xfail -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
