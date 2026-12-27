// Spec 29-09-26-lib-js-branded-repr R1′ / V2′ — STRUCTURAL GATE: every
// runtime producer of a plain-object dict that stores NATIVELY must reach a
// brand authority sink.
//
// U-1b: `__pyNewDict()` no longer brands, so a producer that fills a fresh
// dict with `obj[k] = v` (or a spread / Object.fromEntries / Object.assign)
// leaves a dict that holds a CALLABLE under a brand key unbranded — the
// classifier then treats it as JS interop and CALLS the stored function
// (the r4 `re.Match.groupdict(default)` regression). The rule:
//
//   a producer `X = <alloc>` is OK iff, in the rest of its enclosing block,
//   (a) it has NO native store (every store goes through `__pyDictWrite`), or
//   (b) it reaches a sink: `__pyDictBrandScan(X)`, `__pyDictBrand(X)`, or
//       `__pyDictFill(src, X, …)`;
//   otherwise it must be ALLOWLISTED below with the reason its values are
//   provably non-callable or it is never a Python dict.
//
// Allocation forms: `__pyNewDict()` (THE dict allocator — every occurrence
// (A72: `return c ? K : __pyNewDict();`, an empty dict or one named constant, is the `return __pyNewDict()` form)
// must be a recognized form, fail-closed), `{}`, a NON-EMPTY object literal
// (`{ a: 1 }`, or `{` ending the line — a multi-line literal), `Object.create(null)`,
// `{ ...x }` and `Object.fromEntries(…)` (the last two are implicit native
// stores). The bound target may be a plain name or a DOTTED member
// (`o.cache = __pyNewDict()`). Store forms: `X[k] = v`, `X.k = v`,
// `Object.assign(X, …)`, `Object.defineProperty(X, …)`, `Reflect.set(X, …)` /
// `Reflect.defineProperty(X, …)` — on X or on a plain ALIAS of it
// (`const o = X;`, transitively). Scanned: runtime/src/** and
// crates/pyths_runtime/js/** (the re-export shim — a divergent copy there is
// gated too), tests excluded. The vendored pip copy
// (pythscribe/_runtime/pyths-runtime/) is NOT scanned: release.sh Phase 1
// regenerates it from runtime/ (prepare_release_payloads.py --vendor) and
// verify_runtime_mirror.py proves it byte-identical.
//
// SCOPE (#490s r5): this is a lexical RATCHET over the recognized allocation
// and store forms above — not a proof that every dict producer is branded.
// Forms it cannot see soundly: a helper that receives the dict and stores into
// it (`fill(r, k, v)`), a destructuring store, an inline literal argument
// (`f({})`). The BACKSTOP for those is the V2′ oracle-derived check: every
// corpus row runs in brand-AUDIT mode (tests/differential/run.mjs), so an
// unbranded dict anywhere reprs as `JSdict{…}` and the row goes RED — pinned
// by the SPOT rows in tests/differential/corpus.d/branded_spots.json
// (br_v2_producers, br_v2p_callable_producers, br_v2b_*).
//
//   node runtime/scripts/check_dict_producers.mjs [root] [--list]   # exit 1 on violation
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..");

// file (repo-relative, /-separated) :: enclosing function :: variable → reason.
export const ALLOWLIST = {
    "runtime/src/linc_table.js::<module>::__LINC_BUILT":
        "never a Python dict: the LINC inclusion table's per-(axis, owner) row cache (key -> the built row or null), read only by __lincRow (sweep18b A16)",
    "runtime/src/linc_table.js::__lincRow::r":
        "never a Python dict: one built LINC row (name -> 1 admitted / 0 refused), read by __lincDecide / __lincRowOf; __lincNames returns a fresh sorted list of its keys, never the row (sweep18b A16)",
    "runtime/src/stdlib/decimal.js::<module>::_BIT":
        "never a Python dict: the decimal port's condition -> bit map (libmpdec mpdecimal.h MPD_* order), read by _trapBits / Context.status / the signal checks (sweep18b A16)",
    "runtime/src/crm/_load.js::__failure::o":
        "never a Python dict: the embedded-WASM loader's frozen exports-shaped FAILURE value (every export name -> the one refusal thrower; #534 C6 R-DEP-4)",
    "runtime/src/operators.js::__pyIntMethodArgs::out":
        "never a Python dict: the internal option bag of int.to_bytes/from_bytes argument binding, consumed by the caller",
    "runtime/src/stdlib/decimal.js::_add::op1":
        "never a Python dict: the decimal port's working copy of an operand's (sign, coefficient, exponent) triple (`_pydecimal.py:_normalize`), consumed inside _add",
    "runtime/src/stdlib/decimal.js::_add::op2":
        "never a Python dict: the decimal port's working copy of an operand's (sign, coefficient, exponent) triple (`_pydecimal.py:_normalize`), consumed inside _add",
    "runtime/src/stdlib/decimal.js::_parseSpec::out":
        "never a Python dict: the parsed format-spec record (`_pydecimal.py:_parse_format_specifier`), read by _format",
    "runtime/src/stdlib/decimal.js::_format::spec":
        "never a Python dict: the parsed format-spec record (`_pydecimal.py:_parse_format_specifier`) adjusted by _format",
    "runtime/src/runtime.js::pyNormalizeStyle::out":
        "never a Python dict: the JSX `style` object handed to React (copy-on-write camelCase of CSS values)",
    "runtime/src/react.js::transformProps::result":
        "never a Python dict: the React props object handed to createElement",
    "runtime/src/react.js::style::result":
        "never a Python dict: the React style object (CSS property values) handed to createElement",
    "runtime/src/web/fetch.js::post::headers":
        "never a Python dict: the fetch() init headers object handed to the platform",
    "runtime/src/web/fetch.js::put::headers":
        "never a Python dict: the fetch() init headers object handed to the platform",
    "runtime/src/web/fetch.js::patch::headers":
        "never a Python dict: the fetch() init headers object handed to the platform",
    "runtime/src/web/fetch.js::constructor::this.headers":
        "value-provably non-callable: HTTP response header values are strings (Headers.entries())",
    // #490s r5: surfaced when non-empty object literals became a recognized allocation form.
    "runtime/src/runtime.js::parseFormatSpec::opts":
        "never a Python dict: the parsed format-spec record consumed by pyFormatSpec",
    "runtime/src/runtime.js::pyStrMod::flags":
        "never a Python dict: the printf conversion-flag record handed to __printfOne",
    "runtime/src/runtime.js::__printfOne::opts":
        "never a Python dict: the internal format-spec record handed to pyFormatSpec",
    "runtime/src/stdlib/bisect.js::__bisectArgs::out":
        "never a Python dict: the bound-argument record destructured by the bisect/insort callers",
    "runtime/src/web/router.js::query_params::<return>":
        "value-provably non-callable: URLSearchParams values are strings",
    // sweep18b r2 A72: main's #706 (3ec682f94) gave every made-stamp authority a memo record.
    "runtime/src/classes.js::__PY_STAMP_classes::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/operators.js::__PY_STAMP_operators::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/refused.js::__PY_STAMP_refused::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/runtime.js::__PY_STAMP::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/types.js::__PY_STAMP_types::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/cmath.js::__PY_STAMP_cmath::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/collections.js::__PY_STAMP_collections::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/copy.js::__PY_STAMP_copy::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/datetime.js::__PY_STAMP_datetime::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/decimal.js::__PY_STAMP_decimal::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/fractions.js::__PY_STAMP_fractions::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/functools.js::__PY_STAMP_functools::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/heapq.js::__PY_STAMP_heapq::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/itertools.js::__PY_STAMP_itertools::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/json.js::__PY_STAMP_json::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/random.js::__PY_STAMP_random::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/re.js::_compiledText::c":
        "never a Python dict: the compiled-pattern record of the re port (_regex, pattern, flags, routes), read by the module's own functions; a Pattern object holds it as `_c`",
    "runtime/src/stdlib/re.js::__PY_STAMP_re::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
    "runtime/src/stdlib/sys.js::__PY_STAMP_sys::memo":
        "never a Python dict: the made-stamp authority's last-unstamped-object memo (last: an object or undefined, queued: a boolean, r: a number), exposed only as a field of the authority object (Symbol.for(\"pyths.made.stamp\")) (#706)",
};

const ALLOC = String.raw`__pyNewDict\(\)|\{\s*\}|Object\.create\(null\)|\{\s*\.\.\.[^{}]*\}|Object\.fromEntries\(|\{\s*(?:[A-Za-z_$"'\[][^{}]*:[^{}]*\}?|$)`;
// A store target: a plain name or a dotted member chain (`this.x`, `o.cache`).
const TARGET = String.raw`(?<![\w$.])((?:[A-Za-z_$][\w$]*\.)*[A-Za-z_$][\w$]*)`;
const IMPLICIT = /^(\{\s*\.\.\.|Object\.fromEntries\()/;
const KEYWORDS = new Set(["if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with"]);
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const indentOf = (l) => l.length - l.trimStart().length;

function listFiles(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = path.join(dir, name);
        if (statSync(p).isDirectory()) { if (name !== "node_modules") listFiles(p, out); continue; }
        if (/\.(m?js)$/.test(name) && !/\.test\.|_test\.|\.map$|fixture/.test(name)) out.push(p);
    }
    return out;
}

// The nearest enclosing function/method header above line `i` (by
// indentation): { name, indent }.
function enclosingFn(lines, i) {
    let ind = indentOf(lines[i]);
    for (let j = i - 1; j >= 0; j--) {
        const l = lines[j];
        if (!l.trim() || indentOf(l) >= ind) continue;
        ind = indentOf(l);
        const m = l.match(/function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(/)
            || l.match(/(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\(|[A-Za-z_$][\w$]*\s*=>)/)
            || l.match(/^\s*(?:static\s+|async\s+|get\s+|set\s+)*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{/)
            || l.match(/^\s*([A-Za-z_$][\w$]*)\s*:\s*(?:async\s*)?(?:function|\()/);
        if (m && !KEYWORDS.has(m[1])) return { name: m[1], indent: ind };
        if (ind === 0) break;
    }
    return { name: "<module>", indent: -1 };
}

// The code after line `i` the producer's stores can live in: for a
// declaration, the rest of its block (up to the first non-blank line indented
// LESS than the producer line); for a plain re-assignment (`out = {}` inside
// an `if`), the rest of the enclosing FUNCTION.
function regionAfter(lines, i, decl) {
    const ind = decl ? indentOf(lines[i]) : enclosingFn(lines, i).indent + 1;
    const out = [lines[i]];
    for (let j = i + 1; j < lines.length; j++) {
        const l = lines[j];
        if (l.trim() && indentOf(l) < ind) break;
        out.push(l);
    }
    return out.join("\n");
}

// The producer's name plus every plain ALIAS bound to it in its region
// (`const o = X;` / `o = X;`), transitively — a store through the alias is a
// store into the producer.
function aliasesOf(v, region) {
    const names = [v];
    for (let k = 0; k < names.length; k++) {
        const re = new RegExp(String.raw`(?:\b(?:const|let|var)\s+)?${TARGET}\s*=(?!=)\s*${esc(names[k])}\s*[;\n]`, "g");
        for (const m of region.matchAll(re)) if (!names.includes(m[1])) names.push(m[1]);
    }
    return names;
}

/** Audit `src` (the text of `rel`); returns violation strings. */
export function auditSource(rel, src, allow = ALLOWLIST) {
    const lines = src.split(/\r?\n/);
    const bad = [];
    const used = new Set();
    const seen = [];
    for (let i = 0; i < lines.length; i++) {
        const raw = lines[i];
        const t = raw.trimStart();
        if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*")) continue;
        const code = raw.replace(/\s\/\/\s.*$/, "");
        const binds = [...code.matchAll(new RegExp(String.raw`(?:\b(?:const|let|var)\s+)?${TARGET}\s*=(?!=)\s*(?:((?:[A-Za-z_$][\w$]*\.)*[A-Za-z_$][\w$]*)\s*\|\|\s*)?(${ALLOC})`, "g"))];
        const ret = code.match(new RegExp(String.raw`\breturn\s+(\{\s*\.\.\.[^{}]*\}|Object\.fromEntries\()`));
        // Fail-closed for THE allocator: every `__pyNewDict()` is a recognized form.
        let nNew = (code.match(/__pyNewDict\(\)/g) || []).length;
        nNew -= binds.filter((m) => m[3] === "__pyNewDict()").length;
        nNew -= (code.match(/\breturn\s+[^;?]*\?\s*[A-Za-z_$][\w$]*\s*:\s*__pyNewDict\(\)\s*;|\breturn\s+__pyNewDict\(\)|\|\|\s*__pyNewDict\(\)|freeze\(\s*__pyNewDict\(\)\s*\)/g) || []).length
            - binds.filter((m) => m[2] !== undefined && m[3] === "__pyNewDict()").length;
        if (nNew > 0 && !/import\s*\{|export function __pyNewDict/.test(code)) {
            bad.push(`${rel}:${i + 1}: unrecognized __pyNewDict() producer form — bind it (\`const X = __pyNewDict()\`) so the gate can check its stores`);
        }
        const producers = binds.map((m) => ({
            v: m[1], implicit: IMPLICIT.test(m[3]), empty: m[2] !== undefined && m[3] === "__pyNewDict()",
            decl: /^(?:const|let|var)\s/.test(m[0]),
        }));
        if (ret) producers.push({ v: "<return>", implicit: true, decl: true });
        for (const p of producers) {
            const at = `${rel}:${i + 1} ${enclosingFn(lines, i).name}() ${p.v}`;
            if (p.empty) { seen.push(`${at}: empty fallback`); continue; } // `X = X || __pyNewDict()`: an EMPTY dict
            const region = regionAfter(lines, i, p.decl);
            const names = p.v === "<return>" ? [] : aliasesOf(p.v, region);
            const anyName = (re) => names.some((n) => re(esc(n)).test(region));
            const native = p.implicit
                || anyName((V) => new RegExp(String.raw`(?<![\w$.])${V}\s*\[(?:[^\[\]]|\[[^\]]*\])*\]\s*=(?!=)`))
                || anyName((V) => new RegExp(String.raw`(?<![\w$.])${V}\.[A-Za-z_$][\w$]*\s*=(?!=)`))
                || anyName((V) => new RegExp(String.raw`(?:Object|Reflect)\.(?:assign|defineProperty|set)\(\s*${V}\s*[,)]`));
            if (!native) { seen.push(`${at}: routed (no native store)`); continue; }
            const sink = p.v !== "<return>" && (
                anyName((V) => new RegExp(String.raw`__pyDictBrand(?:Scan)?\(\s*${V}\s*\)`))
                || anyName((V) => new RegExp(String.raw`__pyDictFill\([^,]+,\s*${V}\s*[,)]`)));
            if (sink) { seen.push(`${at}: native + brand sink`); continue; }
            const key = `${rel}::${enclosingFn(lines, i).name}::${p.v}`;
            if (key in allow) { used.add(key); seen.push(`${at}: ALLOWLISTED`); continue; }
            seen.push(`${at}: VIOLATION`);
            bad.push(`${rel}:${i + 1}: dict producer \`${p.v}\` in ${key.split("::")[1]}() stores natively with no brand-authority sink `
                + `(route the stores through __pyDictWrite, or end with __pyDictBrandScan(${p.v})) — key ${key}`);
        }
    }
    return { bad, used, seen };
}

/** Audit a runtime tree rooted at `root` (default: the repo). */
export function auditDictProducers(root = REPO, allow = ALLOWLIST) {
    const files = [];
    for (const d of ["runtime/src", "crates/pyths_runtime/js"]) {
        try { listFiles(path.join(root, d), files); } catch { /* absent copy */ }
    }
    const bad = [];
    const used = new Set();
    const seen = [];
    for (const f of files) {
        const rel = path.relative(root, f).split(path.sep).join("/");
        const r = auditSource(rel, readFileSync(f, "utf8"), allow);
        bad.push(...r.bad);
        for (const k of r.used) used.add(k);
        seen.push(...r.seen);
    }
    // A stale allowlist entry is a violation too (both directions of the ratchet).
    for (const k of Object.keys(allow)) if (!used.has(k)) bad.push(`stale allowlist entry (no such producer): ${k}`);
    return { bad, files: files.length, seen };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const argv = process.argv.slice(2).filter((a) => a !== "--list");
    const root = argv[0] ? path.resolve(argv[0]) : REPO;
    const { bad, files, seen } = auditDictProducers(root);
    if (process.argv.includes("--list")) for (const s of seen) console.log(`[dict-producers] ${s}`);
    for (const b of bad) console.error(`[dict-producers] ${b}`);
    console.log(`[dict-producers] ${files} files audited, ${bad.length} violation(s)`);
    process.exit(bad.length ? 1 : 0);
}
