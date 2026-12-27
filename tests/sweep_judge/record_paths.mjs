// R4-3 (PLAN_DIFFKIT.md): THE whole-program check that a recorded V8 value leaves the process ONLY through the
// recorder's own writer (`v8_observe.mjs` `writeValue` / `writeRecord` / `emit` / `emitLine`).
// Usage: node --expose-internals record_paths.mjs <cases.json> -> {name: [violations]} on stdout ({name: []} = sound).
// <cases.json> is {name: {src, kind}}; kind:
//   "json-free"  the recorder and the W1 runner (each part parsed on its own): NO reference to `JSON` at all (an
//                identifier of that spelling anywhere, bound or not, a property key, or a string "JSON").
//   "emits"      a runner that prints recorder records: no `JSON.stringify`, no `console.log` / `process.stdout.write`
//                (its records leave through `emit`), and it calls `emit` at least once.
// The parser is Node's own bundled acorn (`internal/deps/acorn`: no install).
import { readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);

// THE "is this module the program Node was started with" test of the sweep judge's command-line scripts
// (this one, `js_float_paths.mjs`, `observer_hooks.mjs`).
//
// `process.argv[1]` is the entry path in the HOST's spelling (`C:\x\y.mjs` on Windows, `/x/y.mjs` on POSIX) and the
// module's own URL is a `file:` URL. They name the same program when they are the same FILE: both are stat'ed the same
// way (device and file id; symlinks followed on both sides, so `--preserve-symlinks-main`, which keeps a symlink in
// the module URL, still matches). Without a file id (a path that does not exist, a modelled platform) the two resolved
// paths must be spelled the same; letter case is never folded (a Windows directory can be case-sensitive). A guard
// that does not fire prints nothing and exits 0, so a wrong one is a silent no-op, not an error.
//
// `platform` is a parameter so either host's rule runs on the other (the controls model Windows on Linux).
export function fileId(p, stat = statSync) {
  try {
    const st = stat(p, { bigint: true });
    return st.ino === 0n ? null : `${st.dev}:${st.ino}`;
  } catch {
    return null;
  }
}

export function isMain(metaUrl, argv1 = process.argv[1], platform = process.platform) {
  if (!argv1) return false;
  const P = platform === "win32" ? path.win32 : path.posix;
  const entry = P.resolve(argv1);
  const self = fileURLToPath(metaUrl, { windows: platform === "win32" });
  if (P.normalize(entry) === P.normalize(self)) return true;
  if (platform !== process.platform) return false;
  const a = fileId(entry);
  return a !== null && a === fileId(self);
}

const acorn = require("internal/deps/acorn/acorn/dist/acorn");

function walk(n, f) {
  if (!n || typeof n.type !== "string") return;
  f(n);
  for (const k of Object.keys(n)) {
    if (k === "loc") continue;
    const c = n[k];
    if (Array.isArray(c)) c.forEach((x) => walk(x, f)); else if (c && typeof c.type === "string") walk(c, f);
  }
}

const memberText = (n) => n.type === "MemberExpression" && !n.computed && n.object.type === "Identifier"
  ? `${n.object.name}.${n.property.name}` : n.type === "MemberExpression" && !n.computed && n.object.type === "MemberExpression"
    ? `${memberText(n.object)}.${n.property.name}` : null;

export function check(src, kind) {
  let ast;
  try {
    ast = acorn.parse(src, { ecmaVersion: "latest", sourceType: "module", locations: true, allowAwaitOutsideFunction: true });
  } catch (e) {
    return [`unparsable: ${e.message}`];
  }
  const out = [];
  const at = (n, what) => out.push(`${what} (line ${n.loc.start.line}): ${src.slice(n.start, n.end).slice(0, 90)}`);
  let emits = 0;
  walk(ast, (n) => {
    if (kind === "json-free") {
      if (n.type === "Identifier" && n.name === "JSON") at(n, "a reference to JSON");
      if (n.type === "Literal" && n.value === "JSON") at(n, "the string \"JSON\"");
      if (n.type === "TemplateElement" && /\bJSON\b/.test(n.value.cooked || "")) at(n, "JSON in a template");
    }
    if (kind === "emits" && n.type === "CallExpression") {
      const t = n.callee.type === "Identifier" ? n.callee.name : memberText(n.callee);
      if (t === "JSON.stringify") at(n, "JSON.stringify (a record leaves through emit only)");
      if (t === "console.log" || t === "process.stdout.write") at(n, `${t} (a record leaves through emit only)`);
      if (t === "emit") emits++;
    }
  });
  if (kind === "emits" && emits === 0) out.push("no emit(...) call: the runner's records leave some other way");
  return out;
}

if (isMain(import.meta.url)) {
  const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
  const res = {};
  for (const [name, { src, kind }] of Object.entries(cases)) res[name] = check(src, kind);
  process.stdout.write(JSON.stringify(res));
}
