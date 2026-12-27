"""Generate the string-prefix table from CPython (`crates/pyths_lexer/tests/fixtures/string_prefixes.json`).

For every run of 0 to 3 letters over `bBrRuUfFtT` (and a few 4- and 5-letter runs), ask the oracle's tokenizer
whether `x = <run>"a"` compiles, and with which literal kind: `str`, `bytes`, `f` (f-string), `t` (template string),
or `error`. The lexer's prefix scan is tested against this table.

    python3.14 tests/differential/gen_string_prefixes.py [--check]
"""
import itertools
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "..", "crates", "pyths_lexer", "tests", "fixtures", "string_prefixes.json")
LETTERS = "bBrRuUfFtT"


def kind(run):
    try:
        tree = compile(f'x = {run}"a"\n', "<p>", "exec", flags=0x400, dont_inherit=True)  # PyCF_ONLY_AST
    except SyntaxError:
        return "error"
    v = tree.body[0].value
    name = type(v).__name__
    return {"JoinedStr": "f", "TemplateStr": "t"}.get(name) or ("bytes" if isinstance(v.value, bytes) else "str")


def runs():
    out = [""]
    for n in (1, 2, 3):
        out += ["".join(p) for p in itertools.product(LETTERS, repeat=n)]
    out += ["rbfu", "bruf", "Rbtf", "rbft", "RBFTU", "fRtBu"]
    return out


def main():
    table = {r: kind(r) for r in runs()}
    text = json.dumps({"oracle": sys.version.split()[0], "prefixes": table}, indent=0, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        ok = open(OUT, encoding="utf-8").read() == text
        print("string_prefixes.json", "up to date" if ok else "is stale")
        sys.exit(0 if ok else 1)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "w", encoding="utf-8", newline="\n").write(text)
    counts = {}
    for k in table.values():
        counts[k] = counts.get(k, 0) + 1
    print(f"wrote {len(table)} runs: {counts}")


if __name__ == "__main__":
    main()
