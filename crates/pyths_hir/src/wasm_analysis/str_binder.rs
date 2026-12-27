//! A.4 A4-O (spec `specs/22-10-26-lib-a4-string-subset`, requirements §8.4 R-A4-65, §8.3 R-A4-60, plan O.1 /
//! O.5): THE argument binder of every admitted `str` method on the WASM lane (the #483 class).
//!
//! One table, keyed on CPython's signature of each method, INTERSECTED over CPython 3.10-3.14 (D-A6): a parameter
//! is positional-only unless every supported minor accepts it as a keyword. Admission (`str_subset`) and the
//! codegen (`str_ops`) call the SAME [`bind`], so the lowering receives the bound argument slots in CPython's
//! parameter order and never re-reads a keyword. A keyword is never dropped: an unknown or duplicate keyword, a
//! keyword for a positional-only parameter, too many or too few arguments are refused here, so the function stays
//! on its fallback path, where CPython raises its own `TypeError`. The static TYPE of each slot is the typer's to
//! check ([`Param::kind`]); this module owns the shape.
//!
//! MU3's arms (plan O.5) come from the one list [`MU3_METHODS`] plus the no-argument / `None` forms of `strip` /
//! `split` / `rsplit` (the UCD whitespace rows of requirements §6.2), behind the ONE switch [`ucd_live`] (MU3 3.1):
//! while [`UCD_ARMS_LIVE`] is off every one of them keeps its named refusal. This module is also the ONE authority on
//! which `pyths_ucd` entries each arm reads ([`ucd_entries`]) and on the constant `translate` table
//! ([`trans_table`], [`encode_table`]).

use pyths_syntax::ast::{DictItem, Expr, ExprKind, Keyword};

use super::AdmissionFaults;

/// The static kind a slot accepts (checked by the typer against the argument's kind).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    /// a `str`
    Str,
    /// a `str` or a tuple of `str` (`startswith` / `endswith`)
    StrOrTuple,
    /// an index bound: an `int`, a `bool` or `None` (`slice indices must be integers or None`)
    Bound,
    /// an `int` or a `bool`
    Int,
    /// an iterable of `str` (`join`)
    Iterable,
    /// a `str` or the `None` literal (`strip(None)`, `split(None)`: MU3's whitespace arms)
    OptStr,
    /// a compile-time constant `str.maketrans(...)` over literals (`translate`, U-4's limit)
    Table,
}

/// One parameter of a method signature.
#[derive(Debug, Clone, Copy)]
pub struct Param {
    pub name: &'static str,
    pub kind: Kind,
    pub required: bool,
    /// accepted as a keyword on EVERY supported minor
    pub keyword: bool,
}

const fn p(name: &'static str, kind: Kind, required: bool, keyword: bool) -> Param {
    Param {
        name,
        kind,
        required,
        keyword,
    }
}

/// The signature table of the A.4-owned methods (CPython `Objects/unicodeobject.c` / `clinic`, intersected).
pub fn signature(method: &str) -> Option<&'static [Param]> {
    use Kind::*;
    const SEARCH: &[Param] = &[
        p("sub", Str, true, false),
        p("start", Bound, false, false),
        p("end", Bound, false, false),
    ];
    const AFFIX: &[Param] = &[
        p("prefix", StrOrTuple, true, false),
        p("start", Bound, false, false),
        p("end", Bound, false, false),
    ];
    // `count` became a keyword in 3.13: positional-only in the intersection (R-A4-60)
    const REPLACE: &[Param] = &[
        p("old", Str, true, false),
        p("new", Str, true, false),
        p("count", Int, false, false),
    ];
    // `sep` / `maxsplit` are keywords on 3.10-3.14; `sep=None` / no `sep` is MU3's (UCD whitespace)
    const SPLIT: &[Param] = &[
        p("sep", OptStr, false, true),
        p("maxsplit", Int, false, true),
    ];
    const ONE_STR: &[Param] = &[p("sep", Str, true, false)];
    const CHARS: &[Param] = &[p("chars", OptStr, false, false)];
    const AFFIX1: &[Param] = &[p("prefix", Str, true, false)];
    const WIDTH: &[Param] = &[p("width", Int, true, false)];
    const PAD: &[Param] = &[
        p("width", Int, true, false),
        p("fillchar", Str, false, false),
    ];
    const JOIN: &[Param] = &[p("iterable", Iterable, true, false)];
    const NONE: &[Param] = &[];
    // `keepends` is a keyword on 3.10-3.14; 3.10 / 3.11 take an `int` only (`bool(accept={int})`): Int is the
    // intersection (R-A4-60)
    const LINES: &[Param] = &[p("keepends", Int, false, true)];
    const TABLE: &[Param] = &[p("table", Table, true, false)];
    Some(match method {
        "find" | "rfind" | "index" | "rindex" | "count" => SEARCH,
        "startswith" | "endswith" => AFFIX,
        "replace" => REPLACE,
        "split" | "rsplit" => SPLIT,
        "partition" | "rpartition" => ONE_STR,
        "strip" | "lstrip" | "rstrip" => CHARS,
        "removeprefix" | "removesuffix" => AFFIX1,
        "zfill" => WIDTH,
        "ljust" | "rjust" | "center" => PAD,
        "join" => JOIN,
        "isascii" | "isalpha" | "isdigit" | "isdecimal" | "isnumeric" | "isalnum" | "isspace"
        | "isupper" | "islower" | "istitle" | "isprintable" | "isidentifier" | "lower"
        | "upper" | "casefold" | "title" | "capitalize" | "swapcase" => NONE,
        "splitlines" => LINES,
        "translate" => TABLE,
        _ => return None,
    })
}

/// The str methods whose CPython semantics read the UCD: MU3's arms (requirements §6.2), named refusals until MU3
/// flips them on through this spec's admission entry (plan O.5).
pub const MU3_METHODS: &[&str] = &[
    "isalpha",
    "isdigit",
    "isdecimal",
    "isnumeric",
    "isalnum",
    "isspace",
    "isupper",
    "islower",
    "istitle",
    "isprintable",
    "isidentifier",
    "lower",
    "upper",
    "casefold",
    "title",
    "capitalize",
    "swapcase",
    "splitlines",
    "translate",
];

/// MU3 3.1 (OQ-1 in `kg_consult/KG_CONSULT_mu3.md`): the ONE switch of the U-4 arms. Plan 3.5 merges "before or with"
/// 3.1 and the UCD splice is 3.3, so a kernel admitted today could not be built: the arms keep their named refusal and
/// the shipped behaviour until BOTH land, which flip this one line. The test builds run the arms through
/// `AdmissionFaults::ucd_arms_live`.
pub const UCD_ARMS_LIVE: bool = false;

/// Are the U-4 arms admitted?
pub fn ucd_live(faults: AdmissionFaults) -> bool {
    UCD_ARMS_LIVE || faults.ucd_arms_live
}

/// What the codegen binds with: the admission already decided, so the switch is never re-judged at a lowering.
pub fn lowering_faults() -> AdmissionFaults {
    AdmissionFaults {
        ucd_arms_live: true,
        ..Default::default()
    }
}

/// The `pyths_ucd` entries a bound call reads (the ONE authority: the import pre-pass, and 3.5's `reads_ucd`, read
/// the set the admission recorded from here). `ws` = the whitespace form of `strip` / `split` / `rsplit`.
pub fn ucd_entries(method: &str, ws: bool) -> &'static [&'static str] {
    match method {
        "isalpha" => &["isalpha"],
        "isdigit" => &["isdigit"],
        "isdecimal" => &["isdecimal"],
        "isnumeric" => &["isnumeric"],
        "isalnum" => &["isalnum"],
        "isspace" => &["isspace"],
        "isupper" => &["isupper"],
        "islower" => &["islower"],
        "istitle" => &["istitle"],
        "isprintable" => &["isprintable"],
        "isidentifier" => &["isidentifier"],
        "lower" | "upper" | "casefold" | "title" | "capitalize" | "swapcase" => {
            &["case_len", "case_into"]
        }
        "splitlines" => &["lines_count", "lines_into"],
        "strip" | "lstrip" | "rstrip" if ws => &["strip"],
        "split" | "rsplit" if ws => &["split_count", "split_into"],
        _ => &[],
    }
}

/// The case-op selector of `ucd_case_len` / `ucd_case_into` (the blob ABI).
pub fn case_op(method: &str) -> Option<i32> {
    Some(match method {
        "lower" => 0,
        "upper" => 1,
        "casefold" => 2,
        "title" => 3,
        "capitalize" => 4,
        "swapcase" => 5,
        _ => return None,
    })
}

/// Is slot `e` of a `chars` / `sep` parameter the whitespace form (absent, or the `None` literal)?
pub fn is_ws_slot(e: Option<&Expr>) -> bool {
    e.is_none_or(is_none_literal)
}

/// One entry of a constant `translate` table: the code point and its replacement (`None` deletes it).
pub type TableEntry = (char, Option<String>);

fn one_char(s: &str) -> Option<char> {
    let mut c = s.chars();
    match (c.next(), c.next()) {
        (Some(x), None) => Some(x),
        _ => None,
    }
}

fn surrogate_free(s: &str) -> Result<&str, String> {
    if super::str_subset::literal_has_lone_surrogate(s) {
        return Err("a table literal holding a lone surrogate".into());
    }
    Ok(s)
}

fn put_entry(out: &mut Vec<TableEntry>, k: char, v: Option<String>) {
    match out.iter_mut().find(|(x, _)| *x == k) {
        Some(e) => e.1 = v,
        None => out.push((k, v)),
    }
}

/// The dict form of `str.maketrans` (`Err` names the form: CPython raises on some of these, and every one is refused
/// so the fallback path decides).
fn dict_table(items: &[DictItem]) -> Result<Vec<TableEntry>, String> {
    let mut out: Vec<TableEntry> = vec![];
    for it in items {
        let DictItem::KeyValue { key, value } = it else {
            return Err("a `**` item in the table".into());
        };
        let k = match &key.kind {
            ExprKind::StringLiteral(s) => {
                one_char(surrogate_free(s)?).ok_or("a table key that is not one code point")?
            }
            ExprKind::IntLiteral(v) => u32::try_from(*v)
                .ok()
                .and_then(char::from_u32)
                .ok_or("a table key that is not a code point")?,
            _ => return Err("a table key that is not a literal".into()),
        };
        let v = match &value.kind {
            ExprKind::StringLiteral(s) => Some(surrogate_free(s)?.to_string()),
            ExprKind::IntLiteral(v) => Some(
                u32::try_from(*v)
                    .ok()
                    .and_then(char::from_u32)
                    .ok_or("a table value that is not a code point")?
                    .to_string(),
            ),
            _ if is_none_literal(value) => None,
            _ => return Err("a table value that is not a literal".into()),
        };
        put_entry(&mut out, k, v);
    }
    Ok(out)
}

fn str_lit(e: &Expr) -> Result<&str, String> {
    match &e.kind {
        ExprKind::StringLiteral(s) => surrogate_free(s),
        _ => Err("a `str.maketrans` argument that is not a literal".into()),
    }
}

/// U-4's limit: `e` is a compile-time constant `str.maketrans(...)` over literals. The caller checks that `str` is
/// the builtin. `Ok` = the table, in insertion order, later keys overriding (CPython builds a dict).
pub fn trans_table(e: &Expr) -> Result<Vec<TableEntry>, String> {
    const NOT_CALL: &str = "an argument that is not a `str.maketrans(...)` call";
    let ExprKind::Call {
        func,
        args,
        kwargs,
        optional: false,
    } = &e.kind
    else {
        return Err(NOT_CALL.into());
    };
    let ExprKind::Attribute { value, attr, .. } = &func.kind else {
        return Err(NOT_CALL.into());
    };
    if attr != "maketrans"
        || !matches!(&value.kind, ExprKind::Name(n) if n == "str")
        || !kwargs.is_empty()
    {
        return Err(NOT_CALL.into());
    }
    match args.as_slice() {
        [Expr {
            kind: ExprKind::Dict { items },
            ..
        }] => dict_table(items),
        [x, y] | [x, y, _] => {
            let (xs, ys) = (str_lit(x)?, str_lit(y)?);
            if xs.chars().count() != ys.chars().count() {
                return Err("two `str.maketrans` strings of different lengths".into());
            }
            let mut out = vec![];
            for (a, b) in xs.chars().zip(ys.chars()) {
                put_entry(&mut out, a, Some(b.to_string()));
            }
            if let [_, _, z] = args.as_slice() {
                for c in str_lit(z)?.chars() {
                    put_entry(&mut out, c, None);
                }
            }
            Ok(out)
        }
        _ => Err("a `str.maketrans` form that is not a dict display or 2 / 3 strings".into()),
    }
}

/// The largest UTF-8 byte length of one table value (the encoding's count is one ASCII byte).
pub const TABLE_VALUE_MAX: usize = 126;

/// The table as the pooled literal `__s_translate` walks: for each entry the key's UTF-8, one ASCII byte `n + 1`, then
/// the `n` replacement bytes (`n = 0` deletes). `Err` = a value over [`TABLE_VALUE_MAX`] (refused, named).
pub fn encode_table(entries: &[TableEntry]) -> Result<String, String> {
    let mut out = String::new();
    for (k, v) in entries {
        let r = v.as_deref().unwrap_or("");
        if r.len() > TABLE_VALUE_MAX {
            return Err(format!(
                "a table value of {} UTF-8 bytes (the WASM table holds at most {TABLE_VALUE_MAX})",
                r.len()
            ));
        }
        out.push(*k);
        out.push(char::from(r.len() as u8 + 1));
        out.push_str(r);
    }
    Ok(out)
}

/// The bound call: the method and one slot per parameter, in CPython's parameter order (`None` = absent).
#[derive(Debug)]
pub struct Bound<'a> {
    pub method: String,
    pub slots: Vec<Option<&'a Expr>>,
}

impl<'a> Bound<'a> {
    /// The argument bound to parameter `name` (absent or not a parameter of the method: `None`).
    pub fn get(&self, name: &str) -> Option<&'a Expr> {
        let sig = signature(&self.method)?;
        let i = sig.iter().position(|q| q.name == name)?;
        self.slots.get(i).copied().flatten()
    }
}

fn mu3(method: &str, what: &str) -> String {
    format!(
        "[A.4 str-form-not-admitted] the str method `.{method}()`{what} reads the Unicode database, which a \
         compiled kernel does not support yet (see the coverage policy in docs/known-limitations.md); the function stays on the CPython/JS path"
    )
}

fn shape(method: &str, what: impl std::fmt::Display) -> String {
    format!(
        "[A.4 str-form-not-admitted] `.{method}()`: {what} (a call shape CPython's signature for the method \
         does not accept; CPython raises its own TypeError on the fallback path); the function stays on the CPython/JS path"
    )
}

/// `is None` / the `None` literal, as a slot value.
pub fn is_none_literal(e: &Expr) -> bool {
    matches!(&e.kind, ExprKind::NoneLiteral) || matches!(&e.kind, ExprKind::Name(n) if n == "None")
}

/// THE binder. `Ok` = the call's shape is CPython's for the method on every supported minor; the slots are in
/// parameter order. `Err` = a named refusal (an MU3 arm, a version-specific form, or a shape CPython rejects).
/// `faults` carries the V-A4-8 / V-A4-9 admission mutants (default everywhere a shipped binary runs).
pub fn bind<'a>(
    method: &str,
    args: &'a [Expr],
    kwargs: &'a [Keyword],
    faults: AdmissionFaults,
) -> Result<Bound<'a>, String> {
    let live = ucd_live(faults);
    if MU3_METHODS.contains(&method) && !live {
        return Err(mu3(method, ""));
    }
    let Some(sig) = signature(method) else {
        return Err(format!(
            "[A.4 str-form-not-admitted] the str method `.{method}()` is not supported in a compiled \
             kernel; the function stays on the CPython/JS path"
        ));
    };
    if args.iter().any(|a| matches!(a.kind, ExprKind::Starred(_))) {
        return Err(shape(method, "a starred argument"));
    }
    if args.len() > sig.len() {
        return Err(shape(
            method,
            format!(
                "{} positional arguments for at most {}",
                args.len(),
                sig.len()
            ),
        ));
    }
    let mut slots: Vec<Option<&'a Expr>> = vec![None; sig.len()];
    for (i, a) in args.iter().enumerate() {
        slots[i] = Some(a);
    }
    for kw in kwargs {
        let Some(name) = kw.name.as_deref() else {
            return Err(shape(method, "a `**` argument"));
        };
        // R-A4-60: `replace(..., count=...)` is a keyword only on 3.13+ (`str-form-version-specific`)
        if method == "replace" && name == "count" && !faults.binder_version_specific {
            return Err("[A.4 str-form-version-specific] `.replace(..., count=...)`: `count` is a keyword only on CPython \
                 3.13+ (TypeError on 3.10-3.12); the form is refused on every Python version; the function \
                 stays on the CPython/JS path"
                .to_string());
        }
        let Some(i) = sig.iter().position(|q| q.name == name) else {
            return Err(shape(method, format!("an unknown keyword `{name}=`")));
        };
        let posonly_ok = faults.binder_posonly_kw || (method == "replace" && name == "count");
        if !sig[i].keyword && !posonly_ok {
            return Err(shape(
                method,
                format!("`{name}` is positional-only (CPython takes no keyword arguments here)"),
            ));
        }
        if slots[i].is_some() {
            return Err(shape(
                method,
                format!("the argument `{name}` is given twice (positionally and as a keyword)"),
            ));
        }
        slots[i] = Some(&kw.value);
    }
    for (q, s) in sig.iter().zip(slots.iter()) {
        if q.required && s.is_none() {
            return Err(shape(
                method,
                format!("the required argument `{}` is missing", q.name),
            ));
        }
    }
    // the UCD whitespace arms (no argument / `None`): MU3's
    match method {
        "strip" | "lstrip" | "rstrip" if !live && is_ws_slot(slots[0]) => {
            return Err(mu3(method, " with no argument / `None` (whitespace)"))
        }
        "split" | "rsplit" if !live && is_ws_slot(slots[0]) => {
            return Err(mu3(method, " with no `sep` / `sep=None` (whitespace)"))
        }
        _ => {}
    }
    Ok(Bound {
        method: method.to_string(),
        slots,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn call(src: &str) -> (Vec<Expr>, Vec<Keyword>, String) {
        let m = pyths_parser::parse(&format!("x = {src}\n")).expect("parse");
        let pyths_syntax::ast::StmtKind::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        let ExprKind::Call {
            func, args, kwargs, ..
        } = &value.kind
        else {
            panic!()
        };
        let ExprKind::Attribute { attr, .. } = &func.kind else {
            panic!()
        };
        (args.clone(), kwargs.clone(), attr.clone())
    }

    fn b(src: &str, f: AdmissionFaults) -> Result<Vec<bool>, String> {
        let (a, k, m) = call(src);
        bind(&m, &a, &k, f).map(|x| x.slots.iter().map(|s| s.is_some()).collect())
    }

    /// V-A4-8's admitted shapes and the binding of each keyword to its CPython slot.
    #[test]
    fn v_a4_8_admitted_shapes_bind_by_cpython_signature() {
        let d = AdmissionFaults::default();
        assert_eq!(b("s.split(',', maxsplit=1)", d), Ok(vec![true, true]));
        assert_eq!(b("s.split(sep=',')", d), Ok(vec![true, false]));
        assert_eq!(
            b("s.startswith(('a', 'b'), 1)", d),
            Ok(vec![true, true, false])
        );
        assert_eq!(b("s.find('a', -3)", d), Ok(vec![true, true, false]));
        assert_eq!(b("s.replace('a', 'b', 1)", d), Ok(vec![true, true, true]));
        let (a, k, m) = call("s.split(maxsplit=2, sep=',')");
        let bd = bind(&m, &a, &k, d).unwrap();
        assert!(matches!(
            bd.get("sep").unwrap().kind,
            ExprKind::StringLiteral(_)
        ));
        assert!(matches!(
            bd.get("maxsplit").unwrap().kind,
            ExprKind::IntLiteral(2)
        ));
    }

    /// V-A4-8's refusals (CPython raises TypeError on the fallback), each named.
    #[test]
    fn v_a4_8_shapes_cpython_rejects_are_refused() {
        let d = AdmissionFaults::default();
        for (src, needle) in [
            ("s.find()", "missing"),
            ("s.split(',', maxsplit=1, sep=',')", "given twice"),
            ("s.split(',', 1, 2)", "positional arguments"),
            ("s.startswith(prefix='a')", "positional-only"),
            ("s.find('a', start=1)", "positional-only"),
            ("s.find('a', begin=1)", "unknown keyword"),
            ("s.split(sepp=',')", "unknown keyword"),
            ("s.rsplit(None, 1)", "reads the Unicode database"),
            ("s.strip()", "reads the Unicode database"),
            ("s.split()", "reads the Unicode database"),
            ("s.title()", "reads the Unicode database"),
            ("s.encode()", "is not supported in a compiled kernel"),
        ] {
            let e = b(src, d).expect_err(src);
            assert!(e.contains(needle), "{src}: {e}");
            assert!(e.starts_with("[A.4 str-form-not-admitted]"), "{src}: {e}");
        }
        let e = b("s.replace('a', 'b', count=1)", d).unwrap_err();
        assert!(e.starts_with("[A.4 str-form-version-specific]"), "{e}");
    }

    fn live() -> AdmissionFaults {
        AdmissionFaults {
            ucd_arms_live: true,
            ..Default::default()
        }
    }

    /// V-U11 (admission, MU3 3.1): with the switch on every U-4 arm binds; the other methods keep their named refusal
    /// and every shape CPython rejects stays refused. PAIRED CONTROL: the default faults refuse each arm (the test
    /// above, `s.title()` / `s.strip()` / `s.split()` / `s.rsplit(None, 1)`).
    #[test]
    fn v_u11_the_u4_arms_bind_only_with_the_switch() {
        for m in MU3_METHODS {
            if *m == "translate" {
                continue;
            }
            let src = format!("s.{m}()");
            assert!(b(&src, live()).is_ok(), "{src}");
            assert!(b(&src, AdmissionFaults::default()).is_err(), "{src}");
        }
        assert_eq!(b("s.strip(None)", live()), Ok(vec![true]));
        assert_eq!(b("s.split(None, 1)", live()), Ok(vec![true, true]));
        assert_eq!(b("s.rsplit(maxsplit=1)", live()), Ok(vec![false, true]));
        assert_eq!(b("s.splitlines(keepends=True)", live()), Ok(vec![true]));
        for (src, needle) in [
            ("s.encode()", "is not supported in a compiled kernel"),
            ("s.expandtabs()", "is not supported in a compiled kernel"),
            ("s.format_map(x)", "is not supported in a compiled kernel"),
            ("s.lower(1)", "positional arguments"),
            ("s.splitlines(1, 2)", "positional arguments"),
            ("s.splitlines(ends=1)", "unknown keyword"),
            ("s.translate()", "missing"),
        ] {
            let e = b(src, live()).expect_err(src);
            assert!(e.contains(needle), "{src}: {e}");
        }
    }

    fn table(src: &str) -> Result<Vec<TableEntry>, String> {
        let m = pyths_parser::parse(&format!("x = {src}\n")).expect("parse");
        let pyths_syntax::ast::StmtKind::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        trans_table(value)
    }

    /// U-4's `translate` limit: only a constant `str.maketrans` over literals; later keys override, as CPython's dict.
    #[test]
    fn v_u11_the_translate_table_is_a_constant_or_refused() {
        assert_eq!(
            table("str.maketrans({'é': 'xyz', 'a': None, 98: 'B'})").unwrap(),
            vec![
                ('é', Some("xyz".to_string())),
                ('a', None),
                ('b', Some("B".to_string()))
            ]
        );
        assert_eq!(
            table("str.maketrans('ab', 'cd', 'a')").unwrap(),
            vec![('a', None), ('b', Some("d".to_string()))]
        );
        assert_eq!(table("str.maketrans({})").unwrap(), vec![]);
        for src in [
            "str.maketrans(d)",
            "str.maketrans('ab', 'c')",
            "str.maketrans({'ab': 'c'})",
            "str.maketrans({'': 'c'})",
            "str.maketrans({'a': x})",
            "str.maketrans({'a': 55296})",
            "str.maketrans({55296: 'a'})",
            "str.maketrans({**d})",
            // the escape SPELLING kept as text (a genuine lone-surrogate escape is a lexer refusal)
            "str.maketrans({'a': '\\\\ud800'})",
            "other.maketrans({'a': 'b'})",
            "bytes.maketrans(b'a', b'b')",
            "tbl",
        ] {
            assert!(table(src).is_err(), "{src}");
        }
        let e = format!(
            "{:?}",
            pyths_parser::parse("x = str.maketrans({'a': '\\ud800'})\n")
        );
        assert!(e.contains("refusal:lone-surrogate-literal"), "{e}");
        let long = vec![('a', Some("x".repeat(TABLE_VALUE_MAX + 1)))];
        assert!(encode_table(&long).is_err());
    }

    /// PAIRED CONTROLS (V-A4-8 / V-A4-9): each binder mutant admits exactly the shape it plants.
    #[test]
    fn v_a4_8_v_a4_9_binder_mutants_admit_their_shape() {
        let kw = AdmissionFaults {
            binder_posonly_kw: true,
            ..Default::default()
        };
        assert!(b("s.startswith(prefix='a')", AdmissionFaults::default()).is_err());
        assert_eq!(
            b("s.startswith(prefix='a')", kw),
            Ok(vec![true, false, false])
        );
        let vs = AdmissionFaults {
            binder_version_specific: true,
            ..Default::default()
        };
        assert_eq!(
            b("s.replace('a', 'b', count=1)", vs),
            Ok(vec![true, true, true])
        );
    }
}
