"""A.7a §4: the state-dict kernel, the canonical REF witness (#377). Its decorator-role form falls back
with the coded WARNING (V-F1); its engine-entry refusal is V-K1's (after the S probes, O2)."""
from pythscribe import wasm


@wasm
def price_from_state(state: dict) -> float:
    return state["base"] * 1.0
