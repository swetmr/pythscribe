//! The correctly rounded routines a compiled module REACHES, computed from the code it runs. This set decides what
//! the module LINKS (its bare `import "pyths-runtime/crm/<f>"` lines): `JsCodegen::finish_layout` adds a link for
//! every reached routine the text does not link yet ([`unlinked`]), so the two sets cannot disagree.
//!
//! The obligation never reads the link collector (`crm_deps`) or any list it uses: it is computed from the final
//! module text and the runtime package the module imports (`pyths_runtime::runtime_package_files()`, the bytes
//! `pyths run` materializes and the npm package exports).
//!
//! * Entry points: the module's whole text, every top-level statement that is not a copy of a runtime statement
//!   (none is split: an object literal's values, a class's static members and computed keys and a default export
//!   are evaluated with their statement), so every runtime name the module's text references is entered;
//!   for a namespace import (`import * as m`) each `m.<member>` read; any other use of `m` (it escapes as a value)
//!   enters every export of `m`.
//! * Resolution follows the package's forwarding: the export map, `export *`, `export {..} from` and the generated
//!   `*.facade.js` modules (`export const f = __arity(__impl.f, ..)`).
//! * Reach: within a file, every top-level declaration reached code references, transitively; and ACROSS files, every
//!   name a reached declaration imports from another runtime file (`math.js:pow` -> `operators.js:__crmPow`). The
//!   `__crm("<f>")` literals of the reached declarations, and of the module's own text (the inline runtime), are
//!   the routines the module needs.
//! * A KEYED TABLE (`const T = { __add__: .., __pow__: .. }`, every key dunder-shaped) is indexed by a name that
//!   reaches the lookup as a literal (`T[name]`, `name` = `"__add__"` at the operator's call site): an entry is
//!   reached when the table is reached AND reached code spells its key. A dunder name built at run time
//!   (`` `__${n}__` ``) would defeat this; `no_indexed_file_builds_a_dunder_name` asserts no indexed file does.
//! * Every `__crm` token in reached code (or an import alias of it) must be the call `__crm(<string literal>)`;
//!   any other form (`__crm("ta" + "n")`, `__crm(x)`, `__crm` as a value) is refused at compile time, so a
//!   computed routine name cannot hide from the check. A property the program names `__crm` (`a.__crm`,
//!   `{ __crm: 1 }`) is not that helper (`crm_property_names`).
//!
//! Not followed per compilation: the load-time code of the RUNTIME files (evaluated before the module body in
//! every program that imports them), and the leaf files (over 64 KiB, no `__crm`, no forwarding: `runtime.js`).
//! The runtime package is the same embedded bytes for every module, so its load-time code is judged once, by
//! `crm_sites_reached_at_load` (a hard test, every file, leaves included): from each statement that does not only
//! define a function, what it RUNS (initializers, invoked function expressions, class static blocks and fields,
//! constructions, and the callees of all of these, into their bodies, through files) must reach no routine.
//! Following a load-time statement's REFERENCES instead (`__pyRegisterSlot(.., pyPow)`) would reach every
//! routine. What no static pass sees (a getter read at load, a callback a load-time call invokes) is caught by
//! LOADING every runtime copy and the emitted modules of a program corpus with the unreached routines unlinked
//! (`crates/pyths_cli/tests/crm_load_gate.rs`): a `crm-unlinked` at load is RED. A `__crm` site reached only at
//! run time stays covered by the `crm-unlinked` refusal in `operators.js:__crm` (loud, never a host value;
//! known-limitations D11). The keyed-table deferral is sound because no runtime file calls `__crm` outside a
//! function definition (`crm_sites_outside_function_declarations`, a hard test with planted controls).

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, Mutex, OnceLock};

use crate::crm_deps::CRM_ROUTINES;
use crate::obj_key_sink::{js_tokenize, JsTok};

type Toks = [(JsTok, usize)];

/// The routine-link specifier prefix (`crm_deps::link_specifier`).
pub const CRM_LINK_PREFIX: &str = "pyths-runtime/crm/";

/// A file larger than this that never spells `__crm` is a leaf of the index: it holds no routine call and no
/// forwarding to one (asserted for every such package file by `big_files_without_crm_do_not_forward`), so it is
/// not tokenized (it would be about 1 MB per compilation for `runtime.js`).
const LEAF_BYTES: usize = 64 * 1024;

/// One top-level statement of a runtime file, summarized for the reach.
#[derive(Default, Debug)]
struct Stmt {
    /// identifiers referenced (not after `.`, not before `.`)
    ids: Vec<String>,
    /// `X.m` reads (the object `X` is a reference too, unless `X` is a namespace import)
    members: Vec<(String, String)>,
    /// `__crm("<f>")` literals
    crm: Vec<String>,
    /// `__crm` tokens in any other shape (the text around them)
    bad: Vec<String>,
    /// dunder-shaped names it spells (`"__pow__"`, `.__pow__`): the keys of keyed tables it can select
    keys: Vec<String>,
    /// classes it constructs (`new C`): only what construction runs is followed (`FileIndex::construct`)
    news: Vec<String>,
}

impl Stmt {
    fn merge(&mut self, o: Stmt) {
        self.ids.extend(o.ids);
        self.members.extend(o.members);
        self.crm.extend(o.crm);
        self.bad.extend(o.bad);
        self.keys.extend(o.keys);
        self.news.extend(o.news);
    }
}

#[derive(Default, Debug)]
struct FileIndex {
    stmts: Vec<Stmt>,
    /// local declaration name -> statement
    decls: HashMap<String, usize>,
    /// local import binding -> (resolved package path, imported name or `*`)
    imports: HashMap<String, (String, String)>,
    /// exported name -> (`None`, local) or (`Some(path)`, name) for `export {..} from`
    exports: HashMap<String, (Option<String>, String)>,
    stars: Vec<String>,
    /// statements executed at load time that are not declarations
    load: Vec<usize>,
    /// per statement: it is a function declaration (its body runs only when called)
    is_fn: Vec<bool>,
    /// per statement: the hash of its tokens (a leading `export` dropped), to recognise a copy of it
    hashes: Vec<u64>,
    /// per statement: its token range (`export` included)
    ranges: Vec<(usize, usize)>,
    /// keyed tables: statement -> its entries (key, index into `entries`)
    tables: HashMap<usize, Vec<(String, usize)>>,
    /// the value of each keyed-table entry
    entries: Vec<Stmt>,
    /// per statement: what it RUNS when the file is evaluated (`eager_summary`); empty for a statement that only
    /// defines a function
    eager: Vec<Stmt>,
    /// per class statement: what `new C` runs (its heritage, field initializers, static parts and its
    /// constructor's body; never its other methods)
    construct: HashMap<usize, Stmt>,
    /// per statement that only defines a function: what CALLING it runs (its body, minus nested functions that
    /// are not invoked there)
    call: HashMap<usize, Stmt>,
    /// per class or object-literal statement: what calling each of its function-valued members runs (a method,
    /// static or not, an accessor, or a `key: function / arrow` property)
    member_call: HashMap<(usize, String), Stmt>,
}

/// `__add__`, `__pow__`, ...: the key shape of the runtime's operator dispatch tables and class slots.
fn is_dunder(n: &str) -> bool {
    n.len() > 4
        && n.starts_with("__")
        && n.ends_with("__")
        && n.bytes().all(|c| c == b'_' || c.is_ascii_alphanumeric())
}

/// A KEYED TABLE `const X = { __k__: <value>, ... };` (every key dunder-shaped, no spread, no computed key): the
/// entries' value ranges. Its entries are selected by a key that flows to the lookup as a literal
/// (`__PY_BOX_BINOPS[name]`, `name` = `"__add__"` from the operator's call site), so an entry is reached only
/// when the table is reached AND its key is spelled by reached code.
fn keyed_table(t: &Toks, a: usize, b: usize) -> Option<Vec<(String, usize, usize)>> {
    if ident(t.get(a)) != Some("const") || ident(t.get(a + 1)).is_none() || !is_p(t.get(a + 2), "=")
    {
        return None;
    }
    if !is_p(t.get(a + 3), "{") {
        return None;
    }
    let mut end = b;
    if is_p(t.get(end - 1), ";") {
        end -= 1;
    }
    if !is_p(t.get(end - 1), "}") || end - 1 <= a + 3 {
        return None;
    }
    let (open, close) = (a + 3, end - 1);
    let mut out = Vec::new();
    let mut k = open + 1;
    while k < close {
        let key = match t.get(k) {
            Some((JsTok::Ident(n), _)) | Some((JsTok::Str(n), _)) if is_dunder(n) => n.clone(),
            _ => return None,
        };
        if !is_p(t.get(k + 1), ":") {
            return None;
        }
        let v0 = k + 2;
        let mut d = 0i64;
        let mut j = v0;
        while j < close {
            match &t[j].0 {
                JsTok::Punct("{" | "(" | "[") | JsTok::TplHead => d += 1,
                JsTok::Punct("}" | ")" | "]") | JsTok::TplTail => d -= 1,
                JsTok::Punct(",") if d == 0 => break,
                _ => {}
            }
            j += 1;
        }
        if d != 0 || j == v0 {
            return None;
        }
        out.push((key, v0, j));
        k = j + 1;
    }
    if out.is_empty() {
        None
    } else {
        Some(out)
    }
}

fn package_files() -> &'static HashMap<&'static str, &'static str> {
    static F: OnceLock<HashMap<&'static str, &'static str>> = OnceLock::new();
    F.get_or_init(|| {
        pyths_runtime::runtime_package_files()
            .iter()
            .copied()
            .collect()
    })
}

fn export_map() -> &'static Vec<(String, String)> {
    static M: OnceLock<Vec<(String, String)>> = OnceLock::new();
    M.get_or_init(|| {
        let pkg: serde_json::Value = serde_json::from_str(package_files()["package.json"])
            .expect("the runtime package.json parses");
        pkg["exports"]
            .as_object()
            .expect("an exports map")
            .iter()
            .filter_map(|(k, v)| {
                Some((k.clone(), v.as_str()?.trim_start_matches("./").to_string()))
            })
            .collect()
    })
}

/// The package path a specifier names, from file `from` (a package path) or from the compiled module (`None`).
fn resolve_spec(from: Option<&str>, spec: &str) -> Option<String> {
    if let Some(sub) = spec.strip_prefix(crate::package_imports::RUNTIME_PACKAGE) {
        let key = format!(".{sub}");
        for (k, v) in export_map() {
            if *k == key {
                return Some(v.clone());
            }
            if let Some(pre) = k.strip_suffix('*') {
                if let Some(rest) = key.strip_prefix(pre) {
                    return Some(v.replace('*', rest));
                }
            }
        }
        return None;
    }
    let from = from?;
    if !spec.starts_with('.') {
        return None;
    }
    let mut parts: Vec<&str> = from.split('/').collect();
    parts.pop();
    for seg in spec.split('/') {
        match seg {
            "." | "" => {}
            ".." => {
                parts.pop();
            }
            s => parts.push(s),
        }
    }
    Some(parts.join("/"))
}

fn is_p(t: Option<&(JsTok, usize)>, p: &str) -> bool {
    matches!(t, Some((JsTok::Punct(x), _)) if *x == p)
}

fn ident(t: Option<&(JsTok, usize)>) -> Option<&str> {
    match t {
        Some((JsTok::Ident(n), _)) => Some(n.as_str()),
        _ => None,
    }
}

const STMT_START: &[&str] = &[
    "function", "class", "const", "let", "var", "export", "import", "async",
];

/// The end (exclusive) of the top-level statement starting at `i`.
fn stmt_end(t: &Toks, i: usize) -> usize {
    let mut kw = ident(t.get(i));
    if kw == Some("export") {
        kw = ident(t.get(i + 1));
        if kw == Some("default") {
            kw = ident(t.get(i + 2));
        }
    }
    let fn_like = matches!(kw, Some("function" | "class" | "async"));
    let mut d: i64 = 0;
    let mut j = i;
    while j < t.len() {
        match &t[j].0 {
            JsTok::Punct("{" | "(" | "[") | JsTok::TplHead => d += 1,
            JsTok::Punct("}" | ")" | "]") | JsTok::TplTail => {
                d -= 1;
                if d == 0 {
                    let closes_fn = fn_like && is_p(t.get(j), "}");
                    let next_starts =
                        matches!(ident(t.get(j + 1)), Some(k) if STMT_START.contains(&k));
                    if closes_fn || next_starts {
                        return j + 1;
                    }
                }
            }
            JsTok::Punct(";") if d == 0 => return j + 1,
            _ => {}
        }
        j += 1;
    }
    t.len()
}

/// The text around token `k` (for a refusal message).
fn around(t: &Toks, k: usize) -> String {
    t[k..t.len().min(k + 6)]
        .iter()
        .map(|(x, _)| match x {
            JsTok::Ident(n) => n.clone(),
            JsTok::Str(s) => format!("{s:?}"),
            JsTok::Punct(p) => p.to_string(),
            _ => "…".to_string(),
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// `__crm` sites of `t[a..b]`: the literal routine of each well-formed call, and every other shape.
fn crm_sites(
    t: &Toks,
    a: usize,
    b: usize,
    aliases: &[String],
    exempt: &BTreeSet<usize>,
    crm: &mut Vec<String>,
    bad: &mut Vec<String>,
) {
    for k in a..b {
        let Some(n) = ident(t.get(k)) else { continue };
        if exempt.contains(&k) || (n != "__crm" && !aliases.iter().any(|x| x == n)) {
            continue;
        }
        if k > a && ident(t.get(k - 1)) == Some("function") {
            continue; // the definition `function __crm(name)`
        }
        if is_p(t.get(k + 1), "(") && is_p(t.get(k + 3), ")") {
            if let Some((JsTok::Str(s), _)) = t.get(k + 2) {
                crm.push(s.clone());
                continue;
            }
        }
        bad.push(around(t, k));
    }
}

/// The `__crm` tokens of the module's own text that only name a property: a member of anything but a namespace
/// import (`a.__crm`), or an object literal's key (`{ __crm: 1 }`). The program chose that name.
fn crm_property_names(t: &Toks, imports: &HashMap<String, (String, String)>) -> BTreeSet<usize> {
    let namespace = |k: usize| {
        ident(t.get(k))
            .and_then(|n| imports.get(n))
            .is_some_and(|(_, imp)| imp == "*")
    };
    (1..t.len())
        .filter(|&k| ident(t.get(k)) == Some("__crm"))
        .filter(|&k| {
            if is_p(t.get(k - 1), ".") || is_p(t.get(k - 1), "?.") {
                return k < 2 || !namespace(k - 2);
            }
            (is_p(t.get(k - 1), "{") || is_p(t.get(k - 1), ",")) && is_p(t.get(k + 1), ":")
        })
        .collect()
}

/// A class declaration's dunder-named METHODS (`__pow__(o, z) { .. }`), each (name, start, end) with `start` just
/// after the name: the class is a keyed table of them (the runtime's dispatch selects a method by a dunder name
/// that reaches it as a literal, `__pyTypeMeth(a, "__pow__")`). `None` when `t[a..b]` is not a class.
fn class_dunder_methods(t: &Toks, a: usize, b: usize) -> Option<Vec<(String, usize, usize)>> {
    if ident(t.get(a)) != Some("class") {
        return None;
    }
    let open = (a + 1..b).find(|&k| is_p(t.get(k), "{"))?;
    let mut out = Vec::new();
    let mut d = 0i64;
    let mut k = open + 1;
    while k < b {
        match &t[k].0 {
            JsTok::Punct("{" | "(" | "[") | JsTok::TplHead => d += 1,
            JsTok::Punct("}" | ")" | "]") | JsTok::TplTail => {
                if d == 0 {
                    break; // the class body's closing brace
                }
                d -= 1;
            }
            JsTok::Ident(n) | JsTok::Str(n)
                if d == 0
                    && is_dunder(n)
                    && is_p(t.get(k + 1), "(")
                    && !is_p(t.get(k - 1), ".") =>
            {
                // params `( .. )` then the body `{ .. }`
                let mut j = k + 1;
                let mut dd = 0i64;
                let mut body_seen = false;
                while j < b {
                    match &t[j].0 {
                        JsTok::Punct("{" | "(" | "[") | JsTok::TplHead => dd += 1,
                        JsTok::Punct("}" | ")" | "]") | JsTok::TplTail => {
                            dd -= 1;
                            if dd == 0 && is_p(t.get(j), "}") {
                                body_seen = true;
                                break;
                            }
                        }
                        _ => {}
                    }
                    j += 1;
                }
                if !body_seen {
                    return None;
                }
                out.push((n.clone(), k + 1, j + 1));
                k = j + 1;
                continue;
            }
            _ => {}
        }
        k += 1;
    }
    Some(out)
}

fn summarize(t: &Toks, a: usize, b: usize, aliases: &[String], exempt: &BTreeSet<usize>) -> Stmt {
    let mut s = Stmt::default();
    for k in a..b {
        if let Some((JsTok::Ident(n), _)) | Some((JsTok::Str(n), _)) = t.get(k) {
            if is_dunder(n) {
                s.keys.push(n.clone());
            }
        }
        let Some(n) = ident(t.get(k)) else { continue };
        if exempt.contains(&k) {
            continue;
        }
        let after_dot = k > a && (is_p(t.get(k - 1), ".") || is_p(t.get(k - 1), "?."));
        if after_dot {
            continue;
        }
        // an object-literal key (`{ log: .., log2: .. }`) names a property, not the declaration `log2`
        if k > a && (is_p(t.get(k - 1), "{") || is_p(t.get(k - 1), ",")) && is_p(t.get(k + 1), ":")
        {
            continue;
        }
        if is_p(t.get(k + 1), ".") || is_p(t.get(k + 1), "?.") {
            if let Some(m) = ident(t.get(k + 2)) {
                s.members.push((n.to_string(), m.to_string()));
                continue;
            }
        }
        s.ids.push(n.to_string());
    }
    crm_sites(t, a, b, aliases, exempt, &mut s.crm, &mut s.bad);
    s
}

/// The bindings of an import / export clause `t[a..b]` (`{ x as y, z }`, `* as ns`, `d`): (imported, local).
pub(crate) fn clause_bindings(t: &Toks, a: usize, b: usize) -> Vec<(String, String)> {
    let mut out = Vec::new();
    let mut k = a;
    while k < b {
        if is_p(t.get(k), "*") {
            if ident(t.get(k + 1)) == Some("as") {
                if let Some(l) = ident(t.get(k + 2)) {
                    out.push(("*".to_string(), l.to_string()));
                }
                k += 3;
            } else {
                // `export * from`: re-exports, binds no local name
                k += 1;
            }
            continue;
        }
        if is_p(t.get(k), "{") {
            k += 1;
            while k < b && !is_p(t.get(k), "}") {
                let name = match t.get(k) {
                    Some((JsTok::Ident(n), _)) | Some((JsTok::Str(n), _)) => n.clone(),
                    _ => {
                        k += 1;
                        continue;
                    }
                };
                if ident(t.get(k + 1)) == Some("as") {
                    if let Some(l) = ident(t.get(k + 2)) {
                        out.push((name, l.to_string()));
                    }
                    k += 3;
                } else {
                    out.push((name.clone(), name));
                    k += 1;
                }
                if is_p(t.get(k), ",") {
                    k += 1;
                }
            }
            k += 1;
            continue;
        }
        if let Some(n) = ident(t.get(k)) {
            if !matches!(n, "from" | "as" | "type") {
                out.push(("default".to_string(), n.to_string()));
            }
        }
        k += 1;
    }
    out
}

/// The specifier of the import/export statement `t[a..b]`: the string after `from`, or the bare `import "s"`.
fn stmt_spec(t: &Toks, a: usize, b: usize) -> Option<(usize, String)> {
    if let Some((JsTok::Str(s), _)) = t.get(a + 1) {
        return Some((a + 1, s.clone()));
    }
    (a..b).find_map(|k| match (ident(t.get(k)), t.get(k + 1)) {
        (Some("from"), Some((JsTok::Str(s), _))) => Some((k, s.clone())),
        _ => None,
    })
}

fn declared_names(t: &Toks, a: usize, b: usize) -> Vec<String> {
    let mut k = a;
    if ident(t.get(k)) == Some("async") {
        k += 1;
    }
    match ident(t.get(k)) {
        Some("function") => {
            let k = if is_p(t.get(k + 1), "*") {
                k + 2
            } else {
                k + 1
            };
            ident(t.get(k))
                .map(|n| vec![n.to_string()])
                .unwrap_or_default()
        }
        Some("class") => ident(t.get(k + 1))
            .map(|n| vec![n.to_string()])
            .unwrap_or_default(),
        Some("const" | "let" | "var") => {
            // the binding names: before each depth-0 `=`, and inside a destructuring pattern
            let mut names = Vec::new();
            let mut d = 0i64;
            let mut expect = true;
            for j in k + 1..b {
                match &t[j].0 {
                    JsTok::Punct("{" | "(" | "[") | JsTok::TplHead => d += 1,
                    JsTok::Punct("}" | ")" | "]") | JsTok::TplTail => d -= 1,
                    JsTok::Punct(",") if d == 0 => expect = true,
                    JsTok::Punct("=") if d == 0 => expect = false,
                    JsTok::Ident(n) if expect && (d == 0 || !is_p(t.get(j + 1), ":")) => {
                        names.push(n.clone());
                        if d == 0 {
                            expect = false;
                        }
                    }
                    _ => {}
                }
            }
            names
        }
        _ => Vec::new(),
    }
}

/// The hash of the token sequence `t[a..b]` (the inline runtime drops comments and `export`; tokens ignore both).
fn stmt_hash(t: &Toks, a: usize, b: usize) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    for (tok, _) in &t[a..b] {
        match tok {
            JsTok::Ident(n) => (0u8, n.as_str()).hash(&mut h),
            JsTok::Str(n) => (1u8, n.as_str()).hash(&mut h),
            JsTok::Punct(p) => (2u8, *p).hash(&mut h),
            JsTok::Num => 3u8.hash(&mut h),
            JsTok::Regex => 4u8.hash(&mut h),
            JsTok::TplFull => 5u8.hash(&mut h),
            JsTok::TplHead => 6u8.hash(&mut h),
            JsTok::TplMid => 7u8.hash(&mut h),
            JsTok::TplTail => 8u8.hash(&mut h),
        }
    }
    h.finish()
}

/// The top-level statements of the files the root entry re-exports (`export *`: the files the inline runtime
/// copies its helpers from), by token hash: hash -> (file, a load-time statement?). Built on first use (inline
/// modules only: a package-mode module declares no copy).
fn runtime_copies() -> &'static HashMap<u64, (String, bool)> {
    static C: OnceLock<HashMap<u64, (String, bool)>> = OnceLock::new();
    C.get_or_init(|| {
        let mut m = HashMap::new();
        let Some(root) = index(ROOT_ENTRY) else {
            return m;
        };
        for p in &root.stars {
            let Some(text) = package_files().get(p.as_str()) else {
                continue;
            };
            let f = build_index(p, text);
            for (i, h) in f.hashes.iter().enumerate() {
                m.entry(*h).or_insert((p.clone(), f.load.contains(&i)));
            }
        }
        m
    })
}

fn build_index(path: &str, text: &str) -> FileIndex {
    let toks = js_tokenize(text).unwrap_or_else(|why| {
        panic!("internal compiler error: the runtime package file {path} {why}; the crm reach cannot judge it")
    });
    build_index_toks(path, &toks, &BTreeSet::new())
}

/// Module variables (and `X.y` paths) that only ALIAS namespace imports. `global m; import math as m` emits
/// `let m = __UNBOUND; .. m = $pyimp_m_0; .. __pyChkGlobal(m, "m").floor(..)`; a function-local import
/// `let math = $pyimp_math_0;`; `import pyths.math` emits `let pyths = {}; pyths.math = $ns;` read as
/// `$cr = pyths.math, $cm = $cr.sin`. A path `P` is an alias when every occurrence of its head is: a declaration
/// (`let` / `var` / `const` X), a store `P = N;` of a namespace import `N`, or a read of a member of `P`
/// (`P.f`, `__pyChkGlobal(X, "X").f`, `$cr = P, $cm = $cr.f`). The `N` of those stores is then not an escape
/// (exempt tokens), and each read `f` is an entry of every `N` stored in `P` (the collector's `m.<f>` rule; one
/// name bound to two namespaces in two scopes enters `f` in both, a superset). Any other occurrence (passed,
/// returned, exported, re-stored, a computed read) leaves the path out, so its `N` escapes as before.
fn namespace_aliases(
    t: &Toks,
    skip: &[(usize, usize)],
) -> (BTreeSet<usize>, Vec<(String, String)>) {
    let mut ns: BTreeSet<&str> = BTreeSet::new();
    for k in 0..t.len() {
        if ident(t.get(k)) == Some("import")
            && is_p(t.get(k + 1), "*")
            && ident(t.get(k + 2)) == Some("as")
        {
            if let Some(n) = ident(t.get(k + 3)) {
                ns.insert(n);
            }
        }
    }
    let mut exempt = BTreeSet::new();
    let mut entries = Vec::new();
    if ns.is_empty() {
        return (exempt, entries);
    }
    let after_dot = |k: usize| k > 0 && (is_p(t.get(k - 1), ".") || is_p(t.get(k - 1), "?."));
    // the inline runtime's statements (copies of runtime statements, judged in their own files) bind their own
    // locals: they are not uses of the module's variable
    let skipped = |k: usize| skip.iter().any(|&(a, b)| a <= k && k < b);
    // the property chain `.y.z` after the head at `k`, and the index after it
    let chain = |k: usize| {
        let (mut c, mut q) = (Vec::new(), k + 1);
        while let (true, Some(y)) = (is_p(t.get(q), "."), ident(t.get(q + 1))) {
            c.push(y);
            q += 2;
        }
        (c, q)
    };
    // candidate paths: (head, properties) from each store `X = N;` / `X.y.z = N;` (`import pyths.stdlib.math`
    // grafts at any depth)
    let mut cands: BTreeSet<(&str, Vec<&str>)> = BTreeSet::new();
    for k in 0..t.len() {
        let Some(x) = ident(t.get(k)) else { continue };
        if after_dot(k) || skipped(k) {
            continue;
        }
        let (props, q) = chain(k);
        if is_p(t.get(q), "=")
            && ident(t.get(q + 1)).is_some_and(|n| ns.contains(n))
            && is_p(t.get(q + 2), ";")
        {
            cands.insert((x, props));
        }
    }
    'cand: for (x, path) in cands {
        let mut targets: BTreeSet<&str> = BTreeSet::new();
        let mut ex = Vec::new();
        let mut members = Vec::new();
        for k in 0..t.len() {
            if ident(t.get(k)) != Some(x) || after_dot(k) || skipped(k) {
                continue;
            }
            let decl = k > 0 && matches!(ident(t.get(k - 1)), Some("let" | "var" | "const"));
            let (c, cq) = chain(k);
            if !c.starts_with(&path) {
                if c.iter().zip(&path).any(|(a, b)| a != b) {
                    continue; // another path under the head (`pyths.json = N2;`): a different property
                }
                // a strict prefix: the head object's declaration, or the graft's own `X.p = {};`
                let graft = !c.is_empty()
                    && is_p(t.get(cq), "=")
                    && is_p(t.get(cq + 1), "{")
                    && is_p(t.get(cq + 2), "}")
                    && is_p(t.get(cq + 3), ";");
                if decl || graft {
                    continue;
                }
                continue 'cand;
            }
            // the end of the path at this occurrence
            let q = k + 1 + 2 * path.len();
            let prop = path.last();
            // a store `P = N;` (also the initializer of its declaration)
            if is_p(t.get(q), "=") && is_p(t.get(q + 2), ";") {
                if let Some(n) = ident(t.get(q + 1)).filter(|n| ns.contains(n)) {
                    targets.insert(n);
                    ex.push(q + 1);
                    continue;
                }
            }
            if decl {
                continue; // a declaration (of this name, possibly another binding in another scope)
            }
            // `P.f`
            if is_p(t.get(q), ".") {
                if let Some(m) = ident(t.get(q + 1)) {
                    members.push(m.to_string());
                    continue;
                }
            }
            // `__pyChkGlobal(X, "X").f`
            if prop.is_none()
                && k >= 2
                && is_p(t.get(k - 1), "(")
                && ident(t.get(k - 2)) == Some("__pyChkGlobal")
                && is_p(t.get(k + 1), ",")
                && matches!(t.get(k + 2), Some((JsTok::Str(_), _)))
                && is_p(t.get(k + 3), ")")
                && is_p(t.get(k + 4), ".")
            {
                if let Some(m) = ident(t.get(k + 5)) {
                    members.push(m.to_string());
                    continue;
                }
            }
            // the call temporaries `T = P, U = T.f`
            if k >= 2 && is_p(t.get(k - 1), "=") && is_p(t.get(q), ",") {
                if let (Some(tv), Some(tv2)) = (ident(t.get(k - 2)), ident(t.get(q + 3))) {
                    if ident(t.get(q + 1)).is_some()
                        && is_p(t.get(q + 2), "=")
                        && tv == tv2
                        && is_p(t.get(q + 4), ".")
                    {
                        if let Some(m) = ident(t.get(q + 5)) {
                            members.push(m.to_string());
                            continue;
                        }
                    }
                }
            }
            continue 'cand; // any other use: the namespace escapes through the path
        }
        exempt.extend(ex);
        for n in &targets {
            entries.extend(members.iter().map(|m| (n.to_string(), m.clone())));
        }
    }
    (exempt, entries)
}

/// The `pyPow` tokens of the module's exact integer powers: `pyPow(<digits>, <digits>)`, two decimal integer
/// literals and no float context. `pyPow` takes its exact int arm for them (`__intBin`, never `__crmPow`), the
/// collector's `<int literal> ** <int literal>` exemption (`crm_deps`); any other `pyPow` use is a reference.
fn exact_int_pows(js: &str, t: &Toks) -> BTreeSet<usize> {
    let mut cand = Vec::new();
    for k in 0..t.len() {
        if ident(t.get(k)) == Some("pyPow")
            && !(k > 0 && (is_p(t.get(k - 1), ".") || is_p(t.get(k - 1), "?.")))
            && is_p(t.get(k + 1), "(")
            && matches!(t.get(k + 2), Some((JsTok::Num, _)))
            && is_p(t.get(k + 3), ",")
            && matches!(t.get(k + 4), Some((JsTok::Num, _)))
            && is_p(t.get(k + 5), ")")
        {
            cand.push(k);
        }
    }
    if cand.is_empty() {
        return BTreeSet::new();
    }
    // token positions are char indices: map the literal tokens' spans to text in one pass
    let mut want: Vec<usize> = Vec::new();
    for &k in &cand {
        for j in [k + 2, k + 3, k + 4, k + 5] {
            want.push(t[j].1);
        }
    }
    want.sort_unstable();
    want.dedup();
    let mut byte_at: HashMap<usize, usize> = HashMap::new();
    let mut w = 0;
    for (ci, (bi, _)) in js.char_indices().enumerate() {
        while w < want.len() && want[w] == ci {
            byte_at.insert(ci, bi);
            w += 1;
        }
        if w == want.len() {
            break;
        }
    }
    let lit = |j: usize| -> bool {
        let (Some(&a), Some(&b)) = (byte_at.get(&t[j].1), byte_at.get(&t[j + 1].1)) else {
            return false;
        };
        let x = js[a..b].trim();
        let x = x.strip_suffix('n').unwrap_or(x);
        !x.is_empty() && x.bytes().all(|c| c.is_ascii_digit())
    };
    cand.into_iter()
        .filter(|&k| lit(k + 2) && lit(k + 4))
        .collect()
}

/// The pseudo path of the compiled module itself in the reach (its relative imports resolve to nothing).
const MODULE: &str = "<module>";

/// The package's root entry (`exports["."]`), whose exports the inline runtime's helpers copy.
const ROOT_ENTRY: &str = "src/index.js";

/// Whether the statement `[a, b)` only DEFINES a function, so evaluating it runs none of its body: a function
/// declaration (`function f(..) {..}`, `async function`), or a single-declarator variable declaration whose whole
/// initializer is a function or arrow expression (`const f = (x) => ..;`, `const f = function (..) {..};`).
fn defines_only_a_function(t: &Toks, a: usize, b: usize) -> bool {
    let fn_kw = |i: usize| {
        ident(t.get(i)) == Some("function")
            || (ident(t.get(i)) == Some("async") && ident(t.get(i + 1)) == Some("function"))
    };
    if fn_kw(a) {
        // a declaration: `stmt_end` ends it at the body's closing brace
        return true;
    }
    if !matches!(ident(t.get(a)), Some("const" | "let" | "var"))
        || ident(t.get(a + 1)).is_none()
        || !is_p(t.get(a + 2), "=")
    {
        return false;
    }
    let mut i = a + 3;
    if ident(t.get(i)) == Some("async")
        && !is_p(t.get(i + 1), "(")
        && ident(t.get(i + 1)) != Some("function")
    {
        i += 1; // `async x => ..`
    } else if ident(t.get(i)) == Some("async") && is_p(t.get(i + 1), "(") {
        i += 1; // `async (..) => ..`
    }
    // the head: `function ..`, `(params) =>` or `x =>`
    let arrow_at = if fn_kw(i) {
        None
    } else if is_p(t.get(i), "(") {
        let mut d = 0i64;
        let mut j = i;
        while j < b {
            match &t[j].0 {
                JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => d += 1,
                JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => {
                    d -= 1;
                    if d == 0 {
                        break;
                    }
                }
                _ => {}
            }
            j += 1;
        }
        if !is_p(t.get(j + 1), "=>") {
            return false;
        }
        Some(j + 1)
    } else if ident(t.get(i)).is_some() && is_p(t.get(i + 1), "=>") {
        Some(i + 1)
    } else {
        return false;
    };
    // the function's body must END the statement: `function () {..}()` or `function () {..}.call(..)` is an
    // invoked function expression, whose body runs when the statement is evaluated
    let body_open = match arrow_at {
        Some(ar) => Some(ar + 1).filter(|&o| is_p(t.get(o), "{")),
        None => {
            let po = (i..b).find(|&j| is_p(t.get(j), "("));
            po.and_then(|po| close_of(t, po, b))
                .map(|pc| pc + 1)
                .filter(|&o| is_p(t.get(o), "{"))
        }
    };
    if arrow_at.is_none() && body_open.is_none() {
        return false;
    }
    if let Some(o) = body_open {
        let Some(c) = close_of(t, o, b) else {
            return false;
        };
        if !t[c + 1..b]
            .iter()
            .all(|(x, _)| matches!(x, JsTok::Punct(";")))
        {
            return false;
        }
    }
    // one declarator: no `,` at depth 0 after the head, up to the statement's end
    let mut d = 0i64;
    for (tok, _) in &t[i..b] {
        match tok {
            JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => d += 1,
            JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => d -= 1,
            JsTok::Punct(",") if d == 0 => return false,
            _ => {}
        }
    }
    true
}

/// The index of the bracket that closes the one opened at `open` (`(`, `[`, `{` or a template head), before `b`.
fn close_of(t: &Toks, open: usize, b: usize) -> Option<usize> {
    let mut d = 0i64;
    for (j, tok) in t.iter().enumerate().take(b).skip(open) {
        match &tok.0 {
            JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => d += 1,
            JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => {
                d -= 1;
                if d == 0 {
                    return Some(j);
                }
            }
            _ => {}
        }
    }
    None
}

/// Keywords that take a parenthesized head and a block (`if (..) {`): the block runs with the statement.
const BLOCK_HEADS: &[&str] = &[
    "if", "for", "while", "switch", "catch", "with", "await", "function", "return", "typeof",
    "void", "delete", "in", "of", "new", "yield", "case",
];

/// Whether the function whose text ends just before `after` (a body's closing brace, or the end of an arrow's
/// expression body) is INVOKED where it stands: `f..()`, `(f..)()`, `f...call(..)` / `.apply(..)`,
/// `(f..).call(..)`, or a tagged template.
fn invoked_at(t: &Toks, after: usize) -> bool {
    let mut j = after;
    if is_p(t.get(j), ")") {
        j += 1; // the closing parenthesis of a wrapped function expression
    }
    if is_p(t.get(j), "(") || is_p(t.get(j), "?.") && is_p(t.get(j + 1), "(") {
        return true;
    }
    if matches!(t.get(j), Some((JsTok::TplFull | JsTok::TplHead, _))) {
        return true;
    }
    (is_p(t.get(j), ".") || is_p(t.get(j), "?."))
        && matches!(ident(t.get(j + 1)), Some("call" | "apply"))
        && is_p(t.get(j + 2), "(")
}

/// The token ranges of `t[a..b]` that do NOT run when the statement is evaluated: each function expression,
/// function declaration, arrow function and method (object or class) that is not invoked where it stands,
/// parameters included (a default parameter runs at the call). What remains (initializers, an invoked function
/// expression's body, a class's static blocks, field initializers, computed keys and heritage, a call's
/// arguments) is the code that runs at load. Over-approximates: an instance field initializer is kept.
fn lazy_ranges(t: &Toks, a: usize, b: usize, keep_ctor: bool) -> Vec<(usize, usize)> {
    let mut out: Vec<(usize, usize)> = Vec::new();
    // class expressions constructed where they stand (`new class {..}`, `new (class {..})(..)`): their
    // constructor runs
    let mut ctor_runs: Vec<(usize, usize)> = Vec::new();
    let mut k = a;
    while k < b {
        if ident(t.get(k)) == Some("class")
            && k > a
            && (ident(t.get(k - 1)) == Some("new")
                || (is_p(t.get(k - 1), "(") && k > a + 1 && ident(t.get(k - 2)) == Some("new")))
        {
            if let Some(o) = (k + 1..b).find(|&j| is_p(t.get(j), "{")) {
                if let Some(c) = close_of(t, o, b) {
                    ctor_runs.push((o, c));
                }
            }
        }
        // `function [*] [name] ( .. ) { .. }`
        if ident(t.get(k)) == Some("function") && !(k > a && is_p(t.get(k - 1), ".")) {
            let Some(po) = (k + 1..b).find(|&j| is_p(t.get(j), "(")) else {
                break;
            };
            let Some(pc) = close_of(t, po, b) else { break };
            if !is_p(t.get(pc + 1), "{") {
                k = pc + 1;
                continue;
            }
            let Some(bc) = close_of(t, pc + 1, b) else {
                break;
            };
            if !invoked_at(t, bc + 1) {
                out.push((k, bc + 1));
                k = bc + 1;
            } else {
                k = pc + 2; // the invoked body runs: scan it
            }
            continue;
        }
        // `( .. ) => body` / `x => body`
        if is_p(t.get(k), "=>") {
            let start = if is_p(t.get(k - 1), ")") {
                // the parameter list's opening parenthesis
                let mut d = 0i64;
                let mut s = k - 1;
                loop {
                    match &t[s].0 {
                        JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => d += 1,
                        JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => {
                            d -= 1;
                            if d == 0 {
                                break;
                            }
                        }
                        _ => {}
                    }
                    if s == a {
                        break;
                    }
                    s -= 1;
                }
                s
            } else {
                k - 1
            };
            let start = if start > a && ident(t.get(start - 1)) == Some("async") {
                start - 1
            } else {
                start
            };
            let end = if is_p(t.get(k + 1), "{") {
                match close_of(t, k + 1, b) {
                    Some(c) => c + 1,
                    None => b,
                }
            } else {
                // an expression body: up to a `,` / `;` at its depth, or the closer of an enclosing bracket
                let mut d = 0i64;
                let mut j = k + 1;
                while j < b {
                    match &t[j].0 {
                        JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => d += 1,
                        JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => {
                            if d == 0 {
                                break;
                            }
                            d -= 1;
                        }
                        JsTok::Punct("," | ";") if d == 0 => break,
                        _ => {}
                    }
                    j += 1;
                }
                j
            };
            // drop a lazy range already recorded inside the parameters (`(a = function(){}) => ..`)
            out.retain(|&(s, _)| s < start);
            if !invoked_at(t, end) {
                out.push((start, end));
                k = end;
            } else {
                k += 1;
            }
            continue;
        }
        // a method: `name ( .. ) { .. }` (object literal or class body; `get` / `set` / `static` / `async`
        // prefixes and computed keys `[..]` precede the parameters)
        let key_like = match t.get(k) {
            Some((JsTok::Ident(n), _)) => {
                !(BLOCK_HEADS.contains(&n.as_str()) || k > a && is_p(t.get(k - 1), "."))
            }
            Some((JsTok::Str(_) | JsTok::Num, _)) => true,
            Some((JsTok::Punct("]"), _)) => true,
            _ => false,
        };
        let ctor = ident(t.get(k)) == Some("constructor")
            && (keep_ctor || ctor_runs.iter().any(|&(o, c)| o < k && k < c));
        if key_like && !ctor && is_p(t.get(k + 1), "(") {
            if let Some(pc) = close_of(t, k + 1, b) {
                if is_p(t.get(pc + 1), "{") {
                    if let Some(bc) = close_of(t, pc + 1, b) {
                        // a name key is not evaluated; a computed key `[..]` is (at definition)
                        let from = if is_p(t.get(k), "]") { k + 1 } else { k };
                        out.push((from, bc + 1));
                        k = bc + 1;
                        continue;
                    }
                }
            }
        }
        k += 1;
    }
    out
}

/// What the statement `t[a..b]` RUNS when it is evaluated (a load-time statement of a runtime file): the
/// `__crm` sites outside its lazy ranges, and its CALLEES there (`f(..)`, `f?.(..)`, `new F`,
/// `` f`..` ``, `X.m(..)` -> `X` / member `m`). A name only referenced (`register(slot, pyPow)`) is not a callee:
/// following references from load-time code reaches every registered routine; a callback invoked by a callee is
/// what the load gate (`crates/pyths_cli/tests/crm_load_gate.rs`) catches.
fn eager_summary(
    t: &Toks,
    a: usize,
    b: usize,
    aliases: &[String],
    exempt: &BTreeSet<usize>,
    construct: bool,
) -> Stmt {
    let lazy = lazy_ranges(t, a, b, construct);
    let mut s = Stmt::default();
    let mut seg = a;
    let mut segments = Vec::new();
    for &(la, lb) in &lazy {
        if la > seg {
            segments.push((seg, la));
        }
        seg = seg.max(lb);
    }
    if seg < b {
        segments.push((seg, b));
    }
    let called = |j: usize| {
        is_p(t.get(j), "(")
            || (is_p(t.get(j), "?.") && is_p(t.get(j + 1), "("))
            || matches!(t.get(j), Some((JsTok::TplFull | JsTok::TplHead, _)))
    };
    // no keys: a dunder name in load-time code is a registration's argument (`__pyRegisterSlot(C, "__pow__",
    // pyPow)`); counting it would open every keyed-table entry. A load-time dispatch BY key is what the load gate
    // (`crates/pyths_cli/tests/crm_load_gate.rs`) catches.
    for &(sa, sb) in &segments {
        for k in sa..sb {
            let Some(n) = ident(t.get(k)) else { continue };
            if exempt.contains(&k)
                || (k > a && (is_p(t.get(k - 1), ".") || is_p(t.get(k - 1), "?.")))
            {
                continue;
            }
            let newed = k > a && ident(t.get(k - 1)) == Some("new");
            // a member chain `X.m.n(..)`: the callee is X's member m
            let mut j = k + 1;
            let mut first: Option<String> = None;
            while (is_p(t.get(j), ".") || is_p(t.get(j), "?.")) && ident(t.get(j + 1)).is_some() {
                let m = ident(t.get(j + 1)).unwrap();
                match &first {
                    None => first = Some(m.to_string()),
                    // `C.prototype.m(..)`: the member called is `m`
                    Some(f0) if f0 == "prototype" => first = Some(format!("prototype.{m}")),
                    _ => {}
                }
                j += 2;
            }
            match first {
                Some(m) if called(j) || newed => s.members.push((n.to_string(), m)),
                None if newed => s.news.push(n.to_string()),
                None if called(k + 1) => s.ids.push(n.to_string()),
                _ => {}
            }
        }
        crm_sites(t, sa, sb, aliases, exempt, &mut s.crm, &mut s.bad);
    }
    s
}

/// The function-valued members of the class or object literal the statement `t[a..b]` declares (`class C {..}`,
/// `const X = {..}`): (name, body start, body end) for each method (`m(..) {..}`, with `static` / `get` / `set` /
/// `async` / `*` prefixes) and each `m: function (..) {..}` / `m: (..) => ..` property at the literal's top level.
fn member_bodies(t: &Toks, a: usize, b: usize) -> Vec<(String, usize, usize)> {
    let open = if ident(t.get(a)) == Some("class") {
        (a + 1..b).find(|&k| is_p(t.get(k), "{"))
    } else if matches!(ident(t.get(a)), Some("const" | "let" | "var"))
        && ident(t.get(a + 1)).is_some()
        && is_p(t.get(a + 2), "=")
        && is_p(t.get(a + 3), "{")
    {
        Some(a + 3)
    } else {
        None
    };
    let Some(open) = open else { return Vec::new() };
    let Some(close) = close_of(t, open, b) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    let mut k = open + 1;
    while k < close {
        let name = match t.get(k) {
            Some((JsTok::Ident(n) | JsTok::Str(n), _)) => Some(n.clone()),
            _ => None,
        };
        if let Some(n) = name {
            // `n(..) {..}`
            if is_p(t.get(k + 1), "(") {
                if let Some(pc) = close_of(t, k + 1, close) {
                    if is_p(t.get(pc + 1), "{") {
                        if let Some(bc) = close_of(t, pc + 1, close) {
                            out.push((n, pc + 2, bc));
                            k = bc + 1;
                            continue;
                        }
                    }
                }
            }
            // `n: function (..) {..}` / `n: (..) => ..` / `n: x => ..`
            if is_p(t.get(k + 1), ":") {
                let v = k + 2;
                let end = {
                    let mut d = 0i64;
                    let mut j = v;
                    while j < close {
                        match &t[j].0 {
                            JsTok::Punct("(" | "[" | "{") | JsTok::TplHead => d += 1,
                            JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => d -= 1,
                            JsTok::Punct(",") if d == 0 => break,
                            _ => {}
                        }
                        j += 1;
                    }
                    j
                };
                let is_fn_value = ident(t.get(v)) == Some("function")
                    || (ident(t.get(v)) == Some("async")
                        && ident(t.get(v + 1)) == Some("function"))
                    || (v..end).any(|j| is_p(t.get(j), "=>"))
                        && (is_p(t.get(v), "(") || ident(t.get(v)).is_some());
                if is_fn_value {
                    // re-use the function-statement shape: `const _ = <value>;`
                    if let Some((ba, bb)) = function_body(t, v, end) {
                        out.push((n, ba, bb));
                    }
                }
                k = end;
                continue;
            }
        }
        // skip a nested bracket (a field initializer, a computed key)
        if matches!(t.get(k), Some((JsTok::Punct("(" | "[" | "{"), _))) {
            k = close_of(t, k, close).map(|c| c + 1).unwrap_or(close);
            continue;
        }
        k += 1;
    }
    out
}

/// The body of the function the statement `t[a..b]` defines (`defines_only_a_function`): the tokens inside its
/// braces, or an arrow's expression body.
fn function_body(t: &Toks, a: usize, b: usize) -> Option<(usize, usize)> {
    if let Some(ar) = (a..b).find(|&j| is_p(t.get(j), "=>")) {
        let fk = (a..ar).find(|&j| ident(t.get(j)) == Some("function"));
        if fk.is_none() {
            return if is_p(t.get(ar + 1), "{") {
                close_of(t, ar + 1, b).map(|c| (ar + 2, c))
            } else {
                let end = (ar + 1..b)
                    .rev()
                    .find(|&j| !is_p(t.get(j), ";"))
                    .map(|j| j + 1)?;
                Some((ar + 1, end))
            };
        }
    }
    let po = (a..b).find(|&j| is_p(t.get(j), "("))?;
    let pc = close_of(t, po, b)?;
    if !is_p(t.get(pc + 1), "{") {
        return None;
    }
    close_of(t, pc + 1, b).map(|c| (pc + 2, c))
}

fn build_index_toks(path: &str, t: &Toks, exempt: &BTreeSet<usize>) -> FileIndex {
    let mut f = FileIndex::default();
    // pass 1: statement ranges, imports (aliases of `__crm` are needed before summarizing)
    let mut ranges = Vec::new();
    let mut i = 0;
    while i < t.len() {
        let j = stmt_end(t, i).max(i + 1);
        ranges.push((i, j));
        i = j;
    }
    for &(a, b) in &ranges {
        if ident(t.get(a)) == Some("import") && !is_p(t.get(a + 1), "(") && !is_p(t.get(a + 1), ".")
        {
            if let Some((sk, spec)) = stmt_spec(t, a, b) {
                let target = resolve_spec(Some(path), &spec).unwrap_or_default();
                for (imp, local) in clause_bindings(t, a + 1, sk) {
                    f.imports.insert(local, (target.clone(), imp));
                }
            }
        }
    }
    let aliases: Vec<String> = f
        .imports
        .iter()
        .filter(|(_, (_, imp))| imp == "__crm")
        .map(|(l, _)| l.clone())
        .collect();
    for &(a, b) in &ranges {
        let k0 = ident(t.get(a));
        if k0 == Some("import") && !is_p(t.get(a + 1), "(") && !is_p(t.get(a + 1), ".") {
            continue;
        }
        let mut body = a;
        let mut exported = false;
        if k0 == Some("export") {
            if is_p(t.get(a + 1), "*") {
                if let Some((_, spec)) = stmt_spec(t, a, b) {
                    if let Some(p) = resolve_spec(Some(path), &spec) {
                        f.stars.push(p);
                    }
                }
                continue;
            }
            if is_p(t.get(a + 1), "{") {
                let spec = stmt_spec(t, a, b);
                let from = spec.as_ref().and_then(|(_, s)| resolve_spec(Some(path), s));
                let end = spec.map(|(k, _)| k).unwrap_or(b);
                for (local, ex) in clause_bindings(t, a + 1, end) {
                    f.exports.insert(ex, (from.clone(), local));
                }
                continue;
            }
            body = a + 1;
            exported = true;
            if ident(t.get(body)) == Some("default") {
                body += 1;
            }
        }
        let idx = f.stmts.len();
        // the module's own statements are never split: every token of an object literal, a class (static
        // members, computed keys, heritage) or a default export is evaluated with the statement, so the whole
        // statement is one unit of the reach; the keyed-table and class-dunder deferral is a property of the
        // runtime's dispatch tables, whose entries are function references selected by key
        let split = path != MODULE;
        match keyed_table(t, body, b).filter(|_| split) {
            Some(entries) => {
                // the table itself references nothing; each entry is judged on its own when its key is reached
                f.stmts.push(Stmt::default());
                let mut rows = Vec::new();
                for (key, va, vb) in entries {
                    rows.push((key, f.entries.len()));
                    f.entries.push(summarize(t, va, vb, &aliases, exempt));
                }
                f.tables.insert(idx, rows);
            }
            None => match class_dunder_methods(t, body, b).filter(|m| split && !m.is_empty()) {
                Some(methods) => {
                    // the class minus its dunder methods; each method is judged when its name is reached
                    let mut head = Stmt::default();
                    let mut at = body;
                    let mut rows = Vec::new();
                    for (key, ma, mb) in methods {
                        let part = summarize(t, at, ma - 1, &aliases, exempt); // the method's name is not a use
                        head.merge(part);
                        rows.push((key, f.entries.len()));
                        f.entries.push(summarize(t, ma, mb, &aliases, exempt));
                        at = mb;
                    }
                    head.merge(summarize(t, at, b, &aliases, exempt));
                    f.stmts.push(head);
                    f.tables.insert(idx, rows);
                }
                None => f.stmts.push(summarize(t, body, b, &aliases, exempt)),
            },
        }
        f.ranges.push((a, b));
        f.hashes.push(stmt_hash(
            t,
            if k0 == Some("export") { a + 1 } else { a },
            b,
        ));
        let names = declared_names(t, body, b);
        let only_fn = defines_only_a_function(t, body, b);
        f.is_fn.push(only_fn);
        // what each statement RUNS (at load, when called, when constructed) is judged by the runtime's load gate
        // (`crm_sites_reached_at_load`), never per compilation
        let runs = LOAD_GATE.with(|c| c.get());
        if runs && only_fn {
            if let Some((ba, bb)) = function_body(t, body, b) {
                f.call
                    .insert(idx, eager_summary(t, ba, bb, &aliases, exempt, false));
            }
        }
        f.eager.push(if only_fn || !runs {
            Stmt::default()
        } else {
            eager_summary(t, body, b, &aliases, exempt, false)
        });
        for (m, ma, mb) in member_bodies(t, body, b).into_iter().filter(|_| runs) {
            f.member_call
                .insert((idx, m), eager_summary(t, ma, mb, &aliases, exempt, false));
        }
        if runs && ident(t.get(body)) == Some("class") {
            f.construct
                .insert(idx, eager_summary(t, body, b, &aliases, exempt, true));
        }
        if names.is_empty() {
            if exported && ident(t.get(a + 1)) == Some("default") {
                f.exports.insert("default".into(), (None, "default".into()));
                f.decls.insert("default".into(), idx);
            } else {
                f.load.push(idx);
            }
        }
        for n in names {
            if exported {
                let ex = if ident(t.get(a + 1)) == Some("default") {
                    "default".to_string()
                } else {
                    n.clone()
                };
                f.exports.insert(ex, (None, n.clone()));
            }
            f.decls.insert(n, idx);
        }
    }
    f
}

#[cfg(test)]
thread_local! {
    /// A control replaces one package file's text for the compilations on this thread (`(path, text)`).
    pub(crate) static PLANT: std::cell::RefCell<Option<(String, String)>> = const { std::cell::RefCell::new(None) };
}

thread_local! {
    /// The index of the runtime's load gate (`crm_sites_reached_at_load`): leaf files are indexed too, and each
    /// statement carries what it RUNS (`FileIndex::eager`, `call`, `member_call`, `construct`).
    static LOAD_GATE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

fn index(path: &str) -> Option<Arc<FileIndex>> {
    #[cfg(test)]
    if let Some(text) = PLANT.with(|p| {
        p.borrow()
            .as_ref()
            .filter(|(pp, _)| pp == path)
            .map(|(_, t)| t.clone())
    }) {
        return Some(Arc::new(build_index(path, &text)));
    }
    static CACHE: OnceLock<Mutex<HashMap<String, Option<Arc<FileIndex>>>>> = OnceLock::new();
    static FULL: OnceLock<Mutex<HashMap<String, Option<Arc<FileIndex>>>>> = OnceLock::new();
    let leaves = LOAD_GATE.with(|c| c.get());
    let cache = if leaves {
        FULL.get_or_init(Default::default)
    } else {
        CACHE.get_or_init(Default::default)
    };
    if let Some(hit) = cache.lock().unwrap().get(path) {
        return hit.clone();
    }
    let built = package_files().get(path).and_then(|text| {
        if !leaves && text.len() > LEAF_BYTES && !text.contains("__crm") {
            None
        } else {
            Some(Arc::new(build_index(path, text)))
        }
    });
    cache
        .lock()
        .unwrap()
        .insert(path.to_string(), built.clone());
    built
}

/// The (file, local name) that defines export `name` of package file `path`.
fn resolve_export(path: &str, name: &str, depth: usize) -> Option<(String, String)> {
    if depth > 16 {
        return None;
    }
    let f = index(path)?;
    if let Some((from, local)) = f.exports.get(name) {
        return match from {
            Some(p) => resolve_export(p, local, depth + 1),
            None => Some((path.to_string(), local.clone())),
        };
    }
    f.stars
        .iter()
        .find_map(|p| resolve_export(p, name, depth + 1))
}

fn all_exports(path: &str, acc: &mut BTreeSet<String>, depth: usize) {
    if depth > 16 {
        return;
    }
    if let Some(f) = index(path) {
        acc.extend(f.exports.keys().cloned());
        for p in &f.stars {
            all_exports(p, acc, depth + 1);
        }
    }
}

/// What a module reaches: routine -> the first entry (spec and name) that reached it; plus the refused shapes.
#[derive(Default, Debug)]
pub struct Reach {
    pub routines: BTreeMap<String, String>,
    pub bad: Vec<String>,
}

/// How a module-specifier site loads its module.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ImportKind {
    /// `import .. from "s"` / `import "s"`: linked and evaluated before the module body runs.
    Static,
    /// `export .. from "s"`.
    ExportFrom,
    /// `import("s")`: a promise, evaluated only if and when the expression runs.
    Dynamic,
}

/// One import site of the compiled module: its specifier and its (imported, local) bindings.
#[derive(Debug, Clone)]
pub struct ModuleImport {
    pub spec: String,
    pub bindings: Vec<(String, String)>,
    /// token range of the declaration (its own bindings are not uses)
    pub range: (usize, usize),
    pub kind: ImportKind,
}

/// One step of the reach: a declaration by name, or a top-level statement, of a file (`MODULE`: the module).
enum Item {
    Name(String, String),
    Stmt(String, usize),
    Entry(String, usize),
    /// what a statement of a file runs when the file is evaluated (`FileIndex::eager`)
    Load(String, usize),
    /// `new <name>`: a class declaration by name, of which only construction is followed
    New(String, String),
    /// `<name>(..)` reached from code that runs at load: only what calling it runs is followed
    Call(String, String),
    /// what calling a function statement runs (`FileIndex::call`)
    Body(String, usize),
    /// `<obj>.<member>(..)` reached from code that runs: the member's body when `obj` is a class or object
    /// literal that defines it as a function, else `obj` as a whole
    MemberCall(String, String, String),
    /// what calling member `.1` of statement `.0` runs (`FileIndex::member_call`)
    MemberBody(String, usize, String),
    /// calling a value a statement builds (not a function or class definition: `const f = __arity(g, 1)`): every
    /// name the statement references may be what is called, each followed as a call
    Value(String, usize),
    /// what `new C` runs, C the class statement (`FileIndex::construct`)
    Construct(String, usize),
}

/// The load-time roots of the files in `files`: every statement that does not only define a function.
fn load_roots(
    get: &dyn Fn(&str) -> Option<Arc<FileIndex>>,
    files: &[String],
) -> Vec<(Item, String)> {
    let mut work = Vec::new();
    for p in files {
        if let Some(f) = get(p) {
            for (i, only_fn) in f.is_fn.iter().enumerate() {
                if !only_fn {
                    work.push((Item::Load(p.clone(), i), format!("the load of {p}")));
                }
            }
        }
    }
    work
}

/// The reach of the compiled module `toks`: from its executed top-level statements, through its own declarations
/// (the inline runtime's helpers are declarations of the module), into the runtime package by its imports.
pub(crate) fn module_reach(js: &str, toks: &Toks) -> Reach {
    let mut exempt = exact_int_pows(js, toks);
    let mut module = Arc::new(build_index_toks(MODULE, toks, &exempt));
    let skip: Vec<(usize, usize)> = module
        .hashes
        .iter()
        .zip(&module.ranges)
        .filter(|(h, _)| runtime_copies().contains_key(*h))
        .map(|(_, r)| *r)
        .collect();
    let (alias_exempt, alias_reads) = namespace_aliases(toks, &skip);
    let props = crm_property_names(toks, &module.imports);
    if !alias_exempt.is_empty() || !props.is_empty() {
        exempt.extend(alias_exempt);
        exempt.extend(props);
        module = Arc::new(build_index_toks(MODULE, toks, &exempt));
    }
    let get = |p: &str| -> Option<Arc<FileIndex>> {
        if p == MODULE {
            Some(module.clone())
        } else {
            index(p)
        }
    };
    // a module statement that is a token-identical copy of a runtime statement (the inline runtime) IS that
    // statement: a copied load-time statement is not an entry (as in package mode), a copied declaration is
    // judged in its own file
    let copies = if module
        .hashes
        .iter()
        .any(|h| runtime_copies().contains_key(h))
    {
        Some(runtime_copies())
    } else {
        None
    };
    let copy_of = |i: usize| copies.and_then(|c| c.get(&module.hashes[i]));
    // THE roots are the module's whole text: every top-level statement of the module that is not a copy of a
    // runtime statement (the inline runtime, judged in its own file when referenced), whatever it is (a
    // load-time statement, a variable or class declaration, a default export, a function declaration), each
    // with every token it contains, so every runtime name the module's text references is entered. No
    // classification of what JS evaluates eagerly is involved: the roots are a superset of every evaluation
    // order.
    let mut work: Vec<(Item, String)> = (0..module.stmts.len())
        .filter(|&i| copy_of(i).is_none())
        .map(|i| (Item::Stmt(MODULE.into(), i), "the module".to_string()))
        .collect();
    // The load-time code of the runtime files the module imports (and of the inline runtime's token-identical
    // copies of their statements) is not re-derived per compilation: it is the same embedded package for every
    // module, and `crm_sites_reached_at_load` (a hard test over these exact bytes) asserts that it reaches no
    // routine. Following it here would index every evaluated file (about 50 ms per compilation) to add the empty
    // set. What no static pass sees is caught by loading every runtime copy (`crates/pyths_cli/tests/
    // crm_load_gate.rs`).
    // keys spelled by reached code (global: a key flows across files as an argument), and the entries of
    // reached tables waiting for their key
    // the member reads of a namespace alias (`namespace_aliases`) are entries of its namespace
    for (n, m) in &alias_reads {
        if let Some((tp, imp)) = module.imports.get(n) {
            if imp == "*" {
                enter(&mut work, tp, m, &format!("{tp}::{m}"));
            }
        }
    }
    follow(&get, &copy_of, work)
}

/// Follow an import binding of a reached file: the export it names, or all of a namespace.
fn enter(work: &mut Vec<(Item, String)>, target: &str, imp: &str, label: &str) {
    if imp == "*" {
        let mut all = BTreeSet::new();
        all_exports(target, &mut all, 0);
        for e in all {
            if let Some((fp, l)) = resolve_export(target, &e, 0) {
                work.push((Item::Name(fp, l), label.to_string()));
            }
        }
    } else if let Some((fp, l)) = resolve_export(target, imp, 0) {
        work.push((Item::Name(fp, l), label.to_string()));
    }
}

/// The reach from `work`: declarations by name (through imports and the package's forwarding), keyed-table
/// entries by their key, load-time statements by what they run. `copy_of` maps a module statement that is a copy
/// of a runtime statement (the inline runtime) to its file.
fn follow(
    get: &dyn Fn(&str) -> Option<Arc<FileIndex>>,
    copy_of: &dyn Fn(usize) -> Option<&'static (String, bool)>,
    mut work: Vec<(Item, String)>,
) -> Reach {
    let mut r = Reach::default();
    let mut seen_n: BTreeSet<(String, String)> = BTreeSet::new();
    let mut seen_s: BTreeSet<(String, usize)> = BTreeSet::new();
    let mut keys: BTreeSet<String> = BTreeSet::new();
    let mut pending: HashMap<String, Vec<(String, usize, String)>> = HashMap::new();
    let mut seen_e: BTreeSet<(String, usize)> = BTreeSet::new();
    let mut seen_l: BTreeSet<(String, usize)> = BTreeSet::new();
    let mut seen_new: BTreeSet<(String, String)> = BTreeSet::new();
    let mut seen_c: BTreeSet<(String, usize)> = BTreeSet::new();
    let mut seen_b: BTreeSet<(String, usize)> = BTreeSet::new();
    let mut seen_call: BTreeSet<(String, String)> = BTreeSet::new();
    let mut seen_mc: BTreeSet<(String, String, String)> = BTreeSet::new();
    let mut seen_mb: BTreeSet<(String, usize, String)> = BTreeSet::new();
    let mut seen_v: BTreeSet<(String, usize)> = BTreeSet::new();
    while let Some((item, label)) = work.pop() {
        let mut entry = false;
        let mut load = false;
        let mut construct = false;
        let mut body = false;
        let mut member: Option<String> = None;
        let mut value = false;
        let (p, si) = match item {
            Item::Stmt(p, i) => (p, i),
            Item::Entry(p, i) => {
                if !seen_e.insert((p.clone(), i)) {
                    continue;
                }
                entry = true;
                (p, i)
            }
            Item::Load(p, i) => {
                if !seen_l.insert((p.clone(), i)) {
                    continue;
                }
                load = true;
                (p, i)
            }
            Item::New(p, n) => {
                if !seen_new.insert((p.clone(), n.clone())) {
                    continue;
                }
                let Some(f) = get(&p) else { continue };
                if p == MODULE {
                    if let Some((src, _)) = f.decls.get(&n).and_then(|&i| copy_of(i)) {
                        work.push((Item::New(src.clone(), n.clone()), label));
                        continue;
                    }
                }
                match f.decls.get(&n) {
                    Some(&i) if f.construct.contains_key(&i) => {
                        work.push((Item::Construct(p.clone(), i), label))
                    }
                    Some(_) => work.push((Item::Name(p.clone(), n.clone()), label)),
                    None => match f.imports.get(&n) {
                        Some((tp, imp)) if imp != "*" => {
                            if let Some((fp, l)) = resolve_export(tp, imp, 0) {
                                work.push((Item::New(fp, l), label));
                            }
                        }
                        Some((tp, imp)) => enter(&mut work, tp, imp, &label),
                        None => {}
                    },
                }
                continue;
            }
            Item::Construct(p, i) => {
                if !seen_c.insert((p.clone(), i)) {
                    continue;
                }
                construct = true;
                (p, i)
            }
            Item::Body(p, i) => {
                if !seen_b.insert((p.clone(), i)) {
                    continue;
                }
                body = true;
                (p, i)
            }
            Item::Value(p, i) => {
                if !seen_v.insert((p.clone(), i)) {
                    continue;
                }
                value = true;
                (p, i)
            }
            Item::MemberBody(p, i, m) => {
                if !seen_mb.insert((p.clone(), i, m.clone())) {
                    continue;
                }
                member = Some(m);
                (p, i)
            }
            Item::MemberCall(p, obj, m) => {
                if !seen_mc.insert((p.clone(), obj.clone(), m.clone())) {
                    continue;
                }
                let Some(f) = get(&p) else { continue };
                if p == MODULE {
                    if let Some((src, _)) = f.decls.get(&obj).and_then(|&i| copy_of(i)) {
                        work.push((Item::MemberCall(src.clone(), obj, m), label));
                        continue;
                    }
                }
                let name = m.strip_prefix("prototype.").unwrap_or(&m).to_string();
                match f.decls.get(&obj) {
                    Some(&i) if f.member_call.contains_key(&(i, name.clone())) => {
                        work.push((Item::MemberBody(p.clone(), i, name), label))
                    }
                    // a builtin method of the value (`X.map(..)`, `C.prototype.x.call(..)`) runs no member of
                    // ours: what the value holds was reached where it was built
                    Some(_)
                        if f.member_call
                            .keys()
                            .any(|(si, _)| Some(si) == f.decls.get(&obj)) => {}
                    Some(&i) => work.push((Item::Value(p.clone(), i), label)),
                    None => match f.imports.get(&obj) {
                        Some((tp, imp)) if imp != "*" => {
                            if let Some((fp, l)) = resolve_export(tp, imp, 0) {
                                work.push((Item::MemberCall(fp, l, m), label));
                            }
                        }
                        Some((tp, _)) => enter(&mut work, tp, &name, &label),
                        None => {}
                    },
                }
                continue;
            }
            Item::Call(p, n) => {
                if !seen_call.insert((p.clone(), n.clone())) {
                    continue;
                }
                let Some(f) = get(&p) else { continue };
                if p == MODULE {
                    if let Some((src, _)) = f.decls.get(&n).and_then(|&i| copy_of(i)) {
                        work.push((Item::Call(src.clone(), n.clone()), label));
                        continue;
                    }
                }
                match f.decls.get(&n) {
                    Some(&i) if f.call.contains_key(&i) => {
                        work.push((Item::Body(p.clone(), i), label))
                    }
                    Some(&i) if f.construct.contains_key(&i) => {
                        work.push((Item::Construct(p.clone(), i), label))
                    }
                    Some(&i) => work.push((Item::Value(p.clone(), i), label)),
                    None => match f.imports.get(&n) {
                        Some((tp, imp)) if imp != "*" => {
                            if let Some((fp, l)) = resolve_export(tp, imp, 0) {
                                work.push((Item::Call(fp, l), label));
                            }
                        }
                        Some((tp, imp)) => enter(&mut work, tp, imp, &label),
                        None => {}
                    },
                }
                continue;
            }
            Item::Name(p, n) => {
                if !seen_n.insert((p.clone(), n.clone())) {
                    continue;
                }
                let Some(f) = get(&p) else { continue };
                // an inline-runtime helper is a copy of a runtime declaration: judged in its own file
                if p == MODULE {
                    if let Some((src, _)) = f.decls.get(&n).and_then(|&i| copy_of(i)) {
                        work.push((Item::Name(src.clone(), n.clone()), format!("{src}::{n}")));
                        continue;
                    }
                }
                match f.decls.get(&n) {
                    Some(&i) => (p, i),
                    None => {
                        // a named import is followed out of every reached file, the module and the runtime's
                        // own files alike (`math.js:pow` -> `operators.js:__crmPow`, Codex r2 F3)
                        if let Some((tp, imp)) = f.imports.get(&n) {
                            let lab = if p == MODULE {
                                tp.clone() + "::" + imp
                            } else {
                                label
                            };
                            enter(&mut work, tp, imp, &lab);
                        }
                        continue;
                    }
                }
            }
        };
        let whole = !entry && !load && !construct && !body && member.is_none() && !value;
        if whole && !seen_s.insert((p.clone(), si)) {
            continue;
        }
        let Some(f) = get(&p) else { continue };
        if whole {
            if let Some(rows) = f.tables.get(&si) {
                for (key, ei) in rows {
                    if keys.contains(key) {
                        work.push((Item::Entry(p.clone(), *ei), label.clone()));
                    } else {
                        pending.entry(key.clone()).or_default().push((
                            p.clone(),
                            *ei,
                            label.clone(),
                        ));
                    }
                }
            }
        }
        let s = if entry {
            &f.entries[si]
        } else if load {
            &f.eager[si]
        } else if construct {
            &f.construct[&si]
        } else if body {
            &f.call[&si]
        } else if let Some(m) = &member {
            &f.member_call[&(si, m.clone())]
        } else {
            &f.stmts[si]
        };
        for k in &s.keys {
            if keys.insert(k.clone()) {
                for (tp, ei, lab) in pending.remove(k).unwrap_or_default() {
                    work.push((Item::Entry(tp, ei), lab));
                }
            }
        }
        let at = if p == MODULE {
            "the module text".to_string()
        } else {
            p.clone()
        };
        for c in &s.crm {
            r.routines.entry(c.clone()).or_insert_with(|| label.clone());
        }
        r.bad.extend(s.bad.iter().map(|b| format!("{at}: {b}")));
        // code that runs (load, construction, a call from them) follows its CALLEES as calls; reached code
        // follows every name it references
        let runs = load || construct || body || member.is_some() || value;
        for id in &s.ids {
            if f.decls.contains_key(id) || f.imports.contains_key(id) {
                let it = if runs {
                    Item::Call(p.clone(), id.clone())
                } else {
                    Item::Name(p.clone(), id.clone())
                };
                work.push((it, label.clone()));
            }
        }
        for id in &s.news {
            if f.decls.contains_key(id) || f.imports.contains_key(id) {
                work.push((Item::New(p.clone(), id.clone()), label.clone()));
            }
        }
        for (obj, mem) in &s.members {
            match f.imports.get(obj) {
                Some((tp, imp)) if imp == "*" => {
                    let lab = if p == MODULE {
                        format!("{tp}::{mem}")
                    } else {
                        label.clone()
                    };
                    enter(&mut work, tp, mem, &lab);
                }
                _ if runs => {
                    work.push((
                        Item::MemberCall(p.clone(), obj.clone(), mem.clone()),
                        label.clone(),
                    ));
                }
                _ => {
                    if f.decls.contains_key(obj) || f.imports.contains_key(obj) {
                        work.push((Item::Name(p.clone(), obj.clone()), label.clone()));
                    }
                }
            }
        }
    }
    r
}

/// The routines the module links: its static `import "pyths-runtime/crm/<f>"` declarations. Only a static import
/// declaration is evaluated (and registers its routine) before the module body runs (ECMA-262 module linking);
/// a dynamic `import("pyths-runtime/crm/<f>")` may never run, so it links nothing.
pub fn linked(imports: &[ModuleImport]) -> BTreeSet<String> {
    imports
        .iter()
        .filter(|m| m.kind == ImportKind::Static)
        .filter_map(|m| m.spec.strip_prefix(CRM_LINK_PREFIX))
        .map(str::to_string)
        .collect()
}

/// The routines the compiled module `js` reaches: the set `unlinked` requires it to link (the load gate
/// keeps exactly these links and removes the rest before it evaluates the module).
pub fn reached_routines(js: &str) -> Result<BTreeSet<String>, String> {
    let toks = js_tokenize(js).map_err(|why| format!("the module {why}"))?;
    let r = module_reach(js, &toks);
    if !r.bad.is_empty() {
        return Err(format!("computed `__crm` names: {:?}", r.bad));
    }
    Ok(r.routines.into_keys().collect())
}

/// What the finished module text reaches and does not link.
#[derive(Default, Debug)]
pub struct Unlinked {
    /// the routines to link: `finish_layout` adds them and lays the module out again
    pub link: Vec<&'static str>,
    /// what no link can supply (a routine that is not in `CRM_ROUTINES`, a computed `__crm` name): the keyed
    /// compile errors. Only a defect of the runtime files produces one.
    pub errors: Vec<String>,
}

/// The judge at the sink: the routines the module reaches, less those it links.
pub(crate) fn unlinked(js: &str, toks: &Toks, imports: &[ModuleImport]) -> Unlinked {
    let r = module_reach(js, toks);
    let links = linked(imports);
    let mut out = Unlinked::default();
    for b in &r.bad {
        out.errors.push(format!(
            "crm-unlinked: <computed>: reached runtime code calls `__crm` with a name that is not a string \
             literal, so the routine it needs cannot be linked: {b}"
        ));
    }
    #[cfg(test)]
    let relink = !RELINK_OFF.with(|c| c.get());
    #[cfg(not(test))]
    let relink = true;
    for (f, by) in r.routines.iter().filter(|(f, _)| !links.contains(*f)) {
        match CRM_ROUTINES.iter().find(|r| *r == f) {
            Some(known) if relink => out.link.push(known),
            _ => out.errors.push(format!(
                "crm-unlinked: {f} (reached by {by}): the module reaches this correctly rounded routine and does \
                 not link it"
            )),
        }
    }
    out
}

#[cfg(test)]
thread_local! {
    /// The reach controls: the emitter does not link what the reach finds for the compilations on this thread, so
    /// a gap between the collector's first guess and the reach is an error of the module.
    pub(crate) static RELINK_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// The `__crm` sites of the package files the index parses that are NOT inside a top-level function definition (a
/// function declaration, or a single declarator whose whole initializer is a function or arrow expression):
/// a load-time statement, a variable or class declaration, a keyed-table entry (`file: <routine>`). The reach does
/// not follow a runtime file's load-time code (its registrations), and defers keyed-table entries and class dunder
/// methods to their key; both are sound only while no `__crm` call can run when the file is evaluated, which this
/// list being empty guarantees (`no_runtime_file_calls_crm_outside_a_function_declaration`): every routine call of
/// the runtime is in a function body, reached when that function is.
pub fn crm_sites_outside_function_declarations() -> Vec<String> {
    let mut out = Vec::new();
    let mut paths: Vec<&&str> = package_files().keys().collect();
    paths.sort();
    for p in paths {
        if !p.ends_with(".js") {
            continue;
        }
        if let Some(f) = index(p) {
            out.extend(outside_fn(p, &f));
        }
    }
    out
}

/// The routines the runtime package's own LOAD-TIME code reaches: from every statement of every package file
/// (leaf files included) that does not only define a function, what it runs (`eager_summary`: initializers,
/// invoked function expressions, static blocks, callees), followed like the module's reach. Every file the module
/// imports is evaluated before the module body, with no routine yet registered by a later link; a routine reached
/// here would throw `crm-unlinked` in every program that does not link it, so this list must be empty
/// (`no_runtime_load_reaches_crm`). What a static pass cannot see (a getter read at load, a callback a load-time
/// call invokes) is caught by loading every runtime copy (`crates/pyths_cli/tests/crm_load_gate.rs`).
pub fn crm_sites_reached_at_load() -> Vec<String> {
    LOAD_GATE.with(|c| c.set(true));
    let mut paths: Vec<String> = package_files()
        .keys()
        .filter(|p| p.ends_with(".js"))
        .map(|p| p.to_string())
        .collect();
    paths.sort();
    let get = |p: &str| index(p);
    let none = |_: usize| None;
    let r = follow(&get, &none, load_roots(&get, &paths));
    LOAD_GATE.with(|c| c.set(false));
    let mut out: Vec<String> = r
        .routines
        .iter()
        .map(|(f, by)| format!("{f} (reached by {by})"))
        .collect();
    out.extend(r.bad);
    out
}

fn outside_fn(p: &str, f: &FileIndex) -> Vec<String> {
    let mut out = Vec::new();
    for (i, s) in f.stmts.iter().enumerate() {
        if !f.is_fn[i] {
            out.extend(s.crm.iter().chain(&s.bad).map(|c| format!("{p}: {c}")));
        }
    }
    for e in &f.entries {
        out.extend(
            e.crm
                .iter()
                .chain(&e.bad)
                .map(|c| format!("{p}: {c} (a table entry or class method)")),
        );
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn big_files_without_crm_do_not_forward() {
        for (p, text) in pyths_runtime::runtime_package_files() {
            if p.ends_with(".js") && text.len() > LEAF_BYTES && !text.contains("__crm") {
                let f = build_index(p, text);
                assert!(f.stars.is_empty(), "{p} is a leaf but re-exports a module");
                assert!(
                    f.exports.values().all(|(from, _)| from.is_none()),
                    "{p} is a leaf but re-exports names from another module"
                );
            }
        }
    }

    #[test]
    fn the_index_resolves_the_package_forwarding() {
        assert_eq!(
            resolve_spec(None, "pyths-runtime/stdlib/math").as_deref(),
            Some("src/stdlib/math.facade.js")
        );
        assert_eq!(
            resolve_spec(None, "pyths-runtime/crm/tan").as_deref(),
            Some("src/crm/tan.js")
        );
        assert_eq!(
            resolve_spec(Some("src/stdlib/math.js"), "../operators.js").as_deref(),
            Some("src/operators.js")
        );
        let (p, l) = resolve_export("src/index.js", "pyPrint", 0).expect("pyPrint");
        assert_eq!((p.as_str(), l.as_str()), ("src/operators.js", "pyPrint"));
        assert_eq!(
            resolve_export("src/stdlib/math.facade.js", "exp", 0).map(|x| x.0),
            Some("src/stdlib/math.facade.js".to_string())
        );
    }

    /// The runtime side of the eager class: no runtime file has a `__crm` site outside a top-level function
    /// definition (a function declaration, or a declaration whose whole initializer is a function / arrow), so nothing the reach does not follow (a runtime file's load-time code) or defers to a key (a
    /// keyed-table entry, a class dunder method) can call a routine when the file is evaluated.
    #[test]
    fn no_runtime_file_calls_crm_outside_a_function_declaration() {
        let sites = crm_sites_outside_function_declarations();
        assert!(sites.is_empty(), "{sites:?}");
        // the paired control: each eager or deferred shape planted in a real runtime file is listed
        let text = package_files()["src/operators.js"];
        for plant in [
            "const __eagerA = __crm(\"tan\")(0);\n",
            "__crm(\"tan\")(0);\n",
            "class __EagerB { static x = __crm(\"tan\")(0); }\n",
            "const __EAGER_T = { __eager__: __crm(\"tan\") };\n",
            "export default __crm(\"tan\");\n",
            "const __eagerF = (() => __crm(\"tan\")(0))();\n",
            "const __eagerG = () => 1, __eagerH = __crm(\"tan\")(0);\n",
            "let __eagerI = __crm(\"tan\");\n",
            "const unused = function () { return __crm(\"tan\")(0); }();\n",
            "const __eagerJ = function () { return __crm(\"tan\")(0); }.call(null);\n",
        ] {
            PLANT.with(|p| {
                *p.borrow_mut() = Some(("src/operators.js".into(), format!("{text}\n{plant}")))
            });
            let got = crm_sites_outside_function_declarations();
            PLANT.with(|p| *p.borrow_mut() = None);
            assert!(
                got.iter().any(|g| g.starts_with("src/operators.js: tan")),
                "{plant}: {got:?}"
            );
        }
        // a site inside a function declaration, or a declaration that only defines an arrow / function, is not
        for lazy in [
            "function __lazyG() { return __crm(\"tan\")(0); }\n",
            "async function __lazyH() { return __crm(\"tan\")(0); }\n",
            "const __lazyI = (x) => __logOf(x, __crm(\"tan\"), \"tan\");\n",
            "const __lazyJ = x => __crm(\"tan\")(x);\n",
            "const __lazyK = function (x) { return __crm(\"tan\")(x); };\n",
        ] {
            PLANT.with(|p| {
                *p.borrow_mut() = Some(("src/operators.js".into(), format!("{text}\n{lazy}")))
            });
            let got = crm_sites_outside_function_declarations();
            PLANT.with(|p| *p.borrow_mut() = None);
            assert!(got.is_empty(), "{lazy}: {got:?}");
        }
    }

    /// A runtime file's load-time code that CALLS (directly, through a callee, an invoked function expression or a
    /// class static block) a routine is listed; the same code that only references or defines it is not.
    pub(crate) const LOAD_PLANTS: &[&str] = &[
        "const __eagerUnused = pyPow(2, 0.5);\n",
        "const unused = function () { return __crm(\"tan\")(0); }();\n",
        "class __EagerStatic { static { pyPow(2, 0.5); } }\n",
        "const __eagerP = (function () { return __crm(\"tan\")(0); })();\n",
        "const __eagerQ = (() => { return __crm(\"tan\")(0); })();\n",
        "const __eagerR = (() => pyPow(2, 0.5))();\n",
        "const __eagerS = function () { return __crm(\"tan\")(0); }.call(null);\n",
        "const __eagerT = async function () { return __crm(\"tan\")(0); }();\n",
        "class __EagerField { static f = pyPow(2, 0.5); }\n",
        "const __eagerU = new (class { constructor() { pyPow(2, 0.5); } })();\n",
        "if (true) { pyPow(2, 0.5); }\n",
        "for (const __e of [0]) pyPow(2, __e);\n",
        "const __eagerV = [0].map((x) => x) && pyPow(2, 0.5);\n",
        "const __eagerW = { k: pyPow(2, 0.5) };\n",
        "const __eagerX = __pyEagerLocal(); function __pyEagerLocal() { return pyPow(2, 0.5); }\n",
        "class __EagerK { constructor() { pyPow(2, 0.5); } }\nconst __eagerK = new __EagerK();\n",
        "class __EagerJ { constructor() { pyPow(2, 0.5); } }\nconst __eagerJ = new __EagerJ;\n",
        "const __EagerO = { m() { return pyPow(2, 0.5); } };\n__EagerO.m();\n",
        "class __EagerM { static m() { return pyPow(2, 0.5); } }\n__EagerM.m();\n",
    ];
    pub(crate) const LAZY_PLANTS: &[&str] = &[
        "const __lazyRef = pyPow;\n",
        "const __lazyObj = { m() { return pyPow(2, 0.5); }, get g() { return pyPow(2, 0.5); } };\n",
        "class __LazyC { m() { return pyPow(2, 0.5); } static s() { return pyPow(2, 0.5); } }\n",
        "const __lazyArrow = () => pyPow(2, 0.5);\n",
        "const __lazyFn = function () { return __crm(\"tan\")(0); };\n",
        "const __lazyTbl = [(x) => pyPow(x, 0.5), function () { return __crm(\"tan\")(0); }];\n",
        "function __lazyDecl() { return pyPow(2, 0.5); }\n",
    ];

    fn plant_load(path: &str, plant: &str) -> Vec<String> {
        let text = package_files()[path];
        PLANT.with(|p| *p.borrow_mut() = Some((path.into(), format!("{text}\n{plant}"))));
        let got = crm_sites_reached_at_load();
        PLANT.with(|p| *p.borrow_mut() = None);
        got
    }

    /// The runtime side of the load class, at the static reach: no runtime file's load-time code reaches a
    /// routine (initializers, invoked function expressions, static blocks, and their callees, through files).
    #[test]
    fn no_runtime_load_reaches_crm() {
        let got = crm_sites_reached_at_load();
        assert!(got.is_empty(), "{got:?}");
        for plant in LOAD_PLANTS {
            let got = plant_load("src/operators.js", plant);
            assert!(
                got.iter()
                    .any(|g| (g.starts_with("pow ") || g.starts_with("tan "))
                        && g.contains("the load of src/operators.js")),
                "{plant}: {got:?}"
            );
        }
        // planted in a file that does not define the callee: followed through its import
        let got = plant_load(
            "src/stdlib/math.js",
            "import { pyPow as __pp } from \"../operators.js\";\nconst __eagerM = __pp(2, 0.5);\n",
        );
        assert!(got.iter().any(|g| g.starts_with("pow ")), "{got:?}");
        for plant in LAZY_PLANTS {
            let got = plant_load("src/operators.js", plant);
            assert!(got.is_empty(), "{plant}: {got:?}");
        }
        // a computed routine name reached at load cannot be checked: reported
        let got = plant_load(
            "src/operators.js",
            "const __eagerName = \"tan\";\nconst __eagerBad = __crm(__eagerName)(0);\n",
        );
        assert!(
            got.iter().any(|g| g.contains("src/operators.js")),
            "{got:?}"
        );
        // what the static pass is NOT asked to see: a getter read at load (the load gate catches it,
        // `crates/pyths_cli/tests/crm_load_gate.rs`)
        let got = plant_load(
            "src/operators.js",
            "const __g = { get v() { return __crm(\"tan\")(0); } };\n__g.v;\n",
        );
        assert!(got.is_empty(), "{got:?}");
    }

    /// The reach the load gate keeps links by refuses a module whose reached code computes a routine name.
    #[test]
    fn reached_routines_refuses_a_computed_name() {
        let ok = reached_routines("const a = __crm(\"tan\")(0);\n").unwrap();
        assert!(ok.contains("tan"), "{ok:?}");
        let e = reached_routines("const n = \"tan\";\nconst a = __crm(n)(0);\n");
        assert!(e.is_err(), "{e:?}");
    }

    fn compile(src: &str, inline: bool) -> Option<String> {
        crate::package_imports::tests::compile_err(src, inline, None, vec![])
    }

    /// Run `f` with the emitter linking only what the collector guessed: the judge alone, RED on every gap.
    fn relink_off<T>(f: impl FnOnce() -> T) -> T {
        RELINK_OFF.with(|c| c.set(true));
        let r = f();
        RELINK_OFF.with(|c| c.set(false));
        r
    }

    fn with_drop(r: &'static str, src: &str, inline: bool) -> Option<String> {
        crate::crm_deps::DROP_ROUTINE.with(|d| d.set(Some(r)));
        let e = relink_off(|| compile(src, inline));
        crate::crm_deps::DROP_ROUTINE.with(|d| d.set(None));
        e
    }

    fn with_plant(path: &str, from: &str, to: &str, src: &str, inline: bool) -> Option<String> {
        let text = package_files()[path];
        assert_eq!(text.matches(from).count(), 1, "{from}");
        PLANT.with(|p| *p.borrow_mut() = Some((path.to_string(), text.replace(from, to))));
        let e = relink_off(|| compile(src, inline));
        PLANT.with(|p| *p.borrow_mut() = None);
        e
    }

    const RANDOM: &str = "import random\nprint(random.expovariate(2) > 0)\n";
    const MATH: &str = "import math\nprint(math.exp(1.0))\n";
    const POW: &str = "x = 2.0\nprint(x ** 0.5)\n";

    /// GREEN: the shipped modules link what they reach; and what each reaches is the computed set (not empty).
    #[test]
    fn the_reach_of_real_modules_is_linked() {
        for inline in [false, true] {
            for src in [
                RANDOM,
                MATH,
                POW,
                "print(1)\n",
                "from random import gauss\nprint(gauss())\n",
                "import math\nf = math.sin\nprint(f(0.0))\n",
                "import math\nm = math\nprint(m.cos(0.0))\n",
            ] {
                assert_eq!(compile(src, inline), None, "{src} inline={inline}");
            }
        }
        let reach = |src: &str| {
            let js = crate::codegen(&pyths_parser::parse(src).unwrap());
            let t = js_tokenize(&js).unwrap();
            crate::module_sink::module_imports(&js, &t).unwrap();
            module_reach(&js, &t)
                .routines
                .into_keys()
                .collect::<Vec<_>>()
        };
        // `pow`: random's `**` reaches `operators.js:pyPow` across files (Codex r2 F3)
        assert_eq!(
            reach(RANDOM),
            vec!["acos", "cos", "exp", "log", "log2", "pow", "sin"]
        );
        assert_eq!(reach(MATH), vec!["exp"]);
        assert_eq!(reach(POW), vec!["pow"]);
        assert!(reach("print(1)\n").is_empty());
    }

    /// A keyed-table entry is reached by its key: `+` on unknown operands reaches the box dispatch
    /// (`__pyBoxBinop` -> `__PY_BOX_BINOPS[name]`) but not its `__pow__` entry; `**` does.
    #[test]
    fn a_keyed_table_entry_is_reached_by_its_key() {
        let reach = |src: &str, inline: bool| {
            let js = if inline {
                crate::codegen_inline(&pyths_parser::parse(src).unwrap())
            } else {
                crate::codegen(&pyths_parser::parse(src).unwrap())
            };
            let t = js_tokenize(&js).unwrap();
            crate::module_sink::module_imports(&js, &t).unwrap();
            module_reach(&js, &t)
                .routines
                .into_keys()
                .collect::<Vec<_>>()
        };
        let add = "def f(a, b):\n    return a + b\nprint(f(1, 2))\n";
        let pow = "def f(a, b):\n    return a ** b\nprint(f(1, 2))\n";
        for inline in [false, true] {
            assert!(
                !reach(add, inline).contains(&"pow".to_string()),
                "inline={inline}"
            );
            assert!(
                reach(pow, inline).contains(&"pow".to_string()),
                "inline={inline}"
            );
            assert_eq!(compile(add, inline), None, "inline={inline}");
        }
        // the operators file declares the table the box dispatch selects from
        let f = index("src/operators.js").unwrap();
        let rows: Vec<&String> = f.tables.values().flatten().map(|(k, _)| k).collect();
        assert!(rows.iter().any(|k| *k == "__pow__"), "{rows:?}");
        // a class is a keyed table of its dunder methods: `sum` reaches the complex class (its fast path) but not
        // its `__pow__` (`__pyCplxPow`); a `**` reaches it
        for inline in [false, true] {
            assert!(
                reach("print(sum([1, 2]))\n", inline).is_empty(),
                "inline={inline}"
            );
            assert_eq!(
                compile("print(sum([1j, 2]))\n", inline),
                None,
                "inline={inline}"
            );
            assert_eq!(
                reach("print((1j) ** 2)\n", inline),
                vec!["pow"],
                "inline={inline}"
            );
            assert_eq!(
                compile("print(getattr(1j, '__pow__')(2))\n", inline),
                None,
                "inline={inline}"
            );
        }
    }

    /// Two value-level facts the reach mirrors: an exact integer power (`10 ** 30`, the collector's
    /// `<int literal> ** <int literal>` exemption) does not reach `pow`; an object-literal key (`__LOG_BASE2`'s
    /// `log2:`) is not a reference to the declaration of that name.
    #[test]
    fn exact_int_pows_and_object_keys_are_not_references() {
        let reach = |src: &str, inline: bool| {
            let js = if inline {
                crate::codegen_inline(&pyths_parser::parse(src).unwrap())
            } else {
                crate::codegen(&pyths_parser::parse(src).unwrap())
            };
            let t = js_tokenize(&js).unwrap();
            module_reach(&js, &t)
                .routines
                .into_keys()
                .collect::<Vec<_>>()
        };
        for inline in [false, true] {
            assert!(
                reach("print(10 ** 30)\n", inline).is_empty(),
                "inline={inline}"
            );
            for src in [
                "print(3 ** -6)\n",
                "x = 2\nprint(x ** 3)\n",
                "print(2.0 ** 3)\n",
            ] {
                assert_eq!(reach(src, inline), vec!["pow"], "{src} inline={inline}");
                assert_eq!(compile(src, inline), None, "{src} inline={inline}");
            }
            assert_eq!(
                reach("import math\nprint(math.log(8.0, 2))\n", inline),
                vec!["log"],
                "inline={inline}"
            );
        }
    }

    /// A module variable that only aliases a namespace (`global m; import math as m`) is entered by its member
    /// reads; any other use of it escapes the namespace (every export).
    #[test]
    fn a_namespace_alias_is_entered_by_its_reads() {
        let reach = |src: &str| {
            let js = crate::codegen(&pyths_parser::parse(src).unwrap());
            let t = js_tokenize(&js).unwrap();
            module_reach(&js, &t)
                .routines
                .into_keys()
                .collect::<Vec<_>>()
        };
        // one name aliasing two namespaces in two scopes (`operator.pow` reaches `pow` across files:
        // `operator.js:pow` -> `operators.js:pyPow`, Codex r2 F3); the `pyths` head object's path
        assert_eq!(
            reach("def a():\n    import math as m\n    return m.exp(1.0)\n\ndef b():\n    import operator as m\n    return m.pow(2.0, 0.5)\n\nprint(a(), b())\n"),
            vec!["exp", "pow"]
        );
        assert_eq!(
            reach("import pyths.math\nprint(pyths.math.sin(1.0))\n"),
            vec!["sin"]
        );
        assert!(reach("import pyths.math\np = pyths\nprint(p.math.tan(1.0))\n").len() >= 11);
        // a function-local import binds a local alias (`let math = $pyimp_math_0;`)
        assert_eq!(
            reach("def f():\n    import math\n    return math.exp(1.0)\nprint(f())\n"),
            vec!["exp"]
        );
        let head = "def h():\n    global m\n    import math as m\nh()\n";
        assert!(reach(&format!("{head}print(m.floor(2.5))\n")).is_empty());
        assert_eq!(reach(&format!("{head}print(m.sin(0.5))\n")), vec!["sin"]);
        // escaped: every export of the namespace (`math.pow` reaches `pow` across files)
        let all = reach(&format!("{head}f = m\nprint(f.floor(2.5))\n"));
        assert!(
            all.len() >= 11 && all.contains(&"sin".to_string()),
            "{all:?}"
        );
        for inline in [false, true] {
            for tail in ["print(m.sin(0.5))\n", "f = m\nprint(f.floor(2.5))\n"] {
                let src = format!("{head}{tail}");
                assert_eq!(compile(&src, inline), None, "{src} inline={inline}");
                assert!(
                    with_drop("sin", &src, inline).is_some(),
                    "{src} inline={inline}"
                );
            }
        }
    }

    /// The keyed-table rule holds only while dunder names reach lookups as literals.
    #[test]
    fn no_indexed_file_builds_a_dunder_name() {
        let built = |text: &str| {
            let squeezed: String = text.chars().filter(|c| !c.is_whitespace()).collect();
            ["`__${", "\"__\"+", "'__'+", "+\"__\"", "+'__'"]
                .iter()
                .any(|pat| squeezed.contains(pat))
        };
        let mut bad = Vec::new();
        for (p, text) in package_files() {
            if p.ends_with(".js") && index(p).is_some() && built(text) {
                bad.push(*p);
            }
        }
        assert!(bad.is_empty(), "{bad:?}");
    }

    /// (b) Codex r1 B3: a routine dropped from the LINK list (the collector) while the code still reaches it is RED,
    /// for the whole-module row (random: `log`) and the per-reference rows (math: `exp`; operators: `pow`).
    #[test]
    fn a_dropped_link_is_red() {
        for inline in [false, true] {
            for (r, src) in [
                ("log", RANDOM),
                ("exp", MATH),
                ("pow", POW),
                ("sin", "import math\nm = math\nprint(m.sin(0.0))\n"),
            ] {
                let e = with_drop(r, src, inline)
                    .unwrap_or_else(|| panic!("drop {r}: not RED (inline={inline})"));
                assert!(
                    e.contains("does not link") && e.contains(&format!("{r} (reached by")),
                    "{e}"
                );
            }
        }
    }

    /// (c) Codex r1 B3: a computed routine name in reached runtime code is refused at compile time; a new literal
    /// call of an unlinked routine is RED; the same plants in code the module does not reach are not judged.
    #[test]
    fn a_planted_crm_call_is_red() {
        let path = "src/stdlib/random.js";
        let from = "function __crLog(x) { return __crm(\"log\")(x); }";
        for inline in [false, true] {
            let e = with_plant(
                path,
                from,
                "function __crLog(x) { return __crm(\"ta\" + \"n\")(x); }",
                RANDOM,
                inline,
            )
            .expect("computed name: RED");
            assert!(
                e.contains("not a string literal") && e.contains("ta"),
                "{e}"
            );
            let e = with_plant(
                path,
                from,
                "function __crLog(x) { return __crm(\"tan\")(__crm(\"log\")(x)); }",
                RANDOM,
                inline,
            )
            .expect("new site: RED");
            assert!(e.contains("tan (reached by"), "{e}");
            let alias = with_plant(
                path,
                from,
                "function __crLog(x) { const c = __crm; return c(\"log\")(x); }",
                RANDOM,
                inline,
            )
            .expect("__crm as a value: RED");
            assert!(alias.contains("not a string literal"), "{alias}");
            // a module that does not import random does not reach the planted code
            assert_eq!(
                with_plant(
                    path,
                    from,
                    "function __crLog(x) { return __crm(\"ta\" + \"n\")(x); }",
                    MATH,
                    inline
                ),
                None
            );
        }
    }

    fn with_body(src: &str, inline: bool, body: &str) -> Option<String> {
        relink_off(|| {
            crate::package_imports::tests::compile_err(
                src,
                inline,
                None,
                vec![(crate::emit::Plant::Body, body.to_string())],
            )
        })
    }

    fn js_of(src: &str, inline: bool) -> String {
        let m = pyths_parser::parse(src).unwrap();
        if inline {
            crate::codegen_inline(&m)
        } else {
            crate::codegen(&m)
        }
    }

    /// The routines the emitted module of `src` links.
    fn links_of(src: &str, inline: bool) -> Vec<String> {
        let js = js_of(src, inline);
        let t = js_tokenize(&js).unwrap();
        let found = crate::module_sink::module_imports(&js, &t).unwrap();
        linked(&found.imports).into_iter().collect()
    }

    /// Every way a program spells a power dunder that is no attribute read and no string, beside an operator whose
    /// helper dispatches by key: the module links `pow`. Each row is RED for the judge when the emitter links the
    /// collector's guess alone.
    #[test]
    fn a_reached_routine_the_collector_misses_is_linked() {
        let sub = "def f(a, b):\n    return a - b\nprint(f(5, 3))\n";
        for head in [
            "class A:\n    def __pow__(self, o):\n        return 7\n",
            "class A:\n    __pow__ = None\n",
            "def __pow__(a):\n    return a\n",
            "__pow__ = 3\n",
            "def g(__pow__):\n    return __pow__\n",
            "def g(**k):\n    return k\ng(__pow__=1)\n",
            "match 1:\n    case int(__pow__=q):\n        pass\n    case _:\n        pass\n",
        ] {
            let src = format!("{head}{sub}");
            for inline in [false, true] {
                assert_eq!(compile(&src, inline), None, "{src} inline={inline}");
                assert_eq!(links_of(&src, inline), ["pow"], "{src} inline={inline}");
                let e = relink_off(|| compile(&src, inline))
                    .unwrap_or_else(|| panic!("{src} inline={inline}: not RED"));
                assert!(e.starts_with("crm-unlinked: pow (reached by"), "{e}");
            }
        }
        // `Fraction` dispatches by `__round__` too; an alias spelled like a local of the inline helpers escapes there
        for (src, modes, want) in [
            (
                "from fractions import Fraction\nprint(Fraction(3, 2).__round__())\n",
                &[false, true][..],
                "pow",
            ),
            ("import operator as o\nprint(o.add(1, 2))\n", &[true], "pow"),
            ("import math as x\nprint(x.floor(2.5))\n", &[true], "sin"),
        ] {
            for &inline in modes {
                assert_eq!(compile(src, inline), None, "{src} inline={inline}");
                assert!(links_of(src, inline).contains(&want.to_string()), "{src}");
                assert!(
                    relink_off(|| compile(src, inline)).is_some(),
                    "{src}: not RED"
                );
            }
        }
        // the key alone reaches nothing: no operator, no link
        assert!(links_of(
            "class A:\n    def __pow__(self, o):\n        return 7\n",
            false
        )
        .is_empty());
    }

    /// The link set follows the runtime files: a helper that gains a routine call is linked in every module that
    /// reaches it, with no list to extend. RED when the emitter links the collector's guess alone; a routine the
    /// package does not have is a keyed error, never a panic.
    #[test]
    fn a_helper_that_gains_a_routine_is_linked() {
        let path = "src/operators.js";
        let text = package_files()[path];
        let from = "function __pyRealData(o) {";
        assert_eq!(text.matches(from).count(), 1);
        let src = "def f(a, b):\n    return a - b\nprint(f(5, 3))\n";
        let planted = |call: &str| {
            let to = format!("{from} if (false) {call};");
            PLANT.with(|p| *p.borrow_mut() = Some((path.into(), text.replace(from, &to))));
        };
        // the inline emission carries a copy of the unplanted helper: judged by package mode
        assert!(links_of(src, false).is_empty());
        planted("__crm(\"tan\")(0)");
        let (links, red) = (links_of(src, false), relink_off(|| compile(src, false)));
        planted("__crm(\"nosuch\")(0)");
        let absent = compile(src, false);
        planted("__crm(o)(0)");
        let computed = compile(src, false);
        PLANT.with(|p| *p.borrow_mut() = None);
        assert_eq!(links, ["tan"]);
        let red = red.expect("a gained reach with the guess alone: RED");
        assert!(red.starts_with("crm-unlinked: tan (reached by"), "{red}");
        let absent = absent.expect("an absent routine: a keyed error");
        assert!(absent.starts_with("crm-unlinked: nosuch "), "{absent}");
        let computed = computed.expect("a computed name: a keyed error");
        assert!(
            computed.starts_with("crm-unlinked: <computed>: "),
            "{computed}"
        );
    }

    /// Every export of the runtime's entry points, referenced beside every keyed-table key: no gap is left after the
    /// links the judge asks for, so no helper of the package can reach a routine its module does not link.
    #[test]
    fn every_runtime_export_reaches_only_linked_routines() {
        let mut keys = BTreeSet::new();
        for p in package_files().keys().filter(|p| p.ends_with(".js")) {
            if let Some(f) = index(p) {
                keys.extend(f.tables.values().flatten().map(|(k, _)| k.clone()));
            }
        }
        let keys: Vec<String> = keys.iter().map(|k| format!("\"{k}\"")).collect();
        let (mut helpers, mut reaching) = (0, 0);
        for (exp, _) in export_map() {
            let spec = format!("pyths-runtime{}", &exp[1..]);
            if spec.contains('*') || spec.starts_with(CRM_LINK_PREFIX) {
                continue;
            }
            let Some(p) = resolve_spec(None, &spec) else {
                continue;
            };
            let mut names = BTreeSet::new();
            all_exports(&p, &mut names, 0);
            names.remove("__crm"); // the lookup itself: as a value it has no routine name
            for n in names {
                let body = format!(
                    "import {{ {n} as $h }} from \"{spec}\";\nconst x = [$h, {}];\n",
                    keys.join(", ")
                );
                let judge = |js: &str| {
                    let t = js_tokenize(js).unwrap();
                    let found = crate::module_sink::module_imports(js, &t).unwrap();
                    unlinked(js, &t, &found.imports)
                };
                let gap = judge(&body);
                assert!(gap.errors.is_empty(), "{spec} {n}: {:?}", gap.errors);
                let links: String = (gap.link.iter())
                    .map(|r| format!("import \"{CRM_LINK_PREFIX}{r}\";\n"))
                    .collect();
                assert!(
                    judge(&format!("{links}{body}")).link.is_empty(),
                    "{spec} {n}"
                );
                helpers += 1;
                reaching += usize::from(!gap.link.is_empty());
            }
        }
        assert!(
            helpers > 500 && reaching > 100,
            "{helpers} helpers, {reaching} reach a routine"
        );
    }

    /// A property the program names `__crm` is not the runtime's helper; the helper read off a namespace import is.
    #[test]
    fn a_property_named_crm_is_not_the_helper() {
        for inline in [false, true] {
            for src in [
                "class A: pass\na = A()\na.__crm = 3\nprint(a.__crm)\n",
                "class A: pass\na = A()\na.__crm = lambda x: x\nprint(a.__crm('tan'))\n",
                "def g(**k):\n    return k\nprint(g(__crm=1))\n",
                "def g(__crm):\n    return __crm\nprint(g(__crm=2))\n",
            ] {
                assert_eq!(compile(src, inline), None, "{src} inline={inline}");
                assert!(links_of(src, inline).is_empty(), "{src} inline={inline}");
            }
        }
        let ns = "import * as $ops from \"pyths-runtime\";\n";
        assert!(reached_routines(&format!("{ns}$ops.__crm(x)(0);\n")).is_err());
        assert!(reached_routines("const t = { __crm };\n").is_err());
        let value = reached_routines("const t = { __crm: __crm(\"tan\") };\n").unwrap();
        assert!(value.contains("tan"), "{value:?}");
    }

    /// The module's whole text is the root (the eager class): every expression the module evaluates at load
    /// (an object literal's value, a computed key, a default export, a class's static field / static block /
    /// heritage, a call in any initializer, a top-level call) and every statement that only defines code (a
    /// function declaration, a method) reaches its `__crm` call: unlinked, RED; linked, GREEN.
    #[test]
    fn every_eager_form_of_the_module_is_reached() {
        for inline in [false, true] {
            for body in [
                "const unused = __crm(\"tan\")(0);\n",
                "let unused2 = [__crm(\"tan\")(0)];\n",
                "class K { static x = __crm(\"tan\")(0); }\n",
                "__crm(\"tan\")(0);\n",
                "const unused3 = { __value__: __crm(\"tan\")(0) };\n",
                "const unused4 = { [__crm(\"tan\")(0)]: 1 };\n",
                "export default __crm(\"tan\")(0);\n",
                "class K2 { static { __crm(\"tan\")(0); } }\n",
                "class K3 extends (__crm(\"tan\")(0), Object) {}\n",
                "class K4 { [__crm(\"tan\")(0)]() {} }\n",
                "class K5 { __pow__() { return __crm(\"tan\")(0); } }\n",
                "let u5 = 1, u6 = f(__crm(\"tan\")(0));\n",
                "function g() { return __crm(\"tan\")(0); }\n",
                "const h = () => __crm(\"tan\")(0);\n",
            ] {
                let e = with_body("print(1)\n", inline, body)
                    .unwrap_or_else(|| panic!("{body} inline={inline}: not RED"));
                assert!(
                    e.contains("does not link") && e.contains("tan (reached by"),
                    "{e}"
                );
                // the paired GREEN row: the same text with the routine linked
                let linked = format!("import \"pyths-runtime/crm/tan\";\n{body}");
                assert_eq!(
                    with_body("print(1)\n", inline, &linked),
                    None,
                    "{body} linked inline={inline}"
                );
            }
        }
    }

    /// A runtime member the module references from any statement (here an uncalled function and an object
    /// value) is entered: `pyPow` reaches `__crm("pow")` across files.
    #[test]
    fn a_runtime_member_referenced_anywhere_is_reached() {
        for inline in [false, true] {
            for body in [
                "import { pyPow as $p1 } from \"pyths-runtime\";\nfunction g1() { return $p1(2.0, 0.5); }\n",
                "import { pyPow as $p2 } from \"pyths-runtime\";\nconst t2 = { __value__: $p2 };\n",
            ] {
                let e = with_body("print(1)\n", inline, body)
                    .unwrap_or_else(|| panic!("{body} inline={inline}: not RED"));
                assert!(e.contains("pow (reached by"), "{e}");
                let linked = format!("import \"pyths-runtime/crm/pow\";\n{body}");
                assert_eq!(with_body("print(1)\n", inline, &linked), None, "{body}");
            }
        }
    }

    /// Codex r2 F3 (runtime side): `math.pow` and `operator.pow` reach `__crm("pow")` only through another runtime
    /// file (`math.js:pow` -> `operators.js:__crmPow`; `operator.js:pow` -> `operators.js:pyPow`): with the `pow`
    /// link dropped, RED; with it, GREEN.
    #[test]
    fn a_cross_file_helper_is_reached() {
        for inline in [false, true] {
            for src in [
                "import math\nprint(math.pow(2, 0.5))\n",
                "import operator\nprint(operator.pow(2.0, 0.5))\n",
                "from math import pow\nprint(pow(2.0, 0.5))\n",
            ] {
                assert_eq!(compile(src, inline), None, "{src} inline={inline}");
                let e = with_drop("pow", src, inline)
                    .unwrap_or_else(|| panic!("{src} inline={inline}: drop pow not RED"));
                assert!(e.contains("pow (reached by"), "{e}");
            }
        }
    }

    /// Codex r2 F4: only a static import declaration links a routine. A dynamic `import("pyths-runtime/crm/tan")`
    /// (which may never run) does not: RED. The static form of the same link is GREEN.
    #[test]
    fn a_dynamic_import_does_not_link() {
        for inline in [false, true] {
            let e = with_body(
                "print(1)\n",
                inline,
                "if (false) import(\"pyths-runtime/crm/tan\");\n__crm(\"tan\")(0);\n",
            )
            .unwrap_or_else(|| panic!("dynamic link inline={inline}: not RED"));
            assert!(e.contains("tan (reached by"), "{e}");
            assert_eq!(
                with_body(
                    "print(1)\n",
                    inline,
                    "import \"pyths-runtime/crm/tan\";\n__crm(\"tan\")(0);\n"
                ),
                None,
                "inline={inline}"
            );
        }
    }
}
