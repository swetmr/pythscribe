// The marshalling scan of the list-buffer shim: a mechanical listing, from the AST, of
//   - every operation on a CALLER value (a property read, an iteration, a call of a caller function),
//   - every memory WRITE (a member assignment or update, a call of a write intrinsic),
//   - the ownership DECISION PATH (`__pyOwnsBuffer` and every shim function it reaches),
// and the gate over them. It fails when
//   D1  the decision path reads a property of anything but a load-time module binding the caller cannot reach, or names a
//       global (a property of globalThis: user-replaceable);
//   D2  a caller-value operation of the shim under test is not one of the REFERENCE shim's (main): the same function,
//       kind, receiver and key, as many sites; in BOTH directions (caller values are read exactly as main reads them,
//       once), but for the stated exemptions (`D2_EXEMPT`: an operation main performs that is not a read of a caller
//       value, or a read that moved into a helper with the same count), printed with their reason;
//   D3  the decision path writes memory;
//   D4  the ownership state (`bufs`, the registry) is tested outside the decision path, other than by the plumbing that
//       creates and records it (listed in the output);
//   D5  a caller-value operation is REACHED more often than in main: per operation, the number of static call paths
//       from the exported entries to the function holding it (each call site of a module function, or a reference to
//       one passed as a value, is one edge; a recursive edge is cut), times its sites, exceeds main's. D2 counts the
//       sites of an operation; D5 counts how many times a call can reach them (a duplicated call of a function that
//       reads a caller value is the same site, read twice).
//
// Caller values are found by taint, never by a list: the caller-supplied parameters of the exported entries (`call`'s
// `fn`, `paramTypes`, `argsIn`, `opts`; `effectiveReadBack`'s `fn`, `paramTypes`, `opts`) are caller values, and so is
// every binding assigned from one (a property read of it, an element, a closure's result, a parameter some call site
// passes one, a function's return), to a fixpoint over the whole module. A shim-made container (an array or object
// literal, an array the shim pushes to) HOLDING caller values is tracked apart: an element or property read from it is
// a caller value, the read itself is the shim's own (its `length`, its slots). `kernel` is not a root: it is the
// record the shim's own `instantiate` made (its module, instance, exports and parsed `pyths.abi` rows). A captured intrinsic's result is a caller value only when it hands back a part of its
// argument (`TAINT_PASSING`: a buffer from a view's slot, a descriptor, a key list).
//
// Usage: node --expose-internals n645c_marshal_scan.mjs --head <shim.mjs> --ref <main shim.mjs> [--json <out>]
// Exit 0: every rule holds; 1: a violation (each printed); 2: usage / parse error.
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const acorn = require("internal/deps/acorn/acorn/dist/acorn");

const ENTRIES = { call: ["fn", "paramTypes", "argsIn", "opts"], effectiveReadBack: ["fn", "paramTypes", "opts"] };
const AUTHORITY = "__pyOwnsBuffer";
// captured intrinsics whose result is a part of their (caller) argument
const TAINT_PASSING = new Set(["__pyTABuffer", "__pyDVBuffer", "__pyViewBuffer", "__pyGOPD", "__pyOwnValue",
  "__pyRApply", "__pyMemBuffer0", "__pyMemBuffer", "__pyWMGet"]);
// captured write intrinsics (memory) and method names that write a view
const WRITE_CALLS = new Set(["__pyTASet", "__pyDVSetI32", "__pyGSet"]);
const WRITE_METHODS = new Set(["set", "setInt8", "setUint8", "setInt16", "setUint16", "setInt32", "setUint32", "setFloat32",
  "setFloat64", "setBigInt64", "setBigUint64", "fill", "copyWithin", "store", "compareExchange", "exchange", "add", "sub",
  "and", "or", "xor"]);
// the ownership state and the functions that create / record it (D4's plumbing)
const STATE_NAMES = new Set(["bufs", "live", "live0", "__pyMemReg", "__pySharedMem", "__pyProbeView", "__pyProbeBuf"]);
// reflective operations that run a Proxy's trap (or an accessor) on their argument: an operation ON a caller value
const REFLECT_CALLS = new Set(["__pyGOPD", "__pyOwnKeys", "__pyHasOwn", "__pyGetProto", "__pyRApply", "__pyRGet", "__pyDefine",
  "__pyIsExtensible", "__pyOwnValue"]);
const REFLECT_NS = new Set(["Reflect", "Object"]);
// a BRAND check: a captured slot getter that throws on anything but a genuine object of its class (a Proxy included).
// `try { ... BRAND(x) ... } catch (e) { return ...; }` makes `x` genuine for the rest of the function: a reflective
// operation on it afterwards runs no trap (listed as kind "genuine", outside D2).
const BRANDS = new Set(["__pySABLen", "__pyABLen", "__pyTABuffer", "__pyDVBuffer", "__pyBufLength"]);
// a value read from a view's internal [[ViewedArrayBuffer]] slot is a genuine buffer (or undefined). A PARAMETER is genuine
// when EVERY call site of its function passes, at its position, a const bound to one of these calls or a binding the
// caller branded (the pattern above) before the call: a reflective operation on it is then kind "genuine" too.
const SLOT_CALLS = new Set(["__pyTABuffer", "__pyDVBuffer", "__pyViewBuffer"]);
const ITERABLE_CTORS = new Set(["Set", "Map", "WeakSet", "WeakMap", "__pySet", "__PyReadBackSet", "__pyWS", "__pyWM", "Array"]);

function parse(file) {
  const src = readFileSync(file, "utf8");
  return { src, ast: acorn.parse(src, { ecmaVersion: "latest", sourceType: "module", locations: true }) };
}
const isNode = (x) => x !== null && typeof x === "object" && typeof x.type === "string";
function children(n) {
  const out = [];
  for (const k of Object.keys(n)) {
    if (k === "loc" || k === "start" || k === "end") continue;
    const v = n[k];
    if (Array.isArray(v)) { for (const x of v) if (isNode(x)) out.push(x); } else if (isNode(v)) out.push(v);
  }
  return out;
}
function walk(n, f, parent = null, anc = []) {
  if (f(n, parent, anc) === false) return;
  anc.push(n);
  for (const c of children(n)) walk(c, f, n, anc);
  anc.pop();
}
const FN_TYPES = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"]);
function patternNames(p, out = []) {
  if (!p) return out;
  if (p.type === "Identifier") out.push(p.name);
  else if (p.type === "ObjectPattern") for (const q of p.properties) patternNames(q.type === "RestElement" ? q.argument : q.value, out);
  else if (p.type === "ArrayPattern") for (const q of p.elements) patternNames(q, out);
  else if (p.type === "RestElement") patternNames(p.argument, out);
  else if (p.type === "AssignmentPattern") patternNames(p.left, out);
  return out;
}

// ---- the module's units: each top-level function (with every closure inside it) and the module's top-level code
function units(ast) {
  const fns = new Map(); // name -> {name, node, params}
  const moduleBindings = new Map(); // name -> "const" | "let" | "function" | "class" | "import"
  for (let st of ast.body) {
    if (st.type === "ExportNamedDeclaration" && st.declaration) st = st.declaration;
    if (st.type === "FunctionDeclaration") { fns.set(st.id.name, { name: st.id.name, node: st, params: st.params }); moduleBindings.set(st.id.name, "function"); }
    else if (st.type === "ClassDeclaration") moduleBindings.set(st.id.name, "class");
    else if (st.type === "VariableDeclaration") {
      for (const d of st.declarations) {
        for (const nm of patternNames(d.id)) moduleBindings.set(nm, st.kind);
        if (d.id.type === "Identifier" && d.init && FN_TYPES.has(d.init.type)) fns.set(d.id.name, { name: d.id.name, node: d.init, params: d.init.params });
      }
    } else if (st.type === "ImportDeclaration") for (const s of st.specifiers) moduleBindings.set(s.local.name, "import");
  }
  return { fns, moduleBindings };
}

function srcOf(src, n) { return src.slice(n.start, n.end); }
// a receiver's text with every computed index replaced by `[]` (an element of a caller value is one receiver)
function recvText(src, n) {
  if (n.type === "MemberExpression") return recvText(src, n.object) + (n.computed ? "[]" : "." + n.property.name);
  if (n.type === "CallExpression") return recvText(src, n.callee) + "()";
  if (n.type === "Identifier" || n.type === "ThisExpression") return srcOf(src, n);
  return "<" + n.type + ">";
}
function keyText(src, m) {
  if (!m.computed) return m.property.name;
  const p = m.property;
  if (p.type === "Literal" && typeof p.value === "string") return p.value;
  if (p.type === "MemberExpression" && !p.computed && p.object.type === "Identifier" && p.object.name === "Symbol") return "@@" + p.property.name;
  return "[]";
}

// ---- taint
function analyse(file) {
  const { src, ast } = parse(file);
  const { fns, moduleBindings } = units(ast);
  const U = (u, nm) => u + "::" + nm;
  // the unit a binding name resolves to: a local of the unit (declared anywhere in it, closures included), else module
  const localsOf = new Map();
  for (const [name, f] of fns) {
    const ls = new Set();
    walk(f.node, (n) => {
      if (FN_TYPES.has(n.type)) for (const p of n.params) for (const nm of patternNames(p)) ls.add(nm);
      if (n.type === "VariableDeclarator") for (const nm of patternNames(n.id)) ls.add(nm);
      if (n.type === "CatchClause" && n.param) for (const nm of patternNames(n.param)) ls.add(nm);
      if (n.type === "FunctionDeclaration" && n !== f.node) ls.add(n.id.name);
    });
    localsOf.set(name, ls);
  }
  const isLocal = (u, nm) => localsOf.get(u)?.has(nm);
  // the closures declared inside each unit, by name (their parameters are locals of the unit)
  const closures = new Map();
  for (const [name, f] of fns) {
    const m = new Map();
    walk(f.node, (n) => {
      if (n !== f.node && n.type === "FunctionDeclaration") m.set(n.id.name, n);
      if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.init && FN_TYPES.has(n.init.type)) m.set(n.id.name, n.init);
    });
    closures.set(name, m);
  }
  // kinds: "v" a caller value; "e" a shim-made container holding caller values. T: key -> kind ("v" wins)
  const K = new Map();
  const T = { has: (k) => K.get(k) === "v" };
  const kindOf = (u, nm) => (isLocal(u, nm) ? K.get(U(u, nm)) : K.get(U("<module>", nm))) || false;
  const fnBodyReads = (u, f) => { let r = false; walk(f, (m) => { if (m.type === "Identifier" && kindOf(u, m.name)) r = true; }); return r; };
  // the kind of an expression's value
  const kind = (u, n) => {
    if (!n) return false;
    switch (n.type) {
      case "Identifier": return kindOf(u, n.name);
      case "MemberExpression": {
        const k = kind(u, n.object);
        if (k === "v") return "v";
        if (k !== "e") return false;
        if (n.computed) { const b = propBase(u, n.object); return b !== null && isLit.has(b + "[]") ? "e" : "v"; }
        if (n.property.name === "length") return false;
        // a property of a shim object literal: the kind its own writes gave it (none: the shim's own datum)
        const base = propBase(u, n.object);
        return base === null ? "v" : K.get(base + "." + n.property.name) || false;
      }
      case "ChainExpression": return kind(u, n.expression);
      case "CallExpression": case "NewExpression": {
        const c = n.callee;
        const cbReads = n.arguments.some((a) => FN_TYPES.has(a.type) && fnBodyReads(u, a));
        if (c.type === "Identifier") {
          if (isLocal(u, c.name)) return K.has(U(u, c.name + "()")) ? "v" : kindOf(u, c.name) === "v" ? "v" : false;
          if (fns.has(c.name)) return fnRet.get(c.name) || false;
          if (TAINT_PASSING.has(c.name)) return n.arguments.some((a) => kind(u, a)) ? "v" : false;
          if (c.name === "__pySetToArray") return n.arguments.some((a) => kind(u, a)) ? "e" : false;
          return false; // a captured intrinsic: a primitive or a shim-made object
        }
        const ck = kind(u, c);
        if (ck === "v") return "v"; // a method of a caller value, or a caller function
        if (c.type === "MemberExpression" && kind(u, c.object) === "e") return "e"; // a container's method (`map`, `slice`)
        return cbReads ? "e" : false; // a shim array mapped through a closure that reads caller values
      }
      case "ConditionalExpression": return kind(u, n.consequent) || kind(u, n.alternate);
      case "LogicalExpression": { const l = kind(u, n.left), r = kind(u, n.right); return l === "v" || r === "v" ? "v" : l || r; }
      case "SequenceExpression": return kind(u, n.expressions[n.expressions.length - 1]);
      case "AssignmentExpression": return kind(u, n.right);
      case "ArrayExpression": return n.elements.some((e) => e && kind(u, e.type === "SpreadElement" ? e.argument : e)) ? "e" : false;
      case "ObjectExpression": return n.properties.some((p) => p.type === "SpreadElement" ? kind(u, p.argument) : kind(u, p.value)) ? "e" : false;
      case "SpreadElement": return kind(u, n.argument);
      case "AwaitExpression": return kind(u, n.argument);
      default: return false;
    }
  };
  const tainted = (u, n) => kind(u, n) === "v";
  // the key of a shim object literal reached as `o` or `o.p` (per-property kinds), or null
  const isLit = new Set();
  const propBase = (u, o) => {
    if (o.type === "Identifier") { const key = isLocal(u, o.name) ? U(u, o.name) : U("<module>", o.name); return isLit.has(key) ? key : null; }
    if (o.type === "MemberExpression" && !o.computed) { const b = propBase(u, o.object); return b === null ? null : isLit.has(b + "." + o.property.name) ? b + "." + o.property.name : null; }
    if (o.type === "MemberExpression" && o.computed) { const b = propBase(u, o.object); return b !== null && isLit.has(b + "[]") ? b + "[]" : null; }
    return null;
  };
  const keyOf = (u, nm) => (isLocal(u, nm) ? U(u, nm) : U("<module>", nm));
  // `to` now names what `from` names: its per-property kinds go with it
  const copyLit = (from, to) => {
    if (!isLit.has(to)) { isLit.add(to); changed = true; }
    for (const key of [...isLit]) if (key.startsWith(from + ".") || key.startsWith(from + "[]")) { const t = to + key.slice(from.length); if (!isLit.has(t)) { isLit.add(t); changed = true; } }
    for (const [key, kk] of [...K]) if (key.startsWith(from + ".") || key.startsWith(from + "[]")) markK(to + key.slice(from.length), kk);
  };
  // a shim-made object pushed onto a shim container: the container's elements are literal frames
  const pushed = (u, arrNode, x) => {
    if (arrNode.type !== "Identifier" || kindOf(u, arrNode.name) === "v") return;
    const base = keyOf(u, arrNode.name);
    if (x.type === "ObjectExpression") { if (!isLit.has(base)) { isLit.add(base); changed = true; } litProps(u, base + "[]", x); if (kind(u, x)) bind(u, arrNode.name, "e"); }
  };
  const litProps = (u, key, obj) => {
    isLit.add(key);
    for (const p of obj.properties) {
      if (p.type !== "Property" || p.computed) continue;
      const pk = key + "." + (p.key.name ?? p.key.value);
      if (p.value.type === "ObjectExpression") litProps(u, pk, p.value);
      const k = kind(u, p.value);
      if (k) markK(pk, k);
    }
  };
  let changed = true, rounds = 0;
  const markK = (key, k) => { if (!k) return; const old = K.get(key); if (old === "v" || old === k) return; K.set(key, k); changed = true; };
  const bind = (u, nm, k) => markK(isLocal(u, nm) ? U(u, nm) : U("<module>", nm), k);
  for (const e of Object.keys(ENTRIES)) for (const nm of ENTRIES[e]) K.set(U(e, nm), "v");
  const fnRet = new Map();
  while (changed && rounds++ < 100) {
    changed = false;
    for (const [u, f] of fns) {
      walk(f.node, (n) => {
        if (n.type === "VariableDeclarator" && n.init && n.init.type === "ObjectExpression" && n.id.type === "Identifier") litProps(u, isLocal(u, n.id.name) ? U(u, n.id.name) : U("<module>", n.id.name), n.init);
        if (n.type === "VariableDeclarator" && n.init && n.id.type === "Identifier" && n.init.type !== "ObjectExpression") { const b = propBase(u, n.init); if (b !== null) copyLit(b, keyOf(u, n.id.name)); }
        if (n.type === "CallExpression" && n.callee.type === "Identifier" && n.callee.name === "__pyPush" && n.arguments[1]) pushed(u, n.arguments[0], n.arguments[1]);
        if (n.type === "CallExpression" && n.callee.type === "Identifier" && n.callee.name === "__pyDefine" && n.arguments[2] && n.arguments[2].type === "ObjectExpression") {
          const vp = n.arguments[2].properties.find((p) => p.type === "Property" && !p.computed && p.key.name === "value");
          if (vp) pushed(u, n.arguments[0], vp.value);
        }
        if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed && n.callee.property.name === "push" && n.arguments[0]) pushed(u, n.callee.object, n.arguments[0]);
        if (n.type === "VariableDeclarator" && n.init) { const k = kind(u, n.init); if (k) for (const nm of patternNames(n.id)) bind(u, nm, n.id.type === "Identifier" ? k : "v"); }
        if (n.type === "VariableDeclarator" && n.init && FN_TYPES.has(n.init.type) && n.id.type === "Identifier" && fnBodyReads(u, n.init)) markK(U(u, n.id.name + "()"), "v");
        if (n.type === "AssignmentExpression") {
          const k = kind(u, n.right);
          if (k && n.left.type === "Identifier") bind(u, n.left.name, k);
          else if (k && n.left.type === "MemberExpression" && !n.left.computed && propBase(u, n.left.object) !== null) { markK(propBase(u, n.left.object) + "." + n.left.property.name, k); bind(u, n.left.object.type === "Identifier" ? n.left.object.name : "", "e"); }
          else if (k && n.left.type === "MemberExpression") { let o = n.left.object; while (o.type === "MemberExpression") o = o.object; if (o.type === "Identifier" && !kindOf(u, o.name)) bind(u, o.name, "e"); }
        }
        if (n.type === "ForOfStatement") { const k = kind(u, n.right); if (k) for (const nm of patternNames(n.left.type === "VariableDeclaration" ? n.left.declarations[0].id : n.left)) bind(u, nm, "v"); }
        if (n.type === "CallExpression" && n.callee.type === "Identifier") {
          const c = n.callee.name;
          if ((c === "__pyPush" || c === "__pySetAdd" || c === "__pyWMSet" || c === "__pyDefine") && n.arguments.slice(1).some((a) => kind(u, a)) && n.arguments[0].type === "Identifier" && !kindOf(u, n.arguments[0].name)) bind(u, n.arguments[0].name, "e");
          const cl = isLocal(u, c) ? closures.get(u).get(c) : undefined;
          if (cl) cl.params.forEach((p, i) => { const k = n.arguments[i] && kind(u, n.arguments[i]); if (k) for (const nm of patternNames(p)) bind(u, nm, p.type === "Identifier" ? k : "v"); });
          if (fns.has(c) && !isLocal(u, c)) fns.get(c).params.forEach((p, i) => {
            const a = n.arguments[i];
            const k = a && kind(u, a);
            if (k) for (const nm of patternNames(p)) markK(U(c, nm), p.type === "Identifier" ? k : "v");
            // a shim object literal handed on: its per-property kinds go with it
            const base = a && p.type === "Identifier" ? propBase(u, a) : null;
            if (base !== null) {
              const to = U(c, p.name);
              if (!isLit.has(to)) { isLit.add(to); changed = true; }
              for (const [key, kk] of [...K]) if (key.startsWith(base + ".")) markK(to + key.slice(base.length), kk);
              for (const key of [...isLit]) if (key.startsWith(base + ".") && !isLit.has(to + key.slice(base.length))) { isLit.add(to + key.slice(base.length)); changed = true; }
            }
          });
        }
        // a closure's parameters, where it is handed to a container's / caller value's method (`xs.map((x) => ...)`)
        if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && kind(u, n.callee.object)) for (const a of n.arguments) if (FN_TYPES.has(a.type)) for (const p of a.params) for (const nm of patternNames(p)) bind(u, nm, "v");
        if (n.type === "ReturnStatement" && n.argument) { const k = kind(u, n.argument); if (k && fnRet.get(u) !== "v" && fnRet.get(u) !== k) { fnRet.set(u, k); changed = true; } }
        if (n === f.node && n.type === "ArrowFunctionExpression" && n.expression) { const k = kind(u, n.body); if (k && fnRet.get(u) !== "v" && fnRet.get(u) !== k) { fnRet.set(u, k); changed = true; } }
      });
    }
  }

  // ---- genuine parameters (see SLOT_CALLS)
  const brandedIn = (f) => {
    const m = new Map();
    walk(f.node, (n) => {
      if (n.type !== "TryStatement" || !n.handler) return;
      const h = n.handler.body.body;
      if (!(h.length === 1 && h[0].type === "ReturnStatement")) return;
      walk(n.block, (q) => { if (q.type === "CallExpression" && q.callee.type === "Identifier" && BRANDS.has(q.callee.name) && q.arguments[0] && q.arguments[0].type === "Identifier") m.set(q.arguments[0].name, n.end); });
    });
    return m;
  };
  const slotConsts = (f) => {
    const m = new Set();
    walk(f.node, (n) => {
      if (n.type !== "VariableDeclaration" || n.kind !== "const") return;
      for (const d of n.declarations) if (d.id.type === "Identifier" && d.init && d.init.type === "CallExpression" && d.init.callee.type === "Identifier" && SLOT_CALLS.has(d.init.callee.name)) m.add(d.id.name);
    });
    return m;
  };
  const genuineParams = new Map();
  for (const [F, f] of fns) {
    f.params.forEach((pp, i) => {
      if (pp.type !== "Identifier") return;
      let sites = 0, ok = true;
      for (const [u, g] of fns) {
        const br = brandedIn(g), sc = slotConsts(g);
        walk(g.node, (n) => {
          if (n.type !== "CallExpression" || n.callee.type !== "Identifier" || n.callee.name !== F || isLocal(u, F)) return;
          sites++;
          const a = n.arguments[i];
          if (!(a && a.type === "Identifier" && (sc.has(a.name) || (br.has(a.name) && n.start > br.get(a.name))))) ok = false;
        });
        // a reference to F handed on as a value: its call sites are unknown
        walk(g.node, (n, parent) => { if (n.type === "Identifier" && n.name === F && !isLocal(u, F) && !(parent && parent.type === "CallExpression" && parent.callee === n) && n !== f.node.id) ok = false; });
      }
      if (sites > 0 && ok) { if (!genuineParams.has(F)) genuineParams.set(F, new Set()); genuineParams.get(F).add(pp.name); }
    });
  }
  // ---- the decision path: the authority and every shim function it reaches
  const decision = new Set();
  const stack = [AUTHORITY];
  while (stack.length) {
    const u = stack.pop();
    if (decision.has(u) || !fns.has(u)) continue;
    decision.add(u);
    walk(fns.get(u).node, (n) => { if (n.type === "CallExpression" && n.callee.type === "Identifier" && fns.has(n.callee.name) && !isLocal(u, n.callee.name)) stack.push(n.callee.name); });
  }
  // module-level lets assigned inside the decision path (its own cache), and module consts: the bindings D1 admits
  const ops = [], writes = [], violations = [], plumbing = [];
  const line = (n) => n.loc.start.line;
  for (const [u, f] of fns) {
    const inDecision = decision.has(u);
    const genuine = new Map(); // name -> source offset from which it is branded
    walk(f.node, (n) => {
      if (n.type !== "TryStatement" || !n.handler) return;
      const h = n.handler.body.body;
      if (!(h.length === 1 && h[0].type === "ReturnStatement")) return;
      walk(n.block, (m) => {
        if (m.type === "CallExpression" && m.callee.type === "Identifier" && BRANDS.has(m.callee.name) && m.arguments[0] && m.arguments[0].type === "Identifier") genuine.set(m.arguments[0].name, n.end);
      });
    });
    walk(f.node, (n, parent, anc) => {
      // caller-value operations
      if (n.type === "MemberExpression" && tainted(u, n.object)) {
        const isWriteTarget = parent && ((parent.type === "AssignmentExpression" && parent.left === n) || (parent.type === "UpdateExpression" && parent.argument === n));
        ops.push({ fn: u, kind: isWriteTarget ? "set" : "get", recv: recvText(src, n.object), key: keyText(src, n), line: line(n), text: srcOf(src, n) });
      }
      if (n.type === "SpreadElement" && tainted(u, n.argument)) ops.push({ fn: u, kind: "iterate", recv: recvText(src, n.argument), key: "@@iterator", line: line(n), text: srcOf(src, n) });
      if (n.type === "ForOfStatement" && tainted(u, n.right)) ops.push({ fn: u, kind: "iterate", recv: recvText(src, n.right), key: "@@iterator", line: line(n), text: "for...of " + srcOf(src, n.right) });
      if (n.type === "NewExpression" && n.callee.type === "Identifier" && ITERABLE_CTORS.has(n.callee.name) && n.arguments[0] && n.arguments[0].type === "Identifier" && tainted(u, n.arguments[0])) {
        ops.push({ fn: u, kind: "iterate", recv: recvText(src, n.arguments[0]), key: "@@iterator", line: line(n), text: srcOf(src, n) });
      }
      if ((n.type === "CallExpression" || n.type === "NewExpression") && n.callee.type === "Identifier" && isLocal(u, n.callee.name) && kindOf(u, n.callee.name) === "v") {
        ops.push({ fn: u, kind: "call", recv: n.callee.name, key: "()", line: line(n), text: srcOf(src, n).slice(0, 80) });
      }
      if (n.type === "CallExpression" && n.arguments[0] && tainted(u, n.arguments[0]) &&
          ((n.callee.type === "Identifier" && REFLECT_CALLS.has(n.callee.name) && !isLocal(u, n.callee.name)) ||
           (n.callee.type === "MemberExpression" && !n.callee.computed && n.callee.object.type === "Identifier" && REFLECT_NS.has(n.callee.object.name)))) {
        const nm = n.callee.type === "Identifier" ? n.callee.name : srcOf(src, n.callee);
        const a0 = n.arguments[0];
        const g = a0.type === "Identifier" && ((genuine.has(a0.name) && n.start > genuine.get(a0.name)) || (genuineParams.get(u)?.has(a0.name) ?? false));
        ops.push({ fn: u, kind: g ? "genuine" : "reflect", recv: recvText(src, n.arguments[0]), key: nm, line: line(n), text: srcOf(src, n).slice(0, 90) });
      }
      // memory writes
      let w = null;
      if (n.type === "AssignmentExpression" && n.left.type === "MemberExpression") w = srcOf(src, n.left) + " =";
      if (n.type === "UpdateExpression" && n.argument.type === "MemberExpression") w = srcOf(src, n.argument) + n.operator;
      if (n.type === "CallExpression" && n.callee.type === "Identifier" && (WRITE_CALLS.has(n.callee.name) || (n.callee.name.startsWith("__pyAt") && !n.callee.name.startsWith("__pyAtLoad")))) w = n.callee.name + "(...)";
      if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed && (WRITE_METHODS.has(n.callee.property.name) && !/^(__pyWS|__pySet|__pyWM|seen|s|out)$/.test(n.callee.object.name || "") || (n.callee.object.type === "Identifier" && n.callee.object.name === "Atomics"))) w = srcOf(src, n.callee) + "(...)";
      if (w !== null) {
        writes.push({ fn: u, line: line(n), text: w, decision: inDecision });
        if (inDecision) violations.push({ rule: "D3", fn: u, line: line(n), text: `the decision path writes: ${w}` });
      }
      if (inDecision) {
        // D1: a property read of anything but a module binding the caller cannot reach; a global name
        if (n.type === "MemberExpression") {
          const o = n.object;
          const okObj = o.type === "Identifier" && !isLocal(u, o.name) && moduleBindings.has(o.name) && !T.has(U("<module>", o.name));
          if (!okObj) violations.push({ rule: "D1", fn: u, line: line(n), text: `the decision path reads a property: ${srcOf(src, n)}` });
        }
        if (n.type === "Identifier" && !(parent && parent.type === "MemberExpression" && parent.property === n && !parent.computed) &&
            !(parent && parent.type === "Property" && parent.key === n) && !isLocal(u, n.name) && !moduleBindings.has(n.name) && n.name !== "undefined") {
          violations.push({ rule: "D1", fn: u, line: line(n), text: `the decision path names a global: ${n.name}` });
        }
      } else if (n.type === "Identifier" && STATE_NAMES.has(n.name) && parent && !(parent.type === "MemberExpression" && parent.property === n && !parent.computed)) {
        // D4: the ownership state tested outside the authority (a comparison, a WeakSet test, a property read of it)
        const tested = (parent.type === "BinaryExpression" && /^[!=]==?$/.test(parent.operator)) ||
          (parent.type === "CallExpression" && parent.callee.type === "Identifier" && parent.callee.name === "__pyWSHas") ||
          (parent.type === "MemberExpression" && parent.object === n && n.name !== "__pyMemReg");
        // not a decision: a presence test (`bufs !== undefined`), or the guard of a recording (`if (lb !== live0) __pyWSAdd(bufs, lb)`)
        const other = parent.type === "BinaryExpression" ? (parent.left === n ? parent.right : parent.left) : null;
        const presence = other !== null && ((other.type === "Identifier" && other.name === "undefined") || (other.type === "Literal" && other.value === null) ||
          (other.type === "UnaryExpression" && other.operator === "void"));
        const ifs = anc.length >= 2 ? anc[anc.length - 2] : null;
        const recording = other !== null && ifs && ifs.type === "IfStatement" && ifs.test === parent &&
          ifs.consequent.type === "ExpressionStatement" && ifs.consequent.expression.type === "CallExpression" &&
          ifs.consequent.expression.callee.type === "Identifier" && ifs.consequent.expression.callee.name === "__pyWSAdd";
        if (tested && !presence && !recording) violations.push({ rule: "D4", fn: u, line: line(n), text: `the ownership state is tested outside the authority: ${srcOf(src, parent).slice(0, 100)}` });
        else plumbing.push({ fn: u, line: line(n), name: n.name, text: srcOf(src, parent).slice(0, 100) });
      }
    });
  }
  // ---- the static call graph: per unit, the module functions it calls (or hands on as a value), with multiplicity
  const edges = new Map();
  for (const [u, f] of fns) {
    const m = new Map();
    walk(f.node, (n, parent) => {
      if (n.type !== "Identifier" || n === f.node.id || !fns.has(n.name) || isLocal(u, n.name)) return;
      if (parent && parent.type === "MemberExpression" && parent.property === n && !parent.computed) return;
      if (parent && parent.type === "Property" && parent.key === n) return;
      m.set(n.name, (m.get(n.name) || 0) + 1);
    });
    edges.set(u, m);
  }
  const callers = new Map();
  for (const [u, m] of edges) for (const [c, k] of m) { if (!callers.has(c)) callers.set(c, []); callers.get(c).push([u, k]); }
  const pathMemo = new Map();
  const paths = (fnName, onStack = new Set()) => {
    if (ENTRIES[fnName]) return 1;
    if (pathMemo.has(fnName)) return pathMemo.get(fnName);
    if (onStack.has(fnName)) return 0;
    onStack.add(fnName);
    let t = 0;
    for (const [u, k] of callers.get(fnName) || []) t += k * paths(u, onStack);
    onStack.delete(fnName);
    pathMemo.set(fnName, t);
    return t;
  };
  for (const o of ops) o.paths = paths(o.fn);
  if (process.env.N645C_SCAN_DEBUG) for (const [k, v] of K) if (k.startsWith(process.env.N645C_SCAN_DEBUG)) console.error("K", k, v);
  const ranges = [...fns].map(([nm, f]) => [nm, f.node.loc.start.line, f.node.loc.end.line]);
  return { file, ops, writes, violations, decision: [...decision].sort(), plumbing, ranges };
}

// ---- the intrinsics a shim names (the generated rows' "intrinsic replaced" axis): every member chain rooted at a global
// binding, `Object.getOwnPropertyDescriptor(<chain>, "<key>")` as `<chain>.<key>`, the prototypes named through
// `Object.getPrototypeOf(...)`, and every global binding named bare
const HIDDEN = [[/^Object\.getPrototypeOf\(Int8Array\.prototype\)$/, "%TypedArray%.prototype"], [/^Object\.getPrototypeOf\(Int8Array\)$/, "%TypedArray%"],
  [/^Object\.getPrototypeOf\(new Set\(\)\.values\(\)\)$/, "%SetIteratorPrototype%"]];
function intrinsics(file) {
  const { src, ast } = parse(file);
  const { moduleBindings } = units(ast);
  const locals = new Set();
  walk(ast, (n) => {
    if (FN_TYPES.has(n.type)) for (const p of n.params) for (const nm of patternNames(p)) locals.add(nm);
    if (n.type === "VariableDeclarator") for (const nm of patternNames(n.id)) locals.add(nm);
    if (n.type === "CatchClause" && n.param) for (const nm of patternNames(n.param)) locals.add(nm);
    if (n.type === "ClassDeclaration" || n.type === "ClassExpression") { if (n.id) locals.add(n.id.name); }
    if (n.type === "FunctionDeclaration") locals.add(n.id.name);
  });
  const isGlobal = (nm) => !moduleBindings.has(nm) && !locals.has(nm) && nm !== "undefined" && nm !== "arguments";
  const out = new Set();
  const chain = (n) => {
    if (n.type === "Identifier") return isGlobal(n.name) ? n.name : null;
    if (n.type === "CallExpression") { const t = srcOf(src, n); for (const [re, nm] of HIDDEN) if (re.test(t)) return nm; return null; }
    if (n.type !== "MemberExpression") return null;
    const b = chain(n.object);
    if (b === null) return null;
    const k = keyText(src, n);
    return k === "[]" ? null : b + "." + k;
  };
  walk(ast, (n, parent) => {
    if (n.type === "MemberExpression" && !(parent && parent.type === "MemberExpression" && parent.object === n)) {
      // the longest chain, and each prefix that names a property
      let m = n;
      while (m.type === "MemberExpression") { const c = chain(m); if (c !== null && c.includes(".")) out.add(c); m = m.object; }
    }
    if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && srcOf(src, n.callee) === "Object.getOwnPropertyDescriptor" &&
        n.arguments[1] && n.arguments[1].type === "Literal") { const c = chain(n.arguments[0]); if (c !== null) out.add(c + "." + n.arguments[1].value); }
    if (n.type === "CallExpression") { const c = chain(n); if (c !== null) out.add(c); }
    if (n.type === "Identifier" && isGlobal(n.name) && !(parent && parent.type === "MemberExpression" && parent.property === n && !parent.computed) &&
        !(parent && parent.type === "Property" && parent.key === n) && !(parent && parent.type === "MethodDefinition")) out.add("globalThis." + n.name);
  });
  return [...out].sort();
}

// main's operations head does not perform, each with why it is not a missing caller read
const D2_EXEMPT = {
  "__pyF64ListIn|get|a|length": "the list's `length` is read by `__pyLen(a)` (op `__pyLen|get|a|length`, one read for a plain Array), as main's own `__pyLen` does",
  "call|iterate|readBack|@@iterator": "main's `for (const i of readBack)` iterates the shim's own write-back Set (built from the caller's values, not one); head iterates it through the captured Set iterator",
};
// D5: an operation key whose reads main performs at another key that D2 exempts as moved into this helper
const D5_MOVED = { "__pyLen|get|a|length": ["__pyF64ListIn|get|a|length"] };
function opKey(o) { return `${o.fn}|${o.kind}|${o.recv}|${o.key}`; }

function main() {
  const args = process.argv.slice(2);
  const get = (k) => { const i = args.indexOf(k); return i < 0 ? null : args[i + 1]; };
  if (get("--intrinsics")) { console.log(JSON.stringify(intrinsics(get("--intrinsics")))); process.exit(0); }
  const head = get("--head"), ref = get("--ref"), out = get("--json");
  if (!head || !ref) { console.error("usage: --head <shim> --ref <main shim> [--json out]"); process.exit(2); }
  let H, R;
  try { H = analyse(head); R = analyse(ref); } catch (e) { console.error("parse error: " + e.message); process.exit(2); }
  const refCount = new Map();
  const judged = (o) => o.kind !== "genuine";
  for (const o of R.ops.filter(judged)) refCount.set(opKey(o), (refCount.get(opKey(o)) || 0) + 1);
  const headCount = new Map();
  for (const o of H.ops.filter(judged)) headCount.set(opKey(o), (headCount.get(opKey(o)) || 0) + 1);
  const v = [...H.violations];
  // D5: per operation key, the sites times the call paths reaching them, head within main's
  const reach = (S) => { const m = new Map(); for (const o of S.ops.filter(judged)) m.set(opKey(o), (m.get(opKey(o)) || 0) + o.paths); return m; };
  const reachH = reach(H), reachR = reach(R);
  for (const [k, c] of reachH) {
    // a read that moved into a helper (a D2 exemption) brings main's paths to it along
    const r = (reachR.get(k) || 0) + (D5_MOVED[k] || []).reduce((a, x) => a + (reachR.get(x) || 0), 0);
    if (c > r && (refCount.get(k) || 0) >= (headCount.get(k) || 0)) {
      const site = H.ops.filter((o) => opKey(o) === k).map((o) => `${o.line}: ${o.text} (paths ${o.paths})`).join(" ; ");
      v.push({ rule: "D5", fn: k.split("|")[0], line: 0, text: `caller-value operation ${k} reached by ${c} call path(s), main ${r}: ${site}` });
    }
  }
  const exempted = [];
  for (const [k, r] of refCount) {
    const c = headCount.get(k) || 0;
    if (c >= r) continue;
    if (D2_EXEMPT[k]) { exempted.push(`${k} (main ${r}, head ${c}): ${D2_EXEMPT[k]}`); continue; }
    const site = R.ops.filter((o) => opKey(o) === k).map((o) => `${o.line}: ${o.text}`).join(" ; ");
    v.push({ rule: "D2", fn: k.split("|")[0], line: 0, text: `main's caller-value operation ${k} at ${r} site(s), head ${c}: ${site}` });
  }
  for (const [k, c] of headCount) {
    const r = refCount.get(k) || 0;
    if (c > r) {
      const site = H.ops.filter((o) => opKey(o) === k).map((o) => `${o.line}: ${o.text}`).join(" ; ");
      v.push({ rule: "D2", fn: k.split("|")[0], line: 0, text: `caller-value operation ${k} at ${c} site(s), main ${r}: ${site}` });
    }
  }
  const lines = [];
  lines.push(`N645C-SCAN head=${head} ref=${ref}`);
  lines.push(`decision path: ${H.decision.join(", ")}`);
  lines.push(`caller-value operations: head ${H.ops.length} (${headCount.size} keys), main ${R.ops.length} (${refCount.size} keys)`);
  for (const o of H.ops) lines.push(`  op  ${o.fn}:${o.line} ${o.kind} ${o.recv} ${o.key}    ${o.text.replace(/\s+/g, " ").slice(0, 90)}`);
  lines.push(`memory writes: ${H.writes.length} (decision path ${H.writes.filter((w) => w.decision).length})`);
  for (const w of H.writes) lines.push(`  w   ${w.fn}:${w.line} ${w.text.replace(/\s+/g, " ").slice(0, 100)}`);
  lines.push(`ownership-state plumbing outside the authority (created / recorded / passed, never tested): ${H.plumbing.length}`);
  for (const p of H.plumbing) lines.push(`  st  ${p.fn}:${p.line} ${p.name}    ${p.text.replace(/\s+/g, " ")}`);
  lines.push(`D2 exemptions (main's operations head does not perform, each not a caller read): ${exempted.length}`);
  for (const x of exempted) lines.push(`  ex  ${x}`);
  const by = (r) => v.filter((x) => x.rule === r).length;
  lines.push(`call paths reaching the caller-value operations: head ${[...reachH.values()].reduce((a, b) => a + b, 0)}, main ${[...reachR.values()].reduce((a, b) => a + b, 0)}`);
  lines.push(`violations: D1 ${by("D1")} D2 ${by("D2")} D3 ${by("D3")} D4 ${by("D4")} D5 ${by("D5")}`);
  for (const x of v) lines.push(`  ${x.rule} ${x.fn}:${x.line} ${x.text}`);
  lines.push(`N645C-SCAN ${v.length === 0 ? "PASS" : "FAIL"} decision-reads=${by("D1")} reads-outside-main=${by("D2")} decision-writes=${by("D3")} state-outside-authority=${by("D4")} reached-more-than-main=${by("D5")}`);
  console.log(lines.join("\n"));
  if (out) writeFileSync(out, JSON.stringify({ head: H, ref: R, violations: v }, null, 1));
  process.exit(v.length === 0 ? 0 : 1);
}
main();
