// THE AST whitelist of the V8 recorder (`v8_observe.mjs`): round 2, RCA_diffkit.md R2-M3 (Codex r1 B3: the recorder
// called an overridden `valueOf`), made BINDING-exact in round 3, R3-M4 (Codex r2 B4: `const isProxy = v; isProxy();`
// and `+v` passed, because names were trusted by SPELLING and coercive operators were not checked).
// Usage: node --expose-internals observer_hooks.mjs <v8_observe.mjs> -> a JSON list of violations on stdout ([] = sound).
// The parser is Node's own bundled acorn (`internal/deps/acorn`: no install).
//
// SCOPE ANALYSIS: every identifier reference in the WHOLE recorder is resolved to its lexical BINDING (module,
// function, block, `for`, `catch` scopes; parameters; `var` hoisting; block-scoped functions). A rule below that names
// an identifier means THAT binding: a local of the same spelling is a different variable and is never trusted.
//
// The recorder's observer functions (OBSERVER_FNS) may reach a value ONLY through:
//   H1 a call whose callee RESOLVES to a module-level `const` capturing exactly the intrinsic named in CAPTURED (its
//      initializer text checked; bound before any program runs), to `isProxy` (node's util.types.isProxy, checked),
//      or to a module-level observer function declaration. `ReflectApply`'s first argument must itself resolve to a
//      captured intrinsic METHOD (APPLIED); `StringOf` (`String`) only inside `primText`.
//   H2 a member access ONLY on the recorder's own objects: a module const typed array / brand registry with its exact
//      initializer (SAFE_MODULE), or a LOCAL every write of which is a call of a PRODUCER (a descriptor from `ownDesc` /
//      `findDesc`, the `numberData` pair, an `ownKeys` key array) -- never a parameter, never anything else.
//   H3 no `instanceof` / `in` / `==` / `!=`, no template literal / tagged template, no `new`, no spread, no `delete`,
//      no nested function / class, no store to a member except the typed-array slot `f64[0]` / `u64[0]`, no store to a
//      module binding, no `for-in` / `for-of` (an iterator / `ownKeys` trap), no destructuring (a parameter, a catch
//      parameter, a declaration or a store: each reads properties of the value).
//   H4 every COERCIVE operation (it runs ToPrimitive / ToNumber / ToString / ToPropertyKey on an object: a valueOf /
//      toString / Symbol.toPrimitive hook) takes only PROVABLY PRIMITIVE operands: unary `+` `-` `~`, every binary
//      operator except `===` / `!==`, `++` / `--`, a compound assignment, a typed-array store, a computed member key,
//      the key argument of `ownDesc` / `hasOwn`, the argument of `StringOf` / `StringFromCharCode`, every element of a
//      `ReflectApply` argument list (always an array literal), the receiver of a String method (`ToString(this)`:
//      `charCodeAt`, `padStart`). PROVABLY PRIMITIVE:
//      a (non-regex) literal; `typeof` / `!` / `void`; a strict comparison; an operator over primitive operands; a
//      module const with a literal initializer; `undefined` / `NaN` / `Infinity` (unbound); a captured intrinsic's
//      primitive result (PRIM_CALLS, or `ReflectApply` of a PRIM_METHODS intrinsic); a primitive-returning observer
//      function (every return primitive: a fixpoint); `.length` of an own array (SAFE_MODULE array or an `ownKeys`
//      local); a local every write of which is provably primitive (greatest fixpoint); a binding NARROWED by a guard
//      `if (typeof x !== "<primitive>" [|| ..]) throw ..;` (or the object/function refutation
//      `if (x !== null && (typeof x === "object" || typeof x === "function")) throw ..;`) that is a LEADING statement
//      of the function (a parameter) or the statement right after the binding's own single-declarator declaration (a
//      `const` local), with the binding never written again.
//   P  program level: the recorder imports nothing (it is also embedded as plain script text); it never references `JSON`; `globalThis.__sweepJudgeObserve` is installed exactly as
//      `(v) => writeRecord(observe(v))` and `globalThis.__sweepJudgeEmit` as `(cid, o) => emitLine(cid, o)` (R4-3), nothing else on `globalThis`; every CAPTURED / SAFE_MODULE / `isProxy` binding is a module-level `const`.
// Anything else is a violation. OUT OF the threat model (README): an edit that defeats this analysis itself (a
// rewritten resolver, an eval); the analysis guards honest mistakes in the recorder, not a hostile maintainer.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { isMain } from "./record_paths.mjs";

const require = createRequire(import.meta.url);
const acorn = require("internal/deps/acorn/acorn/dist/acorn");

export const OBSERVER_FNS = ["observe", "observeError", "numberData", "findDesc", "dataField", "floatBrand", "ctorName",
  "primText", "bitsOf", "hex4", "jsonString", "writeRecord", "writeValue", "numberText", "writeArray", "writeObject",
  "emit", "emitLine"];
// name -> the exact top-level initializer text (an intrinsic, captured at load)
export const CAPTURED = {
  ReflectApply: "Reflect.apply", NumberValueOf: "Number.prototype.valueOf", BigIntToString: "BigInt.prototype.toString",
  FunctionToString: "Function.prototype.toString", getProto: "Object.getPrototypeOf",
  ownDesc: "Object.getOwnPropertyDescriptor", hasOwn: "Object.hasOwn", ownKeys: "Reflect.ownKeys", StringOf: "String",
  StringFromCharCode: "String.fromCharCode", StringCharCodeAt: "String.prototype.charCodeAt",
  StringPadStart: "String.prototype.padStart", ArrayIsArray: "Array.isArray", ObjectProto: "Object.prototype",
};
// R4-3: the captured stdout (null where there is none: a browser page), each a module const with this exact initializer
export const CAPTURED_STDOUT = {
  Stdout: '(typeof process === "object" && process !== null && typeof process.stdout === "object") ? process.stdout : null',
  StdoutWrite: "Stdout !== null ? Stdout.write : null",
};
// the intrinsic METHODS `ReflectApply` may apply, and those whose result is a primitive
const PRIM_METHODS = new Set(["NumberValueOf", "BigIntToString", "FunctionToString", "StringCharCodeAt", "StringPadStart"]);
const APPLIED = new Set([...PRIM_METHODS, "StdoutWrite"]);
// the directly called intrinsics whose result is a primitive
const PRIM_CALLS = new Set(["StringOf", "StringFromCharCode", "hasOwn", "isProxy", "ArrayIsArray"]);
// the applied methods that coerce their RECEIVER (`ToString(this)`): the receiver must be provably primitive. Every
// applied method's argument list must be an array LITERAL of provably primitive elements (each is coerced: a radix, a
// position, a length, a fill string; and `CreateListFromArrayLike` of anything else reads its `length` / indices)
const COERCED_RECEIVER = new Set(["StringCharCodeAt", "StringPadStart"]);
// the intrinsics whose arguments are coerced (index -> ToPropertyKey / ToNumber): those arguments must be primitive
const COERCED_ARGS = { ownDesc: [1], hasOwn: [1], StringOf: [0], StringFromCharCode: "all" };
// the recorder's own module objects: name -> exact initializer text ("array" = an array literal of string literals)
const SAFE_MODULE = { f64: "new Float64Array(1)", u64: "new BigUint64Array(f64.buffer)", BRAND_GETTERS: "array" };
const STORE_SLOTS = new Set(["f64", "u64"]);
// a local is one of the recorder's own objects when every write is a call of one of these (resolved) producers
const PRODUCERS = new Set(["ownDesc", "findDesc", "numberData", "ownKeys"]);
const ARRAY_PRODUCERS = new Set(["ownKeys"]);
const PRIMITIVE_TYPEOFS = new Set(["number", "string", "bigint", "boolean", "symbol", "undefined"]);
const UNBOUND_PRIMITIVES = new Set(["undefined", "NaN", "Infinity"]);
const INSTALL = "(v) => writeRecord(observe(v))";
// every install on `globalThis` the recorder makes: name -> its exact text (R4-3: the lane's printer is the recorder's)
const INSTALLS = { __sweepJudgeObserve: INSTALL, __sweepJudgeEmit: "(cid, o) => emitLine(cid, o)",
  __sweepJudgeFloat: '(bits) => fromWire({ t: "float", b: bits })' };

// ------------------------------------------------------------------------------------------------ scope analysis
class Scope {
  constructor(parent, kind, fn) {
    this.parent = parent;
    this.kind = kind;  // "module" | "function" | "block"
    this.fn = fn;      // the enclosing function node (null at module level)
    this.names = new Map();
  }
  lookup(name) {
    for (let s = this; s; s = s.parent) if (s.names.has(name)) return s.names.get(name);
    return null;
  }
  fnScope() {
    let s = this;
    while (s.kind === "block") s = s.parent;
    return s;
  }
}

function patternIds(p, out = []) {
  if (!p) return out;
  if (p.type === "Identifier") out.push(p);
  else if (p.type === "ObjectPattern") p.properties.forEach((q) => patternIds(q.type === "RestElement" ? q.argument : q.value, out));
  else if (p.type === "ArrayPattern") p.elements.forEach((q) => patternIds(q, out));
  else if (p.type === "RestElement") patternIds(p.argument, out);
  else if (p.type === "AssignmentPattern") patternIds(p.left, out);
  return out;
}

const isFn = (n) => n && (n.type === "FunctionDeclaration" || n.type === "FunctionExpression" || n.type === "ArrowFunctionExpression");

// every binding: {name, kind, scope, decl (the declarator / function / param node), stmt (the declaring statement),
// writes: [{op, rhs}]}; every reference Identifier node -> its binding (null = unbound global)
export function analyze(ast) {
  const refs = new Map();
  const bindings = [];
  const declare = (scope, id, kind, decl, stmt) => {
    const b = { name: id.name, kind, scope, decl, stmt, id, writes: [] };
    scope.names.set(id.name, b);
    bindings.push(b);
    return b;
  };
  // hoist the declarations directly owned by a scope (var -> the function scope; let/const/class/function -> here)
  const hoistVars = (node, fscope) => {
    (function walk(n) {
      if (!n || typeof n.type !== "string" || isFn(n)) return;
      if (n.type === "VariableDeclaration" && n.kind === "var") {
        for (const d of n.declarations) for (const id of patternIds(d.id)) declare(fscope, id, "var", d, n);
      }
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(walk); else if (c && typeof c.type === "string") walk(c);
      }
    })(node);
  };
  const hoistLexical = (stmts, scope) => {
    for (const st0 of stmts) {
      const st = st0.type === "ExportNamedDeclaration" && st0.declaration ? st0.declaration : st0;
      if (st.type === "VariableDeclaration" && st.kind !== "var") {
        for (const d of st.declarations) for (const id of patternIds(d.id)) declare(scope, id, st.kind, d, st0);
      } else if (st.type === "FunctionDeclaration" && st.id) declare(scope, st.id, "function", st, st0);
      else if (st.type === "ClassDeclaration" && st.id) declare(scope, st.id, "class", st, st0);
      else if (st.type === "ImportDeclaration") for (const sp of st.specifiers) declare(scope, sp.local, "import", sp, st0);
    }
  };
  const write = (scope, target, op, rhs) => {
    for (const id of patternIds(target)) {
      const b = scope.lookup(id.name);
      refs.set(id, b);
      if (b) b.writes.push({ op: target.type === "Identifier" ? op : "destructure", rhs: target.type === "Identifier" ? rhs : null, node: id });
    }
  };

  function visit(n, scope, parent, key) {
    if (!n || typeof n.type !== "string") return;
    switch (n.type) {
      case "Program": {
        const s = new Scope(null, "module", null);
        hoistVars(n, s);
        hoistLexical(n.body, s);
        n.body.forEach((c) => visit(c, s, n, "body"));
        return;
      }
      case "FunctionDeclaration": case "FunctionExpression": case "ArrowFunctionExpression": {
        const s = new Scope(scope, "function", n);
        if (n.type === "FunctionExpression" && n.id) declare(s, n.id, "function", n, n);
        for (const p of n.params) for (const id of patternIds(p)) declare(s, id, "param", p, n);
        hoistVars(n.body, s);
        if (n.body.type === "BlockStatement") {
          hoistLexical(n.body.body, s);
          for (const p of n.params) visitPattern(p, s);
          n.body.body.forEach((c) => visit(c, s, n.body, "body"));
        } else {
          for (const p of n.params) visitPattern(p, s);
          visit(n.body, s, n, "body");
        }
        return;
      }
      case "BlockStatement": case "StaticBlock": {
        const s = new Scope(scope, "block", scope.fn);
        hoistLexical(n.body, s);
        n.body.forEach((c) => visit(c, s, n, "body"));
        return;
      }
      case "SwitchStatement": {
        visit(n.discriminant, scope, n, "discriminant");
        const s = new Scope(scope, "block", scope.fn);
        for (const c of n.cases) hoistLexical(c.consequent, s);
        for (const c of n.cases) { visit(c.test, s, c, "test"); c.consequent.forEach((x) => visit(x, s, c, "consequent")); }
        return;
      }
      case "ForStatement": case "ForInStatement": case "ForOfStatement": {
        const s = new Scope(scope, "block", scope.fn);
        const init = n.type === "ForStatement" ? n.init : n.left;
        if (init && init.type === "VariableDeclaration" && init.kind !== "var") hoistLexical([init], s);
        if (n.type !== "ForStatement") {
          visit(n.right, s, n, "right");
          if (init.type === "VariableDeclaration") {
            for (const d of init.declarations) write(s, d.id, "iterate", null);
          } else write(s, init, "iterate", null);
        } else visit(n.init, s, n, "init");
        if (n.type === "ForStatement") { visit(n.test, s, n, "test"); visit(n.update, s, n, "update"); }
        visit(n.body, s, n, "body");
        return;
      }
      case "CatchClause": {
        const s = new Scope(scope, "block", scope.fn);
        if (n.param) for (const id of patternIds(n.param)) declare(s, id, "catch", n.param, n);
        visit(n.body, s, n, "body");
        return;
      }
      case "ClassDeclaration": case "ClassExpression": {
        visit(n.superClass, scope, n, "superClass");
        visit(n.body, scope, n, "body");
        return;
      }
      case "VariableDeclaration": {
        for (const d of n.declarations) {
          visit(d.init, scope, d, "init");
          if (n.kind !== "var" || d.init) write(scope, d.id, "=", d.init);
        }
        return;
      }
      case "AssignmentExpression": {
        visit(n.right, scope, n, "right");
        if (n.left.type === "Identifier" || n.left.type === "ObjectPattern" || n.left.type === "ArrayPattern") {
          write(scope, n.left, n.operator, n.right);
          if (n.operator !== "=" && n.left.type === "Identifier") refs.set(n.left, scope.lookup(n.left.name));
        } else visit(n.left, scope, n, "left");
        return;
      }
      case "UpdateExpression": {
        if (n.argument.type === "Identifier") write(scope, n.argument, n.operator, null);
        else visit(n.argument, scope, n, "argument");
        return;
      }
      case "Identifier": {
        refs.set(n, scope.lookup(n.name));
        return;
      }
      case "MemberExpression": {
        visit(n.object, scope, n, "object");
        if (n.computed) visit(n.property, scope, n, "property");
        return;
      }
      case "Property": case "PropertyDefinition": case "MethodDefinition": {
        if (n.computed) visit(n.key, scope, n, "key");
        visit(n.value, scope, n, "value");
        return;
      }
      case "LabeledStatement": visit(n.body, scope, n, "body"); return;
      case "BreakStatement": case "ContinueStatement": return;
      case "ExportSpecifier": visit(n.local, scope, n, "local"); return;
      case "ImportDeclaration": return;
      default:
    }
    for (const k of Object.keys(n)) {
      if (k === "loc") continue;
      const c = n[k];
      if (Array.isArray(c)) c.forEach((x) => visit(x, scope, n, k)); else if (c && typeof c.type === "string") visit(c, scope, n, k);
    }
  }
  function visitPattern(p, scope) {  // a parameter's default values are references
    if (!p) return;
    if (p.type === "AssignmentPattern") { visit(p.right, scope, p, "right"); visitPattern(p.left, scope); }
    else if (p.type === "ObjectPattern") p.properties.forEach((q) => { if (q.computed) visit(q.key, scope, q, "key"); visitPattern(q.type === "RestElement" ? q.argument : q.value, scope); });
    else if (p.type === "ArrayPattern") p.elements.forEach((q) => visitPattern(q, scope));
    else if (p.type === "RestElement") visitPattern(p.argument, scope);
  }
  visit(ast, null, null, null);
  return { refs, bindings };
}

// ------------------------------------------------------------------------------------------------ the whitelist
export function violations(src) {
  const ast = acorn.parse(src, { ecmaVersion: "latest", sourceType: "module", locations: true });
  const out = [];
  const bad = (n, where, what) => out.push(`${where}: ${what} (line ${n.loc.start.line}): ${src.slice(n.start, n.end).slice(0, 90)}`);
  const text = (n) => src.slice(n.start, n.end);
  const { refs, bindings } = analyze(ast);
  const modBind = new Map();
  for (const b of bindings) if (b.scope.kind === "module") modBind.set(b.name, b);
  const fns = new Map();
  for (const b of modBind.values()) if (b.kind === "function") fns.set(b.name, b.decl);

  // P: the module-level captures, each a const with its exact initializer
  const moduleConst = (name, ok) => {
    const b = modBind.get(name);
    return b && b.kind === "const" && b.decl.init && b.writes.length === 1 && ok(b.decl.init) ? b : null;
  };
  const trusted = new Map();  // binding -> its role
  for (const [name, t] of Object.entries(CAPTURED)) {
    const b = moduleConst(name, (i) => text(i) === t);
    if (!b) bad(modBind.get(name) ? modBind.get(name).id : ast, "program", `${name} is not a module const captured as \`${t}\``);
    else trusted.set(b, "captured");
  }
  const ip = moduleConst("isProxy", (i) => /process\.getBuiltinModule\("node:util"\)\.types\.isProxy : null$/.test(text(i)));
  if (!ip) bad(modBind.get("isProxy") ? modBind.get("isProxy").id : ast, "program", "isProxy is not a module const of node's util.types.isProxy (or null)");
  else trusted.set(ip, "captured");
  for (const [name, t] of Object.entries(CAPTURED_STDOUT)) {
    const b = moduleConst(name, (i) => text(i) === t);
    if (!b) bad(modBind.get(name) ? modBind.get(name).id : ast, "program", `${name} is not a module const captured as \`${t}\``);
    else trusted.set(b, "captured");
  }
  for (const [name, t] of Object.entries(SAFE_MODULE)) {
    const b = moduleConst(name, (i) => (t === "array" ? i.type === "ArrayExpression" && i.elements.every((e) => e && e.type === "Literal" && typeof e.value === "string") : text(i) === t));
    if (!b) bad(modBind.get(name) ? modBind.get(name).id : ast, "program", `${name} is not a module const \`${t}\``);
    else trusted.set(b, t === "array" ? "own-array" : "own-object");
  }
  for (const fname of OBSERVER_FNS) {
    const b = modBind.get(fname);
    if (!b || b.kind !== "function") { bad(ast, fname, "not a module-level function declaration"); continue; }
    if (b.writes.length) bad(b.id, fname, "a module function that is reassigned");
    trusted.set(b, "observer");
  }
  const isRef = (n, names) => n && n.type === "Identifier" && refs.has(n) && refs.get(n) !== null && trusted.has(refs.get(n))
    && (names === undefined || (names.has ? names.has(refs.get(n).name) : names === refs.get(n).name));

  // P: no import; no `JSON` anywhere; the install text
  for (const st of ast.body) if (st.type === "ImportDeclaration") bad(st, "program", "an import (the recorder is also embedded as script text)");
  for (const [id, b] of refs) if (id.name === "JSON" && b === null) bad(id, "program", "a reference to JSON (its stringify dispatches toJSON: R3-M3)");
  const installs = {};
  (function walk(n) {
    if (!n || typeof n.type !== "string") return;
    if (n.type === "AssignmentExpression" && n.left.type === "MemberExpression" && n.left.object.type === "Identifier"
        && n.left.object.name === "globalThis") {
      const name = n.left.computed ? null : n.left.property.name;
      if (!(name in INSTALLS)) bad(n, "program", `an install on globalThis that is not one of ${Object.keys(INSTALLS).join(" / ")}`);
      else {
        installs[name] = (installs[name] || 0) + 1;
        if (text(n.right) !== INSTALLS[name]) bad(n, "program", `${name} is not installed as \`${INSTALLS[name]}\``);
      }
    }
    for (const k of Object.keys(n)) {
      if (k === "loc") continue;
      const c = n[k];
      if (Array.isArray(c)) c.forEach(walk); else if (c && typeof c.type === "string") walk(c);
    }
  })(ast);
  for (const name of Object.keys(INSTALLS)) {
    if (installs[name] !== 1) bad(ast, "program", `${name} is installed ${installs[name] || 0} times (want exactly 1)`);
  }

  // the observer functions' own locals and params
  const obsFns = OBSERVER_FNS.map((f) => fns.get(f)).filter(Boolean);
  const local = bindings.filter((b) => b.scope.kind !== "module" && obsFns.includes(b.scope.fnScope().fn));
  const bodyOf = (b) => b.scope.fnScope().fn.body.body;  // an observer function is a declaration: a block body

  // narrowing guards (H4): the guard's test refutes every non-primitive type of the binding
  const typeofOf = (n, b) => n.type === "UnaryExpression" && n.operator === "typeof" && n.argument.type === "Identifier" && refs.get(n.argument) === b;
  const refutes = (t, b) => {
    if (t.type === "BinaryExpression" && t.operator === "!==") {
      const [x, y] = typeofOf(t.left, b) ? [t.left, t.right] : [t.right, t.left];
      return typeofOf(x, b) && y.type === "Literal" && PRIMITIVE_TYPEOFS.has(y.value);
    }
    if (t.type === "LogicalExpression" && t.operator === "||") return refutes(t.left, b);
    if (t.type === "LogicalExpression" && t.operator === "&&") {
      const nn = t.left;
      const notNull = nn.type === "BinaryExpression" && nn.operator === "!==" && nn.left.type === "Identifier" && refs.get(nn.left) === b
        && nn.right.type === "Literal" && nn.right.value === null;
      const r = t.right;
      const is = (e, ty) => e.type === "BinaryExpression" && e.operator === "===" && typeofOf(e.left, b) && e.right.type === "Literal" && e.right.value === ty;
      return notNull && r.type === "LogicalExpression" && r.operator === "||" && ((is(r.left, "object") && is(r.right, "function")) || (is(r.left, "function") && is(r.right, "object")));
    }
    return false;
  };
  const isGuard = (st, b) => st && st.type === "IfStatement" && !st.alternate && refutes(st.test, b)
    && (st.consequent.type === "ThrowStatement" || (st.consequent.type === "BlockStatement" && st.consequent.body.length === 1 && st.consequent.body[0].type === "ThrowStatement"));
  const narrowed = new Set();
  for (const b of local) {
    if (b.kind === "param" && b.decl.type === "Identifier" && b.writes.length === 0) {
      const body = bodyOf(b);
      for (const st of body) { if (!(st.type === "IfStatement" && !st.alternate)) break; if (isGuard(st, b)) { narrowed.add(b); break; } }
    }
    // (the declaration must be its statement's ONLY declarator: a sibling declarator runs before the guard)
    if (b.kind === "const" && b.writes.length === 1 && b.stmt.type === "VariableDeclaration" && b.stmt.declarations.length === 1) {
      const holder = b.stmt;
      // the statement list holding the declaration: find it by walking the function body
      const f = b.scope.fnScope().fn;
      (function find(n) {
        if (!n || typeof n.type !== "string") return;
        for (const k of Object.keys(n)) {
          const c = n[k];
          if (Array.isArray(c)) {
            const i = c.indexOf(holder);
            if (i >= 0 && isGuard(c[i + 1], b)) narrowed.add(b);
            c.forEach(find);
          } else if (c && typeof c.type === "string" && k !== "loc") find(c);
        }
      })(f.body);
    }
  }

  // producer-bound locals (H2) and the greatest fixpoints: primitive locals, primitive-returning observer functions
  const producerOf = (rhs) => rhs && rhs.type === "CallExpression" && rhs.callee.type === "Identifier" && isRef(rhs.callee, PRODUCERS) ? refs.get(rhs.callee).name : null;
  const ownObj = new Set(local.filter((b) => b.kind !== "param" && b.writes.length > 0 && b.writes.every((w) => w.op === "=" && producerOf(w.rhs))));
  const ownArr = new Set([...ownObj].filter((b) => b.writes.every((w) => ARRAY_PRODUCERS.has(producerOf(w.rhs)))));
  let prim = new Set(local.filter((b) => b.kind !== "param" && b.kind !== "catch"));
  let primFns = new Set(OBSERVER_FNS);
  const returnsOf = (f) => {
    const rs = [];
    (function walk(n) {
      if (!n || typeof n.type !== "string") return;
      if (n.type === "ReturnStatement") rs.push(n.argument);
      if (isFn(n) && n !== f) return;
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(walk); else if (c && typeof c.type === "string") walk(c);
      }
    })(f);
    return rs;
  };
  function isPrim(e) {
    if (!e) return true;  // `let x;` / `return;`: undefined
    switch (e.type) {
      case "Literal": return !e.regex;
      case "Identifier": {
        const b = refs.get(e);
        if (b === null) return UNBOUND_PRIMITIVES.has(e.name);
        if (b.scope.kind === "module") return b.kind === "const" && b.writes.length === 1 && b.decl.init && b.decl.init.type === "Literal" && !b.decl.init.regex;
        return prim.has(b) || narrowed.has(b);
      }
      case "UnaryExpression":
        if (["typeof", "!", "void"].includes(e.operator)) return true;
        return ["-", "+", "~"].includes(e.operator) && isPrim(e.argument);
      case "BinaryExpression":
        if (e.operator === "===" || e.operator === "!==") return true;
        if (["==", "!=", "instanceof", "in"].includes(e.operator)) return false;
        return isPrim(e.left) && isPrim(e.right);
      case "LogicalExpression": return isPrim(e.left) && isPrim(e.right);
      case "ConditionalExpression": return isPrim(e.consequent) && isPrim(e.alternate);
      case "CallExpression": {
        if (e.callee.type !== "Identifier") return false;
        if (isRef(e.callee, "ReflectApply")) return e.arguments[0] && isRef(e.arguments[0], PRIM_METHODS);
        if (isRef(e.callee, PRIM_CALLS)) return true;
        const b = refs.get(e.callee);
        return !!b && trusted.get(b) === "observer" && primFns.has(b.name);
      }
      case "MemberExpression": {
        if (e.computed || e.property.name !== "length" || e.object.type !== "Identifier") return false;
        const b = refs.get(e.object);
        return !!b && (trusted.get(b) === "own-array" || ownArr.has(b));
      }
      default: return false;
    }
  }
  for (let changed = true; changed;) {
    changed = false;
    for (const b of [...prim]) {
      const ok = b.writes.every((w) => (w.op === "++" || w.op === "--") ? true : (w.op === "iterate" || w.op === "destructure") ? false : isPrim(w.rhs));
      if (!ok) { prim.delete(b); changed = true; }
    }
    for (const name of [...primFns]) {
      const f = fns.get(name);
      if (!f || !returnsOf(f).every((r) => isPrim(r))) { primFns.delete(name); changed = true; }
    }
  }

  // the per-function checks
  for (const fname of OBSERVER_FNS) {
    const fn = fns.get(fname);
    if (!fn) continue;
    (function walk(n) {
      if (!n || typeof n.type !== "string") return;
      switch (n.type) {
        case "CallExpression": {
          const c = n.callee;
          if (c.type !== "Identifier" || !isRef(c)) bad(n, fname, "a call whose callee does not resolve to a captured intrinsic or an observer function (H1)");
          else {
            const name = refs.get(c).name;
            const r = trusted.get(refs.get(c));
            if (r !== "captured" && r !== "observer") bad(n, fname, "a call of a module object (H1)");
            if (name === "ReflectApply" && !(n.arguments[0] && isRef(n.arguments[0], APPLIED))) bad(n, fname, "Reflect.apply of something that is not a captured intrinsic method (H1)");
            else if (name === "ReflectApply") {
              const list = n.arguments[2];
              if (n.arguments.length !== 3 || !list || list.type !== "ArrayExpression" || !list.elements.every((e) => e && e.type !== "SpreadElement" && isPrim(e))) {
                bad(n, fname, "Reflect.apply whose argument list is not an array literal of provably primitive values (H4)");
              }
              if (COERCED_RECEIVER.has(refs.get(n.arguments[0]).name) && !isPrim(n.arguments[1])) {
                bad(n.arguments[1], fname, `a receiver of ${refs.get(n.arguments[0]).name} that is not provably primitive (H4: ToString(this))`);
              }
            }
            if (name === "StringOf" && fname !== "primText") bad(n, fname, "String() outside primText (H1)");
            const ca = COERCED_ARGS[name];
            if (ca) n.arguments.forEach((a, i) => { if ((ca === "all" || ca.includes(i)) && !isPrim(a)) bad(a, fname, `a coerced argument of ${name} that is not provably primitive (H4)`); });
          }
          if (n.arguments.some((a) => a.type === "SpreadElement")) bad(n, fname, "a spread argument (H3)");
          break;
        }
        case "MemberExpression": {
          const o = n.object;
          const b = o.type === "Identifier" ? refs.get(o) : undefined;
          const ok = b && (trusted.get(b) === "own-object" || trusted.get(b) === "own-array" || ownObj.has(b));
          if (!ok) bad(n, fname, "a member access of something that is not the recorder's own object (H2)");
          if (n.computed && !isPrim(n.property)) bad(n, fname, "a computed member key that is not provably primitive (H4)");
          break;
        }
        case "BinaryExpression":
          if (["instanceof", "in", "==", "!="].includes(n.operator)) bad(n, fname, `the \`${n.operator}\` operator (H3)`);
          else if (n.operator !== "===" && n.operator !== "!==" && !(isPrim(n.left) && isPrim(n.right))) {
            bad(n, fname, `the coercive \`${n.operator}\` on an operand that is not provably primitive (H4)`);
          }
          break;
        case "UnaryExpression":
          if (n.operator === "delete") bad(n, fname, "delete (H3)");
          else if (["+", "-", "~"].includes(n.operator) && !isPrim(n.argument)) bad(n, fname, `the coercive unary \`${n.operator}\` on an operand that is not provably primitive (H4)`);
          break;
        case "UpdateExpression":
          if (!isPrim(n.argument)) bad(n, fname, `\`${n.operator}\` on an operand that is not provably primitive (H4)`);
          break;
        case "AssignmentExpression": {
          const l = n.left;
          if (l.type === "MemberExpression") {
            const b = l.object.type === "Identifier" ? refs.get(l.object) : undefined;
            if (!(b && STORE_SLOTS.has(b.name) && trusted.get(b) === "own-object" && l.computed && l.property.type === "Literal" && l.property.value === 0)) {
              bad(n, fname, "a member store (H3)");
            } else if (!isPrim(n.right)) bad(n, fname, "a typed-array store of an operand that is not provably primitive (H4)");
          } else if (l.type === "Identifier") {
            const b = refs.get(l);
            if (!b || b.scope.kind === "module") bad(n, fname, "a store to a module / global binding (H3)");
            if (n.operator !== "=" && !(isPrim(l) && isPrim(n.right))) bad(n, fname, `the coercive \`${n.operator}\` on an operand that is not provably primitive (H4)`);
          } else bad(n, fname, "a destructuring store (H3)");
          break;
        }
        case "TemplateLiteral": case "TaggedTemplateExpression": case "NewExpression": case "SpreadElement":
        case "ClassExpression": case "ClassDeclaration": case "WithStatement": case "YieldExpression": case "AwaitExpression":
        case "ImportExpression": case "ForInStatement": case "ForOfStatement": case "ObjectPattern": case "ArrayPattern":
        case "RestElement": case "AssignmentPattern":
          bad(n, fname, `${n.type} (H3)`);
          break;
        case "Property":
          if (n.computed && !isPrim(n.key)) bad(n, fname, "a computed object-literal key that is not provably primitive (H4)");
          break;
        case "FunctionExpression": case "ArrowFunctionExpression": case "FunctionDeclaration":
          if (n !== fn) bad(n, fname, `a nested function (H3)`);
          break;
        default:
      }
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(walk); else if (c && typeof c.type === "string") walk(c);
      }
    })(fn);
  }
  return out;
}

if (isMain(import.meta.url)) {
  process.stdout.write(JSON.stringify(violations(readFileSync(process.argv[2], "utf8"))));
}
