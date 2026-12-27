// THE whitelist check of the JS-lane observer's float paths (nanprop r10, RCA_nanprop.md R10 M10-1 (b) 2).
//
// Input: the EMITTED JS of the observer program (`pyths compile` of `_SJ_TYPES` + `sweep_judge.JS_LANE_SHOW`, every
// arity the template emits) and a JSON config {"nonfloat": [param names], "functions": [observer function names]}.
// Output (stdout): a JSON list of violations; [] = sound. Usage: node --expose-internals js_float_paths.mjs <js> <cfg>
// (the parser is Node's own bundled acorn, `internal/deps/acorn`: no install).
//
// The r5-r9 defects each moved a float through a JS array (or an apply / spread / attribute call) somewhere between
// the kernel and the V8 recorder, and each check before this one listed FORBIDDEN forms at ONE place. This check is
// the inverse: it walks EVERY function of the observer program and ALLOWS a value that may be a float (TAINTED) only
// in the named forms below; anything else is a violation.
//
// TAINTED: every parameter of an observer function (and of a closure inside one) except the declared non-float ones
// (`nonfloat`: checked to receive a CLEAN value at every call site), the kernel's result `f(..)`, the loop variable of
// a `for .. of` over a tainted value, an exception the codegen's `catch` binds, and anything read from a tainted value
// (a member, `pyFloat` / `pyBoundMethod` / `pyGetItem` / `pyGetattr` / `pyEq` / `pyForIter` / `__pyChkLocal` /
// `__pyNormExc` of it, arithmetic on it). NARROWED: inside `if (pyBool(__pyIsInstance(x, <container types>)))` the
// value `x` is a container (not itself a float; its elements and attributes are tainted).
//
// The ALLOWED uses of a tainted value (the whitelist):
//   W1 a direct argument of an observer function, at a parameter that is not declared non-float;
//   W2 a direct argument of `Object.is` or of a named runtime READER (its result is a str / bool / int / type, clean)
//      or PASSTHROUGH (its result is tainted again); a TYPE-EXACT alias is either (nanprop r10 close-out:
//      `TYPE_ALIASES`, a builtin type's own slot, never the value's: `_sj_ffl(x)` is `float.__float__(x)`, not
//      `float(x)`, which runs a subclass's `__float__`);
//   W3 an operand of `==` / `===` / `!=` / `!==` (a boolean), or of arithmetic / unary `-` / `+` (tainted again);
//   W4 the iterated value of `for (.. of pyForIter(<tainted>))`;
//   W5 the kernel call `f(a0, ..)` in `_sj_show<n>`: `f` is the show's own parameter, each argument its own operand
//      parameter in order, and the call itself is the direct argument of `_sj_emit<n>` (no binding, W1);
//   W6 THE recorder: `_sj_obs(v)` inside `_sj_rec`, on `_sj_rec`'s own parameter (the only call of `_sj_obs`);
//   W7 the codegen's `catch` lowering: `$exc = __pyNormExc($exc)`, `e = $exc` / `e = __UNBOUND` for an `except .. as
//      e` name, `throw $exc` (an exception object: Python guarantees it is not a float); and (jsc1 R3, the handled-
//      exception state) its catch-entry form `$exc = __pyExcEnter($exc)`, the handler bracket
//      `const $c = __pyX.cur, $p = $c.v; $c.v = $exc;` .. `$c.v = $p;` (the running context, the value it held, the
//      store of the caught exception and the restore of the saved value: a context's `v` is an exception or None,
//      never a float, and the store accepts ONLY a `catch` parameter or the saved value) and the exceptional exit
//      `throw __pyExcLeave($cx)`: each ONLY on a `catch` parameter itself (the exception object's identity; nothing
//      is read from it);
//   W8 a NARROWED container pushed on the ancestor stack: `pyAppend$1(anc, <narrowed>)` (the exact cycle test).
// Everything else that touches a tainted value is a violation: an ArrayExpression element, a SpreadElement, an object
// property, a template literal, an argument of `.apply` / `.call` / `.bind` / `Reflect.*` / `JSON.*` / `json.dumps` /
// any other callee, a `new`, a binding (`let` initializer, assignment, destructuring), a member store, a `return` from
// an observer function (an observer function returns no float), a `throw` of anything but the caught exception. And
// anywhere: `arguments` other than the codegen's arity guard `arguments.length`; `globalThis` at all, or a V8 hook
// global (`__sweepJudgeObserve` / `__sweepJudgeFloat` / `__sweepJudgeEmit`) other than as the init of its module-level
// alias; an observer function or the recorder used as a value (an alias) other than the codegen's
// `<fn>.__pyparams__ = [..]`; any top-level statement other than the imports, `__pySubAssume`, `_SJ_TYPES`, the
// aliases, `_sj_entered = [false]`, the two exception tables and the function declarations.
// Round 2 (RCA_diffkit.md R2-M3): the exception-text rule's two module-level TABLES (`_sj_exc`: a `pyTuple` of
// builtin exception class names; `_sj_exc_fields`: a `pyTuple` of `pyTuple(<class>, pyTuple(<string literals>), <bool>)`) are
// accepted at top level ONLY in exactly that shape; a for-of DIRECTLY over one of them (W9) binds clean values (a
// class, a field-name tuple), destructuring included.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { isMain } from "./record_paths.mjs";

const require = createRequire(import.meta.url);
const acorn = require("internal/deps/acorn/acorn/dist/acorn");

// round 2: the exception tables (W9), each accepted only in its exact constant shape
const isPyTuple = (n) => n && n.type === "CallExpression" && n.callee.type === "Identifier" && n.callee.name === "pyTuple";
// sweep18: the codegen hoists a constant tuple of string literals to a module-level `const $kN = pyTuple("a", ..)`
// and refers to it by name; a hoisted constant is accepted ONLY in that shape, and a reference to one stands for it
const HOISTED = /^\$k\d+$/;
const isStrTuple = (n) => isPyTuple(n) && n.arguments.every((l) => l.type === "Literal" && typeof l.value === "string");
const EXC_TABLES = {
  _sj_exc: (n) => isPyTuple(n) && n.arguments.length > 0 && n.arguments.every((a) => a.type === "Identifier"),
  _sj_exc_fields: (n, hoisted) => isPyTuple(n) && n.arguments.length > 0 && n.arguments.every((p) => isPyTuple(p)
    && p.arguments.length === 3 && p.arguments[0].type === "Identifier"
    && (isStrTuple(p.arguments[1]) || (p.arguments[1].type === "Identifier" && hoisted.has(p.arguments[1].name)))
    && p.arguments[2].type === "Literal" && typeof p.arguments[2].value === "boolean"),
};
// sweep18: a function's parameter-name tag emits as `__pyOwnMade(<fn>).__pyparams__ = [..]` (the codegen's own-made
// marker, which returns its argument); accepted on an observer function only, at top level, in exactly that shape
const paramsTagTarget = (left) => {
  if (left.type !== "MemberExpression" || left.computed || left.property.name !== "__pyparams__") return null;
  const o = left.object;
  if (o.type === "Identifier") return o;
  if (o.type === "CallExpression" && o.callee.type === "Identifier" && o.callee.name === "__pyOwnMade"
      && o.arguments.length === 1 && o.arguments[0].type === "Identifier") return o.arguments[0];
  return null;
};
const READERS = new Set(["pyRepr", "pyStr", "pyHash", "pyBool", "__pyIsInstance", "pyType", "__pyExcIsBaseOnly",
  "__pyExcForeignIs"]);
// sweep18: `__pyViewLiveOf("items", x)` is the unbound `dict.items(x)` iterated in place (the dict walk: its own
// storage, no override, no key hash); its elements are the dict's own, tainted again
const PASSTHROUGH = new Set(["__pyViewLiveOf", "pyFloat", "pyBoundMethod", "pyGetItem", "pyGetattr", "pyEq", "pyForIter", "__pyChkLocal",
  "__pyNormExc"]);
// W7, jsc1 R3: the catch-entry normalisers (`$exc = <one of these>($exc)`), the handler bracket and the exceptional
// exit of the codegen's `catch` lowering. Accepted only on a `catch` parameter (see `assign`, `call`, the throw).
const CATCH_ENTRY = new Set(["__pyNormExc", "__pyExcEnter"]);
const EXC_STATE = "__pyX"; // the handled-exception state: `<EXC_STATE>.cur` is the running context
const CATCH_LEAVE = "__pyExcLeave";
// nanprop r10 close-out (RCA_nanprop.md MC-1 (b)): THE type-exact readers, module-level aliases of a builtin type's
// own slot (`_sj_ffl = float.__float__` emits `let _sj_ffl = __pyTypeFloat.__float__`): {alias: [type object, slot,
// passthrough?]}. Each is accepted at top level ONLY in exactly this form, and called directly (a reader's result is
// a str / bool / int, clean; a passthrough's is the value or its element, tainted again).
const TYPE_ALIASES = {
  _sj_ffl: ["__pyTypeFloat", "__float__", true], _sj_frepr: ["__pyTypeFloat", "__repr__", false],
  _sj_feq: ["__pyTypeFloat", "__eq__", false], _sj_fhash: ["__pyTypeFloat", "__hash__", false],
  _sj_irepr: ["__pyTypeInt", "__repr__", false], _sj_ihash: ["__pyTypeInt", "__hash__", false],
  _sj_crepr: ["pyComplexOf", "__repr__", false], _sj_ceq: ["pyComplexOf", "__eq__", false],
  _sj_chash: ["pyComplexOf", "__hash__", false], _sj_srepr: ["__pyTypeStr", "__repr__", false],
  _sj_sstr: ["__pyTypeStr", "__str__", false], _sj_shash: ["__pyTypeStr", "__hash__", false],
  _sj_brepr: ["__pyTypeBytes", "__repr__", false], _sj_bhash: ["__pyTypeBytes", "__hash__", false],
  _sj_titer: ["__pyTypeTuple", "__iter__", true], _sj_liter: ["__pyTypeList", "__iter__", true],
  _sj_siter: ["__pyTypeSet", "__iter__", true], _sj_fsiter: ["__pyTypeFrozenset", "__iter__", true],
};
for (const [a, [, , pass]] of Object.entries(TYPE_ALIASES)) (pass ? PASSTHROUGH : READERS).add(a);
const CONTAINER_TYPES = new Set(["tuple", "list", "dict", "set", "frozenset", "__pyTypeFrozenset", "BaseException"]);
const ALIASES = { _sj_obs: "__sweepJudgeObserve", _sj_flt: "__sweepJudgeFloat", _sj_out: "__sweepJudgeEmit" };
const HOOKS = new Set(Object.values(ALIASES));
const RECORDER = "_sj_obs";
const EMITTER = "_sj_rec";

const T = "T", C = "C", N = "N"; // tainted, narrowed container, clean

export function check(src, cfg) {
  const nonfloat = new Set(cfg.nonfloat);
  const ast = acorn.parse(src, { ecmaVersion: "latest", sourceType: "module", locations: true });
  const out = [];
  const where = (n) => `line ${n.loc.start.line}`;
  const bad = (n, fn, what) => out.push(`${fn}: ${what} (${where(n)}): ${src.slice(n.start, Math.min(n.end, n.start + 120))}`);

  // the observer's functions and their parameter lists
  const fns = new Map();
  for (const st of ast.body) {
    const d = st.type === "ExportNamedDeclaration" ? st.declaration : st;
    if (d && d.type === "FunctionDeclaration") fns.set(d.id.name, d);
  }
  const want = new Set(cfg.functions);
  for (const name of want) if (!fns.has(name)) out.push(`program: the observer function ${name} is not emitted`);
  for (const name of fns.keys()) if (!want.has(name)) out.push(`program: an unexpected function ${name} is emitted`);
  const params = (fn) => fn.params.map((p) => (p.type === "Identifier" ? p.name : null));

  // ---- top level: only the known statement forms
  const hoisted = new Set();
  for (const st of ast.body) {
    if (st.type === "VariableDeclaration" && st.kind === "const" && st.declarations.length === 1
        && st.declarations[0].id.type === "Identifier" && HOISTED.test(st.declarations[0].id.name)
        && isStrTuple(st.declarations[0].init)) hoisted.add(st.declarations[0].id.name);
  }
  for (const st of ast.body) {
    if (st.type === "VariableDeclaration" && st.declarations.length === 1 && st.declarations[0].id.type === "Identifier"
        && hoisted.has(st.declarations[0].id.name)) continue;
    if (st.type === "ImportDeclaration") continue;
    const d = st.type === "ExportNamedDeclaration" ? st.declaration : st;
    if (d && d.type === "FunctionDeclaration") continue;
    if (st.type === "ExpressionStatement" && st.expression.type === "CallExpression"
        && st.expression.callee.type === "Identifier" && st.expression.callee.name === "__pySubAssume") continue;
    if (st.type === "ExpressionStatement" && st.expression.type === "AssignmentExpression" && st.expression.operator === "="
        && paramsTagTarget(st.expression.left) && fns.has(paramsTagTarget(st.expression.left).name)
        && st.expression.right.type === "ArrayExpression"
        && st.expression.right.elements.every((e) => e.type === "Literal" && typeof e.value === "string")) continue;
    if (d && d.type === "VariableDeclaration" && d.declarations.length === 1) {
      const v = d.declarations[0];
      const name = v.id.type === "Identifier" ? v.id.name : "";
      if (name === "_SJ_TYPES") continue;
      if (name in EXC_TABLES && EXC_TABLES[name](v.init, hoisted)) continue;
      if (name in ALIASES && v.init && v.init.type === "Identifier" && v.init.name === ALIASES[name]) continue;
      // `_sj_entered = [False]`: a list literal, emitted bare or (sweep18) through the codegen's list constructor
      // `__pyNewMadeL([false])`
      const lst = v.init && v.init.type === "CallExpression" && v.init.callee.type === "Identifier"
        && v.init.callee.name === "__pyNewMadeL" && v.init.arguments.length === 1 ? v.init.arguments[0] : v.init;
      if (name === "_sj_entered" && lst && lst.type === "ArrayExpression" && lst.elements.length === 1
          && lst.elements[0].type === "Literal" && lst.elements[0].value === false) continue;
      if (name in TYPE_ALIASES && v.init && v.init.type === "MemberExpression" && !v.init.computed
          && v.init.object.type === "Identifier" && v.init.object.name === TYPE_ALIASES[name][0]
          && v.init.property.name === TYPE_ALIASES[name][1]) continue;
      // round 2: a non-dunder method of a builtin type emits as `pyBoundMethod(<type>, "<name>")` (`dict.items`: the
      // dict walk iterates the items view, never `dict.__getitem__`, which hashes a key: a user `__hash__` / `__eq__`)
      if (name in TYPE_ALIASES && v.init && v.init.type === "CallExpression" && v.init.callee.type === "Identifier"
          && v.init.callee.name === "pyBoundMethod" && v.init.arguments.length === 2
          && v.init.arguments[0].type === "Identifier" && v.init.arguments[0].name === TYPE_ALIASES[name][0]
          && v.init.arguments[1].type === "Literal" && v.init.arguments[1].value === TYPE_ALIASES[name][1]) continue;
    }
    bad(st, "program", "a top-level statement outside the observer's known forms");
  }

  // ---- program-wide identifier rules
  (function scan(n, parent, key) {
    if (!n || typeof n.type !== "string") return;
    if (n.type === "Identifier" && key !== "property" && key !== "key") {
      if (n.name === "arguments" && !(parent.type === "MemberExpression" && parent.object === n && !parent.computed
          && parent.property.name === "length")) bad(n, "program", "the arguments object");
      if (n.name === "globalThis" && !(parent.type === "MemberExpression" && parent.object === n)) {
        bad(n, "program", "globalThis as a value");
      }
      if (HOOKS.has(n.name) && !(parent.type === "VariableDeclarator" && parent.init === n && parent.id.type === "Identifier"
          && ALIASES[parent.id.name] === n.name && ast.body.some((st) => {
            const d = st.type === "ExportNamedDeclaration" ? st.declaration : st;
            return d && d.type === "VariableDeclaration" && d.declarations.includes(parent);
          }))) {
        bad(n, "program", "a V8 hook global reached outside its module-level alias");
      }
      const isCallee = parent.type === "CallExpression" && parent.callee === n;
      const isDecl = (parent.type === "FunctionDeclaration" && parent.id === n)
        || (parent.type === "VariableDeclarator" && parent.id === n);
      const isParamsTag = (parent.type === "MemberExpression" && parent.object === n && !parent.computed
        && parent.property.name === "__pyparams__") || (parent.type === "CallExpression" && parent.callee.type === "Identifier"
        && parent.callee.name === "__pyOwnMade" && parent.arguments.length === 1 && parent.arguments[0] === n
        && ast.body.some((st) => st.type === "ExpressionStatement" && st.expression.type === "AssignmentExpression"
          && st.expression.left.type === "MemberExpression" && st.expression.left.object === parent
          && paramsTagTarget(st.expression.left) === n));
      if ((fns.has(n.name) || n.name in ALIASES || n.name in TYPE_ALIASES) && !isCallee && !isDecl && !isParamsTag) {
        bad(n, "program", `${n.name} used as a value (an alias of the observer)`);
      }
    }
    if (n.type === "MemberExpression" && n.object.type === "Identifier" && n.object.name === "globalThis") {
      const top = ast.body.some((st) => {
        const d = st.type === "ExportNamedDeclaration" ? st.declaration : st;
        return d && d.type === "VariableDeclaration" && d.declarations.some((v) => v.init === n);
      });
      if (!top) bad(n, "program", "globalThis reached outside a module-level alias");
    }
    for (const k of Object.keys(n)) {
      if (k === "loc") continue;
      const c = n[k];
      if (Array.isArray(c)) c.forEach((x) => scan(x, n, k));
      else if (c && typeof c.type === "string") scan(c, n, k);
    }
  })(ast, { type: "Program" }, null);

  // ---- per function: the taint walk
  for (const [fname, fn] of fns) {
    const showArity = /^_sj_show(\d+)$/.exec(fname);
    const ps = params(fn);
    if (ps.includes(null)) bad(fn, fname, "a non-identifier parameter (a rest / default / pattern)");
    const env = new Map();
    for (const p of ps) env.set(p, nonfloat.has(p) ? N : T);
    // exception locals: declared `let e = __UNBOUND` and only ever assigned `__UNBOUND` or a catch parameter
    const catchParams = new Set();
    const isCatchParam1 = (args) => args.length === 1 && args[0].type === "Identifier" && catchParams.has(args[0].name);
    (function find(n) {
      if (!n || typeof n.type !== "string") return;
      if (n.type === "CatchClause" && n.param && n.param.type === "Identifier") catchParams.add(n.param.name);
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(find); else if (c && typeof c.type === "string") find(c);
      }
    })(fn.body);
    // W7, the handler bracket: `const $c = __pyX.cur, $p = $c.v` declares a context variable and a saved value
    const ctxVars = new Set(), savedVars = new Set();
    const isCtxV = (m) => m.type === "MemberExpression" && !m.computed && m.object.type === "Identifier"
      && ctxVars.has(m.object.name) && m.property.type === "Identifier" && m.property.name === "v";
    (function find(n) {
      if (!n || typeof n.type !== "string") return;
      if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.init) {
        const i = n.init;
        if (i.type === "MemberExpression" && !i.computed && i.object.type === "Identifier" && i.object.name === EXC_STATE
            && i.property.type === "Identifier" && i.property.name === "cur") ctxVars.add(n.id.name);
        else if (isCtxV(i)) savedVars.add(n.id.name);
      }
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(find); else if (c && typeof c.type === "string") find(c);
      }
    })(fn.body);
    const excLocals = new Set();
    (function find(n) {
      if (!n || typeof n.type !== "string") return;
      if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.init && n.init.type === "Identifier"
          && n.init.name === "__UNBOUND") excLocals.add(n.id.name);
      for (const k of Object.keys(n)) {
        if (k === "loc") continue;
        const c = n[k];
        if (Array.isArray(c)) c.forEach(find); else if (c && typeof c.type === "string") find(c);
      }
    })(fn.body);
    for (const nm of [...excLocals]) {
      let ok = true;
      (function find(n) {
        if (!n || typeof n.type !== "string") return;
        if (n.type === "AssignmentExpression" && n.left.type === "Identifier" && n.left.name === nm) {
          const r = n.right;
          if (!(r.type === "Identifier" && (r.name === "__UNBOUND" || catchParams.has(r.name)))) ok = false;
        }
        for (const k of Object.keys(n)) {
          if (k === "loc") continue;
          const c = n[k];
          if (Array.isArray(c)) c.forEach(find); else if (c && typeof c.type === "string") find(c);
        }
      })(fn.body);
      if (!ok) excLocals.delete(nm);
    }

    const lookup = (scope, name) => {
      for (let s = scope; s; s = s.up) if (s.vars.has(name)) return s.vars.get(name);
      return N; // a module-level name (`_SJ_TYPES`, `_sj_entered`, the runtime) is clean
    };
    const setVar = (scope, name, v) => {
      for (let s = scope; s; s = s.up) if (s.vars.has(name)) { s.vars.set(name, v); return; }
      scope.vars.set(name, v);
    };
    const tainted = (v) => v === T || v === C;

    // the value class of an expression, reporting every use the whitelist does not allow
    function expr(n, sc, ctx) {
      switch (n.type) {
        case "Literal": return N;
        case "Identifier": return n.name === "undefined" ? N : lookup(sc, n.name);
        case "ThisExpression": return N;
        case "TemplateLiteral":
          n.expressions.forEach((e) => { if (tainted(expr(e, sc))) bad(e, fname, "a template literal of a float path"); });
          return N;
        case "ArrayExpression":
          for (const e of n.elements) {
            if (!e) continue;
            if (e.type === "SpreadElement") { expr(e.argument, sc); bad(e, fname, "a spread in an array"); continue; }
            if (tainted(expr(e, sc))) bad(e, fname, "an ArrayExpression element on a float path");
          }
          return N;
        case "ObjectExpression":
          for (const p of n.properties) {
            if (p.type === "SpreadElement") { expr(p.argument, sc); bad(p, fname, "a spread in an object"); continue; }
            if (p.computed) expr(p.key, sc);
            if (tainted(expr(p.value, sc))) bad(p, fname, "an object property on a float path");
          }
          return N;
        case "MemberExpression": {
          const o = expr(n.object, sc);
          if (n.computed && tainted(expr(n.property, sc))) bad(n, fname, "a float path used as a key");
          return tainted(o) ? T : N;
        }
        case "UnaryExpression": {
          const v = expr(n.argument, sc);
          if (n.operator === "delete" && tainted(v)) bad(n, fname, "delete on a float path");
          return (n.operator === "-" || n.operator === "+") && tainted(v) ? T : N;
        }
        case "BinaryExpression": {
          const a = expr(n.left, sc), b = expr(n.right, sc);
          if (["==", "===", "!=", "!==", "instanceof", "in"].includes(n.operator)) {
            if ((n.operator === "in") && tainted(a)) bad(n, fname, "a float path as a property key");
            return N;
          }
          return tainted(a) || tainted(b) ? T : N;
        }
        case "LogicalExpression": {
          const a = expr(n.left, sc), b = expr(n.right, sc);
          return tainted(a) || tainted(b) ? T : N;
        }
        case "ConditionalExpression": {
          expr(n.test, sc);
          const a = expr(n.consequent, sc), b = expr(n.alternate, sc);
          return tainted(a) || tainted(b) ? T : N;
        }
        case "SequenceExpression": {
          let v = N;
          n.expressions.forEach((e) => { v = expr(e, sc); });
          return v;
        }
        case "AssignmentExpression": return assign(n, sc);
        case "UpdateExpression": expr(n.argument, sc); return N;
        case "NewExpression":
          expr(n.callee, sc);
          n.arguments.forEach((a) => { if (a.type === "SpreadElement" || tainted(expr(a, sc))) bad(a, fname, "a new on a float path"); });
          return N;
        case "CallExpression": return call(n, sc, ctx);
        case "ArrowFunctionExpression": case "FunctionExpression": {
          const inner = { vars: new Map(), up: sc };
          for (const p of n.params) {
            if (p.type !== "Identifier") bad(p, fname, "a non-identifier closure parameter");
            else inner.vars.set(p.name, nonfloat.has(p.name) ? N : T);
          }
          if (n.body.type === "BlockStatement") block(n.body, inner, true);
          else if (tainted(expr(n.body, inner))) bad(n.body, fname, "a closure returning a float path");
          return N;
        }
        case "AwaitExpression": case "YieldExpression":
          bad(n, fname, `${n.type} in the observer`); return T;
        default:
          bad(n, fname, `an unhandled expression form ${n.type}`); return T;
      }
    }

    function assign(n, sc) {
      const v = expr(n.right, sc);
      if (n.left.type === "Identifier") {
        const nm = n.left.name;
        if (catchParams.has(nm) && n.right.type === "CallExpression" && n.right.callee.type === "Identifier"
            && CATCH_ENTRY.has(n.right.callee.name) && n.right.arguments.length === 1
            && n.right.arguments[0].type === "Identifier" && n.right.arguments[0].name === nm) return T; // W7
        if (excLocals.has(nm)) { setVar(sc, nm, T); return T; } // W7: `e = $exc` / `e = __UNBOUND`
        if (tainted(v)) bad(n, fname, "a binding of a float path (no intermediate binding)");
        setVar(sc, nm, N);
        return v;
      }
      if (n.left.type === "MemberExpression" && isCtxV(n.left)) { // W7: the handler bracket's store / restore
        const r = n.right;
        if (!(r.type === "Identifier" && (catchParams.has(r.name) || savedVars.has(r.name)))) {
          bad(n, fname, "a handled-exception store of anything but the caught exception or the saved value");
        }
        return N;
      }
      if (n.left.type === "MemberExpression") {
        expr(n.left.object, sc);
        if (n.left.computed) expr(n.left.property, sc);
        if (tainted(v)) bad(n, fname, "a member store of a float path");
        return v;
      }
      bad(n, fname, "a destructuring assignment");
      return v;
    }

    function call(n, sc) {
      const cal = n.callee;
      const args = n.arguments;
      const spread = args.find((a) => a.type === "SpreadElement");
      if (spread) { args.forEach((a) => expr(a.type === "SpreadElement" ? a.argument : a, sc)); bad(spread, fname, "a spread argument"); return T; }
      if (cal.type === "Identifier") {
        const nm = cal.name;
        // W5: the kernel call, straight into `_sj_emit<n>` (its context is checked by the caller: W1)
        if (showArity && nm === "f" && lookup(sc, "f") === N && ps.includes("f")) {
          const k = Number(showArity[1]);
          const okArgs = args.length === k && args.every((a, i) => a.type === "Identifier" && a.name === `a${i}`);
          if (!okArgs) bad(n, fname, "the kernel call is not f(a0, .., a<n-1>) on the show's own operands");
          args.forEach((a) => expr(a, sc));
          return T;
        }
        if (nm === RECORDER) { // W6
          const ok = fname === EMITTER && args.length === 1 && args[0].type === "Identifier"
            && args[0].name === ps[0] && ps.length === 1;
          if (!ok) bad(n, fname, `${RECORDER} called outside ${EMITTER}(v) -> ${RECORDER}(v)`);
          args.forEach((a) => expr(a, sc));
          return N;
        }
        if (fns.has(nm)) { // W1
          const callee = fns.get(nm);
          const cps = params(callee);
          if (args.length !== cps.length) bad(n, fname, `${nm} called with ${args.length} arguments, it takes ${cps.length}`);
          args.forEach((a, i) => {
            const v = expr(a, sc);
            if (nonfloat.has(cps[i]) && tainted(v)) bad(a, fname, `a float path passed as ${nm}'s non-float parameter ${cps[i]}`);
            if (nm.startsWith("_sj_emit") && /^\d+$/.test(nm.slice(8)) && i === 1 && !showArity) {
              bad(a, fname, `${nm} reached outside its _sj_show`);
            }
          });
          return N;
        }
        if (nm === "__pyExcEnter" || nm === CATCH_LEAVE) { // W7: the same exception object (tainted again)
          if (!isCatchParam1(args)) bad(n, fname, `${nm} of anything but the caught exception`);
          return T;
        }
        if (READERS.has(nm)) { args.forEach((a) => expr(a, sc)); return N; } // W2
        if (PASSTHROUGH.has(nm)) { // W2
          let v = N;
          args.forEach((a) => { if (tainted(expr(a, sc))) v = T; });
          return v;
        }
        if (nm === "pyAppend$1" && args.length === 2 && args[0].type === "Identifier" && args[0].name === "anc"
            && lookup(sc, "anc") === N) { // W8
          const v = expr(args[1], sc);
          if (v === T) bad(args[1], fname, "a float path pushed on the ancestor stack (only a narrowed container)");
          return N;
        }
        if (nm in ALIASES) { args.forEach((a) => expr(a, sc)); return T; }
      }
      if (cal.type === "MemberExpression" && !cal.computed && cal.object.type === "Identifier"
          && cal.object.name === "Object" && cal.property.name === "is") { // W2
        args.forEach((a) => expr(a, sc));
        return N;
      }
      // any other callee: every argument must be clean
      const cv = expr(cal, sc);
      args.forEach((a) => { if (tainted(expr(a, sc))) bad(a, fname, "a float path passed to a callee outside the whitelist"); });
      if (tainted(cv)) bad(n, fname, "a call of a float path");
      return N;
    }

    function narrowedIn(test) {
      // `pyBool(__pyIsInstance(<id>, <container types>))`: the id is a container in the consequent
      if (!(test.type === "CallExpression" && test.callee.type === "Identifier" && test.callee.name === "pyBool"
            && test.arguments.length === 1)) return null;
      const t = test.arguments[0];
      if (!(t.type === "CallExpression" && t.callee.type === "Identifier" && t.callee.name === "__pyIsInstance"
            && t.arguments.length === 2 && t.arguments[0].type === "Identifier")) return null;
      const ty = t.arguments[1];
      const names = ty.type === "ArrayExpression" ? ty.elements : [ty];
      const ok = names.every((e) => (e.type === "Literal" && CONTAINER_TYPES.has(e.value))
        || (e.type === "Identifier" && CONTAINER_TYPES.has(e.name)));
      return ok ? t.arguments[0].name : null;
    }

    function stmt(n, sc, inFn) {
      switch (n.type) {
        case "BlockStatement": block(n, { vars: new Map(), up: sc }, inFn); return;
        case "ExpressionStatement": expr(n.expression, sc); return;
        case "VariableDeclaration":
          for (const d of n.declarations) {
            if (d.id.type !== "Identifier") {
              // the codegen's `for (const [qn, tp] of pyForIter(<clean>))`: allowed only over a clean value
              if (d.init) bad(d, fname, "a destructuring declaration");
              continue;
            }
            if (!d.init) { sc.vars.set(d.id.name, N); continue; }
            const v = expr(d.init, sc);
            if (excLocals.has(d.id.name) && d.init.type === "Identifier" && d.init.name === "__UNBOUND") {
              sc.vars.set(d.id.name, T); continue;
            }
            if (tainted(v)) bad(d, fname, "a binding of a float path (no intermediate binding)");
            sc.vars.set(d.id.name, N);
          }
          return;
        case "ReturnStatement":
          if (n.argument && tainted(expr(n.argument, sc))) bad(n, fname, "an observer function returning a float path");
          return;
        case "IfStatement": {
          expr(n.test, sc);
          const id = narrowedIn(n.test);
          const inner = { vars: new Map(), up: sc };
          if (id && tainted(lookup(sc, id))) inner.vars.set(id, C);
          stmt(n.consequent, inner, inFn);
          if (n.alternate) stmt(n.alternate, sc, inFn);
          return;
        }
        case "ForOfStatement": {
          const it = n.right;
          let v;
          if (it.type === "CallExpression" && it.callee.type === "Identifier" && it.callee.name === "pyForIter"
              && it.arguments.length === 1) {
            v = tainted(expr(it.arguments[0], sc)) ? T : N; // W4
          } else if (it.type === "Identifier" && it.name in EXC_TABLES && lookup(sc, it.name) === N) {
            v = N; // W9: a for-of directly over a module-level exception table (classes and field names)
          } else {
            v = expr(it, sc);
            if (tainted(v)) bad(it, fname, "a for-of over a float path outside pyForIter");
            v = T;
          }
          const inner = { vars: new Map(), up: sc };
          const left = n.left.type === "VariableDeclaration" ? n.left.declarations[0].id : n.left;
          if (left.type === "Identifier") {
            if (n.left.type === "VariableDeclaration") inner.vars.set(left.name, v); else setVar(sc, left.name, v);
          } else if (left.type === "ArrayPattern") {
            if (v !== N) bad(left, fname, "a destructuring loop over a float path");
            left.elements.forEach((e) => e && e.type === "Identifier" && inner.vars.set(e.name, N));
          } else bad(left, fname, "an unhandled loop target");
          stmt(n.body, inner, inFn);
          return;
        }
        case "ForStatement": case "ForInStatement": case "WhileStatement": case "DoWhileStatement":
          bad(n, fname, `${n.type} in the observer (the template iterates with for-of over pyForIter only)`);
          return;
        case "TryStatement": {
          stmt(n.block, sc, inFn);
          if (n.handler) {
            const inner = { vars: new Map(), up: sc };
            if (n.handler.param) {
              if (n.handler.param.type !== "Identifier") bad(n.handler.param, fname, "a destructuring catch");
              else inner.vars.set(n.handler.param.name, T); // W7
            }
            stmt(n.handler.body, inner, inFn);
          }
          if (n.finalizer) stmt(n.finalizer, sc, inFn);
          return;
        }
        case "ThrowStatement": {
          const a = n.argument;
          const rethrow = (a.type === "Identifier" && catchParams.has(a.name))
            || (a.type === "CallExpression" && a.callee.type === "Identifier" && a.callee.name === CATCH_LEAVE
                && isCatchParam1(a.arguments)); // W7
          if (!rethrow) {
            const v = expr(a, sc);
            if (tainted(v)) bad(n, fname, "a throw of a float path");
          }
          return;
        }
        case "EmptyStatement": return;
        case "FunctionDeclaration": bad(n, fname, "a nested function declaration"); return;
        default: bad(n, fname, `an unhandled statement form ${n.type}`);
      }
    }

    function block(b, sc, inFn) { for (const s of b.body) stmt(s, sc, inFn); }
    block(fn.body, { vars: new Map(env), up: null }, true);
  }
  return out;
}

if (isMain(import.meta.url)) {
  const src = readFileSync(process.argv[2], "utf8");
  const cfg = JSON.parse(readFileSync(process.argv[3], "utf8"));
  process.stdout.write(JSON.stringify(check(src, cfg)) + "\n");
}
