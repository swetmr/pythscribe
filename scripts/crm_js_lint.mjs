#!/usr/bin/env node
// #534 C6 gate `crm-js-host-math` (NC-C22; requirements §4.10 H11): no host transcendental and no `**` on a
// Number in the JS runtime, the codegen's inline JS blocks, or emitted JS, except an EXACT allowlist.
//
//   node scripts/crm_js_lint.mjs [--root <repo>] [--emitted <file.js> ...] [--json]
//
// Flagged sites: `Math.<f>` for the 12 CORE-MATH names (exp log log2 log10 sin cos tan asin acos atan atan2
// pow), a computed `Math[...]` access, and every `**` / `**=` operator token. Comments, string / template
// literals and regex literals are skipped by a self-contained tokenizer (no parser dependency is installed
// in this repo; the inputs and the allowlist schema are those of validation `crm-js-host-math`).
//
// Each site belongs to its enclosing TOP-LEVEL declaration. Over `runtime/src/**/*.js` (the GENERATED
// `crm/<f>.js` excluded, the hand-written `crm/_load.js` included) and the raw-string JS blocks of
// `crates/pyths_codegen_js/src/emit.rs`, the per-(file, function, kind) counts must EQUAL the allowlist
// `runtime/crm_lint_allowlist.json` (an extra site, a count change, or a stale entry is RED). An emitted
// file (`--emitted`) may carry a site only in a function the allowlist names for that kind, at most that
// many times. Exit 1 on any finding.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { pathToFileURL } from "node:url";

const CRM = new Set(["exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow"]);
const REGEX_PREV = new Set(["(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "+", "-", "*", "%",
    "<", ">", "~", "^", "return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw",
    "yield", "await", "=>", "&&", "||", "??"]);

/** The flagged sites of JS source `src`: [{line, kind, func}]. */
export function scan(src) {
    const sites = [];
    let i = 0, line = 1, prev = null; // prev: the previous significant token (for the regex heuristic)
    let func = "<module>";
    const lineStart = () => i === 0 || src[i - 1] === "\n";
    const declAt = () => {
        const m = /^(?:export\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/.exec(src.slice(i, i + 200));
        return m ? m[1] : null;
    };
    const skipString = (q) => {
        i++;
        while (i < src.length && src[i] !== q) {
            if (src[i] === "\\") i++;
            else if (src[i] === "\n") line++;
            i++;
        }
        i++;
    };
    const skipTemplate = () => {
        i++;
        while (i < src.length && src[i] !== "`") {
            if (src[i] === "\\") { i += 2; continue; }
            if (src[i] === "\n") line++;
            if (src[i] === "$" && src[i + 1] === "{") {
                i += 2;
                // review r2 S1: a `${...}` body is EXECUTABLE code (`+\`${Math.log(x)}\`` is host math), so its
                // extent is found here and then SCANNED like any other code, its sites belonging to the
                // enclosing declaration. Review r3 S1: the extent is COMMENT-aware as well as string- and
                // regex-aware -- a brace inside `// }` or `/* } */` does not close the body (otherwise
                // `+\`${ // }\n Math.pow(x, y) }\`` would hide the site in the template's text).
                const bodyStart = i, bodyLine = line;
                let depth = 1;
                let last = "(";
                while (i < src.length && depth > 0) {
                    const c = src[i];
                    if (c === "/" && src[i + 1] === "/") {
                        while (i < src.length && src[i] !== "\n") i++;
                        continue; // the newline is counted by the loop
                    }
                    if (c === "/" && src[i + 1] === "*") {
                        i += 2;
                        while (i < src.length && !(src[i] === "*" && src[i + 1] === "/")) { if (src[i] === "\n") line++; i++; }
                        i += 2;
                        continue;
                    }
                    if (c === "{") depth++;
                    else if (c === "}") depth--;
                    else if (c === "'" || c === '"') { skipString(c); last = "s"; continue; }
                    else if (c === "`") { skipTemplate(); last = "s"; continue; }
                    else if (c === "/" && "(,=:[!&|?{};".includes(last)) {
                        // a regex literal inside the template expression (`${s.replace(/'/g, ...)}`)
                        i++;
                        while (i < src.length && src[i] !== "/" && src[i] !== "\n") { if (src[i] === "\\") i++; i++; }
                        i++;
                        last = "r";
                        continue;
                    }
                    else if (c === "\n") line++;
                    if (c !== " " && c !== "\t" && c !== "\n" && c !== "\r") last = c;
                    i++;
                }
                const body = src.slice(bodyStart, depth === 0 ? i - 1 : i);
                for (const s of scan(body)) sites.push({ line: bodyLine + s.line - 1, kind: s.kind, func });
                continue;
            }
            i++;
        }
        i++;
    };
    while (i < src.length) {
        const c = src[i];
        if (lineStart()) {
            const d = declAt();
            if (d) func = d;
        }
        if (c === "\n") { line++; i++; continue; }
        if (c === " " || c === "\t" || c === "\r") { i++; continue; }
        if (c === "/" && src[i + 1] === "/") { while (i < src.length && src[i] !== "\n") i++; continue; }
        if (c === "/" && src[i + 1] === "*") {
            i += 2;
            while (i < src.length && !(src[i] === "*" && src[i + 1] === "/")) { if (src[i] === "\n") line++; i++; }
            i += 2;
            continue;
        }
        if (c === "'" || c === '"') { skipString(c); prev = "str"; continue; }
        if (c === "`") { skipTemplate(); prev = "str"; continue; }
        if (c === "/" && (prev === null || REGEX_PREV.has(prev))) {
            // a regex literal
            i++;
            let cls = false;
            while (i < src.length && (cls || src[i] !== "/") && src[i] !== "\n") {
                if (src[i] === "\\") i++;
                else if (src[i] === "[") cls = true;
                else if (src[i] === "]") cls = false;
                i++;
            }
            i++;
            while (/[a-z]/.test(src[i] || "")) i++;
            prev = "re";
            continue;
        }
        if (/[A-Za-z_$]/.test(c)) {
            let j = i;
            while (j < src.length && /[\w$]/.test(src[j])) j++;
            const id = src.slice(i, j);
            if (id === "Math" && prev !== ".") {
                let k = j;
                while (src[k] === " ") k++;
                if (src[k] === ".") {
                    k++;
                    while (src[k] === " ") k++;
                    let e = k;
                    while (e < src.length && /[\w$]/.test(src[e])) e++;
                    const f = src.slice(k, e);
                    if (CRM.has(f)) sites.push({ line, kind: "Math." + f, func });
                } else if (src[k] === "[") {
                    sites.push({ line, kind: "Math[]", func });
                }
            }
            prev = id;
            i = j;
            continue;
        }
        if (/[0-9]/.test(c)) {
            while (i < src.length && /[\w.]/.test(src[i])) i++;
            prev = "num";
            continue;
        }
        if (c === "*" && src[i + 1] === "*") {
            sites.push({ line, kind: "**", func });
            i += src[i + 2] === "=" ? 3 : 2;
            prev = "**";
            continue;
        }
        // punctuators (longest first for the ones the heuristic cares about)
        const two = src.slice(i, i + 2);
        if (["=>", "&&", "||", "??", "==", "!=", "<=", ">=", "++", "--", "+=", "-="].includes(two)) {
            prev = two;
            i += 2;
            continue;
        }
        prev = c;
        i++;
    }
    return sites;
}

function walk(dir, out) {
    for (const n of readdirSync(dir)) {
        const p = join(dir, n);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (n.endsWith(".js") && !n.includes(".test.")) out.push(p);
    }
    return out;
}

const GENERATED_CRM = /[\\/]crm[\\/](?!_load\.js$)[^\\/]+\.js$/;

/** The JS of every raw string (`r#"…"#`) of emit.rs, as one pseudo-file per block start line. */
function emitRsBlocks(text) {
    const blocks = [];
    const re = /r#"([\s\S]*?)"#/g;
    let m;
    while ((m = re.exec(text)) !== null) {
        const startLine = text.slice(0, m.index).split("\n").length;
        // only blocks that look like JS function / class bodies (the inline runtime tables)
        if (/\bfunction\s+[A-Za-z_$]|\bclass\s+[A-Za-z_$]/.test(m[1])) blocks.push({ startLine, src: m[1] });
    }
    return blocks;
}

function key(s) { return s.file + "\u0000" + s.func + "\u0000" + s.kind; }

export function lint(root, emitted = []) {
    const allow = JSON.parse(readFileSync(join(root, "runtime", "crm_lint_allowlist.json"), "utf8"));
    const findings = [];
    const counts = new Map(); // key -> {file, func, kind, n, lines}
    const add = (file, s, lineOffset = 0) => {
        const k = key({ file, func: s.func, kind: s.kind });
        const r = counts.get(k) || { file, func: s.func, kind: s.kind, n: 0, lines: [] };
        r.n++;
        r.lines.push(s.line + lineOffset);
        counts.set(k, r);
    };
    for (const p of walk(join(root, "runtime", "src"), [])) {
        if (GENERATED_CRM.test(p)) continue;
        const rel = relative(root, p).replace(/\\/g, "/");
        for (const s of scan(readFileSync(p, "utf8"))) add(rel, s);
    }
    const emitRs = "crates/pyths_codegen_js/src/emit.rs";
    for (const b of emitRsBlocks(readFileSync(join(root, emitRs), "utf8"))) {
        for (const s of scan(b.src)) add(emitRs, s, b.startLine - 1);
    }
    const allowed = new Map();
    for (const e of allow.entries) allowed.set(key({ file: e.file, func: e.function, kind: e.kind }), e);
    for (const [k, r] of counts) {
        const e = allowed.get(k);
        if (!e) {
            findings.push(`${r.file}:${r.lines.join(",")}: ${r.kind} in \`${r.func}\` is not allowlisted (host math / a Number \`**\`; route it through the correctly rounded authority)`);
        } else if (e.count !== r.n) {
            findings.push(`${r.file}:${r.lines.join(",")}: ${r.kind} in \`${r.func}\` occurs ${r.n} time(s), the allowlist says ${e.count}`);
        }
    }
    for (const [k, e] of allowed) {
        if (!counts.has(k)) findings.push(`${e.file}: the allowlist entry ${e.kind} in \`${e.function}\` is stale (no such site)`);
    }
    for (const f of emitted) {
        const per = new Map();
        for (const s of scan(readFileSync(f, "utf8"))) {
            const k = s.func + "\u0000" + s.kind;
            per.set(k, (per.get(k) || 0) + 1);
            const ok = allow.entries.filter((e) => e.function === s.func && e.kind === s.kind);
            const cap = ok.reduce((a, e) => Math.max(a, e.count), 0);
            if (cap === 0) findings.push(`${f}:${s.line}: emitted ${s.kind} in \`${s.func}\` (no allowlisted runtime site of that kind)`);
            else if (per.get(k) > cap) findings.push(`${f}:${s.line}: emitted ${s.kind} in \`${s.func}\` exceeds the allowlisted ${cap}`);
        }
    }
    return { findings, sites: [...counts.values()] };
}

// NC-C24 (a) `crm-zero-cost` edge-and-marker lint: over every runtime COPY, no file outside `crm/` imports anything
// under `crm/` (except the enumerated embedded-engine importer of `crm/_load.js`: the regex spec's
// `sre/engine.js`), and no file outside `crm/` carries CR-payload text (the base64 WASM magic, the generated
// header, the CORE-MATH notice line).
const COPIES = ["runtime/src", "pythscribe/_runtime/pyths-runtime/src", "crates/pyths_runtime/js"];
const EDGE = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']*\bcrm\/[^"']*)["']/g;
const MARKERS = ["AGFzbQ", "GENERATED by `pyths crm-runtime`", "CORE-MATH cr_"];
export function edgeLint(root) {
    const findings = [];
    for (const copy of COPIES) {
        const dir = join(root, copy);
        let files;
        try { files = walk(dir, []); } catch { continue; }
        for (const p of files) {
            const rel = relative(root, p).replace(/\\/g, "/");
            if (/\/crm\//.test("/" + relative(dir, p).replace(/\\/g, "/"))) continue; // inside crm/
            const src = readFileSync(p, "utf8");
            for (const m of src.matchAll(EDGE)) {
                const engine = /(^|\/)sre\/engine\.js$/.test(rel) && /crm\/_load\.js$/.test(m[1]);
                if (!engine) findings.push(`${rel}:${src.slice(0, m.index).split("\n").length}: imports ${m[1]} (no core runtime file may import crm/; only emitted program modules link routines)`);
            }
            for (const mk of MARKERS) {
                const i = src.indexOf(mk);
                if (i >= 0) findings.push(`${rel}:${src.slice(0, i).split("\n").length}: carries CR-payload text \`${mk}\` outside crm/`);
            }
        }
    }
    return findings;
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const argv = process.argv.slice(2);
    let root = process.cwd();
    const emitted = [];
    let json = false;
    for (let a = 0; a < argv.length; a++) {
        if (argv[a] === "--root") root = argv[++a];
        else if (argv[a] === "--emitted") { while (argv[a + 1] && !argv[a + 1].startsWith("--")) emitted.push(argv[++a]); }
        else if (argv[a] === "--json") json = true;
    }
    const { findings, sites } = lint(root, emitted);
    findings.push(...edgeLint(root));
    if (json) console.log(JSON.stringify({ findings, sites }, null, 1));
    if (findings.length) {
        console.log("crm-js-host-math RED:\n  " + findings.join("\n  "));
        process.exit(1);
    }
    console.log(`crm-js-host-math GREEN: ${sites.reduce((a, s) => a + s.n, 0)} allowlisted site(s) in ${sites.length} (file, function, kind) groups; ${emitted.length} emitted file(s) clean`);
}
