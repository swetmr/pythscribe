// The AST half of tests/linc/core_state_scan.py: for each named function (or class method) of a runtime file, the
// identifiers it WRITES that it does not declare itself (module or closure state), from a parse with the pinned
// TypeScript parser (crates/pyths_cli/tests/ts-toolchain, `ScriptKind.JS`; never a regex).
//
//     node tests/linc/core_state_scan.mjs <file.js> <name> ...      prints one JSON document {name: {found, writes}}
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(here, "..", "..", "crates", "pyths_cli", "tests", "ts-toolchain", "package.json"));
const ts = require("typescript");

const [file, ...names] = process.argv.slice(2);
const want = new Set(names);
const sf = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
const out = {};
for (const n of names) out[n] = { found: false, writes: [] };

function declaredIn(fn) {
    const names = new Set();
    const bind = (b) => {
        if (!b) return;
        if (ts.isIdentifier(b)) { names.add(b.text); return; }
        if (ts.isObjectBindingPattern(b) || ts.isArrayBindingPattern(b)) for (const e of b.elements) if (!ts.isOmittedExpression(e)) bind(e.name);
    };
    const visit = (n) => {
        if (ts.isParameter(n) || ts.isVariableDeclaration(n)) bind(n.name);
        if ((ts.isFunctionDeclaration(n) || ts.isClassDeclaration(n)) && n.name) names.add(n.name.text);
        if (ts.isCatchClause(n) && n.variableDeclaration) bind(n.variableDeclaration.name);
        ts.forEachChild(n, visit);
    };
    visit(fn);
    return names;
}
function captured(fn) {
    const local = declaredIn(fn), writes = [];
    const target = (t) => {
        if (ts.isIdentifier(t)) { if (!local.has(t.text)) writes.push(t.text); }
        else if (ts.isArrayLiteralExpression(t)) t.elements.forEach(target);
        else if (ts.isObjectLiteralExpression(t)) t.properties.forEach((p) => target(ts.isShorthandPropertyAssignment(p) ? p.name : p.initializer));
    };
    const visit = (n) => {
        if (ts.isBinaryExpression(n) && n.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
            && n.operatorToken.kind <= ts.SyntaxKind.LastAssignment) target(n.left);
        if ((ts.isPrefixUnaryExpression(n) || ts.isPostfixUnaryExpression(n))
            && (n.operator === ts.SyntaxKind.PlusPlusToken || n.operator === ts.SyntaxKind.MinusMinusToken)) target(n.operand);
        ts.forEachChild(n, visit);
    };
    if (fn.body) visit(fn.body);
    return writes;
}
const visit = (n) => {
    let name = null;
    if (ts.isFunctionDeclaration(n) && n.name) name = n.name.text;
    else if (ts.isMethodDeclaration(n) && n.parent && ts.isClassLike(n.parent) && n.parent.name) {
        name = n.parent.name.text + "." + (ts.isComputedPropertyName(n.name) ? "[" + n.name.expression.getText() + "]" : n.name.getText());
    }
    if (name !== null && want.has(name)) { out[name].found = true; out[name].writes.push(...captured(n)); }
    ts.forEachChild(n, visit);
};
visit(sf);
process.stdout.write(JSON.stringify(out));
