//! The committed table of the forms WASM admission accepts, checked where admission is decided.
//!
//! A candidate that passed the fragment walk (`check_body`) is admitted only when every form it
//! uses is a row of [`WASM_ADMITTED_FORMS`]. A form is one key per construct: a parameter or return
//! type (`param:int`), a statement kind and its clauses (`stmt:If:else`), an assignment target, a
//! `for` iterable, an expression kind, an operator (`op:Add`, `cmp:Lt`, `unary:Neg`), a builtin,
//! `math` function or method call (`call:abs`, `call:math.sqrt`, `call:method.find`), a `math`
//! constant, and the exception forms (`exc:...`). [`function_forms`] derives the keys of one
//! function syntactically; a key that is not a row refuses the function with [`FORM_KEY`] naming it,
//! so it takes the same path as any function the backend does not take (JavaScript under automatic
//! routing, a loud refusal under `@wasm`). A form the walk admits and lowers correctly is a row:
//! an array kernel has no JavaScript body and an explicit `@wasm` function is refused, so a missing
//! row is a failure there, not a slower path. A form leaves the table only with evidence that its
//! lowering is wrong.

use std::collections::BTreeSet;

use pyths_syntax::ast::{ExceptHandler, Expr, ExprKind, FStringPart, Stmt, StmtKind};
use pyths_types::types::Type;

/// The refusal key of a function that uses a form outside [`WASM_ADMITTED_FORMS`].
pub const FORM_KEY: &str = "wasm-form-not-admitted";

/// Every form WASM admission accepts (see the module comment for the key spelling).
pub const WASM_ADMITTED_FORMS: &[&str] = &[
    // FORMS-TABLE-BEGIN
    "attr:math.e",
    "attr:math.inf",
    "attr:math.pi",
    "attr:math.tau",
    "attr:shape",
    "call:abs",
    "call:acos",
    "call:asin",
    "call:atan",
    "call:atan2",
    "call:bool",
    "call:ceil",
    "call:cos",
    "call:exp",
    "call:fabs",
    "call:float",
    "call:floor",
    "call:format",
    "call:int",
    "call:int/2",
    "call:isinstance",
    "call:kwargs",
    "call:len",
    "call:log",
    "call:log10",
    "call:log2",
    "call:math.acos",
    "call:math.asin",
    "call:math.atan",
    "call:math.atan2",
    "call:math.ceil",
    "call:math.copysign",
    "call:math.cos",
    "call:math.exp",
    "call:math.fabs",
    "call:math.floor",
    "call:math.fmod",
    "call:math.hypot",
    "call:math.isfinite",
    "call:math.isinf",
    "call:math.log",
    "call:math.log10",
    "call:math.log2",
    "call:math.pow",
    "call:math.sin",
    "call:math.sqrt",
    "call:math.tan",
    "call:math.trunc",
    "call:max",
    "call:method.append",
    "call:method.capitalize",
    "call:method.casefold",
    "call:method.center",
    "call:method.count",
    "call:method.endswith",
    "call:method.expandtabs",
    "call:method.find",
    "call:method.index",
    "call:method.isalnum",
    "call:method.isalpha",
    "call:method.isascii",
    "call:method.isdecimal",
    "call:method.isdigit",
    "call:method.isidentifier",
    "call:method.islower",
    "call:method.isnumeric",
    "call:method.isprintable",
    "call:method.isspace",
    "call:method.istitle",
    "call:method.isupper",
    "call:method.join",
    "call:method.ljust",
    "call:method.lower",
    "call:method.lstrip",
    "call:method.partition",
    "call:method.removeprefix",
    "call:method.removesuffix",
    "call:method.replace",
    "call:method.rfind",
    "call:method.rindex",
    "call:method.rjust",
    "call:method.rpartition",
    "call:method.rsplit",
    "call:method.rstrip",
    "call:method.split",
    "call:method.splitlines",
    "call:method.startswith",
    "call:method.strip",
    "call:method.swapcase",
    "call:method.title",
    "call:method.translate",
    "call:method.upper",
    "call:method.zfill",
    "call:min",
    "call:ord",
    "call:pow",
    "call:repr",
    "call:round",
    "call:sin",
    "call:sqrt",
    "call:str",
    "call:str.format",
    "call:tan",
    "call:type",
    "call:user",
    "cmp:Eq",
    "cmp:Gt",
    "cmp:GtEq",
    "cmp:In",
    "cmp:Is",
    "cmp:IsNot",
    "cmp:Lt",
    "cmp:LtEq",
    "cmp:NotEq",
    "cmp:NotIn",
    "cmp:chained",
    "exc:except:AssertionError",
    "exc:except:AttributeError",
    "exc:except:Exception",
    "exc:except:IndexError",
    "exc:except:KeyError",
    "exc:except:OverflowError",
    "exc:except:RuntimeError",
    "exc:except:TypeError",
    "exc:except:ValueError",
    "exc:except:ZeroDivisionError",
    "exc:except:bare",
    "exc:except:tuple",
    "exc:except:user-class",
    "exc:raise",
    "exc:raise:AssertionError",
    "exc:raise:AttributeError",
    "exc:raise:Exception",
    "exc:raise:IndexError",
    "exc:raise:KeyError",
    "exc:raise:OverflowError",
    "exc:raise:RuntimeError",
    "exc:raise:TypeError",
    "exc:raise:ValueError",
    "exc:raise:ZeroDivisionError",
    "exc:raise:args",
    "exc:raise:user-class",
    "exc:try",
    "expr:Bool",
    "expr:FString",
    "expr:Float",
    "expr:GeneratorExp",
    "expr:IfExpr",
    "expr:Int",
    "expr:List",
    "expr:ListComp",
    "expr:Name",
    "expr:None",
    "expr:Slice",
    "expr:Str",
    "expr:Subscript",
    "expr:Subscript2D",
    "expr:Tuple",
    "for:iter",
    "for:range/1",
    "for:range/2",
    "for:range/3",
    "op:Add",
    "op:And",
    "op:BitAnd",
    "op:BitOr",
    "op:BitXor",
    "op:Div",
    "op:FloorDiv",
    "op:MatMul",
    "op:Mod",
    "op:Mul",
    "op:Or",
    "op:Pow",
    "op:ShiftLeft",
    "op:ShiftRight",
    "op:Sub",
    "param:Array/1d",
    "param:Array/2d",
    "param:bool",
    "param:float",
    "param:int",
    "param:List[bool]",
    "param:List[float]",
    "param:List[int]",
    "param:str",
    "ret:None",
    "ret:Optional[str]",
    "ret:bool",
    "ret:float",
    "ret:int",
    "ret:str",
    "stmt:AnnAssign",
    "stmt:AnnAssign:bare",
    "stmt:Assert",
    "stmt:Assert:msg",
    "stmt:Assign",
    "stmt:Assign:chained",
    "stmt:AugAssign:Add",
    "stmt:AugAssign:BitAnd",
    "stmt:AugAssign:BitOr",
    "stmt:AugAssign:BitXor",
    "stmt:AugAssign:Div",
    "stmt:AugAssign:FloorDiv",
    "stmt:AugAssign:MatMul",
    "stmt:AugAssign:Mod",
    "stmt:AugAssign:Mul",
    "stmt:AugAssign:Pow",
    "stmt:AugAssign:ShiftLeft",
    "stmt:AugAssign:ShiftRight",
    "stmt:AugAssign:Sub",
    "stmt:Break",
    "stmt:Continue",
    "stmt:Expr",
    "stmt:For",
    "stmt:For:else",
    "stmt:If",
    "stmt:If:elif",
    "stmt:If:else",
    "stmt:Pass",
    "stmt:Return",
    "stmt:Return:bare",
    "stmt:While",
    "stmt:While:else",
    "target:Name",
    "target:Subscript",
    "target:Subscript2D",
    "target:Tuple",
    "unary:BitNot",
    "unary:Neg",
    "unary:Not",
    "unary:Pos",
    // FORMS-TABLE-END
];

#[cfg(test)]
thread_local! {
    /// The paired control's mutant: one row removed from the table (test builds only).
    pub(crate) static REMOVED_FORM: std::cell::Cell<Option<&'static str>> =
        const { std::cell::Cell::new(None) };
}

fn is_admitted(key: &str) -> bool {
    #[cfg(test)]
    if REMOVED_FORM.with(|c| c.get()) == Some(key) {
        return false;
    }
    WASM_ADMITTED_FORMS.contains(&key)
}

/// The admission check: every form of the function is a row of the table, or the function is
/// refused naming the first form that is not.
pub fn check_admitted_forms(
    name: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    user_fns: &[String],
) -> Result<(), String> {
    let forms = function_forms(params, ret, body, user_fns);
    #[cfg(feature = "form-census")]
    census::note(name, &forms);
    let _ = name;
    match forms.iter().find(|k| !is_admitted(k)) {
        None => Ok(()),
        Some(k) => Err({
            #[cfg(feature = "form-census")]
            census::refused(name, k);
            format!(
                "{FORM_KEY}: `{k}` is not a WASM-admitted form (no kernel or test exercises it); \
             the function stays on the JS path"
            )
        }),
    }
}

fn type_key(ty: &Type) -> String {
    match ty {
        Type::Array(_, ndim) => format!("Array/{ndim}d"),
        Type::Void | Type::NoneType => "None".into(),
        t => t.to_string(),
    }
}

/// The form keys of one function: its signature, then a walk of its body.
pub fn function_forms(
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    user_fns: &[String],
) -> BTreeSet<String> {
    // a parameter, or a name any target in the body binds, is local and shadows a module of the
    // same spelling (CPython's symtable): collected first, so a use before the binding is keyed alike
    let mut pre = Walk {
        out: BTreeSet::new(),
        user_fns,
        locals: params.iter().map(|(n, _)| n.clone()).collect(),
    };
    pre.body(body);
    let mut w = Walk {
        out: BTreeSet::new(),
        user_fns,
        locals: pre.locals,
    };
    for (_, t) in params {
        w.out.insert(format!("param:{}", type_key(t)));
    }
    w.out.insert(format!("ret:{}", type_key(ret)));
    w.body(body);
    w.out
}

struct Walk<'a> {
    out: BTreeSet<String>,
    user_fns: &'a [String],
    locals: BTreeSet<String>,
}

impl Walk<'_> {
    fn k(&mut self, key: impl Into<String>) {
        self.out.insert(key.into());
    }

    /// `m` names the `math` module here: spelled `math` and not a local of the function.
    fn is_math_module(&self, m: &str) -> bool {
        m == "math" && !self.locals.contains(m)
    }

    fn bind(&mut self, t: &Expr) {
        match &t.kind {
            ExprKind::Name(n) => {
                self.locals.insert(n.clone());
            }
            ExprKind::Tuple(xs) | ExprKind::List(xs) => xs.iter().for_each(|x| self.bind(x)),
            ExprKind::Starred(x) => self.bind(x),
            _ => {}
        }
    }

    fn body(&mut self, body: &[Stmt]) {
        for s in body {
            self.stmt(s);
        }
    }

    fn stmt(&mut self, s: &Stmt) {
        match &s.kind {
            StmtKind::Assign { targets, value } => {
                self.k("stmt:Assign");
                if targets.len() > 1 {
                    self.k("stmt:Assign:chained");
                }
                for t in targets {
                    self.target(t);
                }
                self.expr(value);
            }
            StmtKind::AugAssign { target, op, value } => {
                self.k(format!("stmt:AugAssign:{op:?}"));
                self.target(target);
                self.expr(value);
            }
            StmtKind::AnnAssign { target, value, .. } => {
                self.k("stmt:AnnAssign");
                self.target(target);
                match value {
                    Some(v) => self.expr(v),
                    None => self.k("stmt:AnnAssign:bare"),
                }
            }
            StmtKind::Return(v) => match v {
                Some(v) => {
                    self.k("stmt:Return");
                    self.expr(v);
                }
                None => self.k("stmt:Return:bare"),
            },
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.k("stmt:If");
                self.expr(test);
                self.body(body);
                for (t, b) in elif_clauses {
                    self.k("stmt:If:elif");
                    self.expr(t);
                    self.body(b);
                }
                if let Some(b) = else_body {
                    self.k("stmt:If:else");
                    self.body(b);
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.k("stmt:While");
                self.expr(test);
                self.body(body);
                if let Some(b) = else_body {
                    self.k("stmt:While:else");
                    self.body(b);
                }
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                self.k("stmt:For");
                self.target(target);
                match &iter.kind {
                    ExprKind::Call { func, args, .. }
                        if matches!(&func.kind, ExprKind::Name(n) if n == "range")
                            && !self.user_fns.iter().any(|u| u == "range") =>
                    {
                        self.k(format!("for:range/{}", args.len()));
                        for a in args {
                            self.expr(a);
                        }
                    }
                    _ => {
                        self.k("for:iter");
                        self.expr(iter);
                    }
                }
                self.body(body);
                if let Some(b) = else_body {
                    self.k("stmt:For:else");
                    self.body(b);
                }
            }
            StmtKind::Break => self.k("stmt:Break"),
            StmtKind::Continue => self.k("stmt:Continue"),
            StmtKind::Pass => self.k("stmt:Pass"),
            StmtKind::Expr(e) => {
                self.k("stmt:Expr");
                self.expr(e);
            }
            StmtKind::Assert { test, msg } => {
                self.k("stmt:Assert");
                if msg.is_some() {
                    self.k("stmt:Assert:msg");
                }
                self.expr(test);
            }
            // the exception forms: census rows (the raise / handler admission rules own them)
            StmtKind::Raise(exc, _) => {
                self.k("exc:raise");
                if let Some(e) = exc {
                    if let ExprKind::Call { args, .. } = &e.kind {
                        if !args.is_empty() {
                            self.k("exc:raise:args");
                        }
                    }
                    if let Some(n) = super::exception_name_from_expr(e) {
                        self.k(format!("exc:raise:{}", exc_class(&n)));
                    }
                }
            }
            StmtKind::Try { body, handlers, .. } => {
                self.k("exc:try");
                self.body(body);
                for h in handlers {
                    self.handler(h);
                }
            }
            k => self.k(format!("stmt:{k:?}")
                .split([' ', '{', '('])
                .next()
                .unwrap_or("stmt:?")),
        }
    }

    fn handler(&mut self, h: &ExceptHandler) {
        match &h.exc_type {
            None => self.k("exc:except:bare"),
            Some(e) => match &e.kind {
                ExprKind::Tuple(elts) => {
                    self.k("exc:except:tuple");
                    for x in elts {
                        if let Some(n) = super::exception_name_from_expr(x) {
                            self.k(format!("exc:except:{}", exc_class(&n)));
                        }
                    }
                }
                _ => {
                    if let Some(n) = super::exception_name_from_expr(e) {
                        self.k(format!("exc:except:{}", exc_class(&n)));
                    }
                }
            },
        }
        if let Some(n) = &h.name {
            self.locals.insert(n.clone());
        }
        self.body(&h.body);
    }

    fn target(&mut self, t: &Expr) {
        self.bind(t);
        match &t.kind {
            ExprKind::Name(_) => self.k("target:Name"),
            ExprKind::Tuple(_) => self.k("target:Tuple"),
            ExprKind::Subscript { value, index, .. } => match &index.kind {
                ExprKind::Tuple(elts) if elts.len() == 2 => {
                    self.k("target:Subscript2D");
                    self.expr(value);
                    for e in elts {
                        self.expr(e);
                    }
                }
                _ => {
                    self.k("target:Subscript");
                    self.expr(value);
                    self.expr(index);
                }
            },
            _ => self.k("target:other"),
        }
    }

    fn expr(&mut self, e: &Expr) {
        match &e.kind {
            ExprKind::IntLiteral(_) | ExprKind::BigIntLiteral(_) => self.k("expr:Int"),
            ExprKind::FloatLiteral(_) => self.k("expr:Float"),
            ExprKind::BoolLiteral(_) => self.k("expr:Bool"),
            ExprKind::Name(_) => self.k("expr:Name"),
            ExprKind::StringLiteral(_) => self.k("expr:Str"),
            ExprKind::NoneLiteral => self.k("expr:None"),
            ExprKind::FString { parts } => {
                self.k("expr:FString");
                for p in parts {
                    if let FStringPart::Expr(x) = p {
                        self.expr(super::str_subset::fmt_admit::peel(x).value);
                    }
                }
            }
            ExprKind::BinOp { left, op, right } => {
                self.k(format!("op:{op:?}"));
                self.expr(left);
                self.expr(right);
            }
            ExprKind::UnaryOp { op, operand } => {
                self.k(format!("unary:{op:?}"));
                self.expr(operand);
            }
            ExprKind::Compare { left, comparisons } => {
                if comparisons.len() > 1 {
                    self.k("cmp:chained");
                }
                self.expr(left);
                for (op, x) in comparisons {
                    self.k(format!("cmp:{op:?}"));
                    self.expr(x);
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                if !kwargs.is_empty() {
                    self.k("call:kwargs");
                }
                match &func.kind {
                    ExprKind::Name(n) if self.user_fns.iter().any(|u| u == n) => {
                        self.k("call:user")
                    }
                    ExprKind::Name(n) if n == "int" && args.len() == 2 => self.k("call:int/2"),
                    ExprKind::Name(n) => self.k(format!("call:{n}")),
                    ExprKind::Attribute { value, attr, .. } => match &value.kind {
                        ExprKind::Name(m) if self.is_math_module(m) => {
                            self.k(format!("call:math.{attr}"))
                        }
                        ExprKind::StringLiteral(_) if attr == "format" => self.k("call:str.format"),
                        _ => {
                            self.k(format!("call:method.{attr}"));
                            self.expr(value);
                            if attr == "translate" {
                                return; // its argument is a constant table, never evaluated
                            }
                        }
                    },
                    _ => self.k("call:other"),
                }
                for a in args {
                    self.expr(a);
                }
                for kw in kwargs {
                    self.expr(&kw.value);
                }
            }
            ExprKind::Subscript { value, index, .. } => {
                match &index.kind {
                    ExprKind::Tuple(elts) if elts.len() == 2 => {
                        self.k("expr:Subscript2D");
                        for x in elts {
                            self.expr(x);
                        }
                    }
                    _ => {
                        self.k("expr:Subscript");
                        self.expr(index);
                    }
                }
                self.expr(value);
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.k("expr:IfExpr");
                self.expr(test);
                self.expr(body);
                self.expr(else_body);
            }
            ExprKind::Slice { lower, upper, step } => {
                self.k("expr:Slice");
                for b in [lower, upper, step].into_iter().flatten() {
                    self.expr(b);
                }
            }
            ExprKind::Attribute { value, attr, .. } => match &value.kind {
                ExprKind::Name(m) if self.is_math_module(m) => self.k(format!("attr:math.{attr}")),
                _ => {
                    self.k(format!("attr:{attr}"));
                    self.expr(value);
                }
            },
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                self.k(if matches!(e.kind, ExprKind::List(_)) {
                    "expr:List"
                } else {
                    "expr:Tuple"
                });
                for x in elts {
                    self.expr(x);
                }
            }
            ExprKind::ListComp { elt, generators } | ExprKind::GeneratorExp { elt, generators } => {
                self.k(if matches!(e.kind, ExprKind::ListComp { .. }) {
                    "expr:ListComp"
                } else {
                    "expr:GeneratorExp"
                });
                self.expr(elt);
                for g in generators {
                    self.expr(&g.iter);
                    for c in &g.ifs {
                        self.expr(c);
                    }
                }
            }
            k => self.k(format!("expr:{k:?}")
                .split([' ', '{', '('])
                .next()
                .unwrap_or("expr:?")),
        }
    }
}

/// An exception class in a form key: a built-in by name, any user class as `user-class`.
fn exc_class(n: &str) -> &str {
    if super::WASM_BUILTIN_EXCEPTIONS.contains(&n) || super::STR_KERNEL_EXCEPTIONS.contains(&n) {
        n
    } else {
        "user-class"
    }
}

/// Test-only census (`--features form-census`, never in a shipped build): the forms of every
/// candidate that reaches the table check, read back for the functions codegen compiled.
#[cfg(feature = "form-census")]
pub mod census {
    use std::cell::RefCell;
    use std::collections::{BTreeMap, BTreeSet};

    thread_local! {
        static FORMS: RefCell<BTreeMap<String, BTreeSet<String>>> = const { RefCell::new(BTreeMap::new()) };
    }

    pub(super) fn note(name: &str, forms: &BTreeSet<String>) {
        FORMS.with(|m| {
            m.borrow_mut().insert(name.to_string(), forms.clone());
        });
    }

    /// A refusal by the table, appended to `$WASM_FORM_CENSUS` (the census' check that the
    /// full-universe table refuses nothing).
    pub(super) fn refused(name: &str, key: &str) {
        use std::io::Write;
        let Ok(path) = std::env::var("WASM_FORM_CENSUS") else {
            return;
        };
        let tag = std::env::var("WASM_FORM_CENSUS_TAG").unwrap_or_default();
        let line = format!(
            "{{\"tag\": {tag:?}, \"pid\": {}, \"refused\": {name:?}, \"form\": {key:?}}}\n",
            std::process::id()
        );
        if let Ok(mut fh) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
        {
            let _ = fh.write_all(line.as_bytes());
        }
    }

    /// Clear the record (the start of an admission).
    pub fn reset() {
        FORMS.with(|m| m.borrow_mut().clear());
    }

    /// The recorded forms of `name`, if it reached the table check.
    pub fn forms_of(name: &str) -> Option<BTreeSet<String>> {
        FORMS.with(|m| m.borrow().get(name).cloned())
    }
}

/// Every key the admission walk accepted before the table existed: the census universe. Derived
/// from the analysis' own lists (builtins, `math`, the str binder's methods, the exception
/// classes) and the operator enums; the census reports each with its users.
#[cfg(test)]
pub(crate) fn form_universe() -> BTreeSet<String> {
    use pyths_syntax::operators::{AugAssignOp as A, BinOp as B, UnaryOp as U};
    let mut u: BTreeSet<String> = BTreeSet::new();
    let mut add = |k: String| {
        u.insert(k);
    };
    for t in [
        "int",
        "float",
        "bool",
        "List[int]",
        "List[float]",
        "List[bool]",
        "Array/1d",
        "Array/2d",
        "str",
    ] {
        add(format!("param:{t}"));
    }
    for t in ["int", "float", "bool", "str", "None", "Optional[str]"] {
        add(format!("ret:{t}"));
    }
    for s in [
        "Assign",
        "Assign:chained",
        "AnnAssign",
        "AnnAssign:bare",
        "Return",
        "Return:bare",
        "If",
        "If:elif",
        "If:else",
        "While",
        "While:else",
        "For",
        "For:else",
        "Break",
        "Continue",
        "Pass",
        "Expr",
        "Assert",
        "Assert:msg",
    ] {
        add(format!("stmt:{s}"));
    }
    for op in [
        A::Add,
        A::Sub,
        A::Mul,
        A::Div,
        A::FloorDiv,
        A::Mod,
        A::Pow,
        A::MatMul,
        A::BitAnd,
        A::BitOr,
        A::BitXor,
        A::ShiftLeft,
        A::ShiftRight,
    ] {
        add(format!("stmt:AugAssign:{op:?}"));
    }
    for t in ["Name", "Tuple", "Subscript", "Subscript2D"] {
        add(format!("target:{t}"));
    }
    for f in ["range/1", "range/2", "range/3", "iter"] {
        add(format!("for:{f}"));
    }
    for e in [
        "Int",
        "Float",
        "Bool",
        "Name",
        "Str",
        "FString",
        "None",
        "Subscript",
        "Subscript2D",
        "IfExpr",
        "Slice",
        "List",
        "Tuple",
        "ListComp",
        "GeneratorExp",
    ] {
        add(format!("expr:{e}"));
    }
    for op in [
        B::Add,
        B::Sub,
        B::Mul,
        B::Div,
        B::FloorDiv,
        B::Mod,
        B::Pow,
        B::MatMul,
        B::Eq,
        B::NotEq,
        B::Lt,
        B::LtEq,
        B::Gt,
        B::GtEq,
        B::And,
        B::Or,
        B::In,
        B::NotIn,
        B::Is,
        B::IsNot,
        B::BitAnd,
        B::BitOr,
        B::BitXor,
        B::ShiftLeft,
        B::ShiftRight,
    ] {
        add(format!("op:{op:?}"));
    }
    for op in [
        B::Eq,
        B::NotEq,
        B::Lt,
        B::LtEq,
        B::Gt,
        B::GtEq,
        B::In,
        B::NotIn,
        B::Is,
        B::IsNot,
    ] {
        add(format!("cmp:{op:?}"));
    }
    add("cmp:chained".into());
    for op in [U::Neg, U::Pos, U::Not, U::BitNot] {
        add(format!("unary:{op:?}"));
    }
    for c in ["user", "kwargs", "int/2", "str.format"] {
        add(format!("call:{c}"));
    }
    let names = super::WASM_CALL_BUILTINS
        .iter()
        .chain(super::WASM_MATH_FUNCTIONS)
        .chain(super::ENGINE_CALL_BUILTINS)
        .chain(super::str_subset::A4O_BUILTINS)
        .chain(super::str_subset::fmt_admit::FORMAT_BUILTINS);
    for n in names.filter(|n| **n != "range") {
        add(format!("call:{n}"));
    }
    for f in super::WASM_MATH_FUNCTIONS
        .iter()
        .chain(super::ENGINE_MATH_FUNCTIONS.iter().map(|(f, _)| f))
    {
        add(format!("call:math.{f}"));
    }
    // the str binder's methods (`str_binder::signature`'s arms; each checked there below), a list[str] local's
    // `append`, and V-A4-17's planted `expandtabs` (a test fault)
    const STR_METHODS: &[&str] = &[
        "find",
        "rfind",
        "index",
        "rindex",
        "count",
        "startswith",
        "endswith",
        "replace",
        "split",
        "rsplit",
        "partition",
        "rpartition",
        "strip",
        "lstrip",
        "rstrip",
        "removeprefix",
        "removesuffix",
        "zfill",
        "ljust",
        "rjust",
        "center",
        "join",
        "isascii",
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
    for m in STR_METHODS {
        assert!(
            super::str_binder::signature(m).is_some(),
            "{m} is not a binder method"
        );
    }
    for m in STR_METHODS.iter().chain(&["append", "expandtabs"]) {
        add(format!("call:method.{m}"));
    }
    for c in super::WASM_MATH_CONSTANTS {
        add(format!("attr:math.{c}"));
    }
    add("attr:shape".into());
    for x in [
        "try",
        "raise",
        "raise:args",
        "raise:user-class",
        "except:bare",
        "except:tuple",
    ] {
        add(format!("exc:{x}"));
    }
    add("exc:except:user-class".into());
    for n in super::WASM_BUILTIN_EXCEPTIONS
        .iter()
        .chain(super::STR_KERNEL_EXCEPTIONS)
    {
        add(format!("exc:raise:{n}"));
        add(format!("exc:except:{n}"));
    }
    u
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The table and the universe: every row is a form the walk can admit (no stale row).
    #[test]
    fn every_table_row_is_an_admissible_form() {
        let u = form_universe();
        let stale: Vec<&&str> = WASM_ADMITTED_FORMS
            .iter()
            .filter(|k| !u.contains(**k))
            .collect();
        assert!(
            stale.is_empty(),
            "rows outside the admitted universe: {stale:?}"
        );
    }

    fn analyze(src: &str) -> crate::wasm_analysis::WasmAnalysis {
        crate::wasm_analysis::analyze_module(&pyths_parser::parse(src).expect("parse"))
    }

    const SOBEL: &str =
        include_str!("../../../../examples/wasm-use-cases/__pythscribe__/sobel/sobel.ps");

    /// The demo kernel `sobel` is admitted under the committed table (the kernel test).
    #[test]
    fn the_sobel_kernel_is_admitted() {
        let a = analyze(SOBEL);
        assert!(
            a.eligible.contains_key("sobel"),
            "sobel refused: {:?}",
            a.rejected
        );
    }

    /// Paired control: one row a kernel uses removed from the table (`for:range/2`, sobel's
    /// two-argument `range`) refuses the kernel, naming the form under the key.
    #[test]
    fn removing_a_form_a_kernel_uses_refuses_the_kernel() {
        REMOVED_FORM.with(|c| c.set(Some("for:range/2")));
        let a = analyze(SOBEL);
        REMOVED_FORM.with(|c| c.set(None));
        assert!(!a.eligible.contains_key("sobel"));
        let reason = &a
            .rejected
            .iter()
            .find(|(n, _)| n == "sobel")
            .expect("rejected")
            .1;
        assert!(
            reason.starts_with(FORM_KEY) && reason.contains("`for:range/2`"),
            "{reason}"
        );
    }

    /// A bare annotation (`x: int`, no code in CPython's function body) is admitted; the paired
    /// control: with its row removed the function is not eligible, with the reason.
    #[test]
    fn an_unlisted_form_is_not_eligible_with_its_reason() {
        let src = "def f(n: int) -> int:\n    x: int\n    x = n\n    return x\n";
        assert!(analyze(src).eligible.contains_key("f"));
        REMOVED_FORM.with(|c| c.set(Some("stmt:AnnAssign:bare")));
        let a = analyze(src);
        REMOVED_FORM.with(|c| c.set(None));
        assert!(!a.eligible.contains_key("f"));
        let reason = &a
            .rejected
            .iter()
            .find(|(n, _)| n == "f")
            .expect("rejected")
            .1;
        assert!(
            reason.starts_with(FORM_KEY) && reason.contains("`stmt:AnnAssign:bare`"),
            "{reason}"
        );
    }

    /// Prints the universe (`--nocapture`): the census' row set.
    #[test]
    fn print_the_form_universe() {
        for k in form_universe() {
            println!("[form-universe] {k}");
        }
    }
}
