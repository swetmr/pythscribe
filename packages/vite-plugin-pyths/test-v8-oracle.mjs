// The ONE V8 oracle of the #444 tests and gates: V8's own list of a module's static requests
// (ECMA-262 §16.2.1.3 ModuleRequests), read from `vm.SourceTextModule` (needs --experimental-vm-modules).
// A helper module (it registers no tests), shared by test-deps-record.mjs, test-e2e-outputs.mjs and the
// corpus completeness gate, so the accessor is decided in one place.
//
// Two failures are kept apart:
//   - V8 REFUSES the text (the constructor throws a SyntaxError): the verdict about the module is `null`;
//   - the oracle cannot READ V8's answer (no accessor on this Node, or any other error): it throws, so a
//     caller never reports valid JavaScript as unparsable.
import { spawnSync } from "node:child_process";

/**
 * The specifiers of a SourceTextModule's static requests, on every supported Node: `moduleRequests`
 * (Node >= 22.20 / 24.4; each `{ specifier, attributes }`) else `dependencySpecifiers` (Node 18 to 26).
 * Neither: throws (never a verdict about the module).
 */
export function v8ModuleRequests(m) {
    if (Array.isArray(m.moduleRequests)) return m.moduleRequests.map((r) => r.specifier);
    if (Array.isArray(m.dependencySpecifiers)) return [...m.dependencySpecifiers];
    throw new Error("V8 oracle: this Node exposes neither SourceTextModule#moduleRequests nor #dependencySpecifiers");
}

/** V8's requests of `code` (null when V8 refuses to parse it), with the `vm` module of a --experimental-vm-modules Node. */
export function v8RequestsOf(vm, code) {
    let m;
    try {
        m = new vm.SourceTextModule(code);
    } catch (e) {
        if (e instanceof SyntaxError) return null;
        throw e;
    }
    return v8ModuleRequests(m);
}

/** The child program: reads a JSON array of module texts on stdin, writes the array of verdicts. */
export const V8_CHILD_SOURCE = `import vm from "node:vm";
import { readFileSync } from "node:fs";
${v8ModuleRequests.toString()}
${v8RequestsOf.toString()}
const codes = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(codes.map((c) => v8RequestsOf(vm, c))));
`;

/**
 * V8's requests of each of `codes` (null where V8 refuses one), computed in a child Node (`node`, default this
 * one) with --experimental-vm-modules. Throws when the child fails (e.g. no accessor): never a verdict.
 */
export function v8Requests(codes, node = process.execPath) {
    const child = spawnSync(node, ["--experimental-vm-modules", "--no-warnings", "--input-type=module", "-e", V8_CHILD_SOURCE],
        { input: JSON.stringify(codes), encoding: "utf8", maxBuffer: 256 << 20 });
    if (child.error || child.status !== 0) {
        throw new Error(`V8 oracle: the child Node failed (status ${child.status}): ${child.error ? child.error.message : child.stderr}`);
    }
    return JSON.parse(child.stdout);
}
