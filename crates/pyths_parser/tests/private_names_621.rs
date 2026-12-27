//! Class-private name mangling at `parse`: every identifier position CPython mangles is
//! rewritten, every position it leaves alone is left alone, and `parse_lossless` keeps the source
//! spelling. The expected names are CPython 3.14.7's own (`co_names` / `co_varnames` /
//! `co_consts` of this same program). The value-level differential is
//! `tests/differential/corpus.d/private_names_621.json`.

const PROGRAM: &str = r#"
__top = 0
class A:
    __ca: __AT = 1
    __slots__ = ("__s",)
    def kw(self, f):
        return f(__k=1)
    def imp(self):
        import __m
        import __p.q
        import os as __al
        from __fm import __fn
        from os import path as __fa
    def pat(self, v):
        match v:
            case {"k": __mv}:
                pass
            case [__a, *__st]:
                pass
            case __Q.__r:
                pass
            case __C():
                pass
            case (1, 2) as __as:
                pass
    def names(self):
        try:
            pass
        except E as __e:
            pass
        with x as __w:
            pass
        for __i in y:
            pass
        global __g
        __g = 1
        lambda __lp: __lp
        [__c for __c in y]
        del self.__d
        self.__aug += 1
        (__wal := 1)
        f"{__fs}"
        getattr(self, "__str")
    def ann(self, __p: __T = __dflt, *__va, __ko=1, **__kwargs) -> __R:
        def inner():
            nonlocal __p
            return __p.__deep
    @__deco
    def __meth(self):
        pass
    class __In(__Base):
        def m(self):
            return self.__z
    class __:
        def m(self):
            return self.__z
    class __D__:
        def m(self):
            return self.__z, self.__z__, self.__, self.___, self._z
def outside(o):
    return o.__x
"#;

/// Every identifier-carrying string of the tree, in a form that can be searched by name.
fn idents(source: &str, lossless: bool) -> String {
    let module = if lossless {
        pyths_parser::parse_lossless(source)
    } else {
        pyths_parser::parse(source)
    }
    .expect("parses");
    format!("{module:?}")
}

fn has(dbg: &str, name: &str) -> bool {
    dbg.contains(&format!("\"{name}\""))
}

#[test]
fn test_private_names_every_cpython_position_is_mangled() {
    let dbg = idents(PROGRAM, false);
    for name in [
        // class attribute, its annotation
        "_A__ca",
        "_A__AT",
        // imports: module name and bound name; alias; `from` module, name and alias
        "_A__m",
        "_A__al",
        "_A__fm",
        "_A__fn",
        "_A__fa",
        // match: mapping value capture, sequence capture, star, value pattern (both parts),
        // class pattern, `as`
        "_A__mv",
        "_A__a",
        "_A__st",
        "_A__Q",
        "_A__r",
        "_A__C",
        "_A__as",
        // except-as, with-as, loop target, global, lambda parameter, comprehension target,
        // attribute delete / augmented assignment, walrus, f-string expression
        "_A__e",
        "_A__w",
        "_A__i",
        "_A__g",
        "_A__lp",
        "_A__c",
        "_A__d",
        "_A__aug",
        "_A__wal",
        "_A__fs",
        // parameters of every kind, annotation, default, return annotation
        "_A__p",
        "_A__T",
        "_A__dflt",
        "_A__va",
        "_A__ko",
        "_A__kwargs",
        "_A__R",
        // nested function: nonlocal, attribute
        "_A__deep",
        // decorator, method name, nested class name and its base
        "_A__deco",
        "_A__meth",
        "_A__In",
        "_A__Base",
        // the innermost class wins, with its leading underscores stripped
        "_In__z",
        "_D____z",
    ] {
        assert!(has(&dbg, name), "{name} must appear in the parsed tree");
    }
    // (`__meth` and `__In` remain as the recorded source spellings of their definitions)
    for source_spelling in [
        "__ca", "__AT", "__m", "__al", "__fm", "__fn", "__fa", "__mv", "__a", "__st", "__Q", "__r",
        "__C", "__as", "__e", "__w", "__i", "__g", "__lp", "__c", "__d", "__aug", "__wal", "__fs",
        "__p", "__T", "__dflt", "__va", "__ko", "__kwargs", "__R", "__deep", "__deco", "__Base",
    ] {
        assert!(
            !has(&dbg, source_spelling),
            "{source_spelling} must not survive as an identifier"
        );
    }
}

#[test]
fn test_private_names_cpython_unmangled_positions_stay() {
    let dbg = idents(PROGRAM, false);
    for name in [
        "__top", // module level
        "__k",   // a keyword NAME at a call
        "__s",   // a `__slots__` entry (a string)
        "__str", // a getattr string
        "__p.q", // a dotted import name
        "__x",   // an attribute outside any class
        "__z__", // ends with two underscores
        "___",   // only underscores
        "_z",    // one leading underscore
        "__slots__",
    ] {
        assert!(has(&dbg, name), "{name} must be left as written");
    }
    // inside `class __` (a name that is only underscores) nothing is mangled
    assert!(has(&dbg, "__z"));
    for wrong in [
        "_A__k", "_A__s", "_A__str", "_A__top", "_A__x", "_A__z", "___z",
    ] {
        assert!(!has(&dbg, wrong), "{wrong} must not be produced");
    }
}

#[test]
fn test_private_names_parse_lossless_keeps_source_spelling() {
    let dbg = idents(PROGRAM, true);
    assert!(has(&dbg, "__meth") && has(&dbg, "__ca") && has(&dbg, "__d"));
    assert!(
        !dbg.contains("_A__"),
        "the printer's tree carries no mangled name"
    );
}

fn defs(module: &pyths_syntax::ast::Module) -> Vec<(String, Option<String>)> {
    use pyths_syntax::ast::{Stmt, StmtKind};
    fn walk(body: &[Stmt], out: &mut Vec<(String, Option<String>)>) {
        for s in body {
            match &s.kind {
                StmtKind::FuncDef {
                    name,
                    source_name,
                    body,
                    ..
                }
                | StmtKind::ClassDef {
                    name,
                    source_name,
                    body,
                    ..
                } => {
                    out.push((name.clone(), source_name.clone()));
                    walk(body, out);
                }
                _ => {}
            }
        }
    }
    let mut out = Vec::new();
    walk(&module.body, &mut out);
    out
}

#[test]
fn test_private_names_definition_keeps_its_source_spelling() {
    let module = pyths_parser::parse(PROGRAM).expect("parses");
    let mangled: Vec<_> = defs(&module)
        .into_iter()
        .filter(|(_, s)| s.is_some())
        .collect();
    assert_eq!(
        mangled,
        [
            ("_A__meth".to_string(), Some("__meth".to_string())),
            ("_A__In".to_string(), Some("__In".to_string())),
        ]
    );
    let lossless = pyths_parser::parse_lossless(PROGRAM).expect("parses");
    assert!(defs(&lossless).iter().all(|(_, s)| s.is_none()));
}

#[test]
fn test_private_names_definitions_binding_one_name_each_keep_their_own() {
    // CPython compiles all of these; each definition keeps its own `__name__`.
    type Want<'a> = &'a [(&'a str, Option<&'a str>)];
    let cases: &[(&str, Want)] = &[
        // a private method beside a module function written as its mangled name
        (
            "class A:\n    def __f(self):\n        return 1\ndef _A__f():\n    return 2\n",
            &[("A", None), ("_A__f", Some("__f")), ("_A__f", None)],
        ),
        // a private method beside a hand-mangled one in the same class (a redefinition)
        (
            "class A:\n    def __f(self):\n        pass\n    def _A__f(self):\n        pass\n",
            &[("A", None), ("_A__f", Some("__f")), ("_A__f", None)],
        ),
        // two classes whose private names mangle to one spelling
        (
            "class A:\n    def ___f(self):\n        pass\nclass A_:\n    def __f(self):\n        pass\n",
            &[
                ("A", None),
                ("_A___f", Some("___f")),
                ("A_", None),
                ("_A___f", Some("__f")),
            ],
        ),
    ];
    for (src, want) in cases {
        let module = pyths_parser::parse(src).unwrap_or_else(|e| panic!("{src}: {e:?}"));
        let got = defs(&module);
        let want: Vec<(String, Option<String>)> = want
            .iter()
            .map(|(n, s)| (n.to_string(), s.map(str::to_string)))
            .collect();
        assert_eq!(got, want, "{src}");
    }
}

#[test]
fn test_private_names_dotted_import_binds_the_mangled_head() {
    use pyths_syntax::ast::StmtKind;
    // `import __p.q` in class `A` imports `__p.q` and binds `_A__p` (CPython: IMPORT_NAME
    // '__p.q', STORE_FAST '_A__p'); with an alias, only the alias is a binding.
    let src = "class A:\n    def f(self):\n        import __p.q\n        import __p.q as __r\n        import __m\n        return 0\n";
    let module = pyths_parser::parse(src).expect("parses");
    let StmtKind::ClassDef { body, .. } = &module.body[0].kind else {
        panic!()
    };
    let StmtKind::FuncDef { body, .. } = &body[0].kind else {
        panic!()
    };
    let mut got = Vec::new();
    for s in &body[..3] {
        let StmtKind::Import { names } = &s.kind else {
            panic!()
        };
        let a = &names[0];
        got.push((a.name.clone(), a.alias.clone(), a.module_path().to_string()));
    }
    assert_eq!(
        got,
        [
            ("_A__p.q".to_string(), None, "__p.q".to_string()),
            (
                "__p.q".to_string(),
                Some("_A__r".to_string()),
                "__p.q".to_string()
            ),
            ("_A__m".to_string(), None, "_A__m".to_string()),
        ]
    );
}
