use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;

use crate::abi;
use crate::types::WasmType;
use crate::WasmExportInfo;

/// Runtime target for the generated bridge / glue code.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BridgeTarget {
    /// Browser (default). Uses `WebAssembly.compileStreaming(fetch(url))` with `arrayBuffer` fallback.
    Browser,
    /// Cloudflare Workers. WASM bytes are embedded as base64 in the JS module
    /// (Workers cannot fetch sibling files at runtime). Includes a default
    /// `fetch` handler that exposes the compiled functions via JSON URL params.
    CloudflareWorkers,
    /// Node.js with WASI. Uses `node:wasi` to load `wasi_snapshot_preview1` imports.
    Wasi,
    /// Deno. Uses `Deno.readFile()` and top-level await for instantiation.
    Deno,
}

impl BridgeTarget {
    // clippy: public inherent `from_str` is part of the bridge API; renaming would break callers
    #[allow(clippy::should_implement_trait)]
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "js+wasm" | "browser" => Self::Browser,
            "wasm-edge" | "cloudflare" | "workers" => Self::CloudflareWorkers,
            "wasi" => Self::Wasi,
            "deno" => Self::Deno,
            _ => return None,
        })
    }
}

/// Map a math.* function name to the JavaScript expression that supplies it
/// to the WASM `math` import namespace.
///
/// All values listed here must accept f64 args and return f64 (matching the
/// signature emit.rs declares for the import).
fn math_import_js(name: &str) -> Option<&'static str> {
    Some(match name {
        "pow" => "Math.pow",
        "sqrt" => "Math.sqrt",
        "sin" => "Math.sin",
        "cos" => "Math.cos",
        "tan" => "Math.tan",
        "asin" => "Math.asin",
        "acos" => "Math.acos",
        "atan" => "Math.atan",
        "atan2" => "Math.atan2",
        "log" => "Math.log",
        "log2" => "Math.log2",
        "log10" => "Math.log10",
        "exp" => "Math.exp",
        "ceil" => "Math.ceil",
        "floor" => "Math.floor",
        "fabs" => "Math.abs",
        _ => return None,
    })
}

// ── SECURITY: source-derived text serializers (Codex-Security scan 2026-08-12) ──
//
// The bridge interpolates two classes of source/output-derived text into the
// emitted JS: the artifact filename (findings #4 — into a `new URL('...')`
// string) and WASM function parameter names (finding #13 — into JS binding
// positions). Route both through these encoders so a hostile filename or a
// reserved-word parameter cannot break out of its syntactic context. Mirrors
// the codegen_js `escape_js_string` / `sanitize_ident` "one safe API" — the
// crate boundary forces a local copy; keep the two in sync.

/// Escape a string for inclusion in a JS **single-quoted** literal (the form
/// the WASM loaders use for `new URL('<file>', import.meta.url)`). Every
/// character that could terminate the literal, inject a line terminator, or
/// smuggle a control code is escaped, so the argument stays exactly one string.
fn escape_js_single_quoted(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\'' => out.push_str("\\'"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{2028}' => out.push_str("\\u2028"),
            '\u{2029}' => out.push_str("\\u2029"),
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out
}

/// Wrap a filename in a single-quoted JS string literal with escapes applied.
fn js_single_quoted(s: &str) -> String {
    format!("'{}'", escape_js_single_quoted(s))
}

/// Sanitize a WASM parameter name -- and the exported wrapper's own NAME -- for a JS
/// **binding** position. A reserved word gets a deterministic `$` suffix; because the mapping is
/// a pure function of the name, the declaration and every reference in the wrapper rename
/// identically. The Python names are preserved verbatim in `__pyparams__` (used by the runtime
/// for keyword-argument binding), so the external contract is unchanged — only the local JS
/// binding is renamed.
///
/// #jsrt r2 (B2): THE rule is `pyths_syntax::js_reserved::escape_js_reserved`, shared with
/// codegen_js's `reserved::export_name`. The glue's `export { <n> as __pyx$<n> }` and the compiled
/// module's `import { __pyx$<n> as ... }` are both `<n> = escape_js_reserved(python_name)`, so
/// they agree by construction (a routed `def pyMax` is `__pyx$pyMax` on both sides; the module's
/// LOCAL `pyMax$` is its private business). No hand-mirrored word list remains here.
fn sanitize_js_param(name: &str) -> String {
    pyths_syntax::js_reserved::escape_js_reserved(name).into_owned()
}

/// the ONE creation stamp (byte-identical to `runtime/src/runtime.js`'s `<pyths-made-stamp>` block,
/// which a repository check compares): the glue marks the export wrappers it creates, so the runtime's
/// ownership authority (`__pyMade`) owns them by creation; shared through the same global symbol.
const GLUE_STAMP_JS: &str = r#"const __PY_STAMP_glue = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
    // one stamp class per allocation family: list and tuple displays (L), the runtime's other arrays (A), dict displays
    // (D), compiled-class instances (I), every other runtime value (S). A class's field initializer has one inline cache, so a family's cache sees only the
    // object shapes of its own sites; `has` reads all four names (brand checks: no code of the value runs). A writer
    // never tests before it writes a value it allocated (a brand check that misses is the slow path of its cache).
    class B { constructor(o) { return o; } }
    class L extends B { #l; static has(o) { return #l in o; } }
    class A extends B { #a; static has(o) { return #a in o; } }
    class D extends B { #d; static has(o) { return #d in o; } }
    class I extends B { #i; static has(o) { return #i in o; } }
    class S extends B { #made; static has(o) { return #made in o; } }
    const spare = new WeakSet(), floats = [];
    // (a runtime float box carries its class's own brand, installed by its construction: each loaded copy registers its
    // brand test here. No answer is remembered: the memo below answers a repeated question about an unstamped object)
    const isFloat = (o) => { for (let i = 0; i < floats.length; i++) if (floats[i](o) === true) return true; return false; };
    // what the authority (runtime.js `__pyMade`) found unstamped, so that its next question about the same object skips
    // the brand checks: the last such object (`memo.last`, an identity compare; let go when the current job ends) and a
    // sample of them (`unseen`, a `WeakSet`, for an object asked about again after others). An object found unstamped
    // goes into the set at one sighting in eight, at random (`note`): an object read once or twice pays on average an
    // eighth of one insertion, and an object read pass after pass is in the set after a few passes. Every writer that
    // can stamp a value code has seen forgets it (`forget`). Neither runs code of the object.
    const unseen = new WeakSet();
    const later = typeof queueMicrotask === "function" ? queueMicrotask : undefined;
    const memo = { last: undefined, queued: false, r: 0x2545f491 };
    const clear = () => { memo.last = undefined; memo.queued = false; };
    const forget = (o) => { unseen.delete(o); if (memo.last === o) memo.last = undefined; };
    const note = (o, inSet) => {
        if (later !== undefined) { memo.last = o; if (!memo.queued) { memo.queued = true; later(clear); } }
        if (inSet) return;
        let x = memo.r; x ^= x << 13; x ^= x >>> 17; x ^= x << 5; memo.r = x;
        if ((x & 7) === 0) unseen.add(o);
    };
    // the family is chosen without running code of the value (`typeof`; `Array.isArray` sees through a Proxy without a
    // trap, and a revoked one, which throws, was never stamped); each brand-check site is first taken past its
    // monomorphic state, where a check that misses is a slow lookup
    for (const C of [L, A, D, I, S]) for (let k = 0; k < 8; k++) C.has({ ["w" + k]: k });
    const has = (o) => {
        if (typeof o === "function") return S.has(o);
        if (o === null || typeof o !== "object") return false;
        let a;
        try { a = Array.isArray(o); } catch { return false; }
        return a ? L.has(o) || A.has(o) : I.has(o) || D.has(o) || S.has(o) || isFloat(o);
    };
    return Object.freeze({
        has, spare, unseen, memo, note, forget, float(c) { floats[floats.length] = c; }, // a runtime float box's brand test (its class's construction is its stamp)
        fresh(o) { if (Array.isArray(o)) new A(o); else new S(o); return o; },
        own(o) { try { if (Array.isArray(o)) { new A(o); forget(o); } else if (o === null || (typeof o !== "object" && typeof o !== "function") || !S.has(o)) { new S(o); forget(o); } } catch { /* a revoked Proxy; an array stamped already (none is passed here: tuple and list builders own fresh arrays) */ } return o; },
        list(o) { new L(o); return o; },
        dict(o) { new D(o); return o; },
        inst(o) { if (!I.has(o)) { new I(o); forget(o); } return o; },
        newInst(o) { new I(o); return o; },
        mark(o) { if (o !== null && (typeof o === "object" || typeof o === "function") && !has(o)) { forget(o); try { new S(o); } catch { spare.add(o); } } return o; },
    });
}); // </pyths-made-stamp>
"#;

/// spine M1 (fable r1 BLOCKER-1): sanitize a wrapper PARAMETER binding. On top of the reserved-word
/// rule, every `__`-prefixed name (the glue's own namespace: the wrapper locals `__a`/`__r`/`__twin`/
/// `__sp`/`__wb_arg_<i>`, and the module-level `__wasm`/`__jsfb`/`__i64Oob`/`__check_err`/...) and the
/// two settle names (`settleCall`, `PythsBoundaryFault`) get the same `$` suffix, so a user parameter
/// (or a JS global the wrapper calls) can never shadow (or be shadowed by) a glue binding -- e.g. `def h(out, __twin: int)` would
/// otherwise be read as the wrapper's `let __twin = false` (a silent `0`). `$` cannot occur in a
/// Python identifier, so the suffixed name never collides with another parameter. Parameters are
/// positional at every JS call site and `__pyparams__` keeps the Python names, so the rename is local.
fn sanitize_glue_param(name: &str) -> String {
    // + the JS globals the wrapper's conversions reference (`BigInt(Math.trunc(x))`, `Boolean(r)`,
    // ...): a parameter named `Math` must not shadow them (fable r2 SF-A; loud TypeError before)
    const WRAPPER_GLOBALS: &[&str] = &[
        "settleCall",
        "PythsBoundaryFault",
        "Math",
        "BigInt",
        "Boolean",
        "Number",
        "Error",
        "RangeError",
        "WebAssembly",
        "DataView",
        "ArrayBuffer",
    ];
    if name.starts_with("__") || WRAPPER_GLOBALS.contains(&name) {
        format!("{}$", name)
    } else {
        sanitize_js_param(name)
    }
}

/// M2.1 (spec 13-09-26 §5.6): the WASM ABI contract inlined into the glue from the
/// ONE source (`abi.rs`) — `__PYTHS_ABI` — plus `__checkPythsAbi(module)`, which
/// every loader runs on the compiled `WebAssembly.Module` BEFORE instantiating it
/// (compile → check → instantiate; instantiation is what runs a `start` function,
/// so a refused module never executes — codex m2 blocker). It reads the module's
/// own `pyths.abi` custom section and compares
/// major AND both layout strings FIELD BY FIELD (a mutant that drops one field's
/// comparison is caught by the per-field patched-module controls, validation
/// §G-ABI-3 (v)/(vi)). A module whose section is absent, duplicated, malformed
/// or disagreeing is refused with a loud `Error` naming the field and both
/// sides — never instantiated, never silently misread at the wrong layout.
fn emit_abi_check(
    out: &mut String,
    str_layout: bool,
    custom_exceptions: &BTreeMap<String, i32>,
    exc_live: &BTreeSet<String>,
) {
    // A.4 R-A4-13: a glue whose module has a `str` in an export signature also compares the
    // `str_layout` field (a numeric module's glue is byte-unchanged, R-A4-55). The
    // `glue_str_layout_skip` test fault (V-A4-5 host-skips-str-field, glue) drops the comparison.
    let check_str = str_layout && !crate::str_view::str_fault("glue_str_layout_skip");
    if str_layout {
        out.push_str(&format!(
            "const __PYTHS_ABI = {{ abi: {}, list_layout: {:?}, array_layout: {:?}, str_layout: {:?} }};\n",
            abi::PYTHS_ABI_MAJOR,
            abi::LIST_LAYOUT_VERSION,
            abi::ARRAY_LAYOUT_VERSION,
            abi::STR_LAYOUT_VERSION
        ));
    } else {
        out.push_str(&format!(
            "const __PYTHS_ABI = {{ abi: {}, list_layout: {:?}, array_layout: {:?} }};\n",
            abi::PYTHS_ABI_MAJOR,
            abi::LIST_LAYOUT_VERSION,
            abi::ARRAY_LAYOUT_VERSION
        ));
    }
    out.push_str(JSON_DUP_KEY_JS);
    out.push_str("function __checkPythsAbi(module) {\n");
    out.push_str(&format!(
        "  const secs = WebAssembly.Module.customSections(module, {:?});\n",
        abi::ABI_SECTION_NAME
    ));
    out.push_str("  if (secs.length !== 1) throw new Error('pythscribe: WASM ABI check failed: expected exactly one `pyths.abi` custom section, found ' + secs.length + ' (this .wasm was not emitted by the pyths compiler that emitted this glue; rebuild the artifact)');\n");
    out.push_str("  let got;\n");
    out.push_str("  const text = new TextDecoder().decode(new Uint8Array(secs[0]));\n");
    out.push_str("  try { got = JSON.parse(text); } catch (e) { throw new Error('pythscribe: WASM ABI check failed: `pyths.abi` section is not valid JSON (' + e.message + ')'); }\n");
    // #585 round 2: `JSON.parse` keeps the LAST value of a repeated key, so EVERY glue scans the section text for a
    // repeated key in any object before reading a field (the shim's `__pyJsonDupKey`, the pip `object_pairs_hook`):
    // all readers refuse the same modules
    #[cfg(feature = "test-faults")]
    let scan = crate::test_faults::active().as_deref() != Some("glue_dup_keys_ignored");
    #[cfg(not(feature = "test-faults"))]
    let scan = true;
    if scan {
        out.push_str("  const dup = __pyJsonDupKey(text);\n");
        out.push_str("  if (dup !== null) throw new Error('pythscribe: WASM ABI check failed: `pyths.abi` section repeats the key ' + JSON.stringify(dup) + ' in one object (ambiguous; refused)');\n");
    }
    if check_str {
        out.push_str("  for (const f of ['abi', 'list_layout', 'array_layout', 'str_layout']) {\n");
    } else {
        out.push_str("  for (const f of ['abi', 'list_layout', 'array_layout']) {\n");
    }
    out.push_str("    if (got[f] !== __PYTHS_ABI[f]) throw new Error('pythscribe: WASM ABI mismatch on `' + f + '`: module=' + JSON.stringify(got[f]) + ' glue=' + JSON.stringify(__PYTHS_ABI[f]) + ' -- rebuild the artifact with the matching pyths compiler (a mismatched layout would be read at the wrong width; refused, never silently)');\n");
    out.push_str("  }\n");
    // #585: a module with user exception classes carries their rows (code, name, CPython `__mro__` names) in this
    // section, the table every host reads. The glue validates them as the shim (`exceptionsTable`) and the pip
    // reader (`abi.exceptions_rows`) do -- exactly its own codes and names, `mro[0]` the name, each MRO its base
    // row's or a builtin's CPython `__mro__` -- and refuses the module otherwise; `__check_err` reads `pyMro`
    // from them. Only such a module's glue changes: every other glue is byte-unchanged.
    if !custom_exceptions.is_empty() {
        out.push_str("  __pyExcRows(got);\n");
    }
    out.push_str("}\n");
    if !custom_exceptions.is_empty() {
        emit_exception_rows_check(out, custom_exceptions, exc_live);
    }
}

/// #585: the glue's reader of the section's `exceptions` rows (see `emit_abi_check`). The expected
/// `code -> name` pairs are this glue's own (the module's `custom_exceptions`), baked in before the loader
/// runs; the builtin ancestry is `abi::BUILTIN_EXCEPTION_MRO`, the table the section writer walks.
fn emit_exception_rows_check(
    out: &mut String,
    custom_exceptions: &BTreeMap<String, i32>,
    exc_live: &BTreeSet<String>,
) {
    let names: Vec<String> = custom_exceptions
        .iter()
        .map(|(name, code)| format!("{}: {}", code, abi::json_string(name)))
        .collect();
    out.push_str(&format!(
        "const __PY_EXC_NAMES = {{ __proto__: null, {} }};\n",
        names.join(", ")
    ));
    // #585 round 5: the codes whose row this glue's compiler marked `live` (the module text does not fix the class at
    // a raise); a section row must carry `live: true` exactly for these
    let live: Vec<String> = custom_exceptions
        .iter()
        .filter(|(name, _)| exc_live.contains(*name))
        .map(|(_, code)| format!("{code}: true"))
        .collect();
    out.push_str(&format!(
        "const __PY_EXC_LIVE = {{ __proto__: null{}{} }};\n",
        if live.is_empty() { "" } else { ", " },
        live.join(", ")
    ));
    let builtins: Vec<String> = abi::BUILTIN_EXCEPTION_MRO
        .iter()
        .map(|(name, mro)| {
            let m: Vec<String> = mro.iter().map(|s| abi::json_string(s)).collect();
            format!("{}: [{}]", name, m.join(", "))
        })
        .collect();
    out.push_str(&format!(
        "const __PY_BUILTIN_MRO = {{ __proto__: null, {} }};\n",
        builtins.join(", ")
    ));
    out.push_str("const __PY_EXC_ROWS = Object.create(null);\n");
    // (the repeated-key scan of the whole section ran in `__checkPythsAbi` before this reader)
    out.push_str("function __pyExcRows(got) {\n");
    out.push_str("  const bad = (why) => new Error('pythscribe: WASM ABI check failed: `pyths.abi` `exceptions`: ' + why + ' (this .wasm was not emitted by the pyths compiler that emitted this glue; refused)');\n");
    out.push_str("  const raw = got.exceptions;\n");
    out.push_str("  const want = Object.keys(__PY_EXC_NAMES).length;\n");
    out.push_str("  if (!Array.isArray(raw) || raw.length !== want) throw bad('not an array of this glue\\'s ' + want + ' rows');\n");
    out.push_str("  const rowMros = new Set();\n");
    out.push_str("  for (let i = 0; i < raw.length; i++) {\n");
    out.push_str("    const r = raw[i];\n");
    out.push_str("    const keys = r !== null && typeof r === 'object' ? Object.keys(r).sort().join(',') : '';\n");
    out.push_str("    if (keys !== 'code,mro,name' && keys !== 'code,live,mro,name') throw bad('row ' + i + ' is not exactly {code, name, mro[, live]}');\n");
    out.push_str("    if (!Number.isInteger(r.code) || __PY_EXC_NAMES[r.code] !== r.name || r.code in __PY_EXC_ROWS) throw bad('row ' + i + ' is not one of this glue\\'s (code, name) pairs');\n");
    out.push_str("    if (!Array.isArray(r.mro) || r.mro.length < 2 || r.mro[0] !== r.name || !r.mro.every((s) => typeof s === 'string')) throw bad('row ' + i + ': mro does not start with its own name');\n");
    out.push_str("    if ((keys !== 'code,mro,name' && r.live !== true) || (r.live === true) !== (r.code in __PY_EXC_LIVE)) throw bad('row ' + i + ': its `live` flag is not this glue\\'s');\n");
    out.push_str("    __PY_EXC_ROWS[r.code] = Object.freeze({ name: r.name, mro: Object.freeze(r.mro.slice()), live: r.live === true });\n");
    out.push_str("    rowMros.add(r.mro.join(','));\n");
    out.push_str("  }\n");
    // #585 round 2: a row is ITSELF (identity by structure): its parent is the OTHER row whose whole MRO is its tail,
    // else the builtin whose CPython `__mro__` is its tail; a row whose MRO is a builtin's own is ambiguous, refused
    out.push_str(
        "  const same = (a, b) => a.length === b.length && a.every((x, j) => x === b[j]);\n",
    );
    out.push_str("  for (const c in __PY_EXC_ROWS) {\n");
    out.push_str("    const mro = __PY_EXC_ROWS[c].mro;\n");
    out.push_str("    const own = __PY_BUILTIN_MRO[mro[0]];\n");
    out.push_str("    if (own && same(own, mro)) throw bad(JSON.stringify(mro[0]) + '\\'s mro is a builtin\\'s own (ambiguous identity)');\n");
    out.push_str("    const tail = mro.slice(1);\n");
    out.push_str("    if (rowMros.has(tail.join(','))) continue;\n");
    out.push_str("    const base = __PY_BUILTIN_MRO[tail[0]];\n");
    out.push_str("    if (!base || !same(base, tail)) throw bad(JSON.stringify(mro[0]) + '\\'s mro is neither another row\\'s nor a builtin\\'s');\n");
    out.push_str("  }\n");
    out.push_str("}\n");
}

/// #585 round 2: the glue's twin of the shim's `__pyJsonDupKey` (the first repeated key of a JSON text in any
/// object, or null), emitted into every glue (`emit_abi_check`).
const JSON_DUP_KEY_JS: &str = "function __pyJsonDupKey(text) {
  const stack = [];
  const n = text.length;
  let i = 0;
  while (i < n) {
    const c = text[i];
    if (c === '\"') {
      let j = i + 1;
      while (j < n && text[j] !== '\"') j += text[j] === '\\\\' ? 2 : 1;
      const tok = text.slice(i, j + 1);
      i = j + 1;
      const keys = stack.length ? stack[stack.length - 1] : null;
      if (keys !== null) {
        let k = i;
        while (k < n && (text[k] === ' ' || text[k] === '\\t' || text[k] === '\\n' || text[k] === '\\r')) k++;
        if (text[k] === ':') {
          const key = JSON.parse(tok);
          if (keys.has(key)) return key;
          keys.add(key);
        }
      }
      continue;
    }
    if (c === '{') stack.push(new Set());
    else if (c === '[') stack.push(null);
    else if (c === '}' || c === ']') stack.pop();
    i++;
  }
  return null;
}
";

/// Render the `imports` JS object that gets passed to `WebAssembly.instantiate`.
fn render_imports_object(math_imports: &BTreeSet<String>, needs_dicts: bool) -> String {
    if math_imports.is_empty() && !needs_dicts {
        return "  const imports = {};\n".to_string();
    }
    let mut out = String::from("  const imports = {");
    let mut sections = Vec::new();
    if !math_imports.is_empty() {
        let mut math_section = String::from(" math: { ");
        let mut first = true;
        for name in math_imports {
            if let Some(js) = math_import_js(name) {
                if !first {
                    math_section.push_str(", ");
                }
                first = false;
                math_section.push_str(&format!("{}: {}", name, js));
            }
        }
        math_section.push_str(" }");
        sections.push(math_section);
    }
    if needs_dicts {
        sections.push(" __dict: __dict_namespace".to_string());
    }
    out.push_str(&sections.join(","));
    out.push_str(" };\n");
    out
}

/// Host-side `__dict` namespace. Emitted ahead of the WASM loader when the
/// module uses dicts. Provides JS-Map-backed handles indexed by i32.
const DICT_HOST: &str = "\
const __dicts = new Map();
let __next_dict_id = 1;
const __dict_namespace = {
  __dict_new: () => {
    const id = __next_dict_id++;
    __dicts.set(id, new Map());
    return id;
  },
  __dict_set_str: (id, kp, v) => {
    const k = __str_from_wasm(kp);
    __dicts.get(id).set(k, Number(v));
  },
  __dict_get_str: (id, kp) => {
    const k = __str_from_wasm(kp);
    const v = __dicts.get(id).get(k);
    return v === undefined ? 0n : BigInt(v);
  },
  __dict_has_str: (id, kp) => {
    const k = __str_from_wasm(kp);
    return __dicts.get(id).has(k) ? 1 : 0;
  },
  __dict_del_str: (id, kp) => {
    const k = __str_from_wasm(kp);
    __dicts.get(id).delete(k);
  },
  __dict_len: (id) => __dicts.get(id).size,
};
";

/// #444: a string literal the browser loader writes, with its byte span in the glue.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GlueSpecifier {
    pub spec: String,
    pub literal: String,
    pub start: usize,
    pub end: usize,
}

/// #444: the sites of the browser (`js+wasm`) loader a bundler adjusts, as the generator wrote them (byte
/// spans `[start, end)` in the glue it returns): the module URL expression `new URL(<wasm>, import.meta.url)`,
/// the two `import('node:...')` specifier literals of its Node branch, and that branch's
/// `await readFile(fileURLToPath(url))` expression. A bundler plugin edits exactly these spans and never reads
/// the glue's JavaScript (which embeds the JS twins of user kernels, strings included).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GlueSites {
    pub wasm_url: (usize, usize),
    pub node_imports: Vec<GlueSpecifier>,
    pub node_read: (usize, usize),
}

/// Generate JavaScript bridge/glue code that loads a WASM module and
/// re-exports its functions with proper JSâ†”WASM type conversions.
///
/// Defaults to the Browser target (preserves the pre-Phase-6e behavior).
// clippy: public codegen entry point; the arg list mirrors the bridge feature flags — changing the signature would ripple through all callers
#[allow(clippy::too_many_arguments)]
pub fn generate_bridge(
    wasm_filename: &str,
    exports: &[WasmExportInfo],
    math_imports: &BTreeSet<String>,
    needs_strings: bool,
    needs_errors: bool,
    custom_exceptions: &BTreeMap<String, i32>,
    exc_live: &BTreeSet<String>,
    needs_dicts: bool,
    has_ovf: bool,
    js_twins: Option<&str>,
) -> String {
    generate_bridge_for_target(
        BridgeTarget::Browser,
        wasm_filename,
        &[],
        exports,
        math_imports,
        needs_strings,
        needs_errors,
        custom_exceptions,
        exc_live,
        needs_dicts,
        has_ovf,
        js_twins,
    )
}

/// Generate the bridge for a specific runtime target.
///
/// `wasm_bytes` is required when target == CloudflareWorkers (the bytes are
/// embedded as base64). For other targets it can be empty; the WASM is
/// loaded by URL/file at runtime.
// clippy: public codegen entry point; the arg list mirrors the bridge feature flags — changing the signature would ripple through all callers
#[allow(clippy::too_many_arguments)]
pub fn generate_bridge_for_target(
    target: BridgeTarget,
    wasm_filename: &str,
    wasm_bytes: &[u8],
    exports: &[WasmExportInfo],
    math_imports: &BTreeSet<String>,
    needs_strings: bool,
    needs_errors: bool,
    custom_exceptions: &BTreeMap<String, i32>,
    exc_live: &BTreeSet<String>,
    needs_dicts: bool,
    has_ovf: bool,
    js_twins: Option<&str>,
) -> String {
    generate_bridge_for_target_with_sites(
        target,
        wasm_filename,
        wasm_bytes,
        exports,
        math_imports,
        needs_strings,
        needs_errors,
        custom_exceptions,
        exc_live,
        needs_dicts,
        has_ovf,
        js_twins,
    )
    .unwrap_or_else(|e| panic!("{e}"))
    .0
}

/// [`generate_bridge_for_target`] with the browser loader's sites (`GlueSites`, #444; `None` for the other
/// targets, whose loaders a bundler plugin does not adjust).
// clippy: the same argument list as `generate_bridge_for_target`
#[allow(clippy::too_many_arguments)]
pub fn generate_bridge_for_target_with_sites(
    target: BridgeTarget,
    wasm_filename: &str,
    wasm_bytes: &[u8],
    exports: &[WasmExportInfo],
    math_imports: &BTreeSet<String>,
    needs_strings: bool,
    needs_errors: bool,
    custom_exceptions: &BTreeMap<String, i32>,
    exc_live: &BTreeSet<String>,
    needs_dicts: bool,
    has_ovf: bool,
    js_twins: Option<&str>,
) -> Result<(String, Option<GlueSites>), String> {
    let has_twins = has_ovf && js_twins.is_some();
    // `__wbShadow` exists iff the guarded (non-frozen) list marshallers are emitted
    let has_wb_shadow = uses_list_boundary(exports);
    let mut out = String::with_capacity(1024);
    // the twin module's body (a nested scope inside the `__jsfb` IIFE), skipped by the name check
    let mut twin_span: Option<(usize, usize)> = None;
    out.push_str("// Auto-generated by PythScribe compiler \u{2014} do not edit.\n");

    // #358: hoist the twin module's runtime imports ahead of everything so
    // the IIFE below (emitted after the loader) can reference the helpers.
    // ESM hoists import declarations regardless of position, but keeping
    // them at the top reads honestly.
    if let Some(twins) = js_twins {
        if has_ovf {
            for line in twins.lines() {
                if line.starts_with("import ") {
                    out.push_str(line);
                    out.push('\n');
                }
            }
        }
    }

    // The dict bridge needs forward references to __wasm (for __str_from_wasm),
    // so emit a host-side __dict namespace and the helper as a single block
    // before the loader. The loader will pass `__dict` through the imports
    // object below.
    if needs_dicts {
        out.push_str(DICT_HOST);
    }

    // A.4: a module with a `str` in an export signature (or the `always_emit_str` mutant) takes the
    // strict codec and the `str_layout` check; every other glue is byte-unchanged (R-A4-55).
    let str_glue = has_str_signature(exports) || crate::str_view::str_fault("always_emit_str");

    // M2.1: the ABI contract + loud check, declared BEFORE the loader's
    // top-level await runs (a `const` in the TDZ would throw).
    let no_custom = BTreeMap::new();
    emit_abi_check(
        &mut out,
        str_glue,
        if needs_errors {
            custom_exceptions
        } else {
            &no_custom
        },
        exc_live,
    );

    // #729: only the js+wasm glue has a compiled importer that holds the module's classes
    let exc_bind = matches!(target, BridgeTarget::Browser) && !custom_exceptions.is_empty();
    let sites = match target {
        BridgeTarget::Browser => Some(emit_loader_browser(
            &mut out,
            wasm_filename,
            math_imports,
            needs_dicts,
        )),
        BridgeTarget::CloudflareWorkers => {
            emit_loader_workers(&mut out, wasm_bytes, math_imports, needs_dicts);
            None
        }
        BridgeTarget::Wasi => {
            emit_loader_wasi(&mut out, wasm_filename, math_imports, needs_dicts);
            None
        }
        BridgeTarget::Deno => {
            emit_loader_deno(&mut out, wasm_filename, math_imports, needs_dicts);
            None
        }
    };

    // #729 (`ceval.c:do_raise`): the importer registers, before its first statement, a closure that raises its
    // module's class of a row's name as `raise C` / `raise C(msg)` (the binding read at raise time, as pip's
    // `CustomExceptions.raise_time`); a glue loaded without its importer keeps the D33 JS form
    if exc_bind {
        out.push_str(
            "let __pyx$$excOf = null;\nexport function __pyx$$exc(f) { __pyx$$excOf = f; }\n",
        );
    }
    // Error-code â†’ JS Error mapping (Tier 7 + Step 5 custom exceptions)
    if needs_errors {
        out.push('\n');
        out.push_str("const __ERROR_NAMES = {\n");
        out.push_str("  1: 'ValueError', 2: 'TypeError', 3: 'IndexError', 4: 'KeyError',\n");
        out.push_str("  5: 'ZeroDivisionError', 6: 'AssertionError', 7: 'RuntimeError',\n");
        out.push_str("  8: 'Exception', 9: 'OverflowError',\n");
        // A.4 A4-E: code 10 is raised only by the ENGINE's missing-slot str cells (a scalar module never sets it:
        // the typed str checker refuses a user `raise AttributeError`), so only a str module's glue -- whose text
        // already differs (A4-R's codec) -- carries it; every other glue stays byte-identical (R-A4-55)
        if str_glue {
            out.push_str("  10: 'AttributeError',\n");
        }
        // Custom exception classes (codes 100+)
        for (name, code) in custom_exceptions {
            out.push_str(&format!("  {}: {:?},\n", code, name));
        }
        out.push_str("};\n");
        // #565: THE generated-raise table (the codes a compiler-GENERATED raise sets, each with CPython's class
        // and message), the same generated block the shims carry; a user `raise X` keeps X's class code
        out.push_str(GENERATED_RAISES_JS);
        out.push_str("function __check_err() {\n");
        out.push_str("  const code = __wasm.__err_code.value;\n");
        out.push_str("  if (code !== 0) {\n");
        out.push_str("    __wasm.__err_code.value = 0;\n");
        out.push_str("    const gen = __PY_GENERATED_RAISES[code];\n");
        out.push_str("    const name = gen ? gen[0] : (__ERROR_NAMES[code] || 'Exception');\n");
        // If the WASM module shipped a __err_msg global (only when strings are
        // available), pull the message out of linear memory and surface it on
        // the JS Error. Reset to 0 so it doesn't leak across calls.
        if needs_strings {
            out.push_str("    let msg = name;\n");
            if exc_bind {
                out.push_str("    let own = null;\n");
            }
            out.push_str("    if (__wasm.__err_msg) {\n");
            out.push_str("      const mp = __wasm.__err_msg.value;\n");
            out.push_str("      if (mp !== 0) {\n");
            if exc_bind {
                // the kernel's message, the `raise C(msg)` argument (`null`: `raise C` / `raise C()`)
                out.push_str("        try { own = __str_from_wasm(mp); msg = `${name}: ${own}`; } catch (_) {}\n");
            } else {
                out.push_str(
                    "        try { msg = `${name}: ${__str_from_wasm(mp)}`; } catch (_) {}\n",
                );
            }
            out.push_str("        __wasm.__err_msg.value = 0;\n");
            out.push_str("      }\n");
            out.push_str("    }\n");
            out.push_str("    if (gen && gen[1] !== null) msg = `${name}: ${gen[1]}`;\n");
            out.push_str("    const err = new Error(msg);\n");
        } else {
            out.push_str(
                "    const err = new Error(gen && gen[1] !== null ? `${name}: ${gen[1]}` : name);\n",
            );
        }
        out.push_str("    err.name = name;\n");
        if !custom_exceptions.is_empty() {
            // #585: a user class's CPython ancestry, from the module's own section rows
            // (the rows were validated against this glue's own names at load: a row IS this code's class)
            out.push_str("    const row = __PY_EXC_ROWS[code];\n");
            if exc_bind {
                let own = if needs_strings { "own" } else { "null" };
                out.push_str(&format!("    if (row !== undefined && __pyx$$excOf !== null) {{ const v = __pyx$$excOf(name, {own}); if (v !== undefined) throw v; }}\n"));
            }
            // #585 round 5: a `live` row (a class the module text does not fix) is named as main named it (refusing a
            // program main ran CPython-equally is a regression: RCA round 5, finding F1); `.pyLive` tells the caller
            // the name is the compile-time class, which the module's Python state may have changed
            out.push_str("    if (row !== undefined) { err.code = code; err.pyMro = row.mro; if (row.live) err.pyLive = true; }\n");
        }
        out.push_str("    throw err;\n");
        out.push_str("  }\n");
        out.push_str("}\n");
    }

    // A.4 (R-A4-10..R-A4-12): a module with a `str` in an export signature takes the ONE strict codec
    // (`str_codec.js`, the source the shims and the Gradio chunk carry verbatim); the record helpers
    // delegate to it. Every other module keeps the v0.2.9 helpers below byte for byte (R-A4-55).
    if needs_strings && str_glue {
        out.push('\n');
        out.push_str(&str_codec_body());
        out.push_str("function __str_to_wasm(s) {\n  return __pyStrToRecord(__wasm, s, \"a str argument\");\n}\n");
        out.push_str(
            "function __str_from_wasm(ptr) {\n  return __pyStrFromRecord(__wasm, ptr, false);\n}\n",
        );
        out.push_str("function __optstr_from_wasm(ptr) {\n  return __pyStrFromRecord(__wasm, ptr, true);\n}\n");
    }
    // String marshalling helpers
    if needs_strings && !str_glue {
        out.push('\n');
        out.push_str("const __encoder = new TextEncoder();\n");
        // the kernel's text, decoded as `str_codec.js` does: strict, and a leading U+FEFF is an ordinary character
        // (`Objects/unicodeobject.c:PyUnicode_DecodeUTF8Stateful`; JavaScript's default decoder drops it)
        out.push_str(if crate::str_view::str_fault("kernel_text_bom") {
            "const __decoder = new TextDecoder();\n"
        } else {
            "const __decoder = new TextDecoder(\"utf-8\", { fatal: true, ignoreBOM: true });\n"
        });
        out.push('\n');
        out.push_str("function __str_to_wasm(s) {\n");
        out.push_str("  const bytes = __encoder.encode(s);\n");
        out.push_str("  const ptr = __wasm.__alloc(bytes.length + 4);\n");
        out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
        out.push_str("  view.setInt32(ptr, bytes.length, true);\n");
        out.push_str("  new Uint8Array(__wasm.memory.buffer).set(bytes, ptr + 4);\n");
        out.push_str("  return ptr;\n");
        out.push_str("}\n");
        out.push('\n');
        out.push_str("function __str_from_wasm(ptr) {\n");
        out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
        out.push_str("  const len = view.getInt32(ptr, true);\n");
        out.push_str(
            "  return __decoder.decode(new Uint8Array(__wasm.memory.buffer, ptr + 4, len));\n",
        );
        out.push_str("}\n");
    }

    // List marshalling helpers — emitted whenever an export takes or returns a
    // list, so `convert_js_to_wasm`/`convert_wasm_to_js` can reference them.
    // (Previously referenced-but-undefined → ReferenceError at runtime: B-031.)
    // #493b Mb1a: ONE guarded (A4) marshaller set serves every export, array kernels included
    // (the v0.2.9 frozen marshallers are deleted).
    if uses_list_boundary(exports) {
        emit_list_helpers(&mut out);
    }

    // M2a-3b: typed-array marshalling helpers — emitted whenever an export takes
    // an `Array[dtype, ndim]` param, so `__array_to_wasm` / `__array_write_back`
    // are defined. Byte-agrees with `pythscribe/runtime/array_buffer.py`.
    if uses_array_boundary(exports) {
        emit_array_helpers(&mut out);
    }

    // Normalize a WASM i64 result (always a BigInt) back to a Number when
    // it fits the safe-integer range, else keep the BigInt (faithful past
    // 2**53). Mirrors the runtime's __norm.
    out.push_str(
        "const __i64ToJs = (v) => (v >= -9007199254740991n && v <= 9007199254740991n ? Number(v) : v);\n",
    );

    // Option B (minimal): an f64 WASM result is a Python float — box it,
    // IFF integer-valued, with a glue-local brand class (duck-typed
    // __pyfloat__, recognized by the runtime's repr/arith/eq paths) so a
    // whole-valued result (12.0) keeps its float identity; a non-integer
    // result (3.14) is already unambiguous and stays a native Number.
    // Extends Number, so native JS numeric APIs coerce via [[NumberData]].
    // #493a M2 (E.2): the guarded list read-back re-boxes an integer-valued f64 element too, so the
    // box is emitted for a `list[float]` param or return as well.
    if exports.iter().any(|e| {
        matches!(e.return_type, Some(WasmType::F64))
            || e.params.iter().any(|(_, ty)| is_f64_list(ty))
            || e.return_type.as_ref().is_some_and(is_f64_list)
    }) {
        // W1 r11 (plans/RCA_W1.md section 10): THE float-box checker registry (one helper, byte-identical at every
        // site); the box class declares its private brand IN the class (no superclass, no per-box call) and registers
        // its checker ONCE, at load: a boundary admits a box by that checker, never by its public brand.
        out.push_str(FLOAT_BOX_REGISTRY_JS);
        out.push_str(FLOAT_BOX_CLASS_JS);
        out.push_str(&format!(
            "const __f64Box = (v) => ({} ? {} : v);\n",
            js_f64_needs_box("v"),
            js_f64_box_int("v")
        ));
    }

    // #465: f64 ARG boundary — glue-local mirror of the runtime value-boundary
    // authority __reqNum (runtime/src/operators.js) on the BigInt branch. A
    // hybrid large int (BigInt past 2**53) entering a float parameter converts
    // with the standard int→float rule; a BigInt beyond IEEE-754 double range
    // raises OverflowError ("int too large to convert to float", CPython
    // float(10**400)) instead of silently crossing as Infinity. This is NOT a
    // marshalling FAULT: the pure-JS twin raises the SAME OverflowError via
    // __reqNum, so the #364 ladder correctly propagates it (plain Error, not
    // RangeError), identically with and without twins.
    if exports
        .iter()
        .any(|e| e.params.iter().any(|(_, ty)| matches!(ty, WasmType::F64)))
    {
        out.push_str(
            "const __f64Arg = (v) => { if (typeof v !== \"bigint\") return v; const n = Number(v); if (Number.isFinite(n)) return n; const e = new Error(\"int too large to convert to float\"); e.name = \"OverflowError\"; throw e; };\n",
        );
    }

    // #493a M2 (A4, OD1(a)): the exact-repr classification of every export's arguments,
    // scalar and per list element. Glue-local mirror of the runtime value-boundary authority
    // `__isFloat` (runtime/src/operators.js; as `__f64Box` is `__pyF`; bound by
    // tests/differential/wasm_net and the bridge's glue-classifier test), WIDENED for the float
    // param by the JS-host rule (user decision 2026-10-09, `__pyHostIsFloat` in settle_call.js): a float argument
    // is a boxed PyFloat or ANY JS Number (an integer-valued Number from a JS host IS a float -- the
    // declared type is all a JS caller can say); an int is a BigInt or an integer Number (exactly the
    // authority's int); a bool is a JS boolean. A mismatch is a `__gReprFault`: on a twin-bearing module a `PythsBoundaryFault`
    // (settleCall step 0 -> the exact JS twin), on a TWINLESS target a loud `TypeError` (the H.1
    // `reprMismatch` row: twins -> reroute-twin, notwins -> throw-type).
    //
    // B1 (Fable r1, 2026-10-09): the host-float widening holds ONLY at the JS-HOST boundary. In a
    // `js+wasm` build the compiled module imports its own kernels from this glue, and there an
    // unboxed integer Number IS a Python int (compiled code boxes floats as `__pyF`). So a
    // float-classifying export has TWO entries off ONE kernel body (`__pyk$<name>(__isF, ...)`,
    // `float_entry_mode`): the PUBLIC export `<name>` passes `__gIsFloat` (the host rule above), and
    // the INTERNAL `__pyx$<name>` -- the one `pyths_codegen_js::emit_wasm_reexports` imports AND
    // re-exports as the compiled module's `<name>` (B2: a compiled importer gets it too; only the
    // glue's own public export and the packagers carry the host rule) -- passes `__gIsFloatX`, M2's exact rule: the runtime authority
    // `__isFloat` verbatim (`js_exact_float_number`). Every other export has one entry and
    // `__pyx$<name>` is an alias of it (the rules coincide).
    if exports.iter().any(|e| !e.params.is_empty()) {
        // W1 (#580): the host rule's ONE text is `__pyHostIsFloat` in the `settle_call.js` body (emitted below;
        // a hoisted function declaration), the same function the three `list_buffer.mjs` shims check with.
        out.push_str("const __gIsFloat = (x) => __pyHostIsFloat(x);\n");
        out.push_str(&format!(
            "const __gIsFloatX = (x) => {} || (x != null && x.__pyfloat__ === true);\n",
            js_exact_float_number("x")
        ));
        out.push_str(
            "const __gIsInt = (x) => typeof x === \"bigint\" || (typeof x === \"number\" && Number.isInteger(x));\n",
        );
        if has_twins {
            out.push_str("const __gReprFault = (m) => new PythsBoundaryFault(m);\n");
        } else {
            out.push_str("const __gReprFault = (m) => { const e = new TypeError(m.replace(/^TypeError: /, \"\")); e.name = \"TypeError\"; return e; };\n");
        }
    }
    if exports.iter().any(alias_scanned) {
        out.push_str(ALIAS_SCAN_JS);
    }
    if exports.iter().any(|e| !array_share_pairs(e).is_empty()) {
        out.push_str(ARRAY_SHARE_GLUE_HOST_JS);
        out.push_str(ARRAY_SHARE_JS);
    }
    // #358: i64-exactness machinery. `__i64Oob` guards call boundaries —
    // a BigInt argument outside i64 would be silently wrapped by the
    // JS↔WASM conversion, so such calls never reach WASM at all.
    // #493a M2 (E.16, review of 264cea4a): the ONE i64 range predicate covers BOTH int carriers —
    // a BigInt and an integer Number (`1e19`, `2**63` from interop: ints by the authority, and the
    // WebAssembly JS API's ToBigInt64 / `setBigInt64` wrap them mod 2**64 silently). It is emitted
    // for EVERY module with an i64 scalar or list[int] boundary (twins or not), and the scalar
    // guard below runs for every export with an i64 param.
    if has_ovf
        || exports
            .iter()
            .any(|e| e.params.iter().any(|(_, ty)| is_i64_boundary(ty)))
    {
        out.push_str(
            "const __i64Oob = (v) => typeof v === \"bigint\" ? (v > 9223372036854775807n || v < -9223372036854775808n) : (typeof v === \"number\" && (v >= 9223372036854775808 || v < -9223372036854775808));\n",
        );
    }
    if has_twins {
        let twins = js_twins.unwrap();
        out.push('\n');
        out.push_str("// #358: exact JS twins of the WASM-compiled functions. When a call\n");
        out.push_str("// would exceed i64 (the `__ovf` flag, or an out-of-range argument),\n");
        out.push_str("// the wrapper transparently re-runs it on these arbitrary-precision\n");
        out.push_str("// implementations — the WASM fast path never returns a wrapped value.\n");
        out.push_str("const __jsfb = (() => {\n");
        let twin_start = out.len();
        // #jsrt r2: the twin module publishes a runtime-helper-named def under its PYTHON name
        // through an `export { pyMax$ as pyMax };` list (codegen_js `emit_renamed_exports`); the
        // declaration itself carries no `export`. Read that list the way any consumer of the
        // module's interface would: public name -> local binding. The IIFE below is the twin
        // module's namespace object, so its keys are the PUBLIC names (`__jsfb.<export>` dispatch).
        let mut twin_local: std::collections::HashMap<String, String> =
            std::collections::HashMap::new();
        for line in twins.lines() {
            if line.starts_with("import ") {
                continue; // hoisted above
            }
            if let Some(list) = line.strip_prefix("export {") {
                if let Some(end) = list.find('}') {
                    for item in list[..end].split(',') {
                        let item = item.trim();
                        if let Some((local, public)) = item.split_once(" as ") {
                            twin_local.insert(public.trim().to_string(), local.trim().to_string());
                        }
                    }
                    continue; // the list line is the interface, not a declaration
                }
            }
            let l = line.strip_prefix("export ").unwrap_or(line);
            out.push_str(l);
            out.push('\n');
        }
        // #439: the spliced twins were emitted by codegen_js, which sanitizes a
        // reserved-word function name (`default` → `default$`); a `$`-escaped
        // JS reserved word is the twin's local AND public name (`export function
        // default$`), so the shorthand `{ default$ }` binds it. A runtime-helper
        // name (`pyMax`) is public `pyMax`, local `pyMax$`: `{ pyMax: pyMax$ }`.
        let names: Vec<String> = exports
            .iter()
            .map(|e| {
                let public = sanitize_js_param(&e.name);
                match twin_local.get(&public) {
                    Some(local) if *local != public => format!("{public}: {local}"),
                    _ => public,
                }
            })
            .collect();
        twin_span = Some((twin_start, out.len()));
        out.push_str(&format!("return {{ {} }};\n}})();\n", names.join(", ")));
    }

    // spine M1 (R-A3-7, #521; fable r7 B1 / r8 B1): the ONE settle order, `include_str!`-ed from
    // `settle_call.js` (the single source; the three `list_buffer.mjs` copies carry it verbatim and
    // the Gradio chunk is its minify-free rebuild). It replaces the straight-line
    // `ovf_check -> wb -> __check_err` sequence AND the `__isWasmFault` try/catch ladder: the
    // #358/#364 boundary-marshalling reroute is its step (0) (catch encloses `marshal()` alone,
    // predicate exactly `instanceof PythsBoundaryFault`); a genuine engine trap is step (2)
    // (predicate exactly `instanceof WebAssembly.RuntimeError`); a Python-level raise is read ONLY
    // from the status record, after the write-back, outside every try/catch.
    out.push('\n');
    out.push_str(&settle_call_body());
    out.push('\n');

    // A.11 R25 (#514): a TWINLESS target's arity miss raises CPython's text
    // (a twin-bearing target re-runs the call on the twin, whose prologue does). #493b Mb1a: an
    // ARRAY KERNEL never reroutes to its twin (requirements §2), so it takes this text too.
    if (!has_twins || exports.iter().any(|e| e.array_kernel)) && !exports.is_empty() {
        out.push_str(concat!(
            "const __gArityErr = (f, names, m) => {\n",
            "  const n = names.length;\n",
            "  let t;\n",
            "  if (m > n) t = `${f}() takes ${n} positional argument${n === 1 ? \"\" : \"s\"} but ${m} ${m === 1 ? \"was\" : \"were\"} given`;\n",
            "  else {\n",
            "    const q = names.slice(m).map((x) => `'${x}'`);\n",
            "    const l = q.length === 1 ? q[0] : `${q.slice(0, -1).join(\", \")} and ${q[q.length - 1]}`;\n",
            "    t = `${f}() missing ${q.length} required positional argument${q.length === 1 ? \"\" : \"s\"}: ${l}`;\n",
            "  }\n",
            "  const e = new TypeError(t); e.name = \"TypeError\"; return e;\n",
            "};\n",
        ));
    }

    if !exports.is_empty() {
        out.push_str(GLUE_STAMP_JS);
    }
    #[cfg(test)]
    if let Some(h) = EXTRA_HELPER.with(|c| c.get()) {
        out.push_str(&format!("const {h} = 0;\n"));
    }
    // Export wrapper functions with type conversions
    for export in exports {
        out.push('\n');
        // SECURITY (#13): a WASM param may be a legal Python identifier that is
        // a JS reserved word (`default`, `new`, `in`, ...). Emitting it raw in a
        // binding position produces `export function f(default, new)` — invalid
        // JS. Sanitize once here and use the sanitized name at EVERY JS binding
        // and reference site below; the original Python names are preserved in
        // `__pyparams__` (the keyword-binding contract) verbatim.
        let js_names: Vec<String> = export
            .params
            .iter()
            .map(|(n, _)| sanitize_glue_param(n))
            .collect();
        let params_str: Vec<&str> = js_names.iter().map(|s| s.as_str()).collect();
        // #439: the exported wrapper's own NAME can also be a JS reserved word
        // (`def default(...)` → `export function default` is a SyntaxError).
        // Sanitize it at every JS binding/reference site — the wrapper decl, the
        // `__jsfb.<fn>` twin dispatch, and the `<fn>.__pyparams__` attach — so it
        // coordinates with codegen_js (which imports it under the same `default$`)
        // and with the `__jsfb` object built above. The WASM binary export is a
        // STRING keyed by the raw Python name, so `__wasm.<raw>` (a legal
        // property access, reserved words allowed after `.`) stays unsanitized.
        let js_export = sanitize_js_param(&export.name);
        // B1: a float-classifying export's body is the ONE kernel invocation `__pyk$<name>`, taking
        // the float classifier first; its two entries are emitted after it (see `__gIsFloatX`).
        let float_mode = float_entry_mode(export);
        // A.11 R25 (#514, nk ParameterErrorsTest wasm lane): a routed def keeps
        // CPython's arity contract -- ONE O(1) `arguments.length` compare on the
        // public entry; a miss re-runs the call on the exact JS twin (whose R25
        // prologue raises CPython's TypeError, or applies a default), or on a
        // twinless target raises the same text through `__gArityErr`. #493b Mb1a: an
        // ARRAY KERNEL takes the twinless form (never a reroute, requirements §2).
        let twin_here = has_twins && !export.array_kernel;
        let arity_check =
            if twin_here {
                format!(
                    "  if (arguments.length !== {}) return __jsfb.{}(...arguments);\n",
                    export.params.len(),
                    js_export
                )
            } else {
                format!(
                "  if (arguments.length !== {}) throw __gArityErr({:?}, [{}], arguments.length);\n",
                export.params.len(),
                export.name,
                export.params.iter().map(|(n, _)| format!("{:?}", n)).collect::<Vec<_>>().join(", ")
            )
            };
        if float_mode {
            out.push_str(&format!(
                "function __pyk${}(__isF, {}) {{\n",
                js_export,
                params_str.join(", ")
            ));
        } else {
            out.push_str(&format!(
                "export function {}({}) {{\n",
                js_export,
                params_str.join(", ")
            ));
            out.push_str(&arity_check);
        }

        // spine M1 (R-A3-7, #521): the wrapper is ONE `settleCall(ex, marshal, callFn, writeBack,
        // fallback)` call. The settle ORDER (entry clear -> marshal -> call -> trap -> __ovf -> write
        // back THEN raise) lives only in the `include_str!`-ed `settle_call.js` body emitted once above;
        // the wrapper only supplies the closures and, on a twin-bearing module, the fallback.
        //
        // (0) marshal: the scalar-arg i64 guards and the non-finite pre-check throw
        // `PythsBoundaryFault` (the #358/#364 boundary reroute is settleCall's step 0, whose catch
        // encloses `marshal()` alone). SECURITY (#13): the sanitized JS binding names are used.
        let i64_params: Vec<&str> = export
            .params
            .iter()
            .zip(js_names.iter())
            .filter(|((_, ty), _)| matches!(ty, WasmType::I64))
            .map(|(_, js)| js.as_str())
            .collect();
        let ind = if needs_strings { "      " } else { "    " };
        let mut marshal = String::new();
        if !i64_params.is_empty() {
            let cond = i64_params
                .iter()
                .map(|n| format!("__i64Oob({})", n))
                .collect::<Vec<_>>()
                .join(" || ");
            marshal.push_str(&format!(
                "{}if ({}) throw new PythsBoundaryFault(\"OverflowError: argument exceeds the i64 range of the WASM fast path in {}() \u{2014} compile with --target js for arbitrary precision\");\n",
                ind, cond, export.name
            ));
        }
        // #493a M2 (A4): an export's scalar argument must be EXACTLY its annotated repr; the guard
        // runs AFTER the E.16 i64-range arm above (the range refusal is never a fallback) and
        // BEFORE any conversion. #493b Mb1a: array kernels take the same guard (no frozen arm).
        {
            for ((pname, ty), js) in export.params.iter().zip(js_names.iter()) {
                // 609c I8: a builtin-subclass instance (an int / float box, a list subclass) is never
                // its base value at the boundary -- the scalar tests answer false for a box by typeof
                // alone; a list argument is tested for the subclass brand (a property read: nothing
                // is coerced), so it reroutes to the exact JS twin instead of being marshalled by its
                // storage
                let sub = |what: &'static str| {
                    (format!("({js} !== null && typeof {js} === \"object\" && {js}.__pysub__ !== undefined)"), what)
                };
                let (test, want) = match ty {
                    WasmType::I64 => (format!("!__gIsInt({})", js), "int"),
                    WasmType::F64 => (format!("!__isF({})", js), "float"),
                    WasmType::I32 => (format!("typeof {} !== \"boolean\"", js), "bool"),
                    // (the WASM scope admits scalars and flat lists of scalars only: a str / dict /
                    // tuple parameter keeps its function on the JS path, so the list is the one
                    // container a subclass instance can reach here)
                    WasmType::PtrList(_) => sub("list"),
                    // A.4 R-A4-10: a str argument is exactly a JS string (a repr mismatch reroutes
                    // to the twin) and well-formed (a lone surrogate is a BOUNDARY fault naming the
                    // argument, never a U+FFFD substitution); `__pyStrWellFormed` is the codec's own
                    // predicate, so a lenient codec (the replacement-encoder mutant) disables both
                    WasmType::Ptr => {
                        marshal.push_str(&format!(
                            "{}if (typeof {} !== \"string\") throw __gReprFault(\"TypeError: argument `{}` of {}() is not exactly `str` (a repr mismatch: rerouted to the exact JS twin, or refused where there is none)\");\n",
                            ind, js, pname, export.name
                        ));
                        marshal.push_str(&format!(
                            "{}if (!__pyStrWellFormed({})) throw new PythsBoundaryFault(\"ValueError: argument `{}` of {}() holds a lone surrogate, which is not encodable as UTF-8; refused at the WASM boundary\");\n",
                            ind, js, pname, export.name
                        ));
                        continue;
                    }
                    _ => continue,
                };
                marshal.push_str(&format!(
                    "{}if ({}) throw __gReprFault(\"TypeError: argument `{}` of {}() is not exactly `{}` (a repr mismatch: rerouted to the exact JS twin, or refused where there is none)\");\n",
                    ind, test, pname, export.name, want
                ));
            }
        }

        // #484: SYMMETRIC marshalling for mutable `list` out-parameters. A list arg is marshalled
        // into linear memory through a NAMED local (`__wb_arg_<i>`) so the (possibly
        // in-place-mutated) buffer can be copied BACK into the caller's JS array. `writeback`
        // carries (param index, sanitized JS name, element kind) for every list param.
        //
        // OUT OF SCOPE (orthogonal, pre-existing): ALIASED list params — the SAME JS array passed
        // to two parameters, `f(xs, xs)`. Each list param is marshalled into an INDEPENDENT buffer
        // (no alias dedup), so two mutated buffers write back last-writer-wins, not composed as
        // CPython's single-object aliasing would (an INPUT-marshalling change, tracked apart).
        let writeback: Vec<(usize, String, String)> = export
            .params
            .iter()
            .zip(js_names.iter())
            .enumerate()
            .filter_map(|(i, ((_, ty), js))| match ty {
                WasmType::PtrList(inner) => {
                    Some((i, js.clone(), list_elem_kind(inner).to_string()))
                }
                _ => None,
            })
            .collect();
        // M2a-3b: SYMMETRIC marshalling for `Array[dtype, ndim]` out-parameters — the typed-array
        // counterpart of the #484 list write-back (same aliasing note; matches `array_buffer.py`).
        let array_writeback: Vec<(usize, String, &'static str, u32)> = export
            .params
            .iter()
            .zip(js_names.iter())
            .enumerate()
            .filter_map(|(i, ((_, ty), js))| match ty {
                WasmType::PtrArray { dtype, ndim } => {
                    Some((i, js.clone(), dtype.spelling(), *ndim))
                }
                _ => None,
            })
            .collect();
        // list/array params are marshalled first (each into its `__wb_arg_<i>` local, inside the
        // arena scope); then every argument lands in the call-argument RECORD `__a` (named fields
        // `a0`, `a1`, ...), from which the write-back reads the buffer pointers.
        //
        // nanprop r5 (Codex r4 B1): the record is an object, NEVER a JS array. An array literal of
        // numbers gets V8's double elements kind, and V8 canonicalizes a NaN stored into a double
        // backing store once the wrapper tiers up (witness: the 10th call of `(-a) + b` with
        // a = -nan arrived as +nan, CPython gives +nan only because `-(-nan)` is +nan). An object
        // field keeps the f64 bits (sign and payload), so the export receives the caller's NaN.
        if alias_scanned(export) {
            let names: Vec<&str> = writeback.iter().map(|(_, js, _)| js.as_str()).collect();
            marshal.push_str(&format!(
                "{}if (__gAliased([{}])) throw __gReprFault(\"TypeError: list arguments of {}() alias one object (one object in CPython, two independent buffers on the WASM fast path: rerouted to the exact JS twin, or refused where there is none)\");\n",
                ind,
                names.join(", "),
                export.name
            ));
        }
        // each Array argument's extents are read once per call (`__gExt`), not once per pair
        let pairs = array_share_pairs(export);
        let mut seen = BTreeSet::new();
        for &(i, ni, j, nj) in &pairs {
            for (k, n) in [(i, ni), (j, nj)] {
                if seen.insert(k) {
                    marshal.push_str(&format!(
                        "{ind}const __ge_{k} = __gExt({}, {n});\n",
                        js_names[k]
                    ));
                }
            }
        }
        for (i, _, j, _) in pairs {
            let (p, q) = (&export.params[i].0, &export.params[j].0);
            marshal.push_str(&format!(
                "{ind}if (__gArrShare({}, __ge_{i}, {}, __ge_{j})) throw __gShareFault(\"{}\", \"{p}\", \"{q}\");\n",
                js_names[i], js_names[j], export.name
            ));
        }
        // The list and Array params are marshalled in PARAMETER order (CPython evaluates arguments left to right,
        // each completely): a caller hook run while one argument is marshalled (an accessor element, a Proxy trap, a
        // row getter) is seen by every later argument and by no earlier one.
        let mut marshal_lines: Vec<(usize, String)> = Vec::new();
        for (i, js, kind) in &writeback {
            // B1: a `list[float]` marshal classifies its elements with this entry's rule
            let isf = if kind == "f64" { ", __isF" } else { "" };
            marshal_lines.push((
                *i,
                format!(
                    "{}const __wb_arg_{} = __list_to_wasm({}, {:?}{});\n",
                    ind, i, js, kind, isf
                ),
            ));
        }
        for (i, js, dtype, ndim) in &array_writeback {
            // W1 r9 (Codex r8 B3): the glue's `__array_to_wasm` has a 1-D arm and a 2-D (`else`) arm only; an ndim
            // outside {1, 2} never reaches a glue (the compiler refuses `Array[T, 3]`), asserted where it is written
            assert!(
                matches!(*ndim, 1 | 2),
                "Array ndim {ndim} reached the glue emitter (only 1 or 2 is admitted)"
            );
            marshal_lines.push((
                *i,
                format!(
                    "{}const __wb_arg_{} = __array_to_wasm({}, {:?}, {});\n",
                    ind, i, js, dtype, ndim
                ),
            ));
        }
        marshal_lines.sort_by_key(|(i, _)| *i);
        for (_, line) in &marshal_lines {
            marshal.push_str(line);
        }
        let converted_args: Vec<String> = export
            .params
            .iter()
            .zip(js_names.iter())
            .enumerate()
            .map(|(i, ((_, ty), js))| match ty {
                WasmType::PtrList(_) | WasmType::PtrArray { .. } => format!("__wb_arg_{}", i),
                _ => convert_js_to_wasm(js, ty),
            })
            .collect();
        let record: Vec<String> = converted_args
            .iter()
            .enumerate()
            .map(|(i, a)| format!("a{}: {}", i, a))
            .collect();
        marshal.push_str(&format!(
            "{}return (__a = {{ {} }});\n",
            ind,
            record.join(", ")
        ));
        let call_args: Vec<String> = (0..export.params.len())
            .map(|i| format!("__a.a{}", i))
            .collect();
        let call_fn = format!("(__a) => __wasm.{}({})", export.name, call_args.join(", "));
        let mut wb = String::new();
        for (i, js, kind) in &writeback {
            wb.push_str(&format!(
                "{}__list_write_back({}, __a.a{}, {:?});\n",
                ind, js, i, kind
            ));
        }
        for (i, js, dtype, ndim) in &array_writeback {
            wb.push_str(&format!(
                "{}__array_write_back({}, __a.a{}, {:?}, {});\n",
                ind, js, i, dtype, ndim
            ));
        }
        let base = if needs_strings { "    " } else { "  " };
        let mut body = String::new();
        body.push_str(&format!("{}let __a;\n", base));
        if twin_here {
            body.push_str(&format!("{}let __twin = false;\n", base));
        }
        body.push_str(&format!(
            "{}const __r = settleCall(__wasm, () => {{\n",
            base
        ));
        body.push_str(&marshal);
        body.push_str(&format!("{}}}, {}, () => {{\n", base, call_fn));
        body.push_str(&wb);
        if twin_here {
            // the exact JS twin (#358/#364); settleCall takes it with nothing written back. An
            // ARRAY KERNEL passes no twin (#493b Mb1a): every fault takes the twinless disposition
            // (throw; `e.name === "OverflowError"` for channel O, requirements §2, D.13/D.14).
            body.push_str(&format!(
                "{}}}, () => {{ __twin = true; return __jsfb.{}({}); }});\n",
                base,
                js_export,
                params_str.join(", ")
            ));
        } else {
            body.push_str(&format!("{}}});\n", base));
        }
        // the twin's value is already the final JS value; a wasm result is converted here, AFTER
        // settleCall read the status (a flagged call's raw return is never touched)
        match &export.return_type {
            None => {
                if twin_here {
                    body.push_str(&format!("{}if (__twin) return __r;\n", base));
                }
            }
            Some(ret_ty) => {
                let twin_guard = if twin_here { "__twin ? __r : " } else { "" };
                let conv = convert_wasm_to_js("__r", ret_ty);
                body.push_str(&format!("{}return {}{};\n", base, twin_guard, conv));
            }
        }

        // Arena scope (B-034): when the module has a heap, save the bump pointer and restore it in a
        // `finally` with NO catch clause (the settle order is settleCall's alone), so transient
        // argument memory is reclaimed every call; a pointer return is converted before the reset.
        if needs_strings {
            out.push_str("  const __sp = __wasm.__heap_ptr.value;\n");
            out.push_str("  try {\n");
            out.push_str(&body);
            out.push_str("  } finally {\n");
            out.push_str("    __wasm.__heap_ptr.value = __sp;\n");
            // #493a M2 (F1): the ONE release of the `list[float]` write-back shadows, next to the
            // arena restore. A call that aborts after its marshal (a later param's repr/boundary
            // fault, a trap, an `__ovf` reroute, a raise) never reaches the write-back that takes its
            // shadow; this drops it. Only the entries at or above this call's `__sp` are dropped --
            // the ones THIS call (or a call nested in it) marshalled; an enclosing call's entries are
            // below `__sp` (the bump allocator is monotonic inside a call) and survive a nested
            // call's `finally`.
            if has_wb_shadow {
                out.push_str("    if (__wbShadow.size !== 0) __wbShadowDrop(__sp);\n");
            }
            out.push_str("  }\n");
        } else {
            out.push_str(&body);
        }

        out.push_str("}\n");

        // B1: the two entries of a float-classifying export, both calling the ONE body above; any
        // other export's internal entry is an alias of its single wrapper.
        let internal = format!("__pyx${}", js_export);
        let mut entries = vec![js_export.clone()];
        if float_mode {
            let args = params_str.join(", ");
            let chk = arity_check.trim();
            let chk = if chk.is_empty() {
                String::new()
            } else {
                format!("{chk} ")
            };
            out.push_str(&format!(
                "export function {js_export}({args}) {{ {chk}return __pyk${js_export}(__gIsFloat, {args}); }}\n"
            ));
            out.push_str(&format!(
                "export function {internal}({args}) {{ {chk}return __pyk${js_export}(__gIsFloatX, {args}); }}\n"
            ));
            entries.push(internal);
        } else {
            out.push_str(&format!("export {{ {js_export} as {internal} }};\n"));
        }
        // A.11 C1 (#510, LateClosureAssignmentTest wasm lane): a routed def whose
        // JS binding had to differ from its Python name (a reserved word →
        // `function$`) keeps the PYTHON `__name__` on every entry -- `repr(f)`
        // / `f.__name__` read `__name__ ?? name`, so the sanitised identifier
        // leaked into output exactly as it did for the JS def (emit.rs stamps
        // the same `__name__` on its def; the two lanes must agree).
        if js_export != export.name {
            for e in &entries {
                out.push_str(&format!("{}.__name__ = {:?};\n", e, export.name));
            }
        }

        // #364: attach Python keyword-argument metadata to the exported wrapper
        // so call sites using keyword arguments (`f(a=1, b=2)`) bind correctly
        // through the runtime's __pyCallKw. Without this the wrapper falls
        // through to the legacy trailing-options-object convention, so a kwarg
        // call passes an object as the first positional arg — which then
        // marshals to NaN/garbage and crashes or silently miscompiles. This was
        // the dominant real-code miscompile (kwarg calls of admitted functions).
        // A.11 R25 (#514): the metadata is ALWAYS attached (`[]` for a
        // zero-param kernel, like every compiled def, #490 R1.6a) -- a keyword
        // call then fails at BIND time with CPython's "unexpected keyword
        // argument", never as a positional-count error after the carrier.
        {
            let names = export
                .params
                .iter()
                .enumerate()
                // a positional-only name is a `String` object: it prints as the name and equals no keyword
                // (the runtime's `__pyPosOnly`, written out: the glue imports nothing for it)
                .map(|(i, (n, _))| {
                    if i < export.pos_only {
                        format!("Object({n:?})")
                    } else {
                        format!("{n:?}")
                    }
                })
                .collect::<Vec<_>>()
                .join(", ");
            for e in &entries {
                out.push_str(&format!(
                    "__PY_STAMP_glue.own({}).__pyparams__ = [{}];\n",
                    e, names
                ));
                // A.11 R25 (#514): the trailing-defaults count __pyKwArgs derives the
                // required slots from -- the twin (the compiled def) carries it.
                if has_twins {
                    out.push_str(&format!(
                        "if (__jsfb.{js_export}.__pyndef__) {e}.__pyndef__ = __jsfb.{js_export}.__pyndef__;\n"
                    ));
                }
            }
        }
    }

    check_glue_names(&out, twin_span)?;
    Ok((out, sites))
}

// #688 paired control: a helper the emitter does not have today, added in a test build only
// (`glue_name_controls`); a def of that name must be refused with the key.
#[cfg(test)]
thread_local! {
    pub(crate) static EXTRA_HELPER: std::cell::Cell<Option<&'static str>> =
        const { std::cell::Cell::new(None) };
}

/// The refusal key of a routed def (or a hoisted twin import) whose JS name is also a top-level name
/// the glue itself declares (#688).
pub const GLUE_NAME_KEY: &str = "wasm-glue-name";

/// #688: THE name check of the glue, at its one emission point, for every target. The glue's
/// top-level declarations -- its helpers (`__wasm`, `__jsfb`, `settleCall`, `__check_err`, ...), the
/// twin module's hoisted imports, and the export wrapper of every routed def (`export function
/// <name>`, whose name is the Python name) -- share ONE module scope, so a def named like a helper
/// makes the module fail to load (`Identifier ... has already been declared`). The names are read
/// from the generated text itself (every column-0 declaration outside the twin IIFE, whose body is a
/// nested scope), not from a list, so a helper added later is covered. A name declared twice is
/// refused with the key [`GLUE_NAME_KEY`], naming it; a glue with no duplicate is returned unchanged.
pub fn check_glue_names(glue: &str, twin_span: Option<(usize, usize)>) -> Result<(), String> {
    let mut seen = BTreeSet::new();
    let mut dup = BTreeSet::new();
    let mut at = 0;
    for line in glue.split_inclusive('\n') {
        let start = at;
        at += line.len();
        if twin_span.is_some_and(|(a, b)| start >= a && start < b) {
            continue;
        }
        for name in top_level_declared_names(line) {
            if !seen.insert(name.clone()) {
                dup.insert(name);
            }
        }
    }
    match dup.into_iter().next() {
        None => Ok(()),
        Some(name) => Err(format!(
            "{GLUE_NAME_KEY}: `{name}` is the name of a top-level helper the WASM glue declares; a \
             function routed to WASM cannot use it (rename the function, or compile with --target js)"
        )),
    }
}

/// The binding names a column-0 line of the glue declares in the module scope: `[export ]
/// [async ]function[*] N`, `[export ](const|let|var|class) N`, and the local names of an `import`
/// (`import N from`, `import * as N from`, `import { a, b as N } from`).
pub(crate) fn top_level_declared_names(line: &str) -> Vec<String> {
    // The name as the JS lexer reads it (ECMA-262 IdentifierName, maximal munch): in the valid JS
    // the emitter writes, the character after a name starts white space, a line terminator or a
    // punctuator, and every punctuator is ASCII. So the name runs to the first such character; `$`,
    // `_` and `\` (an escape) are part of it, and so is every non-ASCII character of a name
    // (`ID_Continue` letters, marks, U+00B7, U+200C / U+200D), whatever the Unicode version.
    fn ident(s: &str) -> Option<String> {
        let n: String = s
            .chars()
            .take_while(|&c| {
                !(c.is_whitespace()
                    || c == '\u{feff}'
                    || (c.is_ascii_punctuation() && !matches!(c, '$' | '_' | '\\')))
            })
            .collect();
        (!n.is_empty()).then_some(n)
    }
    if let Some(rest) = line.strip_prefix("import ") {
        let head = rest.split(" from ").next().unwrap_or("");
        let mut out = Vec::new();
        let (default, braced) = match head.find('{') {
            Some(i) => (&head[..i], head[i + 1..].split('}').next().unwrap_or("")),
            None => (head, ""),
        };
        for part in default.split(',') {
            let p = part.trim();
            if let Some(n) = p.strip_prefix("* as ").and_then(ident).or_else(|| ident(p)) {
                out.push(n);
            }
        }
        for item in braced.split(',') {
            let item = item.trim();
            let local = item.rsplit(" as ").next().unwrap_or(item).trim();
            if let Some(n) = ident(local) {
                out.push(n);
            }
        }
        return out;
    }
    let l = line.strip_prefix("export ").unwrap_or(line);
    let l = l.strip_prefix("async ").unwrap_or(l);
    for kw in [
        "function* ",
        "function ",
        "const ",
        "let ",
        "var ",
        "class ",
    ] {
        if let Some(rest) = l.strip_prefix(kw) {
            return ident(rest.trim_start()).into_iter().collect();
        }
    }
    Vec::new()
}

/// Universal-environment loader for the `js+wasm` target. Works in:
///   - Browsers (fetch + instantiateStreaming, with arrayBuffer fallback)
///   - Cloudflare Workers (fetch — same path as browsers)
///   - Deno (fetch with file: support)
///   - Node 18+ (fs.readFile via dynamic import — fetch in Node doesn't
///     support file: URLs, so we detect Node and read the bytes directly)
///
/// The Node detection uses `globalThis.process?.versions?.node`, which is
/// safe to evaluate in every environment (returns undefined elsewhere).
/// We branch on Node first because Node *does* have a `fetch` global but
/// it can't load file: URLs, which is what `import.meta.url` resolves to
/// for sibling files.
fn emit_loader_browser(
    out: &mut String,
    wasm_filename: &str,
    math_imports: &BTreeSet<String>,
    needs_dicts: bool,
) -> GlueSites {
    out.push_str("const __wasm = await (async () => {\n");
    out.push_str(&render_imports_object(math_imports, needs_dicts));
    // SECURITY (#4): `wasm_filename` is output-stem-derived. A `'` or newline
    // in it would break out of the single-quoted URL argument and inject JS at
    // module scope. Serialize it as a JS single-quoted string literal.
    out.push_str("  const url = ");
    let url_start = out.len();
    out.push_str(&format!(
        "new URL({}, import.meta.url)",
        js_single_quoted(wasm_filename)
    ));
    let wasm_url = (url_start, out.len());
    out.push_str(";\n");
    // Node path: detect via process.versions.node, dynamic-import node:fs.
    out.push_str("  const isNode = typeof globalThis.process !== 'undefined'\n");
    out.push_str("    && globalThis.process.versions != null\n");
    out.push_str("    && typeof globalThis.process.versions.node === 'string';\n");
    // M2.1 (codex m2 blocker): COMPILE -> CHECK -> INSTANTIATE. Every branch only
    // COMPILES (`WebAssembly.compile[Streaming]` never runs the start function);
    // the ABI check runs on that `WebAssembly.Module`, and only a module that
    // passed is instantiated (instantiation is what runs `start`). Mirrors the
    // tab shim (`list_buffer.mjs::instantiate`) ordering exactly.
    out.push_str("  let __module;\n");
    out.push_str("  if (isNode) {\n");
    let mut node_imports = Vec::new();
    for (binding, spec) in [
        ("readFile", "node:fs/promises"),
        ("fileURLToPath", "node:url"),
    ] {
        out.push_str(&format!("    const {{ {binding} }} = await import("));
        let literal = js_single_quoted(spec);
        node_imports.push(GlueSpecifier {
            spec: spec.to_string(),
            start: out.len(),
            end: out.len() + literal.len(),
            literal: literal.clone(),
        });
        out.push_str(&literal);
        out.push_str(");\n");
    }
    out.push_str("    const bytes = ");
    let read_start = out.len();
    out.push_str("await readFile(fileURLToPath(url))");
    let node_read = (read_start, out.len());
    out.push_str(";\n");
    out.push_str("    __module = await WebAssembly.compile(bytes);\n");
    // Browser/Workers/Deno: fetch with streaming compilation when available.
    out.push_str("  } else if (typeof WebAssembly.compileStreaming === 'function') {\n");
    out.push_str("    __module = await WebAssembly.compileStreaming(fetch(url));\n");
    out.push_str("  } else {\n");
    out.push_str("    const bytes = await fetch(url).then(r => r.arrayBuffer());\n");
    out.push_str("    __module = await WebAssembly.compile(bytes);\n");
    out.push_str("  }\n");
    emit_check_then_instantiate(out);
    GlueSites {
        wasm_url,
        node_imports,
        node_read,
    }
}

/// The shared tail of every loader (M2.1, codex m2 blocker): the ABI check on the
/// COMPILED module, then — and only then — instantiation. A wrong-ABI module whose
/// `start` function traps or never returns is refused BEFORE it can run.
fn emit_check_then_instantiate(out: &mut String) {
    out.push_str("  __checkPythsAbi(__module);\n");
    out.push_str("  const __instance = await WebAssembly.instantiate(__module, imports);\n");
    out.push_str("  return __instance.exports;\n");
    out.push_str("})();\n");
}

/// Cloudflare Workers loader: WASM bytes embedded as base64. Workers cannot
/// fetch sibling files at module scope, so we inline the binary.
fn emit_loader_workers(
    out: &mut String,
    wasm_bytes: &[u8],
    math_imports: &BTreeSet<String>,
    needs_dicts: bool,
) {
    let b64 = base64_encode(wasm_bytes);
    out.push_str(&format!("const __WASM_BYTES_B64 = \"{}\";\n", b64));
    out.push_str("const __wasm_bytes = (() => {\n");
    out.push_str("  const bin = atob(__WASM_BYTES_B64);\n");
    out.push_str("  const arr = new Uint8Array(bin.length);\n");
    out.push_str("  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);\n");
    out.push_str("  return arr;\n");
    out.push_str("})();\n");
    out.push_str("const __wasm = await (async () => {\n");
    out.push_str(&render_imports_object(math_imports, needs_dicts));
    out.push_str("  const __module = await WebAssembly.compile(__wasm_bytes);\n");
    emit_check_then_instantiate(out);
}

/// WASI loader for Node.js. Uses `node:wasi` and `node:fs` to load and
/// instantiate the module with `wasi_snapshot_preview1` imports.
fn emit_loader_wasi(
    out: &mut String,
    wasm_filename: &str,
    math_imports: &BTreeSet<String>,
    needs_dicts: bool,
) {
    out.push_str("import { WASI } from 'node:wasi';\n");
    out.push_str("import { readFile } from 'node:fs/promises';\n");
    out.push_str("import { fileURLToPath } from 'node:url';\n");
    out.push('\n');
    out.push_str("const __wasm = await (async () => {\n");
    out.push_str("  const wasi = new WASI({\n");
    out.push_str("    version: 'preview1',\n");
    out.push_str("    args: process.argv,\n");
    out.push_str("    env: process.env,\n");
    out.push_str("  });\n");
    out.push_str(&render_imports_object(math_imports, needs_dicts));
    out.push_str("  imports.wasi_snapshot_preview1 = wasi.wasiImport;\n");
    // SECURITY (#4): `wasm_filename` is output-stem-derived. A `'` or newline
    // in it would break out of the single-quoted URL argument and inject JS at
    // module scope. Serialize it as a JS single-quoted string literal.
    out.push_str(&format!(
        "  const url = new URL({}, import.meta.url);\n",
        js_single_quoted(wasm_filename)
    ));
    out.push_str("  const bytes = await readFile(fileURLToPath(url));\n");
    out.push_str("  const __module = await WebAssembly.compile(bytes);\n");
    emit_check_then_instantiate(out);
}

/// Deno loader: Deno.readFile + WebAssembly.compile → ABI check → instantiate.
fn emit_loader_deno(
    out: &mut String,
    wasm_filename: &str,
    math_imports: &BTreeSet<String>,
    needs_dicts: bool,
) {
    out.push_str("const __wasm = await (async () => {\n");
    out.push_str(&render_imports_object(math_imports, needs_dicts));
    // SECURITY (#4): `wasm_filename` is output-stem-derived. A `'` or newline
    // in it would break out of the single-quoted URL argument and inject JS at
    // module scope. Serialize it as a JS single-quoted string literal.
    out.push_str(&format!(
        "  const url = new URL({}, import.meta.url);\n",
        js_single_quoted(wasm_filename)
    ));
    out.push_str("  const bytes = await Deno.readFile(url);\n");
    out.push_str("  const __module = await WebAssembly.compile(bytes);\n");
    emit_check_then_instantiate(out);
}

/// Append a CF Workers `fetch` handler that exposes the compiled exports
/// over HTTP. Each export is reachable at `GET /<name>?<param>=<value>&...`
/// returning the result as JSON: `{ result: <value> }`.
pub fn append_workers_fetch_handler(out: &mut String, exports: &[WasmExportInfo]) {
    out.push('\n');
    out.push_str("export default {\n");
    out.push_str("  async fetch(request) {\n");
    out.push_str("    try {\n");
    out.push_str("      const url = new URL(request.url);\n");
    out.push_str("      const path = url.pathname.replace(/^\\//, '');\n");
    out.push_str("      const params = url.searchParams;\n");
    out.push_str("      const exports = {\n");
    for (i, e) in exports.iter().enumerate() {
        let names: Vec<String> = e
            .params
            .iter()
            .map(|(n, ty)| {
                format!(
                    "{}(params.get('{}'))",
                    match ty {
                        WasmType::I64 | WasmType::I32 => "Number",
                        WasmType::F64 => "Number",
                        WasmType::Ptr => "String",
                        // Collections via fetch handler are passed through as JSON.parse
                        _ => "JSON.parse",
                    },
                    n
                )
            })
            .collect();
        let comma = if i + 1 < exports.len() { "," } else { "" };
        // #439: the route KEY keeps the raw Python name (a legal object key /
        // HTTP path), but the CALL targets the exported wrapper, whose name is
        // reserved-word-sanitized above (`default` → `default$`).
        out.push_str(&format!(
            "        {}: () => {}({}){}\n",
            e.name,
            sanitize_js_param(&e.name),
            names.join(", "),
            comma
        ));
    }
    out.push_str("      };\n");
    out.push_str("      const fn = exports[path];\n");
    out.push_str("      if (!fn) {\n");
    out.push_str("        return new Response(JSON.stringify({ available: Object.keys(exports) }), { status: 404, headers: { 'content-type': 'application/json' } });\n");
    out.push_str("      }\n");
    out.push_str("      const result = fn();\n");
    out.push_str("      return new Response(JSON.stringify({ result }), { headers: { 'content-type': 'application/json' } });\n");
    out.push_str("    } catch (e) {\n");
    out.push_str("      return new Response(JSON.stringify({ error: e.message, name: e.name }), { status: 400, headers: { 'content-type': 'application/json' } });\n");
    out.push_str("    }\n");
    out.push_str("  }\n");
    out.push_str("};\n");
}

/// Standard base64 encoder. Avoid pulling in the `base64` crate for one helper.
fn base64_encode(input: &[u8]) -> String {
    const CHARS: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    let mut i = 0;
    while i + 3 <= input.len() {
        let n = ((input[i] as u32) << 16) | ((input[i + 1] as u32) << 8) | (input[i + 2] as u32);
        out.push(CHARS[((n >> 18) & 0x3F) as usize] as char);
        out.push(CHARS[((n >> 12) & 0x3F) as usize] as char);
        out.push(CHARS[((n >> 6) & 0x3F) as usize] as char);
        out.push(CHARS[(n & 0x3F) as usize] as char);
        i += 3;
    }
    let rem = input.len() - i;
    if rem == 1 {
        let n = (input[i] as u32) << 16;
        out.push(CHARS[((n >> 18) & 0x3F) as usize] as char);
        out.push(CHARS[((n >> 12) & 0x3F) as usize] as char);
        out.push('=');
        out.push('=');
    } else if rem == 2 {
        let n = ((input[i] as u32) << 16) | ((input[i + 1] as u32) << 8);
        out.push(CHARS[((n >> 18) & 0x3F) as usize] as char);
        out.push(CHARS[((n >> 12) & 0x3F) as usize] as char);
        out.push(CHARS[((n >> 6) & 0x3F) as usize] as char);
        out.push('=');
    }
    out
}

/// The JS-side element-kind tag for a list's element type. Drives the
/// `DataView` accessor (`f64`/`i64`/`i32`) and element width in the
/// `__list_to_wasm` / `__list_from_wasm` marshallers. Nested collections and
/// strings are stored as i32 pointers into linear memory.
pub(crate) fn list_elem_kind(inner: &WasmType) -> &'static str {
    match inner {
        WasmType::F64 => "f64",
        WasmType::I64 => "i64",
        // bool / nested-ptr / str-ptr all live in an i32 slot.
        _ => "i32",
    }
}

/// Some export takes or returns a `list[...]` (the ONE marshaller set is emitted then).
fn uses_list_boundary(exports: &[WasmExportInfo]) -> bool {
    exports.iter().any(|e| {
        e.params
            .iter()
            .any(|(_, ty)| matches!(ty, WasmType::PtrList(_)))
            || matches!(e.return_type, Some(WasmType::PtrList(_)))
    })
}

fn is_i64_boundary(ty: &WasmType) -> bool {
    matches!(ty, WasmType::I64)
        || matches!(ty, WasmType::PtrList(inner) if matches!(**inner, WasmType::I64))
}

// #493a M2 (C6/C17): the ONE text of the f64 float-repr rules the glue emits. `__gIsFloat`'s and
// `__gIsFloatX`'s first disjuncts, `__f64Box`, and the list marshallers' inlined copies (the
// `__list_to_wasm` fast test = `__gIsFloatX`'s disjunct, the `__list_write_back` shadow arm) are all
// built from these, so an inlined fast path cannot drift from the helper it inlines;
// `bridge_test.rs` pins the emitted equivalence.
/// A non-integer JS Number (NaN / +-Infinity included): by itself a Python float in COMPILED code,
/// where an integer-valued float is boxed `__pyF` -- the runtime authority `__isFloat`'s first
/// disjunct, verbatim (`__gIsFloatX`, the internal `__pyx$<name>` entry; B1). It is also the
/// `__list_to_wasm` f64 fast test: the subset BOTH rules admit, so the inline test can never admit
/// what the entry's own classifier would refuse.
fn js_exact_float_number(x: &str) -> String {
    format!("(typeof {x} === \"number\" && !Number.isInteger({x}))")
}
/// B1: an export whose arguments are float-classified (a `float` or `list[float]` param) gets
/// two entries, public (host rule) and internal (exact rule), off one body.
fn float_entry_mode(e: &WasmExportInfo) -> bool {
    e.params
        .iter()
        .any(|(_, ty)| matches!(ty, WasmType::F64) || is_f64_list(ty))
}
/// An f64 read back from WASM that `__f64Box` boxes (an integer value; NaN/inf are non-integer).
fn js_f64_needs_box(v: &str) -> String {
    format!("Number.isInteger({v})")
}
/// The box `__f64Box` allocates for such a value.
fn js_f64_box_int(v: &str) -> String {
    format!("new __PyFloatW({v})")
}

fn is_f64_list(ty: &WasmType) -> bool {
    matches!(ty, WasmType::PtrList(inner) if matches!(**inner, WasmType::F64))
}

/// Emit the `__list_to_wasm` / `__list_from_wasm` marshallers. Mirrors the
/// in-WASM list layout produced by `emit_list_literal`:
///   `[i32 length][i32 capacity][elements...]` (header 8 bytes, elements at
///   their natural width: f64/i64 → 8 bytes, i32 → 4 bytes).
fn emit_list_helpers(out: &mut String) {
    out.push('\n');
    // __list_to_wasm allocates via the module's bump allocator (__alloc). The
    // memory is transient: each exported wrapper saves/restores __heap_ptr
    // around the call (arena scope), so this argument memory is reclaimed when
    // the call returns — repeated calls do not accumulate (B-034). The fresh
    // `DataView(__wasm.memory.buffer)` below is created AFTER __alloc (which may
    // grow memory and detach the old buffer), so it always covers `ptr`.
    // #493a M2 perf (Fable review mitigation): the element-kind dispatch is hoisted OUT of the
    // per-element loop -- one loop per kind -- and every loop computes the element offset from one
    // `base`. The per-element checks, their order and their messages are unchanged.
    // The per-call shadow of a `list[float]` holding a boxed float (pointer -> the marshalled element
    // bytes): set by `__list_to_wasm`, taken by `__list_write_back` at the SAME pointer in the SAME
    // call (a list param's write-back reads the pointer its own marshal returned).
    // Lifetime: an entry lives for ONE call. The write-back takes it; the exported wrapper's arena
    // `finally` drops whatever an aborted call left (`__wbShadowDrop(__sp)`: the entries at or above
    // the call's arena base), so no entry outlives its call, raising or not.
    out.push_str("const __wbShadow = new Map();\n");
    out.push_str("function __wbShadowDrop(sp) { for (const p of __wbShadow.keys()) if (p >= sp) __wbShadow.delete(p); }\n");
    out.push_str("function __list_to_wasm(arr, kind, isF) {\n");
    out.push_str("  const n = arr.length;\n");
    out.push_str("  const esize = kind === 'i32' ? 4 : 8;\n");
    // W1 (#509/#504): THE aligned-allocation rule (`__pyAlloc8`, settle_call.js), the same as every
    // other host's list arm (this DataView marshaller is unaligned-safe; the one rule keeps every
    // host's element block at the same 8-aligned offset).
    out.push_str("  const ptr = __pyAlloc8(__wasm, 8 + n * esize);\n");
    out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
    out.push_str("  view.setInt32(ptr, n, true);\n");
    out.push_str("  view.setInt32(ptr + 4, n, true);\n");
    out.push_str("  const base = ptr + 8;\n");
    // #493a M2 (A4/E.2): each element must be EXACTLY its annotated repr (a float typed array is
    // exact by construction); a mismatch is `__gReprFault` (the twin, or a loud TypeError on a
    // twinless target). The E.16 element range arm stays in front of it.
    out.push_str("  if (kind === 'f64') {\n");
    out.push_str("    if (arr instanceof Float64Array || arr instanceof Float32Array) {\n");
    out.push_str(
        "      for (let i = 0; i < n; i++) view.setFloat64(base + i * 8, arr[i], true);\n",
    );
    out.push_str("    } else {\n");
    out.push_str("      let boxed = false;\n");
    out.push_str("      for (let i = 0; i < n; i++) {\n");
    out.push_str("        const e = arr[i];\n");
    // B1: `isF` is the calling ENTRY's float classifier (`__gIsFloat`, the host rule, from the
    // public export; `__gIsFloatX`, the exact rule, from the module-internal `__pyx$<name>`). The
    // inline fast test is the exact rule's first disjunct (a non-integer Number), which BOTH rules
    // admit; anything else asks `isF` itself. Only a non-Number that passes (a boxed PyFloat) is
    // `boxed` (shadowed); a plain integer-valued Number admitted by the host rule is written back as
    // `__f64Box(v)`, the runtime's float repr of the value it denoted.
    out.push_str(&format!("        if (!{}) {{ if (!isF(e)) throw __gReprFault('TypeError: a list[float] element is not exactly a float (a repr mismatch: rerouted to the exact JS twin, or refused where there is none)'); if (typeof e !== \"number\") boxed = true; }}\n", js_exact_float_number("e")));
    out.push_str("        view.setFloat64(base + i * 8, e, true);\n");
    out.push_str("      }\n");
    // a list holding a boxed float leaves a copy of the elements it marshalled, for
    // `__list_write_back`'s fast reject of the slots the kernel wrote (a PERFORMANCE filter only:
    // the write-back's keep-in-place test does not trust it, see there)
    out.push_str("      if (boxed) __wbShadow.set(ptr, new DataView(view.buffer.slice(base, base + n * 8))); else __wbShadow.delete(ptr);\n");
    out.push_str("    }\n");
    // i64 elements: `DataView.setBigInt64` silently wraps mod 2**64 (ES
    // ToBigInt64), so an element past i64 would cross the boundary as a
    // silently WRONG value — the same hazard `__i64Oob` guards for scalar
    // args, which the pre-guard marshaller missed (PoC: pick([2**63+7])
    // returned -9223372036854775801). Guard here and throw PythsBoundaryFault:
    // a boundary marshalling fault, so settleCall's step 0 transparently re-runs
    // the call on the exact JS twin (js+wasm), and edge targets fail loud
    // (`throw-range`) — never a wrapped element.
    out.push_str("  } else if (kind === 'i64') {\n");
    out.push_str("    for (let i = 0; i < n; i++) {\n");
    out.push_str("      const e = arr[i];\n");
    // E.16 (#493a M2 review): the ONE range predicate `__i64Oob` covers BOTH int carriers -- a
    // BigInt AND an integer Number (an interop `1e19` is an int by the authority and would otherwise
    // reach `setBigInt64`, which wraps mod 2**64 silently).
    out.push_str("      if (__i64Oob(e)) throw new PythsBoundaryFault('OverflowError: list element exceeds the i64 range of the WASM fast path');\n");
    out.push_str("      if (!__gIsInt(e)) throw __gReprFault('TypeError: a list[int] element is not exactly an int (a repr mismatch: rerouted to the exact JS twin, or refused where there is none)');\n");
    out.push_str(
        "      view.setBigInt64(base + i * 8, typeof e === 'bigint' ? e : BigInt(e), true);\n",
    );
    out.push_str("    }\n");
    out.push_str("  } else {\n");
    out.push_str("    for (let i = 0; i < n; i++) {\n");
    out.push_str("      const e = arr[i];\n");
    out.push_str("      if (typeof e !== 'boolean') throw __gReprFault('TypeError: a list[bool] element is not exactly a bool (a repr mismatch: rerouted to the exact JS twin, or refused where there is none)');\n");
    out.push_str("      view.setInt32(base + i * 4, e ? 1 : 0, true);\n");
    out.push_str("    }\n");
    out.push_str("  }\n");
    out.push_str("  return ptr;\n");
    out.push_str("}\n");
    out.push('\n');
    out.push_str("function __list_from_wasm(ptr, kind) {\n");
    out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
    out.push_str("  const n = view.getInt32(ptr, true);\n");
    // the list returned to Python is allocated here (`PyList_New`): it carries the creation stamp
    out.push_str("  const out = __PY_STAMP_glue.fresh(new Array(n));\n");
    out.push_str("  const base = ptr + 8;\n");
    out.push_str("  if (kind === 'f64') { for (let i = 0; i < n; i++) out[i] = __f64Box(view.getFloat64(base + i * 8, true)); }\n");
    out.push_str("  else if (kind === 'i64') { for (let i = 0; i < n; i++) { const v = view.getBigInt64(base + i * 8, true); out[i] = (v >= -9007199254740991n && v <= 9007199254740991n) ? Number(v) : v; } }\n");
    out.push_str(
        "  else { for (let i = 0; i < n; i++) out[i] = view.getInt32(base + i * 4, true); }\n",
    );
    out.push_str("  return out;\n");
    out.push_str("}\n");
    out.push('\n');
    // #484: SYMMETRIC marshalling. `__list_to_wasm` copies a mutable `list`
    // parameter INTO linear memory; on return the (possibly in-place-mutated)
    // buffer must be copied BACK into the SAME JS array so an out-parameter
    // fill kernel (the only way to get array output out of a scalar-return
    // @wasm kernel — #364) is visible to the caller, exactly as CPython's
    // aliasing semantics make it. This is the inverse of `__list_to_wasm`, but
    // it MUTATES `arr` in place (not a fresh array like `__list_from_wasm`), so
    // the caller's binding observes the write — the ONE write-back authority
    // for every element kind (i64 / f64 / i32-bool). FIXED-CAPACITY CONTRACT: a
    // length-changing mutation cannot be reflected into the fixed-cap buffer, so
    // a changed length header is refused LOUDLY (never a silent truncation);
    // length-changing list methods (append/pop/clear/extend) are already refused
    // at WASM admission and stay on the faithful JS path, so this guard is the
    // belt-and-suspenders second layer. The i32 branch yields real booleans: the
    // only admitted i32-element list is `list[bool]` (#364), whose element repr
    // is a Python bool — matching the pure-JS twin so the glue and JS paths agree.
    out.push_str("function __list_write_back(arr, ptr, kind) {\n");
    out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
    out.push_str("  const n = view.getInt32(ptr, true);\n");
    out.push_str("  if (n !== arr.length) throw new Error('PythScribe: @wasm out-parameter list length changed (' + arr.length + ' -> ' + n + '); a fixed-capacity linear-memory buffer cannot reflect a length-changing mutation \u{2014} compile with --target js for that kernel');\n");
    // `typed` = the caller passed a TypedArray (the low-level channel, e.g.
    // BigInt64Array for list[int]) rather than a plain Array. A BigInt64Array
    // element MUST be assigned a BigInt (a Number throws), and a plain Array
    // wants the JS-idiomatic value (Number-in-safe-range for a Python int repr,
    // a real boolean for list[bool]). Distinguishing them keeps write-back from
    // breaking a valid read-only call made with a typed array (no silent drop,
    // no spurious throw).
    out.push_str("  const typed = ArrayBuffer.isView(arr);\n");
    out.push_str("  const base = ptr + 8;\n");
    out.push_str("  if (kind === 'f64') {\n");
    out.push_str("    const sh = __wbShadow.get(ptr);\n");
    out.push_str("    __wbShadow.delete(ptr);\n");
    out.push_str("    if (typed) { for (let i = 0; i < n; i++) arr[i] = view.getFloat64(base + i * 8, true); }\n");
    // #493a M2 (E.2): a plain array's element is written as `__f64Box(v)` -- a non-integer `v` as
    // itself, an integer-valued `v` as a boxed float. The box is only ALLOCATED when the slot does not
    // already hold exactly that float: an element that carries the `__pyfloat__` brand and whose
    // value (`valueOf()`, the read of the runtime value authority) is `v` bit-for-bit (`Object.is`:
    // -0.0 and 0.0 differ) is left in place -- an element the kernel did not write keeps its float,
    // as CPython's list keeps its object. That keep-in-place test reads the slot's CURRENT element,
    // so value and repr are those of `__f64Box(v)` in every case, an aliased slot included. The
    // shadow `sh` (the elements `__list_to_wasm` marshalled, recorded only when one was boxed) is a
    // fast REJECT in front of it: a slot whose bits differ from the shadow was written by the kernel
    // and is boxed without the test. No shadow -> no slot is kept (every integer-valued slot is boxed).
    // IDENTITY RULE (the write-back contract): a slot the kernel did NOT write keeps the caller's
    // object, as CPython's list keeps its object. A slot the kernel wrote with bit-identical bits
    // (e.g. `xs[i] = xs[i] * 1.0`) ALSO keeps the old object, where CPython stores a freshly allocated
    // float: the value and repr agree, only `is` can tell, and float identity is not a CPython
    // contract (an implementation detail of its allocator, never a language guarantee). A slot the
    // kernel wrote with different bits gets a fresh box (or the bare Number for a non-integer value).
    out.push_str("    else if (sh === undefined || sh.byteLength !== n * 8) { for (let i = 0; i < n; i++) arr[i] = __f64Box(view.getFloat64(base + i * 8, true)); }\n");
    out.push_str("    else {\n");
    out.push_str("      for (let i = 0; i < n; i++) {\n");
    out.push_str("        const v = view.getFloat64(base + i * 8, true);\n");
    out.push_str(&format!(
        "        if (!{}) {{ arr[i] = v; continue; }}\n",
        js_f64_needs_box("v")
    ));
    out.push_str("        if (Object.is(sh.getFloat64(i * 8, true), v)) { const e = arr[i]; if (e != null && e.__pyfloat__ === true && Object.is(e.valueOf(), v)) continue; }\n");
    out.push_str(&format!("        arr[i] = {};\n", js_f64_box_int("v")));
    out.push_str("      }\n");
    out.push_str("    }\n");
    out.push_str("  } else if (kind === 'i64') {\n");
    out.push_str("    if (typed) { for (let i = 0; i < n; i++) arr[i] = view.getBigInt64(base + i * 8, true); }\n");
    out.push_str("    else { for (let i = 0; i < n; i++) { const v = view.getBigInt64(base + i * 8, true); arr[i] = (v >= -9007199254740991n && v <= 9007199254740991n) ? Number(v) : v; } }\n");
    out.push_str("  } else {\n");
    out.push_str("    if (typed) { for (let i = 0; i < n; i++) arr[i] = view.getInt32(base + i * 4, true); }\n");
    out.push_str("    else { for (let i = 0; i < n; i++) arr[i] = view.getInt32(base + i * 4, true) !== 0; }\n");
    out.push_str("  }\n");
    out.push_str("}\n");
}

/// Whether any export takes an `Array[dtype, ndim]` param (so the glue must
/// define the typed-array marshalling helpers). Array RETURNS are refused at
/// admission (#377 → M6), so only params matter here.
fn uses_array_boundary(exports: &[WasmExportInfo]) -> bool {
    exports.iter().any(|e| {
        e.params
            .iter()
            .any(|(_, ty)| matches!(ty, WasmType::PtrArray { .. }))
    })
}

/// Emit `__array_to_wasm` / `__array_write_back` — the js+wasm TYPED-ARRAY
/// marshallers (M2a-3b). They byte-agree with the SERVER channel
/// `pythscribe/runtime/array_buffer.py` and the codegen's `PtrArray` load/store
/// (`emit.rs`): the 16-byte ×8 header `[dtype tag:i32 @0][ndim:i32 @4]
/// [shape0:i32 @8][pad:i32 @12]` with the element region at ptr+16, row-major.
/// The dtype tag codes are `ArrayDtype` declaration order
/// (int32=0, int64=1, float32=2, float64=3, uint8=4) — the SAME single source as
/// `array_buffer.DTYPE_TAG`.
///
/// The TOTAL runtime check (requirements B1) lives in `__array_to_wasm`: the JS
/// buffer MUST be a `TypedArray` whose constructor and `BYTES_PER_ELEMENT` match
/// the compiled-for dtype, and ndim must be 1 or 2 — else it throws a `PythsBoundaryFault` (a
/// `RangeError`), which settleCall's step 0 reroutes to the exact JS twin
/// (a twinless edge target surfaces the loud error). A dtype/width/ndim mismatch
/// is therefore NEVER flat-copied and read at the wrong width (no silent misread).
/// The element region is crossed in ONE bulk `.set()` each way — "buffer, not
/// elements".
fn emit_array_helpers(out: &mut String) {
    out.push('\n');
    // dtype metadata: TypedArray ctor + element width + the header dtype tag.
    // BigInt64Array elements are BigInt; the others are Number. Kept in
    // `ArrayDtype` declaration order so the tag == the array index it is defined
    // at is coincidental — the tag is written EXPLICITLY.
    out.push_str("const __ARR_DTYPES = {\n");
    out.push_str("  int32:   { ctor: Int32Array,    esize: 4, tag: 0 },\n");
    out.push_str("  int64:   { ctor: BigInt64Array, esize: 8, tag: 1 },\n");
    out.push_str("  float32: { ctor: Float32Array,  esize: 4, tag: 2 },\n");
    out.push_str("  float64: { ctor: Float64Array,  esize: 8, tag: 3 },\n");
    out.push_str("  uint8:   { ctor: Uint8Array,    esize: 1, tag: 4 },\n");
    out.push_str("};\n");
    out.push('\n');
    // A single admitted-dtype TypedArray row check (shared by 1-D and each 2-D
    // row): the buffer must be a TypedArray of EXACTLY the compiled-for dtype
    // (constructor + BYTES_PER_ELEMENT). A plain Array, a wrong-dtype TypedArray
    // or a DataView is refused — RangeError → the #364 ladder reroutes to the JS
    // twin; never flat-copied and read at the wrong width (the silent-misread
    // class the server `check_array_buffer` also bars).
    out.push_str("function __arrRowOk(row, d) {\n");
    out.push_str("  return ArrayBuffer.isView(row) && row.constructor === d.ctor && row.BYTES_PER_ELEMENT === d.esize;\n");
    out.push_str("}\n");
    out.push('\n');
    // __array_to_wasm(arr, dtype, ndim): the TOTAL runtime check + bulk copy in.
    // ndim=1: `arr` is a flat TypedArray. ndim=2: `arr` is an Array of `nrows`
    // rows, each a TypedArray of the compiled-for dtype, all of equal length
    // `ncols` (rectangular / C-contiguous). A non-{1,2} ndim, a wrong row type,
    // or a ragged 2-D input is a boundary fault (RangeError → twin).
    out.push_str("function __array_to_wasm(arr, dtype, ndim) {\n");
    out.push_str("  const d = __ARR_DTYPES[dtype];\n");
    out.push_str("  let nrows, ncols, n;\n");
    out.push_str("  if (ndim === 1) {\n");
    // W1 r9 (Codex r8 B2): a value that is no buffer at all is a repr mismatch of CPython's KIND (`TypeError`:
    // `first_a_float64(None)` is "'NoneType' object is not subscriptable"), through `__gReprFault`: the exact twin on a
    // twin-bearing module, a loud TypeError with this pinned message on a twinless one; its kind is named without a
    // hook (`typeof`). A buffer of the wrong dtype/width keeps the boundary fault below.
    out.push_str("    if (!ArrayBuffer.isView(arr)) throw __gReprFault('TypeError: pythscribe: Array[' + dtype + '] expects a ' + d.ctor.name + ' buffer; got ' + (arr === null ? 'null' : typeof arr) + ', which is not a buffer \u{2014} refused, never read');\n");
    out.push_str("    if (!__arrRowOk(arr, d)) {\n");
    // (a view always names its constructor: the r1-r8 `: typeof arr` arm, for a non-view, is unreachable here)
    out.push_str("      const got = arr.constructor && arr.constructor.name;\n");
    out.push_str("      throw new PythsBoundaryFault('pythscribe: Array[' + dtype + '] expects a ' + d.ctor.name + ' buffer (dtype/width match); got ' + got + ' \u{2014} refused (rerouted to the JS path, never read at the wrong width)');\n");
    out.push_str("    }\n");
    out.push_str("    nrows = arr.length; ncols = 0; n = arr.length;\n");
    // W1 r9 (Codex r8 B3): the 2-D arm is the `else`: the emitter writes `ndim` as the literal 1 or 2 (asserted at both
    // call sites), so the r1-r8 `else` arm refusing any other ndim was dead code, and is deleted.
    out.push_str("  } else {\n");
    // A 2-D array crosses as an Array of same-dtype rows. A flat TypedArray, a
    // non-array, a ragged shape, or a wrong row dtype is refused (no silent
    // strided / wrong-width read — the server `check_array_buffer` bars the same).
    out.push_str("    if (!Array.isArray(arr)) throw __gReprFault('TypeError: pythscribe: Array[' + dtype + ', 2] expects an array of ' + d.ctor.name + ' rows; got ' + (arr === null ? 'null' : typeof arr) + ', which is not an array \u{2014} refused, never read');\n");
    out.push_str("    nrows = arr.length;\n");
    out.push_str("    ncols = 0;\n");
    // Each row is validated (TypedArray of the compiled-for dtype/width) BEFORE its
    // `.length` is read, so a null / non-array row 0 is a RangeError (rerouted to the
    // twin), never a raw JS TypeError. ncols is taken from the validated row 0.
    out.push_str("    for (let r = 0; r < nrows; r++) {\n");
    out.push_str("      if (!__arrRowOk(arr[r], d)) throw new PythsBoundaryFault('pythscribe: Array[' + dtype + ', 2] row ' + r + ' must be a ' + d.ctor.name + ' buffer (dtype/width match) \u{2014} refused');\n");
    out.push_str("      if (r === 0) ncols = arr[0].length;\n");
    out.push_str("      if (arr[r].length !== ncols) throw new PythsBoundaryFault('pythscribe: Array[' + dtype + ', 2] is ragged (row ' + r + ' length ' + arr[r].length + ' != ' + ncols + '); only C-contiguous rectangular 2-D arrays cross \u{2014} refused');\n");
    out.push_str("    }\n");
    out.push_str("    n = nrows * ncols;\n");
    out.push_str("  }\n");
    // Allocate header + elements through THE aligned-allocation rule (`__pyAlloc8` in
    // settle_call.js, W1 #509/#504): the bump pointer aligned up to 8, the request rounded up
    // to 8 (array_buffer `array_alloc_size`) -- a JS TypedArray view over WASM memory THROWS
    // on a non-width-aligned byte offset, and the ×8 header keeps ptr+16 8-aligned once the
    // base is (requirements B3).
    out.push_str("  const ptr = __pyAlloc8(__wasm, 16 + n * d.esize);\n");
    // Header — written with a DataView (unaligned-safe): dtype tag @0, ndim @4,
    // shape0 (rows) @8, shape1 (cols; 0 for 1-D) @12. Elements @ptr+16.
    // The DataView is created AFTER __alloc (which may grow + detach memory).
    out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
    out.push_str("  view.setInt32(ptr, d.tag, true);\n");
    out.push_str("  view.setInt32(ptr + 4, ndim, true);\n");
    out.push_str("  view.setInt32(ptr + 8, nrows, true);\n");
    out.push_str("  view.setInt32(ptr + 12, ncols, true);\n");
    // Element region: 1-D = one bulk `.set()`; 2-D = one bulk `.set()` per row
    // (row-major, contiguous — "buffer not elements", never per-element).
    out.push_str("  if (ndim === 1) {\n");
    out.push_str("    new d.ctor(__wasm.memory.buffer, ptr + 16, n).set(arr);\n");
    out.push_str("  } else {\n");
    out.push_str("    for (let r = 0; r < nrows; r++) new d.ctor(__wasm.memory.buffer, ptr + 16 + r * ncols * d.esize, ncols).set(arr[r]);\n");
    out.push_str("  }\n");
    out.push_str("  return ptr;\n");
    out.push_str("}\n");
    out.push('\n');
    // __array_write_back(arr, ptr, dtype, ndim): self-checking bulk copy OUT.
    // Mirrors `array_buffer.read_back_element_bytes` — the header is re-parsed and
    // VALIDATED against the compiled-for (dtype tag, ndim, shape) before the
    // element region is trusted, so a drifted / corrupted header is refused
    // (a plain Error — a genuine corruption, NOT a boundary fault to reroute:
    // matches the list write-back length-guard disposition, propagates loud).
    out.push_str("function __array_write_back(arr, ptr, dtype, ndim) {\n");
    out.push_str("  const d = __ARR_DTYPES[dtype];\n");
    out.push_str("  const view = new DataView(__wasm.memory.buffer);\n");
    out.push_str("  const tag = view.getInt32(ptr, true);\n");
    out.push_str("  const hdrNdim = view.getInt32(ptr + 4, true);\n");
    out.push_str("  const nrows = view.getInt32(ptr + 8, true);\n");
    out.push_str("  const ncols = view.getInt32(ptr + 12, true);\n");
    out.push_str("  if (tag !== d.tag) throw new Error('PythScribe: @wasm array write-back dtype tag ' + tag + ' != expected ' + d.tag + ' (' + dtype + '); a wrong-width read would corrupt values \u{2014} refused');\n");
    out.push_str("  if (hdrNdim !== ndim) throw new Error('PythScribe: @wasm array write-back ndim ' + hdrNdim + ' != expected ' + ndim + '; refused');\n");
    out.push_str("  if (ndim === 1) {\n");
    out.push_str("    if (nrows !== arr.length) throw new Error('PythScribe: @wasm array out-parameter length changed (' + arr.length + ' -> ' + nrows + '); a fixed-capacity linear-memory buffer cannot reflect a length-changing mutation \u{2014} compile with --target js for that kernel');\n");
    out.push_str("    arr.set(new d.ctor(__wasm.memory.buffer, ptr + 16, nrows));\n");
    out.push_str("  } else {\n");
    out.push_str("    if (nrows !== arr.length) throw new Error('PythScribe: @wasm 2-D array out-parameter row count changed (' + arr.length + ' -> ' + nrows + '); refused');\n");
    out.push_str("    for (let r = 0; r < nrows; r++) {\n");
    out.push_str("      if (arr[r].length !== ncols) throw new Error('PythScribe: @wasm 2-D array out-parameter row ' + r + ' length changed (' + arr[r].length + ' -> ' + ncols + '); refused');\n");
    out.push_str("      arr[r].set(new d.ctor(__wasm.memory.buffer, ptr + 16 + r * ncols * d.esize, ncols));\n");
    out.push_str("    }\n");
    out.push_str("  }\n");
    out.push_str("}\n");
}

// ---------------------------------------------------------------------------
// Marshalling decision table — the Rust<->Lean binding surface for the
// JS<->WASM VALUE boundary (mirrors cert.rs's `admission_table()` +
// verification/wasm-admission-table.txt; committed fixture:
// verification/marshalling-table.txt).
//
// Three row kinds, all DERIVED from the shipping code, never restated:
//   `arg <shape> -> <bit> ; <expr>` — <bit> = pyths_hir::is_numeric_kernel_param
//       (the #364 boundary admission for params), <expr> = the LITERAL JS
//       conversion `convert_js_to_wasm("x", ..)` emits for the lowered type
//       (`-` when `to_wasm_type` = None: no representation, nothing to marshal).
//   `ret <shape> -> <bit> ; <expr>` — <bit> = pyths_hir::is_scalar_wasm_return
//       (#364 scalar-return restriction), <expr> = `convert_wasm_to_js("x", ..)`.
//   `fault <event> <mode> -> <action>` — the overflow/failure DISPOSITIONS of
//       the boundary, derived by generating REAL probe bridges (twins /
//       no-twins) via `generate_bridge` and locating the discriminating
//       emitted snippet; every derivation panics loudly if the shipped
//       emitter no longer contains the snippet it keys on, so a changed
//       disposition cannot silently keep its old row.
//
// The committed fixture is compared against this from Rust
// (`cargo test marshalling_table_matches_committed_fixture`) AND from Lean
// (`lake exe expanddiff --check-marshalling-table`); either side changing a
// conversion or disposition breaks its own gate. Every `arg` row with bit=1
// also finitely witnesses `marshal_param_admitted_sound` (admitted params
// marshal ONLY through the value-exact numeric converters — see the Lean
// MarshalTable section and the `admitted_arg_rows_use_exact_marshallers`
// test below).
// ---------------------------------------------------------------------------

/// The boundary-type shape alphabet, in table order. Chosen to hit EVERY match
/// arm of `convert_js_to_wasm` / `convert_wasm_to_js` / `list_elem_kind`
/// (i64 / f64 / i32 / str-ptr / list of every leaf incl. the ptr-elem and
/// nested-list i32 kinds / dict / tuple / closure with and without a return
/// value), every arm of `is_numeric_kernel_param`, and every arm of
/// `is_scalar_wasm_return` (incl. the void-return `none`/`void` rows).
fn marshalling_alphabet() -> Vec<(String, pyths_types::types::Type)> {
    use pyths_types::types::{ArrayDtype, Type};
    let leaves = vec![
        ("int", Type::Int),
        ("float", Type::Float),
        ("bool", Type::Bool),
        ("str", Type::Str),
        ("none", Type::NoneType),
        ("any", Type::Any),
        ("void", Type::Void),
        ("named", Type::Named("T".to_string())),
    ];
    let mut shapes: Vec<(String, Type)> = leaves
        .iter()
        .map(|(n, t)| (n.to_string(), t.clone()))
        .collect();
    for (n, t) in &leaves {
        shapes.push((format!("list<{n}>"), Type::List(Box::new(t.clone()))));
    }
    shapes.push((
        "list<list<int>>".to_string(),
        Type::List(Box::new(Type::List(Box::new(Type::Int)))),
    ));
    shapes.push(("set<int>".to_string(), Type::Set(Box::new(Type::Int))));
    shapes.push(("opt<int>".to_string(), Type::Optional(Box::new(Type::Int))));
    // A.4 R-A4-7: the explicit-request `str | None` return (`WasmType::OptStr`)
    shapes.push(("opt<str>".to_string(), Type::Optional(Box::new(Type::Str))));
    shapes.push((
        "dict<str,int>".to_string(),
        Type::Dict(Box::new(Type::Str), Box::new(Type::Int)),
    ));
    shapes.push((
        "tuple<int,float>".to_string(),
        Type::Tuple(vec![Type::Int, Type::Float]),
    ));
    shapes.push((
        "callable<int,int>".to_string(),
        Type::Callable(vec![Type::Int], Box::new(Type::Int)),
    ));
    shapes.push((
        "callable<int,none>".to_string(),
        Type::Callable(vec![Type::Int], Box::new(Type::NoneType)),
    ));
    // M2a-4/M2b: numeric arrays — the crossable buffer shapes. BOTH 1-D and
    // 2-D arrays are now admitted params (`is_numeric_kernel_param` arg bit=1)
    // and cross the boundary, so both appear in the marshalling alphabet (the
    // arg conversion `__array_to_wasm(x, dtype, ndim)` threads ndim). Dtype
    // order matches `WasmArrayDtype` / `cert::admission_table`; per dtype, ndim
    // ascends 1 then 2 (matching the Lean `marshalAlphabet` order).
    for dt in [
        ArrayDtype::Int32,
        ArrayDtype::Int64,
        ArrayDtype::Float32,
        ArrayDtype::Float64,
        ArrayDtype::Uint8,
    ] {
        for ndim in [1u32, 2] {
            shapes.push((
                format!("array<{},{}>", dt.spelling(), ndim),
                Type::Array(dt, ndim),
            ));
        }
    }
    shapes
}

fn bit(b: bool) -> char {
    if b {
        '1'
    } else {
        '0'
    }
}

/// The `settleCall` body every emitted glue embeds (spine M1, R-A3-7): in a release build it is
/// EXACTLY `include_str!("settle_call.js")`, the single source the three `list_buffer.mjs` copies
/// carry verbatim (V-F4 identity). Under the `test-faults` cargo feature (never in a shipped
/// binary: the release `pyths` rejects `--test-fault`), an active fault returns the body with one
/// step patched (`crate::test_faults`) -- the mutation controls of validation V-F2/V-F3/V-F4.
/// G3 C9 (PLAN_wasm_gate_g3 Â§2 C9): the ONE check-once argument-aliasing scan. Two buffer
/// arguments alias iff they are the SAME JS object or ArrayBuffer views over one buffer with
/// overlapping byte ranges; CPython binds both params to ONE object, the WASM fast path would
/// marshal two independent buffers (a silent divergence: identity, mutation visibility, one
/// write-back). The glue emits this text verbatim and the three `list_buffer.mjs` copies carry it
/// byte-identically (pinned by `g3_m1_controls::c9_alias_scan_text_is_one_authority`). O(k^2)
/// over the k <= ~4 buffer arguments; nothing else runs on the no-alias path.
pub const ALIAS_SCAN_JS: &str = "const __gOverlap = (a, b) => a === b || (ArrayBuffer.isView(a) && ArrayBuffer.isView(b) && a.buffer === b.buffer && a.byteOffset < b.byteOffset + b.byteLength && b.byteOffset < a.byteOffset + a.byteLength);\nconst __gAliased = (xs) => { for (let i = 0; i < xs.length; i++) for (let j = i + 1; j < xs.length; j++) if (__gOverlap(xs[i], xs[j])) return true; return false; };\n";

/// #709: the ONE check that two `Array` arguments share storage: the same object, or a view of one (the
/// argument for 1-D, each row for 2-D) and a view of the other over one buffer with intersecting non-empty
/// byte ranges (element type ignored). Each Array argument crosses as its own copy, so a write through one
/// would be lost to the other; the call is refused, keyed, before anything is allocated. The glue emits
/// this text verbatim and the three `list_buffer.mjs` copies carry it byte-identically (the shim records the
/// extents where its read phase reads each argument, through its captured slot getters, not by `__gExt`).
/// The pair test numbers one side's buffers and keeps each buffer's hull; only views of the other side that
/// meet a hull are sorted with that side's views and swept, so the cost is O(n log n) in the rows (O(n) when
/// the hulls are apart). The text runs nothing at load: its `Map` comes from the host's `__gMapNew`,
/// `__gMapGet`, `__gMapSet` (the glue's below, the shim's from its captured `WeakMap` intrinsics), so an
/// export named `Function`, `Set` or `Map` cannot break the module.
pub const ARRAY_SHARE_JS: &str = "// The host defines `__gMapNew()`, `__gMapGet(m, k)` and `__gMapSet(m, k, v)`; nothing in this text runs at load.
// an argument's extents, flat `[buffer, lo, hi]` per non-empty view (the argument for 1-D, each row for 2-D; consecutive
// rows that touch on one buffer as one extent)
const __gExt = (v, nd) => {
  if (nd === 1) return ArrayBuffer.isView(v) && v.byteLength > 0 ? [v.buffer, v.byteOffset, v.byteOffset + v.byteLength] : [];
  const out = [], rows = Array.isArray(v) ? v : [];
  for (let i = 0, k = 0; i < rows.length; i++) {
    const r = rows[i];
    if (!ArrayBuffer.isView(r)) continue;
    const n = r.byteLength, o = r.byteOffset, b = r.buffer;
    // a view that starts where the last one ends on its buffer extends it (the same bytes: no overlap is lost)
    if (k > 0 && out[k - 1] === o && out[k - 3] === b) out[k - 1] = o + n;
    else if (n > 0) { out[k] = b; out[k + 1] = o; out[k + 2] = o + n; k += 3; }
  }
  return out;
};
// the indices `p[0..n)` sorted by (buffer number `kg`, then `kl`): a merge sort of the ascending runs already in `p` (each
// side's rows usually come in order: one merge), O(n log n) at worst; no method of any object is called
const __gSortIx = (p, n, kg, kl) => {
  const le = (x, y) => kg[x] < kg[y] || (kg[x] === kg[y] && kl[x] <= kl[y]);
  let rs = [0], nr = 1, src = p, dst = [];
  for (let k = 1; k < n; k++) if (!le(p[k - 1], p[k])) rs[nr++] = k;
  rs[nr] = n;
  while (nr > 1) {
    const ns = [];
    let m = 0;
    for (let q = 0; q < nr; q += 2) {
      const s = rs[q], mid = rs[q + 1], end = q + 2 <= nr ? rs[q + 2] : mid;
      ns[m++] = s;
      let i = s, j = mid, k = s;
      while (k < end) {
        if (j >= end || (i < mid && le(src[i], src[j]))) dst[k++] = src[i++];
        else dst[k++] = src[j++];
      }
    }
    ns[m] = n;
    rs = ns;
    nr = m;
    const t = src; src = dst; dst = t;
  }
  return src;
};
const __gArrShare = (a, ea, b, eb) => {
  if (a === b) return true;
  // the side with fewer extents is the one numbered (the test is symmetric)
  if (eb.length < ea.length) { const t = ea; ea = eb; eb = t; }
  const na = ea.length, nb = eb.length;
  if (na === 3 && nb === 3) return ea[0] === eb[0] && ea[1] < eb[2] && eb[1] < ea[2] && ea[1] < ea[2] && eb[1] < eb[2];
  // `a`'s buffers numbered (looked up only when the buffer changes between consecutive views), each with the hull of
  // its views on it; ga[v] is view v's buffer number (-1: an empty view, which shares nothing)
  const m = __gMapNew(), hl = [], hh = [], ga = [];
  let last = null, g, nh = 0;
  for (let i = 0, v = 0; i < na; i += 3, v++) {
    const lo = ea[i + 1], hi = ea[i + 2];
    if (lo >= hi) { ga[v] = -1; continue; }
    if (ea[i] !== last) {
      last = ea[i];
      g = __gMapGet(m, last);
      if (g === undefined) { g = nh++; __gMapSet(m, last, g); hl[g] = lo; hh[g] = hi; }
    }
    ga[v] = g;
    if (lo < hl[g]) hl[g] = lo;
    if (hi > hh[g]) hh[g] = hi;
  }
  // `b`'s views that meet a hull of `a` on their buffer; none: nothing is shared (O(rows), no sort)
  const kg = [], kl = [], kh = [], ks = [], hot = [];
  let n = 0;
  last = null; g = undefined;
  for (let j = 0; j < nb; j += 3) {
    const lo = eb[j + 1], hi = eb[j + 2];
    if (lo >= hi) continue;
    if (eb[j] !== last) { last = eb[j]; g = __gMapGet(m, last); }
    if (g !== undefined && lo < hh[g] && hl[g] < hi) { kg[n] = g; kl[n] = lo; kh[n] = hi; ks[n] = 1; n++; hot[g] = true; }
  }
  if (n === 0) return false;
  for (let i = 0, v = 0; i < na; i += 3, v++) {
    const q = ga[v];
    if (q >= 0 && hot[q] === true) { kg[n] = q; kl[n] = ea[i + 1]; kh[n] = ea[i + 2]; ks[n] = 0; n++; }
  }
  // one sweep in (buffer, lo) order: a view meets an earlier view of the other side on its buffer iff its lo is below
  // that side's largest hi so far
  const p = [];
  for (let k = 0; k < n; k++) p[k] = k;
  const o = __gSortIx(p, n, kg, kl);
  let cg = -1, ma = -1, mb = -1;
  for (let k = 0; k < n; k++) {
    const r = o[k];
    if (kg[r] !== cg) { cg = kg[r]; ma = -1; mb = -1; }
    if (ks[r] === 0) { if (kl[r] < mb) return true; if (kh[r] > ma) ma = kh[r]; }
    else { if (kl[r] < ma) return true; if (kh[r] > mb) mb = kh[r]; }
  }
  return false;
};
const __gShareFault = (f, p, q) => { const e = new PythsBoundaryFault(\"ValueError: args-share-storage: arguments `\" + p + \"` and `\" + q + \"` of \" + f + \"() share storage and the kernel writes one of them (one object in CPython, two independent copies on the WASM fast path); refused before the call, nothing written\"); e.key = e.finding = \"args-share-storage\"; return e; };
";

/// #709: the glue's `Map` for `ARRAY_SHARE_JS`, resolved when a check runs (never at load), through
/// `globalThis`, which every glue with exports already reads at load (`GLUE_STAMP_JS`).
pub const ARRAY_SHARE_GLUE_HOST_JS: &str = "const __gMapNew = () => new globalThis.Map(), __gMapGet = (m, k) => m.get(k), __gMapSet = (m, k, v) => m.set(k, v);\n";

/// #709: the `Array` param pairs `(i, ndim_i, j, ndim_j)` the glue checks: both `Array`, one of them written.
pub fn array_share_pairs(e: &WasmExportInfo) -> Vec<(usize, u32, usize, u32)> {
    let arrs: Vec<(usize, u32)> = (e.params.iter().enumerate())
        .filter_map(|(i, (_, t))| match t {
            WasmType::PtrArray { ndim, .. } => Some((i, *ndim)),
            _ => None,
        })
        .collect();
    let mut out = Vec::new();
    for (p, &(i, ni)) in arrs.iter().enumerate() {
        for &(j, nj) in &arrs[p + 1..] {
            if e.mutates.contains(&i) || e.mutates.contains(&j) {
                out.push((i, ni, j, nj));
            }
        }
    }
    out
}

/// G3 C9: does this export take the alias scan (two or more list params)?
fn alias_scanned(e: &WasmExportInfo) -> bool {
    e.params
        .iter()
        .filter(|(_, t)| matches!(t, WasmType::PtrList(_)))
        .count()
        >= 2
}

/// A.4 R-A4-12: the str codec every str-signature glue embeds: in a release build EXACTLY
/// `include_str!("str_codec.js")` (the source the three `list_buffer.mjs` copies and the built
/// Gradio chunk carry between the same markers). Under the `test-faults` feature the V-A4-4
/// codec mutants patch one step: `str_codec_lenient` (no well-formedness check: a bare
/// TextEncoder substitutes U+FFFD), `str_codec_nonfatal` (a lenient decoder), `str_codec_bom`
/// (the BOM-sniffing default decoder strips a leading U+FEFF).
pub fn str_codec_body() -> String {
    let body = include_str!("str_codec.js").replace("\r\n", "\n");
    let patch = |b: String, old: &str, new: &str| {
        assert_eq!(
            b.matches(old).count(),
            1,
            "str codec fault anchor drifted: {old}"
        );
        b.replacen(old, new, 1)
    };
    let mut b = body;
    if crate::str_view::str_fault("str_codec_lenient") {
        b = patch(
            b,
            "function __pyStrWellFormed(s) {\n",
            "function __pyStrWellFormed(s) {\n  return true;\n",
        );
    }
    if crate::str_view::str_fault("str_codec_nonfatal") {
        b = patch(
            b,
            "{ fatal: true, ignoreBOM: true }",
            "{ fatal: false, ignoreBOM: true }",
        );
    }
    if crate::str_view::str_fault("str_codec_bom") {
        b = patch(b, "{ fatal: true, ignoreBOM: true }", "{ fatal: true }");
    }
    b
}

/// A.4: does any export take or return a `str` (the codec + `str_layout` glue)?
fn has_str_signature(exports: &[WasmExportInfo]) -> bool {
    exports.iter().any(|e| {
        e.params.iter().any(|(_, t)| matches!(t, WasmType::Ptr))
            || matches!(e.return_type, Some(WasmType::Ptr | WasmType::OptStr))
    })
}

pub fn settle_call_body() -> String {
    let body = include_str!("settle_call.js");
    #[cfg(feature = "test-faults")]
    {
        if let Some(fault) = crate::test_faults::active() {
            // a CODEGEN fault (#515 `no_post_call_check`) leaves the settle body intact
            if crate::test_faults::FAULTS.contains(&fault.as_str()) {
                return crate::test_faults::apply(body, &fault);
            }
        }
    }
    body.to_string()
}

/// Find the discriminating snippet for a fault row, or panic loudly: a table
/// derivation must never fabricate a disposition the emitter no longer ships.
fn derived(glue: &str, snippet: &str, event: &str, action: &'static str) -> &'static str {
    assert!(
        glue.contains(snippet),
        "marshalling_table: shipped bridge no longer contains the snippet \
         deriving `fault {event} -> {action}`:\n  {snippet}\nregenerate the \
         disposition rows from the current emitter",
        event = event,
        action = action,
        snippet = snippet,
    );
    action
}

/// The full JS<->WASM marshalling decision table. Byte-identical to the Lean
/// `marshallingTable` (same shape alphabet, same row format).
pub fn marshalling_table() -> String {
    use crate::types::to_wasm_type;
    use pyths_hir::{
        is_explicit_kernel_param, is_explicit_wasm_return, is_numeric_kernel_param,
        is_scalar_wasm_return,
    };

    let mut out = String::new();

    // Section 1: per-shape conversion rows (arg + ret per shape).
    for (name, ty) in marshalling_alphabet() {
        let arg_expr = match to_wasm_type(&ty) {
            Some(w) => convert_js_to_wasm("x", &w),
            None => "-".to_string(),
        };
        let ret_expr = match to_wasm_type(&ty) {
            Some(w) => convert_wasm_to_js("x", &w),
            None => "-".to_string(),
        };
        let _ = writeln!(
            out,
            "arg {} -> {} ; {}",
            name,
            bit(is_numeric_kernel_param(&ty)),
            arg_expr
        );
        let _ = writeln!(
            out,
            "ret {} -> {} ; {}",
            name,
            bit(is_scalar_wasm_return(&ty)),
            ret_expr
        );
    }

    // Section 1b: write-back rows (#484). SYMMETRIC marshalling — every list
    // param the glue copies IN via `__list_to_wasm` is copied BACK via
    // `__list_write_back` on return (the scalar-return out-parameter fill idiom,
    // the only way #364 leaves to produce array output). One row per shape whose
    // WASM representation is a list pointer, mirroring the `arg` rows'
    // `__list_to_wasm` conversions: `x` = the JS array (mutated in place), `p` =
    // the linear-memory pointer `__list_to_wasm` returned. The element kind is
    // the SAME `list_elem_kind` the `arg`/`ret` list rows bind, so write-back's
    // value fidelity is the arg/ret rows' fidelity in the inverse direction.
    for (name, ty) in marshalling_alphabet() {
        match to_wasm_type(&ty) {
            Some(WasmType::PtrList(inner)) => {
                let _ = writeln!(
                    out,
                    "wb {} -> __list_write_back(x, p, {:?})",
                    name,
                    list_elem_kind(&inner)
                );
            }
            // M2a-4: array out-parameter write-back — the typed-array
            // counterpart of the #484 list write-back. An admitted 1-D array
            // param copied IN via `__array_to_wasm` is copied BACK via
            // `__array_write_back` (bridge.rs array write-back block), mutating
            // the caller's TypedArray in place (the scalar-return array-output
            // idiom). Byte-mirrors the Lean `marshalWbRow` array arm.
            Some(WasmType::PtrArray { dtype, ndim }) => {
                let _ = writeln!(
                    out,
                    "wb {} -> __array_write_back(x, p, {:?}, {})",
                    name,
                    dtype.spelling(),
                    ndim
                );
            }
            _ => {}
        }
    }

    // Section 1d (A.4 R-A4-70, decision Q1): the EXPLICIT-request admission rows -- every shape
    // whose explicit-request verdict (`@wasm`: the #364 surface plus `str` params and `str` /
    // `str | None` returns) differs from the automatic one, with the same conversion expressions.
    // Byte-mirrors the Lean `marshalRowExplicit`.
    for (name, ty) in marshalling_alphabet() {
        let w = to_wasm_type(&ty);
        if is_explicit_kernel_param(&ty) != is_numeric_kernel_param(&ty) {
            let e = w
                .as_ref()
                .map_or("-".to_string(), |w| convert_js_to_wasm("x", w));
            let _ = writeln!(
                out,
                "argE {} -> {} ; {}",
                name,
                bit(is_explicit_kernel_param(&ty)),
                e
            );
        }
        if is_explicit_wasm_return(&ty) != is_scalar_wasm_return(&ty) {
            let e = w
                .as_ref()
                .map_or("-".to_string(), |w| convert_wasm_to_js("x", w));
            let _ = writeln!(
                out,
                "retE {} -> {} ; {}",
                name,
                bit(is_explicit_wasm_return(&ty)),
                e
            );
        }
    }

    // Section 2: overflow/failure dispositions, derived from REAL probe
    // bridges. probe(x: i64) -> i64 and plist(xs: list[i64]) -> i64 exercise
    // the scalar guard, the element guard, the __ovf check and the ladder.
    let exports = vec![
        WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "probe".to_string(),
            params: vec![("x".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I64),
        },
        WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "plist".to_string(),
            params: vec![("xs".to_string(), WasmType::PtrList(Box::new(WasmType::I64)))],
            return_type: Some(WasmType::I64),
        },
    ];
    let twins_src =
        "export function probe(x) { return x; }\nexport function plist(xs) { return xs[0]; }";
    let empty_exc = BTreeMap::new();
    let math = BTreeSet::new();
    let twins = generate_bridge(
        "m.wasm",
        &exports,
        &math,
        false,
        true,
        &empty_exc,
        &BTreeSet::new(),
        false,
        true,
        Some(twins_src),
    );
    let notwins = generate_bridge(
        "m.wasm",
        &exports,
        &math,
        false,
        true,
        &empty_exc,
        &BTreeSet::new(),
        false,
        true,
        None,
    );

    // spine M1 (r9 SF3): each fault row is derived from a TRIPLE, never from "a `fallback`
    // argument is present": (a) the throw/trigger site in the emitted glue, (b) the step of the
    // `settle_call.js` body the glue ACTUALLY embeds that reroutes (or refuses) it, matched
    // verbatim inside the embedded `<settleCall:begin>..<settleCall:end>` region, and (c) the
    // call-site `fallback` argument (present for `twins`, absent for `notwins`). `derived()` panics
    // when ANY of the three is absent, so a `settleCall` whose step-(0) catch is gone
    // (`--test-fault glue_no_boundary_reroute`) turns this table (and its fixture test) RED.
    let settle_region = |glue: &str| -> String {
        let a = glue
            .find("// <settleCall:begin>")
            .expect("marshalling_table: the glue embeds no settleCall body (<settleCall:begin>)");
        let b = glue
            .find("// <settleCall:end>")
            .expect("marshalling_table: the glue embeds no settleCall body (<settleCall:end>)");
        glue[a..b].to_string()
    };
    let tw_body = settle_region(&twins);
    let nt_body = settle_region(&notwins);
    // the step snippets, verbatim
    let step0 = "  try {\n    args = marshal();\n  } catch (e0) {\n    // #625: the module refused an allocation the marshaller asked for (its trap carries cause 4; the entry clear\n    // zeroed `__ovf`, so nothing else sets it here): the same boundary fault as a size refused before the crossing\n    let e = e0;\n    if (!(e0 instanceof PythsBoundaryFault) && ex.__ovf && ex.__ovf.value === 4) { ex.__ovf.value = 0; e = new PythsHeapExhausted(); }\n    if (e instanceof PythsBoundaryFault && fallback) return fallback(); throw e;\n  }";
    // step (2): a RuntimeError reads channel R (`__refuse`, #493a M1) BEFORE anything else --
    // a refusal is thrown loud and never rerouted -- and only then reroutes to the twin.
    let step2 = "  } catch (e) {\n    if (e instanceof WebAssembly.RuntimeError) {\n      if (ex.__refuse && ex.__refuse.value) {";
    let step2_reroute =
        "      if (heapExhausted) ex.__ovf.value = 0;\n      if (fallback) return fallback();";
    let step3_twin = "  if (ex.__ovf && ex.__ovf.value) {\n    const ovf = ex.__ovf.value;\n    ex.__ovf.value = 0;\n    if (fallback) return fallback();";
    // W1 (#596): the twinless refusal is keyed on the cause code (`__OVF_CAUSES`)
    let step3_refuse = "    if (fallback) return fallback();\n    throw __pyOvfError(ovf);\n  }";
    let step4 = "  const status = ex.__err_code ? ex.__err_code.value : 0;\n  writeBack();\n  if (status !== 0) __check_err(ex);\n  return raw;\n}";
    // step (4) must sit AFTER the last catch of the body (outside every try/catch)
    let raise_after_last_catch = |body: &str| -> bool {
        match (body.find(step4), body.rfind("catch (")) {
            (Some(r), Some(c)) => r > c,
            _ => false,
        }
    };
    let fb_probe = "() => { __twin = true; return __jsfb.probe(x); }";
    let fb_plist = "() => { __twin = true; return __jsfb.plist(xs); }";
    let arg_guard = "if (__i64Oob(x)) throw new PythsBoundaryFault(";
    let elem_guard = "throw new PythsBoundaryFault('OverflowError: list element exceeds the i64 range of the WASM fast path');";
    let marshal_open = "const __r = settleCall(__wasm, () => {\n";
    // the throw site is INSIDE the `marshal` closure passed to settleCall (step 0 encloses it)
    let in_marshal = |glue: &str, site: &str| -> bool {
        glue.split(marshal_open).skip(1).any(|rest| {
            rest.split("}, (__a) =>")
                .next()
                .unwrap_or("")
                .contains(site)
        })
    };
    assert!(
        !twins.contains("__isWasmFault") && !notwins.contains("__isWasmFault"),
        "marshalling_table: the __isWasmFault ladder must be gone (settleCall owns the call)"
    );
    assert!(
        !notwins.contains("__jsfb"),
        "marshalling_table: a no-twins bridge must pass no `fallback` (no __jsfb)"
    );

    let mut fr = |event: &str, mode: &str, action: &str| {
        let _ = writeln!(out, "fault {} {} -> {}", event, mode, action);
    };

    // (1) i64-arg-oob twins: BigInt arg beyond i64 -> PythsBoundaryFault in marshal -> step 0 -> twin
    fr("i64-arg-oob", "twins", {
        assert!(
            in_marshal(&twins, arg_guard),
            "marshalling_table: the i64-arg guard left the marshal closure"
        );
        derived(
            &twins,
            arg_guard,
            "i64-arg-oob twins (throw site)",
            "reroute-twin",
        );
        derived(
            &tw_body,
            step0,
            "i64-arg-oob twins (settleCall step 0)",
            "reroute-twin",
        );
        derived(
            &twins,
            fb_probe,
            "i64-arg-oob twins (fallback argument)",
            "reroute-twin",
        )
    });
    // (2) i64-arg-oob notwins: the same throw site, step 0 re-throws, NO fallback
    fr("i64-arg-oob", "notwins", {
        assert!(
            in_marshal(&notwins, arg_guard),
            "marshalling_table: the i64-arg guard left the marshal closure"
        );
        derived(
            &notwins,
            arg_guard,
            "i64-arg-oob notwins (throw site)",
            "throw-range",
        );
        derived(
            &nt_body,
            step0,
            "i64-arg-oob notwins (settleCall step 0 re-throw)",
            "throw-range",
        )
    });
    // (3) list-elem-i64-oob: the __list_to_wasm element guard (called inside marshal)
    fr("list-elem-i64-oob", "twins", {
        assert!(
            in_marshal(&twins, "__list_to_wasm(xs, \"i64\")"),
            "marshalling_table: the list marshaller left the marshal closure"
        );
        derived(
            &twins,
            elem_guard,
            "list-elem-i64-oob twins (throw site)",
            "reroute-twin",
        );
        derived(
            &tw_body,
            step0,
            "list-elem-i64-oob twins (settleCall step 0)",
            "reroute-twin",
        );
        derived(
            &twins,
            fb_plist,
            "list-elem-i64-oob twins (fallback argument)",
            "reroute-twin",
        )
    });
    fr("list-elem-i64-oob", "notwins", {
        assert!(
            in_marshal(&notwins, "__list_to_wasm(xs, \"i64\")"),
            "marshalling_table: the list marshaller left the marshal closure"
        );
        derived(
            &notwins,
            elem_guard,
            "list-elem-i64-oob notwins (throw site)",
            "throw-range",
        );
        derived(
            &nt_body,
            step0,
            "list-elem-i64-oob notwins (settleCall step 0 re-throw)",
            "throw-range",
        )
    });
    // (4)/(5) ovf-flag: the sticky flag set by in-WASM arithmetic, read FIRST by step 3
    fr("ovf-flag", "twins", {
        derived(
            &tw_body,
            step3_twin,
            "ovf-flag twins (settleCall step 3)",
            "reroute-twin",
        );
        derived(
            &twins,
            fb_probe,
            "ovf-flag twins (fallback argument)",
            "reroute-twin",
        )
    });
    fr(
        "ovf-flag",
        "notwins",
        derived(
            &nt_body,
            step3_refuse,
            "ovf-flag notwins (settleCall step 3 refusal)",
            "throw-overflow",
        ),
    );
    // (6)/(7) wasm-trap: a WebAssembly.RuntimeError thrown by the call itself -> step 2
    fr("wasm-trap", "twins", {
        derived(
            &tw_body,
            "    raw = callFn(args);\n",
            "wasm-trap twins (trigger: the call)",
            "reroute-twin",
        );
        derived(
            &tw_body,
            step2,
            "wasm-trap twins (settleCall step 2: channel R first)",
            "reroute-twin",
        );
        derived(
            &tw_body,
            step2_reroute,
            "wasm-trap twins (settleCall step 2: reroute after channel R)",
            "reroute-twin",
        );
        derived(
            &twins,
            fb_probe,
            "wasm-trap twins (fallback argument)",
            "reroute-twin",
        )
    });
    // twin-less: step (2) has no fallback, so the trap propagates as the named `WasmTrap` refusal
    // (wrapping the engine's RuntimeError as `.cause`, nothing written back) -- the disposition the
    // table has always called `propagate-trap`; bound to the same triple (fable r1 SF-1)
    fr("wasm-trap", "notwins", {
        derived(
            &nt_body,
            "    raw = callFn(args);
",
            "wasm-trap notwins (trigger: the call)",
            "propagate-trap",
        );
        derived(
            &nt_body,
            "      if (fallback) return fallback();
      if (heapExhausted) throw new PythsHeapExhausted();
      const r = new Error(\"the @wasm kernel trapped (\" + e.message + \"); refused, nothing written back (no JS re-run on this path)\");
      r.name = \"WasmTrap\";
      r.cause = e;
      throw r;",
            "wasm-trap notwins (settleCall step 2 refusal)",
            "propagate-trap",
        )
    });
    // (8) py-exception: a deliberate Python exception is read ONLY from the status record, AFTER the
    // write-back, outside every try/catch -- step 2's predicate (verbatim) does not match it.
    fr("py-exception", "twins", {
        derived(
            &tw_body,
            step2,
            "py-exception twins (step 2 predicate)",
            "propagate-py",
        );
        derived(
            &tw_body,
            step4,
            "py-exception twins (step 4 raise)",
            "propagate-py",
        );
        assert!(
            raise_after_last_catch(&tw_body),
            "marshalling_table: the step-4 raise must sit after the last catch of settleCall"
        );
        "propagate-py"
    });
    fr(
        "py-exception",
        "notwins",
        derived(
            &notwins,
            "function __check_err()",
            "py-exception notwins",
            "propagate-py",
        ),
    );
    // #493a M2 (H.1): an export's argument that is not EXACTLY its annotated repr.
    let repr_guard = "if (!__gIsInt(x)) throw __gReprFault(";
    fr("repr-mismatch", "twins", {
        assert!(
            in_marshal(&twins, repr_guard),
            "marshalling_table: the repr guard left the marshal closure"
        );
        derived(
            &twins,
            "const __gReprFault = (m) => new PythsBoundaryFault(m);",
            "repr-mismatch twins (the fault class)",
            "reroute-twin",
        );
        derived(
            &tw_body,
            step0,
            "repr-mismatch twins (settleCall step 0)",
            "reroute-twin",
        );
        derived(
            &twins,
            fb_probe,
            "repr-mismatch twins (fallback argument)",
            "reroute-twin",
        )
    });
    fr("repr-mismatch", "notwins", {
        assert!(
            in_marshal(&notwins, repr_guard),
            "marshalling_table: the repr guard left the marshal closure"
        );
        derived(
            &notwins,
            "const __gReprFault = (m) => { const e = new TypeError(",
            "repr-mismatch notwins (the loud TypeError)",
            "throw-type",
        );
        derived(
            &nt_body,
            step0,
            "repr-mismatch notwins (settleCall step 0 re-throw)",
            "throw-type",
        )
    });
    // #493a channel R (H.1): a refusing cell sets `__refuse` then traps; step 2 reads channel R
    // FIRST and throws `PythscribeRefused` on BOTH modes, never the twin.
    let refused = "        rf.name = \"PythscribeRefused\";";
    for (mode, body) in [("twins", &tw_body), ("notwins", &nt_body)] {
        fr("refused", mode, {
            derived(
                body,
                step2,
                "refused (settleCall step 2: channel R first)",
                "throw-refused",
            );
            derived(
                body,
                refused,
                "refused (the loud PythscribeRefused)",
                "throw-refused",
            )
        });
    }

    out
}

/// Convert a JS argument to the WASM parameter type.
fn convert_js_to_wasm(name: &str, ty: &WasmType) -> String {
    match ty {
        // i64 params take a JS BigInt. An int arg may already be a BigInt
        // (the arbitrary-precision representation for values past 2**53) or
        // a Number (small int) — accept both.
        // #493a M2 (A4): the marshal step has already refused a non-int (`__gIsInt`), so the
        // value IS an integer: no `Math.trunc` (the v0.2.9 truncation of a float argument is
        // gone with the frozen arm, #493b Mb1a).
        WasmType::I64 => format!("(typeof {n} === \"bigint\" ? {n} : BigInt({n}))", n = name),
        // f64 params take a native double. A large-int arg arrives as a
        // BigInt (the hybrid int form past 2**53) — ToNumber at the WASM
        // JS-API boundary THROWS on BigInt, so __f64Arg coerces it explicitly
        // with the standard int→float conversion. #465: the overflow branch
        // now MATCHES the runtime authority __reqNum — a BigInt beyond double
        // range raises OverflowError ("int too large to convert to float",
        // CPython float(10**400)) instead of silently passing Infinity. A
        // native Number (incl. a boxed __PyFloatW, which ToNumber unwraps via
        // [[NumberData]]) still passes through untouched. #38/#461/#465.
        WasmType::F64 => format!("__f64Arg({n})", n = name),
        WasmType::I32 => format!("{} ? 1 : 0", name),
        WasmType::Ptr => format!("__str_to_wasm({})", name),
        // A.4 R-A4-7: `str | None` is a RETURN-only boundary type (an explicit request's
        // `-> str | None`); no admitted export takes one, so this arm is defensive: a loud
        // `RangeError` (routed to the JS twin by the #364 ladder), never a silent value.
        WasmType::OptStr => format!(
            "(()=>{{throw new RangeError('pythscribe: a str | None argument is not a WASM boundary \
             type (A.4: return-only). expr={}')}})()",
            name
        ),
        WasmType::PtrList(inner) => {
            format!("__list_to_wasm({}, {:?})", name, list_elem_kind(inner))
        }
        WasmType::PtrDict(_, _) => format!("__dict_to_wasm({})", name),
        WasmType::PtrTuple(_) => format!("__tuple_to_wasm({})", name),
        WasmType::PtrClosure { .. } => format!("__closure_to_wasm({})", name),
        // M2a-3b: FIRST-CLASS array glue. A `TypedArray` param is marshalled
        // into WASM linear memory in the `array_buffer.py` layout (16-byte ×8
        // header `[dtype tag @0][ndim @4][shape0 @8][pad @12]`, elements @16),
        // byte-agreeing with the Rust server marshaller and the codegen's
        // `PtrArray` load/store (`emit.rs`: elems@16, shape0@8). `__array_to_wasm`
        // runs the TOTAL runtime check — the buffer MUST be a `TypedArray` of the
        // compiled-for dtype/ndim, else it throws a `PythsBoundaryFault` so settleCall's step 0
        // reroutes to the exact JS twin (#364; a twinless edge target surfaces the
        // loud error). Never a silent misread. NB: in the CURRENT codegen every
        // array param is bound through the write-back local `__wb_arg_<i>` and its
        // pointer produced by `__array_to_wasm` in the `marshal` closure (see the array
        // write-back block below), so this inline arm is not reached today; it is
        // kept correct-and-defensive and becomes the marshalling-table derivation
        // site once M2a-4 adds `Type::Array` shapes to `marshalling_alphabet`.
        WasmType::PtrArray { dtype, ndim } => {
            // W1 r9 (Codex r8 B3): as at the write-back call site, only ndim 1 or 2 reaches the glue
            assert!(
                matches!(*ndim, 1 | 2),
                "Array ndim {ndim} reached the glue emitter (only 1 or 2 is admitted)"
            );
            format!(
                "__array_to_wasm({}, {:?}, {})",
                name,
                dtype.spelling(),
                ndim
            )
        }
        // A bare F32 scalar never crosses the boundary (f32 is only an array
        // element load/store type; array elements promote to f64 on the compute
        // stack — M2a-0 review W1). Defensive throw, never a compiler panic.
        WasmType::F32 => format!(
            "(()=>{{throw new RangeError('pythscribe: a bare f32 scalar is not a boundary type \
             (f32 is only an array element width). arg={}')}})()",
            name
        ),
    }
}

/// Convert a WASM return value to the appropriate JS type.
fn convert_wasm_to_js(expr: &str, ty: &WasmType) -> String {
    match ty {
        // A WASM i64 result arrives as a JS BigInt. Normalize to a Number
        // when it fits the safe-integer range (keeps the fast native
        // representation) but PRESERVE the BigInt past 2**53 — downcasting
        // with bare Number() there would silently lose precision and defeat
        // the arbitrary-precision guarantee for WASM-routed functions.
        WasmType::I64 => format!("__i64ToJs({})", expr),
        WasmType::F64 => format!("__f64Box({})", expr),
        WasmType::I32 => format!("Boolean({})", expr),
        WasmType::Ptr => format!("__str_from_wasm({})", expr),
        // A.4 D-A3: `0` is None, any other value a fresh `[u32 len][bytes]` record
        WasmType::OptStr => format!("__optstr_from_wasm({})", expr),
        WasmType::PtrList(inner) => {
            format!("__list_from_wasm({}, {:?})", expr, list_elem_kind(inner))
        }
        WasmType::PtrDict(_, _) => format!("__dict_from_wasm({})", expr),
        WasmType::PtrTuple(_) => format!("__tuple_from_wasm({})", expr),
        WasmType::PtrClosure { .. } => format!("__closure_from_wasm({})", expr),
        // Non-scalar array RETURNS are #377 → M6 (never in M2 scope), and
        // `check_signature` refuses an `Array` return from WASM admission, so a
        // well-formed admitted function never reaches this arm. Emit a throwing
        // `RangeError` (routed to the JS twin by the #364 ladder) rather than a
        // compiler panic, defensively. F32 is never a top-level return type.
        WasmType::F32 | WasmType::PtrArray { .. } => format!(
            "(()=>{{throw new RangeError('pythscribe: Array/f32 return marshalling is out of \
             scope (array returns are #377/M6). expr={}')}})()",
            expr
        ),
    }
}

/// #565: the generated-raise table's JS copy (generated by `scripts/gen_generated_raises.py` from the ONE table in
/// `verification/message-table.json`; the shims carry the same block between its markers).
const GENERATED_RAISES_JS: &str = include_str!("generated_raises.js");

/// W1 r10/r11 (plans/RCA_W1.md sections 9, 10): THE float-box checker registry every glue that boxes an f64 embeds,
/// EXACTLY `include_str!("float_box_registry.js")`: the single source the two runtime copies' `operators.js` and the
/// three `list_buffer.mjs` copies carry verbatim between the same markers (pinned by
/// `tests/pythscribe/test_w1_box_registry.py`). Every float box class declares its private brand and registers its
/// checker once; a boundary admits a non-primitive float only by a registered checker (no user trap, no property read).
pub const FLOAT_BOX_REGISTRY_JS: &str = include_str!("float_box_registry.js");

/// W1 r11 (plans/RCA_W1.md section 10): the glue's float-box class, emitted verbatim after the registry: its private
/// brand (a private field, no initializer: no extra superclass, no per-box call) is declared in the class and its
/// checker registered once.
pub const FLOAT_BOX_CLASS_JS: &str = "class __PyFloatW extends Number { #pyFloatBrand; static __pyIsBox(o) { return #pyFloatBrand in o; } get __pyfloat__() { return true; } }\n__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);\n";
