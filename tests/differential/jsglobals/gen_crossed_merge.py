"""#730 x #733: a class pattern whose class is a module-level class named like each JavaScript global the inline
runtime reads (`inline_runtime_globals.txt`), with positional sub-patterns through `__match_args__`, keyword
sub-patterns and both, as a plain class and as a dataclass. One program per (spelling, class kind); each prints
labelled rows `label value` (run them with plans/names730/merge_grid.py through run, bundle and compile).
usage: python3.14 tests/differential/jsglobals/gen_crossed_merge.py OUTDIR
"""
import keyword
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
LIST = HERE.parents[2] / "crates" / "pyths_codegen_js" / "src" / "inline_runtime_globals.txt"
NAMES = [n for line in LIST.read_text("utf-8").splitlines() if not line.startswith("#") for n in line.split()
         if n.isidentifier() and not keyword.iskeyword(n)]
OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

PRE = '''def rec(label, fn):
    try:
        r = fn()
    except BaseException as e:
        r = "EXC " + type(e).__name__ + ": " + str(e)
    print(label, ascii(r))
class Other:
    __match_args__ = ("x", "y")
    def __init__(self, x=1, y=2):
        self.x = x
        self.y = y
'''
KINDS = {
    "plain": 'class @N@:\n    __match_args__ = ("y", "x")\n    def __init__(self, x=1, y=2):\n        self.x = x\n'
             '        self.y = y\n',
    "dataclass": "from dataclasses import dataclass\n@dataclass\nclass @N@:\n    x: int = 1\n    y: int = 2\n",
}
CASES = {
    "pos2": "case @N@(a, b):\n            return (a, b)",
    "pos1": "case @N@(a):\n            return a",
    "pos_lit": "case @N@(2, b):\n            return ('lit', b)",
    "kw": "case @N@(x=a, y=b):\n            return (a, b)",
    "kw_lit": "case @N@(x=1, y=b):\n            return ('kwlit', b)",
    "both": "case @N@(a, x=b):\n            return (a, b)",
    "nested_seq": "case [@N@(a, _), *rest]:\n            return (a, len(rest))",
    "nested_cls": "case Other(x=@N@(a, b)):\n            return ('inner', a, b)",
    "or": "case @N@(9, _) | @N@(_, 1):\n            return 'or'",
    "as": "case @N@(a) as w:\n            return (type(w).__name__, a)",
    "too_many": "case @N@(a, b, c):\n            return (a, b, c)",
    "empty": "case @N@():\n            return 'any'",
}
SUBJ = {"inst": "@N@(1, 2)", "other": "Other(1, 2)", "list": "[@N@(5, 6), 0]", "wrapped": "Other(@N@(3, 4), 0)", "int": "7"}

for n in NAMES:
    for k, src in KINDS.items():
        body = [PRE, src.replace("@N@", n)]
        for c, case in CASES.items():
            body.append(f"def m_{c}(s):\n    match s:\n        {case.replace('@N@', n)}\n        case _:\n"
                        f"            return 'no'\n")
        body.append(f"rec('cls.name', lambda: ({n}.__name__, {n}.__match_args__))\n")
        for s, sv in SUBJ.items():
            for c in CASES:
                body.append(f"rec('{c}.{s}', lambda: m_{c}({sv.replace('@N@', n)}))\n")
        # a module-level match statement, beside the function ones
        body.append(f"match {n}(1, 2):\n    case {n}(a, b):\n        print('module', ascii((a, b)))\n"
                    f"    case _:\n        print('module', 'no')\n")
        (OUT / f"x_{k}_{n}.py").write_text("".join(body), "utf-8")
print(len(NAMES), "spellings,", len(list(OUT.glob("*.py"))), "programs")
