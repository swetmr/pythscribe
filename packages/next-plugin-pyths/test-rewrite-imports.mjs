// Tests for rewritePsImports — the importer-aware specifier rewrite that
// makes PythScribe importers resolve PythScribe siblings (and precompiled
// .client.js islands) instead of same-named .tsx/.ts oracles. The rewrite edits
// only the declarations the compiler recorded (`<stem>.js.deps.json`); each row
// carries the record a compiler would write for its one declaration.
import { test } from "node:test";
import assert from "node:assert";
import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rewritePsImports } from "./loader.js";
import { readDepsRecord } from "./pyths-safe.js";
import { createHash } from "node:crypto";

const sha256 = (t) => createHash("sha256").update(t, "utf8").digest("hex");
const record = (code, declarations) => JSON.stringify({ format: "pyths-deps/2", module: { sha256: sha256(code), declarations }, glue: null });

const dir = mkdtempSync(join(tmpdir(), "pyths-rewrite-"));
mkdirSync(join(dir, "components"), { recursive: true });
// siblings on disk
writeFileSync(join(dir, "components", "Counter.psc"), "");
writeFileSync(join(dir, "components", "Counter.ps"), "");
writeFileSync(join(dir, "components", "Island.client.js"), "");
writeFileSync(join(dir, "components", "Island.psc"), "");
writeFileSync(join(dir, "components", "Plain.ps"), "");
// a PythScribe-looking sibling of an EXTENSIONED specifier: the specifier still keeps its extension
writeFileSync(join(dir, "components", "Counter.tsx.ps"), "");
const importer = join(dir, "app", "page.psc");
mkdirSync(join(dir, "app"), { recursive: true });

/** The record of a row's one declaration: its literal is the last double-quoted literal on the line. */
function recordOf(code) {
  const end = code.lastIndexOf('"') + 1;
  const start = code.lastIndexOf('"', end - 2);
  const literal = code.slice(start, end);
  const declarations = [{ kind: "import", spec: JSON.parse(literal), literal, start, end }];
  return readDepsRecord(record(code, declarations), code);
}
const rw = (code) => rewritePsImports(code, importer, recordOf(code));

test("prefers .psc over .ps when both exist", () => {
  assert.match(rw('import { C } from "../components/Counter";'), /Counter\.psc"/);
});
test("prefers precompiled .client.js over .psc", () => {
  assert.match(rw('import { I } from "../components/Island";'), /Island\.client\.js"/);
});
test("falls back to .ps when only .ps exists", () => {
  assert.match(rw('import { P } from "../components/Plain";'), /Plain\.ps"/);
});
test("leaves bare/package imports alone", () => {
  const s = 'import { x } from "pyths-runtime";';
  assert.equal(rw(s), s);
});
test("leaves extensioned imports alone", () => {
  const s = 'import { x } from "../components/Counter.tsx";';
  assert.equal(rw(s), s);
});
test("leaves relative imports with no PythScribe sibling alone", () => {
  const s = 'import { x } from "../components/NoSibling";';
  assert.equal(rw(s), s);
});
test("rewrites export-from too", () => {
  assert.match(rw('export { C } from "../components/Counter";'), /Counter\.psc"/);
});
test("a declaration the compiler did not record is never rewritten (a string, comment or regex)", () => {
  const code = 'const s = "import { C } from \\"../components/Counter\\"";\n' +
    'if (true) /export * from "..\\/components\\/Counter"/.test("");\n';
  const none = readDepsRecord(record(code, []), code);
  assert.equal(rewritePsImports(code, importer, none), code);
});
test("a record is used only on the module it was written for (the same literal at the same offset elsewhere is data)", () => {
  const mine = 'import { C } from "../components/Counter";';
  const foreign = 'const value     = "../components/Counter";';
  assert.equal(foreign.indexOf('"'), mine.indexOf('"'));
  const deps = recordOf(mine);
  assert.throws(() => rewritePsImports(foreign, importer, deps), /written for a different module/);
  assert.throws(() => readDepsRecord(record(mine, deps.declarations), foreign), /written for a different module/);
});
