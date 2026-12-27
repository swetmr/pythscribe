// J2a (#551, #595, #530) paired NEGATIVE CONTROL for corpus.d/j2a_551_595.json, corpus.d/j2a_530.json, (round 3)
// corpus.d/j2a_r3.json -- the exhaustive differential generated from THE builtin type attribute table and the
// conversion-protocol matrix, plus every Codex r1 / r2 witness by name -- and (round 4) corpus.d/j2a_r4.json: the
// descriptor protocol per table kind, identity, NaN sign, the math-argument authority, dir() of a value and
// every Codex r3 witness (round 4 adds one mutant per root: a re-boxed exact float / complex, a method
// descriptor without __get__, the dir() shortcut ignoring a value's own names, a parse dropping the NaN sign, ...),
// and (round 5) corpus.d/j2a_r5.json: the unbound call with every sibling receiver, the identity subclass twins,
// plain subclasses on the math-argument axis and the complex-shaped object (one mutant per r5 root: the unbound
// receiver check, the method-twin receiver check, each complex-interop copy). The corpus rows run in
// run.mjs against CPython; this script proves they DISCRIMINATE: every row is compiled once by the
// shipped compiler, then run on (a) the real runtime and (b) scratch COPIES of the runtime (one per MUTANTS entry), each
// carrying one plausible wrong method (round 3 adds one per root change: a conversion authority that falls
// through on a None slot, a table read that ignores the kind, super() bypassing the table, and one per r2
// witness class). It passes only when (a) equals CPython on every row AND each
// mutant differs from CPython on the rows named for it. A mutant row that crashes or times out counts
// as differing (a loud failure where CPython answers is a divergence); a REAL-runtime crash, a compile
// failure or an oracle failure is a harness error. The inline lowering (`pyths run`) runs every row too. The repo tree is never touched.
//
//   PYTHS_BIN=<pyths> PYTHS_ORACLE_PYTHON=python3.14 node tests/differential/j2a_551_595_control.mjs
import { spawn, spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { spawnOracleProgram } from "./oracle_python.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PYTHS = process.env.PYTHS_BIN || path.join(ROOT, "target", "release", process.platform === "win32" ? "pyths.exe" : "pyths");
const ROWS = ["j2a_551_595.json", "j2a_530.json", "j2a_r3.json", "j2a_r4.json", "j2a_r5.json"] // #530 (added 2026-11-03), rounds 3, 4 and 5 share the harness
    .flatMap((f) => JSON.parse(readFileSync(path.join(HERE, "corpus.d", f), "utf8")))
    // a MANIFEST-listed skip / xfail pin is a known pre-existing gap or a documented refusal, not a J2a row
    .filter((r) => !r._skip && !r._xfail);
const NODE_TIMEOUT_MS = 20000;

const TEMPS = [];
const scratch = (p) => { const d = mkdtempSync(path.join(os.tmpdir(), p)); TEMPS.push(d); return d; };
process.on("exit", () => { for (const d of TEMPS) { try { rmSync(d, { recursive: true, force: true }); } catch { /* best effort */ } } });
function harness(msg) { console.error(`[j2a-control] HARNESS ERROR: ${msg}`); process.exit(2); }

function cpython(row) {
    const r = spawnOracleProgram(`${row._setup}\nimport sys\nsys.stdout.write(repr(${row.expr}))`,
        { encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
    if (r.status !== 0) harness(`oracle failed on ${row.id}: ${r.stderr}`);
    return r.stdout;
}

const OUT = scratch("j2a-");
const compiled = new Map();
for (const row of ROWS) {
    const ps = path.join(OUT, `${row.id}.ps`);
    writeFileSync(ps, `${row._setup}\nprint(repr(${row.expr}))\n`, "utf8");
    const c = spawnSync(PYTHS, ["compile", ps], { encoding: "utf8", env: { ...process.env, PYTHS_NO_CACHE: "1" } });
    if (c.status !== 0) harness(`compile failed on ${row.id}: ${c.stderr}`);
    compiled.set(row.id, readFileSync(ps.replace(/\.ps$/, ".js"), "utf8"));
}

// (round 3: the rows run 4 at a time -- the row count more than doubled)
function nodeRun(f) {
    return new Promise((resolve) => {
        const ch = spawn("node", [f], { stdio: ["ignore", "pipe", "pipe"] });
        let out = "", err = "", timedOut = false;
        const t = setTimeout(() => { timedOut = true; ch.kill("SIGKILL"); }, NODE_TIMEOUT_MS);
        ch.stdout.on("data", (d) => { out += d; });
        ch.stderr.on("data", (d) => { err += d; });
        ch.on("close", (code) => { clearTimeout(t); resolve({ status: timedOut ? null : code, stdout: out, stderr: err, timedOut }); });
    });
}
async function runAll(runtimeSrc, isReal) {
    const idx = pathToFileURL(path.join(runtimeSrc, "index.js")).href;
    const out = new Map();
    const files = ROWS.map((row) => {
        const js = compiled.get(row.id)
            .replace(/from\s+["']pyths-runtime\/stdlib\/([a-zA-Z0-9_]+)["']/g,
                (_m, mod) => `from "${pathToFileURL(path.join(runtimeSrc, "stdlib", `${mod}.js`)).href}"`)
            .replace(/(import\s+|from\s+)["']pyths-runtime\/(crm\/[a-z0-9_]+|crm_link|refused)["']/g, (_m, kw, sub) =>
                `${kw}"${pathToFileURL(path.join(runtimeSrc, `${sub}.js`)).href}"`)
            .replace(/from\s+["']pyths-runtime["']/g, `from "${idx}"`);
        const f = path.join(OUT, `${row.id}.${path.basename(runtimeSrc)}.mjs`);
        writeFileSync(f, js, "utf8");
        return [row, f];
    });
    let next = 0;
    const worker = async () => {
        while (next < files.length) {
            const [row, f] = files[next++];
            const n = await nodeRun(f);
            if (n.status !== 0) {
                if (isReal) harness(`node failed on ${row.id} (real runtime): ${n.timedOut ? "ETIMEDOUT" : n.stderr}`);
                out.set(row.id, `<crash/timeout: ${n.timedOut ? "ETIMEDOUT" : (n.stderr || "").split("\n").find((l) => /Error/.test(l))}>`);
                continue;
            }
            out.set(row.id, n.stdout.replace(/\r?\n$/, ""));
        }
    };
    await Promise.all([worker(), worker(), worker(), worker()]);
    return out;
}

const REAL = path.join(ROOT, "runtime", "src");
function mutant(name, file, anchor, replacement) {
    const dir = path.join(scratch(`j2a-${name}-`), name);
    cpSync(REAL, dir, { recursive: true, filter: (s) => !/\.test\.|\.map$/.test(s) });
    const f = path.join(dir, file);
    const src = readFileSync(f, "utf8");
    if (src.split(anchor).length !== 2) harness(`mutant ${name}: anchor not found exactly once in runtime/src/${file}`);
    writeFileSync(f, src.replace(anchor, replacement), "utf8");
    return dir;
}

const MUTANTS = [
    {   // M1: the pre-fix naive running sum (#551)
        name: "fsum_naive", file: "stdlib/math.js",
        anchor: "export function fsum(iterable) {",
        repl: "export function fsum(iterable) {\n    { let s = 0; for (const x of iterable) s += __d(x); return __pyF(s); }", // (r4: math.js's argument authority is __d)
        mustCatch: ["j2a_fsum_tenth_x10", "j2a_fsum_cancel_tiny", "j2a_fsum_inf_minus_inf", "j2a_fsum_overflow", "j2a_fsum_halfeven_up"],
    },
    {   // M2: no half-even correction across partials (#551)
        name: "fsum_no_halfeven", file: "stdlib/math.js",
        anchor: "if (y === x - hi) hi = x;", repl: "/* mutant: no half-even */",
        mustCatch: ["j2a_fsum_halfeven_tie"],
    },
    {   // M3: the bound without the empty-source guard (#595: `[] * 2**62` loops forever)
        name: "rep_no_empty", file: "operators.js",
        anchor: "if (n <= 0 || s.length === 0) return 0;\n    if (kind === undefined)", repl: "if (n <= 0) return 0;\n    if (s.length === 0) return n;\n    if (kind === undefined)",
        mustCatch: ["j2a_rep_empty_list", "j2a_rep_empty_tuple", "j2a_rep_imul_empty"],
    },
    {   // M4: the ssize classification on the UTF-16 length, and no OverflowError kind (#595)
        name: "rep_one_kind", file: "operators.js",
        anchor: "if (kind === \"str\") { plen = 0; for (const _ of s) plen++; }", repl: "if (false) { plen = 0; }",
        mustCatch: ["j2a_rep_str_astral"],
    },
    {   // M5: every out-of-range repeat a MemoryError (no str/bytes OverflowError rows)
        name: "rep_all_memory", file: "operators.js",
        anchor: "if (total > 9223372036854775807n) {", repl: "if (false) {",
        mustCatch: ["j2a_rep_str2_big", "j2a_rep_bytes2_big", "j2a_rep_str_astral2"],
    },
    {   // M6 (#530): `str.maketrans` absent from the str TYPE object (the pre-fix surface)
        name: "type_no_maketrans", file: "runtime.js",
        anchor: "__pyTypeStr.maketrans = __pyStaticmeth(function maketrans(...a) {", repl: "__pyTypeStr.__mutant_maketrans = __pyStaticmeth(function maketrans(...a) {",
        mustCatch: ["j2a530_has_str", "j2a530_maketrans_value", "j2a530_maketrans_alias"],
    },
    {   // M7 (#530): no attribute-kind table (no method / data descriptors on the builtin type objects)
        name: "type_no_surface", file: "runtime.js", // (r3: THE generated table emptied)
        anchor: "function __pyTypeAttrTable() { return __pyTypeAttrTable.t ??= {", repl: "function __pyTypeAttrTable() { return __pyTypeAttrTable.t ??= {}; }\nfunction __pyTypeAttrTableMutant() { return {",
        mustCatch: ["j2a530_has_bytes", "j2a530_has_range", "j2a530_bytes_hex_unbound", "j2a530_r2_codex_callable"],
    },
    {   // M8 (#530): float.fromhex rounding a half UP instead of half to even
        name: "fromhex_half_up", file: "runtime.js",
        anchor: "if ((digit & (3 * halfEps - 1)) !== 0 ||", repl: "if (true ||",
        mustCatch: ["j2a530_fromhex_12", "j2a530_fromhex_15"],
    },
    {   // M9 (#530): float.from_number / fsum parsing a str like float() (CPython refuses it)
        name: "from_number_parses_str", file: "runtime.js",
        anchor: "export function __pyAsDouble(x) {", repl: "export function __pyAsDouble(x) {\n    if (typeof x === \"string\") return Number(x);",
        mustCatch: ["j2a530_float_from_number_str", "j2a_fsum_r2_str_only", "j2a_fsum_float_str_err"],
    },
    // ---- round 2 (Codex r1): one mutant per fix class --------------------------------------------
    {   // R1 (#551): `for…of` over the input (closes a generator on an error; the round-1 form)
        name: "fsum_for_of", file: "stdlib/math.js",
        anchor: "for (let k = 0; ; k++) {\n        let item;\n        if (plain) { if (k >= iterable.length) break; item = iterable[k]; }\n        else { item = pyNext(it, END); if (item === END) break; }", repl: "for (const item of iterable) {",
        mustCatch: ["j2a_fsum_r2_gen_overflow_open", "j2a_fsum_r2_gen_typeerror_open"],
    },
    {   // R2 (#551): items coerced with Number() (the round-1 `__n` class: nan for a str / an object)
        name: "fsum_number_coerce", file: "stdlib/math.js",
        anchor: "let x = __pyAsDouble(item);", repl: "let x = Number(item);",
        mustCatch: ["j2a_fsum_r2_float_dunder", "j2a_fsum_r2_str_only", "j2a_fsum_r2_none"],
    },
    {   // R3: a `__float__` result not checked to be a float (`3` accepted as 3.0)
        name: "asdouble_float_result_unchecked", file: "runtime.js",
        anchor: "throw new TypeError_(`${__pyTypeName(x)}.__float__ returned non-float (type ${__pyTypeName(r)})`);", repl: "return Number(r);",
        mustCatch: ["j2a530_r2_fn_float_returns_int", "j2a_fsum_r2_float_returns_int"],
    },
    {   // R4: an `__index__` result not checked to be an int (`3.5` accepted)
        name: "asdouble_index_result_unchecked", file: "operators.js", // (r3: THE PyNumber_Index check)
        anchor: "        throw new TypeError_(`__index__ returned non-int (type ${__pyTypeName(r)})`);\n    }\n    throw new TypeError_(`'${__pyTypeName(v)}' object cannot be interpreted as an integer`);",
        repl: "        return Number(r);\n    }\n    throw new TypeError_(`'${__pyTypeName(v)}' object cannot be interpreted as an integer`);",
        mustCatch: ["j2a530_r2_fn_index_returns_float", "j2a_fsum_r2_index_returns_float"],
    },
    {   // R5: an int subclass unboxed first (its own `__float__` override bypassed)
        name: "asdouble_unbox_first", file: "runtime.js",
        anchor: "export function __pyAsDouble(x) {\n    const t = typeof x;", repl: "export function __pyAsDouble(x) {\n    x = __pyUnbox(x);\n    const t = typeof x;",
        mustCatch: ["j2a530_r2_fn_int_sub_override", "j2a_fsum_r2_int_sub_override"],
    },
    {   // R6: float.fromhex clamping the exponent BEFORE the fraction's compensation (the round-1 form)
        name: "fromhex_clamp_first", file: "runtime.js",
        anchor: "let e = exp - 4 * fdigits;", repl: "let e = Math.max(-1e7, Math.min(1e7, exp)) - 4 * fdigits;",
        mustCatch: ["j2a530_r2_fromhex_00"],
    },
    {   // R7: float.fromhex accepting an exact str only (a str subclass refused)
        name: "fromhex_exact_str", file: "runtime.js",
        anchor: "const s = __pyStrData(str);", repl: "const s = typeof str === \"string\" ? str : undefined;",
        mustCatch: ["j2a530_r2_fromhex_str_sub"],
    },
    {   // R8: data descriptors as callable unbound getters (the round-1 form)
        name: "data_descr_callable", file: "runtime.js",
        anchor: "d = how === \"mb\" ? new __PyMemberDescr(kind, name) : new __PyGetsetDescr(kind, name);",
        repl: "d = function (self) { return pyGetattr(self, name); };",
        mustCatch: ["j2a530_r2_codex_callable", "j2a530_r2_data_not_callable"],
    },
    {   // R9: a descriptor built per read (no per-type cache: identity lost, an allocation per lookup)
        name: "descr_per_read", file: "runtime.js",
        anchor: "        c.set(key, d);\n", repl: "",
        // (r3: the METHOD-descriptor cache is __pyTypeMd's -- mutant md_per_read; this one is the data descriptors')
        // (a builtin TYPE object's reads are cached per name, so the type's own identity row stays green; the
        // subclass reads -- `S.real is int.real` -- reach the per-read descriptor)
        mustCatch: ["j2a530_r2_sub_data", "j2a_r3_attr_int_real", "j2a_r3_attr_int_numerator"],
    },
    {   // R10: classmethods as plain type-only slots (one identity, unreachable through an instance)
        name: "classmeth_plain_slot", file: "runtime.js",
        anchor: "    return __pyBoundStamp(m, impl, C);", // (r3: the round-1 form -- ONE object per (owner, name))
        repl: "    const one = __pyCmValue.one ??= new Map(), k = owner + \".\" + name;\n    if (!one.has(k)) one.set(k, __pyBoundStamp(m, impl, C));\n    return one.get(k);",
        mustCatch: ["j2a530_r2_codex_hasattr_identity", "j2a530_r2_classmeth_identity"],
    },
    {   // R11: no classmethod / staticmethod through an instance of a builtin
        name: "classmeth_no_instance", file: "runtime.js",
        anchor: "    if (!__pyTypeClassAttrNames().has(name)) return undefined;\n    const T = pyType(obj);", repl: "    return undefined;\n    const T = pyType(obj);", // (r4: THE instance rule, __pyInstClassAttr)
        mustCatch: ["j2a530_r2_classmeth_instance", "j2a530_r2_classmeth_instance_call"],
    },
    {   // R12: the classmethod / descriptor names outside THE builtin-name authority (a later mixin wins)
        name: "mro_names_protocol_only", file: "classes.js",
        anchor: "for (const n of __pySubMroNames(bk)) finalized.add(n);", repl: "for (const n of __pySubBuiltinNames(bk)) finalized.add(n);",
        mustCatch: ["j2a530_r2_mro_float_mixin", "j2a530_r2_mro_bytes_mixin"],
    },
    {   // R13: no complex arm in the subclass classmethods (`C.from_number` missing)
        name: "complex_sub_no_from_number", file: "runtime.js",
        anchor: "        case \"complex\": // #530 r2: complex.from_number on a subclass builds the subclass", repl: "        case \"complex_mutant\":",
        mustCatch: ["j2a530_r2_complex_sub_from_number"],
    },
    {   // R14 (#595): bytearray bounded by the LIST element ceiling (the round-1 form)
        name: "rep_bytearray_list_cap", file: "operators.js",
        anchor: "kind === \"list\" ? __REP_CAP_LIST", repl: "kind === \"list\" || kind === \"bytearray\" ? __REP_CAP_LIST",
        mustCatch: ["j2a_rep_r2_bytearray_2_27", "j2a_rep_r2_bytearray_2_27_r", "j2a_rep_r2_bytearray_imul_2_27"],
    },
    {   // R15 (#595): the count without the index protocol (the round-1 form)
        name: "rep_no_index", file: "operators.js",
        anchor: "if (n !== null || v === null || typeof v !== \"object\" || !__pyIndexCheck(v)) return n;", repl: "if (true) return n;",
        mustCatch: ["j2a_rep_r2_list_index", "j2a_rep_r2_list_index_r", "j2a_rep_r2_imul_list_index", "j2a_rep_r2_bytearray_index"],
    },
    // ---- round 3: one mutant per ROOT change, and one per Codex r2 witness class -------------------
    {   // X1 (root 1): a conversion authority that FALLS THROUGH on a None slot (`__float__ = None` skipped)
        name: "slot_none_falls_through", file: "runtime.js",
        anchor: "    if (p === null) return undefined;\n    return p[name];", repl: "    if (p === null) return undefined;\n    return typeof p[name] === \"function\" ? p[name] : undefined;",
        mustCatch: ["j2a_r3_w_r2_01_float_none_no_index_fallback", "j2a_r3_conv_object_f_none_idx", "j2a_r3_conv_object_i_none", "j2a_r3_conv_object_c_none"],
    },
    {   // X2 (root 2): a table read that IGNORES the kind (every name a method descriptor)
        name: "table_ignores_kind", file: "runtime.js",
        anchor: "    if (how === \"cm\") return __pyCmValue(C, owner, name);\n    if (how === \"gs\" || how === \"mb\") return __pyTypeDescr(owner, name, how);\n    return __pyTypeMd(owner, name, how);",
        repl: "    return __pyTypeMd(owner, name, \"md\");",
        // (a data name has no method twin -- the mutant falls back to the installed accessor -- so the
        // rows it turns RED are the descriptor __get__ / classmethod-binding ones)
        mustCatch: ["j2a530_r2_data_get", "j2a530_r2_data_call_refused", "j2a_r3_attr_bytes_fromhex"],
    },
    {   // X3 (root 2): super() BYPASSING the table (the r2 protocol-name-only authority)
        name: "super_bypasses_table", file: "classes.js",
        anchor: "const tv = __pySuperTableAttr(bk, prop, inst, ctor);", repl: "const tv = undefined;",
        mustCatch: ["j2a_r3_w_r2_07_super_fromhex", "j2a_r3_attr_int_real", "j2a_r3_attr_float_fromhex"],
    },
    {   // X4 (r2 #2): complex.from_number PARSING a str subclass (instead of its numeric protocols)
        name: "complex_from_number_parses", file: "operators.js",
        anchor: "export function __pyComplexFromNumber(x) {", repl: "export function __pyComplexFromNumber(x) {\n    if (__pyStrData(x) !== undefined) return __pyComplexFromStr(__pyStrData(x));",
        mustCatch: ["j2a_r3_w_r2_02_complex_from_number_str_sub", "j2a_r3_conv_str_f_float"],
    },
    {   // X5 (r2 #3): a float-SUBCLASS `__float__` result rejected (the r2 complex arm)
        name: "float_sub_result_rejected", file: "runtime.js",
        anchor: "        || (typeof r === \"object\" && r[__PY_SUBKIND] === \"float\"))) return Number(__pyUnbox(r));",
        repl: "        )) return Number(__pyUnbox(r));",
        mustCatch: ["j2a_r3_w_r2_03_complex_float_sub_result", "j2a_r3_conv_object_f_fsub"],
    },
    {   // X6 (r2 #4): a data descriptor's __get__ by ordinary attribute lookup (a shadowing class attribute wins)
        name: "descr_ordinary_lookup", file: "runtime.js",
        anchor: "        return __pyDescrStorage(this.__pykind, this.__name__, obj);", repl: "        return pyGetattr(obj, this.__name__);",
        mustCatch: ["j2a_r3_w_r2_04_data_descr_storage", "j2a_r3_attr_float_real", "j2a_r3_attr_int_numerator"],
    },
    {   // X7 (r2 #5): a classmethod read WITHOUT the bound-method stamp (two reads compare unequal)
        name: "classmeth_unstamped", file: "runtime.js",
        anchor: "    return __pyBoundStamp(m, impl, C);", repl: "    return m;",
        mustCatch: ["j2a_r3_w_r2_05_bytes_fromhex_eq", "j2a_r3_attr_float_fromhex", "j2a_r3_attr_dict_fromkeys"],
    },
    {   // X8 (r2 #6): dir() of a builtin type WITHOUT the table names
        name: "dir_no_table", file: "runtime.js",
        anchor: "        if (__pyClassBuiltinKind(x) !== null) for (const k of Object.keys(__pyTypeAttrTable()[x.__name__])) names.add(k);", repl: "",
        mustCatch: ["j2a_r3_w_r2_06_dir_classmethods", "j2a_r3_attr_float_from_number", "j2a_r3_attr_range_step"],
    },
    {   // X9 (r2 should-fix #2): the size classified on the ROUNDED count (2**63-1 -> 2**63: OverflowError)
        name: "rep_rounded_count", file: "operators.js",
        anchor: ": raw !== null && typeof raw === \"object\" && typeof __repCount.x === \"bigint\" ? __repCount.x : BigInt(n);", repl: ": BigInt(n);",
        mustCatch: ["j2a_r3_w_r2_s2_ssize_memoryerror", "j2a_r3_rep_ssize_str"],
    },
    {   // X10 (r2 should-fix #1): a complex / float SUBCLASS never a count (the r2 brand exclusion)
        name: "rep_excludes_complex_float", file: "operators.js",
        anchor: "if (n !== null || v === null || typeof v !== \"object\" || !__pyIndexCheck(v)) return n;",
        repl: "if (n !== null || v === null || typeof v !== \"object\" || v.__pycomplex__ === true || v[__PY_SUBKIND] === \"float\" || !__pyIndexCheck(v)) return n;",
        mustCatch: ["j2a_r3_w_r2_s1_complex_sub_count", "j2a_r3_rep_list", "j2a_r3_rep_tuple"],
    },
    {   // X11: PyComplex's dunders answering `undefined` for a foreign operand (`[1] * 1j` a silent None)
        name: "complex_dunder_undefined", file: "operators.js",
        anchor: "    __rmul__(o) { const c = __toComplex(o); return c ? new PyComplex(c.real * this.real - c.imag * this.imag, c.real * this.imag + c.imag * this.real) : __pyNotImplemented; }",
        repl: "    __rmul__(o) { const c = __toComplex(o); return c ? new PyComplex(c.real * this.real - c.imag * this.imag, c.real * this.imag + c.imag * this.real) : undefined; }",
        mustCatch: ["j2a_r3_conv_complex_none", "j2a_r3_conv_complex_f_float"],
    },
    {   // X12 (root 2): the MRO precedence ignored (a class before the builtin never wins)
        name: "mro_precedence_ignored", file: "runtime.js",
        anchor: "        if (__pyClassOwnsName(B, name)) return B === C ? undefined : B;", repl: "",
        mustCatch: ["j2a_r3_attr_float_fromhex", "j2a_r3_attr_str_maketrans"],
    },
    {   // X13 (root 2): one method-descriptor object per READ (no cache: `S.hex is bytes.hex` lost)
        name: "md_per_read", file: "runtime.js",
        anchor: "    if (how === \"md\") __pyMethDescrProtocol(f, owner, name);\n    c.set(key, f);\n    return f;\n}", repl: "    if (how === \"md\") __pyMethDescrProtocol(f, owner, name);\n    return f;\n}",
        mustCatch: ["j2a_r3_attr_bytes_hex", "j2a_r3_attr_bytes_decode", "j2a_r3_attr_bytearray_resize"],
    },
    // ---- round 4 (Codex r3): one mutant per ROOT -----------------------------------------------------
    {   // Y1 (r3 B1, regression): an explicit base asks the slots first (the r3 form)
        name: "int_base_slots_first", file: "operators.js",
        anchor: "&& (base !== undefined || (__pyTypeSlot(x, \"__int__\") === undefined && !__pyIndexCheck(x)))) x = __pyStrData(x);",
        repl: "&& (__pyTypeSlot(x, \"__int__\") === undefined && !__pyIndexCheck(x))) x = __pyStrData(x);",
        mustCatch: ["j2a_r4_w_b1_int_str_sub_explicit_base", "j2a_r4_w_b1_sibling_base0"],
    },
    {   // Y2 (r3 B2, regression): the dir() shortcut ignoring a value's own names (struct-sequence fields hidden)
        name: "dir_ignores_struct_seq", file: "runtime.js",
        anchor: "                    if (!__DIR_NOISE.has(k) && !/^(0|[1-9][0-9]*)$/.test(k) && !k.startsWith(\"__py\")) own.add(k);", repl: "",
        mustCatch: ["j2a_r4_w_b2_dir_struct_seq", "j2a_r4_dir_int_info"],
    },
    {   // Y3 (r3 B3): a builtin-subclass instance's classmethod bound to the INSTANCE (the r3 forwarder)
        name: "cm_instance_forwarder_bound", file: "runtime.js",
        anchor: "        if (v.__pyclsfwd__ === true) {\n            const tv = __pyInstClassAttr(obj, name);", repl: "        if (false) {\n            const tv = __pyInstClassAttr(obj, name);",
        mustCatch: ["j2a_r4_w_b3_classmethod_sub_instance", "j2a_r4_descr_float_fromhex", "j2a_r4_descr_bytes_maketrans"],
    },
    {   // Y4 (r3 B3): a super() value re-bound to the proxy
        name: "super_value_rebound", file: "runtime.js",
        anchor: "        if (obj[__PY_SUPER] === true) return v;\n", repl: "",
        mustCatch: ["j2a_r4_w_b3_classmethod_super", "j2a_r4_descr_float_fromhex", "j2a_r4_descr_int_from_bytes"],
    },
    {   // Y5 (r3 B4): a method descriptor WITHOUT __get__ (and so without class-body binding)
        name: "md_no_get", file: "runtime.js",
        anchor: "function __pyMethDescrProtocol(f, owner, name) {", repl: "function __pyMethDescrProtocol(f, owner, name) {\n    return;",
        mustCatch: ["j2a_r4_w_b4_method_descr_class_body", "j2a_r4_w_b4_method_descr_get", "j2a_r4_descr_bytes_hex", "j2a_r4_descr_list_append", "j2a_r4_descr_range_count"],
    },
    {   // Y6 (r3 B5 / identity): an exact float RE-BOXED by the conversion authority
        name: "rebox_exact_float", file: "runtime.js",
        anchor: "export function __pyIsExactFloat(r) {", repl: "export function __pyIsExactFloat(r) {\n    return false;",
        mustCatch: ["j2a_r4_w_b5_from_number_identity", "j2a_r4_id_float_from_number_exact", "j2a_r4_id_float_slot_exact_result"],
    },
    {   // Y7 (r3 B5 / identity): an exact complex RE-BOXED by complex() / complex.from_number
        name: "rebox_exact_complex", file: "runtime.js",
        anchor: "export function __pyIsExactComplex(r) {", repl: "export function __pyIsExactComplex(r) {\n    return false;",
        mustCatch: ["j2a_r4_w_b5_from_number_identity", "j2a_r4_id_complex_exact", "j2a_r4_id_complex_from_number_exact"],
    },
    {   // Y8 (r3 B6 / identity): a data descriptor's __get__ re-boxing an exact float
        name: "descr_rebox_float", file: "runtime.js",
        anchor: "            if (typeof x === \"number\" || (x.__pyfloat__ === true && x.__pysub__ === undefined)) return x;",
        repl: "            if (typeof x === \"number\") return x;",
        mustCatch: ["j2a_r4_w_b6_data_descr_identity", "j2a_r4_id_float_real_get"],
    },
    {   // Y9 (r3 B7): float.fromhex dropping the NaN sign
        name: "nan_sign_fromhex", file: "runtime.js",
        anchor: "x = neg ? -NaN : NaN; }", repl: "x = NaN; }",
        mustCatch: ["j2a_r4_w_b7_fromhex_neg_nan", "j2a_r4_nan_mnan_4"],
    },
    {   // Y10 (r3 B7 sibling): float() of a str dropping the NaN sign
        name: "nan_sign_float_parse", file: "operators.js",
        anchor: "if (m[2].toLowerCase() === \"nan\") return m[1] === \"-\" ? -NaN : NaN;", repl: "if (m[2].toLowerCase() === \"nan\") return NaN;",
        mustCatch: ["j2a_r4_w_b7_sibling_float_neg_nan", "j2a_r4_nan_mnan_4", "j2a_r4_nan_mNaN_4"],
    },
    {   // Y11: a data descriptor's __set__ accepting the store (no readonly refusal)
        name: "data_descr_writable", file: "runtime.js",
        anchor: "    __set__(obj, _v) { __pyDataDescrReadonly(this, obj); }", repl: "    __set__(obj, _v) { return null; }",
        mustCatch: ["j2a_r4_descr_float_real", "j2a_r4_descr_range_start", "j2a_r4_descr_complex_imag"],
    },
    {   // Y12 (r3 SHOULD-FIX): math's double arguments coerced with Number() (the main / r3 `__n` class)
        name: "math_arg_number_coerce", file: "stdlib/math.js",
        anchor: "const __d = (x) => (typeof x === \"number\" ? x : __pyAsDouble(x));", repl: "const __d = (x) => Number(__pyUnbox(x));",
        mustCatch: ["j2a_r4_w_sf_math_fabs_float_slot", "j2a_r4_marg_fabs_X", "j2a_r4_marg_sqrt_str", "j2a_r4_marg2_atan2_XI"],
    },
    {   // Y13 (SHOULD-FIX sibling): random's local copy of the protocol (an instance `__float__` only)
        name: "random_arg_local_copy", file: "stdlib/random.js",
        anchor: "    return typeof x === \"number\" ? x : __pyAsDouble(x);", repl: "    return typeof x === \"number\" ? x : typeof x.__float__ === \"function\" ? Number(x.__float__()) : Number(x);",
        mustCatch: ["j2a_r4_rarg_index_only"],
    },
    {   // Y14 (SHOULD-FIX sibling): cmath accepting numbers only (no __complex__ / __float__ / __index__)
        name: "cmath_numbers_only", file: "stdlib/cmath.js",
        anchor: "    return __pyComplexFromNumber(z);", repl: "    { const e = new Error(\"must be a number\"); e.name = \"TypeError\"; throw e; }",
        mustCatch: ["j2a_r4_carg_X", "j2a_r4_carg_XC", "j2a_r4_carg_str"],
    },
    {   // Y15 (SHOULD-FIX sibling): math.floor / ceil / trunc ignoring the type's rounding dunders
        name: "math_round_no_dunder", file: "stdlib/math.js",
        anchor: "    if (m !== undefined) return __pySlotCall(x, m);\n    if (dunder === \"__trunc__\")", repl: "    if (dunder === \"__trunc__\")",
        mustCatch: ["j2a_r4_marg_round_dunders"],
    },
    {   // Y16 (perf NIT): the one-check str repetition path without its result-size check
        name: "rep_fastpath_unbounded", file: "operators.js",
        anchor: "Number.isSafeInteger(raw)\n                && (aSeq ? a : b).length * raw <= __REP_CAP_STR)", repl: "Number.isSafeInteger(raw))",
        mustCatch: ["j2a_r4_w_nit_rep_safe_int_past_cap", "j2a_r4_w_nit_rep_safe_int_past_cap_r"],
    },
    // ---- round 5 (Fable r4): one mutant per ROOT ---------------------------------------------------------
    {   // Z1 (r4 SHOULD-FIX): float's unbound call takes an unboxed integral Number (an int) as a float
        name: "float_unbound_takes_int", file: "runtime.js",
        anchor: "    if (kind === \"float\" ? !__pyDescrApplies(\"float\", self) : !__pySubIsKind(kind, self)) {",
        repl: "    if (!__pySubIsKind(kind, self)) {",
        // (bool / an int subclass were already refused by the kind check: only the unboxed integral Number is this root)
        mustCatch: ["j2a_r5_unbound_float_sib0", "j2a_r5_slotwrap_md_siblings"],
    },
    {   // Z2 (r5 sweep): a method-twin md object without the receiver check
        name: "md_twin_no_recv_check", file: "runtime.js",
        anchor: "                if (self === undefined || (T !== null && !__pyIsOfBuiltin(self, T))) {",
        repl: "                if (self === undefined) {",
        mustCatch: ["j2a_r5_unbound_range_sib0", "j2a_r5_unbound_range_sib1", "j2a_r5_unbound_range_sib2", "j2a_r5_unbound_range_sib3"],
    },
    {   // Z3 (r4 SHOULD-FIX): cmath's interop arm on the (real, imag) shape
        name: "cmath_complex_shape", file: "stdlib/cmath.js",
        anchor: "    if (z !== null && typeof z === \"object\" && z.__pycomplex__ === true) {",
        repl: "    if (z !== null && typeof z === \"object\" && typeof z.real === \"number\" && typeof z.imag === \"number\") {",
        mustCatch: ["j2a_r5_cshape_P", "j2a_r5_cshape_PF"],
    },
    {   // Z4 (r4 SHOULD-FIX sibling): the binary complex dunders' interop arm on the (real, imag) shape
        name: "dunder_complex_shape", file: "operators.js",
        anchor: "    if (o !== null && typeof o === \"object\" && o.__pycomplex__ === true) return new PyComplex(o.real, o.imag);",
        repl: "    if (o !== null && typeof o === \"object\" && typeof o.real === \"number\" && typeof o.imag === \"number\") return new PyComplex(o.real, o.imag);",
        mustCatch: ["j2a_r5_cshape_P", "j2a_r5_cshape_PF", "j2a_r5_cshape_PC"],
    },
    {   // Z5 (r4 NIT, identity twin): `+x` returning a float SUBCLASS receiver itself
        name: "pos_returns_float_sub", file: "operators.js",
        anchor: "    if (a != null && a.__pyfloat__ === true) return a; // J2a r4",
        repl: "    if (a != null && (a.__pyfloat__ === true || a[__PY_SUBKIND] === \"float\")) return a; // J2a r4",
        mustCatch: ["j2a_r5_id_float_pos"],
    },
    {   // Z6 (r4 NIT, math-argument axis): an int subclass's STORAGE taken before its `__float__` slot
        name: "asdouble_int_sub_storage_first", file: "runtime.js",
        anchor: "        if (t === \"object\" && x[__PY_SUBKIND] === \"float\") return Number(__pyUnbox(x));\n        const f = __pyTypeSlot(x, \"__float__\");",
        repl: "        if (t === \"object\" && (x[__PY_SUBKIND] === \"float\" || x[__PY_SUBKIND] === \"int\")) return Number(__pyUnbox(x));\n        const f = __pyTypeSlot(x, \"__float__\");",
        mustCatch: ["j2a_r5_marg_I2"],
    },
    {   // Z7 (r5 sibling): the complex dunders ignoring a float / int subclass operand (NotImplemented -> TypeError)
        name: "complex_coerce_no_subclass", file: "operators.js",
        anchor: "    if (o !== null && typeof o === \"object\" && (o[__PY_SUBKIND] === \"float\" || o[__PY_SUBKIND] === \"int\")) {",
        repl: "    if (false) {",
        mustCatch: ["j2a_r5_cnum_sub"],
    },
    {   // Z8 (r5 sibling): an int past the double range taken as inf by the complex dunders
        name: "complex_coerce_long_inf", file: "operators.js",
        anchor: "    if (d === Infinity || d === -Infinity) throw new OverflowError(\"int too large to convert to float\");\n    return d;\n}\nfunction __toComplex(o) {",
        repl: "    return d;\n}\nfunction __toComplex(o) {",
        mustCatch: ["j2a_r5_cnum_long"],
    },
    {   // Z9 (r5 sweep): the arity backstop sending a builtin TYPE OBJECT receiver to the twin's foreign arm
        name: "meth_arity_type_object_foreign", file: "runtime.js",
        anchor: "    if (typeof recv === \"function\" && recv.__pytype__ === true) return pyBoundMethod(recv, name)(...args);\n",
        repl: "",
        mustCatch: ["j2a_r5_unbound_dict_valid"],
    },
];

const want = new Map(ROWS.map((r) => [r.id, cpython(r)]));
const real = await runAll(REAL, true);
let ok = true;
for (const r of ROWS) {
    if (real.get(r.id) !== want.get(r.id)) {
        ok = false;
        console.log(`  REAL != CPython ${r.id}: cpython=${JSON.stringify(want.get(r.id))} pythscribe=${JSON.stringify(real.get(r.id))}`);
    }
}
console.log(`[j2a-control] real==CPython on ${ROWS.filter((r) => real.get(r.id) === want.get(r.id)).length}/${ROWS.length}`);
// The inline lowering (`pyths run`: emit.rs PY_ARITH_JS's pyMul + __repBound mirror, the extracted pyIMul)
// must equal CPython on every row too.
let inlineOk = 0;
for (const row of ROWS) {
    const ps = path.join(OUT, `${row.id}.ps`);
    const n = spawnSync(PYTHS, ["run", ps], { encoding: "utf8", timeout: NODE_TIMEOUT_MS, env: { ...process.env, PYTHS_NO_CACHE: "1" } });
    if (n.status !== 0) harness(`pyths run failed on ${row.id}: ${n.error ? n.error.code : n.stderr}`);
    const got = n.stdout.replace(/\r?\n$/, "");
    if (got === want.get(row.id)) inlineOk++;
    else { ok = false; console.log(`  INLINE != CPython ${row.id}: cpython=${JSON.stringify(want.get(row.id))} pyths-run=${JSON.stringify(got)}`); }
}
console.log(`[j2a-control] inline (pyths run)==CPython on ${inlineOk}/${ROWS.length}`);
for (const m of MUTANTS) {
    const got = await runAll(mutant(m.name, m.file, m.anchor, m.repl), false);
    const caught = ROWS.filter((r) => got.get(r.id) !== want.get(r.id)).map((r) => r.id);
    for (const id of m.mustCatch) {
        if (!caught.includes(id)) { ok = false; console.log(`  CONTROL GREEN (must be RED): ${m.name} ${id} mutant=${JSON.stringify(got.get(id))}`); }
    }
    console.log(`[j2a-control] mutant ${m.name}: RED on ${caught.length}/${ROWS.length} (${caught.slice(0, 8).join(", ")}${caught.length > 8 ? ", ..." : ""})`);
}
console.log(ok ? "[j2a-control] PASS" : "[j2a-control] FAIL");
process.exit(ok ? 0 : 1);
