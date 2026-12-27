// <pyths-float-box-registry:begin>
// THE float-box checker registry (W1 r11, plans/RCA_W1.md section 10; ONE helper, byte-identical at every site: both
// runtime copies' operators.js, the glue bridge.rs emits, the three list_buffer.mjs copies). A float box class declares
// its brand IN the class (`#pyFloatBrand;`, a private field without an initializer: no superclass, no constructor, no
// call; the per-box cost is the brand's install) and registers its checker ONCE per class, at load: `static
// __pyIsBox(o) { return #pyFloatBrand in o; }`. A boundary admits a non-primitive as a float only if a registered
// checker says so (`__pyFloatBoxHas`): `#x in o` runs no trap and reads no property (a Proxy, a Number whose prototype
// is a Proxy, a Number re-prototyped onto a box prototype: all false). A checker is accepted only if its source (read
// by the intrinsic Function.prototype.toString, which runs no trap) is exactly a private-brand test of its own
// parameter, so a registered checker can run no user code (a look-alike, a bound function, a Proxy: ignored). The
// registry is ONE function `reg` (a function argument registers a checker, an object is tested), shared by separately
// bundled modules through one own DATA property of globalThis (read by descriptor: no getter runs), created
// non-writable / non-configurable by the first module to load and accepted only if it is a function with source text
// (never a Proxy or a bound function: tested by toString, no trap); otherwise a module-private registry (other modules'
// boxes then refused loudly). Trust boundary: code that runs BEFORE the first pythscribe module loads is the embedder
// (it can already replace the intrinsics every boundary captures at load).
const __pyFloatBoxRegistry = (() => {
    const key = Symbol.for("pythscribe.float-box-checkers/2");
    const call = Function.prototype.call, own = call.bind(Object.prototype.hasOwnProperty);
    const src = call.bind(Function.prototype.toString), exec = call.bind(RegExp.prototype.exec);
    const shape = /^(?:static\s+)?[\w$]+\s*\(\s*([\w$]+)\s*\)\s*\{\s*return\s*#[\w$]+\s+in\s+([\w$]+)\s*;?\s*\}$/;
    const native = /\{\s*\[native code\]\s*\}$/;
    const make = () => {
        const checks = [];
        return function reg(x) {
            if (typeof x !== "function") {
                for (let i = 0; i < checks.length; i++) if (checks[i](x) === true) return true;
                return false;
            }
            const m = exec(shape, src(x));
            if (m === null || m[1] !== m[2]) return false;
            for (let i = 0; i < checks.length; i++) if (checks[i] === x) return true;
            checks[checks.length] = x;
            return true;
        };
    };
    const d = Object.getOwnPropertyDescriptor(globalThis, key);
    if (d !== undefined) {
        const r = own(d, "value") ? d.value : undefined;
        return typeof r === "function" && exec(native, src(r)) === null ? r : make();
    }
    const reg = make();
    try { Object.defineProperty(globalThis, key, { value: reg }); } catch (e) { /* a non-extensible global */ }
    return reg;
})();
const __pyFloatBoxHas = (o) => typeof o === "object" && o !== null && __pyFloatBoxRegistry(o) === true;
// <pyths-float-box-registry:end>
