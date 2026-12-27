// V-B8 (spec 15-10-26-lib-bigint-completion, I8): host boundaries stay lossless. A big int crossing a
// host sink that cannot hold a BigInt arrives as its EXACT decimal text (a textual sink) or is refused
// with a named TypeError -- never a rounded double and never the text "...n". Each row checks a big
// int and a small int. The DOM rows use a WebIDL-faithful element double (DOMString conversion is
// ToString, exactly what a browser applies); the React rows go through the runtime's createElement
// bridge. Paired controls: a lossy sink (`Number(v)`), an `n`-suffix sink, and a `toJSON` returning
// "5n" are each caught by the same checks (RED).
import { test } from "node:test";
import assert from "node:assert/strict";
import { set_attribute, set_text, create_element } from "./dom.js";
import * as json from "./stdlib/json.js";
import { createPropTransformer } from "./react.js";

const BIG = 10n ** 30n + 7n;
const SMALL = 12345;
const BIG_TEXT = "1000000000000000000000000000007";

// A WebIDL-faithful element double: attributes and text are DOMStrings (ToString of the value).
class FakeElement {
    constructor() { this.attrs = {}; this._text = ""; }
    setAttribute(name, value) { this.attrs[name] = String(value); }
    getAttribute(name) { return this.attrs[name]; }
    set textContent(v) { this._text = v === null ? "" : String(v); }
    get textContent() { return this._text; }
    appendChild() {}
}

// The lossless predicate every row asserts: the exact decimal text, no rounding, no "n".
function lossless(text, n) {
    return text === n.toString() && !/n$/.test(text);
}

function domRows(setAttr) {
    const out = [];
    for (const v of [BIG, SMALL]) {
        const el = new FakeElement();
        setAttr(el, "data-v", v);
        out.push(lossless(el.getAttribute("data-v"), v));
        const el2 = new FakeElement();
        set_text(el2, v);
        out.push(lossless(el2.textContent, v));
    }
    return out;
}

test("V-B8 DOM attribute / text: a big int is its exact decimal text", () => {
    assert.ok(domRows(set_attribute).every(Boolean));
    assert.equal(BIG.toString(), BIG_TEXT);
});

test("V-B8 paired controls: a lossy (Number) or n-suffixed attribute sink is RED", () => {
    const lossy = domRows((el, k, v) => el.setAttribute(k, Number(v)));
    assert.equal(lossy[0], false, "Number(v) rounds 10**30 + 7");
    const suffixed = domRows((el, k, v) => el.setAttribute(k, typeof v === "bigint" ? v + "n" : v));
    assert.equal(suffixed[0], false, "an n suffix is not the Python text");
});

test("V-B8 React key / child: the bridge passes the value; React's own '' + key is exact", () => {
    const seen = [];
    const fakeCreate = (type, props, ...children) => {
        seen.push({ key: props && props.key != null ? "" + props.key : null, children });
        return { type, props, children };
    };
    const h = createPropTransformer(fakeCreate);
    for (const v of [BIG, SMALL]) {
        h("li", { key: v }, v);
        const last = seen[seen.length - 1];
        assert.ok(lossless(last.key, v), `key ${last.key}`);
        assert.equal(last.children[0], v, "the child keeps the exact int (React renders it with String())");
        assert.ok(lossless(String(last.children[0]), v));
    }
});

test("V-B8 JSON: json.dumps is exact text; JS JSON.stringify of a BigInt is a NAMED TypeError", () => {
    assert.equal(json.dumps({ a: BIG }), `{"a": ${BIG_TEXT}}`);
    assert.equal(json.dumps({ a: SMALL }), `{"a": ${SMALL}}`);
    assert.throws(() => JSON.stringify({ a: BIG }), (e) => e instanceof TypeError
        && /BigInt/.test(e.message));
    assert.equal(JSON.stringify({ a: SMALL }), `{"a":${SMALL}}`);
});

test("V-B8 paired control: a toJSON that answers '5n' makes the interop row RED", () => {
    const saved = Object.getOwnPropertyDescriptor(BigInt.prototype, "toJSON");
    try {
        Object.defineProperty(BigInt.prototype, "toJSON", { value() { return this.toString() + "n"; }, configurable: true });
        const text = JSON.stringify({ a: BIG });
        // the row's predicate (a named TypeError, or the exact text) rejects the "n" text
        assert.ok(text.includes(BIG_TEXT + "n"), text);
        assert.equal(lossless(JSON.parse(text).a, BIG), false);
    } finally {
        if (saved) Object.defineProperty(BigInt.prototype, "toJSON", saved);
        else delete BigInt.prototype.toJSON;
    }
});

test("V-B8 postMessage / structuredClone: a big int crosses unchanged", () => {
    for (const v of [BIG, SMALL]) assert.equal(structuredClone(v), v);
    assert.deepEqual(structuredClone({ a: BIG, b: [SMALL] }), { a: BIG, b: [SMALL] });
});

test("V-B8 create_element attrs: a big int attribute is its exact text", () => {
    const saved = globalThis.document;
    globalThis.document = { createElement: () => new FakeElement(), createTextNode: (t) => ({ t }) };
    try {
        const el = create_element("div", { "data-n": BIG, "data-s": SMALL });
        assert.ok(lossless(el.getAttribute("data-n"), BIG));
        assert.ok(lossless(el.getAttribute("data-s"), SMALL));
    } finally {
        globalThis.document = saved;
    }
});
