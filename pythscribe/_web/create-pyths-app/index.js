#!/usr/bin/env node

import { mkdirSync, writeFileSync, readFileSync, existsSync } from "node:fs";
import { resolve, join, isAbsolute, relative, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const projectName = process.argv[2] || "my-pyths-app";

// Pin the generated app's PythScribe deps to THIS scaffolder's own version, read
// at runtime — so they can never drift from the release (set-version bumps
// create-pyths-app's package.json; this reflects it automatically).
const PYTHS_VERSION = JSON.parse(
    readFileSync(new URL("./package.json", import.meta.url), "utf8"),
).version;

// A15 hardening: confine the scaffold target to a subdirectory of the CWD.
// Reject absolute paths and any `..` escape (e.g. `../../../tmp/x`) so the
// scaffolder cannot write files outside the directory it was invoked in.
if (isAbsolute(projectName)) {
    console.error(
        `\nError: project name must be a relative path inside the current directory, not an absolute path: ${projectName}\n`
    );
    process.exit(1);
}
const projectDir = resolve(process.cwd(), projectName);
const rel = relative(process.cwd(), projectDir);
if (rel === "" || rel.startsWith("..") || isAbsolute(rel)) {
    console.error(
        `\nError: project directory must be inside the current directory. "${projectName}" resolves outside it.\n`
    );
    process.exit(1);
}

console.log(`\nCreating PythScribe app in ${projectDir}...\n`);

// Create directory structure
const dirs = [
    "",
    "app",
    "components",
    "public",
    "scripts",
];

for (const dir of dirs) {
    mkdirSync(join(projectDir, dir), { recursive: true });
}

// package.json
writeFileSync(
    join(projectDir, "package.json"),
    JSON.stringify(
        {
            name: projectName,
            version: "0.1.0",
            private: true,
            type: "module",
            scripts: {
                predev: "node scripts/precompile-client.mjs",
                dev: "next dev",
                prebuild: "node scripts/precompile-client.mjs",
                build: "next build",
                start: "next start",
            },
            dependencies: {
                next: "^16.2.9",
                react: "^19.2.0",
                "react-dom": "^19.2.0",
                pythscribe: `^${PYTHS_VERSION}`,
                "pyths-runtime": `^${PYTHS_VERSION}`,
                "next-plugin-pyths": `^${PYTHS_VERSION}`,
            },
        },
        null,
        2
    ) + "\n"
);

// next.config.mjs
writeFileSync(
    join(projectDir, "next.config.mjs"),
    `import withPyths from "next-plugin-pyths";

/** @type {import('next').NextConfig} */
const nextConfig = {};

export default withPyths(nextConfig);
`
);

// .gitignore (the precompiled client islands are build outputs)
writeFileSync(
    join(projectDir, ".gitignore"),
    `node_modules/
.next/
next-env.d.ts
components/**/*.client.js
`
);

// app/layout.ps (a server component: the root layout)
writeFileSync(
    join(projectDir, "app", "layout.ps"),
    `metadata = {"title": "PythScribe App", "description": "Built with PythScribe"}

@component
def RootLayout(children):
    return html(lang="en",
        body(children),
    )

__default__ = RootLayout
`
);

// app/page.ps (a server component: the page; the interactive part is a client island)
writeFileSync(
    join(projectDir, "app", "page.ps"),
    `from ..components.counter import Counter

@component
def Home():
    return main(class_name="container",
        h1("Welcome to PythScribe!"),
        p("Write Python. Ship to the Web."),
        Counter(),
    )

__default__ = Home
`
);

// components/counter.ps (a client island: precompiled by scripts/precompile-client.mjs)
writeFileSync(
    join(projectDir, "components", "counter.ps"),
    `"use client"
from react import use_state

@component
def Counter():
    count, set_count = use_state(0)
    return div(class_name="counter",
        p(f"Count: {count}"),
        button(on_click=lambda: set_count(count + 1), "Increment"),
        button(on_click=lambda: set_count(count - 1), "Decrement"),
    )
`
);

// components/header.ps
writeFileSync(
    join(projectDir, "components", "header.ps"),
    `"use client"

@component
def Header(title):
    return header(class_name="header",
        nav(
            h1(title),
            ul(
                li(a(href="/", "Home")),
                li(a(href="/about", "About")),
            ),
        ),
    )
`
);

// scripts/precompile-client.mjs (run as predev / prebuild): the client islands, compiled ahead of the server
writeFileSync(
    join(projectDir, "scripts", "precompile-client.mjs"),
    [
        "// Precompiles every \"use client\" component under components/ to a sibling",
        "// `<name>.client.js` before `next dev` / `next build` (wired as predev / prebuild).",
        "//",
        "// Next's client graph cannot take a custom-extension (.ps/.psc) module as a",
        "// client boundary, so client islands are compiled ahead of time to plain .js;",
        "// server components, layouts and pages compile through next-plugin-pyths live.",
        "// The loader's import rewrite prefers `.client.js`, so `from ..components.counter",
        "// import Counter` in a page resolves to the precompiled island.",
        "//",
        "// The compiler is the one the loader uses (PYTHS_BIN when set, which `pyths dev`",
        "// exports; else the app's `pythscribe` package).",
        "import { execFileSync } from \"node:child_process\";",
        "import { readdirSync, readFileSync } from \"node:fs\";",
        "import { dirname, join } from \"node:path\";",
        "import { fileURLToPath } from \"node:url\";",
        "import { resolvePythsCommand, rewritePsImportsInFile } from \"next-plugin-pyths/loader.js\";",
        "",
        "const root = join(dirname(fileURLToPath(import.meta.url)), \"..\");",
        "",
        "/** True when the first statement (after an optional docstring and comments) is \"use client\". */",
        "function isUseClient(src) {",
        "    const body = src.replace(/^\\s*(\"\"\"[\\s\\S]*?\"\"\"|'''[\\s\\S]*?''')\\s*/, \"\");",
        "    const first = body.split(\"\\n\").find((l) => l.trim() !== \"\" && !l.trim().startsWith(\"#\")) ?? \"\";",
        "    return first.trim() === '\"use client\"' || first.trim() === \"'use client'\";",
        "}",
        "",
        "function sources(dir) {",
        "    const out = [];",
        "    for (const e of readdirSync(dir, { withFileTypes: true })) {",
        "        const p = join(dir, e.name);",
        "        if (e.isDirectory()) out.push(...sources(p));",
        "        else if (e.name.endsWith(\".ps\")) out.push(p);",
        "    }",
        "    return out.sort();",
        "}",
        "",
        "const cmd = resolvePythsCommand({});",
        "let n = 0;",
        "for (const src of sources(join(root, \"components\"))) {",
        "    if (!isUseClient(readFileSync(src, \"utf8\"))) continue;",
        "    const out = src.replace(/\\.ps$/, \".client.js\");",
        "    // --emit-deps: the compiler records the imports it wrote; the rewrite reads only that record.",
        "    execFileSync(cmd.command, [...(cmd.prefixArgs || []), \"compile\", src, \"-o\", out, \"--quiet\", \"--emit-deps\"], { stdio: \"inherit\" });",
        "    rewritePsImportsInFile(out, src);",
        "    n++;",
        "}",
        "console.log(`precompile-client: ${n} island(s) compiled`);",
    ].join("\n") + "\n"
);

// Claude Code skills — scaffold the authoring skills into .claude/skills/ so an
// agent working in this project can write idiomatic .ps and compress to .psc. The
// bundle ships in this package under ./skills/ (see scripts/copy-skills.cjs).
const skillsSrc = join(dirname(fileURLToPath(import.meta.url)), "skills");
const skillMap = [
    ["pythscribe-language.md", "pythscribe-language"],
    ["compressing-ps-to-psc.md", "compressing-ps-to-psc"],
];
const scaffoldedSkills = [];
for (const [file, name] of skillMap) {
    const from = join(skillsSrc, file);
    if (!existsSync(from)) continue; // bundle absent (running from source w/o prepack)
    const destDir = join(projectDir, ".claude", "skills", name);
    mkdirSync(destDir, { recursive: true });
    writeFileSync(join(destDir, "SKILL.md"), readFileSync(from, "utf8"));
    scaffoldedSkills.push(name);
}

console.log("Created project files:");
console.log("  package.json");
console.log("  next.config.mjs");
console.log("  .gitignore");
console.log("  app/layout.ps");
console.log("  app/page.ps");
console.log("  components/counter.ps");
console.log("  components/header.ps");
console.log("  scripts/precompile-client.mjs");
for (const name of scaffoldedSkills) {
    console.log(`  .claude/skills/${name}/SKILL.md`);
}
console.log("");
console.log("Get started:");
console.log(`  cd ${projectName}`);
console.log("  npm install");
console.log("  npm run dev");
console.log("");
