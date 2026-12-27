// poison_host.mjs -- the poisoned-prototype harness (spec 25-09-26-lib-full-unicode-strings, plan MU0 0.5,
// validation V-U5). Host-independent by construction: before the program (and so the runtime) is imported, every
// host Unicode facility the semantics must NOT use is replaced, for this process, by a wrapper that throws
// HostUnicodeUsed when it meets a code point >= 0x80 (an ASCII receiver passes through, so R-U-L3's guarded ASCII
// fast path keeps working). Every throw is also LOGGED, so a poison the runtime catches and swallows is still seen.
//
//   node poison_host.mjs <program.run.mjs>   run the program poisoned; the last stderr line is
//                                            `POISON-LOG <json list of the poisons that fired>`
//   node poison_host.mjs --selftest          each poison must throw on 'é' and pass on 'e' (exit 1 if one does not)
//
// One node process per program; the caller (test_poison_host.py) holds the <= 60 s timeout.
import { pathToFileURL } from "node:url";

export class HostUnicodeUsed extends Error {
    constructor(what) {
        super(`HostUnicodeUsed: ${what}`);
        this.name = "HostUnicodeUsed";
    }
}

const LOG = [];
const fire = (what) => {
    LOG.push(what);
    throw new HostUnicodeUsed(what);
};
// The ORIGINAL RegExp.prototype.test, captured before poisoning, is the one this file uses itself.
const reTest = RegExp.prototype.test;
const nonAsciiSafe = (s) => typeof s === "string" && reTest.call(/[^\x00-\x7f]/, s);
const anyNonAscii = (arr) => Array.isArray(arr) && arr.some((x) => nonAsciiSafe(x));

const POISONED = [];

function poisonStringMethod(name) {  // MUTANT-SITE: string-method
    const orig = String.prototype[name];
    if (typeof orig !== "function") return;
    Object.defineProperty(String.prototype, name, {
        value: function (...args) {
            if (nonAsciiSafe(String(this))) fire(`String.prototype.${name} on a non-ASCII receiver`);
            return orig.apply(this, args);
        }, writable: true, configurable: true,
    });
    POISONED.push(`String.prototype.${name}`);
}

const unicodeRegex = (re) => re instanceof RegExp && (re.source.includes("\\p{") || re.flags.includes("i"));

function poisonRegexMethod(proto, name, regexOf, subjectOf, label) {
    const orig = proto[name];
    if (typeof orig !== "function") return;
    Object.defineProperty(proto, name, {
        value: function (...args) {
            const re = regexOf(this, args);
            const subject = subjectOf(this, args);
            if (unicodeRegex(re) && nonAsciiSafe(subject)) fire(`${label}.${name} with /${re.source}/${re.flags} on non-ASCII text`);
            return orig.apply(this, args);
        }, writable: true, configurable: true,
    });
    POISONED.push(`${label}.${name}`);
}

function poisonSort(name) {
    const orig = Array.prototype[name];
    if (typeof orig !== "function") return;
    Object.defineProperty(Array.prototype, name, {
        value: function (cmp, ...rest) {
            if (cmp === undefined && anyNonAscii(this)) fire(`Array.prototype.${name} without a comparator over non-ASCII strings`);
            return orig.call(this, cmp, ...rest);
        }, writable: true, configurable: true,
    });
    POISONED.push(`Array.prototype.${name}`);
}

function poisonGlobalParser(name) {
    const orig = globalThis[name];
    const wrapped = function (v, ...rest) {
        if (nonAsciiSafe(v)) fire(`${name}() on a non-ASCII string`);
        return orig.call(this, v, ...rest);
    };
    globalThis[name] = wrapped;
    POISONED.push(`globalThis.${name}`);
}

function poisonNumber() {
    const N = globalThis.Number;
    function PoisonedNumber(...args) {
        if (new.target) return Reflect.construct(N, args, new.target);
        if (nonAsciiSafe(args[0])) fire("Number() on a non-ASCII string");
        return N(...args);
    }
    for (const k of Object.getOwnPropertyNames(N)) {
        if (k === "prototype" || k === "length" || k === "name") continue;
        Object.defineProperty(PoisonedNumber, k, Object.getOwnPropertyDescriptor(N, k));
    }
    PoisonedNumber.prototype = N.prototype;
    Object.defineProperty(PoisonedNumber, Symbol.hasInstance, { value: (x) => x instanceof N });
    globalThis.Number = PoisonedNumber;
    POISONED.push("globalThis.Number");
}

function poisonIntl(name) {
    if (!globalThis.Intl || !Intl[name]) return;
    Object.defineProperty(Intl, name, {
        value: function () { fire(`Intl.${name}`); }, writable: true, configurable: true,
    });
    POISONED.push(`Intl.${name}`);
}

export function install() {
    for (const m of ["toLowerCase", "toUpperCase", "toLocaleLowerCase", "toLocaleUpperCase", "normalize", "trim",
                     "trimStart", "trimEnd", "localeCompare"]) poisonStringMethod(m);
    for (const m of ["test", "exec"]) {
        poisonRegexMethod(RegExp.prototype, m, (self) => self, (_self, args) => String(args[0]), "RegExp.prototype");
    }
    for (const m of ["match", "matchAll", "replace", "replaceAll", "search", "split"]) {
        poisonRegexMethod(String.prototype, m, (_self, args) => args[0], (self) => String(self), "String.prototype");
    }
    poisonSort("sort");
    poisonSort("toSorted");
    poisonGlobalParser("parseFloat");
    poisonGlobalParser("parseInt");
    poisonNumber();
    poisonIntl("Collator");
    poisonIntl("Segmenter");
}

// ---- the self-test: each poison throws on 'é' and passes on 'e' -------------------------------------------------
const PROBES = [
    ["String.prototype.toLowerCase", (s) => s.toLowerCase()],
    ["String.prototype.toUpperCase", (s) => s.toUpperCase()],
    ["String.prototype.toLocaleLowerCase", (s) => s.toLocaleLowerCase()],
    ["String.prototype.toLocaleUpperCase", (s) => s.toLocaleUpperCase()],
    ["String.prototype.normalize", (s) => s.normalize("NFC")],
    ["String.prototype.trim", (s) => s.trim()],
    ["String.prototype.trimStart", (s) => s.trimStart()],
    ["String.prototype.trimEnd", (s) => s.trimEnd()],
    ["String.prototype.localeCompare", (s) => s.localeCompare("x")],
    ["RegExp.prototype.test", (s) => /\p{L}/u.test(s)],
    ["RegExp.prototype.exec", (s) => /x/i.exec(s)],
    ["String.prototype.match", (s) => s.match(/\p{L}/u)],
    ["String.prototype.matchAll", (s) => [...s.matchAll(/\p{L}/gu)]],
    ["String.prototype.replace", (s) => s.replace(/x/i, "y")],
    ["String.prototype.replaceAll", (s) => s.replaceAll(/x/gi, "y")],
    ["String.prototype.search", (s) => s.search(/\p{L}/u)],
    ["String.prototype.split", (s) => s.split(/x/i)],
    ["Array.prototype.sort", (s) => [s, "b"].sort()],
    ["Array.prototype.toSorted", (s) => [s, "b"].toSorted()],
    ["globalThis.parseFloat", (s) => parseFloat(s)],
    ["globalThis.parseInt", (s) => parseInt(s)],
    ["globalThis.Number", (s) => Number(s)],
    ["Intl.Collator", (_s) => new Intl.Collator()],
    ["Intl.Segmenter", (_s) => new Intl.Segmenter()],
];

function selftest() {
    const problems = [];
    for (const [name, probe] of PROBES) {
        if (!POISONED.includes(name)) { problems.push(`${name}: not poisoned`); continue; }
        let threwOnE = false;
        try { probe("é"); } catch (e) { threwOnE = e instanceof HostUnicodeUsed; }
        if (!threwOnE) problems.push(`${name}: did NOT throw HostUnicodeUsed on 'é'`);
        if (!name.startsWith("Intl.")) {
            try { probe("e"); } catch (e) { problems.push(`${name}: threw on the ASCII 'e' (${e})`); }
        }
    }
    // Number keeps working as a namespace and a constructor
    if (!Number.isInteger(3) || !(new Number(3) instanceof Number) || Number.MAX_SAFE_INTEGER !== 2 ** 53 - 1) {
        problems.push("globalThis.Number: the namespace / constructor behaviour was broken by the poison");
    }
    return problems;
}

const arg = process.argv[2];
install();
if (arg === "--selftest") {
    const problems = selftest();
    console.log(JSON.stringify({ poisoned: POISONED, problems }));
    process.exit(problems.length ? 1 : 0);
} else if (arg) {
    process.on("exit", () => { process.stderr.write(`\nPOISON-LOG ${JSON.stringify(LOG)}\n`); });
    await import(pathToFileURL(arg).href);
} else {
    console.error("usage: node poison_host.mjs <program.run.mjs> | --selftest");
    process.exit(2);
}
