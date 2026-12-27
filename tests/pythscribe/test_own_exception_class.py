"""An exception class of the function's own module, on every host.

CPython raises the object the class name is bound to and matches a handler by class identity. A WebAssembly function
holds no class, so a function that raises such a class, names one in an `except`, or can reach such a function has no
kernel (`[exc-user-class]`): it runs as JavaScript, or on CPython. A target that has no other route says so when it
compiles. Each program below runs on CPython and on every host, and the two have to agree; each check has a control
that turns it red."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, faults_pyths, faults_pyths_candidates, gate, gate_node

from pythscribe.build import find_pyths
from pythscribe.runtime import ServerKernel, wasmtime_available

SEE = '''

def see(fn, arg):
    try:
        return ["ok", fn(arg)]
    except OSError as e:
        return ["OSError", type(e).__name__, str(e)]
    except U as e:
        return ["U", type(e) is U, isinstance(e, %s), type(e).__name__, list(e.args), str(e), repr(e)]
    except Exception as e:
        return ["other", type(e).__name__, str(e)]
'''
# id -> (program, the calls `see` makes); the module's class is also `U`
PROGRAMS = {
    "with a plain function beside it": ('''class U_KeyError(KeyError):
    pass


def _obs(h: str, e: Exception) -> str:
    return h + type(e).__name__


@wasm
def f(s: str) -> str:
    raise U_KeyError("m")


U = U_KeyError
''' + SEE % "KeyError", [("f", "x"), ("f", "")]),
    "an argument the boundary refuses": ('''class U_ValueError(ValueError):
    pass


@wasm
def f(s: str) -> str:
    if len(s) == 1:
        raise U_ValueError("m")
    return s


U = U_ValueError
''' + SEE % "ValueError", [("f", "\ud800"), ("f", "a"), ("f", "ab")]),
    "named like a builtin": ('''class TimeoutError(Exception):
    pass


@wasm
def f(x: int) -> int:
    if x < 0:
        raise TimeoutError("late")
    return x


U = TimeoutError
''' + SEE % "Exception", [("f", -1), ("f", 1)]),
    "message with a leading U+FEFF": ('''class U(Exception):
    pass


@wasm
def f(x: int) -> int:
    if x < 0:
        raise U("\\ufeffmsg")
    return x


@wasm
def h(x: int) -> int:
    if x < 0:
        raise ValueError("\\ufeffm\\ufeff")
    if x == 0:
        raise ValueError("\\ufeff")
    return x
''' + SEE % "Exception", [("f", -1), ("h", -1), ("h", 0), ("f", 1), ("h", 1)]),
    "reached through a call, and caught": ('''class U(ValueError):
    pass


@wasm
def f(x: int) -> int:
    if x < 0:
        raise U("deep")
    return x


@wasm
def g(x: int) -> int:
    return f(x) + 1


@wasm
def h(x: int) -> int:
    try:
        return g(x)
    except U:
        return -7


@wasm
def ok(x: int) -> int:
    if x < 0:
        raise ValueError("plain")
    return x
''' + SEE % "ValueError", [("f", -1), ("g", -1), ("h", -1), ("g", 1), ("h", 1), ("ok", -1), ("ok", 2)]),
}
HAS_KERNEL = {"message with a leading U+FEFF": {"h"}, "reached through a call, and caught": {"ok"}}
JS_RUN = '''import { rewireImports } from %s;
import { readFileSync, writeFileSync, readdirSync } from "node:fs";
for (const f of readdirSync(".").filter((f) => f.endsWith(".js"))) writeFileSync(f, rewireImports(readFileSync(f, "utf8"), %s));
const m = await import("./m.js");
const py = (v) => Array.isArray(v) ? v.map(py) : typeof v === "bigint" ? Number(v) : v;
console.log(JSON.stringify(%s.map(([f, a]) => py(m.see(m[f], a)))));
'''


def _faults(name: str) -> list[str]:
    return [str(faults_pyths()), "--test-fault", name]


def _python(tmp: Path, src: str, calls: list, decorated: bool) -> list:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "m.py").write_text("from pythscribe import wasm\n\n\n" + src if decorated else src.replace("@wasm\n", ""), encoding="utf-8")
    code = (f"import sys, json\nsys.path[:0] = [{str(tmp)!r}, {str(REPO)!r}]\nimport m\n"
            "print(json.dumps([m.see(getattr(m, f), a) for f, a in json.loads(sys.argv[1])]))")
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", code, json.dumps(calls)], capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout.splitlines()[-1])


def _compile_rc(tmp: Path, src: str, target: str, out: str = "m.js", cmd: list | None = None,
                flags: tuple = ()) -> tuple[int, str]:
    """The compiler's return code, and what it says."""
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "m.ps").write_text(src, encoding="utf-8")
    r = subprocess.run([*(cmd or [str(find_pyths())]), "compile", "m.ps", "--target", target, "-o", out, *flags], cwd=tmp,
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    return r.returncode, r.stdout + r.stderr


def _compile(tmp: Path, src: str, target: str, out: str = "m.js", cmd: list | None = None, flags: tuple = ()) -> str:
    """What the compiler says."""
    return _compile_rc(tmp, src, target, out, cmd, flags)[1]


def _javascript(tmp: Path, src: str, calls: list, target: str, cmd: list | None = None) -> list:
    said = _compile(tmp, src if target == "js+wasm" else src.replace("@wasm\n", ""), target, cmd=cmd)
    assert (tmp / "m.js").is_file(), said
    (tmp / "package.json").write_text('{"type": "module"}')
    rewire = json.dumps((REPO / "tests/differential/rewire.mjs").as_uri())
    (tmp / "run.mjs").write_text(JS_RUN % (rewire, json.dumps(str(REPO)), json.dumps(calls)), encoding="utf-8")
    r = subprocess.run(["node", "--no-warnings", "run.mjs"], cwd=tmp, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout.splitlines()[-1])


@pytest.mark.parametrize("pid", PROGRAMS)
def test_own_class_equals_cpython_on_every_host(pid, tmp_path):
    gate_node()
    gate(wasmtime_available(), "wasmtime-py required")
    src, calls = PROGRAMS[pid]
    want = _python(tmp_path / "cpython", src, calls, False)
    assert {"js": _javascript(tmp_path / "js", src, calls, "js"),
            "js+wasm": _javascript(tmp_path / "jsw", src, calls, "js+wasm"),
            "@wasm": _python(tmp_path / "pip", src, calls, True)} == dict.fromkeys(("js", "js+wasm", "@wasm"), want)
    kernel = tmp_path / "jsw" / "m.wasm"
    exports = set(ServerKernel.from_wasm(kernel, name="m").exports) if kernel.is_file() else set()
    assert exports & set(re.findall(r"^def (\w+)", src, re.M)) == HAS_KERNEL.get(pid, set())


def test_control_the_function_left_on_the_webassembly_route(tmp_path):
    """RED control: with the rule off, the boundary refusal ends in another exception again."""
    gate_node()
    src, calls = PROGRAMS["an argument the boundary refuses"]
    want = _python(tmp_path / "cpython", src, calls, False)
    assert _javascript(tmp_path / "jsw", src, calls, "js+wasm", _faults("own_exc_unchecked")) != want


@pytest.mark.parametrize("fault", [None, "kernel_text_bom"])
def test_the_glue_keeps_a_leading_feff(fault, tmp_path):
    gate_node()
    src, calls = PROGRAMS["message with a leading U+FEFF"]
    want = _python(tmp_path / "cpython", src, calls, False)
    got = _javascript(tmp_path / "jsw", src, calls, "js+wasm", _faults(fault) if fault else None)
    assert (got == want) is (fault is None)


CHUNKS = "pythscribe/gradio/wasm_function/backend/gradio_wasmfunction/templates/component"
# the three source copies of the shim (byte-identical, asserted below) and the built Gradio chunk
SHIMS = ["pythscribe/ffi/list_buffer.mjs", "pythscribe/gradio/wasm_function/frontend/list_buffer.mjs",
         "pythscribe/streamlit/wasm_component/list_buffer.mjs"]
LOSSLESS = "{ fatal: true, ignoreBOM: true }"


def test_the_three_shim_copies_are_one_file():
    texts = {p: (REPO / p).read_bytes() for p in SHIMS}
    assert len(set(texts.values())) == 1, sorted(texts)
    assert texts[SHIMS[0]].decode("utf-8").count(LOSSLESS) == 1


@pytest.mark.parametrize("host", [*SHIMS, "built Gradio chunk", "control: the decoder that drops the mark"])
def test_the_shims_keep_a_leading_feff(host, tmp_path):
    gate_node()
    src, _ = PROGRAMS["message with a leading U+FEFF"]
    rc, said = _compile_rc(tmp_path, src.replace("@wasm\n", ""), "wasm", "m.wasm")
    assert rc == 0, said
    if host == "built Gradio chunk":
        path = next((REPO / CHUNKS).glob("list_buffer-*.js"))
        names = re.search(r"export\s*\{([^}]*)\}", path.read_text(encoding="utf-8")).group(1)
        names = {b.strip(): a.strip() for a, b in re.findall(r"(\S+) as (\S+?)(?:,|\s*$)", names)}
        load = f"const {{ n: call, s: instantiate }} = await import({json.dumps(path.as_uri())});"
        assert {"n", "s"} <= set(names)
    elif host.startswith("control"):
        # RED control: the shim with JavaScript's default decoder, which drops a leading U+FEFF
        text = (REPO / SHIMS[0]).read_text(encoding="utf-8")
        assert text.count(LOSSLESS) == 1
        (tmp_path / "mutant.mjs").write_text(text.replace(LOSSLESS, "{ fatal: true }"), encoding="utf-8")
        load = f"const {{ call, instantiate }} = await import({json.dumps((tmp_path / 'mutant.mjs').as_uri())});"
    else:
        load = f"const {{ call, instantiate }} = await import({json.dumps((REPO / host).as_uri())});"
    (tmp_path / "s.mjs").write_text(load + '''
import { readFileSync } from "node:fs";
const k = await instantiate(readFileSync("m.wasm")), out = [];
for (const x of [-1, 0]) try { call(k, "h", ["int"], [x], { returnType: "int" }); } catch (e) { out.push([e.name, e.message]); }
console.log(JSON.stringify(out));''', encoding="utf-8")
    r = subprocess.run(["node", "--no-warnings", "s.mjs"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-600:]
    right = json.loads(r.stdout) == [["ValueError", "ValueError: \ufeffm\ufeff"], ["ValueError", "ValueError: \ufeff"]]
    assert right is not host.startswith("control"), r.stdout


BARE = PROGRAMS["reached through a call, and caught"][0].replace("@wasm\n", "")
SAID = re.compile(r"warning: function `(\w+)` is not in the (\S+) output: \[([\w-]+)\]")


@pytest.mark.parametrize("target", ["wasm", "wasm-edge", "wasi", "deno"])
def test_a_target_without_another_route_names_the_function(target, tmp_path):
    out = "m.wasm" if target == "wasm" else "m.js"
    rc, said = _compile_rc(tmp_path / "a", BARE, target, out)
    assert rc == 0 and sorted(SAID.findall(said)) == [(f, target, "exc-user-class") for f in "fgh"], said
    rc, said = _compile_rc(tmp_path / "q", BARE, target, out, flags=("--quiet",))
    assert rc == 0 and not SAID.findall(said), said
    # RED control: the message dropped (the compile itself succeeds, so only the line is missing)
    rc, said = _compile_rc(tmp_path / "c", BARE, target, out, _faults("own_exc_message_off"))
    assert rc == 0 and not SAID.findall(said), said


def test_js_wasm_has_the_javascript_body_and_says_it_only_for_an_explicit_wasm(tmp_path):
    src = PROGRAMS["reached through a call, and caught"][0]
    assert "exc-user-class" not in _compile(tmp_path / "bare", BARE, "js+wasm")
    said = _compile(tmp_path / "decorated", src, "js+wasm")
    assert re.findall(r"warning: `@wasm` function `(\w+)` runs as JavaScript: \[exc-user-class\]", said) == ["f", "g", "h"]
    # a target with no JavaScript body cannot honour the decorator
    assert re.search(r"`@wasm` on function `f` cannot be honored: \[exc-user-class\]", _compile(tmp_path / "deno", src, "deno"))


DELETED = '''class U(ValueError):
    pass


def f(x):
    if x < 0:
        raise U("m")
    return x


def see(fn, arg):
    try:
        return ["ok", fn(arg)]
    except Exception as e:
        return [type(e).__name__, str(e)]


def go(x):
    global U
    first = see(f, x)
    del U
    second = see(f, x)
    return [first, second]


def f2(x):
    return go(x)
'''


@pytest.mark.parametrize("fault", [None, "deleted_class_unguarded"])
def test_a_deleted_class_is_a_name_error(fault, tmp_path):
    gate_node()
    calls = [("f2", -1)]
    want = _python(tmp_path / "cpython", DELETED, calls, False)
    assert want[0][1][1] == ["NameError", "name 'U' is not defined"]
    got = _javascript(tmp_path / "js", DELETED, calls, "js", _faults(fault) if fault else None)
    assert (got == want) is (fault is None)


# The downgrade is for a class of the module only. A function refused `[exc-shadow]` in a module with no class (and no
# rebinding of a builtin exception name) keeps what it had before the rule: an error for an explicit `@wasm` under
# js+wasm, and no default line on a target without a JavaScript body.
SIBLING_BODY = {
    "except ArithmeticError": "    try:\n        t = 10 // x\n    except ArithmeticError:\n        t = -1\n",
    "except LookupError": "    try:\n        t = 10 // x\n    except LookupError:\n        t = -1\n",
    "except BaseException": "    try:\n        t = 10 // x\n    except BaseException:\n        t = -1\n",
    "raise AttributeError": "    if x < 0:\n        raise AttributeError\n",
}


def _sibling(body: str, decorated: bool) -> str:
    return (("@wasm\n" if decorated else "") + "def total(x: int) -> int:\n    t = 0\n" + body + "    return t\n\n\n"
            "def keep(x: int) -> int:\n    return x + 1\n")


HONORED = re.compile(r"`@wasm` on function `total` cannot be honored: \[exc-shadow\]")
AS_JS = re.compile(r"warning: `@wasm` function `(\w+)` runs as JavaScript")


@pytest.mark.parametrize("fault", [None, "own_exc_downgrade_wide"])
@pytest.mark.parametrize("sid", SIBLING_BODY)
def test_a_builtin_name_with_no_class_of_the_module_is_not_downgraded(sid, fault, tmp_path):
    """The review's program and its three siblings. The control (`own_exc_downgrade_wide`: every `[exc-shadow]` taken
    for a class of the module) goes RED: a warning where the explicit `@wasm` is an error, and a default line."""
    cmd = _faults(fault) if fault else None
    rc, said = _compile_rc(tmp_path / "jsw", _sibling(SIBLING_BODY[sid], True), "js+wasm", cmd=cmd)
    as_before = rc != 0 and bool(HONORED.search(said)) and not AS_JS.search(said)
    for target in ("wasm", "wasm-edge", "wasi", "deno"):
        out = "m.wasm" if target == "wasm" else "m.js"
        trc, tsaid = _compile_rc(tmp_path / target, _sibling(SIBLING_BODY[sid], False), target, out, cmd=cmd)
        assert trc == 0, tsaid
        as_before = as_before and not SAID.findall(tsaid)
    assert as_before is (fault is None), said


@pytest.mark.parametrize("pid", ["with a plain function beside it", "an argument the boundary refuses",
                                 "named like a builtin"])
def test_a_class_of_the_module_keeps_the_warning(pid, tmp_path):
    """#761, #767 and #788's class: an explicit `@wasm` under js+wasm is a warning, the function runs as JavaScript."""
    rc, said = _compile_rc(tmp_path, PROGRAMS[pid][0], "js+wasm")
    assert rc == 0 and AS_JS.findall(said) == ["f"], said


def test_a_class_named_like_a_builtin_exception_keeps_the_warning(tmp_path):
    src = ("class ValueError(Exception):\n    pass\n\n\n@wasm\ndef f(x: int) -> int:\n    if x < 0:\n"
           "        raise ValueError(\"m\")\n    return x\n\n\ndef keep(x: int) -> int:\n    return x + 1\n")
    rc, said = _compile_rc(tmp_path / "jsw", src, "js+wasm")
    assert rc == 0 and AS_JS.findall(said) == ["f"] and "[exc-shadow]" in said, said
    rc, said = _compile_rc(tmp_path / "deno", src.replace("@wasm\n", ""), "deno")
    assert rc == 0 and SAID.findall(said) == [("f", "deno", "exc-shadow")], said


@pytest.mark.parametrize("os_name", ["posix", "nt"])
def test_the_fault_build_is_found_on_every_platform(os_name, tmp_path):
    """THE resolver (`conftest.faults_pyths`): the variable first, then `pyths`, then `pyths.exe`. A Windows checkout
    has only `pyths.exe`; the gate scripts export `PYTHSCRIBE_PYTHS_TEST_FAULTS`."""
    rel = tmp_path / "target" / "test-faults" / "release"
    rel.mkdir(parents=True)
    exe = rel / ("pyths.exe" if os_name == "nt" else "pyths")
    exe.write_bytes(b"")
    assert faults_pyths(environ={}, repo=tmp_path) == exe
    other = tmp_path / "elsewhere" / "pyths-faults"
    other.parent.mkdir()
    other.write_bytes(b"")
    assert faults_pyths(environ={"PYTHSCRIBE_PYTHS_TEST_FAULTS": str(other)}, repo=tmp_path) == other
    # a variable that names no file falls back to the build directory
    assert faults_pyths(environ={"PYTHSCRIBE_PYTHS_TEST_FAULTS": str(tmp_path / "none")}, repo=tmp_path) == exe
    assert [p.name for p in faults_pyths_candidates({}, tmp_path)] == ["pyths", "pyths.exe"]


# Kernels an earlier compiler made (`verification/exc_earlier_kernels.json`: the compiler commit and the command are in
# each row). Today's hosts give, for the two with a message (an int kernel and a str kernel), what main's hosts gave:
# the record `hosts`, made by running main's tree. The js+wasm row runs the module and glue that compiler emitted.
EARLIER = json.loads((REPO / "verification" / "exc_earlier_kernels.json").read_text(encoding="utf-8"))
EARLIER_PIP = r'''
import base64, json, sys
sys.path[:0] = [sys.argv[1]]
from pythscribe.runtime import ServerKernel
row = json.loads(sys.argv[2])
open(sys.argv[3], "wb").write(base64.b64decode(row["wasm"]))
ns = {"__name__": "k"}
exec(compile(row["source"].replace("@wasm\n", "") + "\ndef anchor():\n    pass\n", "<k>", "exec"), ns)
out = {}
for bound in (False, True):
    k = ServerKernel.from_wasm(sys.argv[3], name="k")
    if bound:
        k.exceptions.bind_function(ns["anchor"])
    res = []
    for fn, pt, rt, args in row["calls"]:
        try:
            res.append(["ok", k.call(fn, pt, args, return_type=rt).value])
        except BaseException as e:
            res.append(["err", {"type": type(e).__name__, "is_module_class": type(e) is ns["E"],
                                "mro": [c.__name__ for c in type(e).__mro__], "args": [str(a) for a in e.args],
                                "str": str(e)}])
    out["pip server, module bound" if bound else "pip server, module not bound"] = res
print(json.dumps(out))
'''
EARLIER_JS = '''import { readFileSync, writeFileSync, readdirSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
const [tree, calls] = [%s, %s];
const shims = %s;
const chunkDir = join(tree, %s);
const chunk = readdirSync(chunkDir).find((f) => /^list_buffer-.*\\.js$/.test(f));
const err = (e) => ({ name: e.name, message: e.message, mro: e.pyMro ?? null, code: e.code ?? null });
const out = {};
const bytes = readFileSync("k.wasm");
for (const host of [...shims, "built Gradio chunk"]) {
  const chunked = host === "built Gradio chunk";
  const mod = await import(chunked ? pathToFileURL(join(chunkDir, chunk)).href : pathToFileURL(join(tree, host)).href);
  const [call, instantiate] = chunked ? [mod.n, mod.s] : [mod.call, mod.instantiate];
  const k = await instantiate(bytes);
  out[host] = calls.map(([fn, pt, rt, args]) => {
    try { return ["ok", call(k, fn, pt, args, { returnType: rt })]; } catch (e) { return ["err", err(e)]; }
  });
}
const { rewireImports } = await import(pathToFileURL(join(tree, "tests/differential/rewire.mjs")).href);
for (const f of readdirSync("jw").filter((f) => f.endsWith(".js"))) writeFileSync(join("jw", f), rewireImports(readFileSync(join("jw", f), "utf8"), tree));
const m = await import(pathToFileURL(join(process.cwd(), "jw", "m.js")).href);
out["js+wasm glue"] = calls.map(([fn, , , args]) => {
  try { return ["ok", m[fn](...args)]; } catch (e) {
    return ["err", { name: e?.constructor?.name ?? null, is_module_class: e instanceof m.E,
      args: Array.isArray(e?.args) ? e.args.map(String) : null, str: String(e?.args?.[0] ?? e?.message) }];
  }
});
console.log(JSON.stringify(out, (_k, v) => (typeof v === "bigint" ? Number(v) : v)));
'''


def _earlier_hosts(row: dict, tmp: Path) -> dict:
    import base64
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "k.wasm").write_bytes(base64.b64decode(row["wasm"]))
    (tmp / "jw").mkdir()
    (tmp / "package.json").write_text('{"type": "module"}')
    for f, text in row["js+wasm"].items():
        (tmp / "jw" / f).write_text(text, encoding="utf-8")
    (tmp / "jw" / "m.wasm").write_bytes(base64.b64decode(row["wasm"]))
    r = subprocess.run([sys.executable, "-c", EARLIER_PIP, str(REPO), json.dumps(row), str(tmp / "p.wasm")],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    got = json.loads(r.stdout.splitlines()[-1])
    (tmp / "o.mjs").write_text(EARLIER_JS % (json.dumps(str(REPO)), json.dumps(row["calls"]), json.dumps(SHIMS),
                                             json.dumps(CHUNKS)), encoding="utf-8")
    r = subprocess.run(["node", "--no-warnings", "o.mjs"], cwd=tmp, capture_output=True, text=True, encoding="utf-8",
                       timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    got.update(json.loads(r.stdout.splitlines()[-1]))
    return got


@pytest.mark.parametrize("wid", [w for w, row in EARLIER.items() if "hosts" in row])
def test_an_earlier_kernel_gives_what_main_gave_on_every_host(wid, tmp_path):
    gate_node()
    gate(wasmtime_available(), "wasmtime-py required")
    row = EARLIER[wid]
    got = _earlier_hosts(row, tmp_path)
    assert sorted(got) == sorted(row["hosts"])
    assert {h: got[h] for h in got if got[h] != row["hosts"][h]} == {}


def test_control_an_earlier_kernel_with_another_message(tmp_path):
    """RED control: the same kernel raising another message (same length, so the module stays well formed) is no longer
    what main gave, on every host that reads the kernel's text."""
    import base64
    row = dict(EARLIER["msg-user"])
    wasm = base64.b64decode(row["wasm"])
    assert wasm.count(b"bad value") >= 1
    row["wasm"] = base64.b64encode(wasm.replace(b"bad value", b"bad valuf")).decode()
    gate_node()
    gate(wasmtime_available(), "wasmtime-py required")
    got = _earlier_hosts(row, tmp_path)
    assert {h for h in got if got[h] != row["hosts"][h]} >= {*SHIMS, "built Gradio chunk", "pip server, module bound"}


@pytest.mark.parametrize("wid", ["esc-user", "msg-user", "str-user"])
def test_the_fault_build_makes_the_earlier_kernel(wid, tmp_path):
    """`own_exc_unchecked` (the kernels the #585 family compiles) emits, byte for byte, what main's compiler made."""
    import base64
    row = EARLIER[wid]
    (tmp_path / "k.ps").write_text(row["source"], encoding="utf-8")
    r = subprocess.run([*_faults("own_exc_unchecked"), "compile", "k.ps", "--target", "wasm", "-o", "k.wasm"],
                       cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr
    import shutil
    gate(bool(shutil.which("wasm-opt")), "binaryen's wasm-opt (the stored kernels were made with it on PATH)")
    assert (tmp_path / "k.wasm").read_bytes() == base64.b64decode(row["wasm"])
