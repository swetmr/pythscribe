"""Kernels of the entry-kind cells (`test_remote_entry_kind.py`, `test_spark_kind.py`): one per callable shape the
engine reads the kind of differently -- no annotation, a return annotation only, an annotated argument, a body that
reads an attribute of its argument (the projection's K2), a lambda, a closure. Importable, so a worker resolves them by
reference."""


def untyped(x):
    return x + 7


def ret_only(x) -> int:
    return x + 7


def arg_annotated(x: int) -> int:
    return x + 7


def field(x) -> int:
    return x.real


LAMBDA = lambda x: x + 7  # noqa: E731 -- the lambda shape itself


def closure(k=7):
    def plus_k(x) -> int:
        return x + k

    return plus_k


SOURCELESS = "def no_text(x) -> int:\n    return x + 7\n"


def sourceless():
    """`no_text` defined with no text a worker can locate (`exec` of a string, no linecache entry)."""
    ns = {"__name__": "__spark_kind_sourceless__"}
    exec(compile(SOURCELESS, "<no source>", "exec"), ns)  # noqa: S102 -- the test's own text
    return ns["no_text"]
