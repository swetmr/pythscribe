"""Extract the Fraction case expressions of CPython's own `Lib/test/test_fractions.py` (v3.14.7) for the
`fraction_port` generator: the case space comes from CPython's tests, never from memory.

  python3.14 -c "import sys; sys.path.insert(0, 'tests/differential/generators'); import fraction_cases_extract as m; \
      m.main(['', '<path to test_fractions.py at v3.14.7>'])"

(a library function, not an entry point: it is a test-data tool, not a gate)

writes `fraction_port.cpython_cases.json` next to this file:
  exprs    every self-contained expression of the test file that calls `F(...)` / `F.<classmethod>(...)` or a method of
           such a call, over literals only (a whitelist of AST node kinds and names): constructors, from_float /
           from_number / from_decimal, limit_denominator, round, the conversions, arithmetic and comparison between them
  formats  every (fraction expression, spec) pair of the `test_format_*` tables
  invalid  every spec of `test_invalid_formats`
The input file is pinned by its SHA-256 (a different file fails closed).
"""
import ast
import hashlib
import json
from pathlib import Path

SHA256 = "bb2339ac50efb7c21ae4ae4bbe01cda87891efd1cfa207c1abb492d92181bac9"  # Lib/test/test_fractions.py @ v3.14.7
OUT = Path(__file__).resolve().parent / "fraction_port.cpython_cases.json"

# the names an extracted expression may use: F (= Fraction), and builtins / constructors the generator's setup defines
NAMES = {"F", "Decimal", "float", "int", "complex", "round", "math", "str", "repr", "format", "hash", "abs",
         "divmod", "pow", "bool", "operator", "Fraction", "inf", "nan"}
NODES = (ast.Expression, ast.Call, ast.Constant, ast.UnaryOp, ast.BinOp, ast.Compare, ast.Name, ast.Attribute,
         ast.Load, ast.Tuple, ast.keyword, ast.USub, ast.UAdd, ast.Invert, ast.Not, ast.Add, ast.Sub, ast.Mult,
         ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.BitAnd,
         ast.BitOr, ast.LShift, ast.RShift)


def _closed(node) -> bool:
    for n in ast.walk(node):
        if not isinstance(n, NODES):
            return False
        if isinstance(n, ast.Name) and n.id not in NAMES:
            return False
        if isinstance(n, ast.Attribute) and n.attr.startswith("_") and n.attr not in (
                "__round__", "__floor__", "__ceil__", "__trunc__", "__float__", "__int__", "__complex__", "__format__",
                "__pow__", "__rpow__"):
            return False
    return True


def _uses_f(node) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "F" for n in ast.walk(node))


def extract(src: str) -> dict:
    tree = ast.parse(src)
    exprs, formats, invalid = [], [], []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        name = fn.name
        for n in ast.walk(fn):
            # format tables: (fraction, spec, expected)
            if name.startswith("test_format_") and isinstance(n, ast.Tuple) and len(n.elts) == 3 \
                    and isinstance(n.elts[1], ast.Constant) and isinstance(n.elts[1].value, str) \
                    and _closed(ast.Expression(n.elts[0])) and _uses_f(n.elts[0]):
                formats.append([ast.unparse(n.elts[0]), n.elts[1].value])
            if name == "test_invalid_formats" and isinstance(n, ast.Assign) and isinstance(n.value, ast.List):
                invalid += [e.value for e in n.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            # assertRaises(Exc, F, *args) / assertRaisesMessage(Exc, msg, F, *args): the call F(*args)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr.startswith("assertRaises"):
                args = n.args
                for i, a in enumerate(args):
                    if isinstance(a, ast.Name) and a.id == "F" or (isinstance(a, ast.Attribute)
                                                                   and isinstance(a.value, ast.Name) and a.value.id == "F"):
                        call = ast.Call(func=a, args=args[i + 1:], keywords=n.keywords)
                        if _closed(ast.Expression(call)):
                            exprs.append(ast.unparse(call))
                        break
            # every closed expression statement / argument that calls F
            if isinstance(n, (ast.Call, ast.BinOp, ast.Compare, ast.UnaryOp)) and _uses_f(n) and _closed(ast.Expression(n)):
                exprs.append(ast.unparse(n))
    seen, uniq = set(), []
    for e in exprs:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    fseen, funiq = set(), []
    for f in formats:
        k = tuple(f)
        if k not in fseen:
            fseen.add(k)
            funiq.append(f)
    return {"source": "CPython v3.14.7 Lib/test/test_fractions.py", "sha256": SHA256, "exprs": uniq,
            "formats": funiq, "invalid": list(dict.fromkeys(invalid))}


def main(argv):
    data = Path(argv[1]).read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != SHA256:
        raise SystemExit(f"fraction_cases_extract: {argv[1]} is not the pinned test_fractions.py (sha256 {got})")
    out = extract(data.decode("utf-8"))
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"[fraction_cases_extract] exprs={len(out['exprs'])} formats={len(out['formats'])} invalid={len(out['invalid'])}")
