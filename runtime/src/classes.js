// PythScribe cooperative-MRO object model.
//
// Mirrors the inline copy emitted by `pyths run`
// (crates/pyths_codegen_js/src/emit.rs :: PY_OBJECT_MODEL_JS). Keep the two
// in sync.
//
//  * `PyObject`     — root base for every regular class. Its constructor
//                     dispatches to the first `__init__` in `new.target`'s
//                     MRO; cooperative `super().__init__()` chains the rest.
//  * `__pyC3`       — C3 linearization (the same merge CPython uses) → `__mro__`.
//  * `__pyClass`    — installs `__mro__`/`__bases__` (PyObject appended as the
//                     root) and mixes in methods from non-first bases (first
//                     MRO definer wins → Python override order).
//  * `__pySuper`    — cooperative super proxy: dispatches to the next class
//                     *after the defining class* in the instance's MRO, so
//                     diamonds chain L→R→Base.
//  * `__pyIsInstance` — isinstance() that consults the MRO (so non-first
//                     bases match), with tuple-of-types support.

// Bytes dispatch authority (runtime.js) — the ONE bytes/bytearray
// recognizer, used by the isinstance sentinel cases below. Import sits
// ABOVE the first top-level declaration on purpose: the #170 slicer
// excludes pre-declaration lines, and the inline `pyths run` mirror pulls
// the same __pyBytesKind definition via the extractor instead.
import { __pyBestBase, __pyExcHost, __pyTypeMro, __pyIsStopIter, __pySubIterResult, __pyTypeErrorClass, __pyBoundStamp, __pyBindOf, __pyBytesKind, __pyCall, __pyIsClassObj, __PY_CLASSOBJ, __PY_PROTOCLASS, __pyTypeOf, __pyEllipsis, __pyExcForeignIs, __pyExcForeignSub, __pyKwArgs, __pyMarkTuple, __pyRegisterObjectBase, __pyTypeName, __pyUnboundFwd, __PY_RANGE, __PY_THIS_METHOD, __PY_CLASS_VALUE_GET, pyType, __pyTypeObject, __pySubBuiltinNames, __pySubMroNames, __pySuperTableAttr, __pySubClassCreated, __pySubKind, __pyBaseCall, __pySubShield, __pyClassProtoAssign, __pyNoteDerived, __pyTypeModified, __pyRegisterClassAttrStore, __pyClassView, __pyClassObjReresolve, __pyMroDefiner, __pyMroEntries, __pyPosArgs, __pyShapeChanged, __PY_CMP_GETTERS, __PY_CMP_NAMES, __pyFnApply, __pyFnCall, TypeError as TypeError_, __PY_SUBKIND, __lincCheckBases, __pyIsTypeValue, __pyTypeDict, __PY_FN_HOST_NAMES, __pyHostNameRefuse, __pyFnHostMember, __pyObjectFormat } from "./runtime.js"; // #490: __pyClassCallKw binds through the ONE authority (call-time deref; cycle-safe); A.11: __pyTypeName for the R12/R26 messages
import { __lincRegisterBuiltins, __lincObjOf } from "./linc_table.js";

// Diamond-inheritance marker. `__pyClass` flattens each class's MRO methods
// onto its own prototype, so a base's prototype carries COPIES of ancestor
// methods it did not define in its body. This Symbol tags those copies so a
// later mixin (and cooperative `super()`) can tell a genuine body-definition
// apart from an inherited flattened copy — the fix for `class D(B, C)` where B
// carries a flattened copy of A's method that must NOT mask C's real override.
// the creation stamp shared by every runtime copy (runtime.js `__pyMade`)
export const __PY_STAMP_classes = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pyths.made.stamp"), () => { // <pyths-made-stamp>
    // one stamp class per allocation family: list and tuple displays (L), the runtime's other arrays (A), dict displays
    // (D), compiled-class instances (I), every other runtime value (S). A class's field initializer has one inline cache, so a family's cache sees only the
    // object shapes of its own sites; `has` reads all four names (brand checks: no code of the value runs). A writer
    // never tests before it writes a value it allocated (a brand check that misses is the slow path of its cache).
    class B { constructor(o) { return o; } }
    class L extends B { #l; static has(o) { return #l in o; } }
    class A extends B { #a; static has(o) { return #a in o; } }
    class D extends B { #d; static has(o) { return #d in o; } }
    class I extends B { #i; static has(o) { return #i in o; } }
    class S extends B { #made; static has(o) { return #made in o; } }
    const spare = new WeakSet(), floats = [];
    // (a runtime float box carries its class's own brand, installed by its construction: each loaded copy registers its
    // brand test here. No answer is remembered: the memo below answers a repeated question about an unstamped object)
    const isFloat = (o) => { for (let i = 0; i < floats.length; i++) if (floats[i](o) === true) return true; return false; };
    // what the authority (runtime.js `__pyMade`) found unstamped, so that its next question about the same object skips
    // the brand checks: the last such object (`memo.last`, an identity compare; let go when the current job ends) and a
    // sample of them (`unseen`, a `WeakSet`, for an object asked about again after others). An object found unstamped
    // goes into the set at one sighting in eight, at random (`note`): an object read once or twice pays on average an
    // eighth of one insertion, and an object read pass after pass is in the set after a few passes. Every writer that
    // can stamp a value code has seen forgets it (`forget`). Neither runs code of the object.
    const unseen = new WeakSet();
    const later = typeof queueMicrotask === "function" ? queueMicrotask : undefined;
    const memo = { last: undefined, queued: false, r: 0x2545f491 };
    const clear = () => { memo.last = undefined; memo.queued = false; };
    const forget = (o) => { unseen.delete(o); if (memo.last === o) memo.last = undefined; };
    const note = (o, inSet) => {
        if (later !== undefined) { memo.last = o; if (!memo.queued) { memo.queued = true; later(clear); } }
        if (inSet) return;
        let x = memo.r; x ^= x << 13; x ^= x >>> 17; x ^= x << 5; memo.r = x;
        if ((x & 7) === 0) unseen.add(o);
    };
    // the family is chosen without running code of the value (`typeof`; `Array.isArray` sees through a Proxy without a
    // trap, and a revoked one, which throws, was never stamped); each brand-check site is first taken past its
    // monomorphic state, where a check that misses is a slow lookup
    for (const C of [L, A, D, I, S]) for (let k = 0; k < 8; k++) C.has({ ["w" + k]: k });
    const has = (o) => {
        if (typeof o === "function") return S.has(o);
        if (o === null || typeof o !== "object") return false;
        let a;
        try { a = Array.isArray(o); } catch { return false; }
        return a ? L.has(o) || A.has(o) : I.has(o) || D.has(o) || S.has(o) || isFloat(o);
    };
    return Object.freeze({
        has, spare, unseen, memo, note, forget, float(c) { floats[floats.length] = c; }, // a runtime float box's brand test (its class's construction is its stamp)
        fresh(o) { if (Array.isArray(o)) new A(o); else new S(o); return o; },
        own(o) { try { if (Array.isArray(o)) { new A(o); forget(o); } else if (o === null || (typeof o !== "object" && typeof o !== "function") || !S.has(o)) { new S(o); forget(o); } } catch { /* a revoked Proxy; an array stamped already (none is passed here: tuple and list builders own fresh arrays) */ } return o; },
        list(o) { new L(o); return o; },
        dict(o) { new D(o); return o; },
        inst(o) { if (!I.has(o)) { new I(o); forget(o); } return o; },
        newInst(o) { new I(o); return o; },
        mark(o) { if (o !== null && (typeof o === "object" || typeof o === "function") && !has(o)) { forget(o); try { new S(o); } catch { spare.add(o); } } return o; },
    });
}); // </pyths-made-stamp>
const __PY_MIXIN = Symbol.for("pyths.mixin");
const __PY_SUPER_BRAND = Symbol.for("pyths.super"); // #530 r3: shared with runtime.js __PY_SUPER // r1 B5: shared with runtime.js __PY_MIXIN_KEY (the post-creation installer)

export class PyObject {
    // PyObject IS CPython's `object` — the implicit root every user-class
    // MRO ends in. Stamp the Python name so surfaces that read __name__
    // (`[c.__name__ for c in D.__mro__]`, repr) report 'object', not the
    // internal JS class name 'PyObject' (the `__name__ ?? name` fallback
    // in the codegen's attribute lowering would otherwise leak it).
    static __name__ = "object";
    static { __PY_STAMP_classes.own(this); } // the creation stamp of the class object (`type_new`)
    // the creation stamp of a compiled class's instance (runtime.js `__pyMade`), installed when it is allocated
    #pymade = __PY_STAMP_classes.newInst(this);
    constructor(...args) {
        const cls = new.target;
        const mro = cls && cls.__mro__ ? cls.__mro__ : [cls];
        for (const c of mro) {
            if (c && c.prototype && Object.prototype.hasOwnProperty.call(c.prototype, "__init__")) {
                // A.11 R25 (#514): a class with NO `__init__` of its own (the
                // search reached object's) accepts no arguments -- CPython's
                // `C() takes no arguments` for `C(1)` / `C(x=1)`.
                if (c === PyObject && args.length > 0) {
                    const e = new Error(`${cls.__name__ || cls.name}() takes no arguments`);
                    e.name = "TypeError"; throw e;
                }
                const r = __pyFnApply(__pyExcHost(c.prototype.__init__), this, args);
                // A.11 R12: CPython — `__init__() should return None, not 'int'`.
                if (r !== undefined && r !== null) {
                    const e = new Error(`__init__() should return None, not '${__pyTypeName(r)}'`);
                    e.name = "TypeError"; throw e;
                }
                return;
            }
        }
    }
    __init__() {}
    // fmtproto1 r2 (M5): `object.__format__` (runtime.js __pyObjectFormat, the port of
    // Objects/typeobject.c:object___format___impl): every class without its own inherits it
    __format__(...args) { return __pyObjectFormat(this, args); }
}
__PY_STAMP_classes.own(PyObject).__mro__ = __pyMarkTuple([PyObject]); // A.11 R2: `__mro__` is a tuple
// #490s V5: the method-miss helpers route a compiled-class instance past
// the receiver classifier (check-once; runtime.js __pyMethMiss*).
__pyRegisterObjectBase(PyObject);
// #490 R1.6f: brand the root initializer so the keyword binder can tell
// `class C: pass; C(x=1)` (object.__init__ -> TypeError) from a real one.
PyObject.prototype.__init__.__pyobjinit__ = true;
// fmtproto1 r2: brand `object.__format__` so the implicit format dispatch (runtime.js __pyFormatMeth) takes its
// own object path for it instead of a method call (the same answer, CPython's object___format___impl).
PyObject.prototype.__format__[Symbol.for("pyths.objectFormat")] = true;
// its empty-spec result is `str(self)` (runtime.js __pyFormatField)
PyObject.prototype.__format__[Symbol.for("pyths.formatEmptyStr")] = true;

// 609c: the interned `object` type object (a builtin type's `__mro__` tail) and the runtime's
// PyObject root are ONE Python type: an MRO built from a builtin base ends in PyObject once.
function __pyMroObj(c) { return c === __pyTypeObject ? PyObject : c === TypeError ? __pyTypeErrorClass() : c; }
/** 609c: the builtin kind a type object in an MRO stands for (`list`, … `complex`), else null. */
function __pyBuiltinKindOf(c) {
    return c && c.__pytype__ === true && typeof c.__name__ === "string" && __pySubBuiltinNames(c.__name__) !== undefined
        ? c.__name__ : null;
}
/** K1: the builtin type object of THIS runtime copy that a shim class's `__pymro__` names. */
function __pyMroNamed(name) {
    if (name === "dict") return __pyTypeDict;
    const e = new Error(`the base's linearisation names an unknown builtin type '${name}'`);
    e.name = "TypeError"; throw e;
}
const __PY_MRO_ERROR = Symbol("pyths.class.mroerror");
export function __pyC3(cls, bases) {
    // (a builtin type object without its own `__mro__` -- `complex` -- is `(T, object)`)
    // jsc1 R3 round 2 (M-MRO): each base's MRO through THE type-level read (a runtime exception class
    // answers it there, never as a raw property)
    // (K1: a standard-library shim class has no `__mro__` of its own -- an own `__mro__` is the test for a compiled
    // user class -- and declares its CPython ancestors BY NAME in the runtime slot `__pymro__`: `OrderedDict` ->
    // `["dict"]`, so `class Q(OrderedDict)` linearises as `(Q, OrderedDict, dict, object)`. By name, because under
    // `pyths run` the shim lives in the package copy of the runtime and the class is created by the program's
    // inlined copy: the type object in the MRO must be the CREATOR's `dict`, the one the program names.)
    const seqs = __pyFnCall(__pyExcHost(bases.map), bases, (b) => {
        const m = __pyTypeMro(b);
        if (m) return (($r) => __pyFnCall(__pyExcHost($r.map), $r, __pyMroObj))(Array.prototype.slice.call(m));
        if (b && b.__pytype__ === true) return [b, PyObject];
        if (b && Array.isArray(b.__pymro__)) return [b, ...__pyFnCall(__pyExcHost(b.__pymro__.map), b.__pymro__, __pyMroNamed)];
        return [__pyMroObj(b)];
    });
    // (jsc1 R3 round 2: the JS-global `TypeError` base stands for the runtime TypeError class, one MRO entry)
    if (bases.length) __pyFnCall(__pyExcHost(seqs.push), seqs, __pyFnCall(__pyExcHost(bases.map), bases, __pyMroObj));
    const result = [cls];
    while (true) {
        const nonEmpty = __pyFnCall(__pyExcHost(seqs.filter), seqs, (s) => s.length > 0);
        if (nonEmpty.length === 0) break;
        let cand = null;
        for (const s of nonEmpty) {
            const head = s[0];
            const inTail = __pyFnCall(__pyExcHost(nonEmpty.some), nonEmpty, (o) => __pyFnCall(__pyExcHost(o.indexOf), o, head) > 0);
            if (!inTail) { cand = head; break; }
        }
        if (cand === null) {
            // jsc1 R3 round 3: typeobject.c set_mro_error -- the remaining heads of the lists to merge, each once,
            // in merge order, by class name
            const heads = [];
            for (const sq of nonEmpty) if (!heads.includes(sq[0])) heads.push(sq[0]);
            const names = heads.map((h) => (h && (h.__name__ ?? h.name)) ?? "?");
            const e = new Error(`Cannot create a consistent method resolution order (MRO) for bases ${names.join(", ")}`);
            e.name = "TypeError"; throw e;
        }
        result.push(cand);
        for (const s of nonEmpty) { if (s[0] === cand) __pyFnCall(__pyExcHost(s.shift), s); }
    }
    return result;
}

// A.11 R23 + C11 r3 (B-r2-1): THE class-object SLOT of a prototype METHOD
// `name` -- a lazy accessor yielding the unbound method view (one identity
// per method object: runtime.js __pyUnboundFwd, built through THE method
// view __pyMethodView, so it carries the keyword metadata AND the loud
// positional-carrier guard). Not a function view itself, hence its own name:
// the #170 inline extractor resolves dependencies BY NAME across
// runtime.js + classes.js, first definition winning. Installed by __pyClass
// for every method of the class (body defs + MRO-flattened copies) and by
// __pyClassAttr for a class-body method ALIAS, so an alias is a method in
// every respect. Replaceable through the RECEIVER: `Sub.m = v` reaching an
// inherited accessor defines an own `Sub.m`, never rewrites the base's.
// THE class-object view (runtime.js `__pyClassView`): it answers for the RECEIVER of the read (a
// derived class with no own entry reaches a base's view through the static chain) over that receiver's current MRO.
function __pyMethodSlot(cls, name) {
    __pyClassView(cls, name);
}

export function __pyClass(cls, bases0) {
    __pyClassOpen(cls, bases0);
    return __pyClassClose(cls);
}

// J1 r4: CPython builds a class in two steps around its body: the bases are resolved BEFORE the
// body runs, and `type.__new__` finalizes the COMPLETED namespace once, AFTER the last body
// statement. The codegen emits `__pyClassOpen` right after the JS class literal (before the
// class-body walk) and `__pyClassClose` after the walk; `__pyClass` is both, for every other caller.
// Open is namespace-independent: `__bases__` / `__mro__` / the derived set, and the this-receiver
// stamp of the literal's methods (a class-body alias `g = f` read during the walk needs it).
export function __pyClassOpen(cls, bases0) {
    // r1 B9: a base with `__mro_entries__` (a generic alias, `class X(list[int])`) stands for its
    // entries; the bases as written are `__orig_bases__` (CPython's types.resolve_bases)
    const bases = __pyMroEntries(bases0);
    if (bases !== bases0) cls.__orig_bases__ = __pyMarkTuple([...bases0]); // (a new tuple: `type_new`)
    // CPython: `C.__bases__` is a TUPLE (Objects/typeobject.c `type_new`); a copy, the C3 merge reads `bases`
    // (sweep18b A27: `type_new_get_bases` -- no base written, `class A:` / `class A(object):`, is `(object,)`)
    cls.__bases__ = __pyMarkTuple(bases.length ? [...bases] : [PyObject]);
    // jsc1 R3 round 4: type_new computes the MRO AFTER the class body ran (type_ready -> mro_internal), so an
    // inconsistent MRO is raised by `__pyClassClose` on the finished namespace, after best_base's layout check; the
    // body walk in between cannot read the class (its name is not bound yet in Python)
    let mro;
    try {
        mro = __pyC3(cls, bases);
    } catch (e) {
        Object.defineProperty(cls, __PY_MRO_ERROR, { value: e, configurable: true });
        mro = [cls];
    }
    __lincCheckBases(bases); // on the RESOLVED bases (after `__mro_entries__`), every class on their chains
    // an exception class whose MRO holds a class attribute `name` (a plain base's): its instances' own `name` slot
    // would answer `e.name` (the class-body / later store of the name is refused by `__pyClassAttrSet`)
    if (cls.prototype instanceof Error && __pyFnCall(__pyExcHost(mro.some), mro, (B) => B !== cls
        && typeof B === "function" && Object.hasOwn(B, "name") && !__pyFnHostMember(B, "name"))) __pyHostNameRefuse(cls, "name");
    if (__pyFnCall(__pyExcHost(mro.indexOf), mro, PyObject) < 0) __pyFnCall(__pyExcHost(mro.push), mro, PyObject);
    // A.11 R2 (#541, rp builtin_type_mro): `C.__mro__` is a TUPLE
    // (`(C, A, object) == C.__mro__`); the walkers below index it as before.
    __PY_STAMP_classes.own(cls).__mro__ = __pyMarkTuple([...mro]); // the creation stamp of the class object (`type_new`); a new MRO tuple
    // jsc1 R1 (#540): the class-object stamp THE dynamic call authority reads (one property per call)
    Object.defineProperty(cls, __PY_CLASSOBJ, { value: true, configurable: true });
    // the instances' class link the attribute-read fast path reads (a symbol: no Python attribute occupies it)
    if (cls.prototype !== undefined && cls.prototype !== null) Object.defineProperty(cls.prototype, __PY_PROTOCLASS, { value: cls, configurable: true });
    __pyNoteDerived(cls, mro); // r1 B5: the post-creation installer's propagation set
    __pyStampThisMethods(cls, mro, null);
    return cls;
}

// A.11 C11 r1 (B1): THE this-receiver discriminator. A compiled METHOD (a prototype data slot --
// the class body's defs and the methods flattened in from the MRO) receives the instance as JS
// `this`, never as its first argument; stamped once per method object, so the descriptor rule
// (runtime.js __pyIsPyFunction / __pyClassAttrBind) tells it from a Python function value without
// sniffing source text. A name some MRO class object owns as a DATA function -- a static method /
// classmethod (`static s()`; the prototype copy is `B.prototype.s = B.s` or the classmethod's
// instance forwarder) -- is reached through the class object itself: no unbound forwarder
// (`Sub.s(4)` must not take `4` as `self`) and no this-receiver stamp. (A class's own method
// forwarders are ACCESSORS, never data.) With `slots`, the class-object slot (A.11 R23 #541) of
// each such method is installed too. J1 r4: Open (`slots` null) stamps the literal's methods only
// (the walk may still rebind any name); Close installs the slots on the completed namespace and
// stamps only the names it flattened in (`slots`, the copied set): a function the walk installed --
// a user decorator's forwarder -- keeps its own stamp state, exactly as before the split.
function __pyStampThisMethods(cls, mro, slots) {
    const proto = cls.prototype;
    for (const name of Object.getOwnPropertyNames(proto)) {
        if (name === "constructor" || name === "name" || name === "length" || name === "prototype") continue;
        const d = Object.getOwnPropertyDescriptor(proto, name);
        if (!d || typeof d.value !== "function") continue;
        if (__pyMroOwnsDataFn(mro, name)) continue;
        if ((slots === null || slots.has(name)) && d.value[__PY_THIS_METHOD] !== true) {
            Object.defineProperty(d.value, __PY_THIS_METHOD, { value: true });
        }
        if (slots === null) continue;
        if (Object.prototype.hasOwnProperty.call(cls, name)) continue;
        __pyMethodSlot(cls, name);
    }
}

// (whether some MRO class object owns `name` as a DATA function; `mro` is the runtime's own MRO array)
function __pyMroOwnsDataFn(mro, name) {
    for (let i = 0; i < mro.length; i++) {
        const od = mro[i] ? Object.getOwnPropertyDescriptor(mro[i], name) : undefined;
        if (od !== undefined && typeof od.value === "function") return true;
    }
    return false;
}

/** The class's comparison-name accessors (its body's `@property` dunders and the flattened copies of its bases'),
 *  registered when the class is created (typeobject.c's slots are fixed by type_new -> fixup_slot_dispatchers): the
 *  comparison lookup binds these when it reaches the slot call, never earlier (runtime.js `__PY_CMP_GETTERS`). */
function __pyCmpNoteGetters(proto) {
    for (const n of __PY_CMP_NAMES) {
        const d = Object.getOwnPropertyDescriptor(proto, n);
        if (d !== undefined && typeof d.get === "function") { __PY_CMP_GETTERS.set.add(d.get); __PY_CMP_GETTERS.seen = true; }
    }
}

// J1 r4: THE finalization of a compiled class, on its completed namespace (see __pyClassOpen).
export function __pyClassClose(cls) {
    const mro = cls.__mro__;
    const proto = cls.prototype;
    // J1 r4: `type.__new__`'s base validation runs on the finished namespace, after the body
    // (CPython: `class C(A, A): x = f()` runs `f()`, then raises)
    const bs = cls.__bases__;
    // jsc1 R3 round 4: type_new -> best_base (typeobject.c:3614) on the base objects, before the MRO checks: two
    // bases with incompatible instance layouts are CPython's TypeError, whatever expression named them.
    if (bs.length > 1) __pyBestBase(bs);
    for (let i = 0; i < bs.length; i++) {
        if (__pyFnCall(__pyExcHost(bs.indexOf), bs, bs[i]) !== i) {
            const e = new Error(`duplicate base class ${bs[i] && (bs[i].__name__ ?? bs[i].name)}`);
            e.name = "TypeError"; throw e;
        }
    }
    // (mro_implementation: check_duplicates first, then the C3 merge's error -- deferred from __pyClassOpen)
    if (Object.prototype.hasOwnProperty.call(cls, __PY_MRO_ERROR)) throw cls[__PY_MRO_ERROR];
    // Diamond-safe method flattening. A name resolves to the FIRST class in the
    // MRO whose *body* defines it (CPython semantics). A base's prototype may
    // carry flattened COPIES of ancestor methods from its own `__pyClass` pass;
    // those are recorded in the base's `__PY_MIXIN` set and must NOT count as
    // the base "defining" the method — otherwise B's flattened copy of A.who
    // would be installed ahead of C's genuine override in `class D(B, C)`.
    const bodyNames = new Set(Object.getOwnPropertyNames(proto)); // defined in cls's body
    bodyNames.delete("constructor");
    const finalized = new Set(bodyNames); // names already bound to their winner
    const copied = new Set();             // names this class flattened in (not body-defined)
    for (let i = 1; i < mro.length; i++) {
        const base = mro[i];
        // 609c: a builtin base DEFINES its names at its MRO position (a base after it never
        // shadows `__init__` / `__repr__` / `append` …); its behaviour is the representation's
        // (on the JS prototype chain), so nothing is copied for it.
        const bk = __pyBuiltinKindOf(base);
        if (bk !== null) {
            for (const n of __pySubMroNames(bk)) finalized.add(n); // #530 r2: + its class / descriptor names
            continue;
        }
        if (!base || !base.prototype || base === PyObject) continue;
        const baseMixed = Object.prototype.hasOwnProperty.call(base.prototype, __PY_MIXIN)
            ? base.prototype[__PY_MIXIN]
            : null;
        for (const name of Object.getOwnPropertyNames(base.prototype)) {
            if (name === "constructor") continue;
            if (finalized.has(name)) continue;              // an earlier genuine definer already won
            if (baseMixed && __pyFnCall(__pyExcHost(baseMixed.has), baseMixed, name)) continue; // base only inherited it → keep scanning the MRO
            Object.defineProperty(proto, name, Object.getOwnPropertyDescriptor(base.prototype, name));
            finalized.add(name);
            copied.add(name);
        }
    }
    Object.defineProperty(proto, __PY_MIXIN, { value: copied, enumerable: false, writable: true, configurable: true });
    __pyCmpNoteGetters(proto);
    // 609c I10 arm 4 (CPython's type_new): a class body that defines `__eq__` but not `__hash__`
    // gets `__hash__ = None` -- unhashable (a later `__hash__ = …` class attribute replaces it)
    if (bodyNames.has("__eq__") && !bodyNames.has("__hash__")) {
        Object.defineProperty(proto, "__hash__", { value: null, writable: true, enumerable: false, configurable: true });
        // J1 r4: a GENUINE definition of this class (`C.__hash__ is None`; a subclass inherits it):
        // never a flattened copy -- the base's `__hash__` copied in above must not stay in the
        // mixin set, or a subclass skips this slot and finds the base's hash again.
        copied.delete("__hash__");
        Object.defineProperty(cls, "__hash__", { value: null, writable: true, enumerable: false, configurable: true });
    }
    // A.11 R23 (#541): a method is ALSO reachable through the CLASS OBJECT as
    // a plain function -- `A.method()` with no receiver (a self-less `def
    // method():` in the class body), `A.m(obj, 1)` (unbound-method style
    // through a value the codegen could not prove is a class), `A.m.__name__`.
    // JS puts methods on the prototype only, so `A.method` read `undefined`
    // ("A.method is not a function"). Install, per prototype method name that
    // the class object does not already own (statics, classmethods and
    // `__pyClassAttr` values stay as they are), a lazy accessor whose value is
    // the unbound forwarder `(self, ...a) => proto.m.apply(self, a)` --
    // built on first read (the codegen's metadata stamps run after
    // __pyClass), cached (one identity per class), carrying the method's
    // `__name__` / `__qualname__` / keyword metadata with `self` prepended
    // (THE method view, __pyMethodView -- the decorator bridges' view), and replaceable
    // (`A.m = other` defines an own data property). JS's own `name` /
    // `length` / `prototype` are never shadowed.
    // J1 r4: the class's own defs were stamped by Open; the flattened-in copies here.
    __pyStampThisMethods(cls, mro, copied);
    // the class object's namespace as `type_getattro` reads it. Its JS static chain follows the FIRST
    // base only; every name of the completed namespace whose chain landing is not the MRO's winner (nor a view, which
    // answers for the receiver) gets this class's own view -- the same step an update runs (runtime.js
    // `__pyClassObjReresolve`): `class X(A)` defining `m` while `A.m` is a classmethod, `D(B, X)` reaching `B`'s data.
    for (const name of Object.getOwnPropertyNames(proto)) {
        if (name === "constructor" || Object.prototype.hasOwnProperty.call(cls, name)) continue;
        __pyClassObjReresolve(cls, name, __pyMroDefiner(cls, name, null));
    }
    // 609c: shield the representation's JS methods from a colliding Python method (D3), then
    // register the base (I7′, the two-sided cross-build check).
    if (proto.__pysub__ !== undefined) {
        __pySubShield(cls);
        __pySubClassCreated(cls);
    }
    // Round-3 pythonic sweep: iteration-protocol bridges. A class
    // defining __iter__ becomes JS-iterable (for-of, list(), spread,
    // Array.from); a class defining __next__ gets a JS-iterator `next`
    // adapter (StopIteration → done), so `__iter__(self): return self`
    // iterators work end-to-end.
    if (typeof proto.__iter__ === "function" && !proto[Symbol.iterator]) {
        Object.defineProperty(proto, Symbol.iterator, {
            // jsc1 R4 (#528, RCA M4e): THE iterator-result authority (a non-iterator `__iter__` result is
            // CPython's "iter() returned non-iterator" TypeError, never a recursive re-ask)
            value() { return __pySubIterResult(__pyFnCall(__pyExcHost(this.__iter__), this)); },
            writable: true,
            configurable: true,
        });
    }
    if (typeof proto.__next__ === "function" && typeof proto.next !== "function") {
        Object.defineProperty(proto, "next", {
            value() {
                try {
                    return { value: __pyFnCall(__pyExcHost(this.__next__), this), done: false };
                } catch (e) {
                    if (__pyIsStopIter(e)) return { value: undefined, done: true }; // (jsc1 R4 M4e: a subclass too)
                    throw e;
                }
            },
            writable: true,
            configurable: true,
        });
    }
    return cls;
}

function __pySuperChainMro(ctor) {
    const mro = [];
    for (let c = ctor; typeof c === "function" && c !== Function.prototype && c !== PyObject; c = Object.getPrototypeOf(c)) {
        mro[mro.length] = c;
    }
    mro[mro.length] = PyObject;
    return mro;
}

export function __pySuper(startCls, inst) {
    // A.11 R26: the explicit `super(type, obj)` form validates its arguments
    // like CPython — `type` must be a class, `obj` an instance or subclass.
    if (typeof startCls !== "function" || (startCls.__pytype__ !== true && startCls.prototype === undefined)) {
        const e = new Error(`super() argument 1 must be a type, not ${__pyTypeName(startCls)}`);
        e.name = "TypeError"; throw e;
    }
    const okInst = inst !== null && inst !== undefined
        && (__pyIsInstance(inst, startCls)
            || (typeof inst === "function"
                && (inst === startCls || (Array.isArray(inst.__mro__) && __pyFnCall(__pyExcHost(inst.__mro__.indexOf), inst.__mro__, startCls) >= 0))));
    if (!okInst) {
        const what = typeof inst === "function"
            ? `type ${inst.__name__ || inst.name}` : `instance of ${__pyTypeName(inst)}`;
        const e = new Error(`super(type, obj): obj (${what}) is not an instance or subtype of type (${startCls.__name__ || startCls.name}).`);
        e.name = "TypeError"; throw e;
    }
    // r1 B3: the MRO is the receiver's TYPE's -- a class receiver (`super().__new__(cls, ...)` in
    // a `__new__`, a classmethod's `super()`) IS that type (its `.constructor` is `Function`)
    const ctor = typeof inst === "function" && Array.isArray(inst.__mro__) ? inst : __pyTypeOf(inst);
    // fmtproto1 r2 (M5): a class without an MRO of its own (a `@dataclass` compiles to a plain JS class) linearises
    // as its JS class chain, ending in `object` as every CPython MRO does (`object.__format__` is found through it)
    const mro = ctor && ctor.__mro__ ? ctor.__mro__ : __pySuperChainMro(ctor);
    const idx = __pyFnCall(__pyExcHost(mro.indexOf), mro, startCls);
    const after = idx >= 0 ? __pyFnCall(__pyExcHost(mro.slice), mro, idx + 1) : [];
    // (the super object is a Python value the runtime makes here: stamped at creation, CPython
    // `Objects/typeobject.c:super_new` -> `PyType_GenericAlloc`; the stamp is a private field of the Proxy object
    // itself, defined without running any of its traps)
    return __PY_STAMP_classes.fresh(new Proxy(Object.create(null), {
        get(_t, prop) {
            if (prop === __PY_SUPER_BRAND) return true; // #530 r3: runtime.js __PY_SUPER
            for (const c of after) {
                // 609c I4: a builtin base answers with its OWN implementation, the instance's
                // overrides bypassed (`super().__init__(it)`, `super().__setitem__(k, v)`)
                const bk = __pyBuiltinKindOf(c);
                if (bk !== null) {
                    if (prop === "__new__") return (c, ...a) => __pyBaseCall(bk, "__new__", c, a); // M2 (I3)
                    // #530 r3: a public name of the builtin -- THE table authority, by its CPython
                    // kind (`super(F, F(0)).fromhex('1')` builds an F; `super(I, I(5)).real` is the
                    // stored value, never a callable), before the protocol-name forwarder
                    if (typeof prop === "string") {
                        const tv = __pySuperTableAttr(bk, prop, inst, ctor);
                        if (tv !== undefined) return tv;
                    }
                    if (typeof prop === "string" && (($r) => __pyFnCall(__pyExcHost($r.includes), $r, prop))(__pySubBuiltinNames(bk))) {
                        return (...a) => __pyBaseCall(bk, prop, inst, a);
                    }
                    continue;
                }
                if (!c || !c.prototype) continue;
                if (!Object.prototype.hasOwnProperty.call(c.prototype, prop)) continue;
                // Skip flattened (mixed-in) copies — cooperative super() must
                // dispatch to the next class that GENUINELY defines `prop` in
                // its body, so a diamond's shared branch is not skipped.
                const mixed = Object.prototype.hasOwnProperty.call(c.prototype, __PY_MIXIN)
                    ? c.prototype[__PY_MIXIN]
                    : null;
                if (mixed && typeof prop === "string" && __pyFnCall(__pyExcHost(mixed.has), mixed, prop)) continue;
                const val = c.prototype[prop];
                if (typeof val !== "function") return val;
                // sweep18b A27: a CLASS receiver (`super()` in a classmethod) -- super_getattro calls
                // `tp_descr_get(res, NULL, starttype)`, and a classmethod's `cm_descr_get` binds its function to
                // that type, the class itself (the instance slot would bind `type(cls)`, the metatype)
                if (ctor === inst) {
                    // (the classmethod slot's own function: runtime.js `__pyClassMethodSlot`, the registered symbol
                    // `pyths.cmfunc`; read here by its registry key, so the inline runtime declares no new name)
                    const cmf = val[Symbol.for("pyths.cmfunc")];
                    if (cmf !== undefined) return Object.preventExtensions(__pyBindOf(cmf, inst));
                }
                // #490 R1.6e: a bound super() method keeps its (func, self)
                // stamps, so keyword calls bind by the method's own metadata.
                // THE bound-method stamp (runtime.js __pyBoundStamp) — eq + hash
                // key on it; non-extensible like every bound method (__pyBind).
                return Object.preventExtensions(__pyBindOf(val, inst));
            }
            return undefined;
        },
    }));
}

// The builtin type names THE sentinel path of isinstance() knows (the codegen lowers `isinstance(x, list)` to the
// string "list"); any other string is a user VALUE, which CPython rejects as arg 2.
const __PY_ISINST_NAMES = new Set(["list", "range", "tuple", "str", "bool", "int", "float", "dict", "set", "frozenset",
    "complex", "bytes", "bytearray", "NoneType", "ellipsis", "object"]);
// CPython's PyType_Check for a classinfo VALUE: a type object, a compiled / runtime class, a standard-library class
// the runtime implements as a generator function (the table records its CPython type), the builtin `type`.
function __pyIsClassValue(c) {
    if (c === pyType) return true;
    if (c !== null && typeof c === "object") return typeof c.__name__ === "string" && __pyTypeOf(c)?.name === "__PyTypeObj";
    if (typeof c !== "function") return false;
    if (c.__pytype__ === true || c.__mro__ !== undefined || c === TypeError || c === Error || c.prototype instanceof Error) return true;
    const o = __lincObjOf(c);
    if (o !== undefined) return o[3] === "type" || o[3] === "ABCMeta";
    return /^class[\s{(]/.test(Function.prototype.toString.call(c));
}
const __ISINST_ARG2 = "isinstance() arg 2 must be a type, a tuple of types, or a union";
export function __pyIsInstance(obj, cls) {
    if (typeof cls === "string") {
        if (!__PY_ISINST_NAMES.has(cls)) throw new TypeError_(__ISINST_ARG2);
        return __pyIsInstanceName(obj, cls);
    }
    return __pyIsInstanceOf(obj, cls);
}
function __pyIsInstanceName(obj, cls) {
    // Builtin TYPE names arrive as string sentinels (the codegen lowers
    // isinstance(x, list) to __pyIsInstance(x, "list") — `list` has no JS
    // value). Documented residual: whole floats report as int, and unmarked
    // (derived) tuples report as list — both fundamental to representing
    // Python ints/floats/tuples as bare JS numbers/arrays at runtime.
    // (#215: `isinstance(True, int)` now correctly True — bool ⊆ int.)
    if (typeof cls === "string") {
        switch (cls) {
            case "list": return Array.isArray(obj) && !obj.__pytuple__ && obj[__PY_RANGE] === undefined;
            case "range": return Array.isArray(obj) && obj[__PY_RANGE] !== undefined; // A.11 R19
            case "tuple": return Array.isArray(obj) && !!obj.__pytuple__;
            // 609c M2: a str / int / float box is an instance of its base (I1)
            case "str": return typeof obj === "string" || (obj !== null && typeof obj === "object" && obj[__PY_SUBKIND] === "str");
            case "bool": return typeof obj === "boolean";
            // bool is a subclass of int in Python, so a boolean is an int.
            case "int": return typeof obj === "boolean" || typeof obj === "bigint" || (typeof obj === "number" && Number.isInteger(obj))
                || (obj !== null && typeof obj === "object" && obj[__PY_SUBKIND] === "int");
            case "float": return (typeof obj === "number" && !Number.isInteger(obj))
                || (obj != null && (obj.__pyfloat__ === true || obj[__PY_SUBKIND] === "float"));
            case "dict": return obj !== null && typeof obj === "object" && (Object.getPrototypeOf(obj) === Object.prototype || obj instanceof Map);
            // port: Objects/setobject.c -- PySet_Type and PyFrozenSet_Type are unrelated (neither is in the
            // other's MRO); the `__pyfrozen__` brand (inherited by a frozenset subclass) tells the kinds apart
            case "set": return obj instanceof Set && obj.__pyfrozen__ !== true;
            case "frozenset": return obj instanceof Set && obj.__pyfrozen__ === true;
            // 609c: `complex` is a type object (its instances carry the complex brand)
            case "complex": return obj != null && obj.__pycomplex__ === true;
            // Bytes authority: bytearray is NOT a bytes subclass in CPython,
            // so each name matches exactly its own kind.
            case "bytes": return __pyBytesKind(obj) === "bytes";
            case "bytearray": return __pyBytesKind(obj) === "bytearray";
            case "NoneType": return obj === null || obj === undefined;
            // #529: the Ellipsis singleton's type.
            case "ellipsis": return obj === __pyEllipsis;
            // Everything is an instance of object in Python.
            case "object": return true;
        }
        return false;
    }
}
function __pyIsInstanceOf(obj, cls) {
    // lincint T1: `isinstance(x, type)`: the class asked about is the builtin `type` value (`pyType`): THE
    // type authority decides (it fell to `x instanceof pyType`, False for every value)
    if (cls === pyType) return __pyIsTypeValue(obj);
    // Interned CALLABLE type objects (int/list/dict/object/… as VALUES —
    // runtime.js __pyType* singletons) dispatch through the string path.
    if (typeof cls === "function" && cls.__pytype__ === true) {
        // 609a: a builtin ITERATOR type (`map` / `filter` / `zip` /
        // `enumerate` / `reversed`) matches by identity with the iterator
        // object's prototype type slot (runtime.js __PyIterBase).
        if (cls.__pyitertype__ === true) return obj != null && obj.__pytypeobj__ === cls;
        return __pyIsInstanceName(obj, cls.__name__);
    }
    // `type(x)` for a builtin returns an interned type OBJECT (__PyTypeObj)
    // whose __name__ is the CPython type name, not a JS constructor. Route
    // `isinstance(x, type(x))` through the string path via that name.
    if (cls !== null && typeof cls === "object" && typeof cls.__name__ === "string" && __pyTypeOf(cls)?.name === "__PyTypeObj") {
        // 609a: an interned unnamed builtin type (`list_iterator`, `generator`,
        // `dict_keys`, …) is matched by IDENTITY with the object's type —
        // `isinstance(x, type(x))` holds for every value.
        if (obj !== undefined && pyType(obj) === cls) return true;
        return __pyIsInstanceName(obj, cls.__name__);
    }
    // a TUPLE of classinfos (the codegen passes a tuple literal as a plain array): each item is judged in turn, so a
    // bad item raises unless an earlier one matched (CPython object_isinstance)
    if (Array.isArray(cls)) {
        for (const c of cls) { if (__pyIsInstance(obj, c)) return true; }
        return false;
    }
    if (!__pyIsClassValue(cls)) throw new TypeError_(__ISINST_ARG2);
    if (obj == null) return false;
    // an exception object against an exception class (the builtin `TypeError` VALUE is the JS global):
    // THE exception-class authority (runtime.js `__pyExcIs`: `PyType_IsSubtype` over the complete MRO, a class of
    // either runtime copy, a native / name-tagged runtime error by its class)
    if (obj instanceof Error && typeof cls === "function" && (cls === TypeError || cls.prototype instanceof Error)) {
        return __pyExcForeignIs(obj, cls);
    }
    if (cls === TypeError) cls = __pyTypeErrorClass();
    try { if (obj instanceof cls) return true; } catch (_e) {}
    const ctor = __pyTypeOf(obj);
    const mro = ctor && ctor.__mro__ ? ctor.__mro__ : null;
    return !!(mro && __pyFnCall(__pyExcHost(mro.indexOf), mro, cls) >= 0);
}

// autotester arguments: keyword form of __pyClassCall. Statics and
// classmethods bind keywords against their own metadata; a plain instance
// method called UNBOUND (`A.__init__(self, y, x, m=n, ...)`) carries self
// as the FIRST positional, which its __pyparams__ metadata does not list —
// bind keywords against the remaining positionals and re-prepend self.
export function __pyClassCallKw(cls, name, pos, kw) {
    pos = __pyPosArgs(pos); // J1 r4: a postponed lone `*` (runtime.js)
    const s = __pyClassStatic(cls, name);
    if (typeof s === "function" && /^class[\s{(]/.test(Function.prototype.toString.call(s))) {
        return new s(...__pyKwArgs(s, pos, kw));
    }
    if (typeof s === "function") {
        // (a host-called coroutine function held as a class attribute: its deferred twin, `__pyExcHostDef`)
        return __pyFnApply(__pyExcHost(s), cls, __pyKwArgs(s, pos, kw));
    }
    const m = cls.prototype ? cls.prototype[name] : undefined;
    if (typeof m === "function") {
        // __init__ metadata may live on the CLASS object (the emitter's
        // post-class assignments) rather than the prototype method.
        // BG-1: the metadata of the function that RUNS; the class-level
        // fallback is OWN-only (never another class's inherited static).
        const meta = Object.prototype.hasOwnProperty.call(m, "__pyparams__") ? m
            : (Object.prototype.hasOwnProperty.call(cls, "__pyparams__") ? cls : m);
        return __pyFnCall(__pyExcHost(m), pos[0], ...__pyKwArgs(meta, __pyFnCall(__pyExcHost(pos.slice), pos, 1), kw));
    }
    const e = new Error(`type object '${cls.__name__ ?? cls.name}' has no attribute '${name}'`);
    e.name = "AttributeError";
    throw e;
}

// autotester classes: issubclass() over compiled classes (via __mro__ /
// the prototype chain), interned builtin type objects (runtime.js
// __pyType* singletons / string sentinels), tuples of classinfos, and the
// CPython special cases (everything subclasses object; bool ⊆ int).
// A.11 R9: the builtin type names the codegen passes as string SENTINELS
// (`issubclass(x, list)` → "list"); any other string is a user VALUE and is
// CPython's TypeError, never a type.
const __PY_TYPE_SENTINELS = new Set(["int", "float", "str", "bool", "list", "tuple", "dict", "set", "frozenset",
    "bytes", "bytearray", "NoneType", "ellipsis", "object", "complex", "type", "slice", "range"]);
export function __pyIsSubclass(cls, info) {
    // jsc1 R3 (#545): the builtin `TypeError` VALUE (the JS global) is THE runtime TypeError class
    if (cls === TypeError) cls = __pyTypeErrorClass();
    if (info === TypeError) info = __pyTypeErrorClass();
    // CPython type name of a builtin classinfo, else null.
    const tyName = (c) => {
        if (typeof c === "string") return __PY_TYPE_SENTINELS.has(c) ? c : null;
        if (typeof c === "function" && c.__pytype__ === true) return c.__name__;
        if (c !== null && typeof c === "object" && typeof c.__name__ === "string"
            && __pyTypeOf(c)?.name === "__PyTypeObj") return c.__name__;
        return null;
    };
    const cn = tyName(cls);
    if (cn === null && !__pyIsClassValue(cls)) {
        const e = new Error("issubclass() arg 1 must be a class");
        e.name = "TypeError"; throw e;
    }
    // Tuple form: any match wins.
    if (info !== null && typeof info === "object" && typeof info[Symbol.iterator] === "function") {
        for (const c of info) { if (__pyIsSubclass(cls, c)) return true; }
        return false;
    }
    const ci = tyName(info);
    if (ci === null && !__pyIsClassValue(info)) {
        const e = new Error("issubclass() arg 2 must be a class, a tuple of classes, or a union");
        e.name = "TypeError"; throw e;
    }
    if (ci === "object") return true; // everything is a subclass of object
    if (cn !== null) {
        // builtin type vs builtin type: identity + the bool ⊆ int special case.
        if (ci === null) return false;
        return cn === ci || (cn === "bool" && ci === "int");
    }
    // 609c I1: a builtin-subclass class subclasses its builtin base (`issubclass(L, list)`)
    if (ci !== null && typeof cls === "function") {
        const mro = cls.__mro__;
        if (Array.isArray(mro) && mro.some((c) => __pyBuiltinKindOf(c) === ci)) return true;
        if (cls.prototype != null && __pySubKind(cls.prototype) === ci) return true;
    }
    // an exception class against an exception class: THE exception-class authority (runtime.js
    // `__pyExcSubtype`: the complete MRO, a class of either runtime copy)
    if (typeof info === "function" && info.prototype instanceof Error
        && (cls === info || (typeof cls === "function" && cls.prototype instanceof Error))) {
        return cls === info || __pyExcForeignSub(cls, info);
    }
    // compiled/user class cls
    if (typeof info === "function" && info.__pytype__ !== true) {
        if (cls === info) return true;
        const mro = cls.__mro__;
        if (mro && __pyFnCall(__pyExcHost(mro.indexOf), mro, info) >= 0) return true;
        let p = cls;
        while ((p = Object.getPrototypeOf(p))) {
            // jsc1 R3 (#545): a class deriving from the JS-global TypeError derives from THE runtime TypeError
            if (p === TypeError) p = __pyTypeErrorClass();
            if (p === info) return true;
        }
        return false;
    }
    return false; // user class never subclasses a builtin type name
}

// Round-3 pythonic sweep: Python class attributes. The attribute lives on
// the class object (static chain gives subclass fallthrough for
// `Sub.attr`); a live prototype accessor makes instances read through and
// turns instance assignment into an own-property shadow — Python's
// attribute lookup semantics.
// autotester properties: the `property(fget, fset)` BUILTIN as a value —
// `x = property(getX, setX)` in a class body. Returns a marked descriptor
// record; __pyClassAttr installs it as a real accessor pair.
export function pyProperty(fget, fset, fdel, doc) {
    const p = { __pyproperty__: true, fget, fset, fdel, doc };
    __PY_STAMP_classes.own(p); // the creation stamp (read by `__pyMade`)
    return p;
}
__lincRegisterBuiltins(() => ({ property: pyProperty })); // the builtin NAME's function object

export function __pyClassAttr(cls, name, value) {
    __pyClassAttrSet(cls, name, value);
    // THE class-namespace update step (runtime.js `__pyTypeModified`, CPython's `type_setattro` -> `type_modified`):
    // the name is now a genuine entry of `cls`, never a flattened copy, and `cls` and every class derived from it
    // re-resolve it
    const proto = cls.prototype;
    if (proto != null && Object.prototype.hasOwnProperty.call(proto, __PY_MIXIN)) __pyFnCall(__pyExcHost(proto[__PY_MIXIN].delete), proto[__PY_MIXIN], name);
    __pyTypeModified(cls, name);
}
__pyRegisterClassAttrStore(__pyClassAttr);
function __pyClassAttrSet(cls, name, value) {
    // A.11 C11 r3 (B-r2-1/B-r2-2): a class-body ALIAS of a compiled method
    // (`g = f`, `__str__ = __repr__`) IS a method: the prototype gets the
    // SAME data slot a `def g` would (the method object itself -- same
    // callee, `this` receiver, the direct `obj.g()` fast path), and the
    // class object gets THE method view (`X.g is X.f`). A subclass created
    // later flattens it like any method, so `Sub.g = v` replaces Sub's own
    // slot only.
    // r1 B5 (D3): a protocol dunder, or a JS-named method of a builtin-subclass class (shielded),
    // goes through THE post-creation installer (the type slot every implicit lookup reads, and
    // every derived class's flattened copy); class metadata and plain attributes keep the arms below
    if (__pyClassProtoAssign(cls, name, value, __PY_MIXIN)) {
        if (typeof value === "function" && value[__PY_THIS_METHOD] === true) __pyMethodSlot(cls, name);
        return;
    }
    if (typeof value === "function" && value[__PY_THIS_METHOD] === true) {
        Object.defineProperty(cls.prototype, name, { value, writable: true, enumerable: false, configurable: true });
        __pyMethodSlot(cls, name);
        return;
    }
    // Cls.attr reads the raw value (property object incl.); `__proto__` is defined, never assigned (the host's
    // `__proto__` setter would change the class object's chain instead of storing the class value)
    // a name the JS class constructor owns or inherits (`name`, `length`, `arguments`, ...: runtime.js
    // `__PY_FN_HOST_NAMES`) is defined as well: an assignment would hit the host's read-only own property or its
    // accessor. `prototype` cannot be the class's: the engine's own is not configurable; nor can an exception
    // class's `name`: every instance owns the runtime's `name` slot, which would answer `e.name` (keyed refusals).
    if (name === "prototype" || (name === "name" && cls.prototype instanceof Error)) __pyHostNameRefuse(cls, name);
    if (__PY_FN_HOST_NAMES.has(name)) Object.defineProperty(cls, name, { value, writable: true, enumerable: true, configurable: true });
    else cls[name] = value;
    if (value !== null && typeof value === "object" && value.__pyproperty__) {
        // a data descriptor added to a namespace that may already have instances: every shape record is stale
        // (runtime.js `__pyShapeChanged`, CPython's `PyType_Modified`)
        __pyShapeChanged();
        Object.defineProperty(cls.prototype, name, {
            get() { return value.fget ? __pyFnCall(__pyExcHost(value.fget), this) : undefined; },
            set(v) {
                if (!value.fset) {
                    const e = new Error("can't set attribute");
                    e.name = "AttributeError";
                    throw e;
                }
                __pyFnCall(__pyExcHost(value.fset), this, v);
            },
            configurable: true,
        });
        return;
    }
    Object.defineProperty(cls.prototype, name, {
        get() { return cls[name]; },
        set(v) { Object.defineProperty(this, name, { value: v, writable: true, enumerable: true, configurable: true }); },
        configurable: true,
    });
    // a CLASS VALUE slot (runtime.js `__PY_CLASS_VALUE_GET`): an instance read binds what it yields
    Object.getOwnPropertyDescriptor(cls.prototype, name).get[__PY_CLASS_VALUE_GET] = true;
}

// The class-object entry `Cls.name(...)` calls: `cls[name]`, unless that read meets a HOST member of the JS class
// constructor (runtime.js `__pyFnHostMember`: a subclass's own `name` / `length` shadows its base's static of that
// name on the JS chain). Then the first class of the MRO that holds the name itself answers (`_PyType_Lookup`).
function __pyClassStatic(cls, name) {
    if (!__pyFnHostMember(cls, name)) return cls[name];
    const mro = cls.__mro__;
    if (mro !== null && mro !== undefined) {
        for (const B of mro) {
            if (typeof B === "function" && Object.hasOwn(B, name) && !__pyFnHostMember(B, name)) return B[name];
        }
    }
    return undefined;
}

// Round-3 pythonic sweep: calling through a class object,
// `Cls.method(self, ...)` (unbound-method style) / `Cls.static(...)` /
// `Cls.classmethod(...)`. Statics and classmethods resolve on the class
// (static chain → `this` stays the class); plain methods resolve on the
// prototype with the first argument as `self`.
export function __pyClassCall(cls, name, args) {
    const s = __pyClassStatic(cls, name);
    // autotester classes: a NESTED class installed as a class attribute
    // (`Outer.Inner(...)`) must construct with `new` — a plain call throws
    // "Class constructor cannot be invoked without 'new'".
    if (typeof s === "function" && __pyIsClassObj(s)) {
        return new s(...args);
    }
    // (a host-called coroutine function held as a class attribute: its deferred twin, `__pyExcHostDef`)
    if (typeof s === "function") return __pyFnApply(__pyExcHost(s), cls, args);
    // A.11 C11 (#540): a callable INSTANCE stored as a class attribute
    // (`f8 = A(8)`; `C.f8(13)`) calls its `__call__` -- through the one call
    // authority (it also raises CPython's "'X' object is not callable").
    if (s !== null && typeof s === "object") return __pyCall(s, args);
    const m = cls.prototype[name];
    if (typeof m === "function") return __pyFnCall(__pyExcHost(m), args[0], ...__pyFnCall(__pyExcHost(args.slice), args, 1));
    const e = new Error(`type object '${cls.__name__ ?? cls.name}' has no attribute '${name}'`);
    e.name = "AttributeError";
    throw e;
}

//# sourceMappingURL=classes.js.map
