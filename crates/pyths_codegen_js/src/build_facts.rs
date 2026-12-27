//! 609c (spec 15-10-26-lib-builtin-subclass) D5 — THE build fact `subclass-possible(B)` and THE
//! one syntactic pre-scan that computes it.
//!
//! **The fact.** `subclass-possible(B)` is true iff a module in the build defines a class whose
//! base is `B` statically, or whose base the pre-scan cannot resolve inside the build (a call
//! result, a variable), which counts for every subclassable base. It is decided ONCE, at compile
//! time, and read by the codegen's lowering table (`lowering_table.rs`): a lowering that would
//! skip a user override or misread a box (`.length`, `===`, spreads, native `for…of`, native
//! renames, bare arithmetic) is emitted only while the fact for its base is false.
//!
//! **Static base** (D5): a base expression the pre-scan resolves syntactically to
//!   (i)   an unshadowed builtin type name (`list`, `tuple`, `dict`, `str`, `int`, `float`, `set`,
//!         `frozenset`, `bytes`, `bytearray`, `complex`);
//!   (ii)  a runtime stdlib class whose CPython MRO holds a builtin: `OrderedDict`, `defaultdict`,
//!         `Counter` → dict; a `namedtuple(...)` / `typing.NamedTuple` class → tuple; `IntEnum`,
//!         `IntFlag` → int and `StrEnum` → str;
//!   (iii) a class of the build whose static bases reach (i) or (ii) (fixed point over the build).
//! A base imported from OUTSIDE the build (a JS / npm module such as `React.Component`, a prebuilt
//! library) is not a builtin base and sets no fact: if its resolved solid base at class creation
//! is a builtin, the runtime's load-time registry (I7′) decides, loudly.
//!
//! **The build** is chosen by the driver (D5): the project for `pyths` on a project and for the
//! two plugins (which pre-scan every `.ps` module before the first transform and pass the result
//! through `--build-facts`), the module graph for `pyths bundle`, and the file itself (plus an
//! optional explicit `--build-facts`) for a single-file `pyths compile`. Every emission also ORs in
//! its own module's scan, so a module is never compiled under a fact its own source contradicts.

use pyths_syntax::ast::*;
use std::cell::RefCell;
use std::collections::{BTreeSet, HashMap, HashSet};

/// The builtin bases a user class may subclass (CPython refuses `bool`; it is never a fact).
pub const SUBCLASSABLE_BASES: &[&str] = &[
    "list",
    "tuple",
    "dict",
    "str",
    "int",
    "float",
    "set",
    "frozenset",
    "bytes",
    "bytearray",
    "complex",
];

/// D5 (ii): the runtime stdlib classes whose CPython MRO contains a builtin base.
fn stdlib_builtin_base(module: &str, name: &str) -> Option<&'static str> {
    match (module, name) {
        ("collections", "OrderedDict" | "defaultdict" | "Counter") => Some("dict"),
        ("collections", "namedtuple") => Some("tuple"),
        ("typing", "NamedTuple") => Some("tuple"),
        ("enum", "IntEnum" | "IntFlag") => Some("int"),
        ("enum", "StrEnum") => Some("str"),
        _ => None,
    }
}

/// The set of bases whose `subclass-possible` fact is true for the build.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BuildFacts {
    possible: BTreeSet<&'static str>,
}

impl BuildFacts {
    pub fn none() -> Self {
        Self::default()
    }
    pub fn all() -> Self {
        Self {
            possible: SUBCLASSABLE_BASES.iter().copied().collect(),
        }
    }
    pub fn is_possible(&self, base: &str) -> bool {
        self.possible.contains(base)
    }
    pub fn any(&self) -> bool {
        !self.possible.is_empty()
    }
    pub fn insert(&mut self, base: &str) {
        if let Some(b) = SUBCLASSABLE_BASES.iter().find(|b| **b == base) {
            self.possible.insert(b);
        }
    }
    pub fn union(&mut self, other: &BuildFacts) {
        self.possible.extend(other.possible.iter().copied());
    }
    pub fn bases(&self) -> impl Iterator<Item = &&'static str> {
        self.possible.iter()
    }
    /// The canonical text form: `none`, or the true bases comma-joined in table order.
    /// It is what `--build-facts` reads, what the plugins pass, and what the incremental cache
    /// key carries (D5: a module cached under one fact value is never served under another).
    pub fn to_spec(&self) -> String {
        if self.possible.is_empty() {
            return "none".to_string();
        }
        SUBCLASSABLE_BASES
            .iter()
            .filter(|b| self.possible.contains(**b))
            .copied()
            .collect::<Vec<_>>()
            .join(",")
    }
    /// Parse `none` / `all` / a comma list of bases (`list,str`). Unknown names are an error.
    pub fn parse_spec(spec: &str) -> Result<Self, String> {
        let s = spec.trim();
        if s.is_empty() || s == "none" {
            return Ok(Self::none());
        }
        if s == "all" {
            return Ok(Self::all());
        }
        let mut f = Self::none();
        for part in s.split(',') {
            let p = part.trim();
            if p.is_empty() {
                continue;
            }
            if !SUBCLASSABLE_BASES.contains(&p) {
                return Err(format!(
                    "--build-facts: `{p}` is not a subclassable builtin base (one of {})",
                    SUBCLASSABLE_BASES.join(", ")
                ));
            }
            f.insert(p);
        }
        Ok(f)
    }
}

thread_local! {
    /// The build's facts, set ONCE by the driver before emission (the CLI after its pre-scan).
    /// `None` = no driver-level scan (a library caller): emission uses its own module's scan.
    static BUILD_FACTS: RefCell<Option<BuildFacts>> = const { RefCell::new(None) };
}

/// Install the build facts every subsequent emission on this thread reads.
pub fn set_build_facts(f: Option<BuildFacts>) {
    BUILD_FACTS.with(|c| *c.borrow_mut() = f);
}

/// The build facts installed by the driver, if any.
pub fn current_build_facts() -> Option<BuildFacts> {
    BUILD_FACTS.with(|c| c.borrow().clone())
}

/// How one base expression of a class resolves (D5).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BaseRef {
    /// (i)/(ii): a builtin base, directly or through a stdlib class.
    Builtin(&'static str),
    /// (iii): a class name to resolve inside the build (`module` = None: this module).
    Class {
        module: Option<String>,
        name: String,
    },
    /// Outside the build (a JS host / npm / prebuilt-library base): sets no fact.
    Host,
    /// Not a subclassable base at all (`object`, an exception class, `Generic`, …).
    NotBuiltin,
    /// Cannot be resolved syntactically: counts for every base.
    Dynamic,
}

/// One module's pre-scan: its classes (name → resolved bases) and the facts it sets directly.
#[derive(Debug, Clone, Default)]
pub struct ModuleScan {
    pub classes: Vec<(String, Vec<BaseRef>)>,
}

/// The module-level name environment the base resolution reads.
struct Env {
    /// `from m import n [as a]` → a ↦ (m, n, level)
    from_imports: HashMap<String, (String, String, u32)>,
    /// `import m [as a]` → a ↦ m
    module_imports: HashMap<String, String>,
    /// names bound by a class statement anywhere in the module
    class_names: HashSet<String>,
    /// names bound any other way (assignment, def, param, for/with/except target, …)
    other_bound: HashSet<String>,
}

fn collect_env(body: &[Stmt], env: &mut Env) {
    for s in body {
        match &s.kind {
            StmtKind::ImportFrom {
                module,
                names,
                level,
            } => {
                for a in names {
                    let local = a.alias.clone().unwrap_or_else(|| a.name.clone());
                    env.from_imports
                        .insert(local, (module.clone(), a.name.clone(), *level));
                }
            }
            StmtKind::Import { names } => {
                for a in names {
                    let local = a
                        .alias
                        .clone()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or(&a.name).to_string());
                    env.module_imports
                        .insert(local, a.module_path().to_string());
                }
            }
            StmtKind::ClassDef { name, body, .. } => {
                env.class_names.insert(name.clone());
                collect_env(body, env);
            }
            StmtKind::FuncDef {
                name, body, params, ..
            } => {
                env.other_bound.insert(name.clone());
                for p in params {
                    env.other_bound.insert(p.name.clone());
                }
                collect_env(body, env);
            }
            StmtKind::Assign { targets, .. } => {
                for t in targets {
                    bind_target(t, &mut env.other_bound);
                }
            }
            StmtKind::AugAssign { target, .. } => bind_target(target, &mut env.other_bound),
            StmtKind::For { target, .. } => bind_target(target, &mut env.other_bound),
            _ => {}
        }
        pyths_syntax::walk::for_each_child_body(s, &mut |b| collect_env(b, env));
    }
}

fn bind_target(t: &Expr, out: &mut HashSet<String>) {
    match &t.kind {
        ExprKind::Name(n) => {
            out.insert(n.clone());
        }
        ExprKind::Tuple(xs) | ExprKind::List(xs) => {
            for x in xs {
                bind_target(x, out);
            }
        }
        ExprKind::Starred(inner) => bind_target(inner, out),
        _ => {}
    }
}

impl Env {
    fn resolve_name(&self, n: &str) -> BaseRef {
        if self.class_names.contains(n) {
            return BaseRef::Class {
                module: None,
                name: n.to_string(),
            };
        }
        if let Some((m, orig, level)) = self.from_imports.get(n) {
            if *level == 0 {
                if let Some(b) = stdlib_builtin_base(m, orig) {
                    return BaseRef::Builtin(b);
                }
            }
            if *level > 0 || !is_known_external(m) {
                // a sibling / project module: resolved inside the build (Host if it is not one)
                return BaseRef::Class {
                    module: Some(m.rsplit('.').next().unwrap_or(m).to_string()),
                    name: orig.clone(),
                };
            }
            return BaseRef::Host;
        }
        if self.other_bound.contains(n) || self.module_imports.contains_key(n) {
            return BaseRef::Dynamic;
        }
        if SUBCLASSABLE_BASES.contains(&n) {
            // the builtin type name itself (never `bool`: CPython refuses it at class creation)
            return BaseRef::Builtin(SUBCLASSABLE_BASES.iter().find(|b| **b == n).unwrap());
        }
        BaseRef::NotBuiltin
    }

    fn resolve(&self, e: &Expr) -> BaseRef {
        match &e.kind {
            ExprKind::Name(n) => self.resolve_name(n),
            // `list[int]`, `Generic[T]`: the subscripted value decides.
            ExprKind::Subscript { value, .. } => self.resolve(value),
            ExprKind::Attribute { value, attr, .. } => {
                if let ExprKind::Name(m) = &value.kind {
                    if let Some(module) = self.module_imports.get(m) {
                        if let Some(b) = stdlib_builtin_base(module, attr) {
                            return BaseRef::Builtin(b);
                        }
                        if is_known_external(module) {
                            return BaseRef::Host;
                        }
                        return BaseRef::Class {
                            module: Some(module.rsplit('.').next().unwrap_or(module).to_string()),
                            name: attr.clone(),
                        };
                    }
                    if let Some((src, _orig, 0)) = self.from_imports.get(m) {
                        // `from pkg import mod; class X(mod.Base)` — a JS host namespace
                        // (`import React from "react"` lowers to a from-import) is outside the build
                        if is_known_external(src) {
                            return BaseRef::Host;
                        }
                    }
                }
                BaseRef::Dynamic
            }
            ExprKind::Call { func, .. } => {
                // `namedtuple("P", "x y")` / `collections.namedtuple(...)` / `NamedTuple("P", …)`
                let callee = match &func.kind {
                    ExprKind::Name(n) => self
                        .from_imports
                        .get(n)
                        .map(|(m, o, _)| (m.as_str(), o.as_str())),
                    ExprKind::Attribute { value, attr, .. } => match &value.kind {
                        ExprKind::Name(m) => self
                            .module_imports
                            .get(m)
                            .map(|module| (module.as_str(), attr.as_str())),
                        _ => None,
                    },
                    _ => None,
                };
                match callee.and_then(|(m, n)| stdlib_builtin_base(m, n)) {
                    Some(b) => BaseRef::Builtin(b),
                    None => BaseRef::Dynamic,
                }
            }
            _ => BaseRef::Dynamic,
        }
    }
}

/// A module the build never contains: the runtime's stdlib modules and JS host packages
/// (an npm specifier: it contains `/`, starts with `@`, or names a known host module).
fn is_known_external(m: &str) -> bool {
    let head = m.split('.').next().unwrap_or(m);
    crate::cpython_stdlib_names::is_cpython_stdlib_module(head)
        || m.contains('/')
        || m.starts_with('@')
        || matches!(
            head,
            "react" | "react_dom" | "js" | "pyths" | "pythscribe" | "next" | "vue" | "dom" | "web"
        )
}

/// Pre-scan one module (D5): every class statement at any depth, each base resolved.
/// A 3-argument `type(name, bases, dict)` call builds a class whose bases the pre-scan cannot
/// see, so it records a Dynamic class.
pub fn scan_module(module: &Module) -> ModuleScan {
    let mut env = Env {
        from_imports: HashMap::new(),
        module_imports: HashMap::new(),
        class_names: HashSet::new(),
        other_bound: HashSet::new(),
    };
    collect_env(&module.body, &mut env);
    let mut scan = ModuleScan::default();
    scan_body(&module.body, &env, &mut scan);
    scan
}

fn scan_body(body: &[Stmt], env: &Env, scan: &mut ModuleScan) {
    for s in body {
        if let StmtKind::ClassDef {
            name, bases, body, ..
        } = &s.kind
        {
            let refs = bases.iter().map(|b| env.resolve(b)).collect();
            scan.classes.push((name.clone(), refs));
            scan_body(body, env, scan);
        }
        if let StmtKind::FuncDef { body, .. } = &s.kind {
            scan_body(body, env, scan);
        }
        pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
            pyths_syntax::walk::walk_expr(e, &mut |x| {
                if let ExprKind::Call { func, args, .. } = &x.kind {
                    if matches!(&func.kind, ExprKind::Name(n) if n == "type"
                        && !env.other_bound.contains("type") && !env.class_names.contains("type"))
                        && args.len() == 3
                    {
                        scan.classes
                            .push(("<type()>".to_string(), vec![BaseRef::Dynamic]));
                    }
                }
            })
        });
        pyths_syntax::walk::for_each_child_body(s, &mut |b| scan_body(b, env, scan));
    }
}

/// Combine the build's module scans into its facts (D5 (iii): a fixed point over the build's
/// class graph). `scans` pairs each module's import name (its file stem) with its scan.
pub fn combine(scans: &[(String, ModuleScan)]) -> BuildFacts {
    let mut facts = BuildFacts::none();
    // (module, class) → the builtin bases it reaches (memoised fixed point)
    let index: HashMap<(&str, &str), &Vec<BaseRef>> = scans
        .iter()
        .flat_map(|(m, s)| {
            s.classes
                .iter()
                .map(move |(c, refs)| ((m.as_str(), c.as_str()), refs))
        })
        .collect();
    fn reach(
        module: &str,
        refs: &[BaseRef],
        index: &HashMap<(&str, &str), &Vec<BaseRef>>,
        seen: &mut HashSet<(String, String)>,
        out: &mut BuildFacts,
    ) {
        for r in refs {
            match r {
                BaseRef::Builtin(b) => out.insert(b),
                BaseRef::Dynamic => out.union(&BuildFacts::all()),
                // V5x control (i): the `js_609c_host_base_is_builtin` test fault counts a JS host
                // base as a builtin base (it then sets every fact) -- the mutant that must go RED
                BaseRef::Host if crate::test_faults::is_active("js_609c_host_base_is_builtin") => {
                    out.union(&BuildFacts::all())
                }
                BaseRef::Host | BaseRef::NotBuiltin => {}
                BaseRef::Class { module: m, name } => {
                    let tm = m.as_deref().unwrap_or(module);
                    if !seen.insert((tm.to_string(), name.clone())) {
                        continue;
                    }
                    if let Some(next) = index.get(&(tm, name.as_str())) {
                        reach(tm, next, index, seen, out);
                    }
                    // a class of a module outside the build: a Host base (no fact; I7′ decides)
                }
            }
        }
    }
    for (m, s) in scans {
        for (_c, refs) in &s.classes {
            let mut seen = HashSet::new();
            reach(m, refs, &index, &mut seen, &mut facts);
        }
    }
    facts
}

/// The facts a single module sets by itself (the floor every emission ORs in).
pub fn module_facts(module: &Module) -> BuildFacts {
    combine(&[("<self>".to_string(), scan_module(module))])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn facts(src: &str) -> String {
        let m = pyths_parser::parse(src).expect("parse");
        module_facts(&m).to_spec()
    }

    #[test]
    fn direct_builtin_bases_set_their_fact() {
        assert_eq!(facts("class L(list):\n    pass\n"), "list");
        assert_eq!(
            facts("class S(str):\n    pass\nclass D(dict):\n    pass\n"),
            "dict,str"
        );
        assert_eq!(
            facts("class X:\n    pass\nclass E(Exception):\n    pass\n"),
            "none"
        );
        // bool is refused by CPython at class creation: never a fact
        assert_eq!(facts("class B(bool):\n    pass\n"), "none");
    }

    #[test]
    fn transitive_and_stdlib_bases() {
        assert_eq!(
            facts("class A(list):\n    pass\nclass B(A):\n    pass\n"),
            "list"
        );
        assert_eq!(
            facts("from collections import OrderedDict\nclass C(OrderedDict):\n    pass\n"),
            "dict"
        );
        assert_eq!(
            facts(
                "from collections import namedtuple\nclass P(namedtuple('P', 'x y')):\n    pass\n"
            ),
            "tuple"
        );
        assert_eq!(
            facts("import collections\nclass C(collections.Counter):\n    pass\n"),
            "dict"
        );
    }

    #[test]
    fn dynamic_base_sets_every_fact_host_base_sets_none() {
        assert_eq!(
            facts("def f():\n    return list\nclass X(f()):\n    pass\n"),
            "list,tuple,dict,str,int,float,set,frozenset,bytes,bytearray,complex"
        );
        assert_eq!(
            facts("B = list\nclass X(B):\n    pass\n"),
            "list,tuple,dict,str,int,float,set,frozenset,bytes,bytearray,complex"
        );
        assert_eq!(
            facts("from react import Component\nclass X(Component):\n    pass\n"),
            "none"
        );
        assert_eq!(
            facts("import react\nclass X(react.Component):\n    pass\n"),
            "none"
        );
        assert_eq!(
            facts("X = type('X', (list,), {})\n"),
            "list,tuple,dict,str,int,float,set,frozenset,bytes,bytearray,complex"
        );
    }

    #[test]
    fn shadowed_builtin_name_is_the_users() {
        // a user class NAMED list is a class of the build, not the builtin
        assert_eq!(
            facts("class list:\n    pass\nclass X(list):\n    pass\n"),
            "none"
        );
    }

    #[test]
    fn cross_module_resolution() {
        let a = pyths_parser::parse("class L(list):\n    pass\n").unwrap();
        let b = pyths_parser::parse("from .a import L\nclass M(L):\n    pass\n").unwrap();
        let f = combine(&[("a".into(), scan_module(&a)), ("b".into(), scan_module(&b))]);
        assert_eq!(f.to_spec(), "list");
        // b alone (a outside the build): the base is not resolvable to a builtin -> no fact
        let f2 = combine(&[("b".into(), scan_module(&b))]);
        assert_eq!(f2.to_spec(), "none");
    }

    #[test]
    fn spec_round_trip() {
        assert_eq!(
            BuildFacts::parse_spec("str, list").unwrap().to_spec(),
            "list,str"
        );
        assert_eq!(BuildFacts::parse_spec("none").unwrap().to_spec(), "none");
        assert!(BuildFacts::parse_spec("bool").is_err());
    }
}
