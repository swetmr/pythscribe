//! #534 C6 (requirements §4.10 mechanism 2b, J22): THE link collector of the correctly rounded routines.
//!
//! It is the FIRST GUESS of the link set, never the authority: `JsCodegen::finish_layout` adds every routine the
//! finished text reaches and this collector missed (`crm_reach::unlinked`), so a rule missing below costs one more
//! layout, not a missing link.
//!
//! `crm_deps(module)` is the set of CORE-MATH routines an emitted module can reach. It is a CONSERVATIVE
//! over-approximation keyed on REFERENCES, never on static types (the JS backend does not enforce
//! annotations): a reference it misses is still LOUD at run time (`operators.js::__crm` raises
//! `PythscribeRefused("crm-unlinked: <f>")`, NC-C24 (f)), never a host value, and a reference it adds only
//! costs that routine's bytes. Every scope is walked (nested `def` / `class` / `lambda` / comprehension
//! bodies included), through the exhaustive `pyths_syntax::walk` traversal.
//!
//! The rules (requirements §4.10 2b):
//! * `pow` for every `**` / `**=` except `<int literal> ** <int literal>` (constant and exact), for every
//!   reference to the name `pow` (builtin or `from math|operator import pow`), `math.pow`, `operator.pow`
//!   / `operator.ipow`, any `__pow__` / `__rpow__` / `__ipow__` attribute, and (review r3, codex B1) any
//!   STRING LITERAL spelling one of those dunders anywhere in the module (`getattr(float, "__pow__")`,
//!   a dict key, a `__getattribute__` argument): the literal is treated exactly like the attribute form.
//!   A COMPUTED name is NOT linked (`getattr(float, "__" + "pow__")`, `"__%s__" % "pow"`): it stays the
//!   loud `crm-unlinked: pow` refusal at the call, the deliberate last resort (docs/known-limitations.md
//!   D11). Widening to "any dynamic `getattr` links everything" would break the +0 byte rule for the
//!   CR-free programs that use `getattr`;
//! * `<f>` for every reference to `math.<f>` (and a `from math import <f> [as a]` binding) in the §3.1 set,
//!   `math.log` with a base included (`log`);
//! * all 12 when the `math` module object escapes as a value (passed, stored, returned, a dunder
//!   attribute such as `__dict__`, `getattr` / `vars` on it), on `from math import *`, and on a dynamic
//!   import (`__import__`, `importlib`); `pow` when `operator` escapes or is star-imported;
//! * [`RANDOM_ROUTINES`] for every module that imports `random` (`import random [as r]`, `from random
//!   import ...`): its distribution transforms raise to real powers through the runtime's power authority
//!   and make CPython's libm calls (`log log2 exp sin cos acos`) through `__crm` (review r1 S1).
//!
//! Review r2 (codex B1/B2) -- the ONE authority and the union rule:
//! * WHICH stdlib module an import binds is decided by [`crate::emit::stdlib_module_of`], the SAME function
//!   the emitter's import arms call: `math`, `pyths.math`, `from pyths import math` and `import pyths.math`
//!   (the `pyths` head graft) are one module. The collector never spells a module name of its own.
//! * WHAT a local name means is the UNION over every scope of the module: `f` bound by `from math import exp
//!   as f` in one function and by `from math import log as f` in another links BOTH (B1); `m` bound to
//!   `math` anywhere makes every `m.<f>` a link and every `m`-as-a-value an escape. Over-linking only costs
//!   bytes; a reference the collector misses is still LOUD (`crm-unlinked`), never host math.
//!
//! Complex, `cmath` and the P6 functions (`expm1 log1p sinh cosh tanh asinh acosh atanh`) link nothing
//! (requirements X1, X2, X5).

use std::collections::{BTreeSet, HashMap, HashSet};

use pyths_syntax::ast::{Expr, ExprKind, Module, Stmt, StmtKind};
use pyths_syntax::operators::{AugAssignOp, BinOp};
use pyths_syntax::walk;

use crate::emit::{is_stdlib_package, stdlib_module_of};

/// The §3.1 binary64 routines, in the runtime's canonical order (the `crm/<f>.js` modules).
pub const CRM_ROUTINES: &[&str] = &[
    "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow",
];

/// The power dunders: an attribute of this name, or a string literal spelling it, links `pow` (review r3
/// B1). Read by the link-surface boundary test (`tests/crm_link_surface.rs`) as the quoted-literal rule.
pub const POW_DUNDERS: &[&str] = &["__pow__", "__rpow__", "__ipow__"];

/// The routines an `import random` links (CPython's `random.py` libm calls + `m_lgamma` / `m_sinpi`, and `**`
/// through the power authority). The LINK list only: what a module must link is computed from the code it
/// reaches by the final-module sink (`crm_reach`), never from this list.
pub const RANDOM_ROUTINES: &[&str] = &["exp", "log", "log2", "sin", "cos", "acos", "pow"];

const OPERATOR_POW_NAMES: &[&str] = &["pow", "ipow", "__pow__", "__ipow__"];

#[derive(Default)]
struct Collector {
    /// local name -> every stdlib module (`math` / `operator`) ANY import in the module binds to it
    /// (`import math as m`, `import pyths.math as m`, `from pyths import math as m`); a union over scopes.
    aliases: HashMap<String, BTreeSet<&'static str>>,
    /// the heads of alias-less dotted imports (`import pyths.math` binds `pyths`; `pyths.math` is the module)
    pkg_heads: HashSet<String>,
    /// the dotted names of those imports (`pyths.stdlib.math`): the modules grafted under each head
    grafts: Vec<String>,
    /// local name -> every routine ANY `from math|operator import <f> [as a]` in the module binds to it
    from_names: HashMap<String, BTreeSet<&'static str>>,
    out: BTreeSet<&'static str>,
}

fn routine(name: &str) -> Option<&'static str> {
    CRM_ROUTINES.iter().copied().find(|r| *r == name)
}

/// Every statement of `body`, in every scope (nested function and class bodies included).
fn walk_all_stmts<'a>(body: &'a [Stmt], f: &mut dyn FnMut(&'a Stmt)) {
    walk::walk_stmts(body, &mut |s| {
        f(s);
        if let StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } = &s.kind {
            walk_all_stmts(body, f);
        }
    });
}

impl Collector {
    fn all(&mut self) {
        self.out.extend(CRM_ROUTINES.iter().copied());
    }

    fn random(&mut self) {
        self.out.extend(RANDOM_ROUTINES.iter().copied());
    }

    /// A local name is bound to stdlib module `m` (by any import form, in any scope).
    fn bind_module(&mut self, local: String, m: &'static str) {
        match m {
            "math" | "operator" => {
                self.aliases.entry(local).or_default().insert(m);
            }
            "random" => self.random(), // the module's own code reaches the routines
            _ => {}
        }
    }

    /// `from <m> import <name> [as local]` for stdlib module `m`.
    fn bind_member(&mut self, m: &'static str, name: &str, local: String) {
        match m {
            "math" => {
                if name == "*" {
                    self.all();
                } else if let Some(r) = routine(name) {
                    self.from_names.entry(local).or_default().insert(r);
                }
            }
            "operator" => {
                if name == "*" {
                    self.out.insert("pow");
                } else if OPERATOR_POW_NAMES.contains(&name) {
                    self.from_names.entry(local).or_default().insert("pow");
                }
            }
            "random" => self.random(),
            _ => {}
        }
    }

    /// Module `m` is referenced as `<m>.<attr>` (an attribute base, not an escaping value).
    fn module_attr(&mut self, m: &str, attr: &str) {
        match m {
            "math" => {
                if let Some(r) = routine(attr) {
                    self.out.insert(r);
                } else if attr.starts_with("__") {
                    self.all(); // `math.__dict__` and friends: the module escapes
                }
            }
            "operator" => {
                if OPERATOR_POW_NAMES.contains(&attr) || attr.starts_with("__") {
                    self.out.insert("pow");
                }
            }
            _ => {}
        }
    }

    /// Module `m` escapes as a value (passed, stored, `getattr`'d ...).
    fn module_escapes(&mut self, m: &str) {
        match m {
            "math" => self.all(),
            "operator" => {
                self.out.insert("pow");
            }
            _ => {}
        }
    }

    fn imports(&mut self, s: &Stmt) {
        match &s.kind {
            StmtKind::Import { names } => {
                for a in names {
                    // The module imported (`a.name` is the dotted name as bound).
                    let module = a.module_path();
                    if module == "importlib" || module.starts_with("importlib.") {
                        self.all();
                        continue;
                    }
                    match (&a.alias, stdlib_module_of(module)) {
                        (Some(alias), Some(m)) => self.bind_module(alias.clone(), m),
                        (None, Some(m)) if !a.name.contains('.') => {
                            self.bind_module(a.name.clone(), m)
                        }
                        (None, Some(m)) => {
                            // `import pyths.math`: CPython binds the HEAD (`pyths`); the emitter grafts
                            // the namespace onto it (`let pyths = {}; pyths.math = ns`).
                            let head = a.name.split('.').next().unwrap_or(&a.name).to_string();
                            self.pkg_heads.insert(head);
                            self.grafts.push(a.name.clone());
                            if m == "random" {
                                self.random();
                            }
                        }
                        (_, None) => {}
                    }
                }
            }
            StmtKind::ImportFrom {
                module,
                names,
                level: 0,
            } => {
                if module == "importlib" || module.starts_with("importlib.") {
                    self.all();
                } else if is_stdlib_package(module) {
                    // `from pyths import math [as m]` / `from pyths.stdlib import math`: each NAME is
                    // a module (the emitter's arm), keyed by the resolver
                    for a in names {
                        if let Some(m) = stdlib_module_of(&format!("{module}.{}", a.name)) {
                            self.bind_module(a.alias.clone().unwrap_or_else(|| a.name.clone()), m);
                        }
                    }
                } else if let Some(m) = stdlib_module_of(module) {
                    for a in names {
                        self.bind_member(
                            m,
                            &a.name,
                            a.alias.clone().unwrap_or_else(|| a.name.clone()),
                        );
                    }
                }
            }
            _ => {}
        }
    }

    /// The dotted name of an attribute chain rooted at a package head (`pyths.stdlib.math`), else None.
    fn dotted(&self, e: &Expr) -> Option<String> {
        match &e.kind {
            ExprKind::Name(head) if self.pkg_heads.contains(head) => Some(head.clone()),
            ExprKind::Attribute { value, attr, .. } => {
                self.dotted(value).map(|d| format!("{d}.{attr}"))
            }
            _ => None,
        }
    }

    /// The stdlib module(s) an expression DENOTES when it is used as a module reference: a bound alias
    /// (`m` after `import math as m`) or a package-head attribute chain the resolver maps to a module
    /// (`pyths.math` after `import pyths.math`, `pyths.stdlib.math` after `import pyths.stdlib.math`).
    fn modules_of(&self, e: &Expr) -> Vec<&'static str> {
        match &e.kind {
            ExprKind::Name(n) => self
                .aliases
                .get(n)
                .map(|s| s.iter().copied().collect())
                .unwrap_or_default(),
            ExprKind::Attribute { .. } => self
                .dotted(e)
                .and_then(|d| stdlib_module_of(&d))
                .into_iter()
                .collect(),
            _ => Vec::new(),
        }
    }

    fn stmt(&mut self, s: &Stmt) {
        if let StmtKind::AugAssign {
            op: AugAssignOp::Pow,
            ..
        } = &s.kind
        {
            self.out.insert("pow");
        }
        walk::for_each_stmt_expr(s, &mut |e| self.expr(e));
    }

    fn expr(&mut self, e: &Expr) {
        match &e.kind {
            ExprKind::BinOp {
                left,
                op: BinOp::Pow,
                right,
            } => {
                let const_int = matches!(
                    left.kind,
                    ExprKind::IntLiteral(_) | ExprKind::BigIntLiteral(_)
                ) && matches!(
                    right.kind,
                    ExprKind::IntLiteral(_) | ExprKind::BigIntLiteral(_)
                );
                if !const_int {
                    self.out.insert("pow");
                }
            }
            ExprKind::Attribute { value, attr, .. } => {
                if POW_DUNDERS.contains(&attr.as_str()) {
                    self.out.insert("pow");
                }
                let mods = self.modules_of(value);
                if !mods.is_empty() {
                    for m in mods {
                        self.module_attr(m, attr);
                    }
                    return; // the module is an attribute base here, not an escaping value
                }
                if let Some(d) = self.dotted(e) {
                    // `pyths.<x>[.<y>]` as a VALUE (`m = pyths.math`, `s = pyths.stdlib`): every module
                    // grafted at or under that path escapes
                    let under: Vec<&'static str> = (self.grafts.iter())
                        .filter(|g| g.starts_with(&format!("{d}.")))
                        .chain([&d])
                        .filter_map(|g| stdlib_module_of(g))
                        .collect();
                    for m in under {
                        self.module_escapes(m);
                    }
                    return;
                }
            }
            // review r3 (codex B1): a literal naming a power dunder is the attribute form spelled as a
            // string (`getattr(float, "__pow__")(2.0, 0.5)` reaches the power authority). A computed name
            // (`"__" + "pow__"`) is no literal: not linked, loud at the call.
            ExprKind::StringLiteral(s) if POW_DUNDERS.contains(&s.as_str()) => {
                self.out.insert("pow");
            }
            ExprKind::Name(n) => {
                if n == "pow" {
                    self.out.insert("pow");
                }
                if let Some(rs) = self.from_names.get(n) {
                    self.out.extend(rs.iter().copied());
                }
                if n == "__import__" {
                    self.all();
                }
                if let Some(ms) = self.aliases.get(n) {
                    for m in ms.clone() {
                        self.module_escapes(m); // the module object escapes as a value
                    }
                }
                if self.pkg_heads.contains(n) {
                    self.all(); // `p = pyths`: every module under the head escapes
                }
            }
            _ => {}
        }
        walk::for_each_child_expr(e, &mut |c| self.expr(c));
    }
}

/// The routines module `m` links, in canonical order.
pub fn crm_deps(m: &Module) -> Vec<&'static str> {
    let mut c = Collector::default();
    walk_all_stmts(&m.body, &mut |s| c.imports(s));
    walk_all_stmts(&m.body, &mut |s| c.stmt(s));
    #[cfg(test)]
    let dropped = DROP_ROUTINE.with(|d| d.get());
    #[cfg(not(test))]
    let dropped: Option<&str> = None;
    CRM_ROUTINES
        .iter()
        .copied()
        .filter(|r| c.out.contains(r) && Some(*r) != dropped)
        .collect()
}

#[cfg(test)]
thread_local! {
    /// The link-list control: the collector omits this routine for the compilations on this thread (as if it
    /// had been dropped from `RANDOM_ROUTINES` / the math arm). The sink (`crm_reach`) must then be RED.
    pub(crate) static DROP_ROUTINE: std::cell::Cell<Option<&'static str>> = const { std::cell::Cell::new(None) };
}

/// The module specifier of routine `r`'s link import. The link prologue (`JsCodegen::finish_layout`) is one
/// bare import of it per routine, the module's FIRST import declarations (requirements §4.10 2b "Ordering
/// guarantee"; W-C22, NC-C30).
pub fn link_specifier(r: &str) -> String {
    format!("pyths-runtime/crm/{r}")
}

#[cfg(test)]
// C0 lint: the generated import-form tables below stay at the file end (a pure reorder would collide with
// in-flight branches), so the placement lint is allowed here.
#[allow(clippy::items_after_test_module)]
mod tests {
    use super::*;

    fn deps(src: &str) -> Vec<&'static str> {
        crm_deps(&pyths_parser::parse(src).expect("parse"))
    }

    /// The set `random.js` reaches (its `__crm("<f>")` sites, plus `pow` through the power authority) is
    /// exactly what an `import random` links: a routine random.js calls but the collector does not link
    /// would be a loud `crm-unlinked` at the call (review r1 S1), one linked but unused only costs bytes.
    #[test]
    fn random_routines_match_random_js() {
        let src = include_str!("../../../runtime/src/stdlib/random.js");
        let mut called: BTreeSet<&str> = BTreeSet::new();
        for r in CRM_ROUTINES {
            if src.contains(&format!("__crm(\"{r}\")")) {
                called.insert(r);
            }
        }
        assert!(src.contains("__pyFloatPow") || src.contains("pyPow"));
        called.insert("pow");
        let want: BTreeSet<&str> = RANDOM_ROUTINES.iter().copied().collect();
        assert_eq!(called, want);
    }

    #[test]
    fn every_random_import_form_links_the_random_routines() {
        let want: Vec<&str> = CRM_ROUTINES
            .iter()
            .copied()
            .filter(|r| RANDOM_ROUTINES.contains(r))
            .collect();
        for src in [
            "import random\nprint(random.expovariate(2.0))\n",
            "import random as r\nprint(r.gauss())\n",
            "from random import expovariate\nprint(expovariate(2.0))\n",
            "from random import Random\nprint(Random(7).random())\n",
            "def f():\n    import random\n    return random.random()\n",
        ] {
            assert_eq!(deps(src), want, "{src}");
        }
        // a program that does not import random links nothing on its account
        assert!(deps("x = 1\nprint(x + 2)\n").is_empty());
    }

    #[test]
    fn every_import_form_links_its_routines() {
        for (name, src, want) in IMPORT_FORMS {
            let want: Vec<&str> = CRM_ROUTINES
                .iter()
                .copied()
                .filter(|r| want.contains(r))
                .collect();
            assert_eq!(deps(src), want, "form `{name}`:\n{src}");
        }
        assert!(IMPORT_FORMS.len() >= 30);
    }

    /// The collector reads module identity from `emit::stdlib_module_of` and nothing else: the two
    /// spellings of every stdlib module agree, and a `pyths.<web>` name is no stdlib module.
    #[test]
    fn module_identity_is_the_emitters() {
        for m in ["math", "random", "operator"] {
            assert_eq!(stdlib_module_of(m), Some(m));
            assert_eq!(stdlib_module_of(&format!("pyths.{m}")), Some(m));
        }
        assert_eq!(stdlib_module_of("pyths.router"), None);
        assert_eq!(stdlib_module_of("pyths"), None);
        assert_eq!(stdlib_module_of("mathx"), None);
    }
}

const ALL: &[&str] = CRM_ROUTINES;
const RANDOM: &[&str] = RANDOM_ROUTINES;

/// Review r2 (codex B1/B2): every import form that can reach a routine, with the link set each MUST
/// produce (the reference-keyed over-approximation; a superset is sound, a MISSING routine is the
/// `crm-unlinked` class). Read by the unit SPOT above, by the corpus boundary test
/// (`tests/crm_link_surface.rs`) and mirrored end to end against CPython in
/// `tests/pythscribe/test_crm_js.py::IMPORT_FORMS`.
pub const IMPORT_FORMS: &[(&str, &str, &[&str])] = &[
        ("import_math", "import math\nprint(math.sin(1.0))\n", &["sin"]),
        ("import_as", "import math as m\nprint(m.sin(1.0))\n", &["sin"]),
        ("from_import", "from math import exp\nprint(exp(1.0))\n", &["exp"]),
        ("from_import_as", "from math import exp as e\nprint(e(1.0))\n", &["exp"]),
        ("func_local", "def f():\n    import math\n    return math.exp(1.0)\nprint(f())\n", &["exp"]),
        // B1: the same alias bound to two routines in two scopes links BOTH
        ("same_alias_two_scopes",
         "def a():\n    from math import exp as f\n    return f(1.0)\n\ndef b():\n    from math import log as f\n    return f(2.0)\n\nprint(a())\nprint(b())\n",
         &["exp", "log"]),
        ("same_alias_module_and_operator",
         "def a():\n    import math as m\n    return m.exp(1.0)\n\ndef b():\n    import operator as m\n    return m.pow(2.0, 0.5)\n\nprint(a(), b())\n",
         &["exp", "pow"]),
        ("alias_rebound", "import math as m\nprint(m.exp(1.0))\nm = 3\nprint(m)\n", ALL),
        ("conditional",
         "if len('ab') == 2:\n    import math\ntry:\n    from math import log2 as L\nexcept ImportError:\n    L = None\nprint(math.exp(1.0), L(8.0))\n",
         &["exp", "log2"]),
        // B2: the `pyths` forms are the SAME module (the emitter's authority)
        ("from_pyths_import_math", "from pyths import math\nangle = math.radians(45)\nprint(math.sin(angle))\n", &["sin"]),
        ("from_pyths_import_math_as", "from pyths import math as m\nprint(m.cos(1.0))\n", &["cos"]),
        ("from_pyths_math", "from pyths.math import exp\nprint(exp(1.0))\n", &["exp"]),
        ("from_pyths_math_as", "from pyths.math import exp as e\nprint(e(1.0))\n", &["exp"]),
        ("import_pyths_math_as", "import pyths.math as m\nprint(m.exp(1.0))\n", &["exp"]),
        ("import_pyths_math_noalias", "import pyths.math\nprint(pyths.math.sin(1.0))\n", &["sin"]),
        ("pyths_math_escapes_via_head", "import pyths.math\nm = pyths.math\nprint(m.tan(1.0))\n", ALL),
        ("pyths_head_escapes", "import pyths.math\np = pyths\nprint(p.math.tan(1.0))\n", ALL),
        ("from_pyths_math_star", "from pyths.math import *\nprint(cos(1.0))\n", ALL),
        ("pyths_random_as", "import pyths.random as r\nprint(r.Random(7).expovariate(2.0))\n", RANDOM),
        ("from_pyths_import_random", "from pyths import random\nprint(random.Random(7).expovariate(2.0))\n", RANDOM),
        ("from_pyths_random", "from pyths.random import Random\nprint(Random(7).expovariate(2.0))\n", RANDOM),
        ("pyths_random_noalias", "import pyths.random\npyths.random.seed(7)\nprint(pyths.random.expovariate(2.0))\n", RANDOM),
        ("from_pyths_operator", "from pyths.operator import pow as p\nprint(p(2.0, 0.5))\n", &["pow"]),
        ("import_pyths_operator_as", "import pyths.operator as op\nprint(op.pow(2.0, 0.5))\n", &["pow"]),
        // the power forms
        ("pow_ops", "x = 2.0\nprint(x ** 0.5, pow(x, 0.5), 3 ** -6)\ny = 1.5\ny **= 2.5\nprint(y)\n", &["pow"]),
        ("math_pow", "import math\nprint(math.pow(2.0, 0.5))\n", &["pow"]),
        ("operator_pow", "import operator\nfrom operator import pow as p\nprint(operator.pow(2.0, 0.5), p(2.0, 0.5))\n", &["pow"]),
        // review r3 (codex B1): a power dunder spelled as a string literal is the attribute form
        ("getattr_pow_dunder_float", "print(getattr(float, '__pow__')(2.0, 0.5))\n", &["pow"]),
        ("getattr_pow_dunder_int", "print(getattr(int, '__pow__')(2, -1))\n", &["pow"]),
        ("getattr_rpow_dunder", "print(getattr(float, '__rpow__')(2.0, 9.0))\n", &["pow"]),
        // the reference forms
        ("module_through_var", "import math\nm = math\nprint(m.sin(1.0))\n", ALL),
        ("function_value", "import math\nf = math.exp\ng = f\nprint(g(1.0))\n", &["exp"]),
        ("getattr", "import math\nprint(getattr(math, 'sin')(1.0))\n", ALL),
        ("star", "from math import *\nprint(sin(1.0))\n", ALL),
        ("from_random", "from random import gauss, seed\nseed(7)\nprint(gauss(0.0, 1.0))\n", RANDOM),
        // links nothing: a user shadow without an import, and a CR-free use of math (+0 bytes)
        ("user_shadow", "class math:\n    @staticmethod\n    def sin(x):\n        return 42\nprint(math.sin(1.0))\n", &[]),
        ("no_cr", "import math\nprint(2 * 3, math.floor(2.5), math.sqrt(2.0), 7 // 2, 2 ** 10)\n", &[]),
        ("user_names_only", "exp = [1]\nlog = 2\nprint(exp, log)\n", &[]),
        // review r3 (codex B1): a COMPUTED dunder name links nothing -- the deliberate loud last resort
        // (`crm-unlinked: pow` at the call, pinned end to end by `test_crm_js.py::test_r3_computed_...`);
        // a CR-free program that merely uses `getattr` keeps its +0 bytes
        ("computed_pow_dunder_name", "print(getattr(float, '__' + 'pow__')(2.0, 0.5))\n", &[]),
        ("getattr_no_cr", "print(getattr(float, 'is_integer')(2.0), getattr(str, 'upper')('ab'))\n", &[]),
];
