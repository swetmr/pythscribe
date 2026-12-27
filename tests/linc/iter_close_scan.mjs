// The AST half of tests/linc/iter_close_scan.py: the facts the iterator-close scan judges, from a parse of every
// runtime file (the pinned TypeScript parser of crates/pyths_cli/tests/ts-toolchain, `ScriptKind.JS`; never a regex).
//
//     node tests/linc/iter_close_scan.mjs <file.js> ...      prints one JSON document
//
// For each file: every `return` / `throw` METHOD or property of a class or an object literal (the iterator-protocol
// closers a JS for…of / yield* calls), with what its body writes and calls; every class that is its own iterator;
// every `new C(...)` site; every for…of loop (the implicit IteratorClose sites) with its iterable; every explicit
// `.return(` call; and the bodies of the loop authorities (`pyForIter`, `__pyIsLibIter`, `__pyNoClose`,
// `__pyEagerIter`).
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(here, "..", "..", "crates", "pyths_cli", "tests", "ts-toolchain", "package.json"));
const ts = require("typescript");

const CLOSERS = new Set(["return", "throw"]);
const AUTHORITIES = new Set(["pyForIter", "__pyIsLibIter", "__pyNoClose", "__pyEagerIter"]);

/** The source text of a member name (an identifier, a literal, or a computed name's text in brackets): a LABEL. */
function nameOf(n) {
    if (!n) return null;
    if (ts.isIdentifier(n) || ts.isStringLiteral(n) || ts.isPrivateIdentifier(n) || ts.isNumericLiteral(n)
        || ts.isNoSubstitutionTemplateLiteral(n)) return n.text;
    if (ts.isComputedPropertyName(n)) return "[" + n.expression.getText() + "]";
    return null;
}
const unwrap = (e) => {
    while (ts.isParenthesizedExpression(e) || ts.isAsExpression?.(e) || ts.isSatisfiesExpression?.(e)) e = e.expression;
    return e;
};
/** The KEY a member name defines, resolved as far as the scan can see it: { key, resolved }. A literal name (also
 *  inside a computed name: `["return"]`, `[`return`]`, `[0]`) is its text; `[Symbol.x]` is the well-known symbol; an
 *  identifier is resolved by the checker's binder to its declaration, a `const` whose initialiser is a string literal
 *  (its text) or a `Symbol(...)` / `Symbol.for(...)` call (a symbol, never "return"). Anything else is UNRESOLVED:
 *  the member could define a closer the scan cannot name, and the scan fails closed on it (R7). */
function closerKey(n, checker) {
    if (!n) return { key: null, resolved: true };
    if (!ts.isComputedPropertyName(n)) return { key: nameOf(n), resolved: true };
    const e = unwrap(n.expression);
    if (ts.isStringLiteral(e) || ts.isNoSubstitutionTemplateLiteral(e) || ts.isNumericLiteral(e)) return { key: e.text, resolved: true };
    if (ts.isPropertyAccessExpression(e) && ts.isIdentifier(e.expression) && e.expression.text === "Symbol") {
        return { key: "[Symbol." + e.name.text + "]", resolved: true };
    }
    // a concatenation headed by a string literal that no closer name starts with (`"w" + k`, int0210g's brand-check
    // warm-up): whatever the tail, the key is never a closer. A head that a closer name starts with (`"re" + x`) stays
    // unresolved (control computed_prefix_could_be_closer).
    if (ts.isBinaryExpression(e) && e.operatorToken.kind === ts.SyntaxKind.PlusToken) {
        const head = unwrap(e.left);
        if ((ts.isStringLiteral(head) || ts.isNoSubstitutionTemplateLiteral(head)) && head.text !== ""
            && ![...CLOSERS].some((c) => c.startsWith(head.text))) return { key: "[" + head.text + " + ...]", resolved: true };
    }
    if (ts.isIdentifier(e)) {
        const decls = checker.getSymbolAtLocation(e)?.declarations ?? [];
        if (decls.length === 1 && ts.isVariableDeclaration(decls[0]) && decls[0].initializer
            && (decls[0].parent.flags & ts.NodeFlags.Const) !== 0) {
            const init = unwrap(decls[0].initializer);
            if (ts.isStringLiteral(init) || ts.isNoSubstitutionTemplateLiteral(init)) return { key: init.text, resolved: true };
            if (ts.isCallExpression(init) && ["Symbol", "Symbol.for"].includes(init.expression.getText())) {
                return { key: "[symbol " + e.text + "]", resolved: true };
            }
        }
    }
    return { key: nameOf(n), resolved: false };
}
/** A member value that can never be a callable closer (a literal): an unresolved name on it is harmless. */
const isLiteralValue = (v) => v !== undefined && (ts.isStringLiteral(v) || ts.isNumericLiteral(v) || ts.isNoSubstitutionTemplateLiteral(v)
    || v.kind === ts.SyntaxKind.TrueKeyword || v.kind === ts.SyntaxKind.FalseKeyword || v.kind === ts.SyntaxKind.NullKeyword
    || (ts.isIdentifier(v) && v.text === "undefined"));
const isFn = (v) => v !== undefined && v !== null && (ts.isFunctionExpression(v) || ts.isArrowFunction(v));
function enclosingFunction(n) {
    for (let p = n.parent; p; p = p.parent) {
        if (ts.isFunctionDeclaration(p) && p.name) return p.name.text;
        if ((ts.isMethodDeclaration(p) || ts.isGetAccessor(p) || ts.isSetAccessor(p)) && p.parent && (ts.isClassLike(p.parent))) {
            return (p.parent.name ? p.parent.name.text : "<class>") + "." + (nameOf(p.name) ?? "?");
        }
        if (ts.isVariableDeclaration(p) && p.initializer && (ts.isFunctionExpression(p.initializer) || ts.isArrowFunction(p.initializer)
            || ts.isCallExpression(p.initializer))) return nameOf(p.name) ?? "<var>";
    }
    return "<module>";
}
function ownerOf(member) {
    const c = member.parent;
    if (ts.isClassLike(c)) return { kind: "class", name: c.name ? c.name.text : "<anonymous class>", node: c };
    if (ts.isObjectLiteralExpression(c)) return { kind: "object", name: "object literal in " + enclosingFunction(c), node: c };
    return { kind: "other", name: "?", node: c };
}
/** The assignment TARGETS of a left-hand side, recursively: an identifier, a member, and every target nested in an
 *  array / object destructuring pattern (elements, spread / rest, property values, shorthand names). A default
 *  (`[x = 1] = ...`) is itself an assignment expression inside the pattern: the visitor records its target. */
function targetsOf(t, out) {
    while (ts.isParenthesizedExpression(t)) t = t.expression;
    if (ts.isIdentifier(t)) out.push({ id: t });
    else if (ts.isPropertyAccessExpression(t) || ts.isElementAccessExpression(t)) out.push({ member: t });
    else if (ts.isArrayLiteralExpression(t)) {
        for (const e of t.elements) {
            if (ts.isOmittedExpression(e)) continue;
            targetsOf(ts.isSpreadElement(e) ? e.expression : e, out);
        }
    } else if (ts.isObjectLiteralExpression(t)) {
        for (const p of t.properties) {
            if (ts.isPropertyAssignment(p)) targetsOf(p.initializer, out);
            else if (ts.isShorthandPropertyAssignment(p)) out.push({ id: p.name, shorthand: p });
            else if (ts.isSpreadAssignment(p)) targetsOf(p.expression, out);
        }
    }
    return out;
}
/** Is the written identifier a binding of the function `fn` itself? Resolved by the TypeScript checker's binder (the
 *  lexical binding the name refers to AT THAT SITE: block scopes, hoisting, catch and parameter bindings), never by
 *  the name: local exactly when every declaration of its symbol lies inside `fn`. An unresolved name (an implicit
 *  global) is captured. */
function isLocalWrite(checker, fn, target) {
    const sym = target.shorthand ? checker.getShorthandAssignmentValueSymbol(target.shorthand) : checker.getSymbolAtLocation(target.id);
    const decls = sym?.declarations ?? [];
    if (decls.length === 0) return false;
    return decls.every((d) => d.getStart() >= fn.getStart() && d.getEnd() <= fn.getEnd());
}
/** What a closer writes (members and CAPTURED identifiers, through any assignment target pattern, ++ / --, delete,
 *  and for-of / for-in heads) and calls, over EVERY executable part of it: the body, the parameter list (defaults,
 *  nested binding-pattern initialisers, computed keys in patterns) and its own computed name; for a `return: <expr>`
 *  property the whole initialiser expression. A binding pattern's default is a VariableDeclaration / Parameter /
 *  BindingElement initializer, not an assignment expression, so the effect is found inside the initializer itself. */
function effects(fn, checker, whole) {
    const parts = [];
    if (fn) {
        if (fn.name && ts.isComputedPropertyName(fn.name)) parts.push(fn.name.expression);
        for (const p of fn.parameters ?? []) parts.push(p);
        if (fn.body) parts.push(fn.body);
    }
    if (whole) parts.push(whole);
    const writes = [], calls = [];
    const record = (lhs) => {
        for (const tg of targetsOf(lhs, [])) {
            if (tg.member) writes.push(tg.member.getText());
            else if (!isLocalWrite(checker, fn ?? whole, tg)) writes.push("captured " + tg.id.text);
        }
    };
    const visit = (n) => {
        if (ts.isBinaryExpression(n) && n.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
            && n.operatorToken.kind <= ts.SyntaxKind.LastAssignment) record(n.left);
        if ((ts.isPrefixUnaryExpression(n) || ts.isPostfixUnaryExpression(n))
            && (n.operator === ts.SyntaxKind.PlusPlusToken || n.operator === ts.SyntaxKind.MinusMinusToken)) record(n.operand);
        if ((ts.isForOfStatement(n) || ts.isForInStatement(n)) && !ts.isVariableDeclarationList(n.initializer)) record(n.initializer);
        if (ts.isDeleteExpression(n)) writes.push("delete " + n.expression.getText());
        if (ts.isCallExpression(n) || ts.isNewExpression(n)) calls.push(n.expression.getText());
        ts.forEachChild(n, visit);
    };
    for (const part of parts) visit(part);
    return { writes, calls };
}
/** Is the member `[Symbol.iterator]() { return this; }`? */
function isSelfIterator(m) {
    if (!(ts.isMethodDeclaration(m) || ts.isPropertyAssignment(m))) return false;
    if (nameOf(m.name) !== "[Symbol.iterator]") return false;
    const body = ts.isMethodDeclaration(m) ? m.body : (ts.isFunctionExpression(m.initializer) ? m.initializer.body : null);
    if (!body || body.statements.length !== 1) return false;
    const s = body.statements[0];
    return ts.isReturnStatement(s) && s.expression !== undefined && s.expression.kind === ts.SyntaxKind.ThisKeyword;
}

const out = {};
for (const file of process.argv.slice(2)) {
    // a program of the one file, so the checker's binder resolves every identifier to its lexical binding
    const program = ts.createProgram([file], { allowJs: true, checkJs: false, noEmit: true, noResolve: true, noLib: true,
        types: [], target: ts.ScriptTarget.ES2022 });
    const checker = program.getTypeChecker();
    const sf = program.getSourceFile(file);
    const rec = { closers: [], owners: {}, news: {}, forOf: [], explicitReturn: [], authorities: {}, unresolved: [] };
    const line = (n) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1;
    const flat = (n) => n.getText().replace(/\s+/g, " ").slice(0, 160);
    /** A closer defined OUTSIDE a class / object literal member: `x.return = f`, `x["return"] = f`,
     *  `Object.defineProperty(x, "return", { value: f })` / `{ get() {} }` (and `Reflect.defineProperty`). Its value
     *  must be a function (or accessor) the scan can analyse; anything else fails closed (R7). */
    const outsideCloser = (n, owner, name, value, getter) => {
        const fn = getter ?? (isFn(value) ? unwrap(value) : null);
        if (fn === null) {
            rec.unresolved.push({ line: line(n), form: owner, text: flat(n) });
            return;
        }
        const e = effects(fn, checker, null);
        rec.closers.push({ line: line(n), owner: owner + " in " + enclosingFunction(n), ownerKind: "outside", name,
            method: true, body: fn.body.getText().replace(/\s+/g, " ").slice(0, 240), writes: e.writes, calls: e.calls });
    };
    const visit = (n) => {
        // a member of a class or an object literal whose name the scan cannot resolve, and whose value is not a literal:
        // it could be a closer the scan cannot see (fail closed, R7)
        if ((ts.isMethodDeclaration(n) || ts.isPropertyAssignment(n) || ts.isPropertyDeclaration(n) || ts.isGetAccessor(n)
            || ts.isSetAccessor(n)) && n.name && !closerKey(n.name, checker).resolved
            && !(ts.isPropertyAssignment(n) && isLiteralValue(unwrap(n.initializer)))
            && !(ts.isPropertyDeclaration(n) && (n.initializer === undefined || isLiteralValue(unwrap(n.initializer))))) {
            rec.unresolved.push({ line: line(n), form: "computed member name", text: flat(n) });
        }
        // a closer accessor: `get return() {...}` (the closer is what it returns; its own body and every function it
        // returns are walked) or `set return(v) {...}` (listed and judged the same way, conservatively)
        if ((ts.isGetAccessor(n) || ts.isSetAccessor(n)) && CLOSERS.has(closerKey(n.name, checker).key)) {
            const o = ownerOf(n);
            const e = effects(n, checker, null);
            rec.closers.push({ line: line(n), owner: o.name, ownerKind: o.kind, name: closerKey(n.name, checker).key,
                accessor: ts.isGetAccessor(n) ? "get" : "set", method: true,
                body: (n.body ?? n).getText().replace(/\s+/g, " ").slice(0, 240), writes: e.writes, calls: e.calls });
        }
        // `x.return = <value>` / `x["return"] = <value>`
        if (ts.isBinaryExpression(n) && n.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
            && n.operatorToken.kind <= ts.SyntaxKind.LastAssignment) {
            const l = unwrap(n.left);
            const k = ts.isPropertyAccessExpression(l) ? l.name.text
                : ts.isElementAccessExpression(l) && (ts.isStringLiteral(unwrap(l.argumentExpression))
                    || ts.isNoSubstitutionTemplateLiteral(unwrap(l.argumentExpression))) ? unwrap(l.argumentExpression).text : null;
            if (CLOSERS.has(k)) outsideCloser(n, "assignment", k, n.operatorToken.kind === ts.SyntaxKind.EqualsToken ? unwrap(n.right) : undefined, null);
        }
        // Object.defineProperty(x, "return", desc) / Reflect.defineProperty(x, "return", desc)
        if (ts.isCallExpression(n) && ["Object.defineProperty", "Reflect.defineProperty"].includes(n.expression.getText())
            && n.arguments.length >= 3) {
            const kn = unwrap(n.arguments[1]);
            const k = ts.isStringLiteral(kn) || ts.isNoSubstitutionTemplateLiteral(kn) ? kn.text : null;
            if (CLOSERS.has(k)) {
                const d = unwrap(n.arguments[2]);
                let value, getter = null;
                if (ts.isObjectLiteralExpression(d)) {
                    for (const p of d.properties) {
                        const pk = p.name ? nameOf(p.name) : null;
                        if (pk === "value" && ts.isPropertyAssignment(p)) value = unwrap(p.initializer);
                        if (pk === "value" && ts.isMethodDeclaration(p)) getter = p;
                        if (pk === "get" && (ts.isMethodDeclaration(p) || ts.isGetAccessor(p))) getter = p;
                        if (pk === "get" && ts.isPropertyAssignment(p) && isFn(unwrap(p.initializer))) getter = unwrap(p.initializer);
                    }
                }
                outsideCloser(n, "defineProperty", k, value, getter);
            }
        }
        // a closer: a method `return(…) {}` / `throw(…) {}`, or a property `return: <expr>` of a class or object literal
        // (its name a literal, also inside a computed name: `["return"]`)
        if ((ts.isMethodDeclaration(n) || ts.isPropertyAssignment(n) || ts.isPropertyDeclaration(n)) && CLOSERS.has(closerKey(n.name, checker).key)) {
            const o = ownerOf(n);
            const fn = ts.isMethodDeclaration(n) ? n : (n.initializer && (ts.isFunctionExpression(n.initializer) || ts.isArrowFunction(n.initializer)) ? n.initializer : null);
            // a property closer: the function's parts AND everything else its initialiser evaluates; a method: its own
            // computed name, parameters and body
            const whole = !ts.isMethodDeclaration(n) && n.initializer && n.initializer !== fn ? n.initializer : null;
            const e = fn || whole ? effects(fn, checker, whole) : { writes: [], calls: ["?"] };
            if (!fn && n.initializer) e.calls.push(n.initializer.getText());
            rec.closers.push({ line: line(n), owner: o.name, ownerKind: o.kind, name: closerKey(n.name, checker).key, method: fn !== null,
                body: (fn ? fn.body : n.initializer).getText().replace(/\s+/g, " ").slice(0, 240), writes: e.writes, calls: e.calls });
        }
        if (ts.isClassLike(n) || ts.isObjectLiteralExpression(n)) {
            const key = ts.isClassLike(n) ? (n.name ? n.name.text : "<anonymous class>") : "object literal in " + enclosingFunction(n);
            const members = ts.isClassLike(n) ? n.members : n.properties;
            const names = members.map((m) => (m.name ? closerKey(m.name, checker).key : null)).filter((x) => x !== null);
            const self = members.some(isSelfIterator);
            const prev = rec.owners[key];
            rec.owners[key] = { selfIterator: self || (prev?.selfIterator ?? false), next: names.includes("next") || (prev?.next ?? false),
                hasReturn: names.includes("return") || (prev?.hasReturn ?? false) };
        }
        if (ts.isNewExpression(n) && ts.isIdentifier(n.expression)) {
            (rec.news[n.expression.text] ??= []).push(enclosingFunction(n));
        }
        if (ts.isForOfStatement(n)) {
            rec.forOf.push({ line: line(n), fn: enclosingFunction(n), await: n.awaitModifier !== undefined,
                iterable: n.expression.getText().replace(/\s+/g, " ").slice(0, 160) });
        }
        if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.name.text === "return") {
            rec.explicitReturn.push({ line: line(n), fn: enclosingFunction(n), call: n.getText().replace(/\s+/g, " ").slice(0, 160) });
        }
        if (ts.isFunctionDeclaration(n) && n.name && AUTHORITIES.has(n.name.text)) {
            rec.authorities[n.name.text] = n.body.getText();
        }
        ts.forEachChild(n, visit);
    };
    visit(sf);
    out[file] = rec;
}
process.stdout.write(JSON.stringify(out));
