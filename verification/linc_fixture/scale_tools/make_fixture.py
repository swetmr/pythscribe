import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


def N(axis, owner, name, domain=""):
    d = {"axis": axis, "owner": owner, "name": name}
    if domain:
        d["domain"] = domain
    return d


def key(n):
    return f"LINC:{n['axis']}:{n['owner']}.{n['name']}" + (f"#{n['domain']}" if n.get('domain') else "")


entries = [
    {**N("M", "-", "math"), "callable": False, "lanes": {"js": ["read"], "py": ["read"]}},
    {**N("A", "math", "sqrt"), "callable": True,
     "lanes": {"js": ["read", "call"], "wasm": ["call"], "py": ["read", "call"]}},
    {**N("A", "math", "pi"), "callable": False, "lanes": {"js": ["read", "object"], "py": ["read"]}},
    {**N("A", "math", "floor"), "callable": True, "lanes": {"js": ["read"]}},
    {**N("M", "-", "re"), "callable": False, "lanes": {"js": ["read"]}},
    {**N("A", "re", "compile"), "callable": True, "lanes": {"js": ["read", "call"]}, "refused_domains": ["bytes"]},
    {**N("B", "builtins", "len"), "callable": True, "lanes": {"js": ["read", "call", "object"]}},
    {**N("T", "list", "append"), "callable": True, "lanes": {"js": ["read", "call"]}},
    {**N("K", "-", "object"), "callable": True, "lanes": {"js": ["base", "call"]}},
    {**N("D", "-", "__init__"), "callable": False, "lanes": {"js": ["define"]}},
    {**N("X", "-", "for-in-dict-keys"), "callable": False, "lanes": {"js": ["construct"]}},
]
cpy = [N("M", "-", "math"), N("M", "-", "re"), N("M", "-", "pprint"), N("M", "-", "sys"),
       N("A", "math", "sqrt"), N("A", "math", "pi"), N("A", "math", "floor"), N("A", "math", "fsum"),
       N("A", "re", "compile"), N("A", "sys", "getsizeof"),
       N("B", "builtins", "len"), N("B", "builtins", "vars"),
       N("T", "list", "append"), N("T", "list", "__class_getitem__"),
       N("K", "-", "object"), N("K", "-", "Counter"), N("D", "-", "__init__"), N("D", "-", "__prepare__")]
cells = []


def cell(lane, n, kind, variant, head, cobs):
    cid = f"{key(n)[5:]}|{kind}|{lane}|{variant}"
    cells.append({"id": cid, "lane": lane, "name": n, "kind": kind, "head": head, "cpython": {"obs": cobs}})


def same(lane, n, kind, variant, obs, via="compiled"):
    cell(lane, n, kind, variant, {"outcome": "ran", "via": via, "obs": obs}, obs)


def cref(lane, n, kind, variant, cobs):
    cell(lane, n, kind, variant, {"outcome": "compile_refused", "key": key(n)}, cobs)


def rref(lane, n, kind, variant, cobs):
    cell(lane, n, kind, variant, {"outcome": "run_refused", "key": key(n)}, cobs)


math, sqrt, pi, floor = N("M", "-", "math"), N("A", "math", "sqrt"), N("A", "math", "pi"), N("A", "math", "floor")
BF = "builtin_function_or_method"
same("js", math, "read", "import", "module:math")
same("js", sqrt, "read", "attr", BF)
same("js", sqrt, "call", "pos:4.0", "float:2.0:0x1p+1")
same("js", sqrt, "call", "pos:-1.0",
     "exc:ValueError:expected a nonnegative input, got -1.0:('expected a nonnegative input, got -1.0',)")
same("js", sqrt, "call", "pos:nan", "float:nan:sign=+")
rref("js", sqrt, "object", "repr", "str:<built-in function sqrt>")
same("js", pi, "read", "attr", "float:3.141592653589793")
same("js", pi, "object", "type+repr", "type=float repr=3.141592653589793 hash=326490430436040707")
same("js", floor, "read", "attr", BF)
rref("js", floor, "call", "pos:1.5", "int:1")
same("js", N("M", "-", "re"), "read", "import", "module:re")
same("js", N("A", "re", "compile"), "read", "attr", "function")
same("js", N("A", "re", "compile"), "call", "pos:'a+'", "re.Pattern:re.compile('a+')")
rref("js", N("A", "re", "compile", "bytes"), "call", "pos:b'a+'", "re.Pattern:re.compile(b'a+')")
ln = N("B", "builtins", "len")
same("js", ln, "read", "name", BF)
same("js", ln, "call", "pos:[1,2]", "int:2")
same("js", ln, "call", "pos:5",
     "exc:TypeError:object of type 'int' has no len():(\"object of type 'int' has no len()\",)")
same("js", ln, "object", "repr", "str:<built-in function len>")
ap = N("T", "list", "append")
same("js", ap, "read", "getattr", BF)
same("js", ap, "call", "pos:1", "NoneType:None|list:[1]")
same("js", N("K", "-", "object"), "base", "class C(object)", "type:C mro=(C, object)")
same("js", N("K", "-", "object"), "call", "()", "object")
same("js", N("D", "-", "__init__"), "define", "def __init__", "NoneType:None")
same("js", N("X", "-", "for-in-dict-keys"), "construct", "for k in d.keys()", "list:['a', 'b']")
cref("js", N("M", "-", "pprint"), "read", "import", "module:pprint")
cref("js", N("M", "-", "sys"), "read", "import", "module:sys")
fs = N("A", "math", "fsum")
cref("js", fs, "read", "attr", BF)
rref("js", fs, "read", "getattr-computed", BF)
rref("js", fs, "read", "getattr-default", BF)
rref("js", fs, "presence", "hasattr", "bool:True")
rref("js", N("A", "sys", "getsizeof"), "read", "getattr-default", BF)
cref("js", N("B", "builtins", "vars"), "call", "pos:obj", "dict:{}")
rref("js", N("T", "list", "__class_getitem__"), "read", "getattr", BF)
rref("js", N("K", "-", "Counter"), "base", "type(name,(Counter,),{})", "type:C")
cref("js", N("D", "-", "__prepare__"), "define", "def __prepare__", "NoneType:None")
en = N("A", "math", "entries")
ENT = "exc:AttributeError:module 'math' has no attribute 'entries':(\"module 'math' has no attribute 'entries'\",)"
same("js", en, "read", "attr", ENT)
same("js", en, "presence", "hasattr", "bool:False")
same("js", N("T", "list", "push"), "read", "getattr-default", "str:absent")
same("wasm", sqrt, "call", "kernel:4.0", "float:2.0:0x1p+1")
cell("wasm", fs, "call", "kernel", {"outcome": "not_compiled"}, "float:6.0")
cell("wasm", en, "call", "kernel", {"outcome": "not_compiled"}, ENT)
same("py", math, "read", "import", "module:math")
same("py", sqrt, "read", "attr", BF)
same("py", sqrt, "call", "pos:4.0", "float:2.0:0x1p+1")
same("py", pi, "read", "attr", "float:3.141592653589793")
same("py", fs, "read", "attr", BF, via="cpython")
same("py", en, "read", "attr", ENT, via="cpython")
ids = [c["id"] for c in cells]
assert len(set(ids)) == len(ids)


def w(name, obj):
    (out / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


NOTE = ("FIXTURE for scripts/gen_linc_lean.py until the real file exists (schema: plans/LINC_LEAN_status.md). "
        "It holds every decision kind on every lane.")
w("inclusion.json", {"_note": NOTE, "entries": entries})
w("cpython_names.json", {"_note": NOTE, "names": cpy})
w("manifest.json", {"schema": "linc-manifest/1", "lanes": ["js", "wasm", "py"],
                    "cells": [{k: c[k] for k in ("id", "lane", "name", "kind")} for c in cells]})
w("observed.json", {"schema": "linc-observed/1",
                    "run": {"id": "fixture", "runtime_sha256": "-", "binary_sha256": "-", "cpython": "3.14.7"},
                    "cells": cells})
print(len(cells), "cells")
