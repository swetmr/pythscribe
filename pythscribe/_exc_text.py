"""THE text of an exception raised by code outside pythscribe (an audit hook, a user function, a third-party
converter) when a refusal or fallback diagnostic names it."""


def exc_str(e: BaseException) -> str:
    """`str(e)`; when that conversion itself raises an `Exception` (an argument CPython cannot convert, such as an
    int past `sys.int_max_str_digits`, or a `__str__` that raises), `<exception str() failed>`, as CPython words the
    same case when it prints an exception (`Python/pythonrun.c:print_exception_message`,
    `Lib/traceback.py:_safe_string`), so the diagnostic is built whatever the exception holds. A `BaseException`
    from the conversion propagates."""
    try:
        return str(e)
    except Exception:  # noqa: BLE001 -- the exception's own conversion failed: CPython's placeholder
        return "<exception str() failed>"
