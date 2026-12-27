// #858: a module's `__name__`, on compiler output, over every way to spell a path and to start a program.
//
//     node tests/modname/run.mjs --pyths <binary> [--node <node>] [--nodes <node>,<node>..] [--runtime <dir>]
//                                [--deno <deno>] [--bun <bun>] [--python <argv>] [--only <family>,..] [--json <file>] [--fault <name>]
//
// The rows are generated. A row that CPython can run takes its expectation from CPython 3.14 on the same program;
// a host CPython has no equal of states its expectation here. Every row compares the exit code, stdout and stderr
// exactly. A row this system cannot make is printed as NOT RUN with the reason, never dropped.
//
//   spelling  the directory spelled 16 ways (links, 8.3 names, `~ # % [ ] ^`, case, UNC) through `pyths run`,
//             `pyths test`, `pyths bundle` + node and `pyths compile` + node
//   start     every way to start or import a compiled module, on `--node` and on each of `--nodes`; and, where Node
//             has `import.meta.main`, the same rows with it taken away: Node's own resolution (the fallback) must
//             agree with it (the standing check that the two answers stay one)
//   oldnode   what each command's output does on a Node that cannot tell (`--nodes`)
//   file      the started FILE's own name: 8.3, Unicode form, hard link, link, renamed by hand
//   host      hosts that start no file, merged files, an `import.meta` without a URL
//   jshost    Deno and Bun start a file and answer `import.meta.main` themselves
//   module    the import cycle, one decision per module, one entry lookup per process, the compile cache
import { spawnSync } from "node:child_process";
import { copyFileSync, cpSync, existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WIN = process.platform === "win32";
const opt = { node: process.execPath, nodes: "", runtime: path.join(HERE, "../../runtime"), python: process.env.PYTHS_ORACLE_PYTHON || "python3.14", only: "", json: "", fault: "", pyths: "", deno: "", bun: "" };
for (let i = 2; i < process.argv.length; i += 2) {
    const k = process.argv[i].slice(2);
    if (!process.argv[i].startsWith("--") || !(k in opt) || process.argv[i + 1] === undefined) throw new Error(`run.mjs: bad argument ${process.argv[i]}`);
    opt[k] = process.argv[i + 1];
}
if (!opt.pyths) throw new Error("run.mjs: --pyths <binary> is required");
const PYTHS = path.resolve(opt.pyths);
const PYTHON = opt.python.split(/\s+/);
const only = opt.only ? new Set(opt.only.split(",")) : null;

const W = realpathSync.native(mkdtempSync(path.join(tmpdir(), "pyths_modname_")));
const rows = [];
const notRun = [];

const spawn = (cmd, args, o = {}) => {
    const { env, ...rest } = o;
    const e = { ...process.env, PYTHS_NO_CACHE: "1", NO_COLOR: "1", PYTHONIOENCODING: "utf-8", ...env };
    delete e.NODE_OPTIONS;
    for (const k of Object.keys(e)) if (e[k] === undefined) delete e[k];
    const r = spawnSync(cmd, args, { encoding: "utf8", timeout: 120000, env: e, cwd: W, ...rest });
    if (r.error) throw r.error;
    const lf = (s) => s.replace(/\r\n/g, "\n");
    return { code: r.status, out: lf(r.stdout), err: lf(r.stderr) };
};
const pyths = (args, o) => spawn(PYTHS, [...(opt.fault ? ["--test-fault", opt.fault] : []), ...args], o);
const must = (r, what) => {
    if (r.code !== 0) throw new Error(`${what}: exit ${r.code}\n${r.out}${r.err}`);
    return r;
};
const row = (family, id, got, want) => rows.push({ family, id, got, want });
const skip = (family, id, why) => notRun.push(`${family} | ${id}: ${why}`);
const family = (name, f) => { if (!only || only.has(name)) f(); };

// ---- the programs (each is a CPython program too)
const SRC = {
    helper: 'print("helper", __name__)\nif __name__ == "__main__":\n    print("helper block")\n\n\ndef name_of():\n    return __name__\n',
    app: 'from helper import name_of\nprint("app", __name__, name_of())\nif __name__ == "__main__":\n    print("app block")\n',
    solo: 'print("solo", __name__)\nif __name__ == "__main__":\n    print("solo block")\n',
    quiet: 'from helper import name_of\nprint("quiet", name_of())\n', // the entry never reads `__name__`
    test_ok: 'if __name__ == "__main__":\n    assert 1 == 1\n',
    test_fail: 'if __name__ == "__main__":\n    assert 1 == 2, "boom"\n',
    server: 'print("server", __name__)\nif __name__ == "__main__":\n    print("server block")\n',
    never: 'def f():\n    return __name__\n\n\nprint("never read")\n',
};
const src = path.join(W, "src");
mkdirSync(src);
for (const [n, t] of Object.entries(SRC)) for (const x of ["ps", "py"]) writeFileSync(path.join(src, `${n}.${x}`), t);
writeFileSync(path.join(W, "package.json"), '{"type":"module"}\n');
mkdirSync(path.join(W, "node_modules"));
cpSync(opt.runtime, path.join(W, "node_modules/pyths-runtime"), { recursive: true, filter: (p) => !/[\\/](node_modules|scripts)([\\/]|$)/.test(path.relative(opt.runtime, p)) });

const js = {}; // name -> the compiled module's text (local imports completed, as a bundler or an import map would)
const compile = (name, extra = [], out = path.join(src, `${name}.js`)) => {
    must(pyths(["compile", path.join(src, `${name}.ps`), "-o", out, "--no-dts", "--quiet", ...extra]), `compile ${name}`);
    const t = readFileSync(out, "utf8").replace(/from "(helper|cyca|cycb)"/g, 'from "./$1.js"');
    writeFileSync(out, t);
    return t;
};
for (const n of ["helper", "app", "solo", "quiet", "server", "never"]) js[n] = compile(n);
// (under a `--fault` that makes the command refuse, the "bundle" prints the refusal, so each of its rows shows it)
const bundle = (what, name, out, args = []) => {
    const r = pyths(["bundle", path.join(src, `${name}.ps`), "-o", out, "--quiet", ...args]);
    if (r.code !== 0 && opt.fault) writeFileSync(out, `process.stderr.write(${JSON.stringify(r.err)});\n`); else must(r, what);
};
const bundles = {};
for (const [id, args] of [["bundle", []], ["bundle --minify", ["--minify"]], ["bundle --sourcemap", ["--sourcemap"]]]) {
    const f = path.join(src, `app.${id.replace(/\W+/g, "_")}.js`);
    bundle(id, "app", f, args);
    bundles[id] = f;
}
const python = (args, o) => spawn(PYTHON[0], [...PYTHON.slice(1), ...args], o);
const OK = (r) => ({ code: r.code, out: r.out, err: r.err });
const cpy = Object.fromEntries(["app", "solo", "quiet"].map((n) => [n, OK(must(python([path.join(src, `${n}.py`)]), `CPython ${n}`))]));
const cpyImport = OK(must(python(["-c", "import solo"], { cwd: src }), "CPython import solo"));

// ---- the Nodes, each described by what it has
const describe = (node) => {
    const f = path.join(W, "what.mjs");
    writeFileSync(f, "console.log(JSON.stringify([process.version, typeof import.meta.main, typeof process.getBuiltinModule]));\n");
    const [version, main, builtin] = JSON.parse(must(spawn(node, [f]), node).out);
    return { node, version, main: main === "boolean", tells: main === "boolean" || builtin === "function" };
};
const NODES = [opt.node, ...opt.nodes.split(",").filter(Boolean)].map((n) => describe(path.resolve(n)));
const NODE = NODES[0];
if (!NODE.tells) throw new Error(`run.mjs: --node ${NODE.version} cannot tell the entry; give it in --nodes`);
const loud = (v) => `RuntimeError: __name__: Node ${v} cannot tell which module is the program; it needs Node 20.16 or a later 20.x, or Node 22.3 or later`;
const line = (started, file, own) => `pyths: '${started}' was started, but it holds the module compiled to '${file}': __name__ is '${own}' there, not '__main__'. Start the file under the name the compiler wrote.\n`;
// Node's report of the uncaught error, reduced to its message line; any other stderr is kept
const refused = (r, v) => (r.err.split("\n").includes(loud(v)) ? { code: r.code, out: r.out, err: loud(v) } : OK(r));

// ---- directories
const link = (target, at) => symlinkSync(target, at, WIN ? "junction" : "dir");
const shortName = (p) => {
    const r = spawnSync("cmd", [`/d /s /c "for %I in ("${p}") do @echo %~sI"`], { encoding: "utf8", windowsVerbatimArguments: true });
    const s = r.stdout.trim();
    return path.basename(s) === path.basename(p) ? null : s;
};
const spellings = () => {
    const out = [];
    const real = (id, name) => { const d = path.join(W, "dirs", name); mkdirSync(d, { recursive: true }); out.push([id, d, d]); return d; };
    const long = real("plain", "a_long_directory_name");
    for (const [id, n] of [["space", "a b"], ["non-ASCII", "\u00e9\u6f22"], ["~", "a~b"], ["#", "a#b"], ["%", "a%b"], ["%25", "a%25b"], ["[", "a[b"], ["]", "a]b"], ["^", "a^b"]]) real(id, n);
    link(long, path.join(W, "dirs", "link"));
    out.push([WIN ? "junction" : "symlink", path.join(W, "dirs", "link"), long]);
    if (WIN) {
        out.push(["lower-case drive", long[0].toLowerCase() + long.slice(1), long]);
        out.push(["upper case", long.toUpperCase(), long]);
        const s = shortName(long);
        if (s) out.push(["8.3 name", s, long]); else skip("spelling", "8.3 name", "this volume makes no 8.3 names");
        const unc = `\\\\127.0.0.1\\${long[0]}$${long.slice(2)}`;
        if (existsSync(unc)) out.push(["UNC", unc, long]); else skip("spelling", "UNC", "the administrative share is not readable");
    }
    return out;
};

family("spelling", () => {
    for (const [id, dir, real] of spellings()) {
        for (const n of ["helper", "app"]) {
            writeFileSync(path.join(real, `${n}.js`), js[n]);
            copyFileSync(path.join(src, `${n}.py`), path.join(real, `${n}.py`));
        }
        const want = OK(python([path.join(dir, "app.py")]));
        row("spelling", `${id} | compile + node`, OK(spawn(NODE.node, [path.join(dir, "app.js")])), want);
        for (const [b, f] of Object.entries(bundles)) {
            copyFileSync(f, path.join(real, path.basename(f)));
            row("spelling", `${id} | ${b} + node`, OK(spawn(NODE.node, [path.join(dir, path.basename(f))])), want);
        }
        const env = { TEMP: dir, TMP: dir, TMPDIR: dir, PYTHS_NODE: NODE.node };
        row("spelling", `${id} as the temp directory | run`, OK(pyths(["run", path.join(src, "solo.ps"), "--quiet"], { env })), cpy.solo);
        for (const [t, code] of [["test_ok", 0], ["test_fail", 1]]) {
            const r = pyths(["test", path.join(src, `${t}.ps`)], { env });
            const got = { code: r.code, verdict: /(PASS|FAIL) /.exec(r.out + r.err)?.[1], refused: /internal compiler error.*/.exec(r.out + r.err)?.[0] };
            row("spelling", `${id} as the temp directory | test, ${t}`, got, { code, verdict: code ? "FAIL" : "PASS" });
        }
    }
    // the inline output's map-carrying form
    const r = pyths(["run", path.join(src, "solo.ps"), "--quiet", "--explain"], { env: { PYTHS_NODE: NODE.node } });
    row("spelling", "run --explain", OK(r), cpy.solo);
});

family("start", () => {
    const D = path.join(W, "start", "a_long_directory_name");
    const special = path.join(W, "start", "a~b #1%20[x]^ \u00e9");
    const pkg = path.join(W, "start", "pkg");
    for (const d of [D, special, pkg]) mkdirSync(d, { recursive: true });
    link(D, path.join(W, "start", "link"));
    const file = path.join(D, "solo.mjs");
    const write = (text) => {
        writeFileSync(file, text);
        writeFileSync(path.join(special, "solo.mjs"), text);
        writeFileSync(path.join(D, "solo2.mjs"), text.replaceAll('"solo"', '"solo2"'));
        // `node .` starts the package's `main`: the file name the compiler wrote must be `index`
        writeFileSync(path.join(pkg, "index.js"), text.replaceAll('"solo", "solo")', '"solo", "index")'));
        writeFileSync(path.join(pkg, "-.js"), text.replaceAll('"solo", "solo")', '"solo", "-")'));
        writeFileSync(path.join(D, "twin.mjs"), `${text.replaceAll('"solo", "solo")', '"solo", "twin")')}\nif (!import.meta.url.includes("?")) await import(import.meta.url + "?again");\n`);
    };
    writeFileSync(path.join(pkg, "package.json"), '{"type":"module"}\n');
    writeFileSync(path.join(D, "importer.mjs"), 'import "./solo.mjs";\n');
    writeFileSync(path.join(D, "query.mjs"), 'await import("./solo.mjs?x=1");\n');
    writeFileSync(path.join(D, "worker.mjs"), 'import { Worker } from "node:worker_threads";\nnew Worker(new URL("./solo.mjs", import.meta.url));\n');
    writeFileSync(path.join(D, "fork.mjs"), 'import { fork } from "node:child_process";\nfork(new URL("./solo.mjs", import.meta.url));\n');
    const E = cpy.solo, I = cpyImport;
    const both = { code: 0, out: E.out + I.out, err: "" };
    const plan = [
        ["absolute path", [file], E], ["relative path", ["solo.mjs"], E], ["forward slashes", [file.replaceAll("\\", "/")], E],
        [WIN ? "junction" : "symlink", [path.join(W, "start", "link", "solo.mjs")], E], ["special characters", [path.join(special, "solo.mjs")], E],
        ["directory", [pkg], E], [".", ["."], E, { cwd: pkg }], ["no extension", [path.join(pkg, "index")], E],
        ["--preserve-symlinks-main", ["--preserve-symlinks-main", path.join(W, "start", "link", "solo.mjs")], E],
        ["fork", ["fork.mjs"], E], ["Worker (no CPython equal: its first module is started)", ["worker.mjs"], E],
        ["stdin, -", ["--input-type=module", "-"], E, { input: true }], ["stdin", ["--input-type=module"], E, { input: true }],
        ["the text of -e", ["--input-type=module", "-e", true], E],
        ["imported", ["importer.mjs"], I], ["imported with ?query", ["query.mjs"], I], ["started, then imported again with ?query", ["twin.mjs"], both],
        ["-e import", ["-e", 'import("./solo.mjs")'], I], ["-e import, argv[1] names the file", ["-e", 'import("./solo.mjs")', "solo.mjs"], I],
        ["-p import, argv[1] names the file", ["-p", 'import("./solo.mjs"), ""', "solo.mjs"], I, { blank: true }],
        ["--import", ["--import", pathToFileURL(file).href, path.join(D, "importer.mjs")], I],
        // which options leave argv[1] a file that Node does not start (src/node.cc `StartExecution`)
        ["-i", ["-i", "solo.mjs"], E], ["--interactive", ["--interactive", "solo.mjs"], E], ["-i, the file is imported", ["-i", "importer.mjs"], I],
        ["-i -e, argv[1] is started", ["-i", "-e", "1", "solo.mjs"], E], ["-e -i, argv[1] is started", ["-e", "1", "-i", "solo.mjs"], E],
        ["-i --no-interactive -e import, argv[1] names the file", ["-i", "--no-interactive", "-e", 'import("./solo.mjs")', "solo.mjs"], I],
        ["--eval= import, argv[1] names the file", ['--eval=import("./solo.mjs")', "solo.mjs"], I],
        ["-pe import, argv[1] names the file", ["-pe", 'import("./solo.mjs"), ""', "solo.mjs"], I, { blank: true }],
        ["-p without code", ["-p", "--no-warnings", "solo.mjs"], E], ["-p --", ["-p", "--", "solo.mjs"], E],
        ["Worker, from the code of -e", ["-e", 'new (require("node:worker_threads").Worker)("./solo.mjs")'], E],
        ["fork, from the code of -e", ["-e", 'require("node:child_process").fork("./solo.mjs")'], E],
        ["--check, a preload imports the file", ["--import", pathToFileURL(file).href, "--check", "solo.mjs"], I],
        ["argv[1] is -, the code of stdin imports -.js", ["--input-type=module", "-"], I, { cwd: pkg, input: 'import "./-.js";\n' }],
        ["argv[1] is empty, the code of stdin imports index.js", ["--input-type=module", ""], I, { cwd: pkg, input: 'import "./index.js";\n' }],
    ];
    if (WIN) {
        plan.push(["upper case", [path.join(D.toUpperCase(), "solo.mjs")], E]);
        const s = shortName(D);
        if (s) plan.push(["8.3 directory", [path.join(s, "solo.mjs")], E]); else skip("start", "8.3 directory", "this volume makes no 8.3 names");
    }
    // (without this the rows "taken away" would be the same rows twice)
    row("start", "the compiled module reads import.meta.main", { reads: js.solo.includes("import.meta.main") }, { reads: true });
    for (const n of NODES) {
        for (const taken of n.main ? [false, true] : [false]) {
            // the agreement check: the same module without `import.meta.main`, so the runtime asks Node's resolver
            const text = taken ? js.solo.replaceAll("import.meta.main", "undefined") : js.solo;
            write(text);
            for (const [id, args, want, o = {}] of plan) {
                const r = spawn(n.node, args.map((a) => (a === true ? text : a)), { cwd: D, ...o, ...(o.input ? { input: o.input === true ? text : o.input } : {}) });
                if (o.blank) r.out = r.out.replace(/^\n/gm, ""); // the empty value `-p` prints, before or after the module's lines
                const name = `${n.version}${taken ? ", import.meta.main taken away" : ""} | ${id}`;
                // a Node that cannot tell: loud whenever a file was started, never where the answer needs no help
                const known = n.tells || /^(stdin|the text of -e|-e import$)/.test(id);
                row("start", name, known ? OK(r) : { loud: refused(r, n.version).err === loud(n.version) || r.err.includes(loud(n.version).replace("RuntimeError", "Error [RuntimeError]")) }, known ? want : { loud: true });
            }
            if (n.tells) row("start", `${n.version}${taken ? ", import.meta.main taken away" : ""} | KNOWN LIMITATION: a preload imports the file that is started`,
                OK(spawn(n.node, ["--import", pathToFileURL(file).href, "solo.mjs"], { cwd: D })), n.main && !taken ? I : E);
            // the test runner in one process: Node starts the first file and imports the second
            const t = spawn(n.node, ["--test", "--test-reporter=tap", "--experimental-test-isolation=none", "solo.mjs", "solo2.mjs"], { cwd: D });
            if (/bad option/.test(t.err)) { skip("start", `${n.version} | --test, one process`, "this Node has no --experimental-test-isolation"); continue; }
            const names = [...`${t.out}`.matchAll(/^solo2? (?!block$)(\w+)$/gm)].map((m) => m[1]);
            row("start", `${n.version}${taken ? ", import.meta.main taken away" : ""} | --test, one process, two files`, { names }, { names: ["__main__", "solo2"] });
        }
    }
});

family("oldnode", () => {
    const old = NODES.filter((n) => !n.tells);
    if (!old.length) return skip("oldnode", "every row", "no Node below 20.16 in --nodes");
    for (const n of old) {
        const env = { PYTHS_NODE: n.node };
        row("oldnode", `${n.version} | run`, OK(pyths(["run", path.join(src, "solo.ps"), "--quiet"], { env })), cpy.solo);
        for (const [t, code] of [["test_ok", 0], ["test_fail", 1]]) {
            const r = pyths(["test", path.join(src, `${t}.ps`)], { env });
            row("oldnode", `${n.version} | test, ${t}`, { code: r.code, told: (r.out + r.err).includes("cannot tell") }, { code, told: false });
        }
        const inner = path.join(src, "quiet.bundle.js");
        bundle("bundle quiet", "quiet", inner);
        row("oldnode", `${n.version} | bundle whose entry never reads __name__`, OK(spawn(n.node, [inner])), cpy.quiet);
        row("oldnode", `${n.version} | bundle whose entry reads __name__`, refused(spawn(n.node, [bundles.bundle]), n.version), { code: 1, out: "helper helper\n", err: loud(n.version) });
        row("oldnode", `${n.version} | compile`, refused(spawn(n.node, [path.join(src, "solo.js")]), n.version), { code: 1, out: "", err: loud(n.version) });
        row("oldnode", `${n.version} | compile, a function that is never called reads it`, OK(spawn(n.node, [path.join(src, "never.js")])), { code: 0, out: "never read\n", err: "" });
    }
});

const OWN = { code: 0, out: "solo solo\n", err: "" };
family("file", () => {
    const D = path.join(W, "file");
    mkdirSync(D);
    const put = (name, text = js.solo) => { writeFileSync(path.join(D, name), text); return path.join(D, name); };
    const start = (f, ...flags) => OK(spawn(NODE.node, [...flags, f], { cwd: D }));
    const long = put("process_orders_long.mjs", js.solo.replaceAll('"solo", "solo")', '"solo", "process_orders_long")'));
    row("file", "started under its own name", start(long), cpy.solo);
    if (WIN) {
        // (Node starts no file whose extension is spelled `.MJS`, as the 8.3 name has it; a user can type it in lower case)
        const s = shortName(long);
        if (s) row("file", "started through the file's own 8.3 name", start(s.replace(/\.MJS$/, ".mjs")), cpy.solo); else skip("file", "the file's own 8.3 name", "this volume makes no 8.3 names");
        row("file", "another letter case", start(path.join(D, "PROCESS_orders_long.mjs")), cpy.solo);
        // `-o App.js` over an older `app.js`: the volume keeps the old spelling of the name
        row("file", "written over a file of another letter case", start(put("Orders.mjs", js.solo.replaceAll('"solo", "solo")', '"solo", "oRDERS")'))), cpy.solo);
    }
    const nfc = "caf\u00e9", nfd = "cafe\u0301";
    row("file", "the compiler wrote NFC, the file is NFD", start(put(`${nfd}.mjs`, js.solo.replaceAll('"solo", "solo")', `"solo", "${nfc}")`))), cpy.solo);
    row("file", "another extension", start(put("solo.js")), cpy.solo);
    row("file", "renamed by hand (own name, one line)", start(put("renamed.mjs")), { ...OWN, err: line("renamed", "solo", "solo") });
    linkSync(put("solo.mjs"), path.join(D, "hard.mjs"));
    row("file", "a hard link of another name (own name, one line)", start(path.join(D, "hard.mjs")), { ...OWN, err: line("hard", "solo", "solo") });
    try {
        symlinkSync(path.join(D, "solo.mjs"), path.join(D, "bin_name.mjs"), "file");
        row("file", "a symlink of another name", start(path.join(D, "bin_name.mjs")), cpy.solo);
        row("file", "a symlink of another name, --preserve-symlinks-main", start(path.join(D, "bin_name.mjs"), "--preserve-symlinks-main"), cpy.solo);
    } catch (e) {
        skip("file", "a symlink of another name (two rows)", `cannot create a file symlink (${e.code})`);
    }
    const out = path.join(D, "dist_name.js");
    compile("solo", [], out);
    row("file", "compile -o another name", start(out), cpy.solo);
    const piped = must(pyths(["compile", path.join(src, "solo.ps"), "--stdout", "--quiet"]), "compile --stdout").out;
    row("file", "compile --stdout into a file of any name", start(put("any.mjs", piped)), cpy.solo);
});

// a hand-merged file, as a bundler writes one: every module shares the file's `import.meta`
const merge = (...names) => {
    let imports = "", body = "";
    names.forEach((n, i) => {
        const t = js[n].replaceAll("$modname", `$modname${i}`);
        imports += (t.match(/^import .*pyths-runtime.*$/m) ?? [""])[0].replace(/(\b\w+\b)(?=,| \})/g, `$1 as $1_${i}`) + "\n";
        body += t.replace(/^\/\/.*$/gm, "").replace(/^import .*$/gm, "").replace(/^export \{.*$/gm, "").replace(/^export /gm, "")
            .replace(/\b(py[A-Z]\w*|__py\w*)\b/g, `$1_${i}`) + "\n";
    });
    return imports + body;
};
family("host", () => {
    const D = path.join(W, "host");
    mkdirSync(D);
    const put = (name, text) => { writeFileSync(path.join(D, name), text); return path.join(D, name); };
    for (const n of ["helper", "app", "solo"]) put(`${n}.js`, js[n]);
    copyFileSync(bundles.bundle, path.join(D, "app.bundle.js"));
    const page = { code: 0, out: "helper helper\napp app helper\n", err: "" };
    const tag = "Object.defineProperty(p, Symbol.toStringTag, { value: 'process' });";
    // `--import` runs first: the host's `process` is replaced before the runtime loads
    const hosts = {
        "no process": "delete globalThis.process;",
        "a polyfill without argv": "globalThis.process = { browser: true, env: {}, argv: [], versions: {}, cwd: () => '/' };",
        "a polyfill that names the entry": "globalThis.process = { env: {}, argv: ['node', process.argv[1]], execArgv: [], version: 'v20.0.0', versions: { node: '20.0.0' }, getBuiltinModule: process.getBuiltinModule };",
        "a process object with its tag and no argv[1] (a Worker's)": `const p = { env: {}, argv: ['workerd'], execArgv: [], version: 'v22.0.0', versions: { node: '22.0.0' }, getBuiltinModule: process.getBuiltinModule }; ${tag} globalThis.process = p;`,
    };
    for (const [id, code] of Object.entries(hosts)) {
        // the values a run needs are taken before `process` goes; the module graph is imported, `main` forced on
        const pre = pathToFileURL(put("pre.mjs", code)).href;
        for (const [kind, f] of [["compile", "app.js"], ["bundle", "app.bundle.js"]]) {
            for (const main of ["import.meta.main", "true"]) {
                const g = put(`${kind}_${main === "true" ? "forced" : "own"}_app.js`, readFileSync(path.join(D, f), "utf8").replaceAll("import.meta.main", main).replaceAll('"app", "app")', `"app", "${kind}_${main === "true" ? "forced" : "own"}_app")`));
                row("host", `${id} | ${kind}${main === "true" ? ", the bundler sets import.meta.main" : ""}`, OK(spawn(NODE.node, ["--import", pre, g])), page);
            }
        }
    }
    const merged = (file, names, want, id) => row("host", id, OK(spawn(NODE.node, [put(file, merge(...names))])), want);
    merged("bundle.mjs", ["helper", "app"], { ...page, err: line("bundle", "helper", "helper") }, "merged into one file, another name (own names, one line per process)");
    merged("three.mjs", ["helper", "server", "app"], { ...page, out: page.out.replace("app app", "server server\napp app"), err: line("three", "helper", "helper") }, "three merged modules, still one line");
    merged("app.mjs", ["helper", "app"], { ...cpy.app, err: line("app", "helper", "helper") }, "merged into a file named like the entry (the entry is the program)");
    // docs/known-limitations.md: the imported module has the name of the file that was started
    merged("server.mjs", ["server", "quiet_entry"].slice(0, 1), { code: 0, out: "server __main__\nserver block\n", err: "" }, "KNOWN LIMITATION: merged into a file named like an imported module");
    row("host", "a bundler that empties import.meta (own names, silent)", OK(spawn(NODE.node, [put("empty.mjs", merge("helper", "app").replaceAll("import.meta", "({})"))])), page);
    row("host", "the bundle imported by another module", OK(spawn(NODE.node, [put("imports_bundle.mjs", 'import "./app.bundle.js";\n')])), page);
});

family("jshost", () => {
    const D = path.join(W, "jshost");
    mkdirSync(D);
    copyFileSync(bundles.bundle, path.join(D, "app.bundle.js"));
    writeFileSync(path.join(D, "imports.mjs"), 'import "./app.bundle.js";\n');
    for (const [host, args] of [["deno", ["run", "--quiet", "--allow-all"]], ["bun", ["run"]]]) {
        if (!opt[host]) { skip("jshost", host, `no --${host}`); continue; }
        row("jshost", `${host} | the bundle started`, OK(spawn(opt[host], [...args, path.join(D, "app.bundle.js")])), cpy.app);
        row("jshost", `${host} | the bundle imported`, OK(spawn(opt[host], [...args, path.join(D, "imports.mjs")])), { code: 0, out: "helper helper\napp app helper\n", err: "" });
    }
});

family("module", () => {
    const D = path.join(W, "module");
    mkdirSync(D);
    // the import cycle: `cycb` reads `cyca`'s name before `cyca`'s body has run
    writeFileSync(path.join(src, "cyca.ps"), 'import cycb\n\n\ndef who():\n    return __name__\n\n\nprint("a", who())\n');
    writeFileSync(path.join(src, "cycb.ps"), 'from cyca import who\nprint("b sees", who())\n');
    compile("cyca", [], path.join(D, "cyca.js"));
    compile("cycb", [], path.join(D, "cycb.js"));
    for (const f of ["cyca.js", "cycb.js"]) writeFileSync(path.join(D, f), readFileSync(path.join(D, f), "utf8").replace(/from "cyc(\w)"|import "cyc(\w)"/g, (m, a, b) => (a ? `from "./cyc${a}.js"` : `import "./cyc${b}.js"`)));
    row("module", "a function called through an import cycle before its module's body ran (started and imported: one instance, CPython makes two)", OK(spawn(NODE.node, [path.join(D, "cyca.js")])), { code: 0, out: "b sees __main__\na __main__\n", err: "" });

    // one decision per module, one entry lookup per process: counted on the calls into Node
    writeFileSync(path.join(src, "loop.ps"), 'n = 0\nfor i in range(1000):\n    if __name__ == "__main__":\n        n = n + 1\nprint("loop", n)\n');
    const loop = compile("loop", [], path.join(D, "loop.js"));
    const counted = loop.replace("__pyModName(", "(globalThis.asked = (globalThis.asked ?? 0) + 1, __pyModName)(").replaceAll("($modname ??= __pyModName(", "($modname ??= (globalThis.asked = (globalThis.asked ?? 0) + 1, __pyModName)(");
    writeFileSync(path.join(D, "loop.js"), `${counted}\nconsole.log("asked", globalThis.asked);\n`);
    row("module", "1000 reads, one decision", OK(spawn(NODE.node, [path.join(D, "loop.js")])), { code: 0, out: "loop 1000\nasked 1\n", err: "" });
    for (const n of ["helper", "app"]) writeFileSync(path.join(D, `${n}.js`), js[n].replaceAll("import.meta.main", "undefined"));
    const pre = path.join(D, "count.mjs");
    writeFileSync(pre, 'const g = process.getBuiltinModule;\nlet n = 0;\nprocess.getBuiltinModule = function (id) { if (id === "module") n++; return g.call(process, id); };\nprocess.on("exit", () => console.log("lookups", n));\n');
    row("module", "two modules ask Node's resolver, one lookup", OK(spawn(NODE.node, ["--import", pathToFileURL(pre).href, path.join(D, "app.js")])), { code: 0, out: `${cpy.app.out}lookups 1\n`, err: "" });

    // a source named `__main__`: the bare name is the program's alone (CPython: an imported one is `pkg.__main__`)
    const P = path.join(W, "mainstem");
    mkdirSync(path.join(P, "pkg"), { recursive: true });
    writeFileSync(path.join(P, "pkg/__init__.py"), "");
    for (const x of ["ps", "py"]) {
        writeFileSync(path.join(P, `pkg/__main__.${x}`), SRC.helper);
        writeFileSync(path.join(P, `app.${x}`), SRC.app.replace("from helper", "from pkg.__main__"));
    }
    const imported = OK(must(python([path.join(P, "app.py")]), "CPython, pkg.__main__ imported"));
    const main = (args) => must(pyths([...args, "--quiet"], { cwd: P }), args.join(" "));
    const node = (f) => OK(spawn(NODE.node, [path.join(P, f)]));
    const importer = (f) => { writeFileSync(path.join(P, `imports_${f}`), `import { name_of } from "./${f}";\nconsole.log("importer", name_of());\n`); return node(`imports_${f}`); };
    const started = { code: 0, out: "helper __main__\nhelper block\n", err: "" };
    main(["compile", "app.ps", "-o", "app.js", "--no-dts"]);
    main(["compile", "pkg/__main__.ps", "--no-dts"]);
    const text = readFileSync(path.join(P, "app.js"), "utf8").replace(/from "[^"]*pkg[^"]*"/, 'from "./pkg/__main__.js"');
    writeFileSync(path.join(P, "app.js"), text);
    row("module", "compile, a package's __main__ imported from a compiled entry", node("app.js"), imported);
    row("module", "compile, a package's __main__ started", node("pkg/__main__.js"), started);
    main(["bundle", "app.ps", "-o", "app_b.js"]);
    row("module", "bundle, a package's __main__ imported from the entry", node("app_b.js"), { ...imported });
    main(["compile", "pkg/__main__.ps", "-o", "cli.js", "--no-dts"]);
    row("module", "__main__.ps, compile -o cli.js, imported", importer("cli.js"), { code: 0, out: "helper cli\nimporter cli\n", err: "" });
    row("module", "__main__.ps, compile -o cli.js, started", node("cli.js"), started);
    main(["bundle", "pkg/__main__.ps", "-o", "cli_b.js"]);
    row("module", "__main__.ps, bundle -o cli_b.js, started", node("cli_b.js"), started);
    writeFileSync(path.join(P, "imports_b.mjs"), 'import "./cli_b.js";\n');
    row("module", "__main__.ps, bundle -o cli_b.js, imported", node("imports_b.mjs"), { code: 0, out: "helper cli_b\n", err: "" });
    row("module", "__main__.ps, run", OK(pyths(["run", path.join(P, "pkg/__main__.ps"), "--quiet"], { env: { PYTHS_NODE: NODE.node } })), started);

    // the compile cache: files of equal text, and one file written under two names
    const C = path.join(W, "cache");
    mkdirSync(C);
    writeFileSync(path.join(C, "pyths.toml"), "");
    const env = { PYTHS_NO_CACHE: undefined };
    const cached = (from, to) => {
        must(pyths(["compile", path.join(C, from), "-o", path.join(C, to), "--target", "js", "--no-dts", "--quiet"], { env, cwd: C }), `compile ${from}`);
        return OK(spawn(NODE.node, [path.join(C, to)], { cwd: C }));
    };
    for (const n of ["one", "two"]) writeFileSync(path.join(C, `${n}.ps`), 'def name_of():\n    return __name__\n\n\nif __name__ == "__main__":\n    print("block")\n');
    for (const [from, to] of [["one.ps", "one.js"], ["two.ps", "two.js"], ["two.ps", "three.js"]]) row("module", `the compile cache: ${from} to ${to}`, cached(from, to), { code: 0, out: "block\n", err: "" });
    writeFileSync(path.join(C, "ask.mjs"), 'for (const m of ["one", "two", "three"]) console.log((await import(`./${m}.js`)).name_of());\n');
    row("module", "the compile cache: each output has its own module's name", OK(spawn(NODE.node, [path.join(C, "ask.mjs")], { cwd: C })), { code: 0, out: "one\ntwo\ntwo\n", err: "" });
});

// ---- the verdict
let red = 0;
for (const r of rows) {
    r.ok = JSON.stringify(r.got) === JSON.stringify(r.want);
    if (!r.ok) {
        red++;
        if (!opt.json || red <= 5) console.log(`RED ${r.family} | ${r.id}\n    got  ${JSON.stringify(r.got).slice(0, 600)}\n    want ${JSON.stringify(r.want)}`);
    }
}
for (const n of notRun) console.log(`NOT RUN ${n}`);
if (opt.json) writeFileSync(opt.json, JSON.stringify({ nodes: NODES.map((n) => n.version), rows, notRun }, null, 1));
const tally = {};
for (const r of rows) (tally[r.family] ??= [0, 0])[r.ok ? 0 : 1]++;
console.log(`modname: ${rows.length} rows (${Object.entries(tally).map(([f, [g, b]]) => `${f} ${g}${b ? ` + ${b} RED` : ""}`).join(", ")}), ${red} RED, ${notRun.length} not run; Node ${NODES.map((n) => n.version).join(", ")}`);
rmSync(W, { recursive: true, force: true, maxRetries: 5 });
process.exitCode = red || !rows.length ? 1 : 0;
