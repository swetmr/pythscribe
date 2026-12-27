//! The runtime's own property names (`brand_names.txt`): a program may not spell one.
//!
//! The runtime recognises its own kinds of value by a string-keyed property (`v.__pyfloat__ === true` is "a float
//! box", `__pytuple__` "a tuple", ...), and a Python attribute is emitted as a JS property of the same spelling. So
//! `class F: __pyfloat__ = True` made `type(F())` print `float`, where CPython's kind is `Py_TYPE(o)`, which no
//! attribute store reaches (`Objects/typeobject.c:type_vectorcall`, `PyObject_TypeCheck`). Every spelling the
//! compiler can see is refused here, in the boundary pre-pass, with the key `brand:<name>`: a name (variable,
//! parameter, `def`, `class`, import alias, `global`, match capture), an attribute (store, `del`, read), a keyword
//! argument, the literal name of `setattr` / `delattr` / `getattr` / `hasattr`, a `__slots__` entry and a key of a
//! `**{...}` literal. A name computed at run time is not seen (documented).

use pyths_syntax::ast::*;
use pyths_syntax::walk::{for_each_child_body, for_each_stmt_expr, walk_expr};

pub const CLASS_BRAND: &str = "runtime-brand";

/// The listed names (the data file, comments and blank lines skipped).
pub fn names() -> impl Iterator<Item = &'static str> {
    include_str!("brand_names.txt")
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        // paired control: one name dropped from the list
        .filter(|n| !(*n == "__pyfloat__" && crate::test_faults::is_active("brand1_drop_name")))
}

pub fn is_brand(name: &str) -> bool {
    name.starts_with("__py") && name.ends_with("__") && names().any(|n| n == name)
}

pub fn message(name: &str, construct: &str) -> String {
    format!(
        "brand:{name}: {construct}: `{name}` is a property name the PythScribe runtime reserves to recognise \
         its own values, so a program cannot bind, store, delete or read it; rename it (for example `py_flag`)"
    )
}

/// Every spelling of a listed name in `module`, in source order (one diagnostic per construct).
pub fn check(module: &Module) -> Vec<String> {
    let mut out = Vec::new();
    stmts(&module.body, &mut out);
    out
}

fn hit(out: &mut Vec<String>, name: &str, construct: &str) {
    if is_brand(name) {
        out.push(message(name, &construct.replace("{}", name)));
    }
}

fn params(ps: &[Param], out: &mut Vec<String>) {
    for p in ps {
        hit(out, &p.name, "the parameter `{}`");
    }
}

fn pattern(p: &Pattern, out: &mut Vec<String>) {
    match p {
        Pattern::Capture(n) | Pattern::Star(Some(n)) => hit(out, n, "the match capture `{}`"),
        Pattern::As { pattern: q, name } => {
            hit(out, name, "the match capture `{}`");
            pattern(q, out);
        }
        Pattern::Keyword { pattern: q, .. } => pattern(q, out),
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            args.iter().for_each(|a| pattern(a, out))
        }
        Pattern::Mapping(items) => items.iter().for_each(|(_, q)| pattern(q, out)),
        Pattern::Wildcard | Pattern::Star(None) | Pattern::Literal(_) | Pattern::Value(_) => {}
    }
}

fn str_lit(e: &Expr) -> Option<&str> {
    match &e.kind {
        ExprKind::StringLiteral(s) => Some(s),
        _ => None,
    }
}

fn stmts(body: &[Stmt], out: &mut Vec<String>) {
    for s in body {
        match &s.kind {
            StmtKind::FuncDef {
                name,
                source_name,
                params: ps,
                body,
                ..
            } => {
                hit(out, source_name.as_deref().unwrap_or(name), "`def {}`");
                params(ps, out);
                stmts(body, out);
            }
            StmtKind::ClassDef {
                name,
                source_name,
                body,
                ..
            } => {
                hit(out, source_name.as_deref().unwrap_or(name), "`class {}`");
                stmts(body, out);
            }
            StmtKind::Import { names } | StmtKind::ImportFrom { names, .. } => {
                for a in names {
                    for n in a.name.split('.').chain(a.alias.as_deref()) {
                        hit(out, n, "the imported name `{}`");
                    }
                }
            }
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => ns
                .iter()
                .for_each(|n| hit(out, n, "the declared name `{}`")),
            StmtKind::Try { handlers, .. } => handlers
                .iter()
                .filter_map(|h| h.name.as_deref())
                .for_each(|n| hit(out, n, "the exception name `{}`")),
            StmtKind::Match { cases, .. } => cases.iter().for_each(|c| pattern(&c.pattern, out)),
            StmtKind::Assign { targets, value }
                if targets
                    .iter()
                    .any(|t| matches!(&t.kind, ExprKind::Name(n) if n == "__slots__")) =>
            {
                walk_expr(value, &mut |e| {
                    if let Some(n) = str_lit(e) {
                        hit(out, n, "the `__slots__` entry '{}'");
                    }
                })
            }
            _ => {}
        }
        for_each_stmt_expr(s, &mut |e| walk_expr(e, &mut |x| expr(x, out)));
        for_each_child_body(s, &mut |b| stmts(b, out));
    }
}

fn expr(e: &Expr, out: &mut Vec<String>) {
    match &e.kind {
        ExprKind::Name(n) => hit(out, n, "the name `{}`"),
        ExprKind::Attribute { attr, .. } => hit(out, attr, "the attribute `.{}`"),
        ExprKind::Lambda { params: ps, .. } => params(ps, out),
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            for k in kwargs {
                match (&k.name, &k.value.kind) {
                    (Some(n), _) => hit(out, n, "the keyword argument `{}=`"),
                    (None, ExprKind::Dict { items }) => {
                        for it in items {
                            if let DictItem::KeyValue { key, .. } = it {
                                if let Some(n) = str_lit(key) {
                                    hit(out, n, "the `**{...}` key '{}'");
                                }
                            }
                        }
                    }
                    _ => {}
                }
            }
            let attr_builtin = matches!(&func.kind, ExprKind::Name(f)
                if matches!(f.as_str(), "setattr" | "delattr" | "getattr" | "hasattr"));
            if attr_builtin && !crate::test_faults::is_active("brand1_no_literal_name") {
                if let Some(n) = args.get(1).and_then(str_lit) {
                    hit(out, n, "the attribute name '{}' of a `setattr` / `delattr` / `getattr` / `hasattr` call");
                }
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;
    use std::path::Path;

    fn refusals(src: &str) -> Vec<String> {
        let module = pyths_parser::parse(src).expect("parses");
        crate::boundary::boundary_report(&module)
            .refusals
            .into_iter()
            .filter(|r| r.class == CLASS_BRAND)
            .map(|r| r.message)
            .collect()
    }

    /// Every `__py...__` spelling in `src` that the list lacks.
    fn unlisted(src: &str) -> BTreeSet<String> {
        let b = src.as_bytes();
        let mut out = BTreeSet::new();
        let mut i = 0;
        while let Some(off) = src[i..].find("__py") {
            let start = i + off;
            let mut j = start + 4;
            while j < b.len()
                && (b[j].is_ascii_lowercase() || b[j].is_ascii_digit() || b[j] == b'_')
            {
                j += 1;
            }
            let tok = &src[start..j];
            // the longest `__py<word>(_<word>)*__` prefix of the run
            if let Some(end) = tok[4..].find("__").map(|e| 4 + e + 2) {
                let name = &tok[..end];
                if name.len() > 6 && !names().any(|n| n == name) {
                    out.insert(name.to_string());
                }
            }
            i = j.max(start + 1);
        }
        out
    }

    fn shipped_sources() -> Vec<std::path::PathBuf> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let mut files = Vec::new();
        let mut stack = vec![
            root.join("runtime/src"),
            root.join("runtime/asyncio.js"),
            root.join("crates/pyths_codegen_js/src"),
            root.join("crates/pyths_codegen_wasm/src"),
            root.join("pythscribe/ffi"),
            root.join("pythscribe/streamlit"),
            root.join("pythscribe/gradio"),
        ];
        while let Some(p) = stack.pop() {
            if p.is_dir() {
                for e in std::fs::read_dir(&p).unwrap() {
                    let q = e.unwrap().path();
                    let n = q.file_name().unwrap().to_string_lossy().into_owned();
                    if n != "node_modules"
                        && n != "fixtures"
                        && !n.contains("test")
                        && !n.contains("fixture")
                    {
                        stack.push(q);
                    }
                }
            } else if matches!(
                p.extension().and_then(|x| x.to_str()),
                Some("js" | "mjs" | "rs")
            ) && p.file_name().unwrap() != "brand_names.rs"
            {
                files.push(p);
            }
        }
        files
    }

    #[test]
    fn test_brand1_runtime_spells_only_listed_names() {
        let files = shipped_sources();
        assert!(files.len() > 50, "the scan reached {} files", files.len());
        let mut found = BTreeSet::new();
        for f in &files {
            found.extend(unlisted(&std::fs::read_to_string(f).unwrap()));
        }
        assert!(
            found.is_empty(),
            "runtime property names missing from brand_names.txt: {found:?}"
        );
    }

    #[test]
    fn test_brand1_planted_runtime_read_goes_red() {
        let runtime = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../runtime/src/runtime.js"),
        )
        .unwrap();
        assert!(unlisted(&runtime).is_empty());
        let planted = format!("{runtime}\nif (v.__pynewkind__ === true) return 1;\n");
        assert_eq!(
            unlisted(&planted),
            BTreeSet::from(["__pynewkind__".to_string()])
        );
    }

    #[test]
    fn test_brand1_list_size_and_shape() {
        let all: Vec<_> = names().collect();
        assert_eq!(all.len(), 60);
        assert!(all
            .iter()
            .all(|n| n.starts_with("__py") && n.ends_with("__")));
    }

    #[test]
    fn test_brand1_each_form_is_refused_with_the_key() {
        for src in [
            "class F:\n    __pyfloat__ = True\n",
            "class F:\n    @property\n    def __pyfloat__(self):\n        return True\n",
            "class F:\n    def __init__(self):\n        self.__pyfloat__ = True\n",
            "x = object()\nsetattr(x, '__pyfloat__', True)\n",
            "x = object()\nprint(getattr(x, '__pyfloat__', None))\n",
            "class F:\n    __slots__ = ('__pyfloat__',)\n",
            "def f(**kw):\n    return kw\nf(__pyfloat__=1)\n",
            "def f(**kw):\n    return kw\nf(**{'__pyfloat__': 1})\n",
            "__pyfloat__ = 1\n",
        ] {
            let r = refusals(src);
            assert!(
                !r.is_empty() && r.iter().all(|m| m.starts_with("brand:__pyfloat__: ")),
                "{src}: {r:?}"
            );
        }
        // an ordinary program and a computed name compile
        assert!(refusals("class F:\n    pyfloat = True\nn = '__pyfloat__'\nprint(n)\n").is_empty());
    }

    #[test]
    fn test_brand1_controls_go_red() {
        crate::test_faults::set_thread(Some("brand1_drop_name"));
        let dropped = refusals("class F:\n    __pyfloat__ = True\n");
        crate::test_faults::set_thread(Some("brand1_no_literal_name"));
        let no_literal = refusals("x = object()\nsetattr(x, '__pyfloat__', True)\n");
        crate::test_faults::set_thread(None);
        assert!(dropped.is_empty() && no_literal.is_empty());
    }
}
