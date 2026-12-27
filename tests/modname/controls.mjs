// The paired controls of tests/modname/run.mjs: each one breaks one part of the rule in the product, and the row
// that guards that part must go RED (and the unbroken product must be green on the same families first).
//
//     node tests/modname/controls.mjs --pyths <binary> [--faults <test-faults binary>] [--nodes ..] [--python ..]
//
// A runtime control edits a copy of the runtime package (`from` must occur exactly once in it); a compiler control
// is a `--test-fault` of a test-faults build. A control whose tool is not given is printed as NOT RUN.
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RUNTIME = path.join(HERE, "../../runtime");
const opt = { pyths: "", faults: "", nodes: "", node: process.execPath, python: "" };
for (let i = 2; i < process.argv.length; i += 2) {
    const k = process.argv[i].slice(2);
    if (!(k in opt) || process.argv[i + 1] === undefined) throw new Error(`controls.mjs: bad argument ${process.argv[i]}`);
    opt[k] = process.argv[i + 1];
}
const WIN = process.platform === "win32";
// APFS and HFS+ take the NFC and the NFD spelling of a name for one file, so there the file system answers the question
// the NFC compare answers elsewhere: without the compare the row is still right, and the control cannot be RED.
const ONE_SPELLING_FS = process.platform === "darwin";

// name, family, the rows that must be RED (each a substring of a row's id), the edit
const RUNTIME_CONTROLS = [
    ["a path compare instead of Node's resolution", "start", ["taken away | directory", `taken away | ${WIN ? "junction" : "symlink"}`, "taken away | no extension"],
        "builtin(\"module\").createRequire(abs).resolve(abs)", "abs"],
    ["the query of the URL ignored", "start", ["taken away | started, then imported again with ?query"],
        "return entryUrl() === url;", "return entryUrl() === url.replace(/\\?.*$/, \"\");"],
    ["-e and -p not seen", "start", ["taken away | -e import, argv[1] names the file", "taken away | -p import, argv[1] names the file"],
        "(repl || !code)", "true"],
    ["-i counted as a start without a file", "start", ["taken away | -i", "taken away | --interactive", "taken away | -i -e, argv[1]", "taken away | -e -i, argv[1]"],
        "(repl || !code)", "!repl && !code"],
    ["--no-interactive read as --interactive", "start", ["taken away | -i --no-interactive -e import"],
        "repl = option !== \"--no-interactive\"", "repl = true"],
    ["-p always followed by code", "start", ["taken away | -p without code", "taken away | -p --"],
        "code ||= /^[^-]/.test(flags[i + 1] ?? \"\")", "code = true"],
    ["a Worker judged by its parent's options", "start", ["taken away | Worker, from the code of -e"],
        "if (!builtin(\"worker_threads\").isMainThread) return true;", ""],
    ["--check counted as a start", "start", ["taken away | --check, a preload"],
        "!check && ", ""],
    ["an argv[1] that names no file", "start", ["taken away | argv[1] is -", "taken away | argv[1] is empty"],
        " && started !== \"\" && started !== \"-\"", ""],
    ["--test counted as a start without a file", "start", ["taken away | --test, one process, two files"],
        "/^(-c|--check)$/", "/^(-c|--check|--test)$/"],
    ["stdin's module not known", "start", ["taken away | stdin", "taken away | the text of -e"],
        "if (fromText(url)) return true;", ""],
    ["any process object is a host", "host", ["a polyfill that names the entry | compile, the bundler sets import.meta.main"],
        "Object.prototype.toString.call(proc) === \"[object process]\"", "true"],
    ["a host without argv[1] starts files", "host", ["(a Worker's) | compile, the bundler sets import.meta.main"],
        "|| (started === null && !fromText(url))", ""],
    ["import.meta.main read before the host is asked", "host", ["no process | compile, the bundler sets import.meta.main"],
        "        const own = name !== undefined ? name : urlStem(url);\n", "        const own = name !== undefined ? name : urlStem(url);\n        if (main === true) return \"__main__\";\n"],
    ["the started file's name not checked", "host", ["merged into one file, another name", "merged into a file named like the entry"],
        "|| hasName(url, file)", "|| true"],
    ["a wrong file name is silent", "file", ["renamed by hand", "a hard link of another name"],
        "if (!told) {", "if (false) {"],
    ["one line per module", "host", ["merged into one file, another name", "three merged modules"],
        "told = true;", ""],
    ...(ONE_SPELLING_FS ? [] : [["file names compared as they are spelled", "file", ["the compiler wrote NFC, the file is NFD"],
        "(s) => s.normalize(\"NFC\")", "(s) => s"]]),
    ["the file's real name not asked", "file", WIN ? ["the file's own 8.3 name", "another letter case"] : ["--preserve-symlinks-main"],
        "if (builtin === null) return false;", "return false;"],
    ...(WIN ? [["the file system not asked whether two spellings are one file", "file", ["written over a file of another letter case"],
        " || real(path.join(path.dirname(at), file + path.extname(at))) === at", ""]] : []),
    ["the entry looked up per module", "module", ["one lookup"],
        "if (entry !== undefined) return entry;", ""],
    ["an old Node guesses", "oldnode", ["| compile"],
        "if (builtin === null) {", "if (builtin === null) return false;\n        if (builtin === null) {", "nodes"],
];
const COMPILER_CONTROLS = [
    ["js_modname_starter_asks_host", "spelling", ["| run", "| test, test_ok", "| bundle + node"]], // each command's own check refuses its output
    ["js_modname_starter_unchecked", "oldnode", ["| run", "| test, test_ok", "bundle whose entry never reads"], "nodes"],
    ["js_modname_const", "module", ["import cycle"]],
    // a `__main__` source keeps its bare stem as the name of an imported module
    ["js_modname_main_stem", "module", ["compile -o cli.js, imported", "compile, a package's __main__ imported", "bundle, a package's __main__ imported", "bundle -o cli_b.js, imported"]],
    ["js_modname_every_read", "module", ["one decision"]],
    ["js_modname_cache_no_names", "module", ["each output has its own module's name"]],
];

const T = mkdtempSync(path.join(tmpdir(), "pyths_modname_ctl_"));
const grid = (args) => {
    const json = path.join(T, "rows.json");
    rmSync(json, { force: true });
    const base = { "--pyths": opt.pyths, "--node": opt.node, "--nodes": opt.nodes, "--python": opt.python, "--json": json, ...args };
    const r = spawnSync(process.execPath, [path.join(HERE, "run.mjs"), ...Object.entries(base).filter(([, v]) => v).flat()], { encoding: "utf8", maxBuffer: 1 << 28 });
    let rows = null;
    try { rows = JSON.parse(readFileSync(json, "utf8")).rows; } catch { /* the grid did not finish */ }
    return { code: r.status, rows, text: r.stdout + r.stderr };
};
let bad = 0;
const judge = (name, families, want, r) => {
    if (r.rows === null) { bad++; console.log(`NO VERDICT ${name}\n${r.text.slice(-1500)}`); return; }
    const red = r.rows.filter((x) => !x.ok);
    const missing = want.filter((w) => !red.some((x) => x.id.includes(w)));
    if (missing.length || r.code === 0) { bad++; console.log(`STAYED GREEN ${name} (${families}): ${missing.join("; ")}`); return; }
    console.log(`RED as it must be: ${name} (${families}: ${red.length} of ${r.rows.length} rows)`);
    for (const w of want) {
        const x = red.find((y) => y.id.includes(w));
        console.log(`    ${x.id}\n        got  ${JSON.stringify(x.got).slice(0, 260)}\n        want ${JSON.stringify(x.want).slice(0, 260)}`);
    }
};

const source = readFileSync(path.join(RUNTIME, "src/runtime.js"), "utf8").replace(/\r\n/g, "\n");
const at = source.indexOf("export const __pyModName");
const end = source.indexOf("\n})();\n", at);
const usable = (needs) => !needs || opt[needs];
const run = [...RUNTIME_CONTROLS.filter((c) => usable(c[5])), ...COMPILER_CONTROLS.filter((c) => usable(c[3]) && opt.faults)];
let taken = true;
for (const f of new Set(run.map((c) => c[1]))) {
    const r = grid({ "--only": f });
    // a Node without `import.meta.main` asks its resolver on its ordinary rows, so those guard the rule there
    if (f === "start" && r.rows) taken = r.rows.some((x) => x.id.includes("taken away | "));
    if (r.code !== 0) { bad++; console.log(`NOT GREEN before any control: ${f}\n${r.text.slice(-3000)}`); } else console.log(`green: ${f}, ${r.rows.length} rows`);
}
for (const [name, family, want, from, to, needs] of RUNTIME_CONTROLS) {
    if (!usable(needs)) { console.log(`NOT RUN ${name}: no --${needs}`); continue; }
    const rule = source.slice(at, end);
    if (rule.split(from).length !== 2) { bad++; console.log(`NO SUCH TEXT ${name}: ${from}`); continue; }
    const dir = path.join(T, "runtime");
    rmSync(dir, { recursive: true, force: true });
    cpSync(RUNTIME, dir, { recursive: true, filter: (p) => !/[\\/](node_modules|scripts)([\\/]|$)/.test(path.relative(RUNTIME, p)) });
    writeFileSync(path.join(dir, "src/runtime.js"), source.slice(0, at) + rule.replace(from, () => to) + source.slice(end));
    judge(name, family, taken ? want : want.map((w) => w.replace("taken away | ", "| ")), grid({ "--only": family, "--runtime": dir }));
}
if (ONE_SPELLING_FS) console.log("NOT RUN file names compared as they are spelled: this file system takes both spellings for one file");
for (const [fault, family, want, needs] of COMPILER_CONTROLS) {
    if (!opt.faults || !usable(needs)) { console.log(`NOT RUN --test-fault ${fault}: no --${opt.faults ? needs : "faults"}`); continue; }
    judge(`--test-fault ${fault}`, family, want, grid({ "--only": family, "--pyths": opt.faults, "--fault": fault }));
}
rmSync(T, { recursive: true, force: true, maxRetries: 5 });
console.log(bad ? `modname controls: ${bad} FAILED` : `modname controls: ${run.length} controls, each RED`);
process.exitCode = bad || !run.length ? 1 : 0;
