"""The host-call column of the row outcome model, as the checks use it: a copy of `KINDS` and `expected_host` of the
strict-mode model, pinned by its digest (`test_strict_property.py::test_the_copy_is_the_model`)."""
#             compiled code, one row alone        | the Python body
KINDS = {"ok": "value", "null": "skipped", "raise": "raised", "overflow": "refused", "unrep": "refused", "inexact": "refused",
         "badraise": "engine error", "trap": "engine error", "loop": "stopped"}


def expected_host(kinds, strict, compiles=True, one_value=False, bound=True, typed=True):
    """`one_value`: a direct call with one value, not a column. There an inexact argument falls back by default.
    `bound`: the engine supports the binding of that call. `typed`: the column's type is known."""
    live = [k for k in kinds if k != "null"]
    whole = None
    if not compiles or not bound:
        whole = "refused" if strict else "fallback"
    elif "inexact" in live or not typed:
        whole = "refused" if strict or not one_value else "fallback"
    else:
        end = next((k for k in live if k != "ok"), None)
        if end == "overflow" or (end == "unrep" and strict):
            whole = "refused"
        elif end == "unrep":
            whole = "fallback"
    out, ended = [], False
    for k in kinds:
        if k == "null":
            out.append("skipped")
        elif whole == "refused":
            out.append("refused")
        elif ended:
            out.append("not run")
        elif whole == "fallback":
            out.append("fallback")
            ended = k == "raise"
        else:
            out.append(KINDS[k])
            ended = k != "ok"
    return tuple(out)


def end_of(outcomes, typed=True):
    """How the call as a whole ended."""
    if not typed:
        return "refused"
    return next((w for w in ("fallback", "refused", "engine error", "raised") if w in outcomes), "value")
