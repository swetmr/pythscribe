"""The exception observer's collision generator: every builtin exception type x argument shapes x structured-field
settings x notes x chaining, judged for injectivity against a key the observer shares no code with.

- types: every class in `builtins` that subclasses BaseException (introspected, identity-checked), plus an
  `OSError` errno that maps to a subclass (`OSError_new` -> errnomap);
- argument shapes: 0 / 1 / 2 args; float args `0.0` / `-0.0` / NaN of either sign; the OSError forms
  `(errno, strerror[, filename[, winerror, filename2]])` with filenames that differ; the Unicode-error 5-tuples
  with a differing reason / object; the SyntaxError `(msg, (filename, lineno, offset, text, end_lineno,
  end_offset))` form with each detail differing; a 1-tuple arg vs a str arg;
- field settings: every WRITABLE member / getset of the type's builtin classes (introspected; the same tables the
  observer reads) set after construction to one of two values;
- notes: none / one of two notes; chaining: none / a cause of one of two messages / a suppressed context.

`key(e)` is the independent reference: `pickle` protocol 5 of the exception (its `__reduce__` carries the type,
args, `__dict__`, and OSError / ImportError / AttributeError / SyntaxError state; floats as 8 exact bytes) plus
`traceback.format_exception(e)` (the displayed message, the notes, the chain, a SyntaxError's text line). Two
exceptions with different keys must observe to different bytes (injectivity); the same construction twice must
observe identically (determinism). A construction the type rejects is counted, never judged.
"""
from __future__ import annotations

import builtins
import pickle
import traceback

import d1_canon as C
import d1_canon as R  # the introspection helpers (`_builtin_cls`, `_DESCRIPTORS`, `_BASE_FIELDS`) live with the writer
import d1_schema as S

NAN = float("nan")
ARGS = [(), ("a",), ("b",), ("a", "b"), (("a",),), ("a", "a"), ("a", 0.0), ("a", -0.0), ("a", NAN), ("a", -NAN),
        (2, "missing"), (2, "missing", "a"), (2, "missing", "b"), (2, "missing", "a", None, "x"),
        (2, "missing", "a", None, "y"), (13, "denied", "a"), (99999, "other", "a"),
        ("utf-8", b"\xff", 0, 1, "r1"), ("utf-8", b"\xff", 0, 1, "r2"), ("utf-8", b"\xfe", 0, 1, "r1"),
        ("utf-8", "\udcff", 0, 1, "r1"), ("utf-8", "\udcfe", 0, 1, "r1"),
        ("m", ("f", 1, 2, "t", 1, 3)), ("m", ("g", 1, 2, "t", 1, 3)), ("m", ("f", 2, 2, "t", 2, 3)),
        ("m", ("f", 1, 3, "t", 1, 4)), ("m", ("f", 1, 2, "u", 1, 3))]
FIELD_VALUES = ("x", "y")


def exception_types() -> list[type]:
    out = [c for n, c in sorted(vars(builtins).items())
           if type(c) is type and issubclass(c, BaseException) and R._builtin_cls(c)]
    return out


def writable_fields(t: type) -> list[str]:
    names = []
    for c in t.__mro__:
        if c is BaseException or c is object or not R._builtin_cls(c):
            continue
        for k, d in vars(c).items():
            if type(d) in R._DESCRIPTORS and k not in R._BASE_FIELDS and k not in names and hasattr(d, "__set__"):
                names.append(k)
    return names


def _make(t, args, field=None, note=None, chain=None):
    if t in (BaseExceptionGroup, ExceptionGroup):
        e = t(args[0] if args and type(args[0]) is str else "g", [ValueError(*args[1:2])])
    else:
        e = t(*args)
    if field is not None:
        setattr(e, field[0], field[1])
    if note is not None:
        e.add_note(note)
    if chain is not None:
        kind, msg = chain
        if kind == "cause":
            e.__cause__ = ValueError(msg)
        else:
            e.__context__ = KeyError(msg)
            e.__suppress_context__ = True
    return e


def recipes() -> list[tuple]:
    out = []
    for t in exception_types():
        for a in ARGS:
            out.append((t, a, None, None, None))
        for f in writable_fields(t):
            for v in FIELD_VALUES:
                out.append((t, ("a",), (f, v), None, None))
                if issubclass(t, OSError):
                    out.append((t, (2, "missing", "a"), (f, v), None, None))
                if issubclass(t, SyntaxError):
                    out.append((t, ("m", ("f", 1, 2, "t", 1, 3)), (f, v), None, None))
        for note in ("n1", "n2"):
            out.append((t, ("a",), None, note, None))
        for chain in (("cause", "c1"), ("cause", "c2"), ("context", "k1"), ("context", "k2")):
            out.append((t, ("a",), None, None, chain))
    return out


def field_reads(e) -> dict:
    """The structured fields read by plain attribute access (`getattr`, independent of the observer's descriptor
    walk), as the observer should record them: an unset field (the getter raises) as an `exc.unset` node."""
    out = {}
    for k in writable_fields(type(e)) + [k for c in type(e).__mro__ if R._builtin_cls(c) and c is not BaseException
                                         for k, d in vars(c).items() if type(d) in R._DESCRIPTORS
                                         and k not in R._BASE_FIELDS and not hasattr(d, "__set__")]:
        try:
            v = getattr(e, k)
        except Exception as x:
            out[k] = {"k": "exc.unset", "type": S.text(type(x).__module__ + "." + type(x).__qualname__)}
            continue
        if k == "winerror" and v is None:
            continue
        if isinstance(v, BaseException) or (type(v) is tuple and v and all(isinstance(y, BaseException) for y in v)):
            continue  # an exception-valued field is observed recursively (judged by the collision check)
        out[k] = C.observe(v)
    return out


def key(e) -> tuple:
    try:
        p = pickle.dumps(e, protocol=5)
    except Exception as x:  # an unpicklable exception keeps its display as the key
        p = b"unpicklable:" + type(x).__name__.encode()
    return (type(e).__module__, type(e).__qualname__, p, "".join(traceback.format_exception(e)))


def run() -> dict:
    """{constructed, rejected, distinct_keys, collisions, nondeterministic, field_mismatch, message_mismatch,
    unobservable, unobservable_types, failures}. `field_mismatch`: a structured field observed otherwise than plain
    attribute access reads it. `message_mismatch`: the observed message is not `str(e)` (CPython's own
    protocol dispatch; every generated type is a builtin, so its message is observable)."""
    by_obs: dict[str, tuple] = {}
    keys = set()
    out = {"constructed": 0, "rejected": 0, "distinct_keys": 0, "collisions": 0, "nondeterministic": 0,
           "message_mismatch": 0, "field_mismatch": 0, "nostr": 0, "unobservable": 0, "unobservable_types": set(),
           "failures": []}
    for t, a, f, n, ch in recipes():
        try:
            e1, e2 = _make(t, a, f, n, ch), _make(t, a, f, n, ch)
        except Exception:
            out["rejected"] += 1
            continue
        out["constructed"] += 1
        C.take_unobservable()
        d1 = C.exc_obs(e1)
        o1 = C.dump(d1)
        unobs = C.take_unobservable()
        root = d1["nodes"][0]
        got: dict = {}
        for (_, k), v in root["fields"]:  # (sorted by MRO position: attribute access resolves to the first)
            got.setdefault(S.untext(k), v)
        want = field_reads(e1)
        C.take_unobservable()
        if S.value_problems(d1)[0]:
            out["failures"].append(f"invalid record: {t.__name__}{a!r}: {S.value_problems(d1)[0][:2]}")
            out["nondeterministic"] += 1
        if unobs:
            out["unobservable"] += 1
            out["unobservable_types"].add(t.__name__)
        elif any(got.get(k) != v for k, v in want.items()):
            out["field_mismatch"] += 1
            if len(out["failures"]) < 30:
                out["failures"].append(f"field: {t.__name__}{a!r}: {got} vs {want}")
        elif root["str"]["k"] == "exc.nostr":
            out["nostr"] += 1  # an argument or field is an exception: its content is in the graph, the slot not run
        elif S.untext(root["str"]["text"]) != str(e1):
            out["message_mismatch"] += 1
            if len(out["failures"]) < 30:
                out["failures"].append(f"message: {t.__name__}{a!r}: {root['str']['text']!r} vs str() {str(e1)!r}")
        o2 = C.dump(C.exc_obs(e2))
        k = key(e1)
        keys.add(k)
        if o1 != o2:
            out["nondeterministic"] += 1
            out["failures"].append(f"nondeterministic: {t.__name__}{a!r}")
        prev = by_obs.setdefault(o1, k)
        if prev != k:
            out["collisions"] += 1
            if len(out["failures"]) < 30:
                out["failures"].append(f"collision: {t.__name__}{a!r} field={f} note={n} chain={ch} "
                                       f"observes like another input: {o1[:140]}")
    out["distinct_keys"] = len(keys)
    out["unobservable_types"] = sorted(out["unobservable_types"])
    return out
