"""THE driver of the complex operand-bit rows: one runtime copy answers every row of every operation, in Node.

  rows      `tests/differential/generators/complex_ops_rows.py` (every complex operation: `**`, the int-operand
            `+ - * /`, the unary operations, the constructor, `sum`, every `cmath` function and constant)
  subject   what a compiled program calls: `pyPow` / `pyPowBuiltin` / `pyAdd` / `pySub` / `pyMul` / `pyDiv` / `pyNeg` / `pyPos` /
            `pyAbs` / `pyBool` / `pyRepr` / `pySum`, the builtin `complex` (`pyComplexOf`) and its `from_number` /
            `conjugate`, and the functions of the copy's `stdlib/cmath.js`
  operands  made AT THE CALL from the row's bit strings, never at rest in a JS array (V8 may rewrite a NaN's bits when
            a number is stored into an array), and read back before the call: a transport that changed an operand
            fails the driver, it never becomes an observation
  runs      three per operation in one process (the interpreter first, optimised code later)
  observes  the result's exact type and bits, or the exception's type and message, in the spelling of
            `complex_ops_rows.show`

Used by the records test (`test_complex_ops_records.py`) and by the record / mutant / coverage tools.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "differential" / "generators"))
import complex_ops_rows as R  # noqa: E402

# (the copy under test, the directory holding its sibling modules: types.js, runtime.js, stdlib/cmath.js)
COPIES = (("runtime/src/operators.js", "runtime/src"),
          ("crates/pyths_runtime/js/operators.js", "runtime/src"),  # a re-export shim of the canonical modules
          ("pythscribe/_runtime/pyths-runtime/src/operators.js", "pythscribe/_runtime/pyths-runtime/src"))
# the OTHER copy of each: where a row's foreign complex (`x`) is made (the package's beside the inlined one)
OTHER = {"runtime/src": "pythscribe/_runtime/pyths-runtime/src", "pythscribe/_runtime/pyths-runtime/src": "runtime/src"}

DRIVER = r'''
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
// Optional (COMPLEX_OPS_LIBM=<file>): the host maths functions answer from a table of ANOTHER C library's results
// ({"name:argbits[,argbits]": result bits}); a call the table does not hold answers the host's value and is written
// to <file>.miss. With it a runtime copy can be judged with the release host's library values in place of the
// host's last digits (the records gate's replay judge).
const src = process.argv[3];
const LIBM = ["hypot", "pow", "atan2", "exp", "log", "cos", "sin", "tan", "sinh", "cosh", "tanh", "asinh", "log1p"];
const libmMiss = new Set();
const LINK = await import(pathToFileURL(join(src, "crm_link.js")).href);
if (process.env.COMPLEX_OPS_LIBM) {
    const lv = new DataView(new ArrayBuffer(8));
    const lb = (x) => { lv.setFloat64(0, x); return lv.getBigUint64(0).toString(16).padStart(16, "0"); };
    const table = new Map(Object.entries(JSON.parse(readFileSync(process.env.COMPLEX_OPS_LIBM, "utf8"))));
    const viaTable = (name, host) => function (x, y) {
        const key = arguments.length === 1 ? name + ":" + lb(x) : name + ":" + lb(x) + "," + lb(y);
        const r = table.get(key);
        if (r === undefined) { libmMiss.add(key); return arguments.length === 1 ? host(x) : host(x, y); }
        lv.setBigUint64(0, BigInt("0x" + r));
        return lv.getFloat64(0);
    };
    for (const name of LIBM) Math[name] = viaTable(name, Math[name]);
    LINK.__crmLink("pow", Math.pow); // (the first link of a name wins: the table's pow stands for the linked routine)
}
// what every program with a `**` links: the correctly rounded pow (float_pow and the complex kernel read it)
await import(pathToFileURL(join(src, "crm", "pow.js")).href);
const m = await import(pathToFileURL(process.argv[2]).href);
const T = await import(pathToFileURL(join(src, "types.js")).href);
const RT = await import(pathToFileURL(join(src, "runtime.js")).href);
const CM = await import(pathToFileURL(join(src, "stdlib", "cmath.js")).href);
const { PyComplex, __pyF } = m;
// a complex of ANOTHER runtime copy (its own class: this copy knows it by its brand only)
const FOREIGN = (await import(pathToFileURL(process.argv[7]).href)).PyComplex;
if (FOREIGN === PyComplex) throw new Error("the foreign copy is this copy");
const spec = JSON.parse(readFileSync(process.argv[4], "utf8"));
const RUNS = Number(process.argv[6] || 3);
const dv = new DataView(new ArrayBuffer(8));
const f = (h) => { dv.setBigUint64(0, BigInt("0x" + h)); return dv.getFloat64(0); };
const h = (x) => { dv.setFloat64(0, x); return dv.getBigUint64(0).toString(16).padStart(16, "0"); };
const sent = (got, want) => { if (h(Number(got)) !== want) throw new Error(`operand transport: ${want} arrived as ${h(Number(got))}`); };
// a complex operand is a PyComplex with exactly these part bits; a float one a Python float (`__pyF`); an int a JS
// number, or a BigInt past the safe range; a bool a JS boolean
const cplx = (p, q) => { const z = new PyComplex(f(p), f(q)); sent(z.real, p); sent(z.imag, q); return z; };
const foreign = (p, q) => { const z = new FOREIGN(f(p), f(q)); sent(z.real, p); sent(z.imag, q); return z; };
const real = (p) => { const x = __pyF(f(p)); sent(x, p); return x; };
const int = (t) => t === "True" ? true : t === "False" ? false : t === "10**400" ? 10n ** 400n
    : Number.isSafeInteger(Number(t)) ? Number(t) : BigInt(t);
const isFloat = (v) => (v !== null && typeof v === "object" && v.__pyfloat__ === true) || (typeof v === "number" && !Number.isInteger(v));
function show(v) {
    if (v !== null && typeof v === "object" && v.__pycomplex__ === true) return h(Number(v.real)) + "," + h(Number(v.imag));
    if (isFloat(v)) return "f:" + h(Number(v));
    if (typeof v === "boolean") return "b:" + (v ? "True" : "False");
    if (typeof v === "number" || typeof v === "bigint") return "i:" + String(v);
    if (typeof v === "string") return "s:" + v;
    if (Array.isArray(v) && v.__pytuple__ === true && v.every(isFloat)) return "t:" + v.map((x) => h(Number(x))).join(",");
    if (v === RT.__pyNotImplemented) return "n:NotImplemented";
    return "?:" + (v === null ? "null" : typeof v);
}
// (a bound method called directly: an argument never rests in an arguments array)
const method = (name) => (z, b) => (b === undefined ? RT.pyBoundMethod(z, name)() : RT.pyBoundMethod(z, name)(b));
const fromNumber = RT.pyBoundMethod(m.pyComplexOf, "from_number");
const OPS = {
    pow: m.pyPow, pow_builtin: (a, b) => m.pyPowBuiltin(a, b), pow3: (a, b, c) => m.pyPowBuiltin(a, b, c), add: m.pyAdd, sub: m.pySub, mul: m.pyMul, div: m.pyDiv,
    neg: m.pyNeg, pos: m.pyPos, abs: m.pyAbs, conjugate: method("conjugate"), bool: T.pyBool,
    complex1: (x) => m.pyComplexOf(x), from_number: (x) => RT.__pyCall(fromNumber, [x]), repr: m.pyRepr,
    complex2: (x, y) => m.pyComplexOf(x, y), complex_str: (s) => m.pyComplexOf(s),
    sum2: (a, b) => m.pySum(m.pyList ? m.pyList(a, b) : [a, b]),
    "cmath.log2": (z, b) => CM.log(z, b), "cmath.rect": (r, p) => CM.rect(r, p), "cmath.isclose": (a, b) => CM.isclose(a, b),
    // (keywords as a compiled call passes them: the ONE binder)
    "cmath.isclose_tol": (a, b, r, t) => CM.isclose(...RT.__pyKwArgs(CM.isclose, [a, b], { rel_tol: r, abs_tol: t })),
};
for (const name of spec.cmath1) OPS["cmath." + name] = (z) => CM[name](z);
for (const name of ["__truediv__", "__rtruediv__", "__pow__", "__rpow__"]) OPS["slot." + name] = method(name);
for (const name of ["__neg__", "__abs__", "__bool__"]) OPS["float." + name] = method(name);
OPS["slot.__pow__mod"] = (z, b, c) => RT.pyBoundMethod(z, "__pow__")(b, c);
OPS["slot.__pow__none"] = (z, b) => RT.pyBoundMethod(z, "__pow__")(b, null);
OPS["cmath.sqrt_after_error"] = (z) => { try { CM.exp(new PyComplex(0, Infinity)); } catch (e) { if (e.constructor.name !== "ValueError") throw e; } return CM.sqrt(z); };
for (const name of spec.consts) OPS["cmath.const." + name] = () => CM[name];
function answer(op, row) {
    const k = row[0];
    let a, b, c, d, i = 1;
    const take = (t) => t === "c" ? cplx(row[i++], row[i++]) : t === "x" ? foreign(row[i++], row[i++]) : t === "f" ? real(row[i++])
        : t === "i" ? int(row[i++]) : row[i++];
    if (k.length > 0) a = take(k[0]);
    if (k.length > 1) b = take(k[1]);
    if (k.length > 2) c = take(k[2]);
    if (k.length > 3) d = take(k[3]);
    let z;
    try { z = k.length === 0 ? op() : k.length === 1 ? op(a) : k.length === 2 ? op(a, b) : k.length === 3 ? op(a, b, c) : op(a, b, c, d); } catch (e) {
        const n = e !== null && typeof e === "object" && e.constructor ? e.constructor.name : "throw";
        if (!(e instanceof Error) || e.constructor === Error || n === "RangeError" || n === "ReferenceError") throw e; // (a JS failure is the driver's error, never an observation)
        return n.replace(/_$/, "") + ":" + e.message;
    }
    return show(z);
}
const table = [], index = new Map(), runs = {};
const note = (o) => { let i = index.get(o); if (i === undefined) { i = table.length; index.set(o, i); table.push(o); } return i; };
for (const [name, rows] of Object.entries(spec.rows)) {
    const op = OPS[name];
    if (op === undefined) throw new Error("no driver entry for operation " + name);
    const run = () => { const out = new Int32Array(rows.length); for (let i = 0; i < rows.length; i++) out[i] = note(answer(op, rows[i])); return Array.from(out); };
    runs[name] = [];
    for (let j = 0; j < RUNS; j++) runs[name].push(run());
}
if (process.env.COMPLEX_OPS_LIBM) writeFileSync(process.env.COMPLEX_OPS_LIBM + ".miss", JSON.stringify(Array.from(libmMiss)));
writeFileSync(process.argv[5], JSON.stringify({ table, runs }));
'''


def _other(src_dir: Path) -> Path:
    """The operators.js of the OTHER runtime copy of the tree `src_dir` belongs to (a scratch copy of one directory:
    the repository's vendored copy)."""
    src_dir = Path(src_dir).resolve()
    for a, b in OTHER.items():
        if src_dir.as_posix().endswith("/" + a):
            return Path(src_dir.as_posix()[: -len(a)]) / b / "operators.js"
    return REPO / "pythscribe/_runtime/pyths-runtime/src/operators.js"


def observe(operators_js: Path, src_dir: Path, work: Path, rows: dict | None = None, runs: int = 3, env: dict | None = None,
            raw: bool = False, timeout: float | None = 900):
    """{op: [`runs` runs, each one observation string per row]} of one runtime copy over `rows` ({op: [row, ...]},
    default every row of every operation). `raw=True` returns the driver's own document ({"table", "runs"}). The
    driver takes a few seconds; one that is still running after `timeout` seconds fails."""
    node = shutil.which("node")
    assert node, "Node is required (the runtime copies are driven directly)"
    work.mkdir(parents=True, exist_ok=True)
    (work / "drive.mjs").write_text(DRIVER, encoding="utf-8")
    spec = {"rows": {op: R.rows(op) for op in R.OPS} if rows is None else rows, "cmath1": R.CMATH1, "consts": R.CONSTS}
    (work / "rows.json").write_text(json.dumps(spec), encoding="utf-8")
    try:
        p = subprocess.run([node, str(work / "drive.mjs"), str(operators_js), str(src_dir), str(work / "rows.json"),
                            str(work / "out.json"), str(runs), str(_other(src_dir))], capture_output=True, text=True,
                           env=os.environ | {**(env or {})}, timeout=timeout)
    except subprocess.TimeoutExpired:  # (a copy that does not terminate is a failure of the copy, loudly)
        raise AssertionError(f"the driver did not finish in {timeout} s on {operators_js}") from None
    assert p.returncode == 0, f"the driver failed on {operators_js}:\n{p.stderr[-3000:]}"
    doc = json.loads((work / "out.json").read_text(encoding="utf-8"))
    if raw:
        return doc
    return {op: [[doc["table"][i] for i in run] for run in rs] for op, rs in doc["runs"].items()}
