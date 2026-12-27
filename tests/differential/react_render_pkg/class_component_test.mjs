// A3 regression: class components / error boundaries actually render with
// REAL react + react-dom (not just JS-string assertions on codegen output).
//
// `class Boundary(Component)` compiles fine, but the risky part is runtime:
// does the cooperative `__pyClass` MRO wrap (built for pure-PythScribe class
// hierarchies, B-026) survive being asked to wrap a NATIVE React base class?
// It did not — see docs/language-reference.md "Class components & error
// boundaries" for the finding and the fix (a native/external first base now
// skips the cooperative model and keeps a plain JS `constructor`, matching
// the existing exception-subclass path).
//
// This test lives in its own npm package (react_render_pkg/) with real
// `react` + `react-dom` + `jsdom` devDependencies — `npm install` here
// first (see CI job "Node + browser" in .github/workflows/ci.yml).
//
// Run:  cd tests/differential/react_render_pkg && npm install && node --test class_component_test.mjs

import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { test } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..", "..", "..");
const PYTHS_BIN = path.join(REPO_ROOT, "target", "release",
    process.platform === "win32" ? "pyths.exe" : "pyths");
const FIXTURE_PS = path.join(__dirname, "..", "class_component_demo.ps");
const OUT_MJS = path.join(__dirname, "class_component_demo.mjs");

// Compile fresh, into this package, so the compiled module's bare `"react"`
// / `"pyths-runtime"` imports resolve against this package's node_modules.
function compilePs(input, output) {
    const r = spawnSync(PYTHS_BIN, [
        "compile", input, "-o", output, "--no-dts", "--quiet",
    ], { encoding: "utf8", env: { ...process.env, PYTHS_NO_CACHE: "1" } });
    if (r.status !== 0) throw new Error(`pyths compile ${input}: ${r.error ?? ""}${r.stderr || r.stdout}`);
}
compilePs(FIXTURE_PS, OUT_MJS);

const demo = await import(pathToFileURL(OUT_MJS));
const { Hello, Counter, Boundary, Boom } = demo;

// The state each fixture class sets in `__init__` (null: it has no `__init__`).
const INIT_STATE = { Hello: null, Counter: { count: 0 }, Boundary: { hasError: false } };

// Asks the class OBJECTS, never the emitted text: the spelling of a class
// statement and the names of the runtime's class helpers are free to change.
function assertNativeReactClass(C) {
    assert.equal(Object.getPrototypeOf(C), React.Component, `${C.name} extends React.Component itself`);
    // The cooperative model records a Python MRO on the class, copies the
    // base's methods onto its prototype, and leaves `__init__` a method that
    // a plain JS `new` (React's own call) never runs.
    for (const key of ["__mro__", "__bases__"]) {
        assert.ok(!(key in C), `${C.name} carries no cooperative ${key}`);
    }
    for (const key of ["setState", "__init__"]) {
        assert.ok(!Object.hasOwn(C.prototype, key), `${C.name}.prototype has no own ${key}`);
    }
}

// `__init__` runs inside `new`, as the constructor: every instance gets its
// props and a state object of its OWN, never one shared through the prototype.
function assertInitRunsAtNew(C, state) {
    const props = { a: 1 };
    const one = new C(props);
    const two = new C({});
    assert.equal(one.props, props, `${C.name}: new passes props on`);
    if (state === null) return;
    for (const inst of [one, two]) {
        assert.ok(Object.hasOwn(inst, "state"), `${C.name}: the instance owns its state`);
        assert.ok("value" in Object.getOwnPropertyDescriptor(inst, "state"), `${C.name}: state is a data property`);
        assert.equal(inst.state, inst.state, `${C.name}: every read gives the same state object`);
        assert.deepEqual(inst.state, state);
    }
    assert.notEqual(one.state, two.state, `${C.name}: two instances, two state objects`);
    for (const key of Object.keys(state)) one.state[key] = "written";
    assert.deepEqual(two.state, state, `${C.name}: a write to one instance's state stays in that instance`);
}

test("external-base classes use a native constructor, not the cooperative MRO wrap", () => {
    const classes = Object.keys(demo).filter((k) => demo[k].prototype instanceof React.Component);
    assert.deepEqual(classes.sort(), Object.keys(INIT_STATE).sort(), "every fixture class has its INIT_STATE entry");
    for (const [name, state] of Object.entries(INIT_STATE)) {
        assertNativeReactClass(demo[name]);
        assertInitRunsAtNew(demo[name], state);
    }
});

test("control: classes whose constructor sets no state of its own fail that check", () => {
    // How the mutant fakes the state, and the assertion that must reject it.
    const FAKES = {
        "on the prototype": [(C, state) => { C.prototype.state = { ...state }; }, null, /the instance owns its state/],
        "an accessor returning fresh defaults": [null, (inst, state) => Object.defineProperty(inst, "state", {
            get() { return this._state ?? { ...state }; }, set(v) { this._state = v; },
        }), /state is a data property/],
        "proxies over one shared object": [null, (inst, state, shared) => { inst.state = new Proxy(shared, {}); },
            /stays in that instance/],
    };
    for (const [name, state] of Object.entries(INIT_STATE)) {
        if (state === null) continue;
        for (const [fake, [onClass, atNew, rejectedBy]] of Object.entries(FAKES)) {
            const shared = { ...state };
            const Mutant = { [name]: class extends React.Component {
                constructor(props) { super(props); atNew?.(this, state, shared); }
            } }[name];
            const { constructor, ...members } = Object.getOwnPropertyDescriptors(demo[name].prototype);
            Object.defineProperties(Mutant.prototype, members);
            onClass?.(Mutant, state);
            // Everything but the initialisation looks right.
            assertNativeReactClass(Mutant);
            assert.deepEqual(new Mutant({}).state, state);
            assert.throws(() => assertInitRunsAtNew(Mutant, state), rejectedBy, `${name}: ${fake}`);
        }
    }
});

test("control: the same classes compiled WITH the cooperative wrap fail that check", async () => {
    // The same source with `Component` imported from a sibling PythScribe
    // module: the compiler cannot see a native base there and wraps.
    const dir = mkdtempSync(path.join(__dirname, "coop-"));
    try {
        const ps = path.join(dir, "coop.ps");
        const mjs = path.join(dir, "coop.mjs");
        const source = readFileSync(FIXTURE_PS, "utf8");
        const twin = source.replace("from react import", "from .base import");
        assert.notEqual(twin, source, "the fixture imports from react");
        writeFileSync(ps, twin);
        // Under every name an emitted import of the sibling module can have.
        for (const base of ["base", "base.js", "base.mjs"]) {
            writeFileSync(path.join(dir, base), 'export { Component, createElement } from "react";\n');
        }
        compilePs(ps, mjs);
        const coop = await import(pathToFileURL(mjs));
        for (const [name, state] of Object.entries(INIT_STATE)) {
            const C = coop[name];
            // It IS the wrap: the class records its MRO, itself first, the
            // React base in it, and keeps `__init__` as a method.
            assert.ok(Object.hasOwn(C, "__mro__"), `${name} has a cooperative __mro__`);
            assert.equal(C.__mro__[0], C);
            assert.ok(C.__mro__.includes(React.Component));
            assert.equal(Object.hasOwn(C.prototype, "__init__"), state !== null);
            assert.throws(() => assertNativeReactClass(C), /carries no cooperative __mro__/, name);
            // What the wrap breaks: React's `new` leaves the state unset.
            if (state !== null) assert.throws(() => assertInitRunsAtNew(C, state), /the instance owns its state/, name);
        }
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});

test("(a) plain class component renders via render()", () => {
    const html = renderToStaticMarkup(React.createElement(Hello, { name: "world" }));
    assert.equal(html, "<h1>hi world</h1>");
});

test("(b) constructor-set self.state reaches render() (setState wiring intact)", () => {
    // Direct construction proves __init__ actually ran (this.state must not
    // be undefined/null — the exact way this was broken before the fix).
    const inst = new Counter({});
    assert.deepEqual(inst.state, { count: 0 });

    const html = renderToStaticMarkup(React.createElement(Counter, {}));
    assert.equal(html, "<div>count=0</div>");
});

test("(c) error boundary: static getDerivedStateFromError + componentDidCatch catch a throwing child", async () => {
    const dom = new JSDOM("<!doctype html><div id='root'></div>");
    globalThis.window = dom.window;
    globalThis.document = dom.window.document;
    Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
    globalThis.IS_REACT_ACT_ENVIRONMENT = true;

    const container = document.getElementById("root");
    const root = createRoot(container);

    const origError = console.error;
    console.error = (...args) => {
        const msg = String(args[0] ?? "");
        if (msg.includes("kaboom") || msg.includes("above error occurred")) return;
        origError(...args);
    };
    try {
        await React.act(async () => {
            root.render(React.createElement(Boundary, null, React.createElement(Boom, null)));
        });
    } finally {
        console.error = origError;
    }

    assert.equal(container.innerHTML, "<p>fallback</p>");
});
