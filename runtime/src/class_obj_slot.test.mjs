// sweep18b A29: a CLASS object's special-method slot is its metatype's. CPython's PyObject_Str(cls) calls
// Py_TYPE(cls)->tp_str, i.e. `type`'s (object_str -> type_repr), found by _PyType_LookupRef(Py_TYPE(cls), name).
// A function a base class defines (`A.__str__`) is an entry of the class's own namespace, never its type's slot. The
// runtime's class object carries its bases' namespace VIEWS on its JS static chain, so `str(B)` for `class B(A)`
// with `A.__str__` called the instance method with the class (`a-inst`; `str(decimal.Clamped)` raised).
import { test } from "node:test";
import assert from "node:assert/strict";
import * as R from "./index.js";
import * as decimal from "./stdlib/decimal.facade.js";

function compiled(name, body, bases) {
    const C = body;
    R.__pyClassOpen(C, bases);
    R.__pyOwnMade(C).__name__ = name;
    C.__qualname__ = name;
    for (const k of Object.getOwnPropertyNames(C.prototype)) {
        if (k === "constructor") continue;
        R.__pyOwnMade(C.prototype[k]).__pyparams__ = [];
        C.prototype[k].__qualname__ = `${name}.${k}`;
    }
    R.__pyClassClose(C);
    return C;
}

test("str() / repr() of a class whose base defines __str__ / __repr__ is type's, not the base's method", () => {
    const A = compiled("A", class extends R.PyObject {
        __str__() { return "a-inst"; }
        __repr__() { return "a-repr"; }
    }, []);
    const B = compiled("B", class extends A {}, [A]);
    const C = compiled("C", class extends B {}, [B]);
    for (const K of [A, B, C]) {
        assert.equal(R.pyStr(K), `<class '__main__.${K.__name__}'>`);
        assert.equal(R.pyRepr(K), `<class '__main__.${K.__name__}'>`);
    }
    // the instances keep the method (the slot of THEIR type)
    assert.equal(R.pyStr(new B()), "a-inst");
    assert.equal(R.pyRepr(new C()), "a-repr");
    // the class attribute is still the function (type_getattro), callable with an explicit instance
    assert.equal(typeof B.__str__, "function");
    assert.equal(B.__str__(new B()), "a-inst");
});

test("str() of the decimal signal classes (a runtime base closed as a compiled class) is the class repr", () => {
    for (const n of ["Clamped", "Inexact", "DivisionByZero", "FloatOperation", "DecimalException", "Decimal"]) {
        assert.equal(R.pyStr(decimal[n]), `<class 'decimal.${n}'>`);
    }
    assert.equal(R.pyStr(new decimal.Clamped("x")), "x");
});
