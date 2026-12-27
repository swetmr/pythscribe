//! The runtime-package imports of an emitted module, checked at the one place the final JS is assembled.
//!
//! Every module specifier of the final JS text (the runtime import, the never-inline link-table imports, the
//! routine link prologue, a stdlib / web / `pyths.<x>` module import, hoisted or not, and any import text any
//! emitter site writes) is read from the text itself by the final-module sink (`module_sink`), never from a
//! record. A specifier in a runtime-package namespace must be one of [`RUNTIME_PACKAGE_SPECIFIERS`], a committed copy of the
//! package's export map (`runtime/package.json` `exports`, with `./crm/*` expanded to the routines the
//! compiler links); a test binds the two. A new runtime module fails here until it is added to both.
//!
//! The NAMES a never-inline block imports are checked where those import lines are written
//! (`import_never_inline`), against [`NEVER_INLINE_EXPORTS`]; the runtime import's names are the #661 set
//! (`check_runtime_imports`); a stdlib module's member names are admitted by LINC.

/// The package name every runtime specifier starts with.
pub const RUNTIME_PACKAGE: &str = "pyths-runtime";

/// Every runtime-package specifier an emitted module may import (the package's export map, `crm/*` expanded).
pub const RUNTIME_PACKAGE_SPECIFIERS: &[&str] = &[
    "pyths-runtime",
    "pyths-runtime/core",
    "pyths-runtime/dom",
    "pyths-runtime/react",
    "pyths-runtime/stdlib/math",
    "pyths-runtime/stdlib/operator",
    "pyths-runtime/stdlib/json",
    "pyths-runtime/stdlib/itertools",
    "pyths-runtime/stdlib/functools",
    "pyths-runtime/stdlib/collections",
    "pyths-runtime/stdlib/random",
    "pyths-runtime/stdlib/datetime",
    "pyths-runtime/stdlib/re",
    "pyths-runtime/stdlib/decimal",
    "pyths-runtime/stdlib/fractions",
    "pyths-runtime/stdlib/copy",
    "pyths-runtime/stdlib/string",
    "pyths-runtime/stdlib/heapq",
    "pyths-runtime/stdlib/bisect",
    "pyths-runtime/stdlib/sys",
    "pyths-runtime/stdlib/cmath",
    "pyths-runtime/stdlib/unicodedata",
    "pyths-runtime/stdlib/types",
    "pyths-runtime/web",
    "pyths-runtime/web/fetch",
    "pyths-runtime/web/storage",
    "pyths-runtime/web/router",
    "pyths-runtime/utils/tenacity",
    "pyths-runtime/crm/exp",
    "pyths-runtime/crm/log",
    "pyths-runtime/crm/log2",
    "pyths-runtime/crm/log10",
    "pyths-runtime/crm/sin",
    "pyths-runtime/crm/cos",
    "pyths-runtime/crm/tan",
    "pyths-runtime/crm/asin",
    "pyths-runtime/crm/acos",
    "pyths-runtime/crm/atan",
    "pyths-runtime/crm/atan2",
    "pyths-runtime/crm/pow",
    "pyths-runtime/crm_link",
    "pyths-runtime/refused",
    "pyths-runtime/asyncio",
];

/// The names each never-inline runtime module's import line may bind: (specifier, names).
pub const NEVER_INLINE_EXPORTS: &[(&str, &[&str])] = &[
    ("pyths-runtime/crm_link", &["__crmLink", "__crmLinked"]),
    (
        "pyths-runtime/refused",
        &["__PY_STAMP_refused", "PythscribeRefused"],
    ),
];

/// The runtime-package namespaces the compiler owns: the first path segment after `pyths-runtime/` of every
/// export of the package (`core`, `dom`, `react`, `web`, `stdlib`, `crm`, `crm_link`, `refused`, `asyncio`,
/// `utils`). Every specifier in them, and the bare `pyths-runtime`, is judged against
/// [`RUNTIME_PACKAGE_SPECIFIERS`]; `every_listed_specifier_is_judged` keeps each list entry inside them, so
/// dropping ANY entry is RED. A user `pyths.<x>.<y>` import whose first segment is not owned is a user-named
/// module path, passed through as `pyths-runtime/<x>/<y>` (pinned by `test_nested_pyths_module_resolution`).
pub const OWNED_SEGMENTS: &[&str] = &[
    "core", "dom", "react", "web", "stdlib", "crm", "crm_link", "refused", "asyncio", "utils",
];

/// True iff `spec` is the runtime package or a specifier in a namespace it owns ([`OWNED_SEGMENTS`]).
pub fn is_runtime_package_spec(spec: &str) -> bool {
    if spec == RUNTIME_PACKAGE {
        return true;
    }
    match spec
        .strip_prefix(RUNTIME_PACKAGE)
        .and_then(|r| r.strip_prefix('/'))
    {
        Some(rest) => OWNED_SEGMENTS.contains(&rest.split('/').next().unwrap_or("")),
        None => false,
    }
}

/// The runtime-package specifiers of `specs` that are not in `allowed`, sorted and deduplicated.
pub fn off_list_specifiers<'a>(specs: &[&'a str], allowed: &[&str]) -> Vec<&'a str> {
    let mut bad: Vec<&str> = specs
        .iter()
        .copied()
        .filter(|s| is_runtime_package_spec(s) && !allowed.contains(s))
        .collect();
    bad.sort_unstable();
    bad.dedup();
    bad
}

/// The specifier judge of the final-module sink (`module_sink::check_final_module`): every runtime-package
/// specifier the final text imports is listed. A violation stops the compilation with the specifier named (on
/// main such a module compiled and failed when the host loaded it).
pub fn check_package_specifiers(specs: &[&str]) {
    #[cfg(test)]
    let dropped: Vec<&str> = RUNTIME_PACKAGE_SPECIFIERS
        .iter()
        .copied()
        .filter(|s| Some(*s) != tests::DROP.with(|d| d.get()))
        .collect();
    #[cfg(test)]
    let allowed: &[&str] = &dropped;
    #[cfg(not(test))]
    let allowed: &[&str] = RUNTIME_PACKAGE_SPECIFIERS;
    let bad = off_list_specifiers(specs, allowed);
    if !bad.is_empty() {
        panic!(
            "error: the compiled module imports {bad:?}, which the PythScribe runtime package does not provide \
             (a standard-library or web module is a runtime module only if it is one of the package's exports)"
        );
    }
}

/// The names of a never-inline import line that its module does not list (`None`: the module is not listed).
pub fn off_list_never_inline_names(spec: &str, names: &[String]) -> Option<Vec<String>> {
    let (_, allowed) = NEVER_INLINE_EXPORTS.iter().find(|(s, _)| *s == spec)?;
    #[cfg(test)]
    let drop = tests::DROP.with(|d| d.get());
    #[cfg(not(test))]
    let drop: Option<&str> = None;
    Some(
        names
            .iter()
            .filter(|n| !allowed.contains(&n.as_str()) || Some(n.as_str()) == drop)
            .cloned()
            .collect(),
    )
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::emit::{Plant, PLANT};

    thread_local! {
        /// The list control: one entry of `RUNTIME_PACKAGE_SPECIFIERS` or `NEVER_INLINE_EXPORTS` treated as
        /// dropped for one compilation on this thread.
        pub(crate) static DROP: std::cell::Cell<Option<&'static str>> = const { std::cell::Cell::new(None) };
    }

    /// Compile `src` (inline or package mode) with an optional dropped entry and optional text planted DIRECTLY
    /// into a layout piece of the output (no record row): the panic message or the `crm-unlinked` errors, or `None`
    /// when it compiles.
    pub(crate) fn compile_err(
        src: &str,
        inline: bool,
        drop: Option<&'static str>,
        plant: Vec<(Plant, String)>,
    ) -> Option<String> {
        let m = pyths_parser::parse(src).expect("parse");
        DROP.with(|d| d.set(drop));
        PLANT.with(|p| *p.borrow_mut() = plant);
        let _ = crate::reserved::take_sink_errors();
        let r = std::panic::catch_unwind(|| {
            let errors = if inline {
                crate::codegen_inline_checked(&m).errors
            } else {
                crate::codegen(&m);
                crate::reserved::take_sink_errors()
            };
            let links = errors.iter().filter(|e| e.starts_with("crm-unlinked: "));
            links.cloned().collect::<Vec<_>>().join("\n")
        });
        DROP.with(|d| d.set(None));
        PLANT.with(|p| p.borrow_mut().clear());
        if let Ok(errors) = &r {
            return Some(errors.clone()).filter(|e| !e.is_empty());
        }
        r.err().map(|e| {
            e.downcast_ref::<String>()
                .cloned()
                .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_default()
        })
    }

    /// End to end through the shipped emitter: the sink passes real modules, and goes RED on a dropped entry and
    /// on an off-list import, whether a user import produced it or a writer put it straight into the text.
    #[test]
    fn the_sinks_judge_real_modules() {
        let rand = "import random\nprint(random.random())\n";
        let math = "import math\nprint(math.exp(1.0))\n";
        assert_eq!(compile_err(rand, false, None, vec![]), None);
        assert_eq!(compile_err(math, true, None, vec![]), None);
        let js = crate::codegen_inline(&pyths_parser::parse(math).unwrap());
        assert!(
            js.contains("from \"pyths-runtime/crm_link\""),
            "the never-inline import is written"
        );
        // (b) a dropped specifier / never-inline name -> RED
        let e = compile_err(rand, false, Some("pyths-runtime/stdlib/random"), vec![]).expect("RED");
        assert!(e.contains("pyths-runtime/stdlib/random"), "{e}");
        let e = compile_err(math, false, Some("pyths-runtime/crm/exp"), vec![]).expect("RED");
        assert!(e.contains("pyths-runtime/crm/exp"), "{e}");
        let e = compile_err(math, true, Some("__crmLinked"), vec![]).expect("RED");
        assert!(e.contains("__crmLinked"), "{e}");
        // (c) an off-list import in an owned namespace written by a user import: refused once, with the
        // resolver exit's key (#714: never a second, internal error); with that exit planted off, the sink is RED
        for (src, spec) in [
            (
                "from pyths.stdlib.nosuch import x\nprint(x)\n",
                "pyths-runtime/stdlib/nosuch",
            ),
            (
                "from pyths.web.nosuch import x\nprint(x)\n",
                "pyths-runtime/web/nosuch",
            ),
        ] {
            let out = crate::codegen_inline_checked(&pyths_parser::parse(src).unwrap());
            assert!(
                out.errors.iter().any(|e| e.contains(spec)),
                "{:?}",
                out.errors
            );
            assert_eq!(compile_err(src, false, None, vec![]), None, "{src}");
            crate::test_faults::set_thread(Some("n663_no_export_map_check"));
            let e = compile_err(src, false, None, vec![]);
            crate::test_faults::set_thread(None);
            assert!(e.expect("RED").contains(spec), "{src}");
        }
        // a user module path outside the owned namespaces passes through, as on main
        assert_eq!(
            compile_err(
                "from pyths.a.b.c import thing\nprint(thing)\n",
                false,
                None,
                vec![]
            ),
            None
        );
    }

    /// Codex r1 B1: an import written straight into the output with no dependency-record row (the body, the
    /// preamble, a module constant), in both modes, reaches the sink and is RED.
    #[test]
    fn a_planted_import_with_no_record_row_is_red() {
        let prog = "print(1)\n";
        for inline in [false, true] {
            for (piece, text) in [
                (Plant::Body, "import \"pyths-runtime/stdlib/nosuch\";\n"),
                (Plant::Preamble, "import \"pyths-runtime/stdlib/nosuch\";\n"),
                (Plant::Const, "import(\"pyths-runtime/stdlib/nosuch\")"),
                (Plant::Body, "export * from \"pyths-runtime/web/nosuch\";\n"),
                (
                    Plant::Body,
                    "import { x } from \"pyths-runtime/utils/nosuch\";\n",
                ),
                (Plant::Body, "import \"pyths-runtime/react/nosuch\";\n"),
            ] {
                let e = compile_err(prog, inline, None, vec![(piece, text.to_string())])
                    .unwrap_or_else(|| panic!("{piece:?} {text} inline={inline}: not RED"));
                assert!(e.contains("nosuch"), "{e}");
            }
            // A dynamic `import(..)` whose argument is not one string literal is RED unless
            // it is the `import(s)` inside the checked helper: a variable, a concatenation, escapes plus
            // concatenation, a template literal with and without substitutions, in a module with no
            // `import_module` call AND beside the user's own computed `import_module(..)` (no count to consume)
            let user = "name = \"widget\"\nm = await import_module(f\"./{name}.js\")\n";
            assert_eq!(
                compile_err(user, inline, None, vec![]),
                None,
                "inline={inline}"
            );
            for src in [prog, user] {
                for text in [
                    "const path = \"pyths-runtime/stdlib/nosuch\"; import(path);\n",
                    "import(name);\n",
                    "import(\"pyths-\" + \"runtime/stdlib/nosuch\");\n",
                    "import(\"\\x70yths-runtime/stdlib/\" + \"nosuch\");\n",
                    "import(\"pyths-runtime/stdlib/\" + name);\n",
                    "import(`pyths-runtime/stdlib/nosuch`);\n",
                    "import(`pyths-runtime/${name}`);\n",
                    "import((\"pyths-runtime/stdlib/nosuch\"));\n",
                    "import(\"./widget.js\" + \"\");\n",
                ] {
                    let e = compile_err(src, inline, None, vec![(Plant::Body, text.into())])
                        .unwrap_or_else(|| {
                            panic!("{text} beside {src:?} inline={inline}: not RED")
                        });
                    assert!(e.contains("not one string literal"), "{e}");
                }
            }
            // a copy of the helper that differs by one byte is not the helper: its `import(s)` is RED
            let forged = crate::module_sink::import_module_helper()
                .replace("includes(s))", "includes(s + \"\"))")
                .replace("function $importModule(", "function $importModule2(");
            assert_ne!(forged, crate::module_sink::import_module_helper());
            let e = compile_err(prog, inline, None, vec![(Plant::Body, forged)])
                .unwrap_or_else(|| panic!("forged helper inline={inline}: not RED"));
            assert!(e.contains("not one string literal"), "{e}");
            // the genuine helper text planted in a module is GREEN (its `import(s)` is the admitted one)
            assert_eq!(
                compile_err(
                    prog,
                    inline,
                    None,
                    vec![(Plant::Body, crate::module_sink::import_module_helper())]
                ),
                None
            );
            // an escaped literal is judged by its StringValue
            let e = compile_err(
                prog,
                inline,
                None,
                vec![(
                    Plant::Body,
                    "import(\"\\x70yths-runtime/stdlib/nosuch\");\n".into(),
                )],
            )
            .unwrap_or_else(|| panic!("escaped literal inline={inline}: not RED"));
            assert!(e.contains("nosuch"), "{e}");
            // the listed forms of the same plants are GREEN (the plant itself is judged, not refused blindly)
            assert_eq!(
                compile_err(
                    prog,
                    inline,
                    None,
                    vec![(Plant::Body, "import \"pyths-runtime/dom\";\n".into())]
                ),
                None
            );
        }
    }

    /// The import helper reads the same list: with one entry dropped, a computed import of that entry is
    /// refused when it runs (`ModuleNotFoundError`), and with the full list it imports (node, package mode).
    #[test]
    fn the_import_helper_reads_the_same_list() {
        let src = "base = \"pyths-\"\ntry:\n    m = await import_module(base + \"runtime/stdlib/math\")\n    \
                   print(m.floor(2.5))\nexcept ModuleNotFoundError as e:\n    print(\"MNF\", e)\n";
        let module = pyths_parser::parse(src).unwrap();
        let run = |drop: Option<&'static str>| -> Option<String> {
            DROP.with(|d| d.set(drop));
            let js = crate::codegen(&module);
            DROP.with(|d| d.set(None));
            assert_eq!(
                js.contains("\"pyths-runtime/stdlib/math\""),
                drop.is_none(),
                "the helper's list follows the committed list"
            );
            let dir = std::env::temp_dir().join(format!(
                "pyths_helper_drop_{}_{}",
                std::process::id(),
                drop.is_some()
            ));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).unwrap();
            pyths_runtime::materialize_runtime_package(&dir).unwrap();
            std::fs::write(dir.join("main.mjs"), &js).unwrap();
            let out = std::process::Command::new("node")
                .arg(dir.join("main.mjs"))
                .output()
                .ok();
            let _ = std::fs::remove_dir_all(&dir);
            out.map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        };
        let (Some(full), Some(dropped)) = (run(None), run(Some("pyths-runtime/stdlib/math")))
        else {
            return; // node unavailable
        };
        assert_eq!(full, "2");
        assert_eq!(dropped, "MNF No module named 'pyths-runtime/stdlib/math'");
    }

    /// Codex r1 B1 (second half): every list entry is judged, `/dom`, `/react`, `/web` and `/utils/tenacity`
    /// included: dropping ANY entry turns an import of it RED, at the unit and end to end.
    #[test]
    fn every_listed_specifier_is_judged() {
        for spec in RUNTIME_PACKAGE_SPECIFIERS {
            assert!(
                is_runtime_package_spec(spec),
                "{spec} is not in an owned namespace"
            );
            let dropped: Vec<&str> = RUNTIME_PACKAGE_SPECIFIERS
                .iter()
                .copied()
                .filter(|s| s != spec)
                .collect();
            assert_eq!(off_list_specifiers(&[spec], &dropped), vec![*spec]);
            assert!(off_list_specifiers(&[spec], RUNTIME_PACKAGE_SPECIFIERS).is_empty());
        }
        for spec in [
            "pyths-runtime/dom",
            "pyths-runtime/react",
            "pyths-runtime/web",
            "pyths-runtime/utils/tenacity",
        ] {
            let plant = vec![(Plant::Body, format!("import \"{spec}\";\n"))];
            assert_eq!(
                compile_err("print(1)\n", false, None, plant.clone()),
                None,
                "{spec}"
            );
            let e = compile_err("print(1)\n", false, Some(spec), plant).expect("RED");
            assert!(e.contains(spec), "{e}");
        }
    }

    /// The committed list equals the package's export map (`./crm/*` expanded over `CRM_ROUTINES`).
    #[test]
    fn runtime_package_specifiers_equal_the_package_exports() {
        let pkg: serde_json::Value =
            serde_json::from_str(include_str!("../../../runtime/package.json"))
                .expect("runtime/package.json");
        let mut want: Vec<String> = Vec::new();
        for key in pkg["exports"].as_object().expect("exports map").keys() {
            let sub = key.trim_start_matches('.');
            if sub == "/crm/*" {
                for r in crate::crm_deps::CRM_ROUTINES {
                    want.push(format!("{RUNTIME_PACKAGE}/crm/{r}"));
                }
            } else {
                want.push(format!("{RUNTIME_PACKAGE}{sub}"));
            }
        }
        want.sort();
        let mut have: Vec<String> = RUNTIME_PACKAGE_SPECIFIERS
            .iter()
            .map(|s| s.to_string())
            .collect();
        have.sort();
        assert_eq!(
            have, want,
            "RUNTIME_PACKAGE_SPECIFIERS drifted from runtime/package.json exports"
        );
    }

    /// The never-inline names equal each module's top-level declarations (what `import_never_inline` binds).
    #[test]
    fn never_inline_exports_equal_the_modules_declarations() {
        for (spec, src) in [
            (
                "pyths-runtime/crm_link",
                include_str!("../../../runtime/src/crm_link.js"),
            ),
            (
                "pyths-runtime/refused",
                include_str!("../../../runtime/src/refused.js"),
            ),
        ] {
            // the block text as `emit_inline_runtime` embeds it (comment lines dropped, `export ` stripped)
            let body: String = src
                .lines()
                .filter(|l| {
                    let t = l.trim_start();
                    !(t.starts_with("//") || t.is_empty())
                })
                .map(|l| format!("{}\n", l.strip_prefix("export ").unwrap_or(l)))
                .collect();
            let names: Vec<String> = crate::reserved::top_level_declared_names(&body)
                .into_iter()
                .filter(|n| !n.starts_with("__crmTable"))
                .collect();
            assert_eq!(
                off_list_never_inline_names(spec, &names),
                Some(vec![]),
                "{spec}"
            );
            let (_, listed) = NEVER_INLINE_EXPORTS
                .iter()
                .find(|(s, _)| *s == spec)
                .unwrap();
            assert_eq!(listed.len(), names.len(), "{spec}: {names:?}");
        }
    }

    #[test]
    fn the_specifier_check_judges_each_row() {
        assert!(is_runtime_package_spec("pyths-runtime"));
        assert!(is_runtime_package_spec("pyths-runtime/stdlib/math"));
        assert!(is_runtime_package_spec("pyths-runtime/dom"));
        assert!(is_runtime_package_spec("pyths-runtime/utils/tenacity"));
        assert!(!is_runtime_package_spec("pyths-runtimex"));
        assert!(
            !is_runtime_package_spec("pyths-runtime/a/b/c"),
            "a user module path"
        );
        assert!(!is_runtime_package_spec("react"));
        let rows = [
            "pyths-runtime",
            "pyths-runtime/stdlib/random",
            "react",
            "./glue.js",
        ];
        assert!(off_list_specifiers(&rows, RUNTIME_PACKAGE_SPECIFIERS).is_empty());
        let planted = [
            "pyths-runtime/crm/sqrt",
            "pyths-runtime/stdlib/nosuch",
            "pyths-runtime/dom/x",
        ];
        assert_eq!(
            off_list_specifiers(&planted, RUNTIME_PACKAGE_SPECIFIERS),
            vec![
                "pyths-runtime/crm/sqrt",
                "pyths-runtime/dom/x",
                "pyths-runtime/stdlib/nosuch"
            ]
        );
        assert_eq!(
            off_list_never_inline_names("pyths-runtime/refused", &["Evil".to_string()]),
            Some(vec!["Evil".to_string()])
        );
    }
}
