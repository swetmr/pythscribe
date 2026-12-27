//! A.4 A4-F (spec `specs/22-10-26-lib-a4-string-subset`, plan F.2; requirements R-A4-40 / R-A4-41 / R-A4-60 /
//! R-A4-75): the admission of the FORMATTING forms -- `str(x)`, `repr(x)`, f-strings (`{x}`, `{x!s}`, `{x!r}`,
//! literal format specs), `format(x[, 'spec'])` and `'template'.format(args)` -- and the ONE syntactic reading of
//! them, shared by the typer (this file), the syntactic `check_expr` and the codegen (`str_format.rs`).
//!
//! A form is admitted only if every formatted operand has a STATIC kind (`int`, `float`, `bool`, `None`, `str`) and
//! its spec is a compile-time literal of the 3.10-3.14 common grammar valid for that kind
//! (`pyths_numtext::spec`, THE grammar the run-time codec reads too). Everything else is refused
//! `str-form-not-admitted`, naming the form, and runs on CPython / JS. The kinds come from literals, parameter
//! annotations, a local's single assigned kind (flow-insensitive: a local assigned two kinds has none), user-call
//! returns, and a closed arithmetic table; an undecidable kind is never guessed.

use std::collections::HashMap;

use pyths_numtext::spec::{Kind, Refusal, Spec};
use pyths_syntax::ast::{
    runtime_ref_helper, DictItem, Expr, ExprKind, FStringPart, Stmt, StmtKind,
};
use pyths_syntax::operators::{AugAssignOp, BinOp, UnaryOp};
use pyths_types::types::{resolve_type, Type};

use super::{refuse, Sig, Typer, K};

/// The spec of a replacement field, as written.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SpecSrc {
    /// no `:spec`
    None,
    /// a literal spec text
    Text(String),
    /// a literal CPython cannot parse (it raises at run time)
    Unparseable(String),
    /// a nested `{...}` (dynamic) spec
    Dynamic,
}

/// One replacement field `{value[!conv][:spec]}`.
#[derive(Debug, Clone)]
pub struct Field<'e> {
    pub value: &'e Expr,
    pub conv: Option<char>,
    pub spec: SpecSrc,
}

/// A piece of a formatting form.
#[derive(Debug, Clone)]
pub enum Part<'e> {
    Lit(String),
    Field(Field<'e>),
}

/// The builtin formatting names a lowering resolves statically (R-A4-75: also in G-A1's `_LOWERED_NAMES`).
pub const FORMAT_BUILTINS: &[&str] = &["str", "repr", "format"];

/// The parser's lowering of a field, undone (the printer's `peel_format_spec` / `peel_conversion`, the same
/// shapes): `$rt:pyFixed(e, N[, 1])` = `.Nf` / `.NF`; `$rt:pyFormatSpec(e, {"raw": spec, ..})`;
/// `$rt:pyFormatDynamic(e, "spec" | f"...")`; then `$rt:pyRepr` / `$rt:pyStr` / `$rt:pyAscii`.
pub fn peel(x: &Expr) -> Field<'_> {
    let (inner, spec) = peel_spec(x);
    let (value, conv) = peel_conv(inner);
    Field { value, conv, spec }
}

fn helper_call(e: &Expr) -> Option<(&str, &[Expr])> {
    match &e.kind {
        ExprKind::Call {
            func,
            args,
            kwargs,
            optional: false,
        } if kwargs.is_empty() => match &func.kind {
            ExprKind::Name(n) => runtime_ref_helper(n).map(|h| (h, args.as_slice())),
            _ => None,
        },
        _ => None,
    }
}

fn peel_spec(e: &Expr) -> (&Expr, SpecSrc) {
    match helper_call(e) {
        Some((
            "pyFixed",
            [inner, Expr {
                kind: ExprKind::IntLiteral(n),
                ..
            }, rest @ ..],
        )) if rest.len() <= 1 => {
            let upper = matches!(
                rest,
                [Expr {
                    kind: ExprKind::IntLiteral(1),
                    ..
                }]
            );
            (
                inner,
                SpecSrc::Text(format!(".{n}{}", if upper { 'F' } else { 'f' })),
            )
        }
        Some((
            "pyFormatSpec",
            [inner, Expr {
                kind: ExprKind::Dict { items },
                ..
            }],
        )) => {
            let raw = items.iter().find_map(|it| match it {
                DictItem::KeyValue { key, value } => match (&key.kind, &value.kind) {
                    (ExprKind::StringLiteral(k), ExprKind::StringLiteral(v)) if k == "raw" => {
                        Some(v.clone())
                    }
                    _ => None,
                },
                DictItem::Spread(_) => None,
            });
            match raw {
                Some(r) => (inner, SpecSrc::Text(r)),
                None => (inner, SpecSrc::Dynamic),
            }
        }
        Some(("pyFormatDynamic", [inner, spec])) => match &spec.kind {
            // a LITERAL the `.ps` parser's spec reader declined (e.g. a non-ASCII fill): still a compile-time text,
            // judged by THE grammar (`pyths_numtext::spec`, which refuses whatever CPython would reject)
            ExprKind::StringLiteral(s) => (inner, SpecSrc::Text(s.clone())),
            _ => (inner, SpecSrc::Dynamic),
        },
        _ => (e, SpecSrc::None),
    }
}

fn peel_conv(e: &Expr) -> (&Expr, Option<char>) {
    match helper_call(e) {
        Some(("pyRepr", [inner])) => (inner, Some('r')),
        Some(("pyStr", [inner])) => (inner, Some('s')),
        Some(("pyAscii", [inner])) => (inner, Some('a')),
        _ => (e, None),
    }
}

/// A formatting form, read syntactically (`None`: not one). A `str` / `repr` / `format` CALLEE is only a
/// candidate: the caller decides whether the name is the builtin (not shadowed).
#[derive(Debug, Clone)]
pub enum Form<'e> {
    /// an f-string
    FString(Vec<Part<'e>>),
    /// `str(x)` / `repr(x)` / `format(x)` / `format(x, 'spec')`: `(builtin, value, spec)`; a non-literal spec
    /// argument is `SpecSrc::Dynamic`
    Builtin(&'e str, &'e Expr, SpecSrc),
    /// `'template'.format(args)`: the template parsed, or `Err(why)`
    Template(Result<Vec<TPart>, String>, &'e [Expr]),
}

/// A piece of a parsed `str.format` template.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TPart {
    Lit(String),
    /// `{index[!conv][:spec]}` (auto-numbered fields are numbered here)
    Field {
        index: usize,
        conv: Option<char>,
        spec: String,
    },
}

pub fn form_of(e: &Expr) -> Option<Form<'_>> {
    match &e.kind {
        ExprKind::FString { parts } => Some(Form::FString(
            parts
                .iter()
                .map(|p| match p {
                    FStringPart::Literal(s) => Part::Lit(s.clone()),
                    FStringPart::Expr(x) => Part::Field(peel(x)),
                })
                .collect(),
        )),
        ExprKind::Call {
            func,
            args,
            kwargs,
            optional: false,
        } if kwargs.is_empty() => match &func.kind {
            ExprKind::Name(n) if FORMAT_BUILTINS.contains(&n.as_str()) => {
                match (n.as_str(), args.as_slice()) {
                    ("str" | "repr", [x]) | ("format", [x]) => {
                        Some(Form::Builtin(n.as_str(), x, SpecSrc::None))
                    }
                    ("format", [x, s]) => Some(Form::Builtin(
                        "format",
                        x,
                        match &s.kind {
                            ExprKind::StringLiteral(t) => SpecSrc::Text(t.clone()),
                            _ => SpecSrc::Dynamic,
                        },
                    )),
                    _ => None,
                }
            }
            ExprKind::Attribute {
                value,
                attr,
                optional: false,
            } if attr == "format" => match &value.kind {
                ExprKind::StringLiteral(t) => {
                    Some(Form::Template(parse_template(t), args.as_slice()))
                }
                _ => None,
            },
            _ => None,
        },
        _ => None,
    }
}

/// CPython's `str.format` template grammar (`MarkupIterator`), restricted to POSITIONAL fields `{}` / `{N}` with
/// an optional `!r` / `!s` / `!a` and a literal spec. A keyword / attribute / index field, a nested `{}` spec,
/// mixing auto and manual numbering, or a stray brace is `Err` (CPython raises, or the form is not admitted).
pub fn parse_template(t: &str) -> Result<Vec<TPart>, String> {
    let cs: Vec<char> = t.chars().collect();
    let mut out = vec![];
    let mut lit = String::new();
    let mut i = 0;
    let (mut auto, mut manual) = (0usize, false);
    while i < cs.len() {
        let c = cs[i];
        if c == '{' && cs.get(i + 1) == Some(&'{') {
            lit.push('{');
            i += 2;
            continue;
        }
        if c == '}' {
            if cs.get(i + 1) == Some(&'}') {
                lit.push('}');
                i += 2;
                continue;
            }
            return Err("a single '}' in a format template".into());
        }
        if c != '{' {
            lit.push(c);
            i += 1;
            continue;
        }
        // a field: up to the matching '}' (a nested '{' is a dynamic spec: refused)
        let mut j = i + 1;
        let mut body = String::new();
        while j < cs.len() && cs[j] != '}' {
            if cs[j] == '{' {
                return Err("a nested replacement field in a format spec".into());
            }
            body.push(cs[j]);
            j += 1;
        }
        if j >= cs.len() {
            return Err("an unterminated replacement field".into());
        }
        let (head, spec) = match body.find(':') {
            Some(k) => (body[..k].to_string(), body[k + 1..].to_string()),
            None => (body.clone(), String::new()),
        };
        let (name, conv) = match head.find('!') {
            Some(k) => {
                let cv: Vec<char> = head[k + 1..].chars().collect();
                match cv.as_slice() {
                    [c @ ('r' | 's' | 'a')] => (head[..k].to_string(), Some(*c)),
                    _ => return Err("a conversion other than !r / !s / !a".into()),
                }
            }
            None => (head, None),
        };
        let index = if name.is_empty() {
            if manual {
                return Err("mixing automatic and manual field numbering".into());
            }
            auto += 1;
            auto - 1
        } else if name.bytes().all(|b| b.is_ascii_digit()) {
            if auto > 0 {
                return Err("mixing automatic and manual field numbering".into());
            }
            manual = true;
            name.parse::<usize>()
                .map_err(|_| "a field index out of range".to_string())?
        } else {
            return Err(format!(
                "the field `{{{name}}}` (keyword / attribute / index fields)"
            ));
        };
        if !lit.is_empty() {
            out.push(TPart::Lit(std::mem::take(&mut lit)));
        }
        out.push(TPart::Field { index, conv, spec });
        i = j + 1;
    }
    if !lit.is_empty() {
        out.push(TPart::Lit(lit));
    }
    Ok(out)
}

/// The template's fields in source order must use every argument exactly once, in order (so evaluating the
/// arguments left to right IS formatting them left to right): `Err(why)` otherwise.
pub fn template_in_order(parts: &[TPart], nargs: usize) -> Result<(), String> {
    let idx: Vec<usize> = parts
        .iter()
        .filter_map(|p| match p {
            TPart::Field { index, .. } => Some(*index),
            TPart::Lit(_) => None,
        })
        .collect();
    if idx != (0..nargs).collect::<Vec<_>>() {
        return Err(format!(
            "a format template whose fields {idx:?} do not use its {nargs} argument(s) once each, in order"
        ));
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ static kinds

/// The static numeric / None kinds of a function's names (flow-insensitive; `None` in the map = poisoned).
#[derive(Debug, Default, Clone)]
pub struct FmtEnv {
    kinds: HashMap<String, Option<Kind>>,
}

fn kind_of_type(t: &Type) -> Option<Kind> {
    match t {
        Type::Int => Some(Kind::Int),
        Type::Float => Some(Kind::Float),
        Type::Bool => Some(Kind::Bool),
        Type::Str => Some(Kind::Str),
        _ => None,
    }
}

impl FmtEnv {
    /// The kinds of `params`, then of every local the body assigns (one kind for the whole function, or none).
    pub fn build(params: &[(String, Type)], body: &[Stmt], sigs: &HashMap<String, Sig>) -> FmtEnv {
        let mut env = FmtEnv::default();
        for (n, t) in params {
            env.kinds.insert(n.clone(), kind_of_type(t));
        }
        // a fixpoint over the assignments (a local's kind may depend on another local's)
        for _ in 0..6 {
            let before = env.kinds.clone();
            let mut seen: HashMap<String, Option<Kind>> = HashMap::new();
            pyths_syntax::walk::walk_stmts(body, &mut |s| {
                let mut put = |n: &str, k: Option<Kind>| {
                    let e = seen.entry(n.to_string()).or_insert(k);
                    if *e != k {
                        *e = None;
                    }
                };
                match &s.kind {
                    StmtKind::Assign { targets, value } => {
                        for t in targets {
                            if let ExprKind::Name(n) = &t.kind {
                                put(n, env.kind(value, sigs));
                            }
                        }
                    }
                    StmtKind::AnnAssign {
                        target,
                        annotation,
                        value,
                    } => {
                        if let ExprKind::Name(n) = &target.kind {
                            let ak = kind_of_type(&resolve_type(annotation));
                            let vk = value.as_ref().map_or(ak, |v| env.kind(v, sigs));
                            put(n, if ak == vk { ak } else { None });
                        }
                    }
                    StmtKind::AugAssign { target, op, value } => {
                        if let ExprKind::Name(n) = &target.kind {
                            let cur = env.kinds.get(n.as_str()).copied().flatten();
                            put(n, aug(cur, *op, env.kind(value, sigs)));
                        }
                    }
                    StmtKind::For { target, iter, .. } => {
                        if let ExprKind::Name(n) = &target.kind {
                            let is_range = matches!(&iter.kind, ExprKind::Call { func, .. }
                                if matches!(&func.kind, ExprKind::Name(r) if r == "range"));
                            put(n, if is_range { Some(Kind::Int) } else { None });
                        }
                    }
                    _ => {}
                }
            });
            for (n, k) in seen {
                let merged = match (env.kinds.get(&n), params.iter().any(|(p, _)| *p == n)) {
                    // a parameter keeps its annotation's kind only if every assignment agrees
                    (Some(prev), true) if *prev != k => None,
                    _ => k,
                };
                env.kinds.insert(n, merged);
            }
            if env.kinds == before {
                break;
            }
        }
        env
    }

    /// The static kind of a numeric / None / str expression, or `None` (undecidable: never guessed).
    pub fn kind(&self, e: &Expr, sigs: &HashMap<String, Sig>) -> Option<Kind> {
        match &e.kind {
            ExprKind::IntLiteral(_) => Some(Kind::Int),
            ExprKind::FloatLiteral(_) => Some(Kind::Float),
            ExprKind::BoolLiteral(_) => Some(Kind::Bool),
            ExprKind::NoneLiteral => Some(Kind::NoneK),
            ExprKind::StringLiteral(_) | ExprKind::FString { .. } => Some(Kind::Str),
            ExprKind::Name(n) => self.kinds.get(n.as_str()).copied().flatten(),
            ExprKind::UnaryOp { op, operand } => match (op, self.kind(operand, sigs)?) {
                (UnaryOp::Not, _) => Some(Kind::Bool),
                (UnaryOp::Neg | UnaryOp::Pos, k @ (Kind::Int | Kind::Float)) => Some(k),
                (UnaryOp::BitNot, Kind::Int) => Some(Kind::Int),
                _ => None,
            },
            ExprKind::BinOp { left, op, right } => {
                let (l, r) = (self.kind(left, sigs)?, self.kind(right, sigs)?);
                binop(l, *op, r, Some(right))
            }
            ExprKind::Compare { .. } => Some(Kind::Bool),
            ExprKind::IfExpr {
                body, else_body, ..
            } => {
                let (a, b) = (self.kind(body, sigs)?, self.kind(else_body, sigs)?);
                (a == b).then_some(a)
            }
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional: false,
            } if kwargs.is_empty() => match &func.kind {
                ExprKind::Name(n) if self.kinds.contains_key(n.as_str()) => None, // a local / param callee
                ExprKind::Name(n) if sigs.contains_key(n.as_str()) => {
                    kind_of_type(&sigs[n.as_str()].ret)
                }
                ExprKind::Name(n) => match (n.as_str(), args.as_slice()) {
                    ("len", [_]) | ("int", [_]) => Some(Kind::Int),
                    ("float", [_]) => Some(Kind::Float),
                    ("abs", [x]) => match self.kind(x, sigs)? {
                        k @ (Kind::Int | Kind::Float) => Some(k),
                        _ => None,
                    },
                    ("str" | "repr" | "format", _) => Some(Kind::Str),
                    _ => None,
                },
                _ => None,
            },
            ExprKind::Attribute { value, attr, .. } => match &value.kind {
                ExprKind::Name(m)
                    if m == "math" && matches!(attr.as_str(), "pi" | "e" | "tau" | "inf") =>
                {
                    Some(Kind::Float)
                }
                _ => None,
            },
            _ => None,
        }
    }
}

/// The arithmetic table on STATIC kinds (CPython's numeric tower restricted to what the WASM lowering types the
/// same way): bool operands and `**` with a non-literal exponent are undecided (refused), never guessed.
fn binop(l: Kind, op: BinOp, r: Kind, right: Option<&Expr>) -> Option<Kind> {
    use Kind::{Float, Int};
    match (l, op, r) {
        (Int | Float, BinOp::Div, Int | Float) => Some(Float),
        (Int, BinOp::Add | BinOp::Sub | BinOp::Mul | BinOp::FloorDiv | BinOp::Mod, Int) => {
            Some(Int)
        }
        (Int, BinOp::Pow, Int) => {
            // int ** a NON-NEGATIVE int literal is an int (a negative exponent is a float)
            matches!(right.map(|e| &e.kind), Some(ExprKind::IntLiteral(n)) if *n >= 0)
                .then_some(Int)
        }
        (
            Int | Float,
            BinOp::Add | BinOp::Sub | BinOp::Mul | BinOp::FloorDiv | BinOp::Mod | BinOp::Pow,
            Int | Float,
        ) => Some(Float),
        (
            Int,
            BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor | BinOp::ShiftLeft | BinOp::ShiftRight,
            Int,
        ) => Some(Int),
        (Kind::Str, BinOp::Add, Kind::Str) => Some(Kind::Str),
        _ => None,
    }
}

fn aug(cur: Option<Kind>, op: AugAssignOp, v: Option<Kind>) -> Option<Kind> {
    let b = match op {
        AugAssignOp::Add => BinOp::Add,
        AugAssignOp::Sub => BinOp::Sub,
        AugAssignOp::Mul => BinOp::Mul,
        AugAssignOp::Div => BinOp::Div,
        AugAssignOp::FloorDiv => BinOp::FloorDiv,
        AugAssignOp::Mod => BinOp::Mod,
        _ => return None,
    };
    let k = binop(cur?, b, v?, None)?;
    (Some(k) == cur).then_some(k)
}

// ------------------------------------------------------------------------------------------------ the typer hook

fn why(r: Refusal) -> &'static str {
    match r {
        Refusal::Grammar => {
            "a format spec outside the 3.10-3.14 common grammar (or one CPython rejects)"
        }
        Refusal::Type => "a format spec CPython rejects for the operand's type",
        Refusal::Presentation => "the `n` / `c` presentation",
        Refusal::TooLarge => "a width or precision above the codec's limit",
    }
}

impl Typer<'_> {
    /// The typer's arm for a formatting form (`None`: `e` is not one). Strict mode validates every field; the
    /// automatic-routing / detection scans only report that a str value is produced.
    pub(super) fn ty_format(&mut self, e: &Expr) -> Option<Result<K, String>> {
        let form = form_of(e)?;
        if let Form::Builtin(n, ..) = &form {
            // R-A4-75 (the compile-side arm): a user def of that name is the user call; a local / module binding
            // that re-means it is refused by name (never the lowering)
            if self.sigs.contains_key(*n) {
                return None;
            }
            // the ONE shadow authority of the str typer (`is_builtin`: no user def, no module binding, no
            // local / param of the name), shared with `len` / `ord` / `bool` / `isinstance` / `type`
            if !self.is_builtin(n) {
                return Some(refuse(
                    self.fname,
                    format!("a call of the shadowed builtin `{n}`"),
                ));
            }
        }
        if !self.strict {
            return Some(Ok(K::Str));
        }
        Some(self.check_form(&form).map(|_| K::Str))
    }

    fn check_form(&mut self, form: &Form<'_>) -> Result<(), String> {
        let f = self.fname;
        match form {
            Form::FString(parts) => {
                for p in parts {
                    if let Part::Field(fd) = p {
                        self.check_field(fd.value, fd.conv, &fd.spec)?;
                    }
                }
                Ok(())
            }
            Form::Builtin(n, x, spec) => match *n {
                "repr" => self.check_field(x, Some('r'), &SpecSrc::None),
                "str" => self.check_field(x, Some('s'), &SpecSrc::None),
                _ => self.check_field(x, None, spec),
            },
            Form::Template(parts, args) => {
                let parts = match parts {
                    Ok(p) => p,
                    Err(w) => return refuse(f, format!("`str.format` with {w}")),
                };
                template_in_order(parts, args.len()).or_else(|w| refuse(f, w))?;
                for p in parts {
                    if let TPart::Field { index, conv, spec } = p {
                        let s = if spec.is_empty() {
                            SpecSrc::None
                        } else {
                            SpecSrc::Text(spec.clone())
                        };
                        self.check_field(&args[*index], *conv, &s)?;
                    }
                }
                Ok(())
            }
        }
    }

    /// One formatted operand: typed (its str forms validated by the typer), its static kind decided, its
    /// conversion and spec checked by THE grammar.
    fn check_field(
        &mut self,
        value: &Expr,
        conv: Option<char>,
        spec: &SpecSrc,
    ) -> Result<(), String> {
        let f = self.fname;
        let k = self.ty(value)?;
        let kind = match k {
            K::Str => Kind::Str,
            K::NoneLit => Kind::NoneK,
            K::OptStr => return refuse(f, "a formatted `str | None` value"),
            K::List | K::Tuple(_) => {
                return refuse(f, "a formatted in-kernel list / tuple value (a compiled kernel has no repr of one)")
            }
            // the numeric kinds (A4-O's `Int` / `Bool` / `Float` pre-declaration kinds included): the A4-F
            // static-kind authority (`FmtEnv`) decides the formatted kind, as on main
            K::Int | K::Bool | K::Float | K::Other => match self.fmt.kind(value, self.sigs) {
                Some(k @ (Kind::Int | Kind::Float | Kind::Bool)) => k,
                Some(Kind::NoneK) => Kind::NoneK,
                _ => {
                    return refuse(
                        f,
                        "a formatted value whose static type (int / float / bool / None / str) cannot be decided at compile time",
                    )
                }
            },
        };
        // E2.2: the typed twin of `body_needs_codec`'s plain-field rule (a str value formats as itself, or through
        // `__s_repr`, without the codec)
        if !(kind == Kind::Str
            && matches!(conv, None | Some('s') | Some('r'))
            && matches!(spec, SpecSrc::None))
        {
            self.needs_codec = true;
        }
        let after = match (conv, kind) {
            (None, k) => k,
            (Some('s'), _) => Kind::Str,
            (Some('r'), Kind::Str) => {
                if !super::super::str_binder::ucd_live(self.faults) {
                    return refuse(
                        f,
                        "`repr()` / `!r` of a str (it reads the Unicode database)",
                    );
                }
                if !matches!(spec, SpecSrc::None) {
                    return refuse(f, "a format spec on `!r` of a str");
                }
                self.ucd.insert("isprintable");
                return Ok(());
            }
            (Some('r'), _) => Kind::Str,
            _ => return refuse(f, "the `!a` conversion / `ascii()`"),
        };
        match spec {
            SpecSrc::None => Ok(()),
            SpecSrc::Dynamic => refuse(f, "a computed (non-literal / nested) format spec"),
            SpecSrc::Unparseable(s) => refuse(
                f,
                format!("the format spec {s:?} (CPython rejects it at run time)"),
            ),
            SpecSrc::Text(s) => {
                let numeric = matches!(after, Kind::Int | Kind::Float | Kind::Bool);
                match Spec::parse(s, numeric).and_then(|sp| sp.check(after)) {
                    Ok(()) => Ok(()),
                    Err(r) => refuse(f, format!("the format spec {s:?}: {}", why(r))),
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn template_grammar() {
        assert_eq!(
            parse_template("{}-{}").unwrap(),
            vec![
                TPart::Field {
                    index: 0,
                    conv: None,
                    spec: String::new()
                },
                TPart::Lit("-".into()),
                TPart::Field {
                    index: 1,
                    conv: None,
                    spec: String::new()
                }
            ]
        );
        assert_eq!(
            parse_template("a{{b}}{0!r:>5}").unwrap(),
            vec![
                TPart::Lit("a{b}".into()),
                TPart::Field {
                    index: 0,
                    conv: Some('r'),
                    spec: ">5".into()
                }
            ]
        );
        for bad in [
            "{x}", "{0.real}", "{0[1]}", "{}{0}", "}", "{", "{:{}}", "{!q}",
        ] {
            assert!(parse_template(bad).is_err(), "{bad}");
        }
        assert!(template_in_order(&parse_template("{1}{0}").unwrap(), 2).is_err());
        assert!(template_in_order(&parse_template("{}").unwrap(), 2).is_err());
        assert!(template_in_order(&parse_template("{0}{1}").unwrap(), 2).is_ok());
    }
}
