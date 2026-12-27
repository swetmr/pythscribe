"""Every reader of a realm-wide slot gets the runtime's own state, whether or not the host's global took the property.

A realm-wide slot is a `Symbol.for(...)` property of the global that the runtime's files (and a WebAssembly glue)
install with one guarded install: read the global; when empty, make the value and try to store it; when the
store throws (a global that takes no new property: non-extensible, sealed, frozen, the key read-only) the installing
file keeps its own. A file that READS a slot another file installed must then reach this runtime copy's value, not the
global's `undefined`: THE reader is `runtime.js` `__pyRealmSlot` (the global's value, else the copy's own, registered
by the installer through `__pyRealmOwn`).

  scan       every computed read of the global in the shipped runtime sources, the glue's text (`bridge.rs`, the float
             box registry) and the generated table's template (`gen_linc.py`) is a guarded install, the one reader's
             body, or the float-box registry's own guarded install. Control: a direct read planted -> RED.
  programs   two programs (`asyncio.run` + `gather`; an `async def` handler awaited from JavaScript, with a
             handled exception's context and `ensure_future`) print CPython's output on an extensible, a
             non-extensible, a sealed and a frozen global (the global is locked before the runtime loads).
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

REPO = Path(__file__).resolve().parents[2]
STATES = ("extensible", "preventExtensions", "sealed", "frozen")

# ------------------------------------------------------------------------------------------------- the scan
SOURCES = [
    *sorted(p for p in (REPO / "runtime" / "src").rglob("*.js") if ".test." not in p.name),
    REPO / "runtime" / "asyncio.js",
    REPO / "scripts" / "gen_linc.py",
    *sorted((REPO / "crates" / "pyths_codegen_wasm" / "src").glob("*.rs")),
    *sorted((REPO / "crates" / "pyths_codegen_wasm" / "src").glob("*.js")),
]
# a computed read of the global, or the global taken into another name
_READ = re.compile(r"globalThis\s*(?:\?\.)?\[|Reflect\.\w+\(\s*globalThis\b|getOwnPropertyDescriptor\(\s*globalThis\b"
                   r"|=\s*globalThis\s*[;,)]")
_GUARDED = "const g = globalThis, v = g[k];"  # the guarded install (one shape at every slot)
_READER = "const v = globalThis[k];"  # runtime.js `__pyRealmSlot`
_FLOAT_BOX = "const d = Object.getOwnPropertyDescriptor(globalThis, key);"  # the float-box registry's guarded install


def direct_reads(texts: dict[str, str]) -> list[str]:
    out = []
    for name, text in texts.items():
        for i, line in enumerate(text.splitlines(), 1):
            rest = line.replace(_GUARDED, "").replace(_FLOAT_BOX, "")
            if name.endswith("runtime/src/runtime.js"):
                rest = rest.replace(_READER, "")
            if _READ.search(rest):
                out.append(f"{name}:{i}: {line.strip()[:160]}")
    return out


def _texts() -> dict[str, str]:
    return {p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8") for p in SOURCES}


def test_every_slot_reader_is_the_one_reader():
    texts = _texts()
    assert "export function __pyRealmSlot(k)" in texts["runtime/src/runtime.js"]
    assert texts["runtime/src/runtime.js"].count(_READER) == 1
    assert direct_reads(texts) == []


def test_control_a_direct_read_is_red():
    texts = _texts()
    a = texts["runtime/asyncio.js"]
    old = "__pyRealmSlot(__PY_EXC_STATE)).task(f)"
    assert a.count(old) == 1
    texts["runtime/asyncio.js"] = a.replace(old, "globalThis[__PY_EXC_STATE]).task(f)")
    got = direct_reads(texts)
    assert len(got) == 1 and got[0].startswith("runtime/asyncio.js:"), got
    # and the std-stream reader of `print(..., file=)`
    texts = _texts()
    r = texts["runtime/src/runtime.js"]
    old = '__pyRealmSlot(Symbol.for("pyths.std.streams"))?.get(file)'
    assert r.count(old) == 1
    texts["runtime/src/runtime.js"] = r.replace(old, 'globalThis[Symbol.for("pyths.std.streams")]?.get(file)')
    assert len(direct_reads(texts)) == 1


def test_installers_register_the_copy_own_value():
    """Every slot a file reads but another file installs is registered by its installer (`__pyRealmOwn`)."""
    texts = _texts()
    call = re.compile(r'__pyRealmSlot\((?:Symbol\.for\("([^"]+)"\)|__PY_EXC_STATE)\)')
    read = set()
    for text in texts.values():
        read |= {key or "pyths.exc.state.v4" for key in call.findall(text)}
    owned = set()
    for text in texts.values():
        owned |= set(re.findall(r'__pyRealmOwn\(Symbol\.for\("([^"]+)"\)', text))
    assert read == {"pyths.made.stamp", "pyths.exc.state.v4", "pyths.std.streams"}, read
    assert read <= owned, sorted(read - owned)


# ------------------------------------------------------------------------------------------------- the programs
P_ASYNC = '''import asyncio


async def co():
    return 5


async def main():
    a = await co()
    r = await asyncio.gather(co(), co())
    return a, r


print(asyncio.run(main()))
'''
P_ASYNC2 = '''import asyncio


async def leaf(x):
    await asyncio.sleep(0)
    if x < 0:
        raise ValueError("neg")
    return x * 2


async def handler(xs):
    out = []
    try:
        r = await asyncio.gather(*[leaf(x) for x in xs])
        out.append(list(r))
    except ValueError as e:
        out.append(("ValueError", str(e), e.__context__ is None))
    try:
        try:
            raise KeyError("k")
        except KeyError:
            await leaf(-1)
    except ValueError as e:
        out.append((type(e.__context__).__name__, str(e)))
    t = asyncio.ensure_future(leaf(5))
    out.append(await t)
    return out
'''
P_ASYNC2_DRIVE = P_ASYNC2 + '''

for xs in ([1, 2], [1, -2]):
    print(repr(asyncio.run(handler(xs))))
'''
RUN_MODULE = '''const [, , state, entry] = process.argv;
if (state === "preventExtensions") Object.preventExtensions(globalThis);
else if (state === "sealed") Object.seal(globalThis);
else if (state === "frozen") Object.freeze(globalThis);
try { await import(new URL("file://" + entry).href); }
catch (e) { console.log("UNCAUGHT " + (e && e.name) + ": " + String(e && e.message).slice(0, 200)); }
'''
# the front-end shape: a host awaits the handler
DRIVE_HANDLER = '''const [, , state, entry] = process.argv;
if (state === "preventExtensions") Object.preventExtensions(globalThis);
else if (state === "sealed") Object.seal(globalThis);
else if (state === "frozen") Object.freeze(globalThis);
try {
  const m = await import(new URL("file://" + entry).href);
  const R = await import(new URL("file://" + entry.replace(/[^/]+$/, "") + "node_modules/pyths-runtime/src/index.js").href);
  for (const xs of [[1, 2], [1, -2]]) {
    const r = await m.handler(R.__pyNewMadeL ? R.__pyNewMadeL(xs) : xs);
    console.log(R.pyRepr(r));
  }
} catch (e) { console.log("UNCAUGHT " + String(e && e.stack).split("\\n").slice(0, 2).join(" | ")); }
'''


def _oracle() -> list[str]:
    raw = os.environ.get("PYTHS_ORACLE_PYTHON") or ("py -3.14" if sys.platform == "win32" else "python3.14")
    return [raw] if Path(raw).is_file() else shlex.split(raw)


def _cpython(d: Path, main: str) -> str:
    try:
        r = subprocess.run([*_oracle(), "-I", main], cwd=d, capture_output=True, text=True, encoding="utf-8",
                           timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        gate(False, f"CPython 3.14 oracle required ({e})")
        raise
    gate(r.returncode == 0, f"CPython 3.14 oracle required ({r.stderr[-300:]})")
    return r.stdout


def _build(tmp: Path, src: str) -> Path:
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise
    (tmp / "k.py").write_text(src, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(tmp / "k.py"), "--target", "js", "-o", str(tmp / "k.js")],
                       capture_output=True, text=True, encoding="utf-8", env=os.environ | {"PYTHS_NO_CACHE": "1"})
    assert r.returncode == 0, r.stderr[-2000:]
    nm = tmp / "node_modules"
    nm.mkdir()
    os.symlink(REPO / "runtime", nm / "pyths-runtime", target_is_directory=True)
    return tmp / "k.js"


@pytest.mark.parametrize("state", STATES)
def test_asyncio_run_on_a_locked_global(tmp_path, state):
    node = gate_node()
    js = _build(tmp_path, P_ASYNC)
    (tmp_path / "run.mjs").write_text(RUN_MODULE, encoding="utf-8")
    (tmp_path / "main.py").write_text(P_ASYNC, encoding="utf-8")
    want = _cpython(tmp_path, "main.py")
    got = subprocess.run([node, str(tmp_path / "run.mjs"), state, str(js)], capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert got.stdout == want, (got.stdout, got.stderr[-1000:])


@pytest.mark.parametrize("state", STATES)
def test_async_handler_awaited_from_javascript_on_a_locked_global(tmp_path, state):
    node = gate_node()
    js = _build(tmp_path, P_ASYNC2)
    (tmp_path / "drive.mjs").write_text(DRIVE_HANDLER, encoding="utf-8")
    (tmp_path / "drive.py").write_text(P_ASYNC2_DRIVE, encoding="utf-8")
    want = _cpython(tmp_path, "drive.py")
    got = subprocess.run([node, str(tmp_path / "drive.mjs"), state, str(js)], capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert got.stdout == want, (got.stdout, got.stderr[-1000:])
