// THE import rewiring of a compiled program for the differential runners (moved verbatim out of run.mjs for
// DIFFKIT, so run.mjs and the toolkit's `compile` lane rewire through ONE function): bare `pyths-runtime`
// specifiers become absolute file:// URLs into a tree's runtime/, so node loads the compiled .js with no
// package.json or import map. `repoRoot` picks the tree (diffkit runs a main tree and a head tree side by side).
//
// CLI (diffkit's compile lane):  node rewire.mjs <compiled.js> <out.mjs> <repoRoot> [--brand-audit]
//   writes the rewired program to <out.mjs> (with run.mjs's brand-audit prologue when asked) and rewires a
//   co-located <compiled>.glue.js IN PLACE, exactly as run.mjs does for an auto-routed (WASM) program.
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { builtinModules } from "node:module";

export const DEFAULT_REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

/** Rewrite bare-specifier imports in compiled JS to absolute file:// URLs
 *  so Node can load the .js without a package.json or import map. */
export function rewireImports(jsSource, repoRoot = DEFAULT_REPO_ROOT) {
    const runtimeIndex = path.resolve(repoRoot, "runtime", "src", "index.js");
    const runtimeStdlibDir = path.resolve(repoRoot, "runtime", "src", "stdlib");
    const runtimeUrl = pathToFileURL(runtimeIndex).href;
    const asyncioUrl = pathToFileURL(path.resolve(repoRoot, "runtime", "asyncio.js")).href;
    return jsSource
        .replace(/from\s+["']pyths-runtime\/asyncio["']/g, `from "${asyncioUrl}"`)
        .replace(/from\s+["']pyths-runtime\/react["']/g,   `from "${runtimeUrl}"`)
        .replace(/from\s+["']pyths-runtime\/stdlib\/([a-zA-Z0-9_]+)["']/g, (_m, mod) => {
            // LINC R1a: the package's `./stdlib/<m>` export IS the module facade (exactly the inclusion table's
            // names); a tree without facades (a pre-LINC main tree) loads the shim itself, as before
            const facade = path.join(runtimeStdlibDir, `${mod}.facade.js`);
            const url = pathToFileURL(existsSync(facade) ? facade : path.join(runtimeStdlibDir, `${mod}.js`)).href;
            return `from "${url}"`;
        })
        // #534 C6: the link prologue (`import "pyths-runtime/crm/<f>";`) and the never-inline imports
        .replace(/import\s+["']pyths-runtime\/crm\/([a-z0-9_]+)["']/g, (_m, f) =>
            `import "${pathToFileURL(path.join(repoRoot, "runtime", "src", "crm", `${f}.js`)).href}"`)
        .replace(/from\s+["']pyths-runtime\/(crm_link|refused)["']/g, (_m, m) =>
            `from "${pathToFileURL(path.join(repoRoot, "runtime", "src", `${m}.js`)).href}"`)
        .replace(/from\s+["']pyths-runtime["']/g,          `from "${runtimeUrl}"`);
}

// relfix: THE in-repo module closure of an ES module entry -- every file it reaches through a RELATIVE specifier,
// transitively, as sorted repo-relative POSIX paths (the entry included). A scratch copy that RUNS a copied entry
// (branded_controls.mjs V-HASHSEED, diffkit's controls, the jsinterop drill, the list_buffer.mjs shim copies) copies
// exactly this set, so a new import in the entry reaches the copy with no edit at the copy site.
// relfix r2 (Codex r1 BLOCKER rewire.mjs:46): the reader is a WHITELIST over a tokenizer, never a pattern list. A
// line-anchored regex silently missed `const x = 0; import ... from "./rewire.mjs"` and `await import(dep)`, so the
// closure came back SMALLER with no signal. Now every `import` keyword token and every top-level `export` in the CODE
// (comments, strings, template text and regex literals are lexed, not matched) must be one of SUPPORTED_FORMS, or the
// reader throws naming the file, line and form. Bare specifiers (`node:*`, packages) are the host's. Fail-closed: a
// relative specifier that names no file, or leaves the repo, throws.
export const SUPPORTED_FORMS = Object.freeze([
    'import "x"', 'import <clause> from "x"', 'export * [as n] from "x"', 'export { ... } from "x"',
    'import("x") / import(`x`) with a literal, optional second argument', "import.meta",
]);
export class ModuleFormError extends Error {}

// relfix r3 (Codex r2 BLOCKER rewire.mjs:111; N1 of plans/RCA_relfix.md "Round 3"): round 2 whitelisted the FORM of a
// load but classified the extracted VALUE by its raw spelling with an open default: `".\/rewire.mjs"` (V8's value:
// `./rewire.mjs`) did not start with `./`, so it fell to "a bare host specifier" and was silently left out. Now the
// value is (1) the literal's ECMA-262 string value, decoded by cookLiteral (the decode V8 does), and (2) classified by
// classifySpecifier into a CLOSED partition -- relative (followed), host (a Node builtin or an npm package name by its
// grammar), or a ModuleFormError naming it. No value reaches an "ignored" branch.
// relfix r4 (owner 2026-11-11, "close the tooling fix by proxy"): the claim is that the forms in the tree TODAY are read
// and the forms named in the refusals below are refused. Completeness over forms that do not occur in the tree is NOT
// claimed: `createRequire` reached through a namespace import (`import * as m from "node:module";
// m.createRequire(...)`, Codex r3 finding 6) and a loader alias imported from another module (Codex r3 finding 7) are
// such forms; they are recorded with their witnesses in plans/BACKLOG_relfix.md, not read.
const NODE_BUILTINS = new Set(builtinModules);
// npm package name (scoped or not), optionally with a subpath; no `.`/`..` segment, no backslash (checked separately)
const PACKAGE_NAME = /^(?:@[a-z0-9~-][a-z0-9._~-]*\/)?[a-z0-9~-][a-z0-9._~-]*(?:\/[A-Za-z0-9._~@+-]+)*$/;

/** The string value (ECMA-262 SV / template TV) of a literal's raw body: the escapes module code allows are decoded;
 *  a legacy octal escape and `\8`/`\9` (SyntaxErrors in module code) are refused. */
export function cookLiteral(raw, file = "<src>", line = 0) {
    const bad = (what) => { throw new ModuleFormError(`module closure: ${file}:${line}: ${what} in a string literal`); };
    const hex = (h, n) => { if (h.length !== n || !/^[0-9A-Fa-f]+$/.test(h)) bad("a malformed escape"); return parseInt(h, 16); };
    let out = "";
    for (let i = 0; i < raw.length; i++) {
        const c = raw[i];
        if (c !== "\\") { out += c; continue; }
        const d = raw[++i];
        if (d === undefined) bad("a trailing backslash");
        switch (d) {
            case "n": out += "\n"; break;
            case "t": out += "\t"; break;
            case "r": out += "\r"; break;
            case "b": out += "\b"; break;
            case "f": out += "\f"; break;
            case "v": out += "\v"; break;
            case "0":
                if (/[0-9]/.test(raw[i + 1] ?? "")) bad("a legacy octal escape");
                out += "\0"; break;
            case "1": case "2": case "3": case "4": case "5": case "6": case "7": case "8": case "9":
                bad("a legacy octal or \\8/\\9 escape"); break;
            case "x": out += String.fromCharCode(hex(raw.slice(i + 1, i + 3), 2)); i += 2; break;
            case "u":
                if (raw[i + 1] === "{") {
                    const e = raw.indexOf("}", i + 2);
                    if (e < 0) bad("a malformed escape");
                    const cp = hex(raw.slice(i + 2, e), raw.slice(i + 2, e).length || 1);
                    if (cp > 0x10FFFF) bad("a code point escape above U+10FFFF");
                    out += String.fromCodePoint(cp); i = e;
                } else { out += String.fromCharCode(hex(raw.slice(i + 1, i + 5), 4)); i += 4; }
                break;
            case "\r": if (raw[i + 1] === "\n") i++; break;           // a line continuation contributes nothing
            case "\n": case "\u2028": case "\u2029": break;
            default: out += d;                                       // an identity escape: `\/` is `/`
        }
    }
    return out;
}

/** THE classification of a decoded specifier: "relative" | "host", or a ModuleFormError naming it. */
export function classifySpecifier(spec, file = "<src>") {
    const refuse = (why) => { throw new ModuleFormError(`module closure: ${file}: ${why} ${JSON.stringify(spec)} ` +
        `(a specifier is relative "./x" / "../x", a Node builtin, or an npm package name)`); };
    if (spec.includes("\\")) refuse("a specifier with a backslash");
    if (spec.startsWith("./") || spec.startsWith("../")) return "relative";
    if (spec.startsWith("/") || /^[A-Za-z][A-Za-z0-9+.-]*:/.test(spec) && !spec.startsWith("node:"))
        refuse("absolute specifier");
    if (spec.startsWith("node:")) { if (NODE_BUILTINS.has(spec) || NODE_BUILTINS.has(spec.slice(5))) return "host"; refuse("an unknown node: builtin"); }
    if (NODE_BUILTINS.has(spec)) return "host";
    if (PACKAGE_NAME.test(spec) && !spec.split("/").some((p) => p === "." || p === "..")) return "host";
    refuse("a specifier that is neither relative nor a host module name");
}

const ID_START = /[A-Za-z_$\u0080-￿]/;
const ID_PART = /[A-Za-z0-9_$\u0080-￿]/;
// after one of these a `/` starts a regex literal (an expression may begin), otherwise it is division
const REGEX_AFTER_KEYWORDS = new Set(["return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw",
    "case", "do", "else", "yield", "await"]);

/** The tokens of an ES module: {k: "id"|"str"|"tmpl"|"num"|"p"(punctuator)|"re", v, line, depth} where depth is the
 *  `{ ( [` nesting depth (template substitutions included). A template literal with substitutions yields a
 *  `tmpl` token with v = null followed by the substitution's own tokens. Throws ModuleFormError on an unterminated
 *  string, template, comment or regex literal (a reader that lost its place must not go on reading). */
export function jsTokens(src, file = "<src>") {
    const out = [];
    const stack = [];          // "{", "(", "[" or "${" (a template substitution)
    let i = 0, line = 1;
    const n = src.length;
    const fail = (what) => { throw new ModuleFormError(`module closure: ${file}:${line}: unterminated ${what}`); };
    const prevSig = () => out.length ? out[out.length - 1] : null;
    const regexAllowed = () => {
        const t = prevSig();
        if (!t) return true;
        if (t.k === "num" || t.k === "str" || t.k === "tmpl" || t.k === "re") return false;
        if (t.k === "id") return REGEX_AFTER_KEYWORDS.has(t.v);
        return !(t.v === ")" || t.v === "]" || t.v === "}" || t.v === "++" || t.v === "--");
    };
    const push = (k, v) => out.push({ k, v, line, depth: stack.length });
    const template = () => {           // i is just past a "`" or a substitution's closing "}"
        let text = "", startLine = line;
        while (true) {
            if (i >= n) { line = startLine; fail("template literal"); }
            const c = src[i];
            if (c === "\\") { text += src.slice(i, i + 2); if (src[i + 1] === "\n") line++; i += 2; continue; }
            if (c === "`") { i++; return { text, done: true }; }
            if (c === "$" && src[i + 1] === "{") { i += 2; return { text, done: false }; }
            if (c === "\n") line++;
            text += c; i++;
        }
    };
    const startTemplate = (continued) => {
        const r = template();
        if (!continued) push("tmpl", r.done ? r.text : null);
        if (!r.done) stack.push("${");
    };
    while (i < n) {
        const c = src[i];
        if (c === "\n") { line++; i++; continue; }
        if (c === " " || c === "\t" || c === "\r" || c === "\f" || c === "\v" || c === "﻿" || c === " ") { i++; continue; }
        if (c === "/" && src[i + 1] === "/") { while (i < n && src[i] !== "\n") i++; continue; }
        if (c === "/" && src[i + 1] === "*") {
            const e = src.indexOf("*/", i + 2);
            if (e < 0) fail("block comment");
            for (let j = i; j < e; j++) if (src[j] === "\n") line++;
            i = e + 2; continue;
        }
        if (c === "#" && i === 0 && src[1] === "!") { while (i < n && src[i] !== "\n") i++; continue; }
        if (c === '"' || c === "'") {
            let j = i + 1, v = "";
            while (j < n && src[j] !== c) {
                if (src[j] === "\n") fail("string literal");
                if (src[j] === "\\") { if (src[j + 1] === "\n") line++; v += src.slice(j, j + 2); j += 2; continue; }
                v += src[j++];
            }
            if (j >= n) fail("string literal");
            push("str", v); i = j + 1; continue;
        }
        if (c === "`") { i++; startTemplate(false); continue; }
        if (c === "\\") {
            // outside a literal or comment a backslash can only start an escaped identifier (`\u0069mport`): V8 rejects
            // an escaped keyword and the reader does not decode identifiers, so it is refused, never misread
            throw new ModuleFormError(`module closure: ${file}:${line}: unsupported module form an identifier spelled with an escape`);
        }
        if (ID_START.test(c)) {
            let j = i + 1;
            while (j < n && ID_PART.test(src[j])) j++;
            push("id", src.slice(i, j)); i = j; continue;
        }
        if (/[0-9]/.test(c) || (c === "." && /[0-9]/.test(src.charAt(i + 1)))) {
            let j = i + 1;
            while (j < n && /[0-9A-Za-z_.]/.test(src[j])) j++;
            push("num", src.slice(i, j)); i = j; continue;
        }
        if (c === "/" && regexAllowed()) {
            let j = i + 1, cls = false;
            while (j < n) {
                const d = src[j];
                if (d === "\n") fail("regular expression literal");
                if (d === "\\") { j += 2; continue; }
                if (d === "[") cls = true; else if (d === "]") cls = false; else if (d === "/" && !cls) break;
                j++;
            }
            if (j >= n) fail("regular expression literal");
            j++;
            while (j < n && ID_PART.test(src[j])) j++;
            push("re", src.slice(i, j)); i = j; continue;
        }
        if (c === "{" || c === "(" || c === "[") { push("p", c); stack.push(c); i++; continue; }
        if (c === "}" && stack[stack.length - 1] === "${") { stack.pop(); i++; startTemplate(true); continue; }
        if (c === "}" || c === ")" || c === "]") { stack.pop(); push("p", c); i++; continue; }
        const three = src.slice(i, i + 3), two = src.slice(i, i + 2);
        const p = ["...", "===", "!==", "**=", "<<=", ">>=", "&&=", "||=", "??="].includes(three) ? three
            : ["=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=",
               "^=", "**", "<<", ">>"].includes(two) ? two : c;
        push("p", p); i += p.length;
    }
    if (stack.includes("${")) fail("template literal");
    return out;
}

/** The module specifiers an ES module loads, read by the whitelist above (a URL query/fragment, `./x.js?copy=A`, names
 *  the same FILE and is dropped). Throws ModuleFormError naming any `import`/`export` occurrence outside it. */
export function moduleSpecifiers(src, file = "<src>") {
    const toks = jsTokens(src, file);
    const specs = [];
    const refuse = (t, form) => {
        throw new ModuleFormError(`module closure: ${file}:${t.line}: unsupported module form ${form} ` +
            `(the closure reads only: ${SUPPORTED_FORMS.join("; ")})`);
    };
    const lit = (t) => t && (t.k === "str" || (t.k === "tmpl" && t.v !== null));
    const val = (t) => cookLiteral(t.v, file, t.line);
    const isP = (t, v) => t && t.k === "p" && t.v === v;
    const fromClause = (j) => {            // tokens up to `from "x"`, inside a whitelisted clause alphabet
        for (; j < toks.length; j++) {
            const t = toks[j];
            if (t.k === "id" && t.v === "from" && toks[j + 1] && toks[j + 1].k === "str") return j + 1;
            if (t.k === "id" || t.k === "str" || (t.k === "p" && ["{", "}", ",", "*"].includes(t.v))) continue;
            return -1;
        }
        return -1;
    };
    for (let i = 0; i < toks.length; i++) {
        const t = toks[i];
        if (t.k !== "id" || (t.v !== "import" && t.v !== "export" && t.v !== "require" && t.v !== "createRequire" && t.v !== "registerHooks")) continue;
        const prev = toks[i - 1], next = toks[i + 1];
        if (isP(prev, ".") || isP(prev, "?.")) continue;                  // a property name: x.import
        if (isP(next, ":") && prev && (isP(prev, "{") || isP(prev, ","))) continue;   // an object key: { import: 1 }
        // relfix r3: CommonJS loading and loader hooks are loaders outside the read forms: refused, never left unread
        if (t.v === "require" || t.v === "createRequire" || t.v === "registerHooks") refuse(t, `\`${t.v}\` (a loader outside the read forms)`);
        if (t.v === "export") {
            if (t.depth !== 0) refuse(t, "`export` below the module's top level");
            if (isP(next, "*") || isP(next, "{")) {
                let j = i + 1;
                if (isP(next, "{")) { while (j < toks.length && !isP(toks[j], "}")) j++; j++; }
                else { j++; if (toks[j] && toks[j].k === "id" && toks[j].v === "as") j += 2; }
                const f = toks[j];
                if (f && f.k === "id" && f.v === "from") {
                    if (!toks[j + 1] || toks[j + 1].k !== "str") refuse(t, "`export ... from` without a string specifier");
                    specs.push(val(toks[j + 1]));
                } else if (isP(next, "*")) refuse(t, "`export *` without `from \"x\"`");
            }
            continue;                                                         // export const/function/default/{a, b}
        }
        if (isP(next, ".")) {
            if (toks[i + 2] && toks[i + 2].k === "id" && toks[i + 2].v === "meta") continue;
            refuse(t, "`import.<not meta>`");
        }
        if (isP(next, "(")) {
            const a = toks[i + 2], after = toks[i + 3];
            if (lit(a) && (isP(after, ")") || isP(after, ","))) { specs.push(val(a)); continue; }
            refuse(t, "a dynamic `import(...)` whose specifier is not a string literal");
        }
        if (t.depth !== 0) refuse(t, "an `import` statement below the module's top level");
        if (next && next.k === "str") { specs.push(val(next)); continue; }
        const j = fromClause(i + 1);
        if (j < 0) refuse(t, "an `import` statement the reader cannot parse");
        specs.push(val(toks[j]));
    }
    return specs.map((s) => s.replace(/[?#].*$/, ""));
}
export function localModuleClosure(entry, repoRoot = DEFAULT_REPO_ROOT) {
    const root = path.resolve(repoRoot);
    const seen = new Set();
    const todo = [path.resolve(entry)];
    while (todo.length) {
        const f = todo.pop();
        const rel = path.relative(root, f).split(path.sep).join("/");
        if (seen.has(rel)) continue;
        if (rel.startsWith("../") || rel === ".." || path.isAbsolute(rel)) throw new Error(`module closure: ${f} is outside ${root}`);
        if (!existsSync(f)) throw new Error(`module closure: ${rel} is imported but does not exist`);
        seen.add(rel);
        for (const spec of moduleSpecifiers(readFileSync(f, "utf8"), rel)) {
            if (classifySpecifier(spec, rel) === "relative") todo.push(path.resolve(path.dirname(f), spec));
        }
    }
    return [...seen].sort();
}

// branded repr V2 (spec 29-09-26-lib-js-branded-repr): run.mjs runs every compiled row in brand-audit mode
export const BRAND_AUDIT_PROLOGUE = "globalThis.__PYTHS_BRAND_AUDIT__ = true;" + String.fromCharCode(10);

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    const [jsPath, outPath, repoRoot, ...flags] = process.argv.slice(2);
    if (!jsPath || !outPath || !repoRoot || flags.some(f => f !== "--brand-audit")) {
        console.error("usage: node rewire.mjs <compiled.js> <out.mjs> <repoRoot> [--brand-audit]");
        process.exit(2);
    }
    const body = rewireImports(readFileSync(jsPath, "utf8"), path.resolve(repoRoot));
    writeFileSync(outPath, (flags.includes("--brand-audit") ? BRAND_AUDIT_PROLOGUE : "") + body, "utf8");
    const gluePath = jsPath.replace(/\.js$/, ".glue.js");
    if (existsSync(gluePath)) writeFileSync(gluePath, rewireImports(readFileSync(gluePath, "utf8"), path.resolve(repoRoot)), "utf8");
}
