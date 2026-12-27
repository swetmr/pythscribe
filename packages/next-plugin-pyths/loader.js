import { existsSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { basename, dirname, resolve as resolvePath } from "node:path";
import {
    GLUE_QUERY,
    WASM_QUERY,
    compileModule,
    isRefusedOutput,
    readDepsRecord,
    resolvePythsCommand,
    rewriteDeclarationSpecifiers,
    rewriteGlue,
    rewriteGlueImport,
    writeGeneratedSibling,
} from "./pyths-safe.js";

// The compiler the loader runs, for a precompile step that must run the same one (PYTHS_BIN first).
export { resolvePythsCommand };

// The loader never reads `source` (it compiles the file by path), so it runs in
// raw mode: the `.wasm` sidecar rule returns bytes through the same loader.
export const raw = true;

/**
 * Rewrite extensionless RELATIVE import specifiers in compiled output to
 * explicit `./X.psc` / `./X.ps` when a PythScribe sibling exists on disk.
 *
 * Why: bundler `resolve.extensions` order is GLOBAL and puts `.tsx`/`.ts`
 * before `.psc`/`.ps` (so plain `.tsx` imports keep working). But a module
 * *compiled from PythScribe* that imports `./Counter` means the PythScribe
 * `Counter.ps(c)` — in a dual-track app where a `Counter.tsx` oracle sits
 * beside it, global order silently resolves the `.tsx` instead. An explicit
 * extension bypasses resolve order on BOTH webpack and Turbopack and routes
 * the import through this loader. (The Vite plugin solves the same problem
 * with an importer-aware `resolveId` hook; webpack/Turbopack have no
 * importer-conditional resolution, so we rewrite the emitted specifier.)
 *
 * Only touches static `import`/`export ... from` specifiers that are
 * relative and have no extension; `.psc` is preferred over `.ps` (matching
 * the deploy-compressed convention).
 *
 * Only DECLARATIONS are rewritten, and only at the spans the compiler
 * recorded for them (`deps`, the checked `<stem>.js.deps.json` that
 * `compileModule` returns): the plugin never reads the JavaScript, so an
 * `import ... from "./x"` spelled inside a user string, a template literal, a
 * comment or a regular expression is data and keeps its value.
 */
export function rewritePsImports(code, importerPath, deps) {
    return rewriteDeclarationSpecifiers(code, deps, psSpecifierResolver(importerPath));
}

/**
 * For a precompile step (a "use client" island compiled ahead of time with
 * `pyths compile <src> -o <jsPath> --emit-deps`): rewrite `jsPath` in place
 * with `rewritePsImports`, from the record the compiler wrote beside it
 * (`<jsPath>.deps.json`, checked against the file and, when it names one, the
 * glue beside it), then remove the record. Returns the rewritten text.
 */
export function rewritePsImportsInFile(jsPath, importerPath) {
    const depsPath = jsPath + ".deps.json";
    if (!existsSync(depsPath)) {
        throw new Error(`pyths: ${jsPath} has no dependency record (compile it with --emit-deps)`);
    }
    const json = readFileSync(depsPath, "utf-8");
    let glueFile = null;
    try {
        glueFile = JSON.parse(json)?.glue?.file ?? null;
    } catch { /* readDepsRecord reports it */ }
    if (glueFile !== null && !/^[A-Za-z0-9_][A-Za-z0-9_.-]*\.glue\.js$/.test(String(glueFile))) {
        throw new Error(`pyths: ${depsPath} names the glue ${JSON.stringify(glueFile)}, not a file beside the module`);
    }
    const code = readFileSync(jsPath, "utf-8");
    const glue = glueFile === null ? null : readFileSync(resolvePath(dirname(jsPath), glueFile), "utf-8");
    const out = rewritePsImports(code, importerPath, readDepsRecord(json, code, glue));
    writeFileSync(jsPath, out);
    unlinkSync(depsPath);
    return out;
}

/**
 * The specifier resolver `rewritePsImports` applies: an extensionless relative
 * specifier becomes `spec.client.js` / `spec.psc` / `spec.ps` when that sibling
 * exists beside the importer, else it is kept (null).
 */
export function psSpecifierResolver(importerPath) {
    const dir = dirname(importerPath);
    return (spec) => {
        if (!spec.startsWith(".") || /\.[a-zA-Z0-9]+$/.test(spec)) return null; // not relative, or has an extension
        // `.client.js` first: a PRE-COMPILED "use client" island (Turbopack's
        // client-reference proxy can't handle custom-extension module ids, so
        // islands are precompiled to real JS under a name the loader's own
        // transient `X.js` output can never collide with). Then the live
        // loader-compiled PythScribe sources, compressed first.
        for (const ext of [".client.js", ".psc", ".ps"]) {
            if (existsSync(resolvePath(dir, spec + ext))) return spec + ext;
        }
        return null;
    };
}

/**
 * A compiled module's `.js` with its declarations rewritten in ONE pass over
 * the record's spans: the kernels' glue becomes the `?pyths-glue` module of
 * this same file (#444), every other extensionless relative specifier goes
 * through `psSpecifierResolver`.
 */
function rewriteModule(compiled, filePath) {
    const resolveOthers = psSpecifierResolver(filePath);
    return compiled.sidecars
        ? rewriteGlueImport(compiled.code, compiled.deps, compiled.sidecars.stem,
            `./${basename(filePath)}?${GLUE_QUERY}`, resolveOthers)
        : rewriteDeclarationSpecifiers(compiled.code, compiled.deps, resolveOthers);
}

/**
 * Webpack / Turbopack loader for PythScribe .ps and .psc files.
 * Compiles source to JavaScript using the pyths CLI.
 * `.psc` (compressed) sources are expanded by the CLI before compilation.
 * Returns source maps when available for browser DevTools debugging.
 *
 * In dev mode, passes `--react-refresh` to the CLI so `@component`
 * functions are emitted with `$RefreshSig$` / `$RefreshReg$` calls, then
 * wraps the compiled module with a small prelude/postlude that installs
 * Next.js's `react-refresh/runtime` globals and registers the module
 * with webpack HMR. Result: state-preserving Fast Refresh on `.ps`/`.psc`
 * edits, matching the experience for `.tsx`.
 *
 * #444: with automatic routing (the default; `target: "js"` opts out) a
 * module whose kernels the compiler routes to WebAssembly has two sidecars,
 * which the bundler gets as modules of the same file: `<file>?pyths-glue`
 * (the glue, `options.sidecar === "glue"`) and `<file>?pyths-wasm` (the bytes,
 * `options.sidecar === "wasm"`, an asset rule: the bundler fingerprints,
 * copies and serves it). All three share one compile (`compileModule`).
 */
export default function pythsLoader() {
    const options = this.getOptions();
    // SECURITY (#1, CWE-426): `loader.js` is a PUBLIC export — a project can
    // wire it into webpack/Turbopack directly and pass any `pythsBin`, bare
    // name included. So the loader NEVER trusts the option: it re-resolves
    // through `resolvePythsCommand`, which only ever yields an absolute
    // command. The one exception is the pair `index.js` itself hands down
    // (`pythsPrefixArgs` present), which is already resolved — re-resolving it
    // would drop the launcher prefix. `runPyths` refuses a non-absolute
    // command either way, so a bare name can never reach `execFileSync`.
    const cmd = Array.isArray(options.pythsPrefixArgs)
        ? { command: options.pythsBin, prefixArgs: options.pythsPrefixArgs }
        : resolvePythsCommand({ pythsBin: options.pythsBin });
    const refreshOpt = options.reactRefresh ?? "auto";
    const filePath = this.resourcePath;
    // Emit a TS declaration sibling (default on) so .ts consumers of
    // `import './Foo.ps'` get precise types instead of `any`. Opt out with
    // `emitDts: false` in the plugin options.
    const emitDts = options.emitDts ?? true;
    const declPath = filePath.endsWith(".psc")
        ? filePath.replace(/\.psc$/, ".d.psc.ts")
        : filePath.replace(/\.ps$/, ".d.ps.ts");

    // `this.hot` is webpack's HMR signal; `this.mode === "development"`
    // is the more direct switch. Either resolves to "this is a dev
    // build, emit Refresh-aware code".
    const isDev = this.mode === "development" || this.hot === true;
    const refreshEnabled = refreshOpt === true
        || (refreshOpt === "auto" && isDev);

    // #444: no `--target` is automatic routing (js+wasm); `target: "js"` pins
    // JavaScript only. SECURITY (#6, CWE-73): `compileModule` compiles into a
    // PRIVATE per-invocation directory and removes it; nothing is created or
    // deleted next to the user's source.
    // Without the source map is the fallback compile (still private, still with
    // the dependency record: nothing is ever rewritten without one).
    const fallbackArgs = [];
    if (options.target === "js") fallbackArgs.push("--target", "js");
    if (refreshEnabled) fallbackArgs.push("--react-refresh");
    // 609c D5: the build facts the plugin pre-scanned (a string spec; null = not passed).
    if (typeof options.buildFacts === "string" && /^(none|[a-z,]+)$/.test(options.buildFacts)) {
        fallbackArgs.push("--build-facts", options.buildFacts);
    }
    const compileArgs = ["--sourcemap", ...fallbackArgs];
    fallbackArgs.push("--no-dts");
    // `.d.ts` is default-ON in the compiler as of 0.2.2, so honoring
    // `emitDts: false` now requires an explicit `--no-dts` (a bare omission
    // would still emit the declaration). `--dts` when true is redundant but
    // kept for clarity / older compiler pins.
    compileArgs.push(emitDts ? "--dts" : "--no-dts");

    if (options.sidecar === "glue" || options.sidecar === "wasm") {
        let sidecars;
        try {
            ({ sidecars } = compileModule(cmd, filePath, compileArgs));
            if (!sidecars) throw new Error("it routes no kernel to WebAssembly (no glue, no .wasm)");
        } catch (err) {
            this.emitError(new Error(`PythScribe: ${filePath}: no WASM ${options.sidecar}: ${err.message}`));
            return options.sidecar === "wasm" ? Buffer.alloc(0) : "";
        }
        if (options.sidecar === "wasm") return sidecars.wasm;
        // the module URL becomes the bundler's own asset reference (`new URL(<asset>, import.meta.url)`);
        // a server compile's glue carries the bytes (`options.inlineWasm`: no file URL for an asset there)
        const wasmRequest = `./${basename(filePath)}?${WASM_QUERY}`;
        const expr = options.inlineWasm
            ? `new URL(${JSON.stringify("data:application/wasm;base64," + sidecars.wasm.toString("base64"))})`
            : `new URL(${JSON.stringify(wasmRequest)}, import.meta.url)`;
        return rewriteGlue(sidecars.glue, sidecars.glueDeps, sidecars.stem, expr);
    }

    // Deferred until the compile is read: the `.d.ps.ts` sibling is the only
    // file we write beside the user's source.
    let pendingDts = null;

    try {
        const compiled = compileModule(cmd, filePath, compileArgs);
        if (emitDts && compiled.dts !== null) pendingDts = compiled.dts;
        const rawCode = rewriteModule(compiled, filePath);
        const jsCode = refreshEnabled
            ? wrapWithRefreshShim(rawCode, filePath)
            : rawCode;
        // Return code + source map via callback
        this.callback(null, jsCode, compiled.map);
    } catch (err) {
        if (isRefusedOutput(err)) {
            this.emitError(new Error(`PythScribe compilation failed for ${filePath}:\n${err.message}`));
            return "";
        }
        // Fall back: the same private compile without the source map
        try {
            const rawCode = rewriteModule(compileModule(cmd, filePath, fallbackArgs), filePath);
            return refreshEnabled
                ? wrapWithRefreshShim(rawCode, filePath)
                : rawCode;
        } catch (err2) {
            const why = isRefusedOutput(err2) ? err2 : err;
            this.emitError(
                new Error(`PythScribe compilation failed for ${filePath}:\n${why.stderr || why.message}`)
            );
            return "";
        }
    } finally {
        // SECURITY (#2, CWE-59): the declaration sibling goes through the
        // no-follow, ownership-aware writer. A refusal must not fail the build
        // — types are a nicety; the diagnostic names the file in the way.
        if (pendingDts !== null) {
            try {
                writeGeneratedSibling(declPath, pendingDts, { markerAware: true });
            } catch (e) {
                console.warn(`[next-plugin-pyths] skipped .d.ts emission: ${e.message}`);
            }
        }
    }
}

/**
 * The module's leading directive prologue (`"use client";`, `"use server";`, ...: string-literal
 * expression statements, ECMA-262 14.1.1, which comments and blank lines may precede and separate)
 * and the code after it. A directive only counts there, so anything inserted before it (the
 * Refresh prelude) turns a client component into a server one.
 */
export function splitDirectivePrologue(code) {
    const token = /[ \t\r\n]+|\/\/[^\n]*|\/\*[\s\S]*?\*\/|(?:"[^"\\\n]*"|'[^'\\\n]*')[ \t]*(?:;[ \t]*(?:\r?\n)?|\r?\n)/y;
    let end = 0;
    let m;
    while ((m = token.exec(code)) !== null && m[0] !== "") {
        if (m[0][0] === '"' || m[0][0] === "'") end = token.lastIndex;
    }
    return [code.slice(0, end), code.slice(end)];
}

/**
 * Wrap the compiled module with Next.js's react-refresh handshake.
 *
 * The PythScribe codegen emitted `const _s_X = $RefreshSig$()` and
 * `$RefreshReg$(X, "X")` calls — they look up the globals installed
 * here. The prelude swaps in runtime-backed implementations; the
 * postlude restores the previous values (so concurrent modules don't
 * collide) and accepts the HMR update.
 *
 * Idempotent — if `code` already starts with the marker comment, this
 * function returns it unchanged. Webpack sometimes invokes loaders
 * twice on the same source in eager-recompile cycles.
 */
export function wrapWithRefreshShim(code, id) {
    if (code.includes("/*pyths-refresh-prelude*/")) {
        return code;
    }
    // App Router evaluates modules in three contexts: the RSC (server)
    // layer, the SSR pass of client components (also Node), and the
    // browser. `self` does not exist in Node, and Fast Refresh is a
    // browser-only mechanism — so the shim must (a) never touch `self`
    // unguarded, (b) install NO-OP $RefreshReg$/$RefreshSig$ on the
    // server (the compiled code calls them unconditionally when built
    // with --react-refresh), and (c) only register with the refresh
    // runtime + accept HMR in the browser. `import.meta.webpackHot` is
    // the ESM-safe HMR handle (`module` is not defined in ESM output).
    const prelude = `/*pyths-refresh-prelude*/
import RefreshRuntime from "next/dist/compiled/react-refresh/runtime";
const __pyths_g = typeof self !== "undefined" ? self : globalThis;
const __pyths_isBrowser = typeof window !== "undefined";
const __pyths_prev_RefreshReg = __pyths_g.$RefreshReg$;
const __pyths_prev_RefreshSig = __pyths_g.$RefreshSig$;
__pyths_g.$RefreshReg$ = __pyths_isBrowser
  ? (type, id) => { RefreshRuntime.register(type, ${JSON.stringify(id)} + " " + id); }
  : () => {};
__pyths_g.$RefreshSig$ = __pyths_isBrowser
  ? RefreshRuntime.createSignatureFunctionForTransform
  : () => (type) => type;
`;
    const postlude = `
__pyths_g.$RefreshReg$ = __pyths_prev_RefreshReg;
__pyths_g.$RefreshSig$ = __pyths_prev_RefreshSig;
const __pyths_hot = typeof import.meta.webpackHot !== "undefined"
  ? import.meta.webpackHot
  : (typeof module !== "undefined" && module.hot ? module.hot : undefined);
if (__pyths_isBrowser && __pyths_hot) {
  __pyths_hot.accept();
  RefreshRuntime.performReactRefresh();
}
`;
    const [directives, body] = splitDirectivePrologue(code);
    return directives + prelude + body + postlude;
}
