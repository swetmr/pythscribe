import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import {
    GLUE_QUERY,
    compileModule,
    isRefusedOutput,
    prescanBuildFacts,
    resolvePythsCommand,
    rewriteGlue,
    rewriteGlueImport,
    writeGeneratedSibling,
} from "./pyths-safe.js";

const GLUE_SUFFIX = `?${GLUE_QUERY}`;
const DEV_WASM_PREFIX = "@pyths-wasm/";

/**
 * Vite plugin for PythScribe (.ps and .psc files).
 *
 * Compiles .ps and .psc files to JavaScript using the `pyths` CLI.
 * `.psc` (compressed) files are expanded by the CLI before compilation;
 * `.ps` files pass through unchanged. The compiled output is then
 * processed by Vite as normal JS.
 *
 * Usage in vite.config.js:
 *   import pyths from "vite-plugin-pyths";
 *   export default { plugins: [pyths()] };
 *
 * Options:
 *   - pythsBin: Path to the pyths binary (default: auto-detect)
 *   - react: Enable React mode transforms (default: auto-detect from .ps content)
 *   - reactRefresh: Enable React Refresh (HMR with state preservation).
 *       `"auto"` (default): enabled in dev mode, disabled in build mode.
 *       `true`: always enabled. `false`: always disabled (falls back to
 *       full-reload HMR).
 *   - emitDts: Write a TypeScript declaration sibling for each compiled
 *       module so `.ts`/`.tsx` consumers get precise types instead of
 *       `any`. `Foo.ps` → `Foo.d.ps.ts`, `Foo.psc` → `Foo.d.psc.ts` (the
 *       TS 5.0 arbitrary-extension form; requires `allowArbitraryExtensions`
 *       + `bundler`/`node16`+ moduleResolution in the consumer's tsconfig).
 *       Default `true`. Files are (re)written only when content changes.
 *   - target: `"auto"` (default): the compiler routes numeric kernels to
 *       WebAssembly and the plugin carries each kernel module's `.wasm` and
 *       glue through the bundler (an emitted asset in `vite build`, served as
 *       `application/wasm` by the dev server). `"js"`: JavaScript only (no
 *       `.wasm`; a module with an explicit `@wasm` kernel then fails to compile).
 *
 * @param {object} options
 * @returns {import("vite").Plugin}
 */
export default function pyths(options = {}) {
    let pythsCmd = null;
    const reactRefreshOpt = options.reactRefresh ?? "auto";
    const emitDts = options.emitDts ?? true;
    const target = options.target ?? "auto";
    if (target !== "auto" && target !== "js") {
        throw new Error(`vite-plugin-pyths: option \`target\` must be "auto" or "js", got ${JSON.stringify(target)}`);
    }
    let isDev = false;
    let base = "/";
    let cacheDir = null;
    const devWasm = new Map(); // "<sha16>/<stem>.wasm" -> bytes served by the dev server
    // 609c D5: THE build facts of this build (every `.ps` module of the project), pre-scanned at
    // build start / dev-server start before the first transform and passed to every compile.
    let projectRoot = process.cwd();
    let buildFacts = null;

    return {
        name: "vite-plugin-pyths",
        enforce: "pre",

        configResolved(config) {
            // SECURITY (#1, CWE-426): resolve the compiler to an ABSOLUTE command
            // here. Never hand a bare name to execFileSync — the platform search
            // can include the current directory, letting a hostile repo's
            // `./pyths.exe` be selected. See pyths-safe.js.
            if (!pythsCmd) {
                pythsCmd = resolvePythsCommand({ pythsBin: options.pythsBin });
            }
            isDev = config.command === "serve";
            projectRoot = config.root || process.cwd();
            base = config.base || "/";
            cacheDir = config.cacheDir || join(projectRoot, "node_modules", ".vite");
            buildFacts = prescanBuildFacts(pythsCmd, projectRoot);
            if (buildFacts && buildFacts !== "none" && config.logger) {
                config.logger.info(`[vite-plugin-pyths] build facts (609c): subclass-possible = ${buildFacts}`);
            }
        },

        /**
         * Importer-aware resolution for dual-track projects.
         *
         * When a `.ps`/`.psc` module imports a RELATIVE module that has a
         * `.ps`/`.psc` sibling on disk, resolve to that sibling — even when a
         * same-named `.tsx`/`.ts` also exists. Without this, Vite's global
         * `resolve.extensions` order (`.tsx` before `.ps`) makes a PythScribe
         * module silently import its React-reference sibling, mixing the two
         * tracks and crashing on prop-name mismatches (snake_case vs camelCase).
         *
         * Only relative specifiers from a `.ps`/`.psc` importer are touched;
         * everything else (npm packages, `.tsx` importers, specifiers with no
         * `.ps` sibling such as shared `.ts` data modules) defers to Vite.
         */
        configureServer(server) {
            // #444: the dev server serves each kernel module's bytes as `application/wasm`
            // (`WebAssembly.compileStreaming` requires that type).
            server.middlewares.use((req, res, next) => {
                const url = (req.url || "").split("?")[0];
                const at = url.indexOf("/" + DEV_WASM_PREFIX);
                const bytes = at >= 0 ? devWasm.get(url.slice(at + 1 + DEV_WASM_PREFIX.length)) : undefined;
                if (!bytes) return next();
                res.setHeader("Content-Type", "application/wasm");
                res.setHeader("Cache-Control", "no-cache");
                res.end(bytes);
            });
        },

        resolveId(source, importer) {
            if (!importer) return null;
            // #444: a kernel module's glue is a module of the `.ps` resource itself.
            if (source.endsWith(GLUE_SUFFIX) && source.startsWith("./")) {
                return resolve(dirname(importer.split("?")[0]), source.slice(0, -GLUE_SUFFIX.length)) + GLUE_SUFFIX;
            }
            const fromPs = importer.endsWith(".ps") || importer.endsWith(".psc");
            if (!fromPs) return null;
            if (!source.startsWith(".")) return null;

            const baseDir = dirname(importer.split("?")[0]);
            const target = resolve(baseDir, source.split("?")[0]);
            for (const ext of [".ps", ".psc"]) {
                if (existsSync(target + ext)) return target + ext;
            }
            for (const ext of ["index.ps", "index.psc"]) {
                const idx = resolve(target, ext);
                if (existsSync(idx)) return idx;
            }
            return null;
        },

        /**
         * #444: the glue of a kernel module (`<file>.ps?pyths-glue`), its module URL
         * replaced by the bundler's reference to the exact bytes the compiler wrote:
         * an emitted asset (`vite build`), the dev server's `application/wasm` route,
         * or (dev SSR) a file in Vite's cache directory, never beside the source.
         */
        load(id, opts) {
            if (!id.endsWith(GLUE_SUFFIX)) return null;
            const file = id.slice(0, -GLUE_SUFFIX.length);
            const refreshEnabled = reactRefreshOpt === true || (reactRefreshOpt === "auto" && isDev);
            const { sidecars } = compilePsFile(
                pythsCmd || (pythsCmd = resolvePythsCommand({ pythsBin: options.pythsBin })),
                file,
                { reactRefresh: refreshEnabled, emitDts, buildFacts, target },
            );
            if (!sidecars) this.error(`PythScribe: ${file} has no WASM glue (it routes no kernel to WebAssembly)`);
            const { stem, glue, glueDeps, wasm, sha256 } = sidecars;
            let expr;
            if (!isDev) {
                const ref = this.emitFile({ type: "asset", name: `${stem}.wasm`, source: wasm });
                expr = `new URL(import.meta.ROLLUP_FILE_URL_${ref})`;
            } else if (opts && opts.ssr) {
                const out = join(cacheDir, "pyths-wasm", sha256.slice(0, 16), `${stem}.wasm`);
                if (!existsSync(out)) {
                    mkdirSync(dirname(out), { recursive: true });
                    writeFileSync(out, wasm);
                }
                expr = `new URL(${JSON.stringify(pathToFileURL(out).href)})`;
            } else {
                const key = `${sha256.slice(0, 16)}/${stem}.wasm`;
                devWasm.set(key, wasm);
                expr = `new URL(${JSON.stringify(base + DEV_WASM_PREFIX + key)}, import.meta.url)`;
            }
            return { code: rewriteGlue(glue, glueDeps, stem, expr), map: null };
        },

        /**
         * Transform .ps files to JavaScript.
         * Vite calls this for every module that matches our filter.
         */
        transform(code, id) {
            if (!id.endsWith(".ps") && !id.endsWith(".psc")) return null;

            const refreshEnabled = reactRefreshOpt === true
                || (reactRefreshOpt === "auto" && isDev);

            try {
                const { code: compiledCode, map, deps, sidecars } = compilePsFile(
                    pythsCmd || (pythsCmd = resolvePythsCommand({ pythsBin: options.pythsBin })),
                    id,
                    { reactRefresh: refreshEnabled, emitDts, buildFacts, target },
                );
                // #444: the kernels' glue is the `?pyths-glue` module of this same file.
                const jsCode = sidecars
                    ? rewriteGlueImport(compiledCode, deps, sidecars.stem, `./${basename(id)}${GLUE_SUFFIX}`)
                    : compiledCode;
                const finalCode = refreshEnabled
                    ? wrapWithRefreshShim(jsCode, id)
                    : jsCode;
                return { code: finalCode, map };
            } catch (err) {
                this.error(
                    `PythScribe compilation failed for ${id}:\n${err.message}`
                );
            }
        },

        /**
         * Handle HMR for .ps and .psc files. When React Refresh is on,
         * Vite's built-in @vitejs/plugin-react sees the compiled module
         * as plain JS with $RefreshReg$ calls and performs Fast Refresh.
         * When Refresh is off, fall back to full-reload.
         */
        handleHotUpdate({ file, server }) {
            if (file.endsWith(".ps") || file.endsWith(".psc")) {
                // 609c D5: an edit that flips a build fact re-emits EVERY module whose emission
                // read the old value (all `.ps` modules: the facts are one value per build).
                const next = prescanBuildFacts(pythsCmd, projectRoot);
                if (next !== buildFacts) {
                    buildFacts = next;
                    for (const mod of server.moduleGraph.idToModuleMap.values()) {
                        if (mod.id && (mod.id.endsWith(".ps") || mod.id.endsWith(".psc"))) {
                            server.moduleGraph.invalidateModule(mod);
                        }
                    }
                    server.ws.send({ type: "full-reload" });
                    return [];
                }
                const refreshActive = reactRefreshOpt === true
                    || (reactRefreshOpt === "auto" && isDev);
                if (!refreshActive) {
                    server.ws.send({ type: "full-reload" });
                    return [];
                }
                // With Refresh: let the default Vite/React HMR handle it.
            }
        },
    };
}

/**
 * Prepend the React Refresh runtime shim and append the HMR-accept
 * handshake. Together these match the prelude/postlude that
 * @vitejs/plugin-react emits for .jsx/.tsx files — the PythScribe-emitted
 * `$RefreshSig$()` / `$RefreshReg$(...)` calls in `code` then bind to
 * the runtime hooks installed by this wrapper.
 *
 * This follows the exact @vitejs/plugin-react recipe (`addRefreshWrapper`
 * in @vitejs/plugin-react/dist/index.js). The `/@react-refresh` virtual
 * module exported by @vitejs/plugin-react exposes:
 *   getRefreshReg(id)                          — module-scoped reg factory
 *   createSignatureFunctionForTransform        — hook-sig factory
 *   registerExportsForReactRefresh(id, exports) — register all exports
 *   validateRefreshBoundaryAndEnqueueUpdate(id, prev, next) — boundary check
 *   __hmr_import(url)                          — async self-import helper
 *
 * Idempotent: re-entrant transforms (Vite sometimes calls `transform`
 * multiple times on the same module) won't double-wrap because the
 * wrapper's marker comment is detected.
 */
function wrapWithRefreshShim(code, id) {
    // Idempotency guard
    if (code.includes("/* [pyths-refresh-shim] */")) return code;

    const refreshContentRE = /\$RefreshReg\$\(/;
    const hasRefresh = refreshContentRE.test(code);

    // Shared preamble: import RefreshRuntime + web-worker guard
    let newCode = `import * as RefreshRuntime from "/@react-refresh";
const inWebWorker = typeof WorkerGlobalScope !== 'undefined' && self instanceof WorkerGlobalScope;
/* [pyths-refresh-shim] */
`;

    if (hasRefresh) {
        // Per-module header: save current window reg/sig, install module-scoped ones
        newCode += `let prevRefreshReg;
let prevRefreshSig;

if (import.meta.hot && !inWebWorker) {
  if (!window.$RefreshReg$) {
    throw new Error(
      "vite-plugin-pyths can't detect preamble. Something is wrong. " +
      "See https://github.com/vitejs/vite-plugin-react/pull/11#discussion_r430879201"
    );
  }

  prevRefreshReg = window.$RefreshReg$;
  prevRefreshSig = window.$RefreshSig$;
  window.$RefreshReg$ = RefreshRuntime.getRefreshReg(${JSON.stringify(id)});
  window.$RefreshSig$ = RefreshRuntime.createSignatureFunctionForTransform;
}

`;
    }

    // Body: compiled PythScribe output (contains $RefreshReg$ / $RefreshSig$ calls)
    newCode += code;

    if (hasRefresh) {
        // Restore window reg/sig after the module body
        newCode += `

if (import.meta.hot && !inWebWorker) {
  window.$RefreshReg$ = prevRefreshReg;
  window.$RefreshSig$ = prevRefreshSig;
}
`;
    }

    // HMR boundary footer: register exports + hot-accept with boundary validation
    newCode += `

if (import.meta.hot && !inWebWorker) {
  RefreshRuntime.__hmr_import(import.meta.url).then((currentExports) => {
    RefreshRuntime.registerExportsForReactRefresh(${JSON.stringify(id)}, currentExports);
    import.meta.hot.accept((nextExports) => {
      if (!nextExports) return;
      const invalidateMessage = RefreshRuntime.validateRefreshBoundaryAndEnqueueUpdate(${JSON.stringify(id)}, currentExports, nextExports);
      if (invalidateMessage) import.meta.hot.invalidate(invalidateMessage);
    });
  });
}
`;

    return newCode;
}

/**
 * Compile a .ps file by invoking the pyths CLI (`compileModule`, shared with
 * next-plugin-pyths): `{ code, map, deps, sidecars }`, `deps` the compiler's
 * checked dependency record, `sidecars` the kernel module's glue and `.wasm`
 * (#444) or `null`. Falls back to the same private compile without the source
 * map if the first compile fails; output the plugin refuses (a record or
 * sidecars that do not match) is never masked by that fallback.
 *
 * When `emitDts` is set, also passes --dts and persists the emitted
 * declaration as the TS arbitrary-extension sibling (`Foo.d.ps.ts`),
 * so `.ts` consumers of `import './Foo.ps'` get precise types.
 *
 * SECURITY (#6, CWE-73): all transient output (`<stem>.js`, `.js.map`,
 * `<stem>.d.ts`, `<stem>.glue.js`, `<stem>.wasm`) is directed into a PRIVATE
 * per-invocation directory via `-o`, and that whole directory is removed
 * afterwards. Previously the CLI wrote those files beside the SOURCE and a
 * `finally` block unlinked them "if they exist" — which deleted a developer's
 * hand-written `Counter.js` (a file the CLI itself refuses to overwrite) on
 * every build. Nothing is created or deleted next to the user's source any more.
 *
 * SECURITY (#2, CWE-59): the one file that must land beside the source — the
 * `.d.ps.ts` declaration sibling — goes through `writeGeneratedSibling`,
 * which refuses to follow a symlink and refuses to clobber a file that lacks
 * the generated marker.
 */
function compilePsFile(cmd, filePath, { reactRefresh = false, emitDts = false, buildFacts = null, target = "auto" } = {}) {
    // We relocate the declaration to the arbitrary-extension form TS resolves
    // for `import './Foo.ps'` — `Foo.d.ps.ts` (or `.d.psc.ts`).
    const declPath = filePath.endsWith(".psc")
        ? filePath.replace(/\.psc$/, ".d.psc.ts")
        : filePath.replace(/\.ps$/, ".d.ps.ts");
    // #444: no `--target` is automatic routing (js+wasm): kernel modules emit
    // `.wasm` + `.glue.js` sidecars, which the plugin carries through the
    // bundler. `target: "js"` pins JavaScript only.
    const fallbackArgs = [];
    if (target === "js") fallbackArgs.push("--target", "js");
    if (reactRefresh) fallbackArgs.push("--react-refresh");
    // 609c D5: the build's facts (null: a compiler without the pre-scan — never passed).
    if (buildFacts) fallbackArgs.push("--build-facts", buildFacts);
    const compileArgs = ["--sourcemap", ...fallbackArgs];
    // `.d.ts` is default-ON in the compiler as of 0.2.2, so honoring
    // `emitDts: false` now requires an explicit `--no-dts` (a bare omission
    // would still emit the declaration). `--dts` when true is redundant but
    // kept for clarity / older compiler pins.
    compileArgs.push(emitDts ? "--dts" : "--no-dts");

    let compiled;
    try {
        compiled = compileModule(cmd, filePath, compileArgs);
    } catch (err) {
        if (isRefusedOutput(err)) throw err;
        // Fall back: the same private compile without the source map (no dts on this path).
        const plain = compileModule(cmd, filePath, [...fallbackArgs, "--no-dts"]);
        return { code: plain.code, map: null, deps: plain.deps, sidecars: plain.sidecars };
    }

    // Persist the declaration sibling through the no-follow, ownership-aware
    // writer (#2). A refusal must not fail the build: types are a nicety, and
    // the diagnostic tells the user which file is in the way.
    if (emitDts && compiled.dts !== null) {
        try {
            writeGeneratedSibling(declPath, compiled.dts, { markerAware: true });
        } catch (err) {
            console.warn(`[vite-plugin-pyths] skipped .d.ts emission: ${err.message}`);
        }
    }

    return { code: compiled.code, map: compiled.map, deps: compiled.deps, sidecars: compiled.sidecars };
}

// Compiler resolution now lives in `pyths-safe.js::resolvePythsCommand`, which
// always yields an ABSOLUTE command (#1, CWE-426) and is shared byte-for-byte
// with next-plugin-pyths.
export { compilePsFile as __compilePsFileForTests };
