//! THE sink of the JS emitter: the complete final module text, checked once, where `JsCodegen::finish_layout`
//! has appended its last piece (directive, routine-link prologue, runtime import or inline runtime, never-inline
//! imports, hoisted imports, temps, module constants, subclass registration, body).
//!
//! The text is tokenized ONCE (ECMA-262 lexical grammar, `obj_key_sink::js_tokenize`) and three judges read the
//! one token stream:
//! * every module specifier of the text (`import .. from "s"`, `import "s"`, `export .. from "s"`, `import("s")`)
//!   that is in a runtime-package namespace is on the committed export list (`package_imports`). A dynamic
//!   `import(..)` is either `import(<one string literal>)`, judged by that list, or the `import(s)` inside the one
//!   helper every computed specifier goes through ([`import_module_helper`], written by the #448
//!   `importlib.import_module(<expr>)` lowering): the helper judges the specifier STRING the host will receive
//!   against the same list at the moment of the import. Any other `import(..)` (a variable, a concatenation, a
//!   template literal, a helper with other text) is refused;
//! * no object literal anywhere in the module defines a literal `__proto__` key (`obj_key_sink`);
//! * every correctly rounded routine the module reaches is linked by a routine import of the same text
//!   (`crm_reach`): a routine that is not is returned, and `finish_layout` links it.
//!
//! Whatever Rust code wrote a piece of the module, the piece reaches this check: no writer, record or layout piece
//! is trusted.

use crate::crm_reach::{ImportKind, ModuleImport};
use crate::obj_key_sink::{js_tokenize, JsTok};

fn is_p(t: Option<&(JsTok, usize)>, p: &str) -> bool {
    matches!(t, Some((JsTok::Punct(x), _)) if *x == p)
}

fn ident(t: Option<&(JsTok, usize)>) -> Option<&str> {
    match t {
        Some((JsTok::Ident(n), _)) => Some(n.as_str()),
        _ => None,
    }
}

/// The module-specifier sites of a token stream (every one has a literal specifier).
#[derive(Debug, Default)]
pub(crate) struct ModuleSpecifiers {
    pub imports: Vec<ModuleImport>,
}

/// The binding name of the computed-import helper (a compiler temporary: no user name can spell it).
pub(crate) fn import_module_helper_name() -> String {
    crate::js_temps::js_temp("importModule", "")
}

/// THE helper every computed dynamic import of an emitted module goes through: the #448 lowering of
/// `importlib.import_module(<expr>)` calls it, and the final-module sink admits a non-literal `import(..)` only as
/// the one inside a byte-exact copy of this text. It lives in the emitted module (not in the runtime package) so
/// `import(s)` resolves against the user's module, as a dynamic import written there does.
///
/// It ports `EvaluateImportCall` (ECMA-262) and `Lib/importlib/_bootstrap.py:_find_and_load_unlocked`:
/// * the specifier is converted ONCE (`ToString`, as `import(x)` does: a hook on the value runs once);
/// * a specifier in a runtime-package namespace ([`crate::package_imports::is_runtime_package_spec`], the same
///   predicate) that is not on [`crate::package_imports::RUNTIME_PACKAGE_SPECIFIERS`] (the same list the static
///   judge reads) is refused with `ModuleNotFoundError: No module named '<s>'` (a host-tagged `Error`, which the
///   catch boundary delivers as the runtime's `ModuleNotFoundError`);
/// * an abrupt conversion or a refusal is a REJECTED promise, never a synchronous throw
///   (`EvaluateImportCall`: `IfAbruptRejectPromise`), as main's `import(x)` was.
pub(crate) fn import_module_helper() -> String {
    let pkg = crate::package_imports::RUNTIME_PACKAGE;
    let q = |v: &[&str]| {
        v.iter()
            .map(|s| format!("\"{s}\""))
            .collect::<Vec<_>>()
            .join(", ")
    };
    #[cfg(test)]
    let dropped: Vec<&str> = crate::package_imports::RUNTIME_PACKAGE_SPECIFIERS
        .iter()
        .copied()
        .filter(|s| Some(*s) != crate::package_imports::tests::DROP.with(|d| d.get()))
        .collect();
    #[cfg(test)]
    let list: &[&str] = &dropped;
    #[cfg(not(test))]
    let list: &[&str] = crate::package_imports::RUNTIME_PACKAGE_SPECIFIERS;
    format!(
        "function {name}(spec) {{\n\
         \x20   let s;\n\
         \x20   try {{\n\
         \x20       s = `${{spec}}`;\n\
         \x20       if ((s === \"{pkg}\" || (s.startsWith(\"{pkg}/\") && [{owned}].includes(s.slice({n}).split(\"/\")[0]))) \
         && ![{list}].includes(s)) {{\n\
         \x20           const e = new Error(\"ModuleNotFoundError: No module named '\" + s + \"'\");\n\
         \x20           e.name = \"ModuleNotFoundError\";\n\
         \x20           throw e;\n\
         \x20       }}\n\
         \x20   }} catch (e) {{\n\
         \x20       return Promise.reject(e);\n\
         \x20   }}\n\
         \x20   return import(s);\n\
         }}\n",
        name = import_module_helper_name(),
        owned = q(crate::package_imports::OWNED_SEGMENTS),
        n = pkg.len() + 1,
        list = q(list),
    )
}

/// The token ranges of the byte-exact copies of [`import_module_helper`] in `js` that start at a real `function`
/// token (not inside a string or a comment).
fn helper_spans(js: &str, t: &[(JsTok, usize)]) -> Vec<(usize, usize)> {
    let helper = import_module_helper();
    let len = helper.chars().count();
    let mut out = Vec::new();
    for (b, _) in js.match_indices(helper.as_str()) {
        let c = js[..b].chars().count();
        if t.iter()
            .any(|(tok, o)| *o == c && matches!(tok, JsTok::Ident(n) if n == "function"))
        {
            out.push((c, c + len));
        }
    }
    out
}

/// Every module-specifier site of the token stream, or the refusal of an unjudgeable one.
pub(crate) fn module_imports(js: &str, t: &[(JsTok, usize)]) -> Result<ModuleSpecifiers, String> {
    let mut out = ModuleSpecifiers::default();
    let mut spans: Option<Vec<(usize, usize)>> = None;
    for i in 0..t.len() {
        let kw = ident(t.get(i));
        if !matches!(kw, Some("import" | "export")) {
            continue;
        }
        // a property name (`o.import`, `{import: 1}`) is not a declaration
        if i > 0 && (is_p(t.get(i - 1), ".") || is_p(t.get(i - 1), "?.")) {
            continue;
        }
        if is_p(t.get(i + 1), ":") {
            continue;
        }
        if kw == Some("import") {
            if is_p(t.get(i + 1), ".") {
                continue; // import.meta
            }
            if is_p(t.get(i + 1), "(") {
                match (
                    t.get(i + 2),
                    is_p(t.get(i + 3), ")") || is_p(t.get(i + 3), ","),
                ) {
                    // one string literal (its StringValue: escapes decoded by the tokenizer) is judged by the list
                    (Some((JsTok::Str(s), _)), true) => out.imports.push(ModuleImport {
                        spec: s.clone(),
                        bindings: Vec::new(),
                        range: (i, i + 4),
                        kind: ImportKind::Dynamic,
                    }),
                    _ => {
                        // a computed specifier: only the `import(s)` of the checked helper
                        let at = t[i].1;
                        if spans
                            .get_or_insert_with(|| helper_spans(js, t))
                            .iter()
                            .any(|&(a, b)| a <= at && at < b)
                        {
                            continue;
                        }
                        let p1 = (i + 2..t.len())
                            .find(|&j| is_p(t.get(j), ")") || is_p(t.get(j), ";"))
                            .map_or(usize::MAX, |j| t[j].1 + 1);
                        let arg: String = js.chars().skip(at).take(p1.saturating_sub(at)).collect();
                        return Err(format!(
                            "a dynamic `{arg}` whose specifier is not one string literal outside the checked \
                             import helper ({})",
                            import_module_helper_name()
                        ));
                    }
                }
                continue;
            }
        }
        // a declaration: its specifier is the string right after `import`, or after `from` before the `;`
        let mut k = i + 1;
        let mut spec = None;
        if let Some((JsTok::Str(s), _)) = t.get(k) {
            if kw == Some("import") {
                spec = Some((k, s.clone()));
            }
        }
        while spec.is_none() && k < t.len() && !is_p(t.get(k), ";") {
            if ident(t.get(k)) == Some("from") {
                if let Some((JsTok::Str(s), _)) = t.get(k + 1) {
                    spec = Some((k, s.clone()));
                    break;
                }
            }
            // an `export` of a declaration (`export function f(`) has no specifier: stop at its first bracket
            if kw == Some("export") && (is_p(t.get(k), "(") || is_p(t.get(k), "=")) {
                break;
            }
            k += 1;
        }
        let Some((sk, spec)) = spec else { continue };
        let bindings = if sk == i + 1 {
            Vec::new()
        } else {
            crate::crm_reach::clause_bindings(t, i + 1, sk)
        };
        out.imports.push(ModuleImport {
            spec,
            bindings,
            range: (i, sk + 2),
            kind: if kw == Some("import") {
                ImportKind::Static
            } else {
                ImportKind::ExportFrom
            },
        });
    }
    Ok(out)
}

/// The check at the sink, in every build: see the module documentation. Returns what the module reaches and does not
/// link.
pub fn check_final_module(
    js: &str,
    refused: &std::collections::HashSet<String>,
) -> crate::crm_reach::Unlinked {
    let toks = js_tokenize(js).unwrap_or_else(|why| {
        panic!("internal compiler error: the emitted module {why}; the sink cannot judge it, so it is refused")
    });
    let found = module_imports(js, &toks).unwrap_or_else(|why| {
        panic!("internal compiler error: the emitted module contains {why}; every module it imports must be named")
    });
    let imports = found.imports;
    // (a specifier the resolver's exit already refused with a key is not judged twice: no module ships)
    let specs: Vec<&str> = (imports.iter().map(|m| m.spec.as_str()))
        .filter(|s| !refused.contains(*s))
        .collect();
    #[cfg(test)]
    if !SPEC_OFF.with(|c| c.get()) {
        crate::package_imports::check_package_specifiers(&specs);
    }
    #[cfg(not(test))]
    crate::package_imports::check_package_specifiers(&specs);
    crate::obj_key_sink::check_module_keys(js, &toks);
    #[cfg(test)]
    if CRM_OFF.with(|c| c.get()) {
        return Default::default();
    }
    if !refused.is_empty() {
        // the refused import's binding may hold anything: no link verdict on a module that never ships
        return Default::default();
    }
    crate::crm_reach::unlinked(js, &toks, &imports)
}

#[cfg(test)]
thread_local! {
    /// The specifier / key controls compile programs whose links they do not judge; this switches the crm judge
    /// off for that one compilation (never in a release build).
    pub(crate) static CRM_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    /// The resolver-exit control compiles a program whose unlisted specifier the sink would also refuse; this
    /// switches the sink's specifier judge off for that one compilation, so the control proves the exit alone.
    pub(crate) static SPEC_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

#[cfg(test)]
mod tests {
    use super::*;

    fn specs(js: &str) -> Vec<String> {
        module_imports(js, &js_tokenize(js).unwrap())
            .unwrap()
            .imports
            .into_iter()
            .map(|m| m.spec)
            .collect()
    }

    #[test]
    fn every_specifier_form_is_found() {
        let js = "import \"pyths-runtime/crm/exp\";\nimport { a, b as c } from \"pyths-runtime\";\n\
                  import * as m from 'pyths-runtime/stdlib/math';\nimport d, { e } from \"x\";\n\
                  export { f } from \"pyths-runtime/dom\";\nexport * from \"pyths-runtime/web\";\n\
                  const q = import(\"pyths-runtime/react\");\nconst o = { import: 1 }; o.import; import.meta.url;\n\
                  const s = \"import 'pyths-runtime/stdlib/nosuch'\"; // import \"pyths-runtime/x\"\n\
                  export function g() { return 1; }\nexport const h = 1;\n";
        assert_eq!(
            specs(js),
            vec![
                "pyths-runtime/crm/exp",
                "pyths-runtime",
                "pyths-runtime/stdlib/math",
                "x",
                "pyths-runtime/dom",
                "pyths-runtime/web",
                "pyths-runtime/react"
            ]
        );
        let m = module_imports(js, &js_tokenize(js).unwrap())
            .unwrap()
            .imports;
        assert_eq!(
            m[1].bindings,
            vec![("a".into(), "a".into()), ("b".into(), "c".into())]
        );
        assert_eq!(m[2].bindings, vec![("*".into(), "m".into())]);
        // a computed specifier outside the checked helper is refused; the helper's own `import(s)` is admitted
        let m = |js: &str| module_imports(js, &js_tokenize(js).unwrap());
        for js in [
            "const p = import(name);\n",
            "const p = import(`./${pyStr(n)}.js`);\n",
            "const p = import(\"pyths-runtime/stdlib/\" + n);\n",
            "const p = import(`pyths-runtime/${n}`);\n",
            "const p = import(`./x.js`);\n",
        ] {
            assert!(
                m(js).unwrap_err().contains("not one string literal"),
                "{js}"
            );
        }
        let h = import_module_helper();
        assert!(m(&h).unwrap().imports.is_empty());
        assert!(m(&format!("{h}const p = import(name);\n")).is_err());
        // the helper text inside a string or a comment is not the helper
        assert!(m(&format!("const t = {:?}; import(s);\n", h)).is_err());
    }

    /// Codex r2 F2: the tokenizer decides regex vs division where the lexical context decides it, and fails
    /// closed where it does not.
    #[test]
    fn the_tokenizer_decides_or_fails_closed() {
        let kinds = |js: &str| -> Result<Vec<&'static str>, String> {
            Ok(js_tokenize(js)?
                .into_iter()
                .filter_map(|(t, _)| match t {
                    JsTok::Regex => Some("re"),
                    JsTok::Punct("/" | "/=") => Some("div"),
                    _ => None,
                })
                .collect())
        };
        for (js, want) in [
            ("(a + b) / 2;", vec!["div"]),
            ("f(x) / g(y) / 2;", vec!["div", "div"]),
            ("if (x) /re/.test(y);", vec!["re"]),
            ("while (f(x)) /a/g.exec(s);", vec!["re"]),
            ("for (;;) /a/.test(s);", vec!["re"]),
            ("for await (const x of y) /r/.test(x);", vec!["re"]),
            ("o.return / 2; o.if / 3;", vec!["div", "div"]),
            ("if (a) x; else /r/.test(s);", vec!["re"]),
            ("do /r/.test(s); while (0);", vec!["re"]),
            ("x = of / 2;", vec!["div"]),
            (
                "a[0] / 2; i++ / 2; 1 / 2; \"s\" / 2;",
                vec!["div", "div", "div", "div"],
            ),
            ("return /x/;", vec!["re"]),
            ("x /= 2;", vec!["div"]),
            ("`a${b / 2}c`;", vec!["div"]),
            ("`a${/r/.source}`;", vec!["re"]),
        ] {
            assert_eq!(kinds(js).unwrap(), want, "{js}");
        }
        for js in [
            "{ } /{/.test(0);",
            "function f() {} /x/;",
            "for (const x of /a/g.exec(s)) ;",
        ] {
            let e = kinds(js).unwrap_err();
            assert!(e.contains("cannot classify"), "{js}: {e}");
        }
    }

    /// Codex r2 F2 control: the planted shape that hid a key and an import from the guessing tokenizer goes RED in
    /// the shipped compile (decided: lexed as a regex, so the rest is judged), and the undecidable shape after `}`
    /// goes RED as unclassifiable.
    #[test]
    fn a_guarded_item_after_an_ambiguous_slash_is_red() {
        let compile = |body: &str, inline: bool| {
            crate::package_imports::tests::compile_err(
                "print(1)\n",
                inline,
                None,
                vec![(crate::emit::Plant::Body, body.to_string())],
            )
        };
        for inline in [false, true] {
            let e = compile(
                "if (true) /{/.test(0); const obj = {__proto__: {marker: 1}};\n",
                inline,
            )
            .unwrap_or_else(|| panic!("if-head key inline={inline}: not RED"));
            assert!(e.contains("__proto__"), "{e}");
            let e = compile(
                "if (true) /{/.test(0); import \"pyths-runtime/stdlib/nosuch\";\n",
                inline,
            )
            .unwrap_or_else(|| panic!("if-head import inline={inline}: not RED"));
            assert!(e.contains("nosuch"), "{e}");
            for body in [
                "{ } /{/.test(0); const obj = {__proto__: {marker: 1}};\n",
                "{ } /{/.test(0); import \"pyths-runtime/stdlib/nosuch\";\n",
            ] {
                let e = compile(body, inline)
                    .unwrap_or_else(|| panic!("{body} inline={inline}: not RED"));
                assert!(e.contains("cannot classify"), "{e}");
            }
        }
    }

    /// Every shipped runtime package file tokenizes (the crm reach indexes them; an unclassifiable `/` there would
    /// make every compile that reaches the file refuse).
    #[test]
    fn every_runtime_package_file_tokenizes() {
        let mut n = 0;
        for (p, text) in pyths_runtime::runtime_package_files() {
            if p.ends_with(".js") || p.ends_with(".mjs") {
                js_tokenize(text).unwrap_or_else(|e| panic!("{p}: {e}"));
                n += 1;
            }
        }
        assert!(n > 20, "{n} runtime files");
    }
}
