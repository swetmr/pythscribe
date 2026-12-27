// THE cross-copy exception test (runtime.js __pyExcForeignIs / __pyExcForeignSub). Under `pyths run`
// the runtime is INLINED into the program while stdlib modules (json, ...) load the materialized
// package: two copies of every exception class, so an exception a stdlib module raises is never
// `instanceof` the program's classes. Two copies are loaded here the same way (a second module
// instance via a distinct URL), and the program-side checks -- the static `except <builtin>` leg,
// __pyExcMatch (a run-time except value), isinstance() and issubclass() -- must see the foreign
// exception exactly as CPython would: by its class chain's builtin ancestry, never by a same-copy
// class that merely shares a name.
import { test } from "node:test";
import assert from "node:assert/strict";
import * as A from "./index.js";

const B = await import(new URL("./runtime.js?copy=foreign", import.meta.url).href);
const json = await import(new URL("./stdlib/json.js", import.meta.url).href);

class ForeignSub extends B.ValueError {
    static __name__ = "ForeignSub";
}

test("a foreign builtin / stdlib subclass matches its builtin ancestry", () => {
    for (const e of [new B.ValueError("x"), new ForeignSub("y")]) {
        assert.equal(e instanceof A.ValueError, false, "the premise: two copies");
        assert.equal(A.__pyExcForeignIs(e, A.ValueError), true);
        assert.equal(A.__pyExcForeignIs(e, A.Exception), true);
        assert.equal(A.__pyExcForeignIs(e, A.BaseException), true);
        assert.equal(A.__pyExcMatch(e, A.ValueError), true);
        assert.equal(A.__pyExcMatch(e, [A.KeyError, A.ValueError]), true);
        assert.equal(A.__pyIsInstance(e, A.ValueError), true);
        assert.equal(A.__pyIsInstance(e, A.Exception), true);
        assert.equal(A.__pyIsSubclass(e.constructor, A.ValueError), true);
    }
});

test("a foreign exception never matches an unrelated builtin", () => {
    for (const e of [new B.ValueError("x"), new ForeignSub("y"), new B.KeyError("k")]) {
        const isKey = e instanceof B.KeyError;
        assert.equal(A.__pyExcForeignIs(e, A.ArithmeticError), false);
        assert.equal(A.__pyExcForeignIs(e, A.TypeError), false);
        assert.equal(A.__pyExcForeignIs(e, TypeError), false); // the builtin `TypeError` VALUE
        assert.equal(A.__pyExcForeignIs(e, A.LookupError), isKey);
        assert.equal(A.__pyExcMatch(e, A.ZeroDivisionError), false);
        assert.equal(A.__pyIsInstance(e, A.KeyError), isKey);
        assert.equal(A.__pyIsSubclass(e.constructor, A.LookupError), isKey);
    }
});

test("a same-copy object never takes the cross-copy path", () => {
    // a compiled user class that SHARES a builtin's name but derives from Exception: CPython says it is
    // not a ValueError, and its same-copy chain (no foreign ancestry) must keep it so
    class ValueError extends A.Exception {
        static __name__ = "ValueError";
    }
    const e = new ValueError("u");
    assert.equal(A.__pyExcForeignIs(e, A.ValueError), false);
    assert.equal(A.__pyIsInstance(e, A.ValueError), false);
    assert.equal(A.__pyIsSubclass(ValueError, A.ValueError), false);
    // a host error no Python class stands for is not an instance of any builtin; a name-tagged
    // plain Error IS the class its name denotes (the class authority, below)
    assert.equal(A.__pyExcForeignIs(new RangeError("r"), A.Exception), false);
    const tagged = new Error("t");
    tagged.name = "ValueError";
    assert.equal(A.__pyExcForeignIs(tagged, A.ValueError), true);
    assert.equal(A.__pyExcForeignIs(tagged, A.KeyError), false);
});

test("json.JSONDecodeError is a ValueError (same copy here; the foreign copy is ForeignSub above)", () => {
    let e;
    try {
        json.loads("[1,]");
    } catch (x) {
        e = x;
    }
    assert.ok(e instanceof json.JSONDecodeError);
    assert.equal(A.__pyExcMatch(e, A.ValueError), true);
    assert.equal(A.__pyIsInstance(e, A.ValueError), true);
    assert.equal(A.__pyIsSubclass(json.JSONDecodeError, A.ValueError), true);
    assert.equal(A.__pyIsSubclass(json.JSONDecodeError, A.KeyError), false);
    assert.equal(String(e.message), "Illegal trailing comma before end of array: line 1 column 3 (char 2)");
});

// ---------------------------------------------------------------------------------------------
// THE class authority (runtime.js __pyExcClassOf). An error that no exception class of this runtime
// constructed (a plain Error tagged with a builtin's name, the engine's own TypeError / SyntaxError or a
// host subclass of them, a frozen host error, an instance of the other runtime copy's builtin class, a
// value handed over without a compiled catch) has ONE Python class per observing copy, read by every
// observer (type(), __class__, isinstance, a dynamic except, a class pattern). The object itself is never
// changed: another copy, the host program and a frozen object keep exactly what they hold.
function nameTagged(name, message) {
    const e = new Error(message);
    e.name = name;
    return e;
}
function snapshot(e) {
    return [Object.getPrototypeOf(e), e.name, Object.prototype.hasOwnProperty.call(e, "args"), Object.isFrozen(e)];
}

test("class authority: a name-tagged plain Error is the class of that name; the object is unchanged", () => {
    for (const [name, cls] of [["ZeroDivisionError", A.ZeroDivisionError], ["OverflowError", A.OverflowError],
        ["TypeError", A.TypeError_], ["AttributeError", A.AttributeError], ["ValueError", A.ValueError],
        ["SyntaxError", A.SyntaxError_], ["UnicodeEncodeError", A.UnicodeEncodeError]]) {
        const e = nameTagged(name, "m");
        const before = snapshot(e);
        // the catch entry delivers THE runtime exception of that name (a new object: args, str(), chaining), and
        // never changes the object it was handed; a Unicode error (whose __init__ parses CPython's arguments)
        // cannot be rebuilt from a message and is delivered as it is
        const caught = A.__pyNormExc(e);
        if (cls.prototype instanceof A.UnicodeError) {
            assert.equal(caught, e, "a Unicode error is delivered as it is");
        } else {
            assert.equal(caught instanceof cls && caught.constructor === cls, true, "the catch entry builds the class");
            assert.equal(A.pyStr(caught), "m");
        }
        assert.deepEqual(snapshot(e), before, "and does not change the object it was handed");
        // the object itself, observed without a catch (a value handed over): the class authority
        assert.equal(A.pyType(e), cls);
        assert.equal(A.pyType(e), A.pyType(e), "type(e) is type(e)");
        assert.equal(A.__pyIsInstance(e, cls), true);
        assert.equal(A.__pyIsInstance(e, A.Exception), true);
        assert.equal(A.__pyIsInstance(e, [A.KeyError, cls]), true);
        assert.equal(A.__pyIsInstance(e, A.KeyError), false);
        assert.equal(A.__pyExcMatch(e, cls), true);
        assert.equal(A.__pyExcMatch(e, A.KeyError), false);
    }
});

test("class authority: the engine's TypeError, a host subclass of it and a frozen one", () => {
    let host;
    try { (void 0)(); } catch (e) { host = e; }
    class HostTypeError extends TypeError {}
    for (const e of [host, new HostTypeError("host"), Object.freeze(new TypeError("frozen"))]) {
        const before = snapshot(e);
        let r;
        assert.doesNotThrow(() => { r = A.__pyNormExc(e); }, "catch entry never throws");
        assert.equal(r, e);
        assert.deepEqual(snapshot(e), before);
        assert.equal(e instanceof globalThis.TypeError, true, "host identity kept");
        assert.equal(A.pyType(e), A.TypeError_);
        assert.equal(A.__pyIsInstance(e, A.TypeError_), true);
        assert.equal(A.__pyIsInstance(e, [A.ValueError, A.TypeError_]), true);
        assert.equal(A.__pyIsInstance(e, A.ValueError), false);
        assert.equal(A.__pyExcMatch(e, A.TypeError_), true);
        assert.equal(A.__pyExcMatch(e, A.ValueError), false);
        // a hand-written JS caller may pass the host `TypeError` value itself
        assert.equal(A.__pyExcForeignIs(e, TypeError), true);
        assert.equal(A.__pyIsInstance(e, TypeError), true);
    }
    // an own instance never matches an unrelated class through the by-name fallback
    class ValueError extends A.Exception { static __name__ = "ValueError"; static __qualname__ = "ValueError"; }
    assert.equal(A.__pyExcMatch(new ValueError("u"), A.ValueError), false);
    assert.equal(A.__pyExcMatch(new A.KeyError("k"), A.ValueError), false);
    // a host ReferenceError is a NameError: it never matches ReferenceError
    let undef;
    try { no_such_name_here; } catch (x) { undef = x; }
    assert.equal(A.__pyExcMatch(undef, A.ReferenceError_), false);
    assert.equal(A.__pyExcMatch(undef, A.NameError), true);
});

test("catch entry: a host attribute miss is still the AttributeError the host-error normaliser makes", () => {
    let host;
    try { null.x; } catch (e) { host = e; }
    const r = A.__pyNormExc(host);
    assert.equal(r, host);
    assert.equal(r instanceof A.AttributeError, true);
    assert.equal(r instanceof A.TypeError_, false);
    assert.equal(r.message, "'NoneType' object has no attribute 'x'");
    // frozen: delivered as it is (a TypeError to every observer), never a throw from the catch entry
    let f;
    try { null.y; } catch (e) { f = Object.freeze(e); }
    assert.equal(A.__pyNormExc(f), f);
});

test("class authority: a retained alias keeps its class on BOTH sides of a copy boundary", () => {
    for (const [mk, a, b] of [[() => new B.ValueError("v"), A.ValueError, B.ValueError],
        [() => new B.TypeError("t"), A.TypeError_, B.TypeError],
        [() => new B.KeyError("k"), A.KeyError, B.KeyError],
        [() => new B.UnicodeEncodeError("utf-8", "x", 0, 1, "r"), A.UnicodeEncodeError, B.UnicodeEncodeError],
        [() => new B.SyntaxError("s"), A.SyntaxError_, B.SyntaxError],
        [() => new A.ValueError("w"), B.ValueError, A.ValueError]]) {
        const e = mk();
        const before = snapshot(e);
        // the other copy catches it (A's catch entry and observers), then the owner looks again
        const owner = e instanceof B.BaseException ? B : A;
        const other = owner === B ? A : B;
        assert.equal(other.__pyNormExc(e), e);
        assert.equal(other.pyType(e), a, "the catching copy sees its own class");
        assert.equal(other.__pyExcMatch(e, a), true);
        assert.deepEqual(snapshot(e), before);
        assert.equal(owner.pyType(e), b, "the owning copy still sees its class");
        assert.equal(e instanceof b, true);
    }
    // a SUBCLASS the other copy (a stdlib module) defines keeps its own class
    const sub = new ForeignSub("s");
    assert.equal(A.__pyNormExc(sub), sub);
    assert.equal(A.pyType(sub), ForeignSub);
    assert.equal(A.__pyIsInstance(sub, A.ValueError), true, "reached through the cross-copy walk");
    // a compiled class of another module that is merely NAMED like a builtin (every compiled class carries
    // an own __qualname__) is the user's class, never the builtin
    class ValueError extends B.Exception { static __name__ = "ValueError"; static __qualname__ = "ValueError"; }
    const user = new ValueError("u");
    assert.equal(A.pyType(user), ValueError);
    assert.equal(A.__pyIsInstance(user, A.ValueError), false);
});

test("class authority: an exception handed over as a VALUE (gather(return_exceptions=True))", async () => {
    const aio = await import(new URL("../asyncio.js", import.meta.url).href);
    const r = await aio.gather(Promise.reject(nameTagged("ZeroDivisionError", "division by zero")),
        Promise.reject(new TypeError("host")), Promise.reject(new B.ValueError("v")), { return_exceptions: true });
    assert.equal(A.pyType(r[0]), A.ZeroDivisionError);
    assert.equal(A.__pyIsInstance(r[0], A.ArithmeticError), true);
    assert.equal(A.pyType(r[1]), A.TypeError_);
    assert.equal(A.pyType(r[2]), A.ValueError);
});

test("class authority: what no Python class stands for keeps the previous fallback", () => {
    // this runtime's own instances (a builtin, a compiled subclass)
    class Mine extends A.ValueError { static __name__ = "Mine"; }
    for (const e of [new A.ValueError("x"), new A.TypeError_("t"), new Mine("m")]) {
        const proto = Object.getPrototypeOf(e);
        assert.equal(A.__pyNormExc(e), e);
        assert.equal(Object.getPrototypeOf(e), proto);
        assert.equal(A.pyType(e), e.constructor);
    }
    // a host error of another kind, an untagged Error, a tag that names no builtin exception
    for (const e of [new RangeError("r"), new Error("plain"), nameTagged("NoSuchError", "n")]) {
        const before = snapshot(e);
        assert.equal(A.__pyNormExc(e), e);
        assert.deepEqual(snapshot(e), before);
        assert.equal(A.__pyIsInstance(e, A.ValueError), false);
        assert.equal(A.__pyExcMatch(e, A.Exception), true, "an unknown error is an Exception (the static rule)");
    }
    // thrown non-Errors
    const bare = Object.create(null);
    const plain = {};
    for (const v of [null, undefined, 5, "s", plain, bare]) assert.equal(A.__pyNormExc(v), v);
    assert.equal(Object.getPrototypeOf(plain), Object.prototype);
});

test("catch entry: a host ReferenceError is still the NameError / UnboundLocalError of the name", () => {
    let undef, tdz;
    try { no_such_name_at_all; } catch (e) { undef = e; }
    try { (() => { x; let x = 1; })(); } catch (e) { tdz = e; }
    const n = A.__pyNormExc(undef);
    assert.equal(n instanceof A.NameError, true);
    assert.equal(n.message, "name 'no_such_name_at_all' is not defined");
    const u = A.__pyNormExc(tdz);
    assert.equal(u instanceof A.UnboundLocalError, true);
    // read as a value without the catch entry: the same classes
    assert.equal(A.pyType(undef), A.NameError);
    assert.equal(A.pyType(tdz), A.UnboundLocalError);
    assert.equal(A.__pyIsInstance(undef, A.ReferenceError_), false);
});

test("the by-name table holds exactly the exported builtin exception tree (both directions)", () => {
    const exported = new Set();
    for (const v of Object.values(A)) {
        if (typeof v === "function" && (v === A.BaseException || v.prototype instanceof A.BaseException)
            && Object.prototype.hasOwnProperty.call(v, "__name__")
            // (a compiled class stamps an own `__qualname__` VALUE; BaseException's own `__qualname__` is an accessor)
            && !("value" in (Object.getOwnPropertyDescriptor(v, "__qualname__") ?? {}))
            && A.__pyExcByName(v.__name__) !== undefined) exported.add(v);
    }
    const builtinNames = ["ArithmeticError", "AssertionError", "AttributeError", "BaseException", "BlockingIOError",
        "BrokenPipeError", "BufferError", "BytesWarning", "ChildProcessError", "ConnectionAbortedError",
        "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "DeprecationWarning", "EOFError",
        "EncodingWarning", "Exception", "FileExistsError", "FileNotFoundError", "FloatingPointError",
        "FutureWarning", "GeneratorExit", "ImportError", "ImportWarning", "IndentationError", "IndexError",
        "InterruptedError", "IsADirectoryError", "KeyError", "KeyboardInterrupt", "LookupError", "MemoryError",
        "ModuleNotFoundError", "NameError", "NotADirectoryError", "NotImplementedError", "OSError",
        "OverflowError", "PendingDeprecationWarning", "PermissionError", "ProcessLookupError",
        "PythonFinalizationError", "RecursionError", "ReferenceError", "ResourceWarning", "RuntimeError",
        "RuntimeWarning", "StopAsyncIteration", "StopIteration", "SyntaxError", "SyntaxWarning", "SystemError",
        "SystemExit", "TabError", "TimeoutError", "TypeError", "UnboundLocalError", "UnicodeDecodeError",
        "UnicodeEncodeError", "UnicodeError", "UnicodeTranslateError", "UnicodeWarning", "UserWarning",
        "ValueError", "Warning", "ZeroDivisionError", "_IncompleteInputError"];
    // every builtin name resolves to an exported class of that __name__
    for (const n of builtinNames) {
        const c = A.__pyExcByName(n);
        assert.equal(typeof c, "function", n);
        assert.equal(c.__name__, n);
        assert.equal(exported.has(c), true, `${n} is exported`);
    }
    // every exported runtime exception class with a builtin name is in the table
    for (const c of Object.values(A)) {
        if (typeof c === "function" && c.prototype instanceof A.BaseException
            && Object.prototype.hasOwnProperty.call(c, "__name__") && builtinNames.includes(c.__name__)) {
            assert.equal(A.__pyExcByName(c.__name__), c, c.__name__);
        }
    }
});

// #619: THE generated subclass-shape sweep of the class authority. CPython: `type(e)` is the object's
// own class (typeobject.c type_call), `isinstance` walks its whole MRO. Every builtin class of the tree x
// every way a JS module can subclass it (a plain `class X extends`, which INHERITS `__name__`; two levels
// deep; the codegen's stamp with `__qualname__`; a subclass that copies the builtin's own `__name__`) x
// the side of the copy boundary it was made on x every observer of the observing copy.
const BUILTINS = Object.values(A).filter((c, i, all) => typeof c === "function"
    && (c === A.BaseException || c.prototype instanceof A.BaseException)
    && Object.prototype.hasOwnProperty.call(c, "__name__") && A.__pyExcByName(c.__name__) === c
    && all.indexOf(c) === i);
function shapes(K, n) {
    class Plain extends K {}
    class Deep extends Plain {}
    class Stamped extends K {}
    Stamped.__name__ = "Stamped";
    Stamped.__qualname__ = "Stamped";
    class SameName extends K {
        static __name__ = n;
    }
    return { exact: K, plain: Plain, deep: Deep, stamped: Stamped, same_name: SameName };
}
function argsFor(K) {
    // a construction CPython accepts for the class (the Unicode errors' __init__ parses its arguments)
    const is = (n) => K.__name__ === n || Object.getPrototypeOf(K).__name__ === n
        || (K.prototype instanceof Error && [...function* () { for (let c = K; c; c = Object.getPrototypeOf(c)) yield c; }()]
            .some((c) => Object.prototype.hasOwnProperty.call(c, "__name__") && c.__name__ === n));
    if (is("UnicodeEncodeError")) return ["utf-8", "x", 0, 1, "r"];
    if (is("UnicodeDecodeError")) return ["utf-8", new A.PyBytes([120]), 0, 1, "r"];
    if (is("UnicodeTranslateError")) return ["x", 0, 1, "r"];
    return ["m"];
}
// the observing copy's isinstance / issubclass: classes.js's for A; for the bare runtime copy B, the same
// exception arm __pyIsInstance ends in (`instanceof`, then __pyExcForeignIs / __pyExcForeignSub)
const isinst = (o, e, U) => (o === A ? A.__pyIsInstance(e, U) : e instanceof U || o.__pyExcForeignIs(e, U));
const issub = (o, C, U) => (o === A ? A.__pyIsSubclass(C, U)
    : C === U || C.prototype instanceof U || o.__pyExcForeignSub(C, U));
test("generated: every builtin x subclass shape x copy side x observer keeps CPython's class", () => {
    assert.ok(BUILTINS.length >= 60, `the tree is enumerated (${BUILTINS.length})`);
    let rows = 0;
    for (const [maker, observer, mk] of [[B, A, "B->A"], [A, B, "A->B"], [A, A, "A->A"]]) {
        const obsBuiltins = new Map(Object.values(observer).filter((c) => typeof c === "function"
            && Object.prototype.hasOwnProperty.call(c, "__name__")).map((c) => [c.__name__, c]));
        for (const K of BUILTINS) {
            const n = K.__name__;
            const KM = maker.__pyExcByName(n); // the maker copy's class of that name
            const KO = observer.__pyExcByName(n); // the observer copy's class of that name
            for (const [sk, C] of Object.entries(shapes(KM, n))) {
                const e = new C(...argsFor(C));
                const want = sk === "exact" ? KO : C; // type(e): the concrete class; only an exact builtin maps
                const id = `${mk} ${n}/${sk}`;
                assert.equal(observer.pyType(e), want, `${id}: type(e)`);
                assert.equal(observer.pyType(e), observer.pyType(e), `${id}: type(e) stable`);
                assert.equal(isinst(observer, e, KO), true, `${id}: isinstance(e, ${n})`);
                assert.equal(isinst(observer, e, C), true, `${id}: isinstance(e, type(e))`);
                assert.equal(observer.__pyExcMatch(e, KO), true, `${id}: except ${n}`);
                assert.equal(issub(observer, C, KO), true, `${id}: issubclass(type(e), ${n})`);
                for (const [un, U] of obsBuiltins) {
                    if (!(U === observer.BaseException || U.prototype instanceof observer.BaseException)) continue;
                    if (observer.__pyExcByName(un) !== U) continue;
                    const isSub = KO === U || KO.prototype instanceof U; // CPython's MRO of the builtin
                    assert.equal(isinst(observer, e, U), isSub, `${id}: isinstance(e, ${un})`);
                    assert.equal(observer.__pyExcMatch(e, U), isSub, `${id}: except ${un}`);
                    assert.equal(issub(observer, C, U), isSub, `${id}: issubclass(type(e), ${un})`);
                    rows += 3;
                }
                rows += 6;
            }
        }
    }
    assert.ok(rows > 50000, `rows ${rows}`);
});

// #619: the edges of the class authority every observer reads (each one a branch of __pyExcClassOf /
// __pyExcForeignWalk / __pyExcForeignBuiltin that the subclass sweep above does not reach)
test("class authority edges: host chains, identity, an exhausted walk, a non-class argument", () => {
    // a host chain: the name decides; a non-string name is no class; an engine ReferenceError with no message is NameError
    const odd = new Error("x");
    odd.name = 5;
    assert.equal(A.__pyExcForeignIs(odd, A.Exception), false);
    assert.equal(A.pyType(new ReferenceError()), A.NameError);
    assert.equal(A.pyType(new ReferenceError("x is not defined")), A.NameError);
    assert.equal(A.pyType(new ReferenceError("Cannot access 'x' before initialization")), A.UnboundLocalError);
    // issubclass against a non-class is false; the host `TypeError` VALUE stands for the runtime's TypeError
    assert.equal(A.__pyExcForeignSub(B.ValueError, 5), false);
    assert.equal(A.__pyExcForeignIs(new B.TypeError("t"), TypeError), true);
    // identity first: a foreign JS subclass is a subclass of itself
    class Plain extends B.ValueError {}
    assert.equal(A.__pyExcForeignSub(Plain, Plain), true);
    // a chain with a Python-named class that is no builtin of this copy, and no builtin above it: not a subclass
    class Foo extends Error {
        static __name__ = "Foo";
    }
    assert.equal(A.__pyExcForeignSub(Foo, A.Exception), false);
    assert.equal(A.pyType(new Foo("f")), Foo);
    // a first prototype whose `constructor` is not a function, above a Python class: no builtin mapping is made
    const p0 = Object.create(B.ValueError.prototype, { constructor: { value: 5 } });
    const weird = Object.create(p0);
    assert.equal(A.pyType(weird), 5);
    // issubclass of a foreign class against the host `TypeError` VALUE
    assert.equal(A.__pyExcForeignSub(B.TypeError, TypeError), true);
    // an instance of this copy's tree whose constructor carries no __name__ is its constructor's
    function F() {}
    F.prototype = Object.create(A.ValueError.prototype, { constructor: { value: F } });
    assert.equal(A.pyType(Reflect.construct(A.ValueError, ["m"], F)), F);
});
