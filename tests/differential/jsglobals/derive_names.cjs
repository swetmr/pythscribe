// The name axis of the JS-global binding rows (gen_rows.py), derived from a `pyths bundle` output:
//   globals:  every identifier of the bundled runtime text in a reference position (an identifier token not
//             after `.` / `?.`) that the runtime does not declare at its top level and that resolves to a
//             property of `globalThis` (own or inherited) -- a superset of its free global references;
//   toplevel: every name the runtime text declares at its top level (function / class / var / let / const,
//             every declarator and destructured name).
// Run: node --expose-internals derive_names.cjs <bundle.mjs>   (node's own bundled acorn parser)
"use strict";
const acorn = require("internal/deps/acorn/acorn/dist/acorn");
const fs = require("fs");

const src = fs.readFileSync(process.argv[2], "utf8");
const START = "// --- PythScribe Runtime (inlined) ---";
const END = "// --- End Runtime ---";
const s = src.indexOf(START), e = src.indexOf(END);
if (s < 0 || e < s) throw new Error("no inlined runtime section in " + process.argv[2]);
const rt = src.slice(s, e);
const opts = { ecmaVersion: "latest", sourceType: "module" };

const refs = new Set();
let prev = null;
for (const t of acorn.tokenizer(rt, opts)) {
    if (t.type.label === "name" && !(prev && (prev.type.label === "." || prev.type.label === "?."))) refs.add(t.value);
    prev = t;
}

function patternNames(p, out) {
    if (!p) return;
    switch (p.type) {
        case "Identifier": out.push(p.name); break;
        case "ObjectPattern": for (const q of p.properties) patternNames(q.type === "RestElement" ? q.argument : q.value, out); break;
        case "ArrayPattern": for (const q of p.elements) patternNames(q, out); break;
        case "RestElement": patternNames(p.argument, out); break;
        case "AssignmentPattern": patternNames(p.left, out); break;
    }
}
const top = [];
for (const st of acorn.parse(rt, opts).body) {
    const d = st.type === "ExportNamedDeclaration" ? st.declaration : st;
    if (!d) continue;
    if ((d.type === "FunctionDeclaration" || d.type === "ClassDeclaration") && d.id) top.push(d.id.name);
    if (d.type === "VariableDeclaration") for (const x of d.declarations) patternNames(x.id, top);
    if (st.type === "ImportDeclaration") for (const x of st.specifiers) top.push(x.local.name);
}
const topSet = new Set(top);
const globals = [...refs].filter(n => !topSet.has(n) && n in globalThis).sort();
console.log(JSON.stringify({ runtime_bytes: rt.length, globals, toplevel: [...topSet].sort() }));
