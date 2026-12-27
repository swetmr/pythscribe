//! Exception classes of the function's own module.
//!
//! CPython raises the object the class NAME is bound to (`Python/ceval.c:do_raise`) and matches a handler by class
//! identity (`Python/errors.c:PyErr_GivenExceptionMatches`). A WebAssembly function holds no class object, so a
//! function that names a class of its module in a `raise` or an `except`, or that can reach such a function, is not
//! compiled to WebAssembly. It runs as JavaScript or Python, where the class is the real one. This is the one place
//! that decides it; a raise of a builtin class is not touched.
use std::collections::{HashMap, HashSet};

use pyths_syntax::ast::{Expr, ExprKind, Module, Param, Stmt, StmtKind};
use pyths_syntax::walk::{for_each_stmt_expr, walk_expr, walk_stmts};

use super::{exc_name_scope, exc_shadow_refusal, is_wasm_builtin_exception, ShadowBinding};

/// The key of the refusal.
pub const OWN_EXC_KEY: &str = "[exc-user-class]";

/// Is `reason` the refusal of a function of `module` because of a class of that module? That is `[exc-user-class]`,
/// or `[exc-shadow]` for a builtin exception name that a class statement of the module binds. An `[exc-shadow]` for
/// a name no class of the module binds is not: it keeps what it was before this rule (an error for an explicit
/// `@wasm`, no default line). The compiler says these at compile time on a target that has no other route.
pub fn is_own_exc_refusal(module: &Module, reason: &str) -> bool {
    if reason.starts_with(OWN_EXC_KEY) {
        return true;
    }
    let Some(rest) = reason.strip_prefix("[exc-shadow] `") else {
        return false;
    };
    let Some((name, _)) = rest.split_once('`') else {
        return false;
    };
    module_classes(module).contains(name)
}

/// The name of every class statement of the module, in any block (the set the effect reads).
fn module_classes(module: &Module) -> HashSet<&str> {
    let mut classes: HashSet<&str> = HashSet::new();
    walk_stmts(&module.body, &mut |s| {
        if let StmtKind::ClassDef { name, .. } = &s.kind {
            classes.insert(name);
        }
    });
    classes
}

/// Why a function is affected: the class, and the called function through which it is reached (None: itself).
#[derive(Debug, Clone, PartialEq, Eq)]
struct Reach {
    class: String,
    via: Option<String>,
}

/// The effect of every module function, closed over the functions it names.
pub(super) struct OwnExcEffect {
    reach: HashMap<String, Reach>,
}

impl OwnExcEffect {
    pub(super) fn of(
        module: &Module,
        bindings: &HashMap<String, (usize, ShadowBinding)>,
    ) -> OwnExcEffect {
        let classes = module_classes(module);
        let mut reach: HashMap<String, Reach> = HashMap::new();
        if classes.is_empty() {
            return OwnExcEffect { reach };
        }
        // only the def that IS the name's final module binding answers for the name
        let defs: Vec<(&String, &[Param], &[Stmt])> = module
            .body
            .iter()
            .enumerate()
            .filter_map(|(i, s)| match &s.kind {
                StmtKind::FuncDef {
                    name, params, body, ..
                } if matches!(bindings.get(name), Some((at, ShadowBinding::UserDef)) if *at == i) => {
                    Some((name, params.as_slice(), body.as_slice()))
                }
                _ => None,
            })
            .collect();
        let mut calls: Vec<(&String, Vec<String>)> = Vec::new();
        for (name, params, body) in defs {
            let scope = exc_name_scope(params, body);
            // a name the function itself binds is not the module's (`global E` is)
            let module_name = |n: &str| matches!(scope.get(n), None | Some(&"global"));
            if let Some(class) = first_class(body, &classes, &module_name) {
                reach.insert(name.clone(), Reach { class, via: None });
            } else {
                calls.push((name, names_read(body, &module_name)));
            }
        }
        loop {
            let mut changed = false;
            for (name, named) in &calls {
                if reach.contains_key(*name) {
                    continue;
                }
                if let Some((via, r)) = named.iter().find_map(|n| reach.get(n).map(|r| (n, r))) {
                    let class = r.class.clone();
                    let via = Some(via.clone());
                    reach.insert((*name).clone(), Reach { class, via });
                    changed = true;
                }
            }
            if !changed {
                return OwnExcEffect { reach };
            }
        }
    }

    /// Err: the refusal of the function `fname`, with its key.
    pub(super) fn admit(&self, fname: &str) -> Result<(), String> {
        let Some(Reach { class, via }) = self.reach.get(fname) else {
            return Ok(());
        };
        let how = match via {
            None if is_wasm_builtin_exception(class) => return Err(exc_shadow_refusal(class)),
            None => format!("`{fname}` raises or handles `{class}`"),
            Some(g) => {
                format!("`{fname}` can reach, through `{g}`, a raise or an `except` of `{class}`")
            }
        };
        Err(format!(
            "{OWN_EXC_KEY} {how}, a class of its own module: a WebAssembly function holds no class object, so the \
             function is not compiled to WebAssembly (raise a builtin exception to compile it)"
        ))
    }
}

/// The first module class that a `raise` or an `except` of `body` names, nested functions included.
fn first_class(
    body: &[Stmt],
    classes: &HashSet<&str>,
    module_name: &dyn Fn(&str) -> bool,
) -> Option<String> {
    let mut found: Option<String> = None;
    walk_stmts(body, &mut |s| {
        let mut look = |e: &Expr| {
            walk_expr(e, &mut |x| {
                if let ExprKind::Name(n) = &x.kind {
                    if found.is_none() && classes.contains(n.as_str()) && module_name(n) {
                        found = Some(n.clone());
                    }
                }
            });
        };
        match &s.kind {
            StmtKind::Raise(exc, cause) => {
                exc.iter().chain(cause).for_each(&mut look);
            }
            StmtKind::Try { handlers, .. } => {
                handlers
                    .iter()
                    .filter_map(|h| h.exc_type.as_ref())
                    .for_each(&mut look);
            }
            StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } if found.is_none() => {
                found = first_class(body, classes, module_name);
            }
            _ => {}
        }
    });
    found
}

/// Every module-level name `body` reads (a function is reached by calling it or by handing it on), in source order.
fn names_read(body: &[Stmt], module_name: &dyn Fn(&str) -> bool) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    walk_stmts(body, &mut |s| {
        if let StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } = &s.kind {
            out.extend(names_read(body, module_name));
        }
        for_each_stmt_expr(s, &mut |e| {
            walk_expr(e, &mut |x| {
                if let ExprKind::Name(n) = &x.kind {
                    if module_name(n) {
                        out.push(n.clone());
                    }
                }
            });
        });
    });
    out
}

#[cfg(test)]
mod tests {
    use super::super::{analyze_module, analyze_module_with_faults, AdmissionFaults};
    use super::is_own_exc_refusal;

    const E: &str = "class E(ValueError):\n    pass\n\n\n";
    const G: &str =
        "def g(x: int) -> int:\n    if x > 0:\n        raise E(\"m\")\n    return x\n\n\n";

    /// The refusal reason of `f`, or None when it is admitted.
    fn why(src: &str) -> Option<String> {
        let a = analyze_module(&pyths_parser::parse(src).expect("parse"));
        if a.eligible.contains_key("f") {
            return None;
        }
        Some(
            a.rejected
                .iter()
                .find(|(n, _)| n == "f")
                .unwrap_or_else(|| panic!("no verdict: {src}"))
                .1
                .clone(),
        )
    }

    #[test]
    fn test_own_exc_every_reach_is_refused_with_the_key() {
        let f = |b: &str| format!("def f(x: int) -> int:\n{b}");
        let rows = [
            ("call", format!("{E}{G}{}", f("    return g(x)\n"))),
            ("bare", format!("{E}{}", f("    if x > 0:\n        raise E\n    return x\n"))),
            ("empty call", format!("{E}{}", f("    if x > 0:\n        raise E()\n    return x\n"))),
            ("handler", format!("{E}{}", f("    try:\n        x = x + 1\n    except E:\n        x = 0\n    return x\n"))),
            (
                "tuple handler",
                format!("{E}{}", f("    try:\n        x = x + 1\n    except (KeyError, E):\n        x = 0\n    return x\n")),
            ),
            (
                "call in try",
                format!("{E}{G}{}", f("    r = 5\n    try:\n        r = g(x)\n    except Exception:\n        r = 1\n    return r\n")),
            ),
            (
                "two calls away",
                format!("{E}{G}def h(x: int) -> int:\n    return g(x) + 1\n\n\n{}", f("    return h(x)\n")),
            ),
            (
                "callee defined later",
                format!("{E}{}\n\n{G}", f("    return g(x)\n")),
            ),
            (
                "recursion",
                format!("{E}def h(x: int) -> int:\n    if x > 9:\n        raise E\n    return f(x + 1)\n\n\n{}", f("    return h(x)\n")),
            ),
            (
                "a base the compiler does not know",
                format!("class E(OSError):\n    pass\n\n\n{}", f("    if x > 0:\n        raise E(\"m\")\n    return x\n")),
            ),
            (
                "class in a block",
                format!("if True:\n    class E(ValueError):\n        pass\n\n\n{}", f("    if x > 0:\n        raise E(\"m\")\n    return x\n")),
            ),
            (
                "rebound",
                format!("{E}E = KeyError\n\n\n{}", f("    if x > 0:\n        raise E(\"m\")\n    return x\n")),
            ),
            (
                "class statement after the function",
                format!("{}\n\n{E}", f("    if x > 0:\n        raise E(\"m\")\n    return x\n")),
            ),
        ];
        for (name, src) in rows {
            let r = why(&src).unwrap_or_else(|| panic!("{name}: admitted\n{src}"));
            assert!(r.starts_with("[exc-user-class] `f` "), "{name}: {r}");
            assert!(is_own_exc_refusal(&pyths_parser::parse(&src).unwrap(), &r));
        }
    }

    /// `[exc-shadow]` is a refusal for a class of the module only where a class statement binds the name. The review's
    /// program and its three siblings (no class, no rebinding) keep main's verdict: not a class refusal.
    #[test]
    fn test_own_exc_shadow_counts_only_for_a_class_of_the_module() {
        let body = |b: &str| format!("def f(x: int) -> int:\n    t = 0\n{b}    return t\n");
        let siblings = [
            body("    try:\n        t = 10 // x\n    except ArithmeticError:\n        t = -1\n"),
            body("    try:\n        t = 10 // x\n    except LookupError:\n        t = -1\n"),
            body("    try:\n        t = 10 // x\n    except BaseException:\n        t = -1\n"),
            body("    if x < 0:\n        raise AttributeError\n"),
        ];
        for src in &siblings {
            let r = why(src).unwrap_or_else(|| panic!("admitted\n{src}"));
            assert!(r.starts_with("[exc-shadow] `"), "{r}\n{src}");
            assert!(
                !is_own_exc_refusal(&pyths_parser::parse(src).unwrap(), &r),
                "{src}"
            );
            // the same reason beside a class of another name is still not one
            let with = format!("class E(ValueError):\n    pass\n\n\n{src}");
            assert!(!is_own_exc_refusal(
                &pyths_parser::parse(&with).unwrap(),
                &r
            ));
        }
        let own = "class TimeoutError(Exception):\n    pass\n\n\ndef f(x: int) -> int:\n    if x < 0:\n        raise TimeoutError(\"late\")\n    return x\n";
        let own_vs = "class ValueError(Exception):\n    pass\n\n\ndef f(x: int) -> int:\n    if x < 0:\n        raise ValueError(\"m\")\n    return x\n";
        for src in [own, own_vs] {
            let r = why(src).unwrap_or_else(|| panic!("admitted\n{src}"));
            assert!(
                is_own_exc_refusal(&pyths_parser::parse(src).unwrap(), &r),
                "{r}\n{src}"
            );
        }
    }

    /// What must keep the route: the rule reads names in the function's scope, not text.
    #[test]
    fn test_own_exc_unrelated_functions_keep_the_route() {
        let rows = [
            ("builtin raise beside a class", format!("{E}def f(x: int) -> int:\n    if x > 0:\n        raise ValueError(\"m\")\n    return x\n")),
            ("no raise", format!("{E}{G}def f(x: int) -> int:\n    return x * x\n")),
            ("parameter named like the class", format!("{E}def f(E: int) -> int:\n    return E * E\n")),
            ("parameter named like a raising function", format!("{E}{G}def f(g: int) -> int:\n    return g * g\n")),
            ("local named like a raising function", format!("{E}{G}def f(x: int) -> int:\n    g = x + 1\n    return g\n")),
            (
                "an earlier def of the callee raises, the final one does not",
                format!("{E}{G}def g(x: int) -> int:\n    return x + 1\n\n\ndef f(x: int) -> int:\n    return g(x)\n"),
            ),
        ];
        for (name, src) in rows {
            assert_eq!(why(&src), None, "{name}\n{src}");
        }
    }

    /// The control: without the rule the same functions are admitted, so the rows above test it.
    #[test]
    fn test_own_exc_fault_admits_again() {
        let off = AdmissionFaults {
            own_exc_unchecked: true,
            ..Default::default()
        };
        let src = format!("{E}{G}def f(x: int) -> int:\n    return g(x)\n");
        let m = pyths_parser::parse(&src).unwrap();
        let on = analyze_module(&m);
        assert!(on.eligible.is_empty());
        let a = analyze_module_with_faults(&m, off);
        assert_eq!(a.eligible.keys().collect::<Vec<_>>(), ["f", "g"]);
    }
}
