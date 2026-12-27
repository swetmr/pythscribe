// The AST half of tests/linc/marker_inventory.py: every access to a runtime MARKER (a `__py<name>__` property the
// runtime stores on its own objects) in the given runtime files, from a parse (the pinned TypeScript parser of
// crates/pyths_cli/tests/ts-toolchain, `ScriptKind.JS`; never a regex).
//
//     node tests/linc/marker_inventory.mjs <file.js> ...      prints one JSON document
//
// Per file: `strings`: every STRING-keyed access of a marker name (a Python program can set an attribute of that
// name: `setattr(o, "__pysubkind__", ...)` is an own JS property `o.__pysubkind__`) with its form (`.name`,
// `["name"]`, an object-literal / class member, `defineProperty(o, "name")`, `"name" in o`, `hasOwnProperty(o, "name")`,
// a string literal elsewhere) and whether it reads or writes; `symbols`: every access keyed by one of the SYMBOL
// markers given in MARKER_SYMBOLS (`o[__PY_SUBKIND]`).
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(here, "..", "..", "crates", "pyths_cli", "tests", "ts-toolchain", "package.json"));
const ts = require("typescript");

const MARKER = /^__py[a-z0-9_]*__$/;
const MARKER_SYMBOLS = new Set(["__PY_SUBKIND"]);

function enclosing(n) {
    for (let p = n.parent; p; p = p.parent) {
        if ((ts.isFunctionDeclaration(p) || ts.isMethodDeclaration(p) || ts.isGetAccessor(p) || ts.isSetAccessor(p)) && p.name) {
            const cls = p.parent && ts.isClassLike(p.parent) && p.parent.name ? p.parent.name.text + "." : "";
            return cls + p.name.getText();
        }
        if (ts.isVariableDeclaration(p) && p.initializer && (ts.isFunctionExpression(p.initializer) || ts.isArrowFunction(p.initializer))) {
            return p.name.getText();
        }
    }
    return "<module>";
}
function isWrite(n) {
    const p = n.parent;
    if (ts.isBinaryExpression(p) && p.left === n && p.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
        && p.operatorToken.kind <= ts.SyntaxKind.LastAssignment) return true;
    if (ts.isDeleteExpression(p)) return true;
    if ((ts.isPrefixUnaryExpression(p) || ts.isPostfixUnaryExpression(p))
        && (p.operator === ts.SyntaxKind.PlusPlusToken || p.operator === ts.SyntaxKind.MinusMinusToken)) return true;
    return false;
}

const out = {};
for (const file of process.argv.slice(2)) {
    const sf = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
    const rec = { strings: [], symbols: [] };
    const line = (n) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1;
    const flat = (n) => n.getText(sf).replace(/\s+/g, " ").slice(0, 160);
    const add = (n, name, form, write) => rec.strings.push({ name, form, write, line: line(n), fn: enclosing(n), text: flat(n.parent ?? n) });
    const visit = (n) => {
        // a symbol marker installed by `Object.defineProperty(o, SYMBOL, ...)` (a write)
        if (ts.isCallExpression(n) && /defineProperty$/.test(n.expression.getText(sf)) && n.arguments.length >= 2
            && ts.isIdentifier(n.arguments[1]) && MARKER_SYMBOLS.has(n.arguments[1].text)) {
            rec.symbols.push({ symbol: n.arguments[1].text, write: true, line: line(n), fn: enclosing(n), text: flat(n) });
        }
        if (ts.isPropertyAccessExpression(n) && MARKER.test(n.name.text)) add(n, n.name.text, ".name", isWrite(n));
        else if (ts.isElementAccessExpression(n)) {
            const a = n.argumentExpression;
            if ((ts.isStringLiteral(a) || ts.isNoSubstitutionTemplateLiteral(a)) && MARKER.test(a.text)) add(n, a.text, "[\"name\"]", isWrite(n));
            if (ts.isIdentifier(a) && MARKER_SYMBOLS.has(a.text)) {
                rec.symbols.push({ symbol: a.text, write: isWrite(n), line: line(n), fn: enclosing(n), text: flat(n.parent ?? n) });
            }
        } else if ((ts.isPropertyAssignment(n) || ts.isMethodDeclaration(n) || ts.isPropertyDeclaration(n)
            || ts.isShorthandPropertyAssignment(n) || ts.isGetAccessor(n) || ts.isSetAccessor(n))
            && n.name && (ts.isIdentifier(n.name) || ts.isStringLiteral(n.name)) && MARKER.test(n.name.text)) {
            add(n, n.name.text, "member", true);
        } else if ((ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) && MARKER.test(n.text)
            && !(ts.isElementAccessExpression(n.parent) && n.parent.argumentExpression === n)
            && !((ts.isPropertyAssignment(n.parent) || ts.isMethodDeclaration(n.parent)) && n.parent.name === n)) {
            // a marker NAME used as a value: defineProperty / hasOwnProperty / `in` / a name list
            const p = n.parent;
            let form = "string";
            if (ts.isCallExpression(p) && /defineProperty$/.test(p.expression.getText(sf))) form = "defineProperty";
            else if (ts.isCallExpression(p) && /(hasOwnProperty|getOwnPropertyDescriptor|hasOwn)(\.call)?$/.test(p.expression.getText(sf))) form = "own-test";
            else if (ts.isBinaryExpression(p) && p.operatorToken.kind === ts.SyntaxKind.InKeyword) form = "in";
            else if (ts.isArrayLiteralExpression(p)) form = "name-list";
            add(n, n.text, form, form === "defineProperty");
        }
        ts.forEachChild(n, visit);
    };
    visit(sf);
    out[file] = rec;
}
process.stdout.write(JSON.stringify(out));
