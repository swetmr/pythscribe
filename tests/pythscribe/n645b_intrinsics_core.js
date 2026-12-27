// The replaced-intrinsic witness (plain script: it runs in Node and in Chromium; no import, no backtick).
//
// `globalThis.__n645bRun(call, instantiate, modules, realm, observe, observeError, opts)` enumerates, by introspection
// of THIS realm, every caller-replaceable global binding and every caller-replaceable property of every built-in
// constructor, namespace object and prototype (string and symbol keys), and replaces each one, in turn, by
//   - `proxy`:    a Proxy of the function (its `apply` / `construct` traps count),
//   - `subclass`: a constructor deriving from it (`Object.setPrototypeOf`; called with or without `new`, it counts and
//                 forwards, so a plain call keeps its meaning),
//   - `accessor`: an accessor property whose getter (and setter) counts and forwards,
// each where the property allows it (a non-configurable non-writable property is not caller-replaceable). With the
// replacement installed it runs every case of the corpus through `call` and records, per case, the observation and
// the number of hook calls made INSIDE the marshal window: from `call`'s entry to the kernel's own export call (or to
// `call`'s throw). The corpus's own caller code (its getters, its `__alloc` counter) pauses the window, so a count is
// a call of the replaced intrinsic BY THE SHIM. Every hook forwards to the original, so a hook-free shim's
// observation does not change; a count above 0 is caller code the shim ran.
globalThis.__n645bRun = async function (call, instantiate, modules, realm, observe, observeError, opts) {
  "use strict";
  // ---- the harness's own intrinsics, captured before anything is replaced
  var RApply = Reflect.apply, RConstruct = Reflect.construct, RDefine = Reflect.defineProperty, RGOPD = Reflect.getOwnPropertyDescriptor;
  var ROwnKeys = Reflect.ownKeys, RGetProto = Reflect.getPrototypeOf, RSetProto = Reflect.setPrototypeOf, RGet = Reflect.get;
  var PX = Proxy, OCreate = Object.create, F64 = Float64Array, F32 = Float32Array, U8 = Uint8Array, I32 = Int32Array, BI64 = BigInt64Array;
  var SubF64 = (function () { class S extends Float64Array {} return S; })();
  var SubF32 = (function () { class SubFloat32 extends Float32Array {} return SubFloat32; })();
  var DV = DataView, AB = ArrayBuffer, Mem = WebAssembly.Memory, SAB = typeof SharedArrayBuffer === "function" ? SharedArrayBuffer : null;
  var MEMBUF = RGOPD(Mem.prototype, "buffer").get, MEMGROW = Mem.prototype.grow;
  var GLOBVAL = RGOPD(WebAssembly.Global.prototype, "value");
  var TASet = RGOPD(RGetProto(Int8Array.prototype), "set").value;
  var membuf = function (m) { return RApply(MEMBUF, m, []); };
  var memgrow = function (m, n) { return RApply(MEMGROW, m, [n]); };
  var gget = function (g) { return RApply(GLOBVAL.get, g, []); };
  var gset = function (g, v) { RApply(GLOBVAL.set, g, [v]); };
  var strOf = String, isArr = Array.isArray, keysOf = Object.keys, symbolIterator = Symbol.iterator;
  var push = function (a, x) { a[a.length] = x; };

  // ---- the window
  // a hit is attributed to the innermost frame of the shim (`opts.shimMark`: its file name) on the JS stack
  var W = { on: false, count: 0, sites: [] };
  var ErrC = Error, strIndexOf = String.prototype.indexOf, strSlice = String.prototype.slice, strSplit = String.prototype.split;
  ErrC.stackTraceLimit = 64;
  var site = function () {
    var st = new ErrC().stack, lines = RApply(strSplit, st, ["\n"]);
    for (var i = 1; i < lines.length; i++) {
      var ln = lines[i];
      var mk = RApply(strIndexOf, ln, [opts.shimMark]);
      if (mk < 0) continue;
      // the shim line of the frame (`...<shim>:<line>:<col>`), after the name: "<name>@<line>"
      var tail = RApply(strSplit, RApply(strSlice, ln, [mk + opts.shimMark.length]), [":"]);
      var lineNo = tail.length > 1 ? tail[1] : "?";
      var at = RApply(strIndexOf, ln, ["at "]), paren = RApply(strIndexOf, ln, [" ("]);
      if (at < 0 || paren < 0) return "<anonymous>@" + lineNo;
      var name = RApply(strSlice, ln, [at + 3, paren]);
      if (RApply(strIndexOf, name, ["new "]) === 0) name = RApply(strSlice, name, [4]);
      return name + "@" + lineNo;
    }
    return "<no shim frame>";
  };
  var pause = function (f) { var was = W.on; W.on = false; try { return f(); } finally { W.on = was; } };
  var hit = function () {
    if (!W.on) return;
    W.on = false;
    try { W.count++; var sname = site(), dup = false; for (var i = 0; i < W.sites.length; i++) if (W.sites[i] === sname) dup = true; if (!dup) push(W.sites, sname); }
    finally { W.on = true; }
  };

  // ---- the targets, by introspection
  var targets = [];
  var seenObj = [];
  var seenHas = function (o) { for (var i = 0; i < seenObj.length; i++) if (seenObj[i] === o) return true; return false; };
  var nameOf = function (k) { return typeof k === "symbol" ? "[" + strOf(k.description) + "]" : strOf(k); };
  var addProps = function (o, label) {
    if (o === null || (typeof o !== "object" && typeof o !== "function") || seenHas(o)) return;
    push(seenObj, o);
    var ks = ROwnKeys(o);
    for (var i = 0; i < ks.length; i++) {
      var k = ks[i], d = RGOPD(o, k);
      if (!d.configurable && !d.writable) continue; // not caller-replaceable
      push(targets, { o: o, k: k, label: label + "." + nameOf(k) });
    }
  };
  var SKIP_GLOBALS = opts.skipGlobals || [];
  var gk = ROwnKeys(globalThis);
  var roots = [];
  for (var gi = 0; gi < gk.length; gi++) {
    var g = gk[gi];
    if (typeof g !== "string" || g.indexOf("__") === 0) continue;
    var skip = false;
    for (var si = 0; si < SKIP_GLOBALS.length; si++) if (SKIP_GLOBALS[si] === g) skip = true;
    if (skip) continue;
    var gd = RGOPD(globalThis, g);
    if (!("value" in gd)) continue;
    var gv = gd.value;
    if (gv === null || (typeof gv !== "object" && typeof gv !== "function")) continue;
    if (gd.configurable || gd.writable) push(targets, { o: globalThis, k: g, label: "globalThis." + g });
    push(roots, [gv, g]);
  }
  // the intrinsics no global names
  var hidden = [
    [RGetProto(Int8Array), "%TypedArray%"],
    [RGetProto([][symbolIterator]()), "%ArrayIteratorPrototype%"],
    [RGetProto(RGetProto([][symbolIterator]())), "%IteratorPrototype%"],
    [RGetProto(new Map()[symbolIterator]()), "%MapIteratorPrototype%"],
    [RGetProto(new Set()[symbolIterator]()), "%SetIteratorPrototype%"],
    [RGetProto(""[symbolIterator]()), "%StringIteratorPrototype%"],
    [RGetProto(/x/[Symbol.matchAll]("x")), "%RegExpStringIteratorPrototype%"],
    [RGetProto(function* () {}), "%GeneratorFunction.prototype%"],
    [RGetProto(async function () {}), "%AsyncFunction.prototype%"],
  ];
  for (var hi = 0; hi < hidden.length; hi++) push(roots, hidden[hi]);
  var wk = ROwnKeys(WebAssembly);
  for (var wi = 0; wi < wk.length; wi++) {
    var wv = RGOPD(WebAssembly, wk[wi]).value;
    if (typeof wv === "function") push(roots, [wv, "WebAssembly." + nameOf(wk[wi])]);
  }
  for (var ri = 0; ri < roots.length; ri++) {
    var r = roots[ri][0], lab = roots[ri][1];
    addProps(r, lab);
    if (typeof r === "function") {
      var pd = RGOPD(r, "prototype");
      if (pd && pd.value && (typeof pd.value === "object" || typeof pd.value === "function")) addProps(pd.value, lab + ".prototype");
    }
  }
  var labels = [];
  for (var li = 0; li < targets.length; li++) push(labels, targets[li].label);
  if (opts.only) {
    var kept = [];
    for (var oi = 0; oi < targets.length; oi++) for (var oj = 0; oj < opts.only.length; oj++) if (targets[oi].label === opts.only[oj]) push(kept, targets[oi]);
    targets = kept;
  }

  // ---- the replacements
  var isCtor = function (f) {
    if (typeof f !== "function") return false;
    var p = RGOPD(f, "prototype");
    return !!(p && p.value && typeof p.value === "object");
  };
  var variantsOf = function (t) {
    var d = RGOPD(t.o, t.k), v = "value" in d ? d.value : d.get, out = [];
    if (typeof v === "function") push(out, "proxy");
    if ("value" in d && isCtor(d.value)) push(out, "subclass");
    if (d.configurable) push(out, "accessor");
    return out;
  };
  var install = function (t, variant) {
    var d = RGOPD(t.o, t.k);
    var put = function (nd) {
      if (d.configurable) return RDefine(t.o, t.k, nd);
      // writable, non-configurable: assign
      t.o[t.k] = nd.value;
      return true;
    };
    var ok;
    if (variant === "proxy") {
      var fwd = function (f) {
        var p = new PX(f, {
          apply: function (tg, th, a) { hit(); return RApply(tg, th, a); },
          construct: function (tg, a, nt) { hit(); return RConstruct(tg, a, nt === p ? tg : nt); },
        });
        return p;
      };
      if ("value" in d) ok = put({ value: fwd(d.value), writable: d.writable, enumerable: d.enumerable, configurable: d.configurable });
      else ok = put({ get: fwd(d.get), set: d.set, enumerable: d.enumerable, configurable: d.configurable });
    } else if (variant === "subclass") {
      var T = d.value;
      var S = function () {
        hit();
        var a = arguments, args = [];
        for (var i = 0; i < a.length; i++) args[i] = a[i];
        return new.target ? RConstruct(T, args, new.target) : RApply(T, this, args);
      };
      RSetProto(S, T);
      RDefine(S, "prototype", { value: OCreate(T.prototype, { constructor: { value: S, writable: true, configurable: true } }) });
      ok = put({ value: S, writable: d.writable, enumerable: d.enumerable, configurable: d.configurable });
    } else {
      var getf = function () { hit(); return "value" in d ? d.value : RApply(d.get, this, []); };
      var setf = function (x) {
        hit();
        if (d.set) return RApply(d.set, this, [x]);
        if ("value" in d) {
          if (this === t.o) { d = { value: x, writable: d.writable, enumerable: d.enumerable, configurable: d.configurable }; return; }
          RDefine(this, t.k, { value: x, writable: true, enumerable: true, configurable: true });
        }
      };
      ok = RDefine(t.o, t.k, { get: getf, set: setf, enumerable: d.enumerable, configurable: true });
    }
    return { ok: ok, restore: function () { if (!RDefine(t.o, t.k, d)) t.o[t.k] = d.value; } };
  };

  // ---- the corpus: every arm of the marshal (2-D rows: plain / wide / getter / cross-realm growth / DataView / nested
  // view / ragged / wrong dtype / a row over a superseded buffer; 1-D; list[float] / list[int] / list[bool] plain,
  // whole, with an accessor that grows the memory, with an aliasing element; scalars; read-back).
  var CASES = opts.cases;
  var mkRows = function (w, vals) {
    var out = [];
    for (var i = 0; i < vals.length; i++) { var x = new F64(w); for (var j = 0; j < w; j++) x[j] = vals[i] + j; push(out, x); }
    return out;
  };
  var defGet = function (o, k, f) { RDefine(o, k, { get: function () { return pause(f); }, enumerable: true, configurable: true }); };
  var build = function (c, k, mem, st) {
    // returns the argument list; caller code runs paused
    var real = k.exports;
    var grow = function (n) { memgrow(mem, n); };
    var foreign = function () { return realm.buf(mem); };
    var hp = function () { var h = gget(real.__heap_ptr) >>> 0; return h + ((8 - (h % 8)) % 8); };
    switch (c.k) {
      case "rows": return [mkRows(c.w, [0.5, 1.5])];
      case "rows-getter-js": { var a = mkRows(2, [0.5, 1.5]); defGet(a, 1, function () { st.hooks++; if (c.grow) grow(c.grow); return mkRows(2, [9])[0]; }); return [a]; }
      case "rows-getter-foreign": {
        var a2 = mkRows(2, [0.5, 1.5]);
        defGet(a2, c.g, function () { st.hooks++; grow(1); return new F64(foreign(), c.at === "sp8" ? hp() + 8 : 8192, 2); });
        return [a2];
      }
      case "sup": {
        // family S: the memory grows `c.n` times; before each growth (and after the last) its buffer is obtained through
        // the OTHER realm's getter and viewed (`c.view`, at byte 8192); the datum is the view over the buffer of position
        // `c.pos` (0: the first, `c.n`: the current one). `c.when`: "during" (an accessor of the datum's slot grows the
        // memory when the shim reads it) or "before" (grown before the call). `c.fn` / `c.g`: where the datum sits.
        var mkv = function (b) { return c.view === "dv" ? new DV(b, 8192, 16) : c.view === "nested" ? [new F64(b, 8192, 2)] : new F64(b, 8192, 2); };
        var produce = function () {
          var views = [mkv(foreign())];
          for (var q = 0; q < c.n; q++) { grow(1); push(views, mkv(foreign())); }
          return views[c.pos];
        };
        var during = c.when === "during", datum = during ? null : produce();
        var slot = function (o, key) {
          if (during) defGet(o, key, function () { st.hooks++; return produce(); });
          else o[key] = datum;
        };
        if (c.fn === "t2") { var r1 = mkRows(2, [0.5, 1.5]); slot(r1, c.g); return [r1]; }
        if (c.fn === "lt") { var r2 = mkRows(2, [0.5, 1.5]); slot(r2, 1); return [[0.25, 1, 2], r2]; }
        if (c.fn === "fs") { var x1 = [0.25, 1.25, 2.25]; slot(x1, 1); return [x1]; }
        var holder = [null]; slot(holder, 0); return holder; // t1: the argument itself
      }
      case "rows-subclass": { var a9 = mkRows(2, [0.5, 1.5]); a9[1] = new SubF64(2); return [a9]; }
      case "rows-own-ctor": { var a10 = mkRows(2, [0.5, 1.5]); RDefine(a10[1], "constructor", { value: F32, configurable: true }); return [a10]; }
      case "rows-proto-swapped": { var a11 = mkRows(2, [0.5, 1.5]); RSetProto(a11[1], F32.prototype); return [a11]; }
      case "a1-f32": return [new F32(2)];
      case "a1-subf32": return [new SubF32(2)];
      case "a1-own-ctor-getter": { var ag = new F64(2); RDefine(ag, "constructor", { get: function () { return pause(function () { st.hooks++; return F64; }); }, configurable: true }); return [ag]; }
      case "a1-own-setter-only": { var as = new F64(2); RDefine(as, "constructor", { set: function () {}, configurable: true }); return [as]; }
      case "a1-own-ctor": { var ao = new F64(2); RDefine(ao, "constructor", { value: F32, configurable: true }); return [ao]; }
      case "a1-dv-ctor": { var dv1 = new DV(new AB(16)); RDefine(dv1, "constructor", { value: F64, configurable: true }); if (c.bpe) RDefine(dv1, "BYTES_PER_ELEMENT", { value: 8, configurable: true }); return [dv1]; }
      case "a1-number": return [3];
      case "rows-number": return [3];
      case "rows-own-ctor-getter": { var a12 = mkRows(2, [0.5, 1.5]); RDefine(a12[1], "constructor", { get: function () { return pause(function () { st.hooks++; return F64; }); }, configurable: true }); return [a12]; }
      case "rows-sparse-mem": { var a13 = mkRows(2, [0.5, 1.5]); var sp = []; sp.length = 2097152; sp[5] = new F64(membuf(mem), 8192, 2); a13[1] = sp; return [a13]; }
      case "fs-big": { var xb = []; for (var j7 = 0; j7 < c.w; j7++) push(xb, j7 * 0.5); return [xb]; }
      case "fs-huge": { var xh = []; xh.length = 1073741824; return [xh]; }
      case "fs-detached": { var fd = new F64(4); var tb = fd.buffer; if (typeof tb.transfer === "function") tb.transfer(); return [fd]; }
      case "fs-grows-list": { var xl = [0.25, 1.25, 2.25]; defGet(xl, 1, function () { st.hooks++; push(xl, 9); return 1.25; }); return [xl]; }
      case "isum-str": return [[1, "x"]];
      case "isum-unsafe": return [[1, 9007199254740992]];
      case "isum-bigout": return [[1, 9223372036854775808n]];
      case "bc-bad": return [[true, 1]];
      case "lt-scan": { var r3 = mkRows(2, [0.5, 1.5]); r3[1] = new F64(membuf(mem), 8192, 2); return [[0.25, "x", 2], r3]; }
      case "sc2-reread": {
        var a14 = mkRows(2, [1, 2]), reads = 0;
        defGet(a14, 1, function () {
          reads++;
          if (reads === 1) return mkRows(2, [3])[0];
          if (c.second === "number") return 3;
          if (c.second === "this") return new F64(membuf(mem), 8192, 2);
          if (c.second === "foreign") return new F64(foreign(), 8192, 2);
          var old = foreign(); grow(1); return new F64(old, 8192, 2); // a shared memory's superseded buffer
        });
        return [a14];
      }
      case "plain": return c.args;
      case "walk": {
        // family W: a list of `c.n` elements of kind `c.list` ("f" list[float], "i" list[int], "b" list[bool]); slot
        // `c.bad` holds a refused value; slot `c.growAt` is an accessor that grows the memory, then gives its value
        var wv = [];
        for (var w = 0; w < c.n; w++) push(wv, c.list === "f" ? 0.5 + w : c.list === "i" ? w + 1 : c.allb !== undefined ? c.allb : w % 2 === 0);
        if (c.bad >= 0) wv[c.bad] = c.list === "f" ? "x" : c.list === "i" ? true : 1;
        if (c.growAt >= 0) { var gv = wv[c.growAt]; defGet(wv, c.growAt, function () { st.hooks++; grow(1); return gv; }); }
        return [wv];
      }
      case "rows-own-setter-only": { var a15 = mkRows(2, [0.5, 1.5]); RDefine(a15[1], "constructor", { set: function () {}, configurable: true }); return [a15]; }
      case "rows-foreign-sab": { var a16 = mkRows(2, [0.5, 1.5]); a16[1] = new F64(SAB !== null ? new SAB(c.bytes) : new Mem({ initial: Math.ceil(c.bytes / 65536), maximum: Math.ceil(c.bytes / 65536), shared: true }).buffer, 0, 2); return [a16]; }
      case "lt-lower-hp": { var xs2 = [0.25, 1, 2]; defGet(xs2, 1, function () { st.hooks++; gset(real.__heap_ptr, 8); return 1; }); return [xs2, mkRows(2, [0.5, 1.5])]; }
      case "fs-length-moves": { var lm = 0; return [new PX([0.25, 1.25, 2.25], { get: function (t, key, r) { if (key === "length") return pause(function () { lm++; return lm === 1 ? 3 : 4; }); return RGet(t, key, r); } })]; }
      case "isum-grows-list": { var il = [1, 2, 3]; defGet(il, 1, function () { st.hooks++; push(il, 4); return 2; }); return [il]; }
      case "bt": return [[0.5, 1.5]];
      case "ss": return [c.s];
      case "rows-dv": { var a4 = mkRows(2, [0.5, 1.5]); a4[1] = new DV(new AB(16)); return [a4]; }
      case "rows-nested-mem": { var a5 = mkRows(2, [0.5, 1.5]); a5[1] = [new F64(membuf(mem), 8192, 2)]; return [a5]; }
      case "rows-mem": { var a6 = mkRows(2, [0.5, 1.5]); a6[c.g] = new F64(membuf(mem), 8192, 2); return [a6]; }
      case "rows-ragged": { var a7 = mkRows(2, [0.5, 1.5]); a7[1] = new F64(3); return [a7]; }
      case "rows-f32": { var a8 = mkRows(2, [0.5, 1.5]); a8[1] = new F32(2); return [a8]; }
      case "rows-empty": return [[]];
      case "a1": { var v = new F64(c.w); for (var j = 0; j < c.w; j++) v[j] = 0.5 + j; return [v]; }
      case "a1-mem": return [new F64(membuf(mem), 8192, 2)];
      case "fs": { var xs = []; for (var j2 = 0; j2 < c.w; j2++) push(xs, 0.25 + j2); return [xs]; }
      case "fs-whole": { var fv = new F64(c.w); for (var j3 = 0; j3 < c.w; j3++) fv[j3] = 0.25 + j3; return [fv]; }
      case "fs-getter": { var xg = [0.25, 1.25, 2.25]; defGet(xg, 1, function () { st.hooks++; grow(1); return 7.5; }); return [xg]; }
      case "fs-mem": { var xm = [0.25, new F64(membuf(mem), 8192, 2), 2.25]; return [xm]; }
      case "fs-bad": return [[0.25, "x", 2.25]];
      case "isum": { var is = []; for (var j4 = 0; j4 < c.w; j4++) push(is, j4 + 1); return [is]; }
      case "isum-i32": { var iv = new I32(c.w); for (var j5 = 0; j5 < c.w; j5++) iv[j5] = j5 - 3; return [iv]; }
      case "isum-big": return [[1n, 2, -3n]];
      case "isum-bool": return [[1, true]];
      case "bc": { var bs = []; for (var j6 = 0; j6 < c.w; j6++) push(bs, j6 % 3 === 0); return [bs]; }
      case "fx": return [c.x];
      case "lt": return [[0.25, 1, 2], mkRows(2, [0.5, 1.5])];
      case "gl": return [3, [0.5, 1.5]];
      case "sc1": { var s1 = new F64(3); s1[0] = 1; s1[1] = 2; s1[2] = 3; return [s1]; }
      case "sc2": return [mkRows(2, [1, 2])];
      case "ll": return [[0.5, 1.5], c.same ? null : [1, 2, 3]];
      case "ll-whole": { var lf = new F64(2); lf[0] = 0.5; lf[1] = 1.5; var li = new I32(3); li[0] = 1; return [lf, c.alias ? new I32(lf.buffer, 0, 2) : li]; }
      case "sl": return [c.s, [0.5, 1.5]];
    }
    throw new Error("unknown case kind " + c.k);
  };
  // runs the case; the result is OBSERVED later (`finish`), after the replacement is restored (the observer reads
  // error names and values through the realm's intrinsics)
  var runCase = function (c, prep) {
    var rec = { id: c.id };
    var st = prep.st;
    W.count = 0; W.sites = [];
    try {
      W.on = true;
      var res = call(prep.kernel, c.callFn || c.fn, c.types, prep.args, prep.opts);
      W.on = false;
      rec.ok = true; rec.v = res.value;
    } catch (e) {
      W.on = false;
      rec.ok = false; rec.v = e;
    }
    rec.hits = W.count;
    rec.sites = W.sites;
    rec.proof = { allocs: st.allocs, kcalls: st.kcalls, hooks: st.hooks };
    return rec;
  };
  var finish = function (rec) {
    var e = rec.v;
    if (rec.ok) rec.raw = observe(e);
    else {
      rec.raw = observeError(e);
      rec.key = null;
      if (e && typeof e === "object") { var kd = RGOPD(e, "key"); rec.key = kd && typeof kd.value === "string" ? kd.value : null; }
    }
    delete rec.v; delete rec.ok;
    return rec;
  };
  var prepare = async function (c) {
    var inst = await instantiate(modules[c.fn]);
    var real = inst.exports, ex = {};
    var names = keysOf(real);
    for (var q = 0; q < names.length; q++) ex[names[q]] = real[names[q]];
    var mem = real.memory;
    if (c.emptymem) { mem = new Mem({ initial: 0 }); ex.memory = mem; }
    if (c.shared) {
      var pages = membuf(real.memory).byteLength / 65536;
      mem = new Mem({ initial: pages, maximum: pages + 64, shared: true });
      ex.memory = mem;
    }
    var st = { allocs: 0, kcalls: 0, hooks: 0 };
    var ra = real.__alloc, rf = real[c.fn];
    ex.__alloc = function (n) { return pause(function () { st.allocs++; return ra(n); }); };
    ex[c.fn] = function () {
      W.on = false; // the window ends at the kernel's own call
      st.kcalls++;
      var a = arguments, args = [];
      for (var i = 0; i < a.length; i++) args[i] = a[i];
      return RApply(rf, null, args);
    };
    var kernel = {};
    var ik = keysOf(inst);
    for (var z = 0; z < ik.length; z++) kernel[ik[z]] = inst[ik[z]];
    kernel.exports = ex;
    if (c.noalloc) delete ex.__alloc;
    if (c.nomem) delete ex.memory;
    if (c.rows === "none") delete kernel.rows;
    else if (c.rows === "null") kernel.rows = null;
    else if (c.rows === "empty") kernel.rows = {};
    else if (c.rows === "badmut") { kernel.rows = {}; kernel.rows[c.fn] = { mutates: [7], frozen: false }; }
    else if (c.rows === "unsorted") { kernel.rows = {}; kernel.rows[c.fn] = { mutates: [1, 0], frozen: false }; }
    else if (c.rows === "frozen") { kernel.rows = {}; kernel.rows[c.fn] = { mutates: [], frozen: true }; }
    var opts = {};
    if (!c.noRt) opts.returnType = c.rt;
    if (c.readBack) opts.readBack = c.rbKind === "set" ? new Set(c.readBack) : c.rbKind === "iter" ? { [symbolIterator]: function () { var q = 0, v = c.readBack; return { next: function () { return q < v.length ? { value: v[q++], done: false } : { value: undefined, done: true }; } }; } } : c.readBack;
    if (c.opts) { var ok2 = keysOf(c.opts); for (var oq = 0; oq < ok2.length; oq++) opts[ok2[oq]] = c.opts[ok2[oq]]; }
    if (c.freeze) {
      Object.freeze(ex);
      // a first call fills the shim's record of this frozen exports object (outside the window)
      try { call(kernel, c.fn, c.types, build(c, inst, mem, st), opts); } catch (e) { /* the case's own outcome is observed below */ }
      st.allocs = 0; st.kcalls = 0; st.hooks = 0;
    }
    var args = build(c, inst, mem, st);
    if (c.k === "ll" && c.same) args[1] = args[0];
    if (c.record) { var rr = { n: args.length }; for (var ai = 0; ai < args.length; ai++) rr["a" + ai] = args[ai]; args = rr; }
    if (c.badRecord) args = c.badRecord === "number" ? 5 : { n: -1 };
    return { kernel: kernel, args: args, st: st, opts: opts };
  };

  var out = { targets: 0, installs: 0, refused: [], baseline: [], rows: [], labels: labels };
  // the baseline: no replacement
  for (var bi = 0; bi < CASES.length; bi++) push(out.baseline, finish(runCase(CASES[bi], await prepare(CASES[bi]))));
  out.targets = targets.length;
  var lo = opts.from || 0, hi2 = opts.to === undefined ? targets.length : opts.to;
  for (var ti = lo; ti < targets.length && ti < hi2; ti++) {
    var t = targets[ti];
    var vs = variantsOf(t);
    for (var vi = 0; vi < vs.length; vi++) {
      // the corpus in chunks (each case's instance is made, used and dropped: a browser bounds the wasm memories one
      // page may hold); the replacement is installed around each chunk's synchronous runs only
      var recs = [], refusedHere = false;
      for (var c0 = 0; c0 < CASES.length && !refusedHere; c0 += 16) {
        var preps = [];
        for (var ci = c0; ci < CASES.length && ci < c0 + 16; ci++) push(preps, await prepare(CASES[ci]));
        var inst2;
        try { inst2 = install(t, vs[vi]); } catch (e) { refusedHere = true; break; }
        if (!inst2.ok) { inst2.restore(); refusedHere = true; break; }
        try {
          for (var cj = 0; cj < preps.length; cj++) push(recs, runCase(CASES[c0 + cj], preps[cj]));
        } finally { inst2.restore(); }
      }
      if (refusedHere) { push(out.refused, t.label + ":" + vs[vi]); continue; }
      for (var cf = 0; cf < recs.length; cf++) finish(recs[cf]);
      out.installs++;
      for (var ck = 0; ck < recs.length; ck++) {
        var b = out.baseline[ck], rr = recs[ck];
        var same = rr.key === b.key && rr.proof.allocs === b.proof.allocs && rr.proof.kcalls === b.proof.kcalls && opts.eq(rr.raw, b.raw);
        if (rr.hits !== 0 || !same) push(out.rows, { t: t.label, v: vs[vi], c: CASES[ck].id, hits: rr.hits, sites: rr.sites, same: same, raw: same ? null : rr.raw, key: rr.key, proof: rr.proof });
      }
    }
  }
  return out;
};
