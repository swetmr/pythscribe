// The one load harness of the CRM load gate. Preloaded as
//
//     node --import "<this file's URL>?cfg=<JSON>" <entry module>
//
// it writes ONE structured report of the whole run, as a JSON file, when the process exits (after the event loop
// has drained, on `process.exit`, or after an uncaught error). Nothing is read from stdout or stderr: the program's
// own output cannot hide or forge a record (the gate judges that output separately, as an outcome). `cfg` is
// `{"out": <report path>, "table": <link-table module path or "">, "expect": {<name>: {"module": <path>, "export":
// <export name>}}}` (`expect`: the value each link-table name must hold, by reference).
//
// The report:
//   exitCode   the exit code the process exits with;
//   entered    whether the entry module's body started (its first line is prefixed with a marker statement; ES
//              imports are hoisted, so the marker runs only after every dependency linked and evaluated);
//   errors     every uncaught exception (observed by `uncaughtExceptionMonitor`, which does not change Node's
//              handling) and every rejection Node reported unhandled that no handler took before exit (observed by
//              a PREPENDED `unhandledRejection` listener, so an application listener cannot swallow it, and
//              `rejectionHandled`): {origin, type, message, entered, stderrAt}. `type` and `message` are read at
//              exit, after every other monitor (the runtime's own retags a host error to its Python type);
//              `stderrAt` is the byte length of fd 2 when the error was observed (what the program had written to
//              stderr before it), or null when fd 2 is not a regular file;
//   uninstrumented  every module file of `cfg` (the link table, an expected module) that loaded under a URL other
//              than the one `cfg` gives, so without its instrumentation: {file, url, given}. The gate treats any
//              entry as no report at all: `table: null` must mean "never loaded";
//   edges      every import edge of the run, deferred `import()` included, where Node resolves it:
//              {parent, specifier, url} or {parent, specifier, error};
//   table      null when the link-table module never loaded; else {entries: [{name, fn, by, same}], calls: [{name,
//              fn, by, same}]}: every name in the table, the value's function name, the module whose `__crmLink`
//              call registered that very value (`by` = "" when no recorded call registered it), and `same`: the
//              result of comparing the value BY REFERENCE (`===`, in this realm) with its expected export ("same",
//              "differs", "not expected", "expected module never evaluated", "no export <name>"); every `__crmLink`
//              call with its caller module and the same comparison. The link table is instrumented by code APPENDED
//              to its module text; each expected module gets an appended self-import that hands its namespace to
//              the harness (an ES module may import itself; that edge is not recorded).
import { fstatSync, realpathSync, writeFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const cfg = JSON.parse(new URL(import.meta.url).searchParams.get("cfg") || "{}");
if (typeof cfg.out !== "string" || cfg.out === "") throw new Error("load_report.mjs: no report path in ?cfg=");
const tableUrl = cfg.table ? pathToFileURL(cfg.table).href : null;
// name -> {url, export} of the expected value (the gate always passes the map; a run without it fails here);
// url -> namespace, once that module evaluated its appended tail
const expect = new Map(Object.entries(cfg.expect).map(([n, e]) => [n, { url: pathToFileURL(e.module).href, exp: e.export }]));
const expectUrls = new Set(Array.from(expect.values(), (e) => e.url));
const namespaces = new Map();
// the file a URL names, whatever its spelling (links and 8.3 names resolved); null: not a file on disk
const fileOf = (url) => {
    try {
        return realpathSync.native(fileURLToPath(url));
    } catch {
        return null;
    }
};
const given = new Map(); // file -> the URL `cfg` gives it
for (const u of [tableUrl, ...expectUrls]) if (u !== null && fileOf(u) !== null) given.set(fileOf(u), u);
const uninstrumented = [];
const KEY = Symbol.for("pyths.crm-load-gate.report");
const ENTERED = Symbol.for("pyths.crm-load-gate.entered");

const edges = [];
let entryUrl = null;
let tableReader = null;
const calls = [];

// the report side of the link-table instrumentation (called by the appended code below)
globalThis[KEY] = {
    table(read) { tableReader = read; },
    ns(url, ns) { namespaces.set(url, ns); },
    call(name, fn) {
        // the caller's module, from V8's structured call sites: [0] = this function, [1] = the wrapper `__crmLink`,
        // [2] = the `__crmLink(..)` caller. No caller frame throws (fails the load loudly), a frame without a file
        // reads as "null" (never a module of the copy: RED by the link-table comparison).
        const prev = Error.prepareStackTrace, lim = Error.stackTraceLimit;
        let by;
        try {
            Error.stackTraceLimit = 4;
            Error.prepareStackTrace = (_, cs) => cs;
            by = String(new Error().stack[2].getFileName());
        } finally {
            Error.prepareStackTrace = prev;
            Error.stackTraceLimit = lim;
        }
        calls.push({ name: String(name), fn: fnName(fn), by, value: fn });
    },
};

const TABLE_TAIL = `
;{
    const __gate = globalThis[Symbol.for("pyths.crm-load-gate.report")];
    if (__gate) {
        // the shape this instrumentation reads; any other shape fails the load here, never reads as "nothing linked"
        if (!(__crmTable instanceof Map) || typeof __crmLink !== "function") {
            throw new Error("load_report.mjs: the link table module has no Map __crmTable / function __crmLink");
        }
        const __orig = __crmLink;
        __crmLink = function (name, fn) { __gate.call(name, fn); return __orig(name, fn); };
        __gate.table(() => Array.from(__crmTable));
    }
}
`;

const fnName = (v) => (typeof v === "function" ? v.name : `<${typeof v}>`);

const typeName = (e) => {
    if (e === null || e === undefined) return String(e);
    if (typeof e !== "object" && typeof e !== "function") return `<${typeof e}>`;
    const c = e.constructor;
    if (c && Object.prototype.hasOwnProperty.call(c, "__name__") && typeof c.__name__ === "string") return c.__name__;
    return typeof e.name === "string" ? e.name : (c && c.name) || "<object>";
};
const messageOf = (e) => {
    try {
        return String(e && e.message !== undefined ? e.message : e);
    } catch {
        return "<unprintable>";
    }
};
// what the program has written to stderr so far (fd 2 is a regular file under the gate; anything else: null)
const stderrNow = () => {
    try {
        const st = fstatSync(2);
        return st.isFile() ? st.size : null;
    } catch {
        return null;
    }
};

// every error observed, by value; its `type` and `message` are read when the report is written
const observed = [];
const observe = (value, origin) => {
    // the harness's own re-raise of a rejection (below) reaches the monitor too: that rejection, recorded once
    if (observed.some((o) => o.value === value && o.origin === "unhandledRejection")) return;
    observed.push({ value, origin, entered: globalThis[ENTERED] === true, stderrAt: stderrNow(), handled: false });
};
process.on("uncaughtExceptionMonitor", (e, origin) => observe(e, origin));
// prepended: it runs before any listener the program adds, whatever that listener does
process.prependListener("unhandledRejection", function pythsGateRejection(reason, promise) {
    observe(reason, "unhandledRejection");
    observed[observed.length - 1].promise = promise;
    // Node raises an unhandled rejection as an uncaught exception only when no listener took the event; when this
    // listener is the only one, keep that behaviour (exit 1 through Node's uncaught path)
    if (process.listenerCount("unhandledRejection") === 1) throw reason;
});
process.on("rejectionHandled", (promise) => {
    for (const o of observed) if (o.promise === promise) o.handled = true;
});

registerHooks({
    resolve(specifier, context, nextResolve) {
        const parent = context.parentURL ?? null;
        if (parent !== null && specifier === parent && expectUrls.has(parent)) return nextResolve(specifier, context);
        try {
            const r = nextResolve(specifier, context);
            if (parent === null && entryUrl === null) entryUrl = r.url;
            edges.push({ parent, specifier, url: r.url });
            return r;
        } catch (e) {
            edges.push({ parent, specifier, error: String((e && e.code) || (e && e.message) || e) });
            throw e;
        }
    },
    load(url, context, nextLoad) {
        let r;
        try {
            r = nextLoad(url, context);
        } catch (e) {
            edges.push({ parent: null, specifier: url, error: "load: " + String((e && e.code) || (e && e.message) || e) });
            throw e;
        }
        if (url !== tableUrl && !expectUrls.has(url) && given.size > 0) {
            const file = url.startsWith("file:") ? fileOf(url) : null;
            if (file !== null && given.has(file)) uninstrumented.push({ file, url, given: given.get(file) });
        }
        if (url !== entryUrl && url !== tableUrl && !expectUrls.has(url)) return r;
        let src = Buffer.from(r.source).toString("utf8");
        if (url === entryUrl) {
            // on the first line, so every later line keeps its number (a hashbang stays first)
            const marker = `globalThis[Symbol.for("pyths.crm-load-gate.entered")] = true;`;
            src = src.startsWith("#!") ? src.replace(/\n/, "\n" + marker) : marker + src;
        }
        if (url === tableUrl) src += TABLE_TAIL;
        if (expectUrls.has(url)) {
            const u = JSON.stringify(url);
            src += `\n;import * as __pythsGateSelf from ${u};\nglobalThis[Symbol.for("pyths.crm-load-gate.report")].ns(${u}, __pythsGateSelf);\n`;
        }
        return { ...r, source: src };
    },
});

// the comparison of `value` with the export expected under `name`, by reference
const sameAs = (name, value) => {
    const e = expect.get(name);
    if (!e) return "not expected";
    const ns = namespaces.get(e.url);
    if (!ns) return "expected module never evaluated";
    let want;
    try {
        if (!(e.exp in ns)) return `no export ${e.exp}`;
        want = ns[e.exp];
    } catch (err) {
        return `export ${e.exp} unreadable: ${messageOf(err)}`;
    }
    return value === want ? "same" : "differs";
};

process.on("exit", (code) => {
    let table = null;
    if (tableReader) {
        let entries;
        try {
            entries = tableReader().map(([name, value]) => {
                const c = calls.find((k) => k.name === String(name) && k.value === value);
                return { name: String(name), fn: fnName(value), by: c ? c.by : "", same: sameAs(String(name), value) };
            });
        } catch (e) {
            entries = [{ name: "<the link table could not be read>", fn: String(e && e.message), by: "", same: "unreadable" }];
        }
        table = { entries, calls: calls.map(({ name, fn, by, value }) => ({ name, fn, by, same: sameAs(name, value) })) };
    }
    const report = {
        exitCode: code,
        entered: globalThis[ENTERED] === true,
        errors: observed
            .filter((o) => !o.handled)
            .map((o) => ({
                origin: o.origin,
                type: typeName(o.value),
                message: messageOf(o.value),
                entered: o.entered,
                stderrAt: o.stderrAt,
            })),
        uninstrumented,
        edges,
        table,
    };
    writeFileSync(cfg.out, JSON.stringify(report));
});
