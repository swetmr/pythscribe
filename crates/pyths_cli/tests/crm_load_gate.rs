//! The load gate of the correctly rounded routine links: every module the build ships, and the emitted module of a
//! corpus of programs, is LOADED, and the load is judged from ONE structured report the loading process writes.
//!
//! A static pass decides which `import "pyths-runtime/crm/<f>"` links a module carries
//! (`pyths_codegen_js::crm_reach`), and a static pass judges the runtime's own load-time code
//! (`crm_sites_reached_at_load`). Both model what JavaScript evaluates at load; this gate evaluates it.
//!
//! The one load harness is `crm_load/load_report.mjs`, preloaded as `node --import <url>?cfg=<json> <entry>`. When
//! the process exits (after the event loop drains, on `process.exit`, or after an uncaught error) it writes a JSON
//! report: the exit code; whether the entry module's body started; every uncaught exception and unhandled
//! rejection with its type; every import edge of the run where Node resolved it (deferred `import()` included);
//! the whole link table (every name, the value's function name and the module that registered it) and every
//! `__crmLink` call. Nothing is read from the program's stdout or stderr. A missing report is RED.
//!
//! * Every module of every runtime copy is loaded ALONE, in its own Node process, as the entry module. The module
//!   set is the shipped package's own file list: the npm package `runtime/` (its `package.json` `files`, every
//!   `exports` target shipped; checked against `npm pack --dry-run`), the pip payload (the `pythscribe` package-data
//!   globs of `pyproject.toml`), the package `pyths run` materializes (the binary's embedded file table), every
//!   committed per-artifact bundle `**/__pythscribe__/*/pyths-runtime` (every file), and the re-export shims
//!   `crates/pyths_runtime/js` (in-repo, not shipped). Against the copy's section of the committed
//!   `crm_load/import_lists.json`: exit 0 and no error; the module's edges are exactly its listed imports (both
//!   directions) and resolve inside the copy; the link table and the registration calls are exactly its listed
//!   `links` (name -> registering module `#` function name); the copy's module set is the listed set.
//! * The emitted module of a corpus of programs (the default corpus below; the whole `tests/differential/run.mjs`
//!   corpus with `PYTHS_CRM_LOAD_ROWS=<run.mjs --list-rows json>`): compiled by the shipped binary, its links for
//!   routines outside `crm_reach::reached_routines` removed, run as the entry module. RED: an edge that fails to
//!   resolve or load; an edge of the emitted module not on `package_imports::RUNTIME_PACKAGE_SPECIFIERS` (a routine
//!   link only if kept) or `EMITTED_LOCAL`; an edge of a runtime module not on the `package` list; a link table other
//!   than exactly the kept routines, each registered by its own module; any error or a non-zero exit. In the full
//!   corpus only, a run whose one error is an uncaught exception thrown after its module was entered is the
//!   program's own outcome when CPython 3.14.7, running the same source, exits with the same status and the same
//!   exception type (CPython never raises `PythscribeRefused`, the type `crm-unlinked` throws, so that is RED); any
//!   other non-zero outcome only when it equals, field for field, the program's entry in the committed
//!   `crm_load/expected_outcomes.json` (a documented divergence: an `_xfail` row or a run.mjs failing row; never
//!   `crm-unlinked`); an entry whose outcome no longer occurs is RED.
//!
//! Paired controls: Codex r6's B1-B5 plants (a missing export, `process.exitCode = 3`, a deferred throw, a deferred
//! import, an import after ordinary stderr output, an added `src/crm/hypot.js`, an extra registration); Codex r5's
//! `sin.js` plant in the pip copy; the post-emission `nosuch` and `node:fs`; dropped, stale and off-list entries; an
//! unlisted module; the round-5 load-time plants; a link removed by hand; a swallowed failed import.
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use pyths_codegen_js::package_imports::RUNTIME_PACKAGE_SPECIFIERS;
use serde_json::{json, Value};

const PLANTS: &[(&str, &str)] = &[
    (
        "callee called at load",
        "const __eagerUnused = pyPow(2, 0.5);\n",
    ),
    (
        "invoked function expression",
        "const unused = function () { return __crm(\"tan\")(0); }();\n",
    ),
    (
        "class static block",
        "class __EagerStatic { static { pyPow(2, 0.5); } }\n",
    ),
    (
        "top-level getter called at load",
        "const __g = { get v() { return __crm(\"tan\")(0); } };\n__g.v;\n",
    ),
];

/// Codex r5 F1's plant, verbatim, appended to the pip copy's `src/crm/sin.js`.
const CODEX_SIN_PLANT: &str = "import { pyPow } from \"../operators.js\";\nconst g = { get v() { return pyPow(2, 0.5); } };\ng.v;\n";

/// Import edges an emitted module may have besides the runtime package's specifiers: its own `.glue.js` sidecar
/// (a `@wasm` function's glue, written next to it by `pyths compile`) and the two host modules the glue reads its
/// `.wasm` with. `{stem}` is the module's file stem.
const EMITTED_LOCAL: &[&str] = &["./{stem}.glue.js", "node:fs/promises", "node:url"];

/// The longest one load may take (a module or program that never exits is RED, never a hang).
const LOAD_TIMEOUT: Duration = Duration::from_secs(120);

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn gate_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/crm_load")
}

fn routines() -> Vec<String> {
    let r: Vec<String> = RUNTIME_PACKAGE_SPECIFIERS
        .iter()
        .filter_map(|s| s.strip_prefix("pyths-runtime/crm/"))
        .map(str::to_string)
        .collect();
    assert!(r.len() >= 12, "{r:?}: the routine list is vacuous");
    r
}

fn url_to_path(url: &str) -> Option<PathBuf> {
    let rest = url.strip_prefix("file://")?;
    let rest = if cfg!(windows) {
        rest.trim_start_matches('/')
    } else {
        rest
    };
    let b = rest.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let Ok(v) = u8::from_str_radix(&rest[i + 1..i + 3], 16) {
                out.push(v);
                i += 3;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    Some(PathBuf::from(String::from_utf8(out).ok()?))
}

/// Percent-encode everything but RFC 3986 unreserved characters and `/` (`keep_colon`: also `:`).
fn pct(s: &str, keep: &[u8]) -> String {
    let mut o = String::new();
    for &b in s.as_bytes() {
        if b.is_ascii_alphanumeric() || b"-._~".contains(&b) || keep.contains(&b) {
            o.push(b as char);
        } else {
            o.push_str(&format!("%{b:02X}"));
        }
    }
    o
}

fn file_url(p: &Path) -> String {
    let s = canon(p).to_string_lossy().replace('\\', "/");
    let s = s.trim_start_matches("//?/").to_string();
    let lead = if s.starts_with('/') { "" } else { "/" };
    format!("file://{lead}{}", pct(&s, b"/:"))
}

fn canon(p: &Path) -> PathBuf {
    std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf())
}

/// The one spelling of a path this gate hands to Node: links and Windows 8.3 names resolved, without the verbatim
/// prefix (Node's entry argument refuses it). Node resolves links in a module's URL but keeps 8.3 names, and the
/// report harness knows a module by its URL alone, so the entry, the working directory, the link table and the
/// expected modules all go through here.
fn node_path(p: &Path) -> PathBuf {
    let c = canon(p);
    let s = c.to_string_lossy();
    if let Some(unc) = s.strip_prefix(r"\\?\UNC\") {
        PathBuf::from(format!(r"\\{unc}"))
    } else if let Some(plain) = s.strip_prefix(r"\\?\") {
        PathBuf::from(plain)
    } else {
        c
    }
}

/// `p` relative to `root` with `/` separators, if inside it.
fn rel(root: &Path, p: &Path) -> Option<String> {
    canon(p)
        .strip_prefix(canon(root))
        .ok()
        .map(|r| r.to_string_lossy().replace('\\', "/"))
}

// ---------------------------------------------------------------------------------------------------------------
// The report

#[derive(Debug, Clone)]
struct Edge {
    parent: Option<String>,
    specifier: String,
    url: Option<String>,
    error: Option<String>,
}

#[derive(Debug, Clone)]
struct ErrRec {
    origin: String,
    ty: String,
    message: String,
    entered: bool,
    /// the byte length of the run's stderr when the error was observed (None: not a regular file)
    stderr_at: Option<u64>,
}

#[derive(Debug, Clone)]
struct Reg {
    name: String,
    func: String,
    by: String,
    /// the harness's by-reference comparison of the value with its expected export: "same" or why not
    same: String,
}

#[derive(Debug, Clone)]
struct Table {
    entries: Vec<Reg>,
    calls: Vec<Reg>,
}

#[derive(Debug, Clone)]
struct Report {
    exit_code: Option<i64>,
    entered: bool,
    errors: Vec<ErrRec>,
    edges: Vec<Edge>,
    table: Option<Table>,
}

/// One process's load: its exit status, its output (for messages only, never judged), and its report.
#[derive(Debug, Clone)]
struct LoadRun {
    status: Option<i32>,
    stdout: String,
    stderr: String,
    report: Result<Report, String>,
}

fn s(v: &Value, k: &str) -> String {
    v[k].as_str().unwrap_or("").to_string()
}

fn parse_report(text: &str) -> Result<Report, String> {
    let v: Value = serde_json::from_str(text).map_err(|e| format!("unparsable report: {e}"))?;
    let arr = |k: &str| -> Result<Vec<Value>, String> {
        v[k].as_array()
            .cloned()
            .ok_or_else(|| format!("report without `{k}`"))
    };
    let regs = |x: &Value| -> Vec<Reg> {
        x.as_array()
            .map(|a| {
                a.iter()
                    .map(|r| Reg {
                        name: s(r, "name"),
                        func: s(r, "fn"),
                        by: s(r, "by"),
                        same: s(r, "same"),
                    })
                    .collect()
            })
            .unwrap_or_default()
    };
    let uninstrumented = arr("uninstrumented")?;
    if !uninstrumented.is_empty() {
        return Err(format!(
            "the load harness never instrumented a module it was given, which loaded under another URL: {}",
            json!(uninstrumented)
        ));
    }
    Ok(Report {
        exit_code: v["exitCode"].as_i64(),
        entered: v["entered"].as_bool().ok_or("report without `entered`")?,
        errors: arr("errors")?
            .iter()
            .map(|e| ErrRec {
                origin: s(e, "origin"),
                ty: s(e, "type"),
                message: s(e, "message"),
                entered: e["entered"].as_bool().unwrap_or(false),
                stderr_at: e["stderrAt"].as_u64(),
            })
            .collect(),
        edges: arr("edges")?
            .iter()
            .map(|e| Edge {
                parent: e["parent"].as_str().map(str::to_string),
                specifier: s(e, "specifier"),
                url: e["url"].as_str().map(str::to_string),
                error: e["error"].as_str().map(str::to_string),
            })
            .collect(),
        table: if v["table"].is_null() {
            None
        } else {
            Some(Table {
                entries: regs(&v["table"]["entries"]),
                calls: regs(&v["table"]["calls"]),
            })
        },
    })
}

/// The value a link-table name must hold: (name, the module that exports it, the export's name).
type Expect = (String, PathBuf, String);

/// Load `entry` (the entry module) under the report harness, in `cwd`; `table`: the link-table module to
/// instrument; `expect`: the export each table name must hold, compared by reference in the loaded realm. A run
/// that outlives `LOAD_TIMEOUT` is killed (its report is then missing: RED).
fn load_run(entry: &Path, cwd: &Path, table: Option<&Path>, expect: &[Expect]) -> LoadRun {
    let expect: Vec<Expect> = expect
        .iter()
        .map(|(n, m, e)| (n.clone(), node_path(m), e.clone()))
        .collect();
    load_run_as_spelled(
        &node_path(entry),
        &node_path(cwd),
        table.map(node_path).as_deref(),
        &expect,
    )
}

/// `load_run` below its path rule: every path reaches Node as spelled. Only `load_run` and the controls call it.
fn load_run_as_spelled(
    entry: &Path,
    cwd: &Path,
    table: Option<&Path>,
    expect: &[Expect],
) -> LoadRun {
    let scratch = tempfile::tempdir().unwrap();
    let out = scratch.path().join("report.json");
    let exp: serde_json::Map<String, Value> = expect
        .iter()
        .map(|(n, m, e)| {
            (
                n.clone(),
                json!({"module": m.to_string_lossy(), "export": e}),
            )
        })
        .collect();
    let cfg = json!({
        "out": out.to_string_lossy(),
        "table": table.map(|t| t.to_string_lossy().to_string()).unwrap_or_default(),
        "expect": exp,
    })
    .to_string();
    let preload = format!(
        "{}?cfg={}",
        file_url(&gate_dir().join("load_report.mjs")),
        pct(&cfg, b"")
    );
    let so = scratch.path().join("stdout");
    let se = scratch.path().join("stderr");
    let mut child = Command::new("node")
        .arg("--import")
        .arg(&preload)
        .arg(entry)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(std::fs::File::create(&so).unwrap())
        .stderr(std::fs::File::create(&se).unwrap())
        .spawn()
        .expect("node runs");
    let start = Instant::now();
    let status = loop {
        if let Some(st) = child.try_wait().unwrap() {
            break st.code();
        }
        if start.elapsed() > LOAD_TIMEOUT {
            let _ = child.kill();
            let _ = child.wait();
            break None;
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    let report = match std::fs::read_to_string(&out) {
        Ok(t) => parse_report(&t),
        Err(e) => Err(format!("no load report ({e})")),
    };
    LoadRun {
        status,
        stdout: String::from_utf8_lossy(&std::fs::read(&so).unwrap_or_default()).to_string(),
        stderr: String::from_utf8_lossy(&std::fs::read(&se).unwrap_or_default()).to_string(),
        report,
    }
}

/// Run `f` over `items` on every core; results in order.
fn par_map<T: Sync, R: Send>(items: &[T], f: impl Fn(&T) -> R + Sync) -> Vec<R> {
    let threads = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(2)
        .min(items.len().max(1));
    let next = std::sync::atomic::AtomicUsize::new(0);
    let out = std::sync::Mutex::new(Vec::new());
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| loop {
                let i = next.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                let Some(it) = items.get(i) else { break };
                let r = f(it);
                out.lock().unwrap().push((i, r));
            });
        }
    });
    let mut v = out.into_inner().unwrap();
    v.sort_by_key(|(i, _)| *i);
    v.into_iter().map(|(_, r)| r).collect()
}

// ---------------------------------------------------------------------------------------------------------------
// Shipped file lists

/// Does `path` (relative, `/`-separated) match the glob `pat`? `**` = zero or more whole segments, `*` / `?` within
/// one segment; a `*` or `?` never matches a leading `.` (glob and npm `files` semantics).
fn glob_match(pat: &str, path: &str) -> bool {
    fn seg(p: &[u8], s: &[u8], first: bool) -> bool {
        match (p.first(), s.first()) {
            (None, None) => true,
            (Some(b'*'), _) => {
                if first && s.first() == Some(&b'.') {
                    return false;
                }
                seg(&p[1..], s, false) || (!s.is_empty() && seg(p, &s[1..], false))
            }
            (Some(b'?'), Some(&c)) => !(first && c == b'.') && seg(&p[1..], &s[1..], false),
            (Some(a), Some(b)) => a == b && seg(&p[1..], &s[1..], false),
            _ => false,
        }
    }
    fn segs(p: &[&str], s: &[&str]) -> bool {
        match p.first() {
            None => s.is_empty(),
            Some(&"**") => {
                segs(&p[1..], s) || (!s.is_empty() && !s[0].starts_with('.') && segs(p, &s[1..]))
            }
            Some(x) => {
                !s.is_empty() && seg(x.as_bytes(), s[0].as_bytes(), true) && segs(&p[1..], &s[1..])
            }
        }
    }
    let p: Vec<&str> = pat.trim_start_matches("./").split('/').collect();
    let s: Vec<&str> = path.split('/').collect();
    segs(&p, &s)
}

/// Every file under `dir` (relative, `/`-separated, sorted), `.git` excepted (`node_modules` included: a copy that
/// ships one ships its files).
fn all_files(dir: &Path) -> Vec<String> {
    fn walk(root: &Path, d: &Path, out: &mut Vec<String>) {
        let Ok(rd) = std::fs::read_dir(d) else { return };
        for e in rd.flatten() {
            let p = e.path();
            let name = e.file_name().to_string_lossy().to_string();
            if p.is_dir() {
                if name != ".git" {
                    walk(root, &p, out);
                }
            } else {
                out.push(
                    p.strip_prefix(root)
                        .unwrap()
                        .to_string_lossy()
                        .replace('\\', "/"),
                );
            }
        }
    }
    let mut out = Vec::new();
    walk(dir, dir, &mut out);
    out.sort();
    out
}

/// The files npm packs from the package at `dir`: its `package.json` `files` patterns (a directory entry takes
/// its whole tree), plus what npm always includes (`package.json`, a top-level README / LICENSE). Every `exports`
/// target must be one of them (a `*` target must match at least one); a target that ships nothing is an error.
fn npm_files(dir: &Path) -> Result<Vec<String>, String> {
    let pj: Value = serde_json::from_str(
        &std::fs::read_to_string(dir.join("package.json")).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())?;
    let pats: Vec<String> = pj["files"]
        .as_array()
        .ok_or("package.json has no `files` list")?
        .iter()
        .map(|x| {
            x.as_str()
                .unwrap_or("")
                .trim_start_matches("./")
                .to_string()
        })
        .collect();
    // npm never packs a `node_modules` tree (the package has no bundled dependencies; `npm pack` is the check)
    let all: Vec<String> = all_files(dir)
        .into_iter()
        .filter(|f| !f.split('/').any(|seg| seg == "node_modules"))
        .collect();
    let mut out: BTreeSet<String> = BTreeSet::new();
    for f in &all {
        let top = !f.contains('/');
        let always = f == "package.json"
            || (top && {
                let u = f.to_ascii_uppercase();
                u.starts_with("README") || u.starts_with("LICENSE") || u.starts_with("LICENCE")
            });
        let selected = pats.iter().any(|p| {
            glob_match(p, f) || {
                let d = p.trim_end_matches('/');
                f.starts_with(&format!("{d}/")) && dir.join(d).is_dir()
            }
        });
        if always || selected {
            out.insert(f.clone());
        }
    }
    let mut targets = Vec::new();
    fn collect(v: &Value, out: &mut Vec<String>) {
        match v {
            Value::String(s) => out.push(s.clone()),
            Value::Object(m) => m.values().for_each(|x| collect(x, out)),
            Value::Array(a) => a.iter().for_each(|x| collect(x, out)),
            _ => {}
        }
    }
    collect(&pj["exports"], &mut targets);
    for key in ["main", "module"] {
        if let Some(m) = pj[key].as_str() {
            targets.push(m.to_string());
        }
    }
    for t in targets {
        let t = t.trim_start_matches("./");
        let hit = if let Some((a, b)) = t.split_once('*') {
            out.iter()
                .any(|f| f.len() > a.len() + b.len() && f.starts_with(a) && f.ends_with(b))
        } else {
            out.contains(t)
        };
        if !hit {
            return Err(format!(
                "`exports` / `main` target `./{t}` is not a file npm packs"
            ));
        }
    }
    Ok(out.into_iter().collect())
}

/// The setuptools the selection runs: the oracle's own, else the committed `[build-system] requires` installed once
/// per test process into a private directory (`pip_selection.py --provision`; a stock CPython 3.14, as the CI test
/// job's, ships pip only). A failure FAILS every selection with the one message that names the install command.
fn setuptools_dir() -> PathBuf {
    static DIR: std::sync::OnceLock<Result<PathBuf, String>> = std::sync::OnceLock::new();
    let got = DIR.get_or_init(|| {
        let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("crm_load_setuptools");
        let out = selection_script(&["--provision".into(), canon(&repo()), dir.clone()]);
        match out.status.success() {
            true => Ok(dir),
            false => Err(String::from_utf8_lossy(&out.stderr).into_owned()),
        }
    });
    got.clone()
        .unwrap_or_else(|e| panic!("setuptools' selection of the pip payload failed: {e}"))
}

/// `crm_load/pip_selection.py <args>` under the oracle interpreter.
fn selection_script(args: &[PathBuf]) -> std::process::Output {
    let (bin, pre) = oracle();
    Command::new(bin)
        .args(pre)
        // no -I: setuptools may be a user-site install; -E -P still keep the environment and the cwd out
        .args(["-E", "-P"])
        .arg(gate_dir().join("pip_selection.py"))
        .args(args)
        .stdin(Stdio::null())
        .output()
        .expect("the oracle interpreter runs")
}

/// The files the wheel ships from the payload at `dir` (a `.../_runtime/pyths-runtime` directory): setuptools' own
/// selection (`build_py.find_data_files` over the committed `pyproject.toml`), run by `crm_load/pip_selection.py`
/// under the oracle interpreter. A missing setuptools, or any other failure, FAILS: there is no fallback walk.
fn pip_files(dir: &Path) -> Vec<String> {
    let out = selection_script(&[canon(&repo()), canon(dir), setuptools_dir()]);
    assert!(
        out.status.success(),
        "setuptools' selection of the pip payload failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let files: Vec<String> =
        serde_json::from_slice(&out.stdout).expect("pip_selection.py prints a JSON list");
    assert!(
        !files.is_empty(),
        "setuptools selects nothing from {}",
        dir.display()
    );
    files
}

fn embedded_files() -> Vec<String> {
    let mut m: Vec<String> = pyths_runtime::runtime_package_files()
        .iter()
        .map(|(p, _)| p.to_string())
        .collect();
    m.sort();
    m
}

fn is_module(f: &str) -> bool {
    f.ends_with(".js") || f.ends_with(".mjs") || f.ends_with(".cjs")
}

/// A shipped file that is not a module must be of a known kind; anything else (a `.json` data file, a `.wasm`, a
/// `.ts`) is reported so a new kind is a decision, not a silent pass.
fn unknown_kinds(files: &[String]) -> Vec<String> {
    files
        .iter()
        .filter(|f| {
            let base = f.rsplit('/').next().unwrap();
            !(is_module(f)
                || f.ends_with(".map")
                || base == "package.json"
                || base == "README.md"
                || base == "LICENSE")
        })
        .cloned()
        .collect()
}

/// The repo-internal re-export shims: every `.js` / `.mjs` file except test scripts (`*.test.*`, `*_test.*`).
fn shim_modules(dir: &Path) -> Vec<String> {
    all_files(dir)
        .into_iter()
        .filter(|f| is_module(f) && !f.contains(".test.") && !f.contains("_test."))
        .collect()
}

// ---------------------------------------------------------------------------------------------------------------
// Runtime copies

/// A copy's section of the committed list.
#[derive(Debug, Clone)]
struct Section {
    link_table: String,
    /// Directories outside the copy (relative to it) its edges may resolve into (the shims' canonical package).
    external_roots: Vec<String>,
    /// module -> (imports, links: routine name -> `<registering module>#<function name>`)
    modules: BTreeMap<String, (BTreeSet<String>, BTreeMap<String, String>)>,
}

fn lists_path() -> PathBuf {
    gate_dir().join("import_lists.json")
}

fn sections() -> BTreeMap<String, Section> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(lists_path()).unwrap()).unwrap();
    let mut out = BTreeMap::new();
    for (name, sv) in v["sections"].as_object().unwrap() {
        let strs = |x: &Value| -> BTreeSet<String> {
            x.as_array()
                .unwrap()
                .iter()
                .map(|y| y.as_str().unwrap().to_string())
                .collect()
        };
        let mut modules = BTreeMap::new();
        for (m, e) in sv["modules"].as_object().unwrap() {
            let links: BTreeMap<String, String> = e["links"]
                .as_object()
                .unwrap_or_else(|| panic!("{name}: {m}: `links` is a name -> module#function map"))
                .iter()
                .map(|(k, x)| (k.clone(), x.as_str().unwrap().to_string()))
                .collect();
            modules.insert(m.clone(), (strs(&e["imports"]), links));
        }
        out.insert(
            name.clone(),
            Section {
                link_table: sv["link_table"].as_str().unwrap().to_string(),
                external_roots: strs(&sv["external_roots"]).into_iter().collect(),
                modules,
            },
        );
    }
    out
}

/// A module path as the copy names it: relative to the copy, or `<external root>/<rel>` inside an external root.
fn name_in_copy(dir: &Path, roots: &[String], p: &Path) -> Option<String> {
    rel(dir, p).or_else(|| {
        roots
            .iter()
            .find_map(|r| rel(&dir.join(r), p).map(|x| format!("{r}/{x}")))
    })
}

/// The link table of a report as `name -> <module>#<function>` (entries) and the registration calls (sorted);
/// `naming` turns a file URL into the copy's module name.
fn observed_links(
    t: &Option<Table>,
    naming: &dyn Fn(&str) -> String,
) -> (BTreeMap<String, String>, Vec<String>) {
    let Some(t) = t else {
        return (BTreeMap::new(), Vec::new());
    };
    let show = |r: &Reg| {
        format!(
            "{}#{}",
            if r.by.is_empty() {
                "<no registering call>".to_string()
            } else {
                naming(&r.by)
            },
            r.func
        )
    };
    let entries = t
        .entries
        .iter()
        .map(|r| (r.name.clone(), show(r)))
        .collect();
    let mut calls: Vec<String> = t
        .calls
        .iter()
        .map(|r| format!("{} -> {}", r.name, show(r)))
        .collect();
    calls.sort();
    (entries, calls)
}

/// The values a module's committed `links` name (`<module>#<export>`), as the harness compares them.
fn expects(dir: &Path, links: &BTreeMap<String, String>) -> Vec<Expect> {
    links
        .iter()
        .map(|(n, v)| {
            let (m, f) = v.split_once('#').unwrap_or((v.as_str(), ""));
            (n.clone(), dir.join(m), f.to_string())
        })
        .collect()
}

/// Load each of `mods` of the copy at `dir` alone, each in its own process; `section`: the committed list whose
/// `links` give each module's expected values (none: no value is expected).
fn load_copy(
    dir: &Path,
    link_table: &str,
    mods: &[String],
    section: Option<&Section>,
) -> Vec<(String, LoadRun)> {
    let table = (link_table != "-").then(|| dir.join(link_table));
    par_map(mods, |m| {
        let exp = section
            .and_then(|s| s.modules.get(m))
            .map(|(_, l)| expects(dir, l))
            .unwrap_or_default();
        (
            m.clone(),
            load_run(&dir.join(m), dir, table.as_deref(), &exp),
        )
    })
}

/// Every registered value (table entry and `__crmLink` call) whose by-reference comparison with its expected
/// export did not hold.
fn identity_red(t: &Option<Table>) -> Vec<String> {
    let Some(t) = t else { return Vec::new() };
    let mut out = Vec::new();
    for (what, regs) in [
        ("link table entry", &t.entries),
        ("registration call", &t.calls),
    ] {
        for r in regs.iter() {
            if r.same != "same" {
                out.push(format!(
                    "{what} `{}` holds `{}`, not its expected export by reference ({})",
                    r.name,
                    r.func,
                    if r.same.is_empty() {
                        "no comparison reported"
                    } else {
                        &r.same
                    }
                ));
            }
        }
    }
    out
}

/// Every reason the copy at `dir` (modules `mods`, each loaded alone) is RED against `section`; empty = GREEN.
fn judge_copy(label: &str, dir: &Path, mods: &[String], section: &Section) -> Vec<String> {
    let got = load_copy(dir, &section.link_table, mods, Some(section));
    judge_loaded(label, dir, mods, section, &got, true)
}

/// `whole`: `mods` is the copy's whole module set (compared with the listed set); else a subset loaded alone.
fn judge_loaded(
    label: &str,
    dir: &Path,
    mods: &[String],
    section: &Section,
    got: &[(String, LoadRun)],
    whole: bool,
) -> Vec<String> {
    let mut red = Vec::new();
    let listed: BTreeSet<&String> = section.modules.keys().collect();
    let present: BTreeSet<&String> = mods.iter().collect();
    for m in present.difference(&listed) {
        red.push(format!("{label}: {m}: a module not on the committed list"));
    }
    if whole {
        for m in listed.difference(&present) {
            red.push(format!("{label}: {m}: a listed module the copy lacks"));
        }
    }
    let roots = &section.external_roots;
    let naming = |u: &str| {
        url_to_path(u)
            .and_then(|p| name_in_copy(dir, roots, &p))
            .unwrap_or_else(|| u.to_string())
    };
    let mut imports: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for (m, run) in got {
        let rep = match &run.report {
            Ok(r) => r,
            Err(e) => {
                red.push(format!(
                    "{label}: {m}: {e}; exit {:?}; stderr: {}",
                    run.status,
                    tail(&run.stderr)
                ));
                continue;
            }
        };
        if run.status != Some(0) || rep.exit_code != Some(0) {
            red.push(format!(
                "{label}: {m}: does not load alone: exit {:?} (reported {:?})",
                run.status, rep.exit_code
            ));
        }
        // a runtime module writes nothing at load: any stderr byte is RED, whatever else the run did
        if !run.stderr.is_empty() {
            red.push(format!(
                "{label}: {m}: writes to stderr at load: {:?}",
                tail(&run.stderr)
            ));
        }
        for e in &rep.errors {
            red.push(format!(
                "{label}: {m}: does not load alone{}: {} ({}{}): {}",
                if e.message.contains("crm-unlinked") {
                    " (crm-unlinked)"
                } else {
                    ""
                },
                e.ty,
                e.origin,
                if e.entered {
                    ", after the module was entered"
                } else {
                    ""
                },
                e.message
            ));
        }
        if let Some((_, links)) = section.modules.get(m) {
            let (entries, calls) = observed_links(&rep.table, &naming);
            if &entries != links {
                red.push(format!(
                    "{label}: {m}: link table {entries:?} after loading it alone, the list says {links:?}"
                ));
            }
            let want: Vec<String> = links.iter().map(|(k, v)| format!("{k} -> {v}")).collect();
            if calls != want {
                red.push(format!(
                    "{label}: {m}: registration calls {calls:?}, the list says {want:?}"
                ));
            }
            for r in identity_red(&rep.table) {
                red.push(format!("{label}: {m}: {r}"));
            }
        }
        for e in &rep.edges {
            let prel = e
                .parent
                .as_deref()
                .and_then(url_to_path)
                .and_then(|p| rel(dir, &p));
            if let Some(err) = &e.error {
                // a failed resolution or load, wherever it happened (a load failure has no parent)
                let at = prel.clone().unwrap_or_else(|| m.clone());
                red.push(format!("{label}: {at}: `{}` failed: {err}", e.specifier));
            }
            let Some(prel) = prel else {
                continue; // the entry's own resolution, or a module outside the copy (judged in its own copy)
            };
            imports
                .entry(prel.clone())
                .or_default()
                .insert(e.specifier.clone());
            if e.error.is_some() {
                continue;
            }
            let url = e.url.as_deref().unwrap_or("");
            if url.starts_with("node:") {
                continue;
            }
            let inside = url_to_path(url).is_some_and(|p| name_in_copy(dir, roots, &p).is_some());
            if !inside {
                red.push(format!(
                    "{label}: {prel}: `{}` resolves outside the copy: {url}",
                    e.specifier
                ));
            }
        }
    }
    for (m, (want, _)) in &section.modules {
        if !present.contains(m) {
            continue;
        }
        let seen = imports.get(m).cloned().unwrap_or_default();
        for sp in seen.difference(want) {
            red.push(format!(
                "{label}: {m}: imports `{sp}`, which is not on its committed list"
            ));
        }
        for sp in want.difference(&seen) {
            red.push(format!(
                "{label}: {m}: lists `{sp}`, which no load requested"
            ));
        }
    }
    for m in imports.keys() {
        if !listed.contains(m) && !present.contains(m) {
            red.push(format!(
                "{label}: {m}: a module of the copy loaded that is not on the list"
            ));
        }
    }
    red.sort();
    red.dedup();
    red
}

fn tail(s: &str) -> String {
    let t: Vec<&str> = s.lines().rev().take(3).collect();
    t.into_iter().rev().collect::<Vec<_>>().join(" | ")
}

/// A fresh copy of the package the binary embeds, as `pyths run` writes it: (temp dir, package root).
fn materialized() -> (tempfile::TempDir, PathBuf) {
    let d = tempfile::tempdir().unwrap();
    pyths_runtime::materialize_runtime_package(d.path()).unwrap();
    let root = d.path().join("node_modules/pyths-runtime");
    (d, root)
}

/// A copy of `src` (a directory, without `node_modules`) at a new temp dir: (temp dir, copy root).
fn copy_tree(src: &Path) -> (tempfile::TempDir, PathBuf) {
    copy_tree_at(src, "pyths-runtime")
}

/// A copy of the pip payload where setuptools finds it, `<temp>/pythscribe/_runtime/pyths-runtime`.
fn pip_copy_tree() -> (tempfile::TempDir, PathBuf) {
    copy_tree_at(&pip_copy(), "pythscribe/_runtime/pyths-runtime")
}

/// `copy_tree`, the copy at `<temp>/<at>`.
fn copy_tree_at(src: &Path, at: &str) -> (tempfile::TempDir, PathBuf) {
    fn cp(a: &Path, b: &Path) {
        std::fs::create_dir_all(b).unwrap();
        for e in std::fs::read_dir(a).unwrap().flatten() {
            let p = e.path();
            if p.is_dir() {
                if e.file_name() != "node_modules" {
                    cp(&p, &b.join(e.file_name()));
                }
            } else {
                std::fs::copy(&p, b.join(e.file_name())).unwrap();
            }
        }
    }
    let d = tempfile::tempdir().unwrap();
    let root = d.path().join(at);
    cp(src, &root);
    (d, root)
}

fn pip_copy() -> PathBuf {
    repo().join("pythscribe/_runtime/pyths-runtime")
}

fn npm_copy() -> PathBuf {
    repo().join("runtime")
}

/// The modules of a shipped file list, or the reasons the list itself is RED (an unknown file kind).
fn shipped_modules(label: &str, files: &[String]) -> (Vec<String>, Vec<String>) {
    let mods = files.iter().filter(|f| is_module(f)).cloned().collect();
    let red = unknown_kinds(files)
        .into_iter()
        .map(|f| format!("{label}: {f}: a shipped file of no known kind (not a module, map, README, LICENSE or package.json)"))
        .collect();
    (mods, red)
}

/// Every runtime copy the build produces or ships: (label, dir, modules, section name, RED from its file list).
/// (label, dir, modules, section name, RED from the copy's shipped file list)
type CopyRow = (String, PathBuf, Vec<String>, String, Vec<String>);

/// The three package copies (npm, materialized, pip), each with the module set ITS shipped file list names.
fn package_copies(npm_dir: &Path, embedded: &Path, pip_dir: &Path) -> Vec<CopyRow> {
    let mut out = Vec::new();
    let npm = "npm package runtime/ (package.json `files`)".to_string();
    let (m, red) = match npm_files(npm_dir) {
        Ok(f) => shipped_modules(&npm, &f),
        Err(e) => (Vec::new(), vec![format!("{npm}: {e}")]),
    };
    out.push((npm, npm_dir.to_path_buf(), m, "package".to_string(), red));
    let mat = "the package `pyths run` materializes (the embedded file table)".to_string();
    let (m, red) = shipped_modules(&mat, &embedded_files());
    out.push((mat, embedded.to_path_buf(), m, "package".to_string(), red));
    let pip = "pip payload pythscribe/_runtime/pyths-runtime (pyproject package-data)".to_string();
    let (m, red) = shipped_modules(&pip, &pip_files(pip_dir));
    out.push((pip, pip_dir.to_path_buf(), m, "package".to_string(), red));
    out
}

fn runtime_copies(embedded: &Path) -> Vec<CopyRow> {
    let r = repo();
    let mut out = package_copies(&npm_copy(), embedded, &pip_copy());
    let shims = r.join("crates/pyths_runtime/js");
    out.push((
        "re-export shims crates/pyths_runtime/js".to_string(),
        shims.clone(),
        shim_modules(&shims),
        "shims".to_string(),
        Vec::new(),
    ));
    let mut bundles = Vec::new();
    for top in ["examples", "demos"] {
        find_bundles(&r.join(top), &mut bundles);
    }
    bundles.sort();
    for b in bundles {
        let name = format!(
            "bundle {}",
            b.strip_prefix(&r)
                .unwrap()
                .to_string_lossy()
                .replace('\\', "/")
        );
        let (m, red) = shipped_modules(&name, &all_files(&b));
        out.push((name.clone(), b, m, name, red));
    }
    out
}

fn find_bundles(d: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = std::fs::read_dir(d) else { return };
    for e in rd.flatten() {
        let p = e.path();
        if !p.is_dir() || e.file_name() == "node_modules" {
            continue;
        }
        if e.file_name() == "pyths-runtime"
            && p.parent()
                .and_then(|q| q.parent())
                .and_then(|q| q.file_name())
                == Some(std::ffi::OsStr::new("__pythscribe__"))
        {
            out.push(p);
        } else {
            find_bundles(&p, out);
        }
    }
}

/// GREEN: every module of every runtime copy loads alone, with exactly its listed import edges and links.
#[test]
fn every_runtime_copy_loads_each_module_alone_against_the_committed_list() {
    let (_keep, embedded) = materialized();
    let copies = runtime_copies(&embedded);
    let secs = sections();
    assert!(
        copies.len() >= 5,
        "{} copies found: the gate is vacuous",
        copies.len()
    );
    let mut total = 0;
    let mut red = Vec::new();
    for (label, dir, mods, sec, list_red) in &copies {
        red.extend(list_red.iter().cloned());
        assert!(!mods.is_empty(), "{label}: no module found");
        let Some(section) = secs.get(sec) else {
            red.push(format!("{label}: no section `{sec}` in the committed list"));
            continue;
        };
        total += mods.len();
        red.extend(judge_copy(label, dir, mods, section));
    }
    // the committed `package` links: exactly one per routine the compiler can link, each by its own module
    if let Some(pkg) = secs.get("package") {
        let linking: BTreeMap<&String, &BTreeMap<String, String>> = pkg
            .modules
            .iter()
            .filter(|(_, (_, l))| !l.is_empty())
            .map(|(m, (_, l))| (m, l))
            .collect();
        let want: BTreeMap<String, BTreeMap<String, String>> = routines()
            .into_iter()
            .map(|f| {
                let m = format!("src/crm/{f}.js");
                (
                    m.clone(),
                    BTreeMap::from([(f.clone(), format!("{m}#crm_{f}"))]),
                )
            })
            .collect();
        let got: BTreeMap<String, BTreeMap<String, String>> = linking
            .into_iter()
            .map(|(m, l)| (m.clone(), l.clone()))
            .collect();
        if got != want {
            red.push(format!(
                "the committed `package` links {got:?} are not one per RUNTIME_PACKAGE_SPECIFIERS routine {want:?}"
            ));
        }
    }
    let used: BTreeSet<&String> = copies.iter().map(|c| &c.3).collect();
    for s in secs.keys() {
        if !used.contains(s) {
            red.push(format!("section `{s}` judges no copy (stale)"));
        }
    }
    assert!(total >= 100, "{total} modules loaded: the gate is vacuous");
    assert!(red.is_empty(), "RED: {red:#?}");
    eprintln!(
        "[crm-load] {} runtime copies, {total} modules, each loads alone with exactly its listed edges and link table",
        copies.len()
    );
}

/// The npm module set is what npm itself packs: the `files` selection above equals `npm pack --dry-run --json`'s
/// file list for `runtime/` (scripts off: nothing runs, nothing is written).
#[test]
fn the_npm_file_list_is_what_npm_packs() {
    let mut cmd = if cfg!(windows) {
        let mut c = Command::new("cmd");
        c.args(["/C", "npm"]);
        c
    } else {
        Command::new("npm")
    };
    let out = cmd
        .args(["pack", "--dry-run", "--json", "--ignore-scripts"])
        .current_dir(npm_copy())
        .stdin(Stdio::null())
        .output()
        .expect("npm runs (it ships with node; the npm file list is checked against it)");
    assert!(
        out.status.success(),
        "npm pack --dry-run: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let v: Value = serde_json::from_slice(&out.stdout).expect("npm pack --json output");
    let packed: BTreeSet<String> = v[0]["files"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| f["path"].as_str().unwrap().to_string())
        .collect();
    let ours: BTreeSet<String> = npm_files(&npm_copy()).unwrap().into_iter().collect();
    assert!(packed.len() > 100, "{} files packed", packed.len());
    assert_eq!(
        ours, packed,
        "the gate's npm selection differs from npm's own"
    );
}

/// Writes `crm_load/import_lists.json` from what the loads observe (run with `--ignored`); the written list is
/// reviewed like any committed list, and the GREEN test above then holds every copy to it.
#[test]
#[ignore]
fn write_import_lists() {
    let (_keep, embedded) = materialized();
    let mut sections = serde_json::Map::new();
    for (label, dir, mods, sec, list_red) in runtime_copies(&embedded) {
        assert!(list_red.is_empty(), "{list_red:?}");
        if sections.contains_key(&sec) {
            continue; // the first copy of a section (the npm package) writes it
        }
        let (link_table, roots): (String, Vec<String>) = match sec.as_str() {
            "package" => ("src/crm_link.js".into(), vec![]),
            "shims" => (
                "../../../runtime/src/crm_link.js".into(),
                vec!["../../../runtime/src".into()],
            ),
            _ if dir.join("crm_link.js").exists() => ("crm_link.js".into(), vec![]),
            _ => ("-".into(), vec![]),
        };
        let got = load_copy(&dir, &link_table, &mods, None);
        let mut modules = serde_json::Map::new();
        for (m, run) in &got {
            let rep = run
                .report
                .as_ref()
                .unwrap_or_else(|e| panic!("{label}: {m}: {e}"));
            assert!(
                run.status == Some(0) && rep.errors.is_empty(),
                "{label}: {m} does not load alone: {:?} {:?}",
                run.status,
                rep.errors
            );
            let mut imports = BTreeSet::new();
            for e in &rep.edges {
                let Some(p) = e.parent.as_deref().and_then(url_to_path) else {
                    continue;
                };
                if rel(&dir, &p).as_deref() == Some(m.as_str()) {
                    assert!(e.error.is_none(), "{label}: {m}: {e:?}");
                    imports.insert(e.specifier.clone());
                }
            }
            let naming = |u: &str| {
                url_to_path(u)
                    .and_then(|p| name_in_copy(&dir, &roots, &p))
                    .unwrap_or_else(|| u.to_string())
            };
            let (links, _) = observed_links(&rep.table, &naming);
            modules.insert(m.clone(), json!({"imports": imports, "links": links}));
        }
        // a module some other load reached but no load started from is not a module of the copy's list
        sections.insert(
            sec,
            json!({"link_table": link_table, "external_roots": roots, "modules": modules}),
        );
    }
    let v = json!({
        "comment": "Committed by `cargo test --release -p pyths_cli --test crm_load_gate -- --ignored write_import_lists`: per runtime-copy layout, every module's import specifiers and its link table (routine -> registering module#function) when loaded alone. Reviewed like any allow-list; crm_load_gate.rs holds every copy to it.",
        "sections": sections,
    });
    std::fs::write(
        lists_path(),
        serde_json::to_string_pretty(&v).unwrap() + "\n",
    )
    .unwrap();
}

/// Other spellings of the directory `real`: a link at `link` (a junction on Windows, which needs no privilege), and
/// on Windows its 8.3 name, when the volume makes them.
fn aliases(real: &Path, link: &Path) -> Vec<(&'static str, PathBuf)> {
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(real, link).unwrap();
        vec![("symlink", link.to_path_buf())]
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let (real, link) = (node_path(real), link.to_path_buf());
        let cmd = |line: String| {
            let out = Command::new("cmd").raw_arg(line).output().unwrap();
            assert!(out.status.success(), "{out:?}");
            String::from_utf8_lossy(&out.stdout).trim().to_string()
        };
        cmd(format!(
            "/d /c mklink /J \"{}\" \"{}\"",
            link.display(),
            real.display()
        ));
        let mut v = vec![("junction", link)];
        let short = PathBuf::from(cmd(format!(
            "/d /c for %I in (\"{}\") do @echo %~sI",
            real.display()
        )));
        if short.file_name() == real.file_name() {
            eprintln!("NOT RUN: the 8.3 row, this volume makes no 8.3 names ({short:?})");
        } else {
            v.push(("8.3 name", short));
        }
        v
    }
}

/// #858 (the public Windows runner, `TMP=C:\Users\RUNNER~1\..`): the harness knows a module by its URL, so a path
/// spelled another way than Node spells it left the link table uninstrumented and the gate read "nothing linked".
/// `load_run` instruments the same modules whatever the spelling of each path it is given; and a module that loads
/// uninstrumented is an error of the harness, never an empty table (the control, below `load_run`'s path rule).
#[test]
fn the_loader_instruments_a_module_whatever_the_spelling_of_its_path() {
    let d = tempfile::tempdir().unwrap();
    let real = d.path().join("a_long_directory_name");
    std::fs::create_dir_all(&real).unwrap();
    std::fs::write(real.join("table.mjs"), "const __crmTable = new Map();\nexport function __crmLink(n, f) { __crmTable.set(n, f); }\n").unwrap();
    std::fs::write(real.join("sin.mjs"), "import { __crmLink } from \"./table.mjs\";\nexport function crm_sin(x) { return x; }\n__crmLink(\"sin\", crm_sin);\n").unwrap();
    std::fs::write(real.join("plain.mjs"), "export const x = 1;\n").unwrap();
    let real = node_path(&real);
    let expect = |dir: &Path| {
        vec![(
            "sin".to_string(),
            dir.join("sin.mjs"),
            "crm_sin".to_string(),
        )]
    };
    let instrumented = |what: &str, r: LoadRun| {
        let rep = r.report.unwrap_or_else(|e| panic!("{what}: {e}"));
        let t = rep
            .table
            .unwrap_or_else(|| panic!("{what}: the table was not instrumented"));
        assert!(
            rep.entered && t.entries.len() == 1 && t.calls.len() == 1,
            "{what}: {t:?}"
        );
        assert!(
            t.entries[0].same == "same" && t.entries[0].by.ends_with("/sin.mjs"),
            "{what}: {t:?}"
        );
    };
    for (kind, alias) in aliases(&real, &d.path().join("link")) {
        for (what, entry, cwd, table, exp) in [
            ("entry", &alias, &real, &real, &real),
            ("cwd", &real, &alias, &real, &real),
            ("table", &real, &real, &alias, &real),
            ("expected module", &real, &real, &real, &alias),
            ("every path", &alias, &alias, &alias, &alias),
        ] {
            let r = load_run(
                &entry.join("sin.mjs"),
                cwd,
                Some(&table.join("table.mjs")),
                &expect(exp),
            );
            instrumented(&format!("{kind}, {what}"), r);
        }
        // the controls: the same paths as spelled, table and expected module in turn
        for (what, table, exp, file) in [
            ("table", &alias, &real, "table.mjs"),
            ("expected module", &real, &alias, "sin.mjs"),
        ] {
            let r = load_run_as_spelled(
                &real.join("sin.mjs"),
                &real,
                Some(&table.join("table.mjs")),
                &expect(exp),
            );
            let e = r
                .report
                .expect_err(&format!("{kind}, {what} as spelled: must be RED"));
            assert!(
                e.contains("never instrumented") && e.contains(file),
                "{kind}, {what} as spelled: {e}"
            );
        }
        // a table that never loads is still reported as such, however it is spelled
        let r = load_run_as_spelled(
            &real.join("plain.mjs"),
            &real,
            Some(&alias.join("table.mjs")),
            &[],
        );
        assert!(r.report.unwrap().table.is_none(), "{kind}");
    }
}

/// The harness itself, on a synthetic copy: each outcome it reports (a module that loads; one that throws
/// `crm-unlinked`, another error, a bare value; a failed import), the edges, the link table and its registration
/// calls, the isolation (a module needing another's link fails alone even after that module loaded), a link table
/// that does not load, and a missing report (a process killed before exit: RED, never a pass).
#[test]
fn the_loader_reports_every_outcome_and_loads_each_module_alone() {
    let d = tempfile::tempdir().unwrap();
    let root = d.path();
    std::fs::create_dir_all(root.join("crm")).unwrap();
    for (name, body) in [
        ("ok.mjs", "export const x = 1;\n"),
        ("unlinked.mjs", "throw new Error(\"crm-unlinked: tan\");\n"),
        ("other.mjs", "throw new TypeError(\"boom\");\n"),
        ("bare.mjs", "throw \"bare value\";\n"),
        ("missing.mjs", "import \"./nothere.mjs\";\n"),
        ("table.mjs", "const __crmTable = new Map();\nexport function __crmLink(n, f) { if (!__crmTable.has(n)) __crmTable.set(n, f); }\nexport function __crmLinked(n) { return __crmTable.get(n); }\nexport function __crmSetDirect(n, f) { __crmTable.set(n, f); }\n"),
        ("direct.mjs", "import { __crmLink, __crmSetDirect } from \"./table.mjs\";\nexport function crm_cos(x) { return x; }\n__crmSetDirect(\"cos\", crm_cos);\n__crmLink(\"five\", 5);\n"),
        ("nulltable.mjs", "let __crmTable = new Map();\nexport function __crmLink(n, f) { __crmTable.set(n, f); }\nsetImmediate(() => { __crmTable = null; });\n"),
        ("hashbang.mjs", "#!/usr/bin/env node\nexport const x = 1;\n"),
        ("throws_null.mjs", "throw null;\n"),
        ("throws_obj.mjs", "throw Object.create(null);\n"),
        ("throws_k.mjs", "class K {}\nthrow new K();\n"),
        ("unprintable.mjs", "throw { get message() { throw 1; } };\n"),
        ("crm/sin.mjs", "import { __crmLink } from \"../table.mjs\";\nexport function crm_sin(x) { return x; }\n__crmLink(\"sin\", crm_sin);\n"),
        ("needs_sin.mjs", "import { __crmLinked } from \"./table.mjs\";\nif (!__crmLinked(\"sin\")) throw new Error(\"crm-unlinked: sin\");\n"),
        ("killed.mjs", "process.kill(process.pid, \"SIGKILL\");\n"),
        ("badtable.mjs", "throw new Error(\"table gone\");\n"),
        ("noshape.mjs", "export function __crmLink() {}\n"),
        ("exitcode.mjs", "process.exitCode = 3;\n"),
        ("badext.mjs", "import \"./data.txt\";\n"),
        ("data.txt", "not a module\n"),
    ] {
        std::fs::write(root.join(name), body).unwrap();
    }
    let mods: Vec<String> = [
        "ok.mjs",
        "unlinked.mjs",
        "other.mjs",
        "bare.mjs",
        "missing.mjs",
        "crm/sin.mjs",
        "needs_sin.mjs",
        "exitcode.mjs",
        "badext.mjs",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    let got = load_copy(root, "table.mjs", &mods, None);
    let row = |m: &str| -> &Report {
        got.iter()
            .find(|(n, _)| n == m)
            .unwrap()
            .1
            .report
            .as_ref()
            .unwrap()
    };
    let st = |m: &str| got.iter().find(|(n, _)| n == m).unwrap().1.status;
    assert!(st("ok.mjs") == Some(0) && row("ok.mjs").errors.is_empty() && row("ok.mjs").entered);
    assert!(
        row("ok.mjs").table.is_none(),
        "ok.mjs never loads the table"
    );
    assert!(
        st("unlinked.mjs") == Some(1)
            && row("unlinked.mjs").errors[0]
                .message
                .contains("crm-unlinked")
    );
    let o = &row("other.mjs").errors[0];
    assert!(
        o.ty == "TypeError" && o.message == "boom" && o.entered,
        "{o:?}"
    );
    assert!(row("bare.mjs").errors[0].message.contains("bare value"));
    let m = row("missing.mjs");
    assert!(
        st("missing.mjs") == Some(1) && !m.entered && !m.errors.is_empty(),
        "{m:?}"
    );
    assert!(
        m.edges
            .iter()
            .any(|e| e.specifier == "./nothere.mjs" && e.error.is_some()),
        "{:?}",
        m.edges
    );
    let t = row("crm/sin.mjs").table.as_ref().expect("the table loaded");
    assert_eq!(t.entries.len(), 1);
    assert!(
        t.entries[0].name == "sin"
            && t.entries[0].func == "crm_sin"
            && t.entries[0].by.ends_with("/crm/sin.mjs"),
        "{t:?}"
    );
    assert_eq!(t.calls.len(), 1);
    assert!(
        row("crm/sin.mjs")
            .edges
            .iter()
            .any(|e| e.specifier == "../table.mjs" && e.url.is_some()),
        "{:?}",
        row("crm/sin.mjs").edges
    );
    // isolation: `crm/sin.mjs` loaded before it (in order) does not link `sin` for it
    assert!(
        row("needs_sin.mjs").errors[0]
            .message
            .contains("crm-unlinked: sin"),
        "{:?}",
        row("needs_sin.mjs")
    );
    // judged: every bad module is RED, `ok.mjs` and `crm/sin.mjs` are not
    let mut sec = Section {
        link_table: "table.mjs".into(),
        external_roots: vec![],
        modules: BTreeMap::new(),
    };
    for m in &mods {
        sec.modules
            .insert(m.clone(), (BTreeSet::new(), BTreeMap::new()));
    }
    sec.modules
        .get_mut("crm/sin.mjs")
        .unwrap()
        .0
        .insert("../table.mjs".into());
    sec.modules
        .get_mut("crm/sin.mjs")
        .unwrap()
        .1
        .insert("sin".into(), "crm/sin.mjs#crm_sin".into());
    sec.modules
        .get_mut("needs_sin.mjs")
        .unwrap()
        .0
        .insert("./table.mjs".into());
    sec.modules
        .get_mut("missing.mjs")
        .unwrap()
        .0
        .insert("./nothere.mjs".into());
    sec.modules
        .get_mut("badext.mjs")
        .unwrap()
        .0
        .insert("./data.txt".into());
    let got = load_copy(root, "table.mjs", &mods, Some(&sec));
    let red = judge_loaded("synthetic", root, &mods, &sec, &got, true);
    // a failed resolution, at its importer; a failed LOAD (no parent: Node's load step), at the module loaded
    assert!(
        red.iter()
            .any(|r| r == "synthetic: missing.mjs: `./nothere.mjs` failed: ERR_MODULE_NOT_FOUND"),
        "{red:#?}"
    );
    assert!(
        red.iter()
            .any(|r| r.starts_with("synthetic: badext.mjs: `file://")
                && r.ends_with("/data.txt` failed: load: ERR_UNKNOWN_FILE_EXTENSION")),
        "{red:#?}"
    );
    for m in [
        "unlinked.mjs",
        "other.mjs",
        "bare.mjs",
        "missing.mjs",
        "needs_sin.mjs",
    ] {
        assert!(
            red.iter()
                .any(|r| r.starts_with(&format!("synthetic: {m}: does not load alone"))),
            "{m}: {red:#?}"
        );
    }
    // an exit status set without any error (`process.exitCode = 3`) is RED by the status alone
    assert!(
        red.iter()
            .any(|r| r.starts_with("synthetic: exitcode.mjs: does not load alone: exit Some(3)")),
        "{red:#?}"
    );
    assert!(
        !red.iter()
            .any(|r| r.contains("ok.mjs") || r.contains(": crm/sin.mjs:")),
        "{red:#?}"
    );
    // a module the committed list names but the copy lacks is RED
    let mut gsec = sec.clone();
    gsec.modules
        .insert("gone.mjs".into(), (BTreeSet::new(), BTreeMap::new()));
    let red = judge_loaded("synthetic", root, &mods, &gsec, &got, true);
    assert!(
        red.iter()
            .any(|r| r == "synthetic: gone.mjs: a listed module the copy lacks"),
        "{red:#?}"
    );
    // a killed process writes no report: RED
    let k = load_run(&root.join("killed.mjs"), root, None, &[]);
    assert!(k.report.is_err(), "{k:?}");
    let mut ksec = sec.clone();
    ksec.modules
        .insert("killed.mjs".into(), (BTreeSet::new(), BTreeMap::new()));
    let red = judge_loaded(
        "synthetic",
        root,
        &["killed.mjs".into()],
        &ksec,
        &[("killed.mjs".into(), k)],
        false,
    );
    assert!(
        red.iter().any(|r| r.contains("killed.mjs: no load report")),
        "{red:#?}"
    );
    // a link table that does not load is an error of the module that imports it
    std::fs::write(root.join("uses_bad.mjs"), "import \"./badtable.mjs\";\n").unwrap();
    let r = load_run(
        &root.join("uses_bad.mjs"),
        root,
        Some(&root.join("badtable.mjs")),
        &[],
    );
    let rep = r.report.unwrap();
    assert!(
        rep.errors.iter().any(|e| e.message.contains("table gone")) && rep.table.is_none(),
        "{rep:?}"
    );
    // a link table without the instrumented shape (no `__crmTable`) fails loudly, never reads as "nothing linked"
    std::fs::write(root.join("uses_noshape.mjs"), "import \"./noshape.mjs\";\n").unwrap();
    let r = load_run(
        &root.join("uses_noshape.mjs"),
        root,
        Some(&root.join("noshape.mjs")),
        &[],
    );
    let rep = r.report.unwrap();
    assert!(r.status == Some(1) && !rep.errors.is_empty(), "{rep:?}");
    // the harness's own edge cases, each read from the report
    let one = |m: &str, table: Option<&str>| -> (Option<i32>, Report) {
        let r = load_run(
            &root.join(m),
            root,
            table.map(|t| root.join(t)).as_deref(),
            &[],
        );
        (r.status, r.report.unwrap())
    };
    let (st, h) = one("hashbang.mjs", None);
    assert!(
        st == Some(0) && h.entered && h.errors.is_empty(),
        "a hashbang entry is entered: {h:?}"
    );
    for (m, ty, msg) in [
        ("throws_null.mjs", "null", "null"),
        ("throws_obj.mjs", "<object>", "<unprintable>"),
        ("throws_k.mjs", "K", "[object Object]"),
        ("unprintable.mjs", "Object", "<unprintable>"),
    ] {
        let (st, rep) = one(m, None);
        assert!(
            st == Some(1)
                && rep.errors.len() == 1
                && rep.errors[0].ty == ty
                && rep.errors[0].message == msg,
            "{m}: {rep:?}"
        );
    }
    // a value set without `__crmLink` has no registering module; a non-function registration is named by its type
    let (_, rep) = one("direct.mjs", Some("table.mjs"));
    let (entries, calls) = observed_links(&rep.table, &|u: &str| {
        u.rsplit('/').next().unwrap().to_string()
    });
    assert_eq!(
        entries,
        BTreeMap::from([
            (
                "cos".to_string(),
                "<no registering call>#crm_cos".to_string()
            ),
            ("five".to_string(), "direct.mjs#<number>".to_string()),
        ])
    );
    assert_eq!(calls, vec!["five -> direct.mjs#<number>".to_string()]);
    // a table that cannot be read at exit is reported as such, never as an empty table
    std::fs::write(root.join("uses_null.mjs"), "import \"./nulltable.mjs\";\n").unwrap();
    let (_, rep) = one("uses_null.mjs", Some("nulltable.mjs"));
    let t = rep.table.expect("the table loaded");
    assert!(
        t.entries.len() == 1 && t.entries[0].name == "<the link table could not be read>",
        "{t:?}"
    );
    // no report path (no `?cfg=` at all, or one without `out`): the harness refuses to run
    let out = Command::new("node")
        .arg("--import")
        .arg(file_url(&gate_dir().join("load_report.mjs")))
        .arg(root.join("ok.mjs"))
        .output()
        .unwrap();
    assert!(
        !out.status.success()
            && String::from_utf8_lossy(&out.stderr).contains("no report path in ?cfg="),
        "{out:?}"
    );
    let out = Command::new("node")
        .arg("--import")
        .arg(format!(
            "{}?cfg={}",
            file_url(&gate_dir().join("load_report.mjs")),
            pct("{}", b"")
        ))
        .arg(root.join("ok.mjs"))
        .output()
        .unwrap();
    assert!(
        !out.status.success()
            && String::from_utf8_lossy(&out.stderr).contains("no report path in ?cfg="),
        "{out:?}"
    );
}

fn package_section() -> Section {
    sections().remove("package").expect("a `package` section")
}

fn embedded_modules() -> Vec<String> {
    embedded_files()
        .into_iter()
        .filter(|f| is_module(f))
        .collect()
}

/// RED controls: each planted load-time routine call in `operators.js` makes the materialized copy RED (its
/// module and every importer fail alone with `crm-unlinked`); the same copy unplanted is GREEN.
#[test]
fn a_load_time_routine_call_planted_in_a_runtime_copy_is_red() {
    let mods = embedded_modules();
    let sec = package_section();
    let (_keep, root) = materialized();
    let base = judge_copy("materialized", &root, &mods, &sec);
    assert!(base.is_empty(), "the unplanted copy is GREEN: {base:#?}");
    let ops = root.join("src/operators.js");
    let text = std::fs::read_to_string(&ops).unwrap();
    for (what, plant) in PLANTS {
        std::fs::write(&ops, format!("{text}\n{plant}")).unwrap();
        let red = judge_copy("materialized", &root, &mods, &sec);
        let crm: Vec<&String> = red
            .iter()
            .filter(|r| r.contains("does not load alone (crm-unlinked)"))
            .collect();
        assert!(
            crm.iter()
                .any(|r| r.starts_with("materialized: src/operators.js: ")),
            "{what}: planted `{plant}` did not turn src/operators.js RED: {red:#?}"
        );
        assert!(
            crm.len() > 1,
            "{what}: every importer of operators.js fails alone too"
        );
    }
    std::fs::write(&ops, &text).unwrap();
    assert!(
        judge_copy("materialized", &root, &mods, &sec).is_empty(),
        "restored: GREEN"
    );
}

/// RED control (Codex r5 F1): the `sin.js` plant in a copy of the pip payload is RED for two independent reasons:
/// `src/crm/sin.js` does not load alone (`crm-unlinked: pow`), and its new edge `../operators.js` is off its list.
/// With that edge ADDED to the list it is still RED: the isolation alone catches it. The unplanted copy is GREEN.
#[test]
fn codex_sin_plant_in_the_pip_copy_is_red_alone_and_through_the_list() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let mods = shipped_modules("pip", &pip_files(&root)).0;
    assert!(
        judge_copy("pip copy", &root, &mods, &sec).is_empty(),
        "the unplanted pip copy is GREEN"
    );
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    std::fs::write(&sin, format!("{text}\n{CODEX_SIN_PLANT}")).unwrap();
    let only_sin = vec!["src/crm/sin.js".to_string()];
    let red = judge_copy("pip copy", &root, &only_sin, &sec);
    assert!(
        red.iter().any(
            |r| r.contains("src/crm/sin.js: does not load alone (crm-unlinked)")
                && r.contains("crm-unlinked: pow")
        ),
        "{red:#?}"
    );
    assert!(
        red.iter().any(|r| r.contains(
            "src/crm/sin.js: imports `../operators.js`, which is not on its committed list"
        )),
        "{red:#?}"
    );
    let mut listed = sec.clone();
    listed
        .modules
        .get_mut("src/crm/sin.js")
        .unwrap()
        .0
        .insert("../operators.js".into());
    let red = judge_copy("pip copy", &root, &only_sin, &listed);
    assert!(
        red.iter()
            .any(|r| r.contains("src/crm/sin.js: does not load alone (crm-unlinked)")),
        "with the edge listed, isolation alone: {red:#?}"
    );
    assert!(
        !red.iter().any(|r| r.contains("not on its committed list")),
        "{red:#?}"
    );
}

/// The RED reasons of judging only `module` of `root` (the rest of the copy is judged by the GREEN test).
fn judge_one(label: &str, root: &Path, module: &str, sec: &Section) -> Vec<String> {
    let got = load_copy(root, &sec.link_table, &[module.to_string()], Some(sec));
    judge_loaded(label, root, &[module.to_string()], sec, &got, false)
}

/// RED controls of the list itself, on the pristine pip copy: a dropped entry (`src/crm/sin.js` without
/// `../crm_link.js`), a stale entry, a dropped module, a wrong `links`; and on a planted copy an off-list import
/// that LOADS (`import "../refused.js";` in `src/crm/sin.js`), an unlisted new module, and a failed import the
/// module swallows (`try { await import("./nothere.js") } catch {}`: it loads, the error edge alone is RED).
#[test]
fn the_committed_list_is_exact_in_both_directions() {
    let sec = package_section();
    let pip = pip_copy();
    let mods = shipped_modules("pip", &pip_files(&pip)).0;
    assert!(judge_copy("pip", &pip, &mods, &sec).is_empty());
    let mut dropped = sec.clone();
    assert!(dropped
        .modules
        .get_mut("src/crm/sin.js")
        .unwrap()
        .0
        .remove("../crm_link.js"));
    assert_eq!(
        judge_one("pip", &pip, "src/crm/sin.js", &dropped),
        vec![
            "pip: src/crm/sin.js: imports `../crm_link.js`, which is not on its committed list"
                .to_string()
        ]
    );
    let mut stale = sec.clone();
    stale
        .modules
        .get_mut("src/core.js")
        .unwrap()
        .0
        .insert("./gone.js".into());
    assert_eq!(
        judge_one("pip", &pip, "src/core.js", &stale),
        vec!["pip: src/core.js: lists `./gone.js`, which no load requested".to_string()]
    );
    let mut nomod = sec.clone();
    nomod.modules.remove("src/refused.js");
    let red = judge_copy("pip", &pip, &mods, &nomod);
    assert!(
        red.iter()
            .any(|r| r.contains("src/refused.js: a module not on the committed list")),
        "{red:#?}"
    );
    let mut links = sec.clone();
    links.modules.get_mut("src/crm/tan.js").unwrap().1.clear();
    let red = judge_one("pip", &pip, "src/crm/tan.js", &links);
    assert!(
        red.iter()
            .any(|r| r.contains("src/crm/tan.js: link table {\"tan\": \"src/crm/tan.js#crm_tan\"}")),
        "{red:#?}"
    );

    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    std::fs::write(&sin, format!("{text}\nimport \"../refused.js\";\n")).unwrap();
    assert_eq!(
        judge_one("pip copy", &root, "src/crm/sin.js", &sec),
        vec![
            "pip copy: src/crm/sin.js: imports `../refused.js`, which is not on its committed list"
                .to_string()
        ],
        "an off-list import that loads is RED by the list alone"
    );
    std::fs::write(&sin, &text).unwrap();
    std::fs::write(root.join("src/extra.js"), "export const e = 1;\n").unwrap();
    let files = pip_files(&root);
    assert!(
        files.contains(&"src/extra.js".to_string()),
        "the wheel's globs ship it"
    );
    let red = judge_copy("pip copy", &root, &shipped_modules("pip", &files).0, &sec);
    assert!(
        red.iter()
            .any(|r| r.contains("src/extra.js: a module not on the committed list")),
        "{red:#?}"
    );
    std::fs::remove_file(root.join("src/extra.js")).unwrap();
    // a failed import the module itself swallows: the module loads, so only the recorded error edge shows it
    // (its specifier is listed here, so the list does not catch it either)
    std::fs::write(
        &sin,
        format!("{text}\ntry {{ await import(\"./nothere.js\"); }} catch (e) {{}}\n"),
    )
    .unwrap();
    let mut listed = sec.clone();
    listed
        .modules
        .get_mut("src/crm/sin.js")
        .unwrap()
        .0
        .insert("./nothere.js".into());
    let red = judge_one("pip copy", &root, "src/crm/sin.js", &listed);
    assert_eq!(red.len(), 1, "only the error edge: {red:#?}");
    assert!(
        red[0].starts_with("pip copy: src/crm/sin.js: `./nothere.js` failed: ERR_MODULE_NOT_FOUND"),
        "{red:#?}"
    );
}

/// Codex r6 B2: a failure or an import that happens AFTER the module's own evaluation settled is part of its load.
/// In a copy of the pip payload, `src/crm/sin.js` with `setImmediate(() => { throw Error("initialization failed") })`
/// is RED (the deferred error and exit 1); with `setImmediate(() => import("node:fs"))` it is RED (the deferred
/// edge is off its list). The unplanted module is GREEN.
#[test]
fn codex_r6_b2_a_deferred_failure_or_import_in_a_runtime_module_is_red() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    assert!(judge_one("pip copy", &root, "src/crm/sin.js", &sec).is_empty());
    std::fs::write(
        &sin,
        format!("{text}\nsetImmediate(() => {{ throw Error(\"initialization failed\"); }});\n"),
    )
    .unwrap();
    let red = judge_one("pip copy", &root, "src/crm/sin.js", &sec);
    assert!(
        red.iter().any(|r| r.contains("src/crm/sin.js: does not load alone: Error (uncaughtException, after the module was entered): initialization failed")),
        "{red:#?}"
    );
    assert!(
        red.iter()
            .any(|r| r.contains("src/crm/sin.js: does not load alone: exit Some(1)")),
        "{red:#?}"
    );
    std::fs::write(
        &sin,
        format!("{text}\nsetImmediate(() => import(\"node:fs\"));\n"),
    )
    .unwrap();
    assert_eq!(
        judge_one("pip copy", &root, "src/crm/sin.js", &sec),
        vec![
            "pip copy: src/crm/sin.js: imports `node:fs`, which is not on its committed list"
                .to_string()
        ]
    );
}

/// Codex r6 B4: a module the package ships is loaded and judged even when no manifest of ours names it. A copy of
/// the npm package with `src/crm/hypot.js` (its initializer throws): `package.json` `files` selects it, so it is
/// loaded: RED as an unlisted module and as a load failure. The same file in a copy of the pip payload: RED. An
/// `exports` target npm does not pack is RED; a shipped file of an unknown kind is RED.
#[test]
fn codex_r6_b4_every_shipped_module_is_loaded() {
    let sec = package_section();
    let (_keep, root) = copy_tree(&npm_copy());
    let (_keep2, pip) = pip_copy_tree();
    let (_m, mat) = materialized();
    // the module sets are the ones the gate itself derives (package_copies), never a list built here
    let sets = |root: &Path, pip: &Path| -> (Vec<String>, Vec<String>, Vec<String>) {
        let mut c = package_copies(root, &mat, pip);
        let p = c.remove(2);
        let n = c.remove(0);
        let mut red = n.4.clone();
        red.extend(p.4.clone());
        (n.2, p.2, red)
    };
    let (n, p, list_red) = sets(&root, &pip);
    assert!(
        list_red.is_empty() && n == embedded_modules() && p == embedded_modules(),
        "{list_red:?}"
    );
    std::fs::write(
        root.join("src/crm/hypot.js"),
        "throw new Error(\"hypot initializer failed\");\n",
    )
    .unwrap();
    std::fs::write(
        pip.join("src/crm/hypot.js"),
        "throw new Error(\"hypot initializer failed\");\n",
    )
    .unwrap();
    let (mods, pmods, _) = sets(&root, &pip);
    assert!(mods.contains(&"src/crm/hypot.js".to_string()));
    let red = judge_copy("npm copy", &root, &mods, &sec);
    assert!(
        red.iter()
            .any(|r| r == "npm copy: src/crm/hypot.js: a module not on the committed list"),
        "{red:#?}"
    );
    assert!(
        red.iter().any(
            |r| r.starts_with("npm copy: src/crm/hypot.js: does not load alone")
                && r.contains("hypot initializer failed")
        ),
        "{red:#?}"
    );
    assert_eq!(
        red.len(),
        4,
        "the hypot rows only (unlisted, the error, exit 1, Node's report on stderr): {red:#?}"
    );
    assert!(pmods.contains(&"src/crm/hypot.js".to_string()));
    let red = judge_copy("pip copy", &pip, &pmods, &sec);
    assert!(
        red.iter()
            .any(|r| r == "pip copy: src/crm/hypot.js: a module not on the committed list"),
        "{red:#?}"
    );
    // an `exports` target npm does not pack
    let pj = root.join("package.json");
    let text = std::fs::read_to_string(&pj).unwrap();
    std::fs::write(
        &pj,
        text.replace(
            "\"./refused\": \"./src/refused.js\"",
            "\"./refused\": \"./lib/refused.js\"",
        ),
    )
    .unwrap();
    let (_, _, list_red) = sets(&root, &pip);
    assert!(
        list_red.len() == 1 && list_red[0].contains("`./lib/refused.js` is not a file npm packs"),
        "exports target: {list_red:?}"
    );
    std::fs::write(&pj, &text).unwrap();
    // a shipped file of a kind the gate does not know
    std::fs::write(root.join("src/table.wasm"), b"\0asm").unwrap();
    let files: Vec<String> = npm_files(&root).unwrap();
    assert!(
        !files.contains(&"src/table.wasm".to_string()),
        "npm `files` does not ship it"
    );
    std::fs::write(pip.join("src/table.wasm"), b"\0asm").unwrap();
    let (_, _, list_red) = sets(&root, &pip);
    assert_eq!(
        list_red,
        vec!["pip payload pythscribe/_runtime/pyths-runtime (pyproject package-data): src/table.wasm: a shipped file of no known kind (not a module, map, README, LICENSE or package.json)".to_string()]
    );
}

/// Codex r6 B5: the WHOLE link table is judged. In a copy of the pip payload, `__crmLink("sine", crm_sin)` appended
/// to `src/crm/sin.js` is RED (an extra entry and an extra call); `__crmLink("sin", crm_cos)` registered from
/// `src/crm/cos.js` BEFORE its own link is RED (the value is the wrong function, from the wrong module).
#[test]
fn codex_r6_b5_an_extra_registration_is_red() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    std::fs::write(&sin, format!("{text}\n__crmLink(\"sine\", crm_sin);\n")).unwrap();
    let red = judge_one("pip copy", &root, "src/crm/sin.js", &sec);
    assert!(
        red.iter().any(|r| r.contains("src/crm/sin.js: link table {\"sin\": \"src/crm/sin.js#crm_sin\", \"sine\": \"src/crm/sin.js#crm_sin\"}")),
        "{red:#?}"
    );
    assert!(
        red.iter()
            .any(|r| r.contains("registration calls")
                && r.contains("sine -> src/crm/sin.js#crm_sin")),
        "{red:#?}"
    );
    std::fs::write(&sin, &text).unwrap();
    let cos = root.join("src/crm/cos.js");
    let ctext = std::fs::read_to_string(&cos).unwrap();
    let anchor = "__crmLink(\"cos\", crm_cos);";
    assert_eq!(ctext.matches(anchor).count(), 1);
    std::fs::write(
        &cos,
        ctext.replace(anchor, &format!("__crmLink(\"sin\", crm_cos);\n{anchor}")),
    )
    .unwrap();
    let red = judge_one("pip copy", &root, "src/crm/cos.js", &sec);
    assert!(
        red.iter()
            .any(|r| r.contains("\"sin\": \"src/crm/cos.js#crm_cos\"")),
        "{red:#?}"
    );
}

// ---------------------------------------------------------------------------------------------------------------
// Emitted modules

/// How a non-zero exit is judged.
#[derive(Clone, Copy, PartialEq, Debug)]
enum Exit<'a> {
    /// exit 0 and no error only
    Strict,
    /// a run whose one error is a Python exception the program raised after its module was entered is its own
    /// outcome when CPython raises the same type with the same exit status for the same source; any other non-zero
    /// outcome only when it equals, field for field, the program's entry in the committed
    /// `crm_load/expected_outcomes.json` (a documented divergence: an `_xfail` row or a run.mjs failing row), and
    /// never when an error is `crm-unlinked`
    Oracle(Option<&'a Value>),
}

/// The table entries no run supports: a program judged here (`here`: id -> its outcome is still one CPython does not
/// confirm) that now ends cleanly, ends as CPython does, or does not compile, or an id that names no program of the
/// corpus (`all_ids`).
fn stale_entries(
    table: &BTreeMap<String, Value>,
    here: &BTreeMap<String, bool>,
    all_ids: &BTreeSet<String>,
) -> Vec<String> {
    let mut out = Vec::new();
    for id in table.keys() {
        match here.get(id) {
            Some(true) => {}
            Some(false) => out.push(format!("expected_outcomes.json: {id}: documented, but the program now ends cleanly or as CPython does (or does not compile)")),
            None if !all_ids.contains(id) => out.push(format!("expected_outcomes.json: {id}: no such run.mjs program")),
            None => {} // another shard's program
        }
    }
    out
}

fn outcomes_path() -> PathBuf {
    gate_dir().join("expected_outcomes.json")
}

/// The two kinds of committed outcome: a documented LOUD refusal (`PythscribeRefused`, a value-domain contract), and
/// a KNOWN FAILURE (every other outcome CPython does not have: a module that does not load, a Python outcome CPython
/// does not produce; a product defect, reported as such, never as a pass).
const OUTCOME_KINDS: [&str; 2] = ["refusals", "known_failures"];

/// The kind a non-zero outcome is documented under.
fn outcome_kind(rep: &Report) -> &'static str {
    if rep.errors.iter().any(|e| e.ty == "PythscribeRefused") {
        "refusals"
    } else {
        "known_failures"
    }
}

/// The committed outcome table: kind -> program id -> outcome (see `outcome_json`) plus `why`. An id is under one
/// kind only.
fn expected_outcome_kinds() -> BTreeMap<&'static str, BTreeMap<String, Value>> {
    let v: Value =
        serde_json::from_str(&std::fs::read_to_string(outcomes_path()).unwrap()).unwrap();
    let mut seen = BTreeSet::new();
    OUTCOME_KINDS
        .iter()
        .map(|kind| {
            let m: BTreeMap<String, Value> = v[*kind]
                .as_object()
                .unwrap_or_else(|| panic!("expected_outcomes.json has no `{kind}` map"))
                .iter()
                .map(|(k, x)| {
                    let why = x["why"].as_str().unwrap_or("");
                    assert!(!why.is_empty(), "expected_outcomes.json: {k}: no `why`");
                    assert!(
                        seen.insert(k.clone()),
                        "expected_outcomes.json: {k} is under two kinds"
                    );
                    (k.clone(), x.clone())
                })
                .collect();
            (*kind, m)
        })
        .collect()
}

/// Every committed outcome, of either kind: program id -> outcome.
fn expected_outcomes() -> BTreeMap<String, Value> {
    expected_outcome_kinds().into_values().flatten().collect()
}

/// A run's whole outcome, as the table records it (every field compared; `why` is not part of it): the status,
/// the reported exit code, whether the module was entered, every error, the stdout, and the stderr the program
/// wrote before its first error (what follows is Node's report of that error, which names temporary paths).
fn outcome_json(run: &LoadRun, rep: &Report) -> Value {
    json!({
        "status": run.status,
        "exit_code": rep.exit_code,
        "entered": rep.entered,
        "errors": rep.errors.iter().map(|e| json!({
            "type": e.ty, "origin": e.origin, "entered": e.entered, "message": e.message,
        })).collect::<Vec<_>>(),
        "stdout": run.stdout,
        "stderr_before_error": upto(&run.stderr, rep.errors.first().map(|e| e.stderr_at.unwrap_or(u64::MAX))),
    })
}

fn documented(entry: &Value, run: &LoadRun, rep: &Report) -> bool {
    let mut e = entry.clone();
    e.as_object_mut().map(|o| o.remove("why"));
    e == outcome_json(run, rep)
        && !rep
            .errors
            .iter()
            .any(|x| x.message.contains("crm-unlinked"))
}

/// CPython 3.14.7 (PYTHS_ORACLE_PYTHON, else `py -3.14` / `python3.14` / `python3`): a missing oracle FAILS.
fn oracle() -> (String, Vec<String>) {
    let runs = |bin: &str, args: &[String]| {
        Command::new(bin)
            .args(args)
            .arg("-c")
            .arg("import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 14) else 1)")
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false)
    };
    if let Ok(spec) = std::env::var("PYTHS_ORACLE_PYTHON") {
        let mut parts = spec.split_whitespace().map(String::from);
        let bin = parts.next().expect("PYTHS_ORACLE_PYTHON set but empty");
        let args: Vec<String> = parts.collect();
        assert!(
            runs(&bin, &args),
            "PYTHS_ORACLE_PYTHON={spec:?} does not run"
        );
        return (bin, args);
    }
    let candidates: [(&str, &[&str]); 3] =
        [("py", &["-3.14"]), ("python3.14", &[]), ("python3", &[])];
    for (bin, pre) in candidates {
        let args: Vec<String> = pre.iter().map(|s| s.to_string()).collect();
        if runs(bin, &args) {
            return (bin.to_string(), args);
        }
    }
    panic!("no CPython oracle (PYTHS_ORACLE_PYTHON / py -3.14 / python3.14 / python3): the own-outcome rule needs it");
}

/// CPython's whole outcome for one program: what the gate compares a run with, field for field.
#[derive(Debug, Clone, PartialEq)]
struct PyOutcome {
    status: Option<i32>,
    /// the uncaught exception's `type(e).__name__` and `str(e)`, None when the program raised nothing
    ty: Option<String>,
    message: Option<String>,
    stdout: String,
    stderr: String,
    /// the byte length of stderr when the exception left the program (before CPython's traceback)
    stderr_at: Option<u64>,
}

/// `s` up to byte `at` (all of it when `at` is None or past the end), lossily.
fn upto(s: &str, at: Option<u64>) -> String {
    let b = s.as_bytes();
    let n = at.map_or(b.len(), |a| (a as usize).min(b.len()));
    String::from_utf8_lossy(&b[..n]).to_string()
}

/// How the oracle's text streams translate `"\n"` (Codex r8 B1). CPython's `create_stdio`
/// (`Python/pylifecycle.c`) opens `sys.stdout` / `sys.stderr` with `newline="\n"` on POSIX and `newline=NULL` on
/// Windows, where a written `"\n"` becomes `os.linesep` (`"\r\n"`, `Modules/_io/textio.c:_io_TextIOWrapper_write_impl`
/// with `writetranslate` and `writenl`). Node writes the bytes it is given on both. The gate reconfigures both
/// streams to `newline="\n"` (`_io_TextIOWrapper_reconfigure_impl`) before the program runs, so the program's output
/// is compared byte for byte on every platform and no byte is folded at the comparison.
#[derive(Clone, Copy, PartialEq, Debug)]
enum OracleStreams {
    /// the gate: LF text streams on every platform
    Lf,
    /// test only: Windows' default translation emulated on this host (`newline="\r\n"`), then the gate's LF
    /// reconfiguration, so the Windows path is exercised on Linux
    EmulatedWindowsThenLf,
    /// test only, the paired mutant: Windows' default translation and NO LF reconfiguration (round 8's oracle on a
    /// Windows host)
    EmulatedWindowsNoLf,
}

thread_local! {
    /// The oracle stream mode of this thread's runs (each libtest test runs on its own thread); `Lf` unless a
    /// control sets it.
    static ORACLE_STREAMS: std::cell::Cell<OracleStreams> = const { std::cell::Cell::new(OracleStreams::Lf) };
}

/// CPython's outcome for the program at `ps` (stdout and stderr captured to files, `PYTHONIOENCODING=utf-8`, both
/// text streams writing LF: `OracleStreams`).
/// The driver records the exception's type name and `str()` and the stderr length at the raise, then re-raises, so
/// CPython's own top level (`PyErr_Print`, `_Py_HandleSystemExit`) decides the status and the traceback.
fn cpython_outcome(ps: &Path) -> PyOutcome {
    const DRIVER: &str = "import json, os, runpy, sys\nout, path, streams = sys.argv[1], sys.argv[2], sys.argv[3]\nif streams.startswith('win'):\n    for s in (sys.stdout, sys.stderr):\n        s.reconfigure(newline='\\r\\n')\nif streams.endswith('lf'):\n    for s in (sys.stdout, sys.stderr):\n        s.reconfigure(newline='\\n')\nsys.argv = [path]\ndef rec(d):\n    with open(out, 'w', encoding='utf-8') as f:\n        f.write(json.dumps(d))\ntry:\n    runpy.run_path(path, run_name='__main__')\nexcept BaseException as e:\n    for s in (sys.stdout, sys.stderr):\n        try:\n            s.flush()\n        except BaseException:\n            pass\n    try:\n        msg = str(e)\n    except BaseException:\n        msg = '<unprintable>'\n    try:\n        at = os.fstat(2).st_size\n    except OSError:\n        at = None\n    rec({'type': type(e).__name__, 'message': msg, 'stderr_at': at})\n    raise\nelse:\n    rec(None)\n";
    let streams = match ORACLE_STREAMS.with(|m| m.get()) {
        OracleStreams::Lf => "lf",
        OracleStreams::EmulatedWindowsThenLf => "win-lf",
        OracleStreams::EmulatedWindowsNoLf => "win",
    };
    let (bin, args) = oracle();
    let d = tempfile::tempdir().unwrap();
    let out = d.path().join("outcome.json");
    let so = d.path().join("stdout");
    let se = d.path().join("stderr");
    let mut child = Command::new(bin)
        .args(args)
        .arg("-I")
        .arg("-c")
        .arg(DRIVER)
        .arg(&out)
        .arg(ps)
        .arg(streams)
        .current_dir(ps.parent().unwrap())
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(std::fs::File::create(&so).unwrap())
        .stderr(std::fs::File::create(&se).unwrap())
        .spawn()
        .unwrap();
    let start = Instant::now();
    let status = loop {
        if let Some(st) = child.try_wait().unwrap() {
            break st.code();
        }
        if start.elapsed() > LOAD_TIMEOUT {
            let _ = child.kill();
            let _ = child.wait();
            break None;
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    let rec: Value = std::fs::read_to_string(&out)
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or(Value::Null);
    let read =
        |p: &Path| String::from_utf8_lossy(&std::fs::read(p).unwrap_or_default()).to_string();
    PyOutcome {
        status,
        ty: rec["type"].as_str().map(str::to_string),
        message: rec["message"].as_str().map(str::to_string),
        stdout: read(&so),
        stderr: read(&se),
        stderr_at: rec["stderr_at"].as_u64(),
    }
}

/// Every field in which the run differs from CPython's outcome (empty: the run IS CPython's outcome). `err`: the
/// run's one error (None for a clean run).
fn outcome_diff(run: &LoadRun, err: Option<&ErrRec>, py: &PyOutcome) -> Vec<String> {
    let mut d = Vec::new();
    if run.status != py.status {
        d.push(format!("exit {:?} vs CPython {:?}", run.status, py.status));
    }
    let (ty, msg) = (err.map(|e| e.ty.clone()), err.map(|e| e.message.clone()));
    if ty != py.ty {
        d.push(format!("exception type {ty:?} vs CPython {:?}", py.ty));
    }
    if msg != py.message {
        d.push(format!(
            "exception message {msg:?} vs CPython {:?}",
            py.message
        ));
    }
    if run.stdout != py.stdout {
        let (a, b) = shown(&run.stdout, &py.stdout);
        d.push(format!("stdout {a:?} vs CPython {b:?}"));
    }
    let ours = match err {
        Some(e) => upto(&run.stderr, e.stderr_at.or(Some(u64::MAX))),
        None => run.stderr.clone(),
    };
    let theirs = match py.ty {
        Some(_) => upto(&py.stderr, py.stderr_at),
        None => py.stderr.clone(),
    };
    if err.is_some_and(|e| e.stderr_at.is_none()) {
        d.push("the run's stderr length at the error was not recorded".into());
    } else if ours != theirs {
        let (a, b) = shown(&ours, &theirs);
        d.push(format!("stderr before the failure {a:?} vs CPython {b:?}"));
    }
    d
}

/// Two differing texts as a message shows them: their last lines (`tail`), or, when those read the same (a
/// difference in line endings, which `lines()` drops), their last 40 characters verbatim.
fn shown(a: &str, b: &str) -> (String, String) {
    let (ta, tb) = (tail(a), tail(b));
    if ta != tb {
        return (ta, tb);
    }
    let last = |s: &str| {
        let c: Vec<char> = s.chars().collect();
        c[c.len().saturating_sub(40)..].iter().collect::<String>()
    };
    (last(a), last(b))
}

/// How a judged emitted run ended (its RED reasons are separate).
#[derive(Clone, Copy, PartialEq, Debug)]
enum Verdict {
    /// exit 0, no error, no stderr
    Clean,
    /// a non-zero or stderr-writing outcome that IS CPython's, field for field
    Confirmed,
    /// a non-zero outcome equal to its entry in the committed outcome table (a refusal or a known failure)
    Documented,
}

/// Every reason the emitted module run is RED (empty = GREEN) and how it ended. `kept`: the routines whose link
/// lines it carries; `ps`: the program's source (for the CPython leg of `Exit::Oracle`).
fn judge_emitted(
    tree: &Path,
    js_path: &Path,
    run: &LoadRun,
    kept: &BTreeSet<String>,
    sec: &Section,
    exit: Exit<'_>,
    ps: &Path,
) -> (Vec<String>, Verdict) {
    let mut red = Vec::new();
    let rep = match &run.report {
        Ok(r) => r,
        Err(e) => {
            return (
                vec![format!(
                    "{e}; exit {:?}; stdout: {}; stderr: {}",
                    run.status,
                    tail(&run.stdout),
                    tail(&run.stderr)
                )],
                Verdict::Confirmed,
            )
        }
    };
    let pkg = tree.join("node_modules/pyths-runtime");
    let stem = js_path.file_stem().unwrap().to_string_lossy().to_string();
    let glue = js_path.with_file_name(format!("{stem}.glue.js"));
    let local: Vec<String> = EMITTED_LOCAL
        .iter()
        .map(|s| s.replace("{stem}", &stem))
        .collect();
    if rep.edges.is_empty() {
        red.push("no import edge recorded: the hooks did not run".into());
    }
    for e in &rep.edges {
        if let Some(err) = &e.error {
            red.push(format!(
                "load error: `{}` from {:?}: {err}",
                e.specifier, e.parent
            ));
        }
        let Some(parent) = e.parent.as_deref().and_then(url_to_path) else {
            continue; // the entry module's own resolution
        };
        if canon(&parent) == canon(js_path) || canon(&parent) == canon(&glue) {
            let sp = e.specifier.as_str();
            let ok = match sp.strip_prefix("pyths-runtime/crm/") {
                Some(f) => kept.contains(f) && RUNTIME_PACKAGE_SPECIFIERS.contains(&sp),
                None => RUNTIME_PACKAGE_SPECIFIERS.contains(&sp) || local.iter().any(|l| l == sp),
            };
            if !ok {
                red.push(format!("off-list import `{sp}` in the emitted module"));
            }
        } else if let Some(prel) = rel(&pkg, &parent) {
            let listed = sec
                .modules
                .get(&prel)
                .is_some_and(|(i, _)| i.contains(&e.specifier));
            if !listed {
                red.push(format!(
                    "off-list import `{}` in runtime module {prel}",
                    e.specifier
                ));
            }
        } else {
            red.push(format!(
                "an import from an unexpected module {}: `{}`",
                parent.display(),
                e.specifier
            ));
        }
    }
    // the link table: exactly the kept routines, each registered by its own module as `crm_<f>`
    let naming = |u: &str| {
        url_to_path(u)
            .and_then(|p| rel(&pkg, &p))
            .unwrap_or_else(|| u.to_string())
    };
    let (entries, calls) = observed_links(&rep.table, &naming);
    let want: BTreeMap<String, String> = kept
        .iter()
        .map(|f| (f.clone(), format!("src/crm/{f}.js#crm_{f}")))
        .collect();
    let want_calls: Vec<String> = want.iter().map(|(k, v)| format!("{k} -> {v}")).collect();
    if entries != want || calls != want_calls {
        red.push(format!(
            "link table {entries:?} (calls {calls:?}), the kept links are {want:?}"
        ));
    }
    for r in identity_red(&rep.table) {
        red.push(r);
    }
    let clean = run.status == Some(0) && rep.exit_code == Some(0) && rep.errors.is_empty();
    if clean && run.stderr.is_empty() {
        return (red, Verdict::Clean);
    }
    let what = format!(
        "exit {:?} (reported {:?}), errors {:?}, stderr {:?}",
        run.status,
        rep.exit_code,
        rep.errors
            .iter()
            .map(|e| format!("{} ({}): {}", e.ty, e.origin, e.message))
            .collect::<Vec<_>>(),
        tail(&run.stderr)
    );
    let mut verdict = Verdict::Confirmed;
    match exit {
        Exit::Strict => red.push(what),
        Exit::Oracle(doc) => {
            // the run must BE CPython's outcome: status, exception type and message, stdout, and stderr up to the
            // failure (all of it for a clean run that writes to stderr on purpose)
            let one = match rep.errors.as_slice() {
                [] if clean => Some(None),
                [e] if rep.entered
                    && e.entered
                    && run.status.is_some()
                    && run.status.map(i64::from) == rep.exit_code =>
                {
                    Some(Some(e))
                }
                _ => None,
            };
            let own = match one {
                Some(err) => {
                    let py = cpython_outcome(ps);
                    let d = outcome_diff(run, err, &py);
                    (!d.is_empty()).then(|| format!("{what}; differs from CPython: {}", d.join("; ")))
                }
                None => Some(format!("{what}: not a Python exception the program raised after its module was entered")),
            };
            if let Some(w) = own {
                if doc.is_some_and(|d| documented(d, run, rep)) {
                    verdict = Verdict::Documented;
                } else {
                    red.push(format!(
                        "not the program's own outcome: {w}{}",
                        if doc.is_some() {
                            " (and not the outcome expected_outcomes.json documents)"
                        } else {
                            ""
                        }
                    ));
                }
            }
        }
    }
    (red, verdict)
}

/// A program compiled by the shipped binary into `dir` (a subdirectory of the tree holding the materialized
/// package and a `{"type": "module"}` package.json), its unreached links removed (or, with `keep`, those `keep`
/// rejects), then `post` applied to the module text (a post-emission plant), run and judged.
/// Returns None when the program does not compile; else (removed links, run, RED reasons).
fn compile_strip_load(
    tree: &Path,
    dir: &Path,
    src: &str,
    keep: Option<&dyn Fn(&str) -> bool>,
    post: Option<&dyn Fn(&str) -> String>,
    exit: Exit<'_>,
    sec: &Section,
) -> Option<(Vec<String>, LoadRun, Vec<String>)> {
    compile_strip_load_v(tree, dir, src, keep, post, exit, sec).map(|(a, b, c, _)| (a, b, c))
}

/// `compile_strip_load`, with the run's `Verdict`.
fn compile_strip_load_v(
    tree: &Path,
    dir: &Path,
    src: &str,
    keep: Option<&dyn Fn(&str) -> bool>,
    post: Option<&dyn Fn(&str) -> String>,
    exit: Exit<'_>,
    sec: &Section,
) -> Option<(Vec<String>, LoadRun, Vec<String>, Verdict)> {
    std::fs::create_dir_all(dir).unwrap();
    let ps = dir.join("p.ps");
    std::fs::write(&ps, src).unwrap();
    let c = Command::new(env!("CARGO_BIN_EXE_pyths"))
        .arg("compile")
        .arg(&ps)
        .env("PYTHS_NO_CACHE", "1")
        .output()
        .unwrap();
    if !c.status.success() {
        let e = String::from_utf8_lossy(&c.stderr);
        assert!(!e.contains("internal compiler error"), "{src}: {e}");
        return None;
    }
    let js_path = dir.join("p.js");
    let js = std::fs::read_to_string(&js_path).unwrap();
    let reached = pyths_codegen_js::crm_reach::reached_routines(&js).unwrap();
    let mut removed = Vec::new();
    let mut kept = BTreeSet::new();
    let mut out = String::new();
    for line in js.split_inclusive('\n') {
        let t = line.trim_end();
        let routine = t
            .strip_prefix("import \"pyths-runtime/crm/")
            .and_then(|r| r.strip_suffix("\";"));
        let drop = match (routine, keep) {
            (Some(r), Some(k)) => !k(r),
            (Some(r), None) => !reached.contains(r),
            _ => false,
        };
        if drop {
            removed.push(routine.unwrap().to_string());
        } else {
            if let Some(r) = routine {
                kept.insert(r.to_string());
            }
            out.push_str(line);
        }
    }
    // every link line was seen whole (a link in any other shape would escape the strip)
    assert_eq!(
        js.matches("pyths-runtime/crm/").count(),
        out.matches("pyths-runtime/crm/").count() + removed.len(),
        "{src}: a crm link is not a whole `import \"..\";` line"
    );
    let out = match post {
        Some(f) => f(&out),
        None => out,
    };
    std::fs::write(&js_path, &out).unwrap();
    let table = tree.join("node_modules/pyths-runtime/src/crm_link.js");
    let exp: Vec<Expect> = kept
        .iter()
        .map(|f| {
            (
                f.clone(),
                tree.join(format!("node_modules/pyths-runtime/src/crm/{f}.js")),
                format!("crm_{f}"),
            )
        })
        .collect();
    let run = load_run(&js_path, dir, Some(&table), &exp);
    let (red, verdict) = judge_emitted(tree, &js_path, &run, &kept, sec, exit, &ps);
    Some((removed, run, red, verdict))
}

fn module_tree() -> tempfile::TempDir {
    let d = tempfile::tempdir().unwrap();
    pyths_runtime::materialize_runtime_package(d.path()).unwrap();
    std::fs::write(d.path().join("package.json"), "{\"type\": \"module\"}\n").unwrap();
    d
}

const DEFAULT_CORPUS: &[&str] = &[
    "print(1)\n",
    "import math\nprint(math.tan(0.5), math.exp(1.0), math.log(2.0))\n",
    "x = 2.0\nprint(x ** 0.5, pow(3.0, 0.25))\n",
    "import random\nrandom.seed(1)\nprint(random.random() < 1, random.expovariate(2) > 0)\n",
    "import math\nT = math.cos(0.0)\nclass C:\n    k = math.sin(1.0)\nprint(T, C.k)\n",
    "import math\nprint([math.atan2(1.0, x) for x in (1.0, -1.0)])\n",
    "import math\nprint(math.log10(1000.0), math.log2(8.0), math.acos(0.5), math.asin(0.5), math.atan(1.0))\n",
    "import json, collections, itertools\nprint(json.dumps(dict(collections.Counter('abca'))), list(itertools.islice(itertools.count(), 3)))\n",
];

/// GREEN: the emitted module of each corpus program loads with only the links the static reach requires, with
/// every edge on the committed lists and exactly the kept link table, and exits 0 with no error (default corpus) or
/// with an outcome CPython confirms (full corpus). The full run.mjs corpus: `PYTHS_CRM_LOAD_ROWS=<rows.json>` (the
/// `--list-rows` output of `tests/differential/run.mjs`), optionally `PYTHS_CRM_LOAD_SHARD=<i>/<n>`.
#[test]
fn emitted_modules_load_with_only_the_reached_links() {
    let full = std::env::var("PYTHS_CRM_LOAD_ROWS").ok();
    let progs: Vec<(String, String, Option<String>)> = match &full {
        Some(rows) => run_mjs_programs(rows),
        None => DEFAULT_CORPUS
            .iter()
            .enumerate()
            .map(|(i, p)| (format!("default:{i}"), p.to_string(), None))
            .collect(),
    };
    let (shard, shards) = std::env::var("PYTHS_CRM_LOAD_SHARD")
        .ok()
        .and_then(|s| {
            let (a, b) = s.split_once('/')?;
            Some((a.parse::<usize>().ok()?, b.parse::<usize>().ok()?))
        })
        .unwrap_or((0, 1));
    let all_ids: BTreeSet<String> = progs.iter().map(|(id, _, _)| id.clone()).collect();
    let progs: Vec<(usize, String, String, Option<String>)> = progs
        .into_iter()
        .enumerate()
        .filter(|(i, _)| i % shards == shard)
        .map(|(i, (id, p, x))| (i, id, p, x))
        .collect();
    // the committed outcome table (full corpus only); writing it: PYTHS_CRM_LOAD_WRITE_OUTCOMES=1, unsharded
    let write = full.is_some() && std::env::var("PYTHS_CRM_LOAD_WRITE_OUTCOMES").is_ok();
    assert!(
        !write || shards == 1,
        "the outcome table is written from an unsharded run"
    );
    let table = if full.is_some() && !write {
        expected_outcomes()
    } else {
        BTreeMap::new()
    };
    let sec = package_section();
    let tree = module_tree();
    let results = par_map(&progs, |(i, id, src, _)| {
        let dir = tree.path().join(format!("p{i}"));
        let exit = match &full {
            Some(_) => Exit::Oracle(table.get(id)),
            None => Exit::Strict,
        };
        let r = compile_strip_load_v(tree.path(), &dir, src, None, None, exit, &sec);
        let _ = std::fs::remove_dir_all(&dir);
        (id.clone(), r)
    });
    let mut stale = Vec::new();
    if write {
        // every run RED by the own-outcome rule alone, with no `crm-unlinked` error: its outcome, documented under
        // its kind
        let xfail: BTreeMap<&String, &Option<String>> =
            progs.iter().map(|(_, id, _, x)| (id, x)).collect();
        let mut kinds: BTreeMap<&str, serde_json::Map<String, Value>> = OUTCOME_KINDS
            .iter()
            .map(|k| (*k, serde_json::Map::new()))
            .collect();
        for (id, r) in &results {
            let Some((_, run, why, _)) = r else { continue };
            let Ok(rep) = &run.report else { continue };
            let own_only = why.len() == 1 && why[0].starts_with("not the program's own outcome");
            if !own_only
                || rep
                    .errors
                    .iter()
                    .any(|e| e.message.contains("crm-unlinked"))
            {
                continue;
            }
            let mut o = outcome_json(run, rep);
            let reason = match xfail[id] {
                Some(x) => format!("_xfail: {x}"),
                None => format!(
                    "a run.mjs failing row (the runtime's outcome is not CPython's): {}",
                    why[0]
                        .rsplit_once("; differs from CPython: ")
                        .map(|(_, c)| format!("differs from CPython: {c}"))
                        .unwrap_or_else(|| "the module does not load or run to completion".into())
                ),
            };
            o["why"] = json!(reason);
            kinds
                .get_mut(outcome_kind(rep))
                .unwrap()
                .insert(id.clone(), o);
        }
        let n: Vec<String> = kinds
            .iter()
            .map(|(k, m)| format!("{} {k}", m.len()))
            .collect();
        let mut doc = serde_json::Map::new();
        doc.insert("about".into(), json!("crm_load_gate.rs: the non-zero outcome of each run.mjs program whose emitted module, with only its reached CRM links, neither exits 0 nor ends as CPython does, field for field (status, exception type and message, stdout, stderr before the failure). `refusals`: a documented LOUD PythscribeRefused (a value-domain contract). `known_failures`: every other such outcome (a module that does not load, a Python outcome CPython does not produce): product defects, reported by the gate as known failures, never as passing. Every field but `why` must match exactly. Written by PYTHS_CRM_LOAD_ROWS=<rows> PYTHS_CRM_LOAD_WRITE_OUTCOMES=1 (never with a `crm-unlinked` error). Review every change."));
        for (k, m) in kinds {
            doc.insert(k.into(), Value::Object(m));
        }
        std::fs::write(
            outcomes_path(),
            serde_json::to_string_pretty(&Value::Object(doc)).unwrap() + "\n",
        )
        .unwrap();
        eprintln!(
            "[crm-load] wrote {} to {}",
            n.join(", "),
            outcomes_path().display()
        );
    } else if full.is_some() {
        // both directions: an entry whose program no longer has a documented outcome (it ends cleanly, CPython now
        // confirms it, or it is gone) is RED
        let here: BTreeMap<String, bool> = results
            .iter()
            .map(|(id, r)| {
                let documented_here = r
                    .as_ref()
                    .is_some_and(|(_, _, why, v)| !why.is_empty() || *v == Verdict::Documented);
                (id.clone(), documented_here)
            })
            .collect();
        stale = stale_entries(&table, &here, &all_ids);
    }
    let kinds = if full.is_some() && !write {
        expected_outcome_kinds()
    } else {
        BTreeMap::new()
    };
    let count = |f: &dyn Fn(&String, &Vec<String>, &LoadRun, Verdict) -> bool| -> usize {
        results
            .iter()
            .filter(|(id, r)| {
                r.as_ref()
                    .is_some_and(|(_, run, why, v)| f(id, why, run, *v))
            })
            .count()
    };
    let kind_n = |k: &str| {
        count(&|id, why, _, v| {
            why.is_empty()
                && v == Verdict::Documented
                && kinds.get(k).is_some_and(|m| m.contains_key(id))
        })
    };
    let refusals = kind_n("refusals");
    let known = kind_n("known_failures");
    let clean = count(&|_, why, _, v| why.is_empty() && v == Verdict::Clean);
    let confirmed = count(&|_, why, _, v| why.is_empty() && v == Verdict::Confirmed);
    let compiled = results.iter().filter(|(_, r)| r.is_some()).count();
    let stripped = results
        .iter()
        .filter(|(_, r)| r.as_ref().is_some_and(|(rm, _, _, _)| !rm.is_empty()))
        .count();
    let edges: usize = results
        .iter()
        .filter_map(|(_, r)| {
            r.as_ref()
                .and_then(|(_, run, _, _)| run.report.as_ref().ok().map(|x| x.edges.len()))
        })
        .sum();
    let linked: usize = results
        .iter()
        .filter_map(|(_, r)| {
            r.as_ref().and_then(|(_, run, _, _)| {
                run.report
                    .as_ref()
                    .ok()
                    .and_then(|x| x.table.as_ref().map(|t| t.entries.len()))
            })
        })
        .sum();
    let mut red: Vec<String> = results
        .iter()
        .filter_map(|(id, r)| {
            let (rm, _, why, _) = r.as_ref()?;
            (!why.is_empty() && !write).then(|| format!("{id}: removed {rm:?}: {why:?}"))
        })
        .collect();
    red.extend(stale);
    red.sort();
    // the run's mode, first: a writer run documents outcomes and verifies nothing (the evidence refuses its log)
    let mode = if write { "writer" } else { "verify" };
    eprintln!(
        "[crm-load] mode: {}",
        if write {
            "writer (the outcome table was written; this run verifies nothing)"
        } else {
            "verify"
        }
    );
    eprintln!(
        "[crm-load] emitted modules: {} programs, {compiled} compiled, {stripped} with a link removed, {clean} clean, {confirmed} CPython's exact outcome, {refusals} documented refusals, known failures ({known}), {edges} import edges judged, {linked} link-table entries judged, {} RED",
        results.len(),
        red.len()
    );
    eprintln!(
        "[crm-load] report {}",
        json!({
            "mode": mode,
            "corpus": if full.is_some() { "run.mjs" } else { "default" },
            "shard": format!("{shard}/{shards}"),
            "programs": results.len(),
            "compiled": compiled,
            "clean": clean,
            "confirmed_by_cpython": confirmed,
            "documented_refusals": refusals,
            "known_failures": known,
            "red": if write { Value::Null } else { json!(red.len()) },
        })
    );
    assert!(compiled > 0, "no program compiled: the gate is vacuous");
    assert!(red.is_empty(), "RED at load: {red:#?}");
}

/// RED control: a link the module needs, removed by hand, makes it throw `crm-unlinked` at load (RED strictly, and
/// under the own-outcome rule: `PythscribeRefused` is never the program's own); with the link it is GREEN.
/// Package-mode `print(1)` links nothing and loads.
#[test]
fn a_needed_link_removed_is_red_at_load() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let (rm, run, red) =
        compile_strip_load(t, &t.join("keep"), src, None, None, Exit::Strict, &sec).unwrap();
    assert!(
        rm.is_empty() && red.is_empty() && run.status == Some(0),
        "{rm:?} {red:?}"
    );
    let drop_tan: &dyn Fn(&str) -> bool = &|r| r != "tan";
    for exit in [Exit::Strict, Exit::Oracle(None)] {
        let (rm, _, red) =
            compile_strip_load(t, &t.join("drop"), src, Some(drop_tan), None, exit, &sec).unwrap();
        assert_eq!(rm, vec!["tan".to_string()]);
        assert!(
            red.iter().any(|r| r.contains("crm-unlinked: tan")),
            "{exit:?}: {red:?}"
        );
    }
    let (rm, run, red) = compile_strip_load(
        t,
        &t.join("p1"),
        "print(1)\n",
        None,
        None,
        Exit::Strict,
        &sec,
    )
    .unwrap();
    assert!(
        rm.is_empty() && red.is_empty() && run.stderr.is_empty(),
        "{rm:?} {red:?}"
    );
    let rep = run.report.unwrap();
    assert!(
        rep.edges
            .iter()
            .any(|e| e.specifier == "pyths-runtime" && e.url.is_some()),
        "package mode: {:?}",
        rep.edges
    );
}

fn after_header(plant: &'static str) -> impl Fn(&str) -> String {
    move |js: &str| -> String {
        let (h, rest) = js.split_once('\n').unwrap();
        format!("{h}\n{plant}\n{rest}")
    }
}

/// RED controls planted AFTER emission (the compiler's own sink never sees them): Codex r5's
/// `import "pyths-runtime/stdlib/nosuch"` (a load error, an off-list edge, exit 1); `import "node:fs"` (loads:
/// RED by the list alone); a raising program judged strictly (RED) and under the oracle rule (GREEN: CPython raises
/// the same type with the same status).
#[test]
fn a_post_emission_plant_is_red_at_load() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let nosuch = after_header("import \"pyths-runtime/stdlib/nosuch\";");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("nosuch"),
        src,
        None,
        Some(&nosuch),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(1));
    assert!(
        red.iter().any(
            |r| r.starts_with("load error: `pyths-runtime/stdlib/nosuch`")
                && r.contains("ERR_PACKAGE_PATH_NOT_EXPORTED")
        ),
        "{red:?}"
    );
    assert!(
        red.iter()
            .any(|r| r == "off-list import `pyths-runtime/stdlib/nosuch` in the emitted module"),
        "{red:?}"
    );
    assert!(
        red.iter()
            .any(|r| r.starts_with("not the program's own outcome")),
        "{red:?}"
    );
    let nodefs = after_header("import \"node:fs\";");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("nodefs"),
        src,
        None,
        Some(&nodefs),
        Exit::Strict,
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(0));
    assert_eq!(
        red,
        vec!["off-list import `node:fs` in the emitted module".to_string()]
    );
    let raising = "import math\nprint(math.tan(0.5))\nraise ValueError('by design')\n";
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("own"),
        raising,
        None,
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(run.status == Some(1) && red.is_empty(), "{red:?}");
    let (_, _, red) =
        compile_strip_load(t, &t.join("own2"), raising, None, None, Exit::Strict, &sec).unwrap();
    assert_eq!(red.len(), 1, "{red:?}");
    assert!(
        red[0].starts_with("exit Some(1)") && red[0].contains("ValueError"),
        "{red:?}"
    );
}

/// Codex r6 B1: a load failure is never the program's own outcome, whatever a twin does. Under the oracle rule
/// (the full corpus's): `import { absentExport } from "pyths-runtime"` (a link-time SyntaxError before the module
/// is entered) is RED; `process.exitCode = 3` (a non-zero exit no exception explains) is RED; a Python exception
/// planted after emission that CPython does not raise for the source is RED; `sys.exit(3)` is GREEN (CPython exits
/// 3 with SystemExit).
#[test]
fn codex_r6_b1_a_load_failure_is_never_the_programs_own_outcome() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let absent = after_header("import { absentExport } from \"pyths-runtime\";");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("absent"),
        src,
        None,
        Some(&absent),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(1));
    assert!(
        red.iter()
            .any(|r| r.starts_with("not the program's own outcome")
                && r.contains("SyntaxError")
                && r.contains("absentExport")
                && r.contains(
                    "not a Python exception the program raised after its module was entered"
                )),
        "{red:?}"
    );
    // the module never evaluated, so its link never registered: RED a second time, by the table
    assert!(
        red.iter().any(|r| r.starts_with("link table {}")),
        "{red:?}"
    );
    assert_eq!(red.len(), 2, "{red:?}");
    let code = |js: &str| format!("{js}process.exitCode = 3;\n");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("code"),
        src,
        None,
        Some(&code),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(3));
    assert_eq!(red.len(), 1, "{red:?}");
    assert!(
        red[0].starts_with("not the program's own outcome: exit Some(3)"),
        "{red:?}"
    );
    let raise = |js: &str| {
        format!("{js}throw new (await import(\"pyths-runtime\")).ValueError(\"planted\");\n")
    };
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("planted"),
        src,
        None,
        Some(&raise),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(1));
    assert_eq!(red.len(), 1, "{red:?}");
    assert!(
        red[0].contains("ValueError")
            && red[0].contains("differs from CPython: exit Some(1) vs CPython Some(0)")
            && red[0].contains("exception message Some(\"planted\") vs CPython None"),
        "{red:?}"
    );
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("sysexit"),
        "import sys\nprint(1)\nsys.exit(3)\n",
        None,
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(run.status == Some(3) && red.is_empty(), "{red:?}");
    // the status is compared: the same program with `sys.exit(4)` planted in the emitted module is RED
    let four = |js: &str| js.replace("sys.exit(3);", "sys.exit(4);");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("sysexit4"),
        "import sys\nprint(1)\nsys.exit(3)\n",
        None,
        Some(&four),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(4));
    assert!(
        red.len() == 1 && red[0].contains("differs from CPython: exit Some(4) vs CPython Some(3)"),
        "{red:?}"
    );
    // the type is compared: a program that raises ValueError by design, with a TypeError planted ahead of it
    let by_design = "raise ValueError('by design')\n";
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("bydesign"),
        by_design,
        None,
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(run.status == Some(1) && red.is_empty(), "{red:?}");
    let typeerr = after_header("throw new TypeError(\"planted\");");
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("bydesign_t"),
        by_design,
        None,
        Some(&typeerr),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(1));
    assert!(
        red.len() == 1
            && red[0].contains("TypeError")
            && red[0]
                .contains("exception type Some(\"TypeError\") vs CPython Some(\"ValueError\")"),
        "{red:?}"
    );
    // the entered guard: a program that raises SyntaxError by design, with an absent export planted, is RED
    // although CPython also exits 1 with SyntaxError (the module was never entered)
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("syntax"),
        "raise SyntaxError('by design')\n",
        None,
        Some(&absent),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(1));
    assert!(
        red.iter().any(|r| r
            .contains("not a Python exception the program raised after its module was entered")),
        "{red:?}"
    );
}

/// Codex r6 B3: the program's own stderr output cannot hide an edge (the report is a file, never a stream):
/// `process.stderr.write("working "); await import("node:path")` is RED by the off-list edge.
#[test]
fn codex_r6_b3_stderr_output_cannot_hide_an_edge() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let plant = |js: &str| {
        format!("{js}process.stderr.write(\"working \");\nawait import(\"node:path\");\n")
    };
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("b3"),
        src,
        None,
        Some(&plant),
        Exit::Strict,
        &sec,
    )
    .unwrap();
    assert_eq!(run.status, Some(0));
    assert!(run.stderr.starts_with("working"), "{:?}", run.stderr);
    // the edge, and (round 8) the stderr output itself
    assert_eq!(
        red,
        vec![
            "off-list import `node:path` in the emitted module".to_string(),
            "exit Some(0) (reported Some(0)), errors [], stderr \"working \"".to_string(),
        ]
    );
    // the same with a deferred import: recorded after the module's evaluation settled
    let deferred = |js: &str| {
        format!(
            "{js}process.stderr.write(\"working \");\nsetImmediate(() => import(\"node:path\"));\n"
        )
    };
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("b3d"),
        src,
        None,
        Some(&deferred),
        Exit::Strict,
        &sec,
    )
    .unwrap();
    assert_eq!(
        red,
        vec![
            "off-list import `node:path` in the emitted module".to_string(),
            "exit Some(0) (reported Some(0)), errors [], stderr \"working \"".to_string(),
        ]
    );
}

/// The programs `tests/differential/run.mjs` compiles, from its `--list-rows` output (one per distinct program,
/// assembled as `runPythscribe` does).
fn run_mjs_programs(rows_json: &str) -> Vec<(String, String, Option<String>)> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(rows_json).unwrap()).unwrap();
    let mut seen = std::collections::BTreeMap::new();
    let mut order = Vec::new();
    for r in v["rows"].as_array().unwrap() {
        let setup = r.get("_setup").and_then(|s| s.as_str()).unwrap_or("");
        let expr = r["expr"].as_str().unwrap();
        let prog = format!(
            "{}print(repr({expr}))\n",
            if setup.is_empty() {
                String::new()
            } else {
                format!("{setup}\n")
            }
        );
        if !seen.contains_key(&prog) {
            let id = format!(
                "{}:{}",
                r["_corpus"].as_str().unwrap_or("?"),
                r["id"]
                    .as_str()
                    .map(str::to_string)
                    .unwrap_or_else(|| r["id"].to_string())
            );
            seen.insert(prog.clone(), ());
            let xfail = r.get("_xfail").and_then(|x| x.as_str()).map(str::to_string);
            order.push((id, prog, xfail));
        }
    }
    order
}

/// The documented-outcome rule (full corpus): a run.mjs `_xfail` refusal row (`re` with a bytes pattern, a LOUD
/// `PythscribeRefused`) is RED without a table entry and GREEN with its exact entry; the same entry does not accept
/// the same program with a planted missing export or another error first (a planted `process.exitCode = 3` is not
/// observable in a run that ends with an uncaught error: Node exits 1 either way; it is RED in `codex_r6_b1_*`, where
/// the program otherwise exits 0); an entry never
/// accepts a `crm-unlinked` error. The committed table carries a `why` on every entry and no `crm-unlinked`.
#[test]
fn a_documented_outcome_is_matched_field_for_field() {
    let kinds = expected_outcome_kinds();
    for (kind, m) in &kinds {
        assert!(!m.is_empty(), "the committed `{kind}` table is empty");
        for (id, e) in m {
            assert!(
                !e.to_string().contains("crm-unlinked"),
                "{id}: a documented outcome is never `crm-unlinked`"
            );
            let refused = e["errors"]
                .as_array()
                .unwrap()
                .iter()
                .any(|x| x["type"] == "PythscribeRefused");
            assert_eq!(
                refused,
                *kind == "refusals",
                "{id}: documented under `{kind}`"
            );
        }
    }
    // Codex r7 B3: the getter modules that do not parse are known failures, never passes
    assert!(
        kinds["known_failures"]
            .contains_key("corpus.d/j1_class_body_sweep.json:j1s_x_prop_big_cls"),
        "the getter SyntaxError is a known failure"
    );
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "import re\nprint(repr(re.findall(b\"a\", b\"za\")))\n";
    let (_, run, red) =
        compile_strip_load(t, &t.join("r0"), src, None, None, Exit::Oracle(None), &sec).unwrap();
    assert!(
        run.status == Some(1)
            && red.len() == 1
            && red[0].starts_with("not the program's own outcome")
            && red[0].contains("PythscribeRefused"),
        "{red:?}"
    );
    let mut entry = outcome_json(&run, run.report.as_ref().unwrap());
    entry["why"] = json!("_xfail: the documented LOUD refusal");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("r1"),
        src,
        None,
        None,
        Exit::Oracle(Some(&entry)),
        &sec,
    )
    .unwrap();
    assert!(red.is_empty(), "{red:?}");
    let absent = after_header("import { absentExport } from \"pyths-runtime\";");
    let msg = after_header("throw new TypeError(\"planted\");");
    for (name, plant) in [
        ("absent", &absent as &dyn Fn(&str) -> String),
        ("msg", &msg),
    ] {
        let (_, _, red) = compile_strip_load(
            t,
            &t.join(name),
            src,
            None,
            Some(plant),
            Exit::Oracle(Some(&entry)),
            &sec,
        )
        .unwrap();
        assert!(
            red.iter()
                .any(|r| r.starts_with("not the program's own outcome")
                    && r.ends_with("(and not the outcome expected_outcomes.json documents)")),
            "{name}: {red:?}"
        );
    }
    // a `crm-unlinked` outcome, documented field for field, is still RED
    let tan = "import math\nprint(math.tan(0.5))\n";
    let drop_tan: &dyn Fn(&str) -> bool = &|r| r != "tan";
    let (_, run, _) = compile_strip_load(
        t,
        &t.join("u0"),
        tan,
        Some(drop_tan),
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    let mut entry = outcome_json(&run, run.report.as_ref().unwrap());
    entry["why"] = json!("planted");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("u1"),
        tan,
        Some(drop_tan),
        None,
        Exit::Oracle(Some(&entry)),
        &sec,
    )
    .unwrap();
    assert!(
        red.iter().any(|r| r.contains("crm-unlinked: tan")),
        "{red:?}"
    );
    // the stdout is part of the outcome: a refusal after a print is documented with that stdout, and RED with another
    let printed = "print(1)\nimport re\nprint(repr(re.findall(b\"a\", b\"za\")))\n";
    let (_, run, _) = compile_strip_load(
        t,
        &t.join("o0"),
        printed,
        None,
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert_eq!(run.stdout, "1\n");
    // a LOUD PythscribeRefused is classified as a refusal (the writer files it there), the getter below as a known
    // failure
    assert_eq!(outcome_kind(run.report.as_ref().unwrap()), "refusals");
    let mut with_out = outcome_json(&run, run.report.as_ref().unwrap());
    with_out["why"] = json!("_xfail: the documented LOUD refusal, after a print");
    with_out["stdout"] = json!("1\n");
    let (_, _, red, v) = compile_strip_load_v(
        t,
        &t.join("o1"),
        printed,
        None,
        None,
        Exit::Oracle(Some(&with_out)),
        &sec,
    )
    .unwrap();
    assert!(red.is_empty() && v == Verdict::Documented, "{red:?}");
    with_out["stdout"] = json!("2\n");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("o2"),
        printed,
        None,
        None,
        Exit::Oracle(Some(&with_out)),
        &sec,
    )
    .unwrap();
    assert_eq!(red.len(), 1, "another stdout: {red:?}");
    // a known failure: a module that does not parse (the getter SyntaxError's shape, planted) is RED without an
    // entry, GREEN as `Documented` with its exact entry, RED when the failure changes (another SyntaxError)
    let getter = after_header("class __K { get v(a = 1) { return a; } }");
    let other = after_header("const = ;");
    // a program that keeps no CRM link (as every real one: a module that never evaluates registers none)
    let plain = "print(1)\n";
    let (_, run, red) = compile_strip_load(
        t,
        &t.join("k0"),
        plain,
        None,
        Some(&getter),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(
        red.len() == 1 && red[0].contains("Getter must not have any formal parameters"),
        "{red:?}"
    );
    let rep = run.report.as_ref().unwrap();
    assert_eq!(outcome_kind(rep), "known_failures");
    let mut known = outcome_json(&run, rep);
    known["why"] = json!("planted getter");
    let (_, _, red, v) = compile_strip_load_v(
        t,
        &t.join("k1"),
        plain,
        None,
        Some(&getter),
        Exit::Oracle(Some(&known)),
        &sec,
    )
    .unwrap();
    assert!(red.is_empty() && v == Verdict::Documented, "{red:?} {v:?}");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("k2"),
        plain,
        None,
        Some(&other),
        Exit::Oracle(Some(&known)),
        &sec,
    )
    .unwrap();
    assert!(
        red.iter()
            .any(|r| r.ends_with("(and not the outcome expected_outcomes.json documents)")),
        "a changed failure: {red:?}"
    );
    // both directions: an entry whose program now ends cleanly, or that names no program, is RED; one still
    // non-zero, or another shard's, is not
    let e = json!({"why": "x"});
    let table: BTreeMap<String, Value> = ["a", "b", "c", "d"]
        .iter()
        .map(|k| (k.to_string(), e.clone()))
        .collect();
    let here = BTreeMap::from([("a".to_string(), true), ("b".to_string(), false)]);
    let all: BTreeSet<String> = ["a", "b", "c"].iter().map(|s| s.to_string()).collect();
    assert_eq!(
        stale_entries(&table, &here, &all),
        vec![
            "expected_outcomes.json: b: documented, but the program now ends cleanly or as CPython does (or does not compile)".to_string(),
            "expected_outcomes.json: d: no such run.mjs program".to_string(),
        ]
    );
}

// ---------------------------------------------------------------------------------------------------------------
// Round 8: Codex r7's plants, each a paired control

/// Codex r7 B1: stderr output alone is RED, in both judges. `process.stderr.write("working ")` appended to a copy of
/// the pip `src/crm/sin.js` (no edge, no error, the table intact): RED; unplanted GREEN. Appended to an emitted
/// module: RED strictly and under the oracle rule (CPython writes nothing to stderr). A program that writes to
/// `sys.stderr` on purpose (`sys.stderr.write`): RED strictly, GREEN under the oracle rule (CPython writes the same bytes), RED with one
/// byte planted after.
#[test]
fn codex_r7_b1_stderr_alone_is_red() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    assert!(judge_one("pip copy", &root, "src/crm/sin.js", &sec).is_empty());
    std::fs::write(
        &sin,
        format!("{text}\nprocess.stderr.write(\"working \");\n"),
    )
    .unwrap();
    assert_eq!(
        judge_one("pip copy", &root, "src/crm/sin.js", &sec),
        vec!["pip copy: src/crm/sin.js: writes to stderr at load: \"working \"".to_string()]
    );
    std::fs::write(&sin, &text).unwrap();

    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let plant = |js: &str| format!("{js}process.stderr.write(\"working \");\n");
    for (name, exit) in [("s", Exit::Strict), ("o", Exit::Oracle(None))] {
        let (_, run, red) =
            compile_strip_load(t, &t.join(format!("u{name}")), src, None, None, exit, &sec)
                .unwrap();
        assert!(red.is_empty() && run.stderr.is_empty(), "{red:?}");
        let (_, run, red) = compile_strip_load(
            t,
            &t.join(format!("p{name}")),
            src,
            None,
            Some(&plant),
            exit,
            &sec,
        )
        .unwrap();
        assert_eq!(run.status, Some(0));
        assert_eq!(red.len(), 1, "{exit:?}: {red:?}");
        assert!(red[0].contains("stderr \"working \""), "{exit:?}: {red:?}");
        if exit != Exit::Strict {
            assert!(
                red[0].contains("stderr before the failure \"working \" vs CPython \"\""),
                "{red:?}"
            );
        }
    }
    // (`sys.stderr.write`: `print(.., file=sys.stderr)` writes to stdout today, a pre-existing runtime defect
    // listed in the round's residuals)
    let on_purpose = "import sys\nsys.stderr.write(\"x\\n\")\nprint(1)\n";
    let (_, run, red) =
        compile_strip_load(t, &t.join("ps"), on_purpose, None, None, Exit::Strict, &sec).unwrap();
    assert!(run.stderr == "x\n" && red.len() == 1, "{red:?}");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("po"),
        on_purpose,
        None,
        None,
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(red.is_empty(), "CPython writes the same stderr: {red:?}");
    let more = |js: &str| format!("{js}process.stderr.write(\"!\");\n");
    let (_, _, red) = compile_strip_load(
        t,
        &t.join("pm"),
        on_purpose,
        None,
        Some(&more),
        Exit::Oracle(None),
        &sec,
    )
    .unwrap();
    assert!(
        red.len() == 1 && red[0].contains("stderr before the failure \"x | !\" vs CPython \"x\""),
        "{red:?}"
    );
}

/// The plant of Codex r7 B2: an application `unhandledRejection` listener that logs to stdout, and a deferred
/// rejection.
const HANDLED_REJECTION: &str = "process.on(\"unhandledRejection\", () => { console.log(\"telemetry deferred initialization failed\"); });\nsetImmediate(() => Promise.reject(new Error(\"deferred initialization failed\")));\n";

/// Codex r7 B2: a deferred rejection is RED whatever the application's listeners do. In a copy of the pip `sin.js`:
/// with the application's logging listener (Node exits 0, the listener prints) RED by the recorded rejection; without
/// it RED (exit 1 and the rejection). In an emitted module: RED strictly and under the oracle rule. Unplanted GREEN.
#[test]
fn codex_r7_b2_a_handled_deferred_rejection_is_red() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    std::fs::write(&sin, format!("{text}\n{HANDLED_REJECTION}")).unwrap();
    let got = load_copy(
        &root,
        &sec.link_table,
        &["src/crm/sin.js".to_string()],
        Some(&sec),
    );
    let run = &got[0].1;
    assert!(
        run.status == Some(0)
            && run
                .stdout
                .contains("telemetry deferred initialization failed"),
        "{run:?}"
    );
    let red = judge_loaded(
        "pip copy",
        &root,
        &["src/crm/sin.js".to_string()],
        &sec,
        &got,
        false,
    );
    assert_eq!(
        red,
        vec!["pip copy: src/crm/sin.js: does not load alone: Error (unhandledRejection, after the module was entered): deferred initialization failed".to_string()]
    );
    let bare =
        "setImmediate(() => Promise.reject(new Error(\"deferred initialization failed\")));\n";
    std::fs::write(&sin, format!("{text}\n{bare}")).unwrap();
    let red = judge_one("pip copy", &root, "src/crm/sin.js", &sec);
    assert!(
        red.iter().any(|r| r.contains("does not load alone: exit Some(1)"))
            && red.iter().any(|r| r.contains(
                "Error (unhandledRejection, after the module was entered): deferred initialization failed"
            )),
        "{red:#?}"
    );
    std::fs::write(&sin, &text).unwrap();
    assert!(judge_one("pip copy", &root, "src/crm/sin.js", &sec).is_empty());

    let tree = module_tree();
    let t = tree.path();
    let src = "import math\nprint(math.tan(0.5))\n";
    let plant = |js: &str| format!("{js}{HANDLED_REJECTION}");
    for (name, exit) in [("s", Exit::Strict), ("o", Exit::Oracle(None))] {
        let (_, run, red) = compile_strip_load(
            t,
            &t.join(format!("r{name}")),
            src,
            None,
            Some(&plant),
            exit,
            &sec,
        )
        .unwrap();
        assert_eq!(run.status, Some(0), "{exit:?}");
        assert!(
            red.len() == 1
                && red[0].contains("Error (unhandledRejection): deferred initialization failed"),
            "{exit:?}: {red:?}"
        );
    }
}

/// Codex r7 B3: the EXACT outcome is compared with CPython's. `print("a"); raise TypeError("by design")` is GREEN
/// under the oracle rule; Codex's `const {unit} = undefined` before the emitted print is RED (Node fails before the
/// print with another message); a changed message, one more stdout byte, a stderr byte before the raise: each RED.
#[test]
fn codex_r7_b3_the_exact_failure_is_compared() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let src = "print(\"a\")\nraise TypeError(\"by design\")\n";
    let (_, run, red) =
        compile_strip_load(t, &t.join("u"), src, None, None, Exit::Oracle(None), &sec).unwrap();
    assert!(run.status == Some(1) && red.is_empty(), "{red:?}");
    let codex = after_header("const {unit} = undefined;");
    let msg = |js: &str| js.replace("\"by design\"", "\"by designX\"");
    let out = after_header("process.stdout.write(\"x\\n\");");
    let err = after_header("process.stderr.write(\"w\");");
    for (name, plant, want) in [
        (
            "codex",
            &codex as &dyn Fn(&str) -> String,
            "stdout \"\" vs CPython \"a\"",
        ),
        (
            "msg",
            &msg,
            "exception message Some(\"by designX\") vs CPython Some(\"by design\")",
        ),
        ("out", &out, "stdout \"x | a\" vs CPython \"a\""),
        (
            "err",
            &err,
            "stderr before the failure \"w\" vs CPython \"\"",
        ),
    ] {
        let (_, run, red) = compile_strip_load(
            t,
            &t.join(name),
            src,
            None,
            Some(plant),
            Exit::Oracle(None),
            &sec,
        )
        .unwrap();
        assert_eq!(run.status, Some(1), "{name}");
        assert!(
            red.len() == 1
                && red[0].starts_with("not the program's own outcome")
                && red[0].contains(want),
            "{name}: {red:?}"
        );
        if name == "codex" {
            // Node's own TypeError (destructuring `undefined`), not the program's `by design`
            assert!(
                red[0].contains("exception message Some(\"Cannot destructure"),
                "{red:?}"
            );
        }
    }
}

/// Runs `f` with this thread's oracle streams set to `m`, restoring the gate's mode after.
fn with_oracle_streams<T>(m: OracleStreams, f: impl FnOnce() -> T) -> T {
    ORACLE_STREAMS.with(|c| c.set(m));
    let out = f();
    ORACLE_STREAMS.with(|c| c.set(OracleStreams::Lf));
    out
}

/// Codex r8 B1: the exact-outcome comparison is GREEN for the expected-GREEN controls on every platform, and stays
/// byte-exact. On Windows CPython's default text streams write `"\n"` as `"\r\n"` (`61 0d 0a` for `print("a")`)
/// while Node writes `61 0a`; the gate's oracle writes LF (`OracleStreams`). Under the gate's mode and under
/// Windows' translation emulated on this host and then reconfigured: `print("a"); raise TypeError("by design")`
/// GREEN, the intentional-stderr program GREEN, a program that writes `"\r\n"` itself GREEN (no byte is folded),
/// Codex r7's `const {unit} = undefined` RED, a planted `"\r"` RED. The paired mutant (Windows' translation, no LF
/// reconfiguration: round 8's oracle on Windows) turns each GREEN control RED by its line endings.
#[test]
fn codex_r8_b1_the_oracle_writes_lf_on_every_platform() {
    let sec = package_section();
    let tree = module_tree();
    let t = tree.path();
    let raising = "print(\"a\")\nraise TypeError(\"by design\")\n";
    let on_purpose = "import sys\nsys.stderr.write(\"x\\n\")\nprint(1)\n";
    let crlf = "print(\"a\", end=\"\\r\\n\")\nraise TypeError(\"by design\")\n";
    let codex = after_header("const {unit} = undefined;");
    let cr = after_header("process.stdout.write(\"\\r\");");
    let run = |dir: &str, m: OracleStreams, src: &str, plant: Option<&dyn Fn(&str) -> String>| {
        with_oracle_streams(m, || {
            compile_strip_load(t, &t.join(dir), src, None, plant, Exit::Oracle(None), &sec).unwrap()
        })
    };
    for (k, m) in [
        ("lf", OracleStreams::Lf),
        ("win", OracleStreams::EmulatedWindowsThenLf),
    ] {
        for (name, src) in [("raising", raising), ("stderr", on_purpose), ("crlf", crlf)] {
            let (_, r, red) = run(&format!("{k}_{name}"), m, src, None);
            assert!(red.is_empty(), "{m:?} {name}: {red:?} ({r:?})");
        }
        let (_, r, _) = run(&format!("{k}_crlf_bytes"), m, crlf, None);
        assert_eq!(
            r.stdout, "a\r\n",
            "{m:?}: the program's own CR reaches stdout"
        );
        let (_, r, red) = run(&format!("{k}_codex"), m, raising, Some(&codex));
        assert!(
            r.status == Some(1)
                && red.len() == 1
                && red[0].contains("stdout \"\" vs CPython \"a\"")
                && red[0].contains("exception message Some(\"Cannot destructure"),
            "{m:?}: {red:?}"
        );
        let (_, _, red) = run(&format!("{k}_cr"), m, raising, Some(&cr));
        assert!(
            red.len() == 1 && red[0].contains("stdout \"\\ra\" vs CPython \"a\""),
            "{m:?}: {red:?}"
        );
    }
    // the paired mutant: each GREEN control RED, by its line endings alone
    let m = OracleStreams::EmulatedWindowsNoLf;
    let (_, _, red) = run("mut_raising", m, raising, None);
    assert!(
        red.len() == 1 && red[0].contains("stdout \"a\\n\" vs CPython \"a\\r\\n\""),
        "{red:?}"
    );
    let (_, _, red) = run("mut_stderr", m, on_purpose, None);
    assert!(
        red.len() == 1
            && red[0].contains("stdout \"1\\n\" vs CPython \"1\\r\\n\"")
            && red[0].contains("stderr before the failure \"x\\n\" vs CPython \"x\\r\\n\""),
        "{red:?}"
    );
    let (_, _, red) = run("mut_crlf", m, crlf, None);
    assert!(
        red.len() == 1 && red[0].contains("stdout \"a\" vs CPython \"a\\r\""),
        "{red:?}"
    );
    assert_eq!(ORACLE_STREAMS.with(|c| c.get()), OracleStreams::Lf);
}

/// Codex r7 B4: a registered value is compared with its expected export BY REFERENCE. In a copy of the pip `sin.js`,
/// a fallback object's method named `crm_sin` registered under `"sin"` instead of the export (same name, same
/// registering module): RED, entry and call; in an emitted module's package (`tan.js`, the same plant): RED. The
/// unplanted copy GREEN.
#[test]
fn codex_r7_b4_a_fallback_registered_under_the_name_is_red() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let sin = root.join("src/crm/sin.js");
    let text = std::fs::read_to_string(&sin).unwrap();
    let anchor = "__crmLink(\"sin\", crm_sin);";
    assert_eq!(text.matches(anchor).count(), 1);
    std::fs::write(
        &sin,
        text.replace(
            anchor,
            "const __fallback = { crm_sin(x) { return x; } };\n__crmLink(\"sin\", __fallback.crm_sin);",
        ),
    )
    .unwrap();
    assert_eq!(
        judge_one("pip copy", &root, "src/crm/sin.js", &sec),
        vec![
            "pip copy: src/crm/sin.js: link table entry `sin` holds `crm_sin`, not its expected export by reference (differs)".to_string(),
            "pip copy: src/crm/sin.js: registration call `sin` holds `crm_sin`, not its expected export by reference (differs)".to_string(),
        ]
    );
    std::fs::write(&sin, &text).unwrap();
    assert!(judge_one("pip copy", &root, "src/crm/sin.js", &sec).is_empty());

    let tree = module_tree();
    let t = tree.path();
    let tan = t.join("node_modules/pyths-runtime/src/crm/tan.js");
    let ttext = std::fs::read_to_string(&tan).unwrap();
    let src = "import math\nprint(math.tan(0.5))\n";
    let (_, _, red) =
        compile_strip_load(t, &t.join("u"), src, None, None, Exit::Strict, &sec).unwrap();
    assert!(red.is_empty(), "{red:?}");
    std::fs::write(
        &tan,
        ttext.replace(
            "__crmLink(\"tan\", crm_tan);",
            "const __fallback = { crm_tan(x) { return Math.tan(x); } };\n__crmLink(\"tan\", __fallback.crm_tan);",
        ),
    )
    .unwrap();
    let (_, run, red) =
        compile_strip_load(t, &t.join("p"), src, None, None, Exit::Strict, &sec).unwrap();
    assert_eq!(run.status, Some(0));
    assert_eq!(
        red,
        vec![
            "link table entry `tan` holds `crm_tan`, not its expected export by reference (differs)".to_string(),
            "registration call `tan` holds `crm_tan`, not its expected export by reference (differs)".to_string(),
        ]
    );
    std::fs::write(&tan, &ttext).unwrap();
}

/// Codex r7 B5: the pip module set is setuptools' own selection. `node_modules/helper/index.js` (its initializer
/// throws) in a copy of the payload: setuptools selects it, the gate loads it, RED (unlisted, its error, its exit).
/// Unplanted, setuptools' selection's modules are the embedded package's modules.
/// #695: the selection is what the wheel itself holds: a wheel built from a copy of the sources with the same
/// setuptools (no index, no build isolation) lists exactly the payload files the selection names.
#[test]
fn the_pip_selection_is_the_built_wheels_payload() {
    let scratch = tempfile::tempdir().unwrap();
    let out = selection_script(&[
        "--wheel".into(),
        canon(&repo()),
        setuptools_dir(),
        scratch.path().to_path_buf(),
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let wheel: Vec<String> = serde_json::from_slice(&out.stdout).expect("a JSON list");
    assert!(!wheel.is_empty(), "the wheel holds no payload");
    assert_eq!(pip_files(&pip_copy()), wheel);
}

/// #695 paired control: the selection with one shipped module dropped is RED by the gate's own judge (the listed
/// module the copy lacks), so a selection that silently loses a file cannot pass.
#[test]
fn control_695_a_selection_missing_one_file_is_red() {
    let sec = package_section();
    let files = pip_files(&pip_copy());
    let judge = |files: &[String]| -> BTreeSet<String> {
        let mods = shipped_modules("pip", files).0;
        (judge_loaded("pip copy", &pip_copy(), &mods, &sec, &[], true).into_iter()).collect()
    };
    let drop = "src/crm/sin.js".to_string();
    assert!(files.contains(&drop), "the selection ships {drop}");
    let fewer: Vec<String> = files.iter().filter(|f| **f != drop).cloned().collect();
    let new: Vec<String> = judge(&fewer).difference(&judge(&files)).cloned().collect();
    assert_eq!(
        new,
        vec!["pip copy: src/crm/sin.js: a listed module the copy lacks".to_string()]
    );
}

#[test]
fn codex_r7_b5_a_module_setuptools_ships_under_node_modules_is_loaded() {
    let sec = package_section();
    let (_keep, root) = pip_copy_tree();
    let mods = shipped_modules("pip", &pip_files(&root)).0;
    assert_eq!(mods, embedded_modules(), "the unplanted selection");
    let helper = root.join("node_modules/helper/index.js");
    std::fs::create_dir_all(helper.parent().unwrap()).unwrap();
    std::fs::write(&helper, "throw new Error(\"helper initializer failed\");\n").unwrap();
    // the walk every other copy (a bundle) is listed by keeps `node_modules` too: a copy that ships one ships its files
    assert!(
        all_files(&root).contains(&"node_modules/helper/index.js".to_string()),
        "all_files keeps node_modules"
    );
    let files = pip_files(&root);
    assert!(
        files.contains(&"node_modules/helper/index.js".to_string()),
        "setuptools ships it: {files:?}"
    );
    let mods = shipped_modules("pip", &files).0;
    let red = judge_copy("pip copy", &root, &mods, &sec);
    assert!(
        red.iter()
            .any(|r| r
                == "pip copy: node_modules/helper/index.js: a module not on the committed list"),
        "{red:#?}"
    );
    assert!(
        red.iter().any(|r| r
            .starts_with("pip copy: node_modules/helper/index.js: does not load alone")
            && r.contains("helper initializer failed")),
        "{red:#?}"
    );
    assert!(
        red.iter()
            .all(|r| r.contains("node_modules/helper/index.js")),
        "only the helper's rows: {red:#?}"
    );
}

/// The round-8 report fields on a synthetic copy: a rejection an application listener takes is still an error; one
/// handled later (`rejectionHandled`) is not; a rejection with no listener exits 1 as without the harness; the stderr
/// length at an error; every by-reference comparison result (`same`, `differs`, `no export`, `expected module never
/// evaluated`, `not expected`).
#[test]
fn the_harness_reports_rejections_identity_and_stderr_offsets() {
    let d = tempfile::tempdir().unwrap();
    let root = d.path();
    for (name, body) in [
        ("swallowed.mjs", "process.on(\"unhandledRejection\", () => {});\nsetImmediate(() => Promise.reject(new Error(\"swallowed\")));\n"),
        ("late.mjs", "process.on(\"unhandledRejection\", () => {});\nconst p = Promise.reject(new Error(\"late\"));\nsetTimeout(() => p.catch(() => {}), 10);\n"),
        ("bare.mjs", "setImmediate(() => Promise.reject(new Error(\"bare\")));\n"),
        ("prim.mjs", "setImmediate(() => Promise.reject(5));\n"),
        ("offset.mjs", "process.stderr.write(\"abc\");\nthrow new Error(\"after three bytes\");\n"),
        ("table.mjs", "const __crmTable = new Map();\nexport function __crmLink(n, f) { if (!__crmTable.has(n)) __crmTable.set(n, f); }\n"),
        ("sin.mjs", "import { __crmLink } from \"./table.mjs\";\nexport function crm_sin(x) { return x; }\n__crmLink(\"sin\", crm_sin);\n__crmLink(\"cos\", crm_sin);\n__crmLink(\"tan\", crm_sin);\n__crmLink(\"exp\", crm_sin);\n"),
        ("other.mjs", "export function crm_tan(x) { return x; }\n"),
    ] {
        std::fs::write(root.join(name), body).unwrap();
    }
    let one = |m: &str, table: Option<&str>, exp: &[Expect]| -> LoadRun {
        load_run(
            &root.join(m),
            root,
            table.map(|t| root.join(t)).as_deref(),
            exp,
        )
    };
    let r = one("swallowed.mjs", None, &[]);
    let rep = r.report.as_ref().unwrap();
    assert!(
        r.status == Some(0)
            && rep.errors.len() == 1
            && rep.errors[0].origin == "unhandledRejection"
            && rep.errors[0].message == "swallowed",
        "{r:?}"
    );
    let r = one("late.mjs", None, &[]);
    assert!(
        r.status == Some(0) && r.report.as_ref().unwrap().errors.is_empty(),
        "handled later: {r:?}"
    );
    for (m, msg) in [("bare.mjs", "bare"), ("prim.mjs", "5")] {
        let r = one(m, None, &[]);
        let rep = r.report.as_ref().unwrap();
        assert!(
            r.status == Some(1)
                && rep.errors.len() == 1
                && rep.errors[0].origin == "unhandledRejection"
                && rep.errors[0].message == msg,
            "{m}: exit 1 as without the harness, recorded once: {r:?}"
        );
    }
    let r = one("offset.mjs", None, &[]);
    let rep = r.report.as_ref().unwrap();
    assert!(
        r.stderr.starts_with("abc") && rep.errors.len() == 1 && rep.errors[0].stderr_at == Some(3),
        "{r:?}"
    );
    let exp: Vec<Expect> = vec![
        ("sin".into(), root.join("sin.mjs"), "crm_sin".into()),
        ("cos".into(), root.join("sin.mjs"), "crm_cos".into()),
        ("tan".into(), root.join("other.mjs"), "crm_tan".into()),
    ];
    let r = one("sin.mjs", Some("table.mjs"), &exp);
    let t = r
        .report
        .as_ref()
        .unwrap()
        .table
        .clone()
        .expect("the table loaded");
    let same: BTreeMap<String, String> = t
        .entries
        .iter()
        .map(|e| (e.name.clone(), e.same.clone()))
        .collect();
    assert_eq!(
        same,
        BTreeMap::from([
            ("sin".to_string(), "same".to_string()),
            ("cos".to_string(), "no export crm_cos".to_string()),
            (
                "tan".to_string(),
                "expected module never evaluated".to_string()
            ),
            ("exp".to_string(), "not expected".to_string()),
        ])
    );
    assert_eq!(
        identity_red(&Some(t)).len(),
        6,
        "three entries and three calls"
    );
    // the self-import that reads the namespace is not an edge of the run
    assert!(
        !r.report
            .unwrap()
            .edges
            .iter()
            .any(|e| e.parent.as_deref() == Some(e.specifier.as_str())),
        "no self edge"
    );
}
