"""#534 `crm-finalize-order` control (validation; requirements §4.2): a wrapper `wasm-opt` that locates the
CORE-MATH routine bodies through the CRM MAP (the `pythscribe.crm` section verify_final reads -- never a
raw-body hash) and applies a VALID semantic mutation: the first `f64.add` of `cr_exp`'s body -> `f64.sub`.

    python mutating_wasm_opt.py <real wasm-opt> <side file> <wasm-opt argv...>

With the correct order the optimizer sees only placeholders and no map: it forwards to the real binaryen
unchanged and writes 0 to the side file. With the r2 order (the splice BEFORE the optimizer) it finds the
map, mutates, writes the module (indices and custom sections unchanged) and the count of changed bodies."""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "scripts" / "crm"))
import wasmscan  # noqa: E402

real, side, *argv = sys.argv[1:]
if "--version" in argv or not any(a.endswith(".wasm") for a in argv):
    sys.exit(subprocess.run([real, *argv]).returncode)
inp = next(a for a in argv if a.endswith(".wasm") and argv[argv.index(a) - 1] != "-o")
out = argv[argv.index("-o") + 1]
raw = Path(inp).read_bytes()
m = wasmscan.parse(raw)
maps = m.custom("pythscribe.crm")
if not maps:
    Path(side).write_text("0")
    sys.exit(subprocess.run([real, *argv]).returncode)
cmap = json.loads(maps[0])
blob = wasmscan.parse((REPO / "crates/pyths_codegen_wasm/src/crm/blob/exp.wasm").read_bytes())
local = blob.export_func("cr_exp")
target = next(f[0] for f in cmap["funcs"] if f[1] == "exp" and f[2] == local)
body = next(b for b in m.bodies if b.index == target)
ins = next(i for i in body.instrs if i.op == "f64.add")
# the body's position in the file: find the body bytes (unique) and patch the opcode
pos = raw.index(body.code) + ins.offset
out_bytes = bytearray(raw)
assert out_bytes[pos] == 0xA0
out_bytes[pos] = 0xA1
Path(out).write_bytes(bytes(out_bytes))
Path(side).write_text("1")
