"""#730 r5: the finding program and its siblings, written to r5_named/ (run them with r5_named/run_named.sh BIN [FAULT]).

Every module-level binding kind of `Promise` x `importlib.import_module` not called / called with a literal / called
with a computed name; and the three more compiler texts the r5 build test found (`Infinity` in a float constant,
`new AssertionError` of `assert`, `new AttributeError` of a `del` on a static method's attribute), each beside a
module-level binding of that name.
usage: python3.14 tests/differential/jsglobals/gen_named_r5.py
"""
import pathlib

OUT = pathlib.Path(__file__).resolve().parent / "r5_named"
BIND = {
    "class": "class Promise:\n    pass\nprint(Promise.__name__)\n",
    "exc": "class Promise(Exception):\n    pass\ntry:\n    raise Promise('p')\nexcept Promise as e:\n    print(type(e).__name__, e)\n",
    "def": "def Promise(name):\n    return name\nprint(Promise('x'))\n",
    "var": "Promise = {'a': 1}\nprint(Promise)\n",
    "import": "import math as Promise\nprint(Promise.floor(2.5))\n",
    "for": "for Promise in [1, 2]:\n    pass\nprint(Promise)\n",
    "global": "def setp():\n    global Promise\n    Promise = 7\nsetp()\nprint(Promise)\n",
}
USE = {
    "none": "from importlib import import_module\n\ndef load(name):\n    return import_module(name)\n\nprint('ready')\n",
    "literal": "from importlib import import_module\nm = import_module('json')\nprint(m.dumps([1, 2]))\n",
    "computed": "from importlib import import_module\nname = 'js' + 'on'\nm = import_module(name)\nprint(type(m).__name__)\n",
}
MORE = {
    "finding": "from importlib import import_module\n\ndef Promise(name):\n    return import_module(name)\n\nprint(\"ready\")\n",
    "infinity_def": "def Infinity():\n    return 1\nx = (1e999, -1e999)\nprint(x, Infinity())\n",
    "infinity_var": "Infinity = 3\nx = (1e999, 2.5)\nprint(x, Infinity)\n",
    "assert_class": "class AssertionError(Exception):\n    pass\ntry:\n    assert 1 == 2, 'm'\nexcept Exception as e:\n    print(type(e).__name__, e, type(e) is AssertionError)\n",
    "attr_class": "class AttributeError(Exception):\n    pass\ntry:\n    class T:\n        @staticmethod\n        def m():\n            return 1\n\n        @m.setter\n        def m(self, v):\n            pass\nexcept Exception as e:\n    print(type(e).__name__, type(e) is AttributeError)\n",
}
for f in OUT.glob("*.py"):
    f.unlink()
for k, b in BIND.items():
    for u, s in USE.items():
        (OUT / f"promise_{k}_{u}.py").write_text(s + b, "utf-8")
for k, s in MORE.items():
    (OUT / f"{k}.py").write_text(s, "utf-8")
print(len(list(OUT.glob("*.py"))), "programs")
