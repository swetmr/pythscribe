"""Strict mode and run records: every call says whether the compiled code or CPython answered it.

    pip install pythscribe
    python examples/checks/strict_demo.py

Six calls: one compiled, one answered by CPython, one refused, and three with an argument that is not exactly the
declared type, on both kinds of function (`wasm(f)` and `@wasm`). The records are compared with the expected ones below
and printed. The exit code is 0 only if every value and every record is as expected.
"""
import importlib.util
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

RULES = '''
from decimal import Decimal

from pythscribe import wasm


def shipping(grams: int) -> int:
    """Cents to ship a parcel: 900 up to 20 kg, then 45 more for each kilogram started."""
    if grams <= 20000:
        return 900
    return 900 + (grams - 20000 + 999) // 1000 * 45


def tax(cents: int) -> int:
    """Uses Decimal, which the compiler does not support."""
    return int(Decimal(cents) * Decimal("0.0725"))


@wasm(mode="server")
def twice_strict(x: float) -> float:
    return x * 2.0


@wasm
def twice(x: float) -> float:
    return x * 2.0
'''


class Grams(int):
    """A program's own integer type: an `int`, but not exactly `int`."""


# function, entry, how the call ended, key, calls
EXPECTED = {
    ("shipping", "udf.scalar", "value", None): 1,
    ("tax", "udf.scalar", "fallback", "kernel-not-compilable"): 1,
    ("tax", "udf.scalar", "refused", "kernel-not-compilable"): 1,
    ("shipping", "udf.scalar", "refused", "argument-not-exact"): 1,
    ("twice_strict", "decorator", "refused", "argument-not-exact"): 1,
    ("twice", "decorator", "fallback", "argument-not-exact"): 1,
}


def load_rules(folder: Path):
    """The rules as a module of its own, with the strict function compiled ahead of time (strict asks for that)."""
    path = folder / "strict_demo_rules.py"
    path.write_text(RULES, encoding="utf-8")
    subprocess.run([sys.executable, "-m", "pythscribe.build", str(path)], check=True, stdout=subprocess.DEVNULL)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return module


def outcome(call):
    """The value, or the key of the refusal."""
    try:
        return call()
    except TypeError as e:  # a refusal is a TypeError with a `reason`
        return f"refused: {e.reason}"


def main() -> int:
    from pythscribe import wasm
    from pythscribe.data import run_records

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        rules = load_rules(Path(folder))
        run_records(reset=True)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # the default mode warns once that `tax` ran on CPython
            calls = [
                ("shipping(20001), strict", 945, lambda: wasm(rules.shipping, fallback="raise")(20001)),
                ("tax(1000)", 72, lambda: wasm(rules.tax)(1000)),
                ("tax(1000), strict", "refused: kernel-not-compilable", lambda: wasm(rules.tax, fallback="raise")(1000)),
                ("shipping(Grams(20001)), strict", "refused: argument-not-exact",
                 lambda: wasm(rules.shipping, fallback="raise")(Grams(20001))),
                ("twice_strict(2)", "refused: argument-not-exact", lambda: rules.twice_strict(2)),
                ("twice(2)", 4.0, lambda: rules.twice(2)),
            ]
            wrong = 0
            for text, want, call in calls:
                got = outcome(call)
                wrong += got != want
                print(f"{'ok   ' if got == want else 'WRONG'} {text:34} {got}")
        records = run_records()

    print()
    got = {(r["function"].rpartition(".")[2], r["entry"], r["ended"], r["key"]): r["calls"] for r in records}
    for row in list(EXPECTED) + [r for r in got if r not in EXPECTED]:
        ok = got.get(row) == EXPECTED.get(row)
        wrong += not ok
        name, entry, ended, key = row
        note = "" if ok else f"   expected {EXPECTED.get(row, 0)} calls, recorded {got.get(row, 0)}"
        print(f"{'ok   ' if ok else 'WRONG'} {name:12} {entry:11} {ended:9} {key or '-':28} {got.get(row, 0)}{note}")
    extra = sum(r["discarded_attempts"] + r["diagnostic_runs"] for r in records)
    wrong += extra != 0
    print(f"\n{'all as expected' if not wrong else f'{wrong} not as expected'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
