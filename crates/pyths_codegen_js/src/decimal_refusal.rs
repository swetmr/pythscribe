//! #637: THE compile-time refusal authority for the `decimal` operations the runtime does not port.
//!
//! The runtime (`runtime/src/stdlib/decimal.js`) refuses every unported `decimal.Decimal` operation LOUDLY with a keyed
//! `PythscribeRefused` (`decimal-unported: <operation>`) where CPython first touches it: an unported attribute at its
//! LOOKUP (`runtime.js:__pyRefusedAttr`), `**` at its type-slot dispatch. This pass refuses the same operations at
//! COMPILE time wherever the receiver is STATICALLY a `decimal.Decimal`, so no statement of such a program runs before
//! the refusal. It is part of the one read-only boundary pre-pass (`boundary::boundary_report`), so `pyths compile` /
//! `check` / `run` / `test` / `bundle` all fail the same way.
//!
//! ONE operation table (`operations()`): every refused operation is a row (its key, the runtime's key text) with its
//! spellings: the attribute names that reach it on a `Decimal` or its class (the runtime's `_UNPORTED` and
//! `_UNPORTED_SLOTS` lists, read from the shipped file), the power operation (`**`, `**=`, `pow()`, `operator.pow` /
//! `__pow__` / `ipow` / `__ipow__`, `builtins.pow`, plain or reflected), the 'N' format type (`format()`, an f-string
//! spec, `__format__` bound or unbound, a `str.format` template). Every construct is first NORMALIZED to (operation,
//! operand kinds) and then looked up in the table; no other place names an operation.
//!
//! The static facts come from ONE binding pre-pass, ported from CPython's symbol table and name lookup
//! (`Python/symtable.c:analyze_name` / `analyze_block`, `Python/codegen.c:codegen_nameop`, `Python/bytecodes.c:LOAD_NAME`
//! / `LOAD_GLOBAL`): scopes (module, function, lambda, class, comprehension), `global` / `nonlocal`, class scopes
//! skipped by nested function scopes, a walrus binding in the enclosing function.
//!   * A FUNCTION scope's names are fast locals: a read sees one of the name's bindings in the scope (or raises), so its
//!     kind is the join of all of them (order-independent, a fixed point; REVIEW B2).
//!   * A MODULE or CLASS body is executed top to bottom with name lookups (`LOAD_NAME`: the namespace, then the
//!     globals, then the builtins): each READ there has its own kind, the join of the bindings of the name in that
//!     namespace that may have executed before it (textually earlier, or anywhere in a loop containing the read), plus
//!     the fallback (a class body: the module global, then the builtin; a module body: the builtin) unless a binding
//!     that must have executed precedes it. A function's read of a module global joins the builtin of that name too
//!     (the function may run before the module statement that binds it).
//!
//! Statically a `Decimal`: `Decimal(...)` / `Decimal.from_float(...)` / `Decimal.from_number(...)` through any alias of
//! the class; a name annotated `Decimal`; the call of an undecorated plain `def ... -> Decimal`; `+ - * / // %` of a
//! `Decimal` with a `Decimal` or an int, unary `-` / `+`, `abs()`, `.real` / `.imag`, the ported methods that return a
//! `Decimal`. Its class: the `Decimal` class through any alias, `type(x)` and `x.__class__` of a static `Decimal`.
//! A user subclass of `Decimal` is never static (it may define the method): its receivers, and every receiver known
//! only at run time, get the runtime's lookup-time refusal.
//!
//! Controls: the unit tests below, the shipped-binary rows in `tests/differential/generators/decimal_refusal.py` and
//! `decimal_order.py`, and the test faults `js_decimal_refusal_off`, `js_decimal_no_alias`,
//! `js_decimal_no_getattr_path`, `js_decimal_flow_insensitive`, `js_decimal_spelling_only`,
//! `js_decimal_namespace_fast_locals`.

use pyths_syntax::ast::*;
use pyths_syntax::operators::{AugAssignOp, BinOp, UnaryOp};
use pyths_syntax::walk::{for_each_child_body, for_each_child_expr, for_each_stmt_expr};
use std::collections::{HashMap, HashSet};

/// The boundary class every decimal refusal names (`boundary:decimal-unported`).
pub const CLASS_DECIMAL_UNPORTED: &str = "decimal-unported";
/// The shipped runtime module the refused set is read from (one list: the runtime's).
const DECIMAL_JS: &str = include_str!("../../../runtime/src/stdlib/decimal.js");

/// The ported `Decimal` methods whose result is a `Decimal` (`decimal.js`; CPython's `_decimal.c` methods of the same
/// names return a `Decimal` or raise).
const DEC_RETURNING: &[&str] = &[
    "quantize",
    "compare",
    "copy_sign",
    "copy_abs",
    "copy_negate",
    "canonical",
    "conjugate",
    "radix",
];

/// CPython 3.14.7's `dir(builtins)` (the names a `LOAD_NAME` / `LOAD_GLOBAL` falls back to). The generator
/// `tests/differential/generators/decimal_refusal.py` checks this list against the pinned oracle.
pub const PY_BUILTINS: &[&str] = &[
    "ArithmeticError",
    "AssertionError",
    "AttributeError",
    "BaseException",
    "BaseExceptionGroup",
    "BlockingIOError",
    "BrokenPipeError",
    "BufferError",
    "BytesWarning",
    "ChildProcessError",
    "ConnectionAbortedError",
    "ConnectionError",
    "ConnectionRefusedError",
    "ConnectionResetError",
    "DeprecationWarning",
    "EOFError",
    "Ellipsis",
    "EncodingWarning",
    "EnvironmentError",
    "Exception",
    "ExceptionGroup",
    "False",
    "FileExistsError",
    "FileNotFoundError",
    "FloatingPointError",
    "FutureWarning",
    "GeneratorExit",
    "IOError",
    "ImportError",
    "ImportWarning",
    "IndentationError",
    "IndexError",
    "InterruptedError",
    "IsADirectoryError",
    "KeyError",
    "KeyboardInterrupt",
    "LookupError",
    "MemoryError",
    "ModuleNotFoundError",
    "NameError",
    "None",
    "NotADirectoryError",
    "NotImplemented",
    "NotImplementedError",
    "OSError",
    "OverflowError",
    "PendingDeprecationWarning",
    "PermissionError",
    "ProcessLookupError",
    "PythonFinalizationError",
    "RecursionError",
    "ReferenceError",
    "ResourceWarning",
    "RuntimeError",
    "RuntimeWarning",
    "StopAsyncIteration",
    "StopIteration",
    "SyntaxError",
    "SyntaxWarning",
    "SystemError",
    "SystemExit",
    "TabError",
    "TimeoutError",
    "True",
    "TypeError",
    "UnboundLocalError",
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "UnicodeError",
    "UnicodeTranslateError",
    "UnicodeWarning",
    "UserWarning",
    "ValueError",
    "Warning",
    "ZeroDivisionError",
    "_IncompleteInputError",
    "__build_class__",
    "__debug__",
    "__doc__",
    "__import__",
    "__loader__",
    "__name__",
    "__package__",
    "__spec__",
    "abs",
    "aiter",
    "all",
    "anext",
    "any",
    "ascii",
    "bin",
    "bool",
    "breakpoint",
    "bytearray",
    "bytes",
    "callable",
    "chr",
    "classmethod",
    "compile",
    "complex",
    "copyright",
    "credits",
    "delattr",
    "dict",
    "dir",
    "divmod",
    "enumerate",
    "eval",
    "exec",
    "exit",
    "filter",
    "float",
    "format",
    "frozenset",
    "getattr",
    "globals",
    "hasattr",
    "hash",
    "help",
    "hex",
    "id",
    "input",
    "int",
    "isinstance",
    "issubclass",
    "iter",
    "len",
    "license",
    "list",
    "locals",
    "map",
    "max",
    "memoryview",
    "min",
    "next",
    "object",
    "oct",
    "open",
    "ord",
    "pow",
    "print",
    "property",
    "quit",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "setattr",
    "slice",
    "sorted",
    "staticmethod",
    "str",
    "sum",
    "super",
    "tuple",
    "type",
    "vars",
    "zip",
];

/// The power operation's key (the runtime's `decimal.js:_POW_SLOT` text) and its reflected twin.
pub const KEY_POW: &str = "Decimal.__pow__ (**, pow())";
pub const KEY_RPOW: &str = "Decimal.__rpow__ (**, pow())";
pub const KEY_FORMAT_N: &str = "format type 'N'";

fn js_string_list(var: &str) -> Vec<String> {
    let start = DECIMAL_JS
        .find(&format!("const {var} = ["))
        .unwrap_or_else(|| panic!("decimal.js: the {var} list moved; re-bind decimal_refusal.rs"));
    let rest = &DECIMAL_JS[start..];
    let body = &rest[rest.find('[').unwrap() + 1..rest.find("];").unwrap()];
    body.split(',')
        .map(|s| s.trim().trim_matches('"').to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

/// The runtime's unported `Decimal` methods: the `_UNPORTED` array of the shipped `decimal.js`.
pub fn unported_methods() -> Vec<String> {
    js_string_list("_UNPORTED")
}

/// The runtime's refused special-method names (`_UNPORTED_SLOTS`: refused at lookup, dispatched through their slot).
pub fn unported_slots() -> Vec<String> {
    js_string_list("_UNPORTED_SLOTS")
}

/// The names the runtime's `decimal` module exports (`export class|const|function <name>` of the shipped file).
pub fn exported_names() -> HashSet<String> {
    let mut out = HashSet::new();
    for line in DECIMAL_JS.lines() {
        for kw in ["export class ", "export const ", "export function "] {
            if let Some(rest) = line.strip_prefix(kw) {
                let n: String = rest
                    .chars()
                    .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                    .collect();
                if !n.is_empty() {
                    out.insert(n);
                }
            }
        }
    }
    out
}

/// The refusal text: the runtime's key (`decimal-unported: <operation>`), the compile-time reason, the class.
pub fn refusal_message(operation: &str, construct: &str) -> String {
    format!(
        "{construct}: decimal-unported: {operation}: not supported by PythScribe's decimal module yet \
         (see the coverage policy in docs/known-limitations.md); the receiver is statically a `decimal.Decimal`, so the program is refused at compile \
         time rather than computed inexactly. Run this code under CPython (`@py`) (boundary:{CLASS_DECIMAL_UNPORTED})"
    )
}

// ------------------------------------------------------------------------------------------------ the table
/// One refused operation and its spellings.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Operation {
    /// the runtime's key text (`decimal-unported: <key>`)
    pub key: String,
    /// the attribute names that reach it on a `Decimal` instance or its class
    pub attrs: Vec<String>,
    /// `Some(false)`: the power operation with the `Decimal` as its base; `Some(true)`: as its exponent
    pub power: Option<bool>,
    /// the format type character it is reached by
    pub format_type: Option<char>,
}

/// THE operation table (rows: the unported methods, the two power slots, the 'N' format type). No row is about a
/// value's exponent: the runtime holds every exponent CPython's exact conversion admits (`decimal.js:_exactExp` signals
/// only CPython's own InvalidOperation), so no constructor literal is refused for it, here or at run time.
pub fn operations() -> Vec<Operation> {
    let mut ops: Vec<Operation> = unported_methods()
        .into_iter()
        .map(|m| Operation {
            key: format!("Decimal.{m}"),
            attrs: vec![m],
            power: None,
            format_type: None,
        })
        .collect();
    let slots = unported_slots();
    for (key, slot, reflected) in [(KEY_POW, "__pow__", false), (KEY_RPOW, "__rpow__", true)] {
        assert!(
            slots.iter().any(|s| s == slot),
            "decimal.js: _UNPORTED_SLOTS lost {slot}; re-bind decimal_refusal.rs"
        );
        ops.push(Operation {
            key: key.to_string(),
            attrs: vec![slot.to_string()],
            power: Some(reflected),
            format_type: None,
        });
    }
    ops.push(Operation {
        key: KEY_FORMAT_N.to_string(),
        attrs: vec![],
        power: None,
        format_type: Some('N'),
    });
    ops
}

struct Table {
    ops: Vec<Operation>,
    by_attr: HashMap<String, usize>,
}

impl Table {
    fn new(spelling_only: bool) -> Table {
        let ops = operations();
        let mut by_attr = HashMap::new();
        for (i, o) in ops.iter().enumerate() {
            for a in &o.attrs {
                // the planted fault: round 2's spellings (the method names only, no slot names)
                if spelling_only && a.starts_with("__") {
                    continue;
                }
                by_attr.insert(a.clone(), i);
            }
        }
        Table { ops, by_attr }
    }
    fn attr(&self, name: &str) -> Option<&Operation> {
        self.by_attr.get(name).map(|i| &self.ops[*i])
    }
    fn power(&self, reflected: bool) -> &Operation {
        self.ops
            .iter()
            .find(|o| o.power == Some(reflected))
            .expect("the power row")
    }
    fn format(&self, c: char) -> Option<&Operation> {
        self.ops.iter().find(|o| o.format_type == Some(c))
    }
}

// ------------------------------------------------------------------------------------------------ the kinds
/// A callable that carries a refused operation (a builtin, an `operator` function, a bound special method).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Callee {
    /// `pow`, `builtins.pow` (`builtin_pow_impl` -> `PyNumber_Power`)
    Pow,
    /// `operator.pow` / `__pow__` (`_operator_pow_impl` -> `PyNumber_Power`)
    OpPow,
    /// `operator.ipow` / `__ipow__` (`PyNumber_InPlacePower`: a Decimal has no `__ipow__`, so `__pow__`)
    IPow,
    /// `format`
    Format,
    /// `getattr` (an object, a name and a default)
    Getattr,
    /// `hasattr`
    Hasattr,
    /// `abs`
    Abs,
    /// `type`
    Type,
    /// `round`
    Round,
    /// `x.__format__` of a static `Decimal` (a spec)
    BoundFormat,
    /// `Decimal.__format__` (a `Decimal` and a spec)
    UnboundFormat,
    /// `x.__getattribute__` of a static `Decimal` (a name)
    BoundGetattribute,
    /// `Decimal.__getattribute__` (a `Decimal` and a name)
    UnboundGetattribute,
}

// ------------------------------------------------------------------------------------------------ argument binding
/// A tracked callable's parameters as its CPython argument parser binds them (`plans/RCA_decport4.md` section 5):
/// `names[..posonly]` cannot be given by keyword, `names[..required]` must be bound, none takes `*args` / `**kwargs`.
struct Sig {
    names: &'static [&'static str],
    posonly: usize,
    required: usize,
}

fn sig(c: Callee) -> Sig {
    let s = |names, posonly, required| Sig {
        names,
        posonly,
        required,
    };
    match c {
        // bltinmodule.c.h:builtin_pow (`_PyArg_UnpackKeywords`: base, exp, mod=None)
        Callee::Pow => s(&["base", "exp", "mod"], 0, 2),
        // _operator.c.h:_operator_pow / _operator_ipow (`_PyArg_CheckPositional(.., 2, 2)`)
        Callee::OpPow | Callee::IPow => s(&["a", "b"], 2, 2),
        // bltinmodule.c.h:builtin_format (`_PyArg_CheckPositional("format", nargs, 1, 2)`, no keywords)
        Callee::Format => s(&["value", "format_spec"], 2, 1),
        // bltinmodule.c:builtin_getattr (`_PyArg_CheckPositional("getattr", nargs, 2, 3)`, no keywords)
        Callee::Getattr => s(&["object", "name", "default"], 3, 2),
        // bltinmodule.c.h:builtin_hasattr (2, positional-only)
        Callee::Hasattr => s(&["obj", "name"], 2, 2),
        // bltinmodule.c:builtin_abs (METH_O)
        Callee::Abs => s(&["x"], 1, 1),
        // typeobject.c:type_vectorcall / type_new: the one-argument form (three arguments build a class: unbound)
        Callee::Type => s(&["object"], 1, 1),
        // bltinmodule.c.h:builtin_round (`_PyArg_UnpackKeywords`: number, ndigits=None)
        Callee::Round => s(&["number", "ndigits"], 0, 1),
        // _decimal.c:dec_format (METH_VARARGS, `PyArg_ParseTuple(args, "O|O")`)
        Callee::BoundFormat => s(&["format_spec", "override"], 2, 1),
        Callee::UnboundFormat => s(&["self", "format_spec", "override"], 3, 2),
        // typeobject.c:wrap_binaryfunc (`check_num_args(args, 1)`; the slot wrapper takes no keywords)
        Callee::BoundGetattribute => s(&["name"], 1, 1),
        Callee::UnboundGetattribute => s(&["self", "name"], 2, 2),
    }
}

/// `str.format_map(mapping, /)` (`unicode_format.h:do_string_format_map`, METH_O).
const SIG_FORMAT_MAP: Sig = Sig {
    names: &["mapping"],
    posonly: 1,
    required: 1,
};

/// One bound parameter.
#[derive(Clone, Copy, Debug)]
enum Arg<'a> {
    /// the argument expression bound to it
    Given(&'a Expr),
    /// not passed: its default
    Absent,
    /// possibly passed by a `*` / `**` whose contents are not static
    Unknown,
}

// ------------------------------------------------------------------------------------------------ argument materialisation
// THE authority on what a call passes and what a display holds: a port of CPython's ordered build of the argument
// tuple and the keyword dict (`codegen.c:codegen_call_helper_impl`, `starunpack_helper_impl`, `codegen_dict`;
// `bytecodes.c:LIST_EXTEND`, `DICT_UPDATE`, `DICT_MERGE`, `CALL_FUNCTION_EX`). Every reader of a call's arguments or
// of a display's elements in this pass goes through `Seq`, `Map` and `CallArgs`; nothing else matches on
// `ExprKind::Starred` values or `DictItem`s. Whatever is not static stays unknown: an unknown element or entry never
// supports a refusal and never clears one.

/// What `BUILD_LIST` + `LIST_APPEND` / `LIST_EXTEND` leaves: the element expressions in order.
struct Seq<'a> {
    items: Vec<&'a Expr>,
    /// an operand that is not static was reached: nothing is known from index `items.len()` on (not even the length)
    open: bool,
}

impl<'a> Seq<'a> {
    fn unknown() -> Seq<'a> {
        Seq {
            items: Vec::new(),
            open: true,
        }
    }

    /// The elements of a list / tuple / set display or of a call's positional arguments, in order
    /// (`starunpack_helper_impl`): a plain element is appended, a `*inner` extends with `inner`'s own elements.
    fn of(elements: &'a [Expr]) -> Seq<'a> {
        let mut s = Seq {
            items: Vec::new(),
            open: false,
        };
        for e in elements {
            match &e.kind {
                ExprKind::Starred(inner) => {
                    let sub = Seq::star(inner);
                    s.items.extend(sub.items);
                    s.open = sub.open;
                }
                _ => s.items.push(e),
            }
            if s.open {
                break; // every later index is unknown
            }
        }
        s
    }

    /// What iterating `inner` yields (`LIST_EXTEND`'s operand): a list / tuple display's elements, recursively; a set
    /// display's single hashable element (two or more have no static order or count); a dict display's keys when
    /// every key is a string literal (insertion order). Anything else is unknown.
    fn star(inner: &'a Expr) -> Seq<'a> {
        match &inner.kind {
            ExprKind::List(xs) | ExprKind::Tuple(xs) => {
                if fault("js_decimal_args_shallow")
                    && xs.iter().any(|x| matches!(x.kind, ExprKind::Starred(_)))
                {
                    return Seq::unknown(); // the planted fault: one level only
                }
                Seq::of(xs)
            }
            ExprKind::Set(xs) => {
                let s = Seq::of(xs);
                // (a display that is certainly unhashable makes the set itself raise: no claim through it)
                let unhashable = |e: &&Expr| {
                    matches!(
                        e.kind,
                        ExprKind::List(_) | ExprKind::Set(_) | ExprKind::Dict { .. }
                    )
                };
                if s.open || s.items.len() > 1 || s.items.iter().any(unhashable) {
                    Seq::unknown()
                } else {
                    s
                }
            }
            ExprKind::Dict { items } => {
                let m = Map::of(items);
                if m.open || m.nonstr {
                    Seq::unknown()
                } else {
                    Seq {
                        items: m.entries.iter().map(|e| e.key).collect(),
                        open: false,
                    }
                }
            }
            _ => Seq::unknown(),
        }
    }

    /// The elements when all of them are known.
    fn closed(&self) -> Option<&[&'a Expr]> {
        (!self.open).then_some(self.items.as_slice())
    }
}

/// One string-keyed entry of a `Map`.
struct Entry<'a> {
    name: &'a str,
    /// the key expression that first inserted it (a dict keeps the first key object and position)
    key: &'a Expr,
    /// its value expression; `None`: the key is present, its value is not static
    value: Option<&'a Expr>,
}

/// What `BUILD_MAP` + `DICT_UPDATE` (a display) or `DICT_MERGE` (a call's keywords) leaves.
struct Map<'a> {
    /// the entries with a string-literal key, in first-insertion order
    entries: Vec<Entry<'a>>,
    /// keys that are not static may be present
    open: bool,
    /// a constant key that is not a string is certainly present
    nonstr: bool,
}

impl<'a> Map<'a> {
    fn new() -> Map<'a> {
        Map {
            entries: Vec::new(),
            open: false,
            nonstr: false,
        }
    }

    fn get(&self, name: &str) -> Option<&Entry<'a>> {
        self.entries.iter().find(|e| e.name == name)
    }

    /// `d[name] = value` (`PyDict_SetItem`: an existing key keeps its position and takes the new value).
    fn set(&mut self, name: &'a str, key: &'a Expr, value: Option<&'a Expr>) {
        match self.entries.iter_mut().find(|e| e.name == name) {
            // the planted fault: the first write stands
            Some(_) if fault("js_decimal_args_no_overwrite") => {}
            Some(e) => e.value = value,
            None => self.entries.push(Entry { name, key, value }),
        }
    }

    /// A write whose key is not static: it may replace any entry, and may add any key.
    fn clobber(&mut self) {
        self.open = true;
        if fault("js_decimal_args_no_overwrite") {
            return; // the planted fault: the earlier facts stand
        }
        for e in &mut self.entries {
            e.value = None;
        }
    }

    /// `d.update(m)` (`DICT_UPDATE` -> `PyDict_Update`): `m`'s entries win; a key `m` may hold without our knowing
    /// may have replaced any entry `m` does not itself set.
    fn update(&mut self, m: Map<'a>) {
        if m.open {
            self.clobber();
        }
        self.nonstr |= m.nonstr;
        for e in m.entries {
            self.set(e.name, e.key, e.value);
        }
    }

    /// A dict display (`codegen_dict`): its items in order, a later one replacing an earlier one.
    fn of(items: &'a [DictItem]) -> Map<'a> {
        let mut m = Map::new();
        for it in items {
            match it {
                DictItem::KeyValue { key, value } => match &key.kind {
                    ExprKind::StringLiteral(s) => m.set(s.as_str(), key, Some(value)),
                    // a constant that is not a str never equals a str key
                    ExprKind::IntLiteral(_)
                    | ExprKind::BigIntLiteral(_)
                    | ExprKind::BoolLiteral(_)
                    | ExprKind::FloatLiteral(_)
                    | ExprKind::BytesLiteral(_)
                    | ExprKind::NoneLiteral => m.nonstr = true,
                    _ => m.clobber(),
                },
                DictItem::Spread(inner) => match Map::spread(inner) {
                    Some(sub) => m.update(sub),
                    None => m.clobber(),
                },
            }
        }
        m
    }

    /// The mapping a `**inner` contributes: a dict display's own map, recursively; `None`: not static.
    fn spread(inner: &'a Expr) -> Option<Map<'a>> {
        match &inner.kind {
            ExprKind::Dict { items } => {
                if fault("js_decimal_args_shallow")
                    && items.iter().any(|i| matches!(i, DictItem::Spread(_)))
                {
                    return None; // the planted fault: one level only
                }
                Some(Map::of(items))
            }
            _ => None,
        }
    }
}

/// A call's arguments as the callee receives them (`CALL_FUNCTION_EX`): the positional tuple and the keyword dict.
struct CallArgs<'a> {
    pos: Seq<'a>,
    kw: Map<'a>,
    /// a keyword given twice (`codegen_validate_keywords`: SyntaxError; `DICT_MERGE`: "got multiple values for
    /// keyword argument"): the call never completes
    dup: bool,
}

impl<'a> CallArgs<'a> {
    /// `None` under the planted fault `js_decimal_call_shape_syntactic` (round 3: only a plain positional call).
    fn of(args: &'a [Expr], kwargs: &'a [Keyword]) -> Option<CallArgs<'a>> {
        if fault("js_decimal_call_shape_syntactic")
            && (!kwargs.is_empty() || args.iter().any(|a| matches!(a.kind, ExprKind::Starred(_))))
        {
            return None;
        }
        let mut c = CallArgs {
            pos: Seq::of(args),
            kw: Map::new(),
            dup: false,
        };
        // the keywords merge in source order, and a repeated key RAISES (unlike a display's update): a `**` whose
        // contents are not static therefore leaves the known keywords as they are in every call that completes
        for k in kwargs {
            let sub = match &k.name {
                Some(n) => {
                    let mut one = Map::new();
                    one.entries.push(Entry {
                        name: n.as_str(),
                        key: &k.value,
                        value: Some(&k.value),
                    });
                    Some(one)
                }
                None => Map::spread(&k.value),
            };
            match sub {
                Some(sub) => {
                    c.kw.open |= sub.open;
                    c.kw.nonstr |= sub.nonstr;
                    for e in sub.entries {
                        if c.kw.get(e.name).is_some() {
                            c.dup = true;
                        } else {
                            c.kw.entries.push(e);
                        }
                    }
                }
                None => c.kw.open = true,
            }
        }
        Some(c)
    }
}

/// Bind a call's arguments to `sig` as CPython's parser does (`getargs.c:_PyArg_UnpackKeywords`,
/// `_PyArg_CheckPositional`): `None` when every possible content of the call makes the call raise TypeError before
/// its operation (a keyword given twice, a non-string keyword (`call.c:_PyStack_UnpackDict`), too many positionals,
/// an unknown or a positional-only keyword, a parameter given twice, a required one missing).
fn bind<'a>(sig: &Sig, c: &CallArgs<'a>) -> Option<Vec<Arg<'a>>> {
    let n = sig.names.len();
    let given = c.pos.items.len();
    if c.dup || c.kw.nonstr || given > n {
        return None;
    }
    let mut slots: Vec<Arg<'a>> = (0..n)
        .map(|i| match c.pos.items.get(i) {
            Some(e) => Arg::Given(e),
            None if c.pos.open => Arg::Unknown,
            None => Arg::Absent,
        })
        .collect();
    for e in &c.kw.entries {
        let i = sig.names.iter().position(|p| *p == e.name)?;
        if i < sig.posonly || i < given {
            return None;
        }
        // an unknown `*` that also reached this slot would be a TypeError: the call that completes binds it here
        slots[i] = match e.value {
            Some(v) => Arg::Given(v),
            None => Arg::Unknown,
        };
    }
    if c.kw.open {
        for s in slots.iter_mut().skip(sig.posonly) {
            if matches!(s, Arg::Absent) {
                *s = Arg::Unknown;
            }
        }
    }
    if slots[..sig.required]
        .iter()
        .any(|s| matches!(s, Arg::Absent))
    {
        return None;
    }
    Some(slots)
}

/// Materialise and bind in one step.
fn bind_call<'a>(sig: &Sig, args: &'a [Expr], kwargs: &'a [Keyword]) -> Option<Vec<Arg<'a>>> {
    bind(sig, &CallArgs::of(args, kwargs)?)
}

/// A bound argument's string literal.
fn arg_literal<'a>(a: Option<&Arg<'a>>) -> Option<&'a str> {
    match a {
        Some(Arg::Given(Expr {
            kind: ExprKind::StringLiteral(t),
            ..
        })) => Some(t.as_str()),
        _ => None,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Mod {
    Decimal,
    Operator,
    Builtins,
}

/// The static kind of a value (a flat lattice: `Bottom` = no value (yet), `Unknown` = top).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    Bottom,
    /// an exact `decimal.Decimal` instance
    Dec,
    /// the `decimal.Decimal` class object
    DecClass,
    /// a module object
    Module(Mod),
    /// a function whose return is annotated `Decimal`
    DecFn,
    /// an int (a bool included: CPython's Decimal computes with it)
    Int,
    /// a callable carrying an operation
    Fn(Callee),
    Unknown,
}

impl Kind {
    fn join(self, o: Kind) -> Kind {
        match (self, o) {
            (Kind::Bottom, x) | (x, Kind::Bottom) => x,
            (a, b) if a == b => a,
            _ => Kind::Unknown,
        }
    }
    fn is_receiver(self) -> bool {
        matches!(self, Kind::Dec | Kind::DecClass)
    }
}

fn builtin_callee(name: &str) -> Option<Callee> {
    Some(match name {
        "pow" => Callee::Pow,
        "format" => Callee::Format,
        "getattr" => Callee::Getattr,
        "hasattr" => Callee::Hasattr,
        "abs" => Callee::Abs,
        "type" => Callee::Type,
        "round" => Callee::Round,
        _ => return None,
    })
}

/// The kind of CPython's builtin `name` (Unknown for a builtin that carries no operation, and for a name that is no
/// builtin at all: an unresolved name is never a static fact).
fn builtin_value(name: &str) -> Kind {
    builtin_callee(name).map_or(Kind::Unknown, Kind::Fn)
}

/// A namespace's FALLBACK to the builtins (`LOAD_NAME` / `LOAD_GLOBAL`): the builtin's kind, or no value at all
/// (`NameError`) when CPython has no builtin of that name.
fn builtin_fallback(name: &str) -> Kind {
    if PY_BUILTINS.contains(&name) {
        builtin_value(name)
    } else {
        Kind::Bottom
    }
}

/// `recv.attr` (and `getattr(recv, "attr")`): the attribute's kind.
fn attr_kind(recv: Kind, attr: &str, spelling_only: bool) -> Kind {
    use Kind::*;
    match (recv, attr) {
        (Bottom, _) => Bottom,
        (Module(Mod::Decimal), "Decimal") => DecClass,
        (Dec, "real" | "imag") => Dec,
        _ if spelling_only => Unknown,
        (Module(Mod::Operator), "pow" | "__pow__") => Fn(Callee::OpPow),
        (Module(Mod::Operator), "ipow" | "__ipow__") => Fn(Callee::IPow),
        (Module(Mod::Builtins), n) => builtin_value(n),
        (Dec, "__class__") => DecClass,
        (Dec, "__format__") => Fn(Callee::BoundFormat),
        (DecClass, "__format__") => Fn(Callee::UnboundFormat),
        (Dec, "__getattribute__") => Fn(Callee::BoundGetattribute),
        (DecClass, "__getattribute__") => Fn(Callee::UnboundGetattribute),
        _ => Unknown,
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum ScopeKind {
    Module,
    Function,
    Class,
    Comprehension,
}

impl ScopeKind {
    /// A namespace executed top to bottom with name lookups (`LOAD_NAME`), not fast locals.
    fn in_order(self) -> bool {
        matches!(self, ScopeKind::Module | ScopeKind::Class)
    }
}

/// One binding of a name, evaluated in the scope `at` (its value's scope).
#[derive(Clone, Copy)]
enum Binding<'a> {
    /// `x = e` / `(x := e)`
    Value(&'a Expr),
    /// `x op= e` (the target expression, a read of the name)
    Aug(&'a Expr, AugAssignOp, &'a Expr),
    /// `x: A = e` (annotation and value must agree) or a parameter `x: A` (`value` None)
    Ann(&'a Expr, Option<&'a Expr>),
    /// an import of the `decimal.Decimal` class
    DecClass,
    /// an import of a module the pass tracks
    Module(Mod),
    /// an import of a callable the pass tracks (`from operator import pow`)
    Callable(Callee),
    /// a plain undecorated `def` with a return annotation
    Def(&'a Expr),
    /// anything else (`for`, `with`, `except`, `match`, another import, a decorated def, a class, an unpacking ...)
    Other,
}

#[derive(Clone, Copy)]
struct Bind<'a> {
    b: Binding<'a>,
    /// the scope its expressions are evaluated in
    at: usize,
    /// its place in the execution order of the scope's body
    pos: usize,
    /// a direct statement of a module / class body (it has run before any later statement of that body)
    must: bool,
    /// routed in from another scope (`global` / `nonlocal`): it may run at any time
    loose: bool,
}

struct Scope<'a> {
    kind: ScopeKind,
    parent: Option<usize>,
    /// name -> its bindings
    bindings: HashMap<&'a str, Vec<Bind<'a>>>,
    globals: HashSet<&'a str>,
    nonlocals: HashSet<&'a str>,
    /// a `from <module other than decimal> import *` here: every name of this scope may be rebound
    star_unknown: bool,
    /// the position spans of the loops of this body (a binding anywhere in one may precede a read in it)
    loops: Vec<(usize, usize)>,
    /// the names a `del` statement of this body unbinds (the fallback is then always possible)
    dels: HashSet<&'a str>,
}

/// A read of a name directly in a module / class body.
struct Read<'a> {
    sc: usize,
    name: &'a str,
    pos: usize,
}

/// The ONE binding pre-pass: every scope of the module, its bindings, and the fixed point of their kinds.
struct Scopes<'a> {
    scopes: Vec<Scope<'a>>,
    /// (scope, name) -> the join of all its bindings
    kinds: HashMap<(usize, &'a str), Kind>,
    /// the reads in module / class bodies (by expression address)
    reads: HashMap<*const Expr, Read<'a>>,
    /// the solved kind of each such read
    read_kinds: HashMap<*const Expr, Kind>,
    /// the execution-order counter, the statement nesting inside the current body, the current statement's start
    pos: usize,
    nest: usize,
    stmt_start: usize,
    alias_off: bool,
    flow_insensitive_off: bool,
    spelling_only: bool,
    fast_locals_only: bool,
}

fn fault(name: &str) -> bool {
    crate::test_faults::is_active(name)
}

impl<'a> Scopes<'a> {
    fn new_scope(&mut self, kind: ScopeKind, parent: Option<usize>) -> usize {
        self.scopes.push(Scope {
            kind,
            parent,
            bindings: HashMap::new(),
            globals: HashSet::new(),
            nonlocals: HashSet::new(),
            star_unknown: false,
            loops: Vec::new(),
            dels: HashSet::new(),
        });
        self.scopes.len() - 1
    }

    fn tick(&mut self) -> usize {
        self.pos += 1;
        self.pos
    }

    fn bind_at(
        &mut self,
        sc: usize,
        name: &'a str,
        b: Binding<'a>,
        at: usize,
        pos: usize,
        must: bool,
    ) {
        let must = must && self.nest == 0 && self.scopes[sc].kind.in_order();
        self.scopes[sc]
            .bindings
            .entry(name)
            .or_default()
            .push(Bind {
                b,
                at,
                pos,
                must,
                loose: false,
            });
    }

    fn bind(&mut self, sc: usize, name: &'a str, b: Binding<'a>, at: usize, must: bool) {
        let pos = self.tick();
        self.bind_at(sc, name, b, at, pos, must);
    }

    /// The scope a name bound in `sc` lands in (`global` -> module, `nonlocal` -> the enclosing function binding it).
    fn target_scope(&self, sc: usize, name: &str) -> usize {
        if self.scopes[sc].globals.contains(name) {
            return 0;
        }
        if self.scopes[sc].nonlocals.contains(name) {
            let mut p = self.scopes[sc].parent;
            while let Some(i) = p {
                if self.scopes[i].kind == ScopeKind::Function
                    && (self.scopes[i].bindings.contains_key(name)
                        || self.scopes[i].nonlocals.contains(name))
                {
                    return self.target_scope(i, name);
                }
                p = self.scopes[i].parent;
            }
        }
        sc
    }

    // ------------------------------------------------------------------------------------------- collection
    fn bind_target(&mut self, sc: usize, t: &'a Expr, b: Binding<'a>, must: bool) {
        match &t.kind {
            ExprKind::Name(n) => self.bind(sc, n, b, sc, must),
            ExprKind::Tuple(ts) | ExprKind::List(ts) => {
                // a display of the same arity pairs up (`UNPACK_SEQUENCE` of the built list / tuple); any other
                // unpacking is not a static fact
                let vals = match b {
                    Binding::Value(v) => match &v.kind {
                        ExprKind::Tuple(vs) | ExprKind::List(vs) => Some(Seq::of(vs)),
                        _ => None,
                    },
                    _ => None,
                };
                let vals = vals
                    .as_ref()
                    .and_then(|q| q.closed())
                    .filter(|vs| vs.len() == ts.len());
                for (i, x) in ts.iter().enumerate() {
                    let bx = match vals {
                        Some(vs) => Binding::Value(vs[i]),
                        None => Binding::Other,
                    };
                    self.bind_target(sc, x, bx, must);
                }
            }
            ExprKind::Starred(x) => self.bind_target(sc, x, Binding::Other, must),
            _ => {} // an attribute / subscript store binds no name
        }
    }

    /// A new scope's body: its own nesting and statement start (restored after).
    fn collect_scope_body(&mut self, sc: usize, body: &'a [Stmt]) {
        let (n, s) = (self.nest, self.stmt_start);
        self.nest = 0;
        self.collect_body(sc, body);
        self.nest = n;
        self.stmt_start = s;
    }

    fn collect_body(&mut self, sc: usize, body: &'a [Stmt]) {
        // the scope's declarations first (they apply to the whole block, as in symtable.c)
        fn decls<'b>(body: &'b [Stmt], g: &mut HashSet<&'b str>, n: &mut HashSet<&'b str>) {
            for s in body {
                match &s.kind {
                    StmtKind::Global(ns) => ns.iter().for_each(|x| {
                        g.insert(x.as_str());
                    }),
                    StmtKind::Nonlocal(ns) => ns.iter().for_each(|x| {
                        n.insert(x.as_str());
                    }),
                    _ => {}
                }
                if !matches!(s.kind, StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. }) {
                    for_each_child_body(s, &mut |b| decls(b, g, n));
                }
            }
        }
        let (mut g, mut n) = (HashSet::new(), HashSet::new());
        decls(body, &mut g, &mut n);
        self.scopes[sc].globals.extend(g);
        self.scopes[sc].nonlocals.extend(n);
        for s in body {
            self.collect_stmt(sc, s);
        }
    }

    /// The statement's child bodies, one level deeper in the same scope.
    fn collect_children(&mut self, sc: usize, s: &'a Stmt) {
        let mut bodies: Vec<&'a [Stmt]> = Vec::new();
        for_each_child_body(s, &mut |b| bodies.push(b));
        self.nest += 1;
        for b in bodies {
            for s2 in b {
                self.collect_stmt(sc, s2);
            }
        }
        self.nest -= 1;
    }

    /// Statements are collected in CPython's execution order within a body: a statement's expressions (its reads)
    /// before the names it binds, a compound statement's header before its bodies.
    fn collect_stmt(&mut self, sc: usize, s: &'a Stmt) {
        self.stmt_start = self.tick();
        match &s.kind {
            StmtKind::Assign { targets, value } => {
                self.exprs_of(sc, s);
                for t in targets {
                    self.bind_target(sc, t, Binding::Value(value), true);
                }
            }
            StmtKind::AugAssign { target, op, value } => {
                self.exprs_of(sc, s);
                if let ExprKind::Name(n) = &target.kind {
                    self.bind(sc, n, Binding::Aug(target, *op, value), sc, true);
                }
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                self.exprs_of(sc, s);
                if let ExprKind::Name(n) = &target.kind {
                    if let Some(v) = value {
                        self.bind(sc, n, Binding::Ann(annotation, Some(v)), sc, true);
                    }
                    // a bare annotation binds nothing (CPython: no store)
                }
            }
            StmtKind::Import { names } => {
                for a in names {
                    let bound = a
                        .alias
                        .as_deref()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or(&a.name));
                    let aliased = a.alias.is_some();
                    let m = match a.name.as_str() {
                        "decimal" => Some(Mod::Decimal),
                        "operator" if !self.spelling_only => Some(Mod::Operator),
                        "builtins" if !self.spelling_only => Some(Mod::Builtins),
                        _ => None,
                    };
                    let b = match m {
                        Some(m) if !(aliased && self.alias_off) => Binding::Module(m),
                        _ => Binding::Other,
                    };
                    self.bind(sc, bound, b, sc, true);
                }
            }
            StmtKind::ImportFrom {
                module,
                names,
                level,
            } => {
                let src = if *level == 0 { module.as_str() } else { "" };
                for a in names {
                    if a.name == "*" {
                        if src == "decimal" {
                            self.bind(sc, "Decimal", Binding::DecClass, sc, true);
                        } else {
                            self.scopes[sc].star_unknown = true;
                        }
                        continue;
                    }
                    let bound = a.alias.as_deref().unwrap_or(&a.name);
                    let aliased_off = a.alias.is_some() && self.alias_off;
                    let b = match (src, a.name.as_str()) {
                        _ if aliased_off => Binding::Other,
                        ("decimal", "Decimal") => Binding::DecClass,
                        _ if self.spelling_only => Binding::Other,
                        ("operator", "pow" | "__pow__") => Binding::Callable(Callee::OpPow),
                        ("operator", "ipow" | "__ipow__") => Binding::Callable(Callee::IPow),
                        ("builtins", n) => match builtin_callee(n) {
                            Some(c) => Binding::Callable(c),
                            None => Binding::Other,
                        },
                        _ => Binding::Other,
                    };
                    self.bind(sc, bound, b, sc, true);
                }
            }
            StmtKind::FuncDef {
                name,
                params,
                body,
                decorator_list,
                return_type,
                is_async,
                source_name: _,
            } => {
                // decorators and defaults run in the defining scope, before the name is bound
                self.exprs_of(sc, s);
                let f = self.new_scope(ScopeKind::Function, Some(sc));
                for p in params {
                    let b = match (&p.annotation, p.is_args || p.is_kwargs) {
                        (Some(a), false) => Binding::Ann(a, None),
                        _ => Binding::Other,
                    };
                    // annotations are evaluated in the defining scope
                    self.bind(f, &p.name, b, sc, false);
                }
                self.collect_scope_body(f, body);
                let b = match return_type {
                    Some(r)
                        if decorator_list.is_empty()
                            && !*is_async
                            && !crate::emit::body_contains_yield(body) =>
                    {
                        Binding::Def(r)
                    }
                    _ => Binding::Other,
                };
                self.bind(sc, name, b, sc, true);
            }
            StmtKind::ClassDef { name, body, .. } => {
                self.exprs_of(sc, s);
                let c = self.new_scope(ScopeKind::Class, Some(sc));
                self.collect_scope_body(c, body);
                self.bind(sc, name, Binding::Other, sc, true);
            }
            StmtKind::Del(targets) => {
                self.exprs_of(sc, s);
                for t in targets {
                    if let ExprKind::Name(n) = &t.kind {
                        let t = self.target_scope(sc, n);
                        self.scopes[t].dels.insert(n);
                    }
                }
            }
            StmtKind::For { target, .. } => {
                let start = self.stmt_start;
                self.exprs_of(sc, s);
                self.bind_target(sc, target, Binding::Other, false);
                self.collect_children(sc, s);
                let end = self.tick();
                self.scopes[sc].loops.push((start, end));
            }
            StmtKind::While { .. } => {
                let start = self.stmt_start;
                self.exprs_of(sc, s);
                self.collect_children(sc, s);
                let end = self.tick();
                self.scopes[sc].loops.push((start, end));
            }
            StmtKind::With { items, .. } => {
                self.exprs_of(sc, s);
                for it in items {
                    if let Some(v) = &it.optional_var {
                        self.bind_target(sc, v, Binding::Other, false);
                    }
                }
                self.collect_children(sc, s);
            }
            StmtKind::Try { handlers, .. } => {
                self.exprs_of(sc, s);
                for h in handlers {
                    if let Some(n) = &h.name {
                        self.bind(sc, n, Binding::Other, sc, false);
                    }
                }
                self.collect_children(sc, s);
            }
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    let mut names = Vec::new();
                    pattern_names(&c.pattern, &mut names);
                    for n in names {
                        self.bind(sc, n, Binding::Other, sc, false);
                    }
                }
                self.exprs_of(sc, s);
                self.collect_children(sc, s);
            }
            _ => {
                self.exprs_of(sc, s);
                self.collect_children(sc, s);
            }
        }
    }

    /// The walrus / lambda / comprehension scopes and the reads inside a statement's own expressions.
    fn exprs_of(&mut self, sc: usize, s: &'a Stmt) {
        let mut es: Vec<&'a Expr> = Vec::new();
        for_each_stmt_expr(s, &mut |e| es.push(e));
        for e in es {
            self.collect_expr(sc, e);
        }
    }

    fn collect_expr(&mut self, sc: usize, e: &'a Expr) {
        match &e.kind {
            ExprKind::Name(n) => {
                if self.scopes[sc].kind.in_order() {
                    let pos = self.tick();
                    self.reads
                        .insert(e as *const Expr, Read { sc, name: n, pos });
                }
            }
            ExprKind::NamedExpr { target, value } => {
                self.collect_expr(sc, value);
                if let ExprKind::Name(n) = &target.kind {
                    // symtable_extend_namedexpr_scope: the enclosing non-comprehension scope binds it; inside a
                    // comprehension its value reads the comprehension's names, so it is not a static fact. Its place:
                    // the start of its statement (an expression's own evaluation order is not the source order:
                    // `a if (x := c) else b`).
                    let mut t = sc;
                    let mut in_comp = false;
                    while self.scopes[t].kind == ScopeKind::Comprehension {
                        in_comp = true;
                        t = self.scopes[t].parent.unwrap_or(0);
                    }
                    let b = if in_comp {
                        Binding::Other
                    } else {
                        Binding::Value(value)
                    };
                    let pos = self.stmt_start;
                    self.bind_at(t, n, b, sc, pos, false);
                }
            }
            ExprKind::Lambda { params, body } => {
                for p in params {
                    if let Some(d) = &p.default {
                        self.collect_expr(sc, d);
                    }
                }
                let f = self.new_scope(ScopeKind::Function, Some(sc));
                for p in params {
                    self.bind(f, &p.name, Binding::Other, f, false);
                }
                self.collect_expr(f, body);
            }
            ExprKind::ListComp { generators, .. }
            | ExprKind::SetComp { generators, .. }
            | ExprKind::GeneratorExp { generators, .. }
            | ExprKind::DictComp { generators, .. } => {
                if let Some(g0) = generators.first() {
                    self.collect_expr(sc, &g0.iter);
                }
                let c = self.new_scope(ScopeKind::Comprehension, Some(sc));
                for g in generators {
                    self.bind_target(c, &g.target, Binding::Other, false);
                }
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |k| kids.push(k));
                for k in kids {
                    if generators
                        .first()
                        .is_some_and(|g0| std::ptr::eq(k, &g0.iter))
                    {
                        continue;
                    }
                    self.collect_expr(c, k);
                }
            }
            _ => {
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |k| kids.push(k));
                for k in kids {
                    self.collect_expr(sc, k);
                }
            }
        }
    }

    // ------------------------------------------------------------------------------------------- resolution
    /// The scope whose binding a READ of `name` in `sc` sees (`analyze_name`), or None (a builtin / unbound name).
    fn resolve_scope(&self, sc: usize, name: &str) -> Option<usize> {
        let s = &self.scopes[sc];
        if s.globals.contains(name) {
            return self.scopes[0].bindings.contains_key(name).then_some(0);
        }
        if s.nonlocals.contains(name) {
            let t = self.target_scope(sc, name);
            return (t != sc).then_some(t);
        }
        if s.bindings.contains_key(name) || s.star_unknown {
            return Some(sc);
        }
        let mut p = s.parent;
        while let Some(i) = p {
            let si = &self.scopes[i];
            // nested code skips class scopes (a class body's names are not closure cells)
            if si.kind != ScopeKind::Class
                && (si.bindings.contains_key(name) || si.star_unknown || si.globals.contains(name))
            {
                if si.globals.contains(name) {
                    return self.scopes[0].bindings.contains_key(name).then_some(0);
                }
                return Some(i);
            }
            p = si.parent;
        }
        None
    }

    /// A module global as any reader outside the module body sees it: its bindings, or the builtin of that name.
    fn global_kind(&self, name: &str) -> Kind {
        if self.scopes[0].star_unknown {
            return Kind::Unknown;
        }
        let b = builtin_fallback(name);
        match self.kinds.get(&(0, name)) {
            Some(k) => k.join(b),
            None => b,
        }
    }

    /// The fallback of a module / class body's `LOAD_NAME` when no binding of the body has run.
    fn fallback(&self, sc: usize, name: &str) -> Kind {
        match self.scopes[sc].kind {
            ScopeKind::Class => self.global_kind(name),
            _ => builtin_fallback(name),
        }
    }

    /// A read of `name` in `sc` without a position (a string annotation; a read from a nested scope).
    fn name_kind(&self, sc: usize, name: &str) -> Kind {
        match self.resolve_scope(sc, name) {
            None => {
                if self.scopes[0].star_unknown {
                    Kind::Unknown
                } else {
                    builtin_value(name)
                }
            }
            Some(t) => {
                let t = self.target_scope(t, name);
                if self.scopes[t].star_unknown {
                    return Kind::Unknown;
                }
                let k = self.kinds.get(&(t, name)).copied().unwrap_or(Kind::Unknown);
                if self.scopes[t].kind.in_order() && !self.fast_locals_only {
                    k.join(self.fallback(t, name))
                } else {
                    k
                }
            }
        }
    }

    /// A read of a name: its own solved kind when it is a read of a module / class body's own name.
    fn read_kind(&self, sc: usize, e: &Expr, name: &str) -> Kind {
        if let Some(k) = self.read_kinds.get(&(e as *const Expr)) {
            return *k;
        }
        self.name_kind(sc, name)
    }

    fn eval(&self, sc: usize, e: &Expr) -> Kind {
        match &e.kind {
            ExprKind::Name(n) => self.read_kind(sc, e, n),
            ExprKind::IntLiteral(_) | ExprKind::BigIntLiteral(_) | ExprKind::BoolLiteral(_) => {
                Kind::Int
            }
            ExprKind::Attribute {
                value,
                attr,
                optional: false,
            } => attr_kind(self.eval(sc, value), attr, self.spelling_only),
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional: false,
                ..
            } => {
                let f = self.eval(sc, func);
                match f {
                    Kind::DecClass | Kind::DecFn => return Kind::Dec,
                    Kind::Bottom => return Kind::Bottom,
                    Kind::Fn(c) => {
                        // the callee's own parameters, bound as CPython binds them (no binding: a TypeError)
                        let Some(b) = bind_call(&sig(c), args, kwargs) else {
                            return Kind::Unknown;
                        };
                        let k = |i: usize| self.arg_kind(sc, b[i]);
                        match c {
                            Callee::Abs => {
                                return match k(0) {
                                    k @ (Kind::Dec | Kind::Int | Kind::Bottom) => k,
                                    _ => Kind::Unknown,
                                };
                            }
                            Callee::Type if !self.spelling_only => {
                                return match k(0) {
                                    Kind::Dec => Kind::DecClass,
                                    Kind::Bottom => Kind::Bottom,
                                    _ => Kind::Unknown,
                                };
                            }
                            // `getattr(o, name)` (with a default the result may be the default)
                            Callee::Getattr if matches!(b[2], Arg::Absent) => {
                                if let Some(a) = arg_literal(b.get(1)) {
                                    if !fault("js_decimal_no_getattr_path") {
                                        return attr_kind(k(0), a, self.spelling_only);
                                    }
                                }
                            }
                            Callee::Pow | Callee::OpPow | Callee::IPow => {
                                let m = if c == Callee::Pow { b[2] } else { Arg::Absent };
                                return pow_kind(k(0), k(1), self.mod_kind(sc, m));
                            }
                            // `_decimal.c:dec_round`: an int without `ndigits` (or `None`), a Decimal with an int
                            Callee::Round => {
                                return match (k(0), self.mod_kind(sc, b[1])) {
                                    (Kind::Dec | Kind::Int, None) => Kind::Int,
                                    (Kind::Dec, Some(Kind::Int)) => Kind::Dec,
                                    (Kind::Int, Some(Kind::Int)) => Kind::Int,
                                    (Kind::Bottom, _) | (_, Some(Kind::Bottom)) => Kind::Bottom,
                                    _ => Kind::Unknown,
                                };
                            }
                            _ => {}
                        }
                    }
                    _ => {}
                }
                if let ExprKind::Attribute {
                    value,
                    attr,
                    optional: false,
                } = &func.kind
                {
                    let r = self.eval(sc, value);
                    match (r, attr.as_str()) {
                        (Kind::DecClass, "from_float" | "from_number") => return Kind::Dec,
                        (Kind::Dec, a) if DEC_RETURNING.contains(&a) => return Kind::Dec,
                        (Kind::Bottom, _) => return Kind::Bottom,
                        _ => {}
                    }
                }
                Kind::Unknown
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Neg | UnaryOp::Pos,
                operand,
            } => match self.eval(sc, operand) {
                k @ (Kind::Dec | Kind::Int | Kind::Bottom) => k,
                _ => Kind::Unknown,
            },
            ExprKind::BinOp { left, op, right } => {
                arith(*op, self.eval(sc, left), self.eval(sc, right))
            }
            ExprKind::IfExpr {
                body, else_body, ..
            } => self.eval(sc, body).join(self.eval(sc, else_body)),
            ExprKind::NamedExpr { value, .. } => self.eval(sc, value),
            _ => Kind::Unknown,
        }
    }

    /// A bound parameter's kind (`Unknown` for one a non-static `*` / `**` may supply, and for a default).
    fn arg_kind(&self, sc: usize, a: Arg<'_>) -> Kind {
        match a {
            Arg::Given(e) => self.eval(sc, e),
            Arg::Absent | Arg::Unknown => Kind::Unknown,
        }
    }

    /// An optional parameter whose default is `None` (`pow`'s `mod`, `round`'s `ndigits`): `None` when it is absent
    /// or the literal `None`, else its kind.
    fn mod_kind(&self, sc: usize, a: Arg<'_>) -> Option<Kind> {
        match a {
            Arg::Absent => None,
            Arg::Given(Expr {
                kind: ExprKind::NoneLiteral,
                ..
            }) => None,
            a => Some(self.arg_kind(sc, a)),
        }
    }

    /// An annotation's kind: `Decimal` (any alias, `dm.Decimal`, the string `"Decimal"`) is a `Decimal` instance.
    fn ann_kind(&self, sc: usize, a: &Expr) -> Kind {
        let k = match &a.kind {
            ExprKind::StringLiteral(s) => {
                let parts: Vec<&str> = s.trim().split('.').collect();
                if parts.iter().all(|p| is_ident(p)) && (parts.len() == 1 || parts.len() == 2) {
                    let mut k = self.name_kind(sc, parts[0]);
                    if parts.len() == 2 {
                        k = match (k, parts[1]) {
                            (Kind::Module(Mod::Decimal), "Decimal") => Kind::DecClass,
                            (Kind::Bottom, _) => Kind::Bottom,
                            _ => Kind::Unknown,
                        };
                    }
                    k
                } else {
                    Kind::Unknown
                }
            }
            _ => self.eval(sc, a),
        };
        match k {
            Kind::DecClass => Kind::Dec,
            Kind::Bottom => Kind::Bottom,
            _ => Kind::Unknown,
        }
    }

    fn binding_kind(&self, b: &Binding<'a>, at: usize) -> Kind {
        match *b {
            Binding::Value(v) => self.eval(at, v),
            Binding::Aug(target, op, v) => {
                let cur = self.eval(at, target);
                match aug_bin(op) {
                    Some(bop) => arith(bop, cur, self.eval(at, v)),
                    None => Kind::Unknown,
                }
            }
            Binding::Ann(a, v) => {
                let k = self.ann_kind(at, a);
                match v {
                    None => k,
                    Some(v) => match (k, self.eval(at, v)) {
                        (Kind::Dec, Kind::Dec) => Kind::Dec,
                        (Kind::Bottom, _) | (_, Kind::Bottom) => Kind::Bottom,
                        _ => Kind::Unknown,
                    },
                }
            }
            Binding::DecClass => Kind::DecClass,
            Binding::Module(m) => Kind::Module(m),
            Binding::Callable(c) => Kind::Fn(c),
            Binding::Def(r) => match self.ann_kind(at, r) {
                Kind::Dec => Kind::DecFn,
                Kind::Bottom => Kind::Bottom,
                _ => Kind::Unknown,
            },
            Binding::Other => Kind::Unknown,
        }
    }

    /// Move every binding of a `global` / `nonlocal` name to the scope it lands in (after the whole module is
    /// collected, so a `nonlocal` finds an enclosing binding wherever it is in the source: symtable.c's analysis is
    /// order-independent). A moved binding runs whenever its own scope runs: at any time for the target's reads.
    fn route(&mut self) {
        let mut moves: Vec<(usize, &'a str, usize)> = Vec::new();
        for (i, s) in self.scopes.iter().enumerate() {
            for n in s.bindings.keys() {
                let t = self.target_scope(i, n);
                if t != i {
                    moves.push((i, n, t));
                }
            }
        }
        for (i, n, t) in moves {
            if let Some(bs) = self.scopes[i].bindings.remove(n) {
                let bs = bs.into_iter().map(|b| Bind {
                    loose: true,
                    must: false,
                    ..b
                });
                self.scopes[t].bindings.entry(n).or_default().extend(bs);
            }
        }
    }

    /// The fixed point of every (scope, name)'s kind (the join of all its bindings) and of every module / class
    /// body read's kind (the join of the bindings that may have run before it, plus the fallback).
    fn solve(&mut self) {
        self.route();
        let mut keys: Vec<(usize, &'a str)> = Vec::new();
        for (i, s) in self.scopes.iter().enumerate() {
            for n in s.bindings.keys() {
                keys.push((i, n));
            }
        }
        keys.sort();
        keys.dedup();
        // every binding, by the (scope, name) it lands in
        let mut all: Vec<((usize, &'a str), Bind<'a>)> = Vec::new();
        for (i, s) in self.scopes.iter().enumerate() {
            for (n, bs) in &s.bindings {
                for b in bs {
                    all.push(((i, n), *b));
                }
            }
        }
        all.sort_by_key(|(_, b)| b.pos);
        // each module / class read of the body's own name: the bindings that may have run before it, and whether the
        // fallback is still possible (no binding that must have run precedes it, or a `del` of the name exists)
        struct Plan<'a> {
            e: *const Expr,
            sc: usize,
            name: &'a str,
            star: bool,
            applicable: Vec<Bind<'a>>,
            fallback: bool,
        }
        let mut plans: Vec<Plan<'a>> = Vec::new();
        if !self.fast_locals_only {
            for (e, r) in &self.reads {
                if self.resolve_scope(r.sc, r.name) != Some(r.sc) {
                    continue; // not the body's own name (an outer scope's, a global declaration's, a builtin)
                }
                let s = &self.scopes[r.sc];
                let bs: &[Bind<'a>] = s.bindings.get(r.name).map_or(&[], |v| v.as_slice());
                let in_loop = |p: usize| {
                    s.loops
                        .iter()
                        .any(|(a, z)| *a < r.pos && r.pos <= *z && *a < p && p <= *z)
                };
                let applicable: Vec<Bind<'a>> = bs
                    .iter()
                    .filter(|b| b.loose || b.pos < r.pos || in_loop(b.pos))
                    .copied()
                    .collect();
                let must_before =
                    !s.dels.contains(r.name) && bs.iter().any(|b| b.must && b.pos < r.pos);
                plans.push(Plan {
                    e: *e,
                    sc: r.sc,
                    name: r.name,
                    star: s.star_unknown,
                    applicable,
                    fallback: !must_before,
                });
            }
        }
        for k in &keys {
            self.kinds.insert(*k, Kind::Bottom);
        }
        for p in &plans {
            self.read_kinds.insert(p.e, Kind::Bottom);
        }
        let cap = 2 * (keys.len() + plans.len()) + 8;
        let mut converged = false;
        for _round in 0..cap {
            let mut next: HashMap<(usize, &'a str), Kind> =
                keys.iter().map(|k| (*k, Kind::Bottom)).collect();
            for (k, b) in &all {
                let v = self.binding_kind(&b.b, b.at);
                let e = next.get_mut(k).unwrap();
                *e = e.join(v);
            }
            if self.flow_insensitive_off {
                // the planted fault: ONE binding's kind (the first in source order) instead of the join (a wrong fact)
                for (k, b) in all.iter().rev() {
                    if let Some(e) = next.get_mut(k) {
                        let v = self.binding_kind(&b.b, b.at);
                        if v != Kind::Bottom {
                            *e = v;
                        }
                    }
                }
            }
            let mut next_reads: HashMap<*const Expr, Kind> = HashMap::new();
            for p in &plans {
                let mut v = if p.star {
                    Kind::Unknown
                } else {
                    p.applicable.iter().fold(Kind::Bottom, |acc, b| {
                        acc.join(self.binding_kind(&b.b, b.at))
                    })
                };
                if p.fallback {
                    v = v.join(self.fallback(p.sc, p.name));
                }
                if self.flow_insensitive_off {
                    // the planted fault (as above): ONE binding's kind instead of the join, no fallback
                    if let Some(b) = p
                        .applicable
                        .iter()
                        .find(|b| self.binding_kind(&b.b, b.at) != Kind::Bottom)
                    {
                        v = self.binding_kind(&b.b, b.at);
                    }
                }
                next_reads.insert(p.e, v);
            }
            if next == self.kinds && next_reads == self.read_kinds {
                converged = true;
                break;
            }
            self.kinds = next;
            self.read_kinds = next_reads;
        }
        if !converged {
            // never a static fact from an unfinished analysis
            self.kinds.values_mut().for_each(|v| *v = Kind::Unknown);
            self.read_kinds
                .values_mut()
                .for_each(|v| *v = Kind::Unknown);
        }
        for v in self.kinds.values_mut().chain(self.read_kinds.values_mut()) {
            if *v == Kind::Bottom {
                *v = Kind::Unknown;
            }
        }
    }
}

fn is_ident(s: &str) -> bool {
    let mut c = s.chars();
    matches!(c.next(), Some(x) if x.is_alphabetic() || x == '_')
        && c.all(|x| x.is_alphanumeric() || x == '_')
}

fn pattern_names<'a>(p: &'a Pattern, out: &mut Vec<&'a str>) {
    match p {
        Pattern::Capture(n) => out.push(n),
        Pattern::As { pattern, name } => {
            out.push(name);
            pattern_names(pattern, out);
        }
        Pattern::Star(Some(n)) => out.push(n),
        Pattern::Keyword { pattern, .. } => pattern_names(pattern, out),
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            args.iter().for_each(|a| pattern_names(a, out))
        }
        Pattern::Mapping(kv) => kv.iter().for_each(|(_, a)| pattern_names(a, out)),
        _ => {}
    }
}

fn aug_bin(op: AugAssignOp) -> Option<BinOp> {
    Some(match op {
        AugAssignOp::Add => BinOp::Add,
        AugAssignOp::Sub => BinOp::Sub,
        AugAssignOp::Mul => BinOp::Mul,
        AugAssignOp::Div => BinOp::Div,
        AugAssignOp::FloorDiv => BinOp::FloorDiv,
        AugAssignOp::Mod => BinOp::Mod,
        AugAssignOp::Pow => BinOp::Pow,
        _ => return None,
    })
}

/// `_decimal.c` number methods: Decimal (op) Decimal / int -> Decimal; int (op) int -> int.
fn arith(op: BinOp, l: Kind, r: Kind) -> Kind {
    use Kind::*;
    if op == BinOp::Pow {
        // a Decimal `**` with a Decimal / int is refused at compile time: no value of it ever flows anywhere
        return match (l, r) {
            (Dec, Dec | Int) | (Int, Dec) | (Bottom, _) | (_, Bottom) => Bottom,
            _ => Unknown, // `int ** int` may be a float (`2 ** -1`)
        };
    }
    let ok = matches!(
        op,
        BinOp::Add | BinOp::Sub | BinOp::Mul | BinOp::Div | BinOp::FloorDiv | BinOp::Mod
    );
    if !ok {
        return Unknown;
    }
    match (l, r) {
        (Bottom, Dec | Int | Bottom) | (Dec | Int, Bottom) => Bottom,
        (Dec, Dec) | (Dec, Int) | (Int, Dec) => Dec,
        (Int, Int) if op != BinOp::Div => Int,
        _ => Unknown,
    }
}

/// Which power operation `pow(l, r[, m])` reaches (`abstract.c:ternary_op`: the base's `nb_power`, then the
/// exponent's, then the modulus's; `_decimal.c:nm_mpd_qpow` computes with a Decimal or an int): `Some(false)` the
/// Decimal base's slot, `Some(true)` the Decimal exponent's (reflected), `None` no refused operation. The slot is
/// entered whatever the modulus is (it converts the modulus itself), so the modulus decides only the third arm.
fn power_reached(l: Kind, r: Kind, m: Option<Kind>) -> Option<bool> {
    let num = |k: Kind| matches!(k, Kind::Dec | Kind::Int);
    if l == Kind::Dec && num(r) {
        Some(false)
    } else if l == Kind::Int && r == Kind::Dec {
        Some(true)
    } else if l == Kind::Int && r == Kind::Int && m == Some(Kind::Dec) {
        Some(false)
    } else {
        None
    }
}

/// The kind of `pow(l, r[, m])`: a refused operation's value never flows anywhere (`Bottom`).
fn pow_kind(l: Kind, r: Kind, m: Option<Kind>) -> Kind {
    match m {
        None => arith(BinOp::Pow, l, r),
        Some(mk) => {
            if power_reached(l, r, m).is_some() || [l, r, mk].contains(&Kind::Bottom) {
                Kind::Bottom
            } else {
                Kind::Unknown
            }
        }
    }
}

/// A replacement field's argument in a `str.format` template.
#[derive(Debug, Clone, PartialEq, Eq)]
enum FieldRef {
    Pos(usize),
    Name(String),
}

/// One replacement field of a `str.format` template, as `Objects/stringlib/unicode_format.h:get_field_object` /
/// `render_field` evaluate it: the argument, then each `.name` (a `getattr`), then `[key]` (an item), then the
/// conversion, then `format(value, spec)`.
#[derive(Debug, Clone, PartialEq, Eq)]
struct Field {
    arg: FieldRef,
    /// the `.name` accesses after the argument, in order, up to the first `[key]`
    attrs: Vec<String>,
    /// a `[key]` follows the attributes (the value formatted is not static)
    indexed: bool,
    /// `!r` / `!s` / `!a` (the value formatted is a str)
    conversion: bool,
    /// the spec, when it holds no nested replacement field
    spec: Option<String>,
}

/// The replacement fields of a literal `str.format` template IN ORDER, in the numbering of
/// `unicode_format.h:MarkupIterator` / `get_field_object`. CPython renders each field as the iterator reaches it
/// (`output_markup`), so a field the iterator cannot parse (an unmatched brace, a switch between automatic and manual
/// numbering, an empty attribute name: ValueError) ends the list there: the fields before it were rendered.
fn template_fields(t: &str) -> Vec<Field> {
    let cs: Vec<char> = t.chars().collect();
    let (mut i, mut auto, mut manual, mut next) = (0usize, false, false, 0usize);
    let mut out = Vec::new();
    while i < cs.len() {
        match cs[i] {
            '{' if cs.get(i + 1) == Some(&'{') => i += 2,
            '}' if cs.get(i + 1) == Some(&'}') => i += 2,
            '}' => return out,
            '{' => {
                let mut depth = 1;
                let mut j = i + 1;
                while j < cs.len() && depth > 0 {
                    match cs[j] {
                        '{' => depth += 1,
                        '}' => depth -= 1,
                        _ => {}
                    }
                    j += 1;
                }
                if depth != 0 {
                    return out;
                }
                let field: String = cs[i + 1..j - 1].iter().collect();
                i = j;
                let name_end = field.find(['!', ':']).unwrap_or(field.len());
                let (name, rest) = field.split_at(name_end);
                let arg_end = name.find(['.', '[']).unwrap_or(name.len());
                let arg = &name[..arg_end];
                let r = if arg.is_empty() {
                    auto = true;
                    next += 1;
                    FieldRef::Pos(next - 1)
                } else if arg.bytes().all(|b| b.is_ascii_digit()) {
                    manual = true;
                    match arg.parse() {
                        Ok(n) => FieldRef::Pos(n),
                        Err(_) => return out,
                    }
                } else {
                    FieldRef::Name(arg.to_string())
                };
                if auto && manual {
                    return out; // "cannot switch from automatic field numbering to manual" (and back)
                }
                // `FieldNameIterator_next`: `.name` parts, then the first `[key]` (after which nothing is static)
                let mut attrs = Vec::new();
                let mut tail = &name[arg_end..];
                let mut indexed = false;
                while let Some(rest_attr) = tail.strip_prefix('.') {
                    let end = rest_attr.find(['.', '[']).unwrap_or(rest_attr.len());
                    if end == 0 {
                        return out; // "Empty attribute in format string"
                    }
                    attrs.push(rest_attr[..end].to_string());
                    tail = &rest_attr[end..];
                }
                if tail.starts_with('[') {
                    indexed = true;
                }
                let spec = rest
                    .split_once(':')
                    .map(|(_, sp)| sp)
                    .unwrap_or("")
                    .to_string();
                out.push(Field {
                    arg: r,
                    attrs,
                    indexed,
                    conversion: rest.starts_with('!'),
                    spec: (!spec.contains(['{', '}'])).then_some(spec),
                });
            }
            _ => i += 1,
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------ the checks
struct Checker<'s, 'a> {
    s: &'s Scopes<'a>,
    table: Table,
    exported: HashSet<String>,
    /// the addresses of attribute expressions in a store / `del` position (not reads)
    stores: HashSet<*const Expr>,
    out: Vec<String>,
    seen: HashSet<String>,
}

impl<'s, 'a> Checker<'s, 'a> {
    fn refuse(&mut self, op: &str, construct: &str) {
        let m = refusal_message(op, construct);
        if self.seen.insert(m.clone()) {
            self.out.push(m);
        }
    }

    /// THE attribute-lookup normalization: `recv.<attr>` on a static `Decimal` or its class, however spelled.
    fn lookup(&mut self, recv: Kind, attr: &str, construct: &str) {
        if !recv.is_receiver() {
            return;
        }
        if let Some(op) = self.table.attr(attr) {
            let key = op.key.clone();
            self.refuse(&key, construct);
        }
    }

    /// THE power normalization: `**`, `**=`, `pow()`, `operator.pow` / `ipow` (`abstract.c:ternary_op`: the base's
    /// slot, then the exponent's reflected slot; `_decimal.c:convert_op` computes with a Decimal or an int).
    fn power(&mut self, l: Kind, r: Kind, m: Option<Kind>, construct: &str) {
        let Some(reflected) = power_reached(l, r, m) else {
            return;
        };
        let key = self.table.power(reflected).key.clone();
        let what = if reflected {
            "with a `decimal.Decimal` exponent"
        } else if l == Kind::Dec {
            "of a `decimal.Decimal`"
        } else {
            "with a `decimal.Decimal` modulus"
        };
        self.refuse(&key, &format!("{construct} {what}"));
    }

    /// THE format normalization: a literal spec reaching `Decimal.__format__` (`_decimal.c:dec_format`).
    fn format_spec(&mut self, recv: Kind, spec: &str, construct: &str) {
        if recv != Kind::Dec {
            return;
        }
        if let Some(op) = spec.chars().last().and_then(|c| self.table.format(c)) {
            let key = op.key.clone();
            self.refuse(&key, construct);
        }
    }

    /// The decimal MODULE's names (`getattr` / `hasattr` with a literal name the runtime module does not export).
    fn module_name(&mut self, recv: Kind, via: &str, a: &str) {
        if recv == Kind::Module(Mod::Decimal) && !self.exported.contains(a) && !a.starts_with("__")
        {
            self.refuse(
                &format!("decimal.{a}"),
                &format!("`{via}(<the decimal module>, {a:?})` (the module does not export it)"),
            );
        }
    }

    fn body(&mut self, sc: usize, body: &'a [Stmt], next: &mut usize) {
        for st in body {
            self.stmt(sc, st, next);
        }
    }

    /// Walks statements in the SAME order `collect_stmt` created scopes, so `next` names each nested scope.
    fn stmt(&mut self, sc: usize, st: &'a Stmt, next: &mut usize) {
        // store / del targets
        let mark = |t: &'a Expr, stores: &mut HashSet<*const Expr>| {
            fn walk(t: &Expr, stores: &mut HashSet<*const Expr>) {
                match &t.kind {
                    ExprKind::Attribute { .. } => {
                        stores.insert(t as *const Expr);
                    }
                    ExprKind::Tuple(ts) | ExprKind::List(ts) => {
                        ts.iter().for_each(|x| walk(x, stores))
                    }
                    ExprKind::Starred(x) => walk(x, stores),
                    _ => {}
                }
            }
            walk(t, stores)
        };
        match &st.kind {
            StmtKind::Assign { targets, .. } => {
                targets.iter().for_each(|t| mark(t, &mut self.stores))
            }
            StmtKind::AnnAssign { target, .. } => mark(target, &mut self.stores),
            StmtKind::Del(ts) => ts.iter().for_each(|t| mark(t, &mut self.stores)),
            StmtKind::For { target, .. } => mark(target, &mut self.stores),
            _ => {}
        }
        if let StmtKind::AugAssign {
            target,
            op: AugAssignOp::Pow,
            value,
        } = &st.kind
        {
            let (l, r) = (self.s.eval(sc, target), self.s.eval(sc, value));
            self.power(l, r, None, "`**=`");
        }
        let mut es: Vec<&'a Expr> = Vec::new();
        for_each_stmt_expr(st, &mut |e| es.push(e));
        for e in es {
            self.expr(sc, e, next);
        }
        match &st.kind {
            StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                let inner = *next;
                *next += 1;
                self.body(inner, body, next);
            }
            _ => {
                let mut bodies: Vec<&'a [Stmt]> = Vec::new();
                for_each_child_body(st, &mut |b| bodies.push(b));
                for b in bodies {
                    self.body(sc, b, next);
                }
            }
        }
    }

    fn call(&mut self, sc: usize, func: &'a Expr, args: &'a [Expr], kwargs: &'a [Keyword]) {
        let s = self.s;
        let fk = s.eval(sc, func);
        // a tracked callable: its operands are its BOUND parameters (no binding: CPython's TypeError, no operation)
        let (c, b) = match fk {
            Kind::Fn(c) => match bind_call(&sig(c), args, kwargs) {
                Some(b) => (c, b),
                None => return self.template(sc, func, args, kwargs),
            },
            _ => return self.template(sc, func, args, kwargs),
        };
        let k = |i: usize| s.arg_kind(sc, b[i]);
        let getattr_path = !fault("js_decimal_no_getattr_path");
        match c {
            Callee::Getattr | Callee::UnboundGetattribute if getattr_path => {
                if let Some(a) = arg_literal(b.get(1)) {
                    self.lookup(k(0), a, &format!("`getattr(<decimal.Decimal>, {a:?})`"));
                    if c == Callee::Getattr {
                        self.module_name(k(0), "getattr", a);
                    }
                }
            }
            Callee::Hasattr if getattr_path => {
                // presence only (`builtin_hasattr_impl`): an unported method EXISTS; the module's names are refused
                if let Some(a) = arg_literal(b.get(1)) {
                    self.module_name(k(0), "hasattr", a);
                }
            }
            Callee::BoundGetattribute if getattr_path => {
                if let Some(a) = arg_literal(b.first()) {
                    self.lookup(
                        Kind::Dec,
                        a,
                        &format!("`<decimal.Decimal>.__getattribute__({a:?})`"),
                    );
                }
            }
            Callee::Pow => {
                let m = s.mod_kind(sc, b[2]);
                self.power(k(0), k(1), m, "`pow()`");
            }
            Callee::OpPow => self.power(k(0), k(1), None, "`pow()`"),
            Callee::IPow => self.power(k(0), k(1), None, "`operator.ipow()`"),
            Callee::Format => {
                if let Some(spec) = arg_literal(b.get(1)) {
                    self.format_spec(
                        k(0),
                        spec,
                        &format!("`format(<decimal.Decimal>, {spec:?})`"),
                    );
                }
            }
            Callee::BoundFormat => {
                if let Some(spec) = arg_literal(b.first()) {
                    self.format_spec(
                        Kind::Dec,
                        spec,
                        &format!("`<decimal.Decimal>.__format__({spec:?})`"),
                    );
                }
            }
            Callee::UnboundFormat => {
                if let Some(spec) = arg_literal(b.get(1)) {
                    self.format_spec(
                        k(0),
                        spec,
                        &format!("`Decimal.__format__(<decimal.Decimal>, {spec:?})`"),
                    );
                }
            }
            _ => {}
        }
    }

    /// The format surfaces that are not a tracked callable: the parser's f-string helper and a literal
    /// `str.format` template.
    fn template(&mut self, sc: usize, func: &'a Expr, args: &'a [Expr], kwargs: &'a [Keyword]) {
        let s = self.s;
        match &func.kind {
            ExprKind::Name(n) if runtime_ref_helper(n).is_some() => {
                // an f-string replacement field with a spec (the parser's `$rt:pyFormatSpec` /
                // `$rt:pyFormatDynamic` lowering): its raw spec literal
                let h = runtime_ref_helper(n).unwrap();
                if h == "pyFormatSpec" || h == "pyFormatDynamic" {
                    // the helper's own two positionals (the value, then the spec or its `{"raw": <spec>}` record)
                    let Some(c) = CallArgs::of(args, kwargs) else {
                        return;
                    };
                    let (Some([value, spec]), true) = (c.pos.closed(), c.kw.entries.is_empty())
                    else {
                        return;
                    };
                    let raw = match &spec.kind {
                        ExprKind::StringLiteral(x) => Some(x.as_str()),
                        ExprKind::Dict { items } => {
                            match Map::of(items).get("raw").and_then(|e| e.value) {
                                Some(Expr {
                                    kind: ExprKind::StringLiteral(v),
                                    ..
                                }) => Some(v.as_str()),
                                _ => None,
                            }
                        }
                        _ => None,
                    };
                    if let Some(spec) = raw {
                        let k = s.eval(sc, value);
                        self.format_spec(k, spec, &format!("`f\"{{<decimal.Decimal>:{spec}}}\"`"));
                    }
                }
            }
            // a literal `str.format` template (`unicode_format.h:render_field` -> `PyObject_Format`)
            ExprKind::Attribute {
                value,
                attr,
                optional: false,
            } if (attr == "format" || attr == "format_map") && !self.table_spelling_only() => {
                if let ExprKind::StringLiteral(t) = &value.kind {
                    // `str.format(self, /, *args, **kwargs)`: the fields index the materialised tuple / dict
                    // (`unicode_format.h:get_field_object`; a non-string key is legal here and matches no field).
                    // `str.format_map(mapping, /)`: the fields are looked up in the mapping, here a dict display's
                    // own map; there is no tuple (a positional field is a ValueError).
                    let (pos, kw) = if attr == "format" {
                        match CallArgs::of(args, kwargs) {
                            Some(c) if !c.dup => (Some(c.pos), c.kw),
                            _ => return,
                        }
                    } else {
                        match bind_call(&SIG_FORMAT_MAP, args, kwargs).as_deref() {
                            Some(
                                [Arg::Given(Expr {
                                    kind: ExprKind::Dict { items },
                                    ..
                                })],
                            ) => (None, Map::of(items)),
                            _ => return,
                        }
                    };
                    for fd in template_fields(t) {
                        // the field's value: `Some(kind)` when its argument is certainly passed (a keyword whose
                        // value a later entry may have replaced is PRESENT with an unknown kind). `None`: missing
                        // (IndexError / KeyError before the later fields render), or possibly supplied by a
                        // non-static `*` / `**`: no later field is certain
                        let arg = match &fd.arg {
                            FieldRef::Pos(i) => pos
                                .as_ref()
                                .and_then(|p| p.items.get(*i))
                                .map(|a| s.eval(sc, a)),
                            FieldRef::Name(n) => kw
                                .get(n)
                                .map(|e| e.value.map_or(Kind::Unknown, |v| s.eval(sc, v))),
                        };
                        let Some(mut k) = arg else {
                            break;
                        };
                        let construct = format!("`{t:?}.{attr}(<decimal.Decimal>)`");
                        // each `.name` is a `getattr` of the value so far (an unported method's lookup is refused)
                        let mut certain = true;
                        for at in &fd.attrs {
                            self.lookup(k, at, &construct);
                            k = attr_kind(k, at, s.spelling_only);
                            // an attribute the pass cannot prove present may raise AttributeError here
                            certain &= k != Kind::Unknown;
                        }
                        if !certain || fd.indexed {
                            break; // this field may raise (the attribute, the item): no later field is certain
                        }
                        if fd.conversion {
                            // its str() / repr() is formatted: not a Decimal's own format; a spec a str rejects
                            // raises here (ValueError), so only an empty spec leaves the later fields certain
                            if fd.spec.as_deref() == Some("") {
                                continue;
                            }
                            break;
                        }
                        if let Some(spec) = &fd.spec {
                            self.format_spec(k, spec, &construct);
                        }
                    }
                }
            }
            _ => {}
        }
    }

    fn table_spelling_only(&self) -> bool {
        self.s.spelling_only
    }

    fn expr(&mut self, sc: usize, e: &'a Expr, next: &mut usize) {
        let s = self.s;
        match &e.kind {
            ExprKind::Attribute { value, attr, .. }
                if !self.stores.contains(&(e as *const Expr)) =>
            {
                let k = s.eval(sc, value);
                self.lookup(k, attr, &format!("`.{attr}` of a `decimal.Decimal`"));
            }
            ExprKind::BinOp {
                left,
                op: BinOp::Pow,
                right,
            } => {
                let (l, r) = (s.eval(sc, left), s.eval(sc, right));
                self.power(l, r, None, "`**`");
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => self.call(sc, func, args, kwargs),
            _ => {}
        }
        // children, entering the nested scopes in creation order
        match &e.kind {
            ExprKind::Lambda { params, body } => {
                for p in params {
                    if let Some(d) = &p.default {
                        self.expr(sc, d, next);
                    }
                }
                let inner = *next;
                *next += 1;
                self.expr(inner, body, next);
            }
            ExprKind::ListComp { generators, .. }
            | ExprKind::SetComp { generators, .. }
            | ExprKind::GeneratorExp { generators, .. }
            | ExprKind::DictComp { generators, .. } => {
                if let Some(g0) = generators.first() {
                    self.expr(sc, &g0.iter, next);
                }
                let inner = *next;
                *next += 1;
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |k| kids.push(k));
                for k in kids {
                    if generators
                        .first()
                        .is_some_and(|g0| std::ptr::eq(k, &g0.iter))
                    {
                        continue;
                    }
                    self.expr(inner, k, next);
                }
            }
            _ => {
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |k| kids.push(k));
                for k in kids {
                    self.expr(sc, k, next);
                }
            }
        }
    }
}

/// Does the module import `decimal` anywhere (the pass is a no-op otherwise)?
fn imports_decimal(body: &[Stmt]) -> bool {
    body.iter().any(|s| {
        let here = match &s.kind {
            StmtKind::Import { names } => names
                .iter()
                .any(|a| a.name == "decimal" || a.name.starts_with("decimal.")),
            StmtKind::ImportFrom { module, level, .. } => *level == 0 && module == "decimal",
            StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                imports_decimal(body)
            }
            _ => false,
        };
        let mut sub = false;
        for_each_child_body(s, &mut |b| sub |= imports_decimal(b));
        here || sub
    })
}

/// THE pass: every compile-time decimal refusal of `module`, de-duplicated, in source order.
pub fn check_decimal(module: &Module) -> Vec<String> {
    if fault("js_decimal_refusal_off") || !imports_decimal(&module.body) {
        return Vec::new();
    }
    let spelling_only = fault("js_decimal_spelling_only");
    let mut s = Scopes {
        scopes: Vec::new(),
        kinds: HashMap::new(),
        reads: HashMap::new(),
        read_kinds: HashMap::new(),
        pos: 0,
        nest: 0,
        stmt_start: 0,
        alias_off: fault("js_decimal_no_alias"),
        flow_insensitive_off: fault("js_decimal_flow_insensitive"),
        spelling_only,
        fast_locals_only: fault("js_decimal_namespace_fast_locals"),
    };
    let m = s.new_scope(ScopeKind::Module, None);
    s.collect_body(m, &module.body);
    s.solve();
    let mut c = Checker {
        s: &s,
        table: Table::new(spelling_only),
        exported: exported_names(),
        stores: HashSet::new(),
        out: Vec::new(),
        seen: HashSet::new(),
    };
    // the scopes were created depth-first in source order; the checker re-walks in the same order. Scope ids:
    // 0 = module, then each nested scope in creation order.
    let mut next = 1;
    c.body(0, &module.body, &mut next);
    c.out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn keys(src: &str) -> Vec<String> {
        let module = pyths_parser::parse(src).expect("parse");
        crate::boundary::boundary_report(&module)
            .refusals
            .into_iter()
            .filter(|r| r.class == CLASS_DECIMAL_UNPORTED)
            .map(|r| {
                let m = r.message;
                let k = m.split("decimal-unported: ").nth(1).unwrap_or("");
                k[..k.find(": not supported").unwrap_or(k.len())].to_string()
            })
            .collect()
    }

    const OTHER: &str = "class Other:\n    def sqrt(self):\n        return 7\n    def __pow__(self, o):\n        return 8\n";

    const REFUSED: &[(&str, &str)] = &[
        ("from decimal import Decimal\nprint(1)\nDecimal('4').sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal as D\nD(4).exp()", "Decimal.exp"),
        ("import decimal as dm\nx = dm.Decimal(4)\nx.ln()", "Decimal.ln"),
        ("import decimal as dm\nC = getattr(dm, 'Decimal')\nC(1).sqrt()", "Decimal.sqrt"),
        ("from decimal import *\nDecimal(2).normalize()", "Decimal.normalize"),
        ("from decimal import Decimal\ngetattr(Decimal(2), 'sqrt')", "Decimal.sqrt"),
        ("from decimal import Decimal\nDecimal.sqrt", "Decimal.sqrt"),
        ("from decimal import Decimal\ndef f(d: Decimal):\n    return d.sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\ndef g() -> 'Decimal':\n    return Decimal(1)\ng().sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\nx = Decimal(1)\nx = x + 1\nx.sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\ndef s():\n    global g\n    g = Decimal(1)\ng.sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\ndef o():\n    v = Decimal(1)\n    def i():\n        nonlocal v\n        v = Decimal(2)\n    return v.sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\nd = Decimal(2)\nd ** 2", KEY_POW),
        ("from decimal import Decimal\n2 ** Decimal(2)", KEY_RPOW),
        ("from decimal import Decimal\nd = Decimal(2)\nd **= 2", KEY_POW),
        ("from decimal import Decimal\npow(Decimal(2), 2, 5)", KEY_POW),
        ("from decimal import Decimal\nf'{Decimal(2):N}'", KEY_FORMAT_N),
        ("from decimal import Decimal\nformat(Decimal(2), '>5N')", KEY_FORMAT_N),
        ("import decimal\ngetattr(decimal, 'getcontext')", "decimal.getcontext"),
        ("import decimal as dm\nhasattr(dm, 'Context')", "decimal.Context"),
        // round 3 (M10): the power operation's other spellings
        ("from decimal import Decimal\nprint(1)\nDecimal(4).__pow__(2)", KEY_POW),
        ("from decimal import Decimal\ngetattr(Decimal(4), '__pow__')(2)", KEY_POW),
        ("from decimal import Decimal\nDecimal(4).__rpow__(2)", KEY_RPOW),
        ("from decimal import Decimal\nDecimal.__pow__(Decimal(4), 2)", KEY_POW),
        ("from decimal import Decimal\nd = Decimal(4)\nm = d.__pow__\nm(2)", KEY_POW),
        ("from decimal import Decimal\nd = Decimal(4)\ntype(d).sqrt(d)", "Decimal.sqrt"),
        ("from decimal import Decimal\nd = Decimal(4)\nd.__class__.__pow__(d, 2)", KEY_POW),
        ("from decimal import Decimal\np = pow\np(Decimal(2), 2)", KEY_POW),
        ("from decimal import Decimal\nimport operator\noperator.pow(Decimal(2), 2)", KEY_POW),
        ("from decimal import Decimal\nimport operator as op\nop.__pow__(2, Decimal(2))", KEY_RPOW),
        ("from decimal import Decimal\nfrom operator import ipow as ip\nip(Decimal(2), 2)", KEY_POW),
        ("from decimal import Decimal\nimport builtins\nbuiltins.pow(2, Decimal(2))", KEY_RPOW),
        ("from decimal import Decimal\nfrom builtins import pow as bp\nbp(Decimal(2), 3)", KEY_POW),
        ("from decimal import Decimal\nDecimal(4).__getattribute__('sqrt')", "Decimal.sqrt"),
        ("from decimal import Decimal\nDecimal.__getattribute__(Decimal(4), 'exp')", "Decimal.exp"),
        ("from decimal import Decimal\nga = getattr\nga(Decimal(4), 'ln')", "Decimal.ln"),
        // the 'N' format type's other spellings
        ("from decimal import Decimal\nf = Decimal(2).__format__\nf('N')", KEY_FORMAT_N),
        ("from decimal import Decimal\nDecimal.__format__(Decimal(2), '>4N')", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{:N}'.format(Decimal(2))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{1:N} {0}'.format(1, Decimal(2))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x:N}'.format(x=Decimal(2))", KEY_FORMAT_N),
        ("from decimal import Decimal\nfmt = format\nfmt(Decimal(2), 'N')", KEY_FORMAT_N),
        // M12: a class / module body's reads in statement order
        ("from decimal import Decimal\nclass K:\n    x = Decimal(4)\n    y = x.sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\nx = Decimal(4)\nclass K:\n    y = x.sqrt()\n    x = Decimal(9)", "Decimal.sqrt"),
        ("from decimal import Decimal\nclass K:\n    x = Decimal(4)\n    for i in range(2):\n        y = x.sqrt()\n        x = x + 1", "Decimal.sqrt"),
        ("from decimal import Decimal\nx = Other()\nclass K:\n    x = Decimal(4)\n    y = x.sqrt()", "Decimal.sqrt"),
        // round 4 (M13): every call shape is bound through the callee's signature first (the review's witness first)
        ("from decimal import Decimal\nprint('side effect')\nprint(pow(Decimal(4), 2, mod=None))", KEY_POW),
        ("from decimal import Decimal\npow(base=Decimal(4), exp=2)", KEY_POW),
        ("from decimal import Decimal\npow(exp=2, base=Decimal(4))", KEY_POW),
        ("from decimal import Decimal\npow(Decimal(4), exp=2)", KEY_POW),
        ("from decimal import Decimal\npow(2, exp=Decimal(4))", KEY_RPOW),
        ("from decimal import Decimal\npow(*[Decimal(4), 2])", KEY_POW),
        ("from decimal import Decimal\npow(*(Decimal(4),), *[2])", KEY_POW),
        ("from decimal import Decimal\npow(Decimal(4), **{'exp': 2})", KEY_POW),
        ("from decimal import Decimal\npow(**{'base': Decimal(4), 'exp': 2, 'mod': None})", KEY_POW),
        ("from decimal import Decimal\npow(*[Decimal(4)], **{'exp': 2})", KEY_POW),
        ("from decimal import Decimal\nxs = [1]\npow(Decimal(4), 2, *xs)", KEY_POW),
        ("from decimal import Decimal\nkw = {}\npow(Decimal(4), 2, **kw)", KEY_POW),
        ("from decimal import Decimal\np = pow\np(base=Decimal(4), exp=2)", KEY_POW),
        ("from decimal import Decimal\nfrom builtins import pow as bp\nbp(Decimal(4), 2, mod=5)", KEY_POW),
        ("from decimal import Decimal\nimport operator\noperator.pow(*(Decimal(4), 2))", KEY_POW),
        ("from decimal import Decimal\nformat(*[Decimal(2), 'N'])", KEY_FORMAT_N),
        ("from decimal import Decimal\nformat(Decimal(2), *['N'])", KEY_FORMAT_N),
        ("from decimal import Decimal\nf = Decimal(2).__format__\nf(*['N'])", KEY_FORMAT_N),
        ("from decimal import Decimal\nDecimal.__format__(*(Decimal(2), 'N'))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{:N}'.format(*[Decimal(2)])", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x:N}'.format(**{'x': Decimal(2)})", KEY_FORMAT_N),
        ("from decimal import Decimal\ngetattr(*[Decimal(2), 'sqrt'])", "Decimal.sqrt"),
        ("from decimal import Decimal\ngetattr(Decimal(2), *['sqrt', None])", "Decimal.sqrt"),
        ("from decimal import Decimal\nDecimal.__getattribute__(*[Decimal(2), 'exp'])", "Decimal.exp"),
        ("from decimal import Decimal\nDecimal(2).__getattribute__(*['ln'])", "Decimal.ln"),
        ("from decimal import Decimal\nround(Decimal('2.5'), ndigits=1).sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\nround(number=Decimal('2.5'), ndigits=1).exp()", "Decimal.exp"),
        ("from decimal import Decimal\nabs(*[Decimal(-2)]).sqrt()", "Decimal.sqrt"),
        ("from decimal import Decimal\ntype(*[Decimal(2)]).sqrt", "Decimal.sqrt"),
        ("from decimal import Decimal\nDecimal(2) ** round(Decimal('2.5'))", KEY_POW),
        // M14: the Decimal as the modulus (`ternary_op`'s third slot)
        ("from decimal import Decimal\npow(2, 3, Decimal(5))", KEY_POW),
        ("from decimal import Decimal\npow(2, 3, mod=Decimal(5))", KEY_POW),
        // a template renders its fields in order (`output_markup`): the fields before an error were rendered
        ("from decimal import Decimal\n'{0:N}|{1}'.format(Decimal(2))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{:N}{0}'.format(Decimal(2))", KEY_FORMAT_N),
        ("from decimal import Decimal\nxs = [1]\n'{0:N}|{1}'.format(Decimal(2), *xs)", KEY_FORMAT_N),
        // a field's `.name` parts are `getattr`s of the value (`get_field_object`)
        ("from decimal import Decimal\n'{0.real:N}'.format(Decimal(1))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{0.sqrt}'.format(Decimal(1))", "Decimal.sqrt"),
        ("from decimal import Decimal\n'{0!r}|{0:N}'.format(Decimal(1))", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{d.imag.exp}'.format(d=Decimal(1))", "Decimal.exp"),
        // the argument tuple and keyword dict are MATERIALISED: displays at any depth, in CPython's order
        ("from decimal import Decimal\npow(Decimal(4), *[2, *[]], mod=None)", KEY_POW),
        ("from decimal import Decimal\npow(**{'base': Decimal(4), **{'exp': 2}})", KEY_POW),
        ("from decimal import Decimal\npow(Decimal(4), *(2, *(), *[*()]))", KEY_POW),
        ("from decimal import Decimal\npow(*[Decimal(2), *[2, *[None]]])", KEY_POW),
        ("from decimal import Decimal\npow(*[*[*[2]]], *[*(Decimal(2),)])", KEY_RPOW),
        ("from decimal import Decimal\npow(Decimal(4), **{'exp': 2.5, **{'exp': 3}})", KEY_POW),
        ("from decimal import Decimal\npow(Decimal(4), **{'exp': 2.5, **{**{'exp': 3}}, **{}})", KEY_POW),
        ("from decimal import Decimal\nkw = {}\npow(**{**kw, 'base': Decimal(4), 'exp': 2})", KEY_POW),
        ("from decimal import Decimal\nk = 'q'\npow(**{k: 1, 'base': Decimal(4), 'exp': 2})", KEY_POW),
        ("from decimal import Decimal\nkw = {}\npow(base=Decimal(4), **kw, exp=2)", KEY_POW),
        ("from decimal import Decimal\nkw = {}\npow(base=Decimal(4), exp=2, **kw)", KEY_POW),
        ("from decimal import Decimal\nDecimal(2) ** round(Decimal('2.5'), **{**{}})", KEY_POW),
        ("from decimal import Decimal\n'{0:N}'.format(*[*[Decimal(4)]])", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x:N}'.format(**{'x': 1, **{'x': Decimal(4)}})", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x:N}'.format(**{1: 2, 'x': Decimal(4)})", KEY_FORMAT_N),
        ("from decimal import Decimal\ngetattr(*[Decimal(2), *['sqrt', *[]]])", "Decimal.sqrt"),
        ("from decimal import Decimal\nDecimal(2).__format__(*[*['N']], **{})", KEY_FORMAT_N),
        // `str.format_map` looks its fields up in the mapping: a dict display is the same materialised map
        ("from decimal import Decimal\n'{x:N}'.format_map({'x': Decimal(4)})", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x:N}'.format_map(*[{'x': 1, **{'x': Decimal(4)}}])", KEY_FORMAT_N),
        ("from decimal import Decimal\n'{x.sqrt}'.format_map({'x': Decimal(4)})", "Decimal.sqrt"),
        // a keyword certainly present whose value an entry that is not static may have replaced: an unknown value,
        // rendered like any other one, so the later fields still render
        ("from decimal import Decimal\nkw = {}\n'{y}|{x:N}'.format(**{'y': 1, **kw, 'x': Decimal(2)})", KEY_FORMAT_N),
        // a set display of one element, a dict display's keys, under `*`
        ("from decimal import Decimal\npow(Decimal(4), *{2})", KEY_POW),
        ("from decimal import Decimal\npow(*{}, Decimal(4), *{*[2]})", KEY_POW),
        ("from decimal import Decimal\ngetattr(Decimal(4), *{'sqrt': 0})", "Decimal.sqrt"),
        // `a, b = <display>` unpacks the same materialised sequence
        ("from decimal import Decimal\na, b = [Decimal(4), *[2]]\na ** b", KEY_POW),
        ("from decimal import Decimal\na, b = (*[Decimal(4), *[2]],)\na ** b", KEY_POW),
    ];

    /// Shapes CPython rejects at argument binding (TypeError, no operation) and receivers a call shape hides.
    const ADMITTED_SHAPES: &[&str] = &[
        "from decimal import Decimal\npow(Decimal(4), 2, base=1)",
        "from decimal import Decimal\npow(Decimal(4), x=2)",
        "from decimal import Decimal\npow(Decimal(4))",
        "from decimal import Decimal\npow(Decimal(4), 2, 3, 4)",
        "from decimal import Decimal\npow(Decimal(4), **{'base': 1, 'exp': 2})",
        "from decimal import Decimal\npow(Decimal(4), exp=2, **{'exp': 2})",
        "from decimal import Decimal\nimport operator\noperator.pow(a=Decimal(4), b=2)",
        "from decimal import Decimal\nformat(Decimal(2), format_spec='N')",
        "from decimal import Decimal\nDecimal(2).__format__(format_spec='N')",
        "from decimal import Decimal\ngetattr(Decimal(2), name='sqrt')",
        "from decimal import Decimal\nDecimal(2).__getattribute__(name='sqrt')",
        "from decimal import Decimal\nround(Decimal('2.5')).sqrt",
        "from decimal import Decimal\nxs = [Decimal(4), 2]\npow(*xs)",
        "from decimal import Decimal\nkw = {'base': Decimal(4)}\npow(exp=2, **kw)",
        "from decimal import Decimal\nn = 'N'\nformat(*[Decimal(2), n])",
        "from decimal import Decimal\nxs = [Decimal(2)]\n'{:N}'.format(*xs)",
        "from decimal import Decimal\npow(2, 3, 5.0)",
        "from decimal import Decimal\nDecimal(*['1E+2251799813685248'])",
        // an earlier field's missing argument raises before the 'N' field renders
        "from decimal import Decimal\n'{1}|{0:N}'.format(Decimal(2))",
        "from decimal import Decimal\n'{y}|{x:N}'.format(x=Decimal(2))",
        "from decimal import Decimal\nxs = [1]\n'{1}|{0:N}'.format(*xs)",
        "from decimal import Decimal\nkw = {}\n'{y}|{x:N}'.format(x=Decimal(2), **kw)",
        "from decimal import Decimal\n'{0[0]:N}'.format([Decimal(1)])",
        "from decimal import Decimal\n'{0!s:N}'.format(Decimal(1))",
        "from decimal import Decimal\n'{0.real[0]:N}'.format(Decimal(1))",
        "from decimal import Decimal\n'{0.nope}|{0:N}'.format(Decimal(1))",
        "from decimal import Decimal\n'{0!r:N}|{0:N}'.format(Decimal(1))",
        "from decimal import Decimal\n'{0[0]}|{1:N}'.format([], Decimal(1))",
        // a display's later entry REPLACES the earlier one (`DICT_UPDATE`); one that is not static may have
        "from decimal import Decimal\n'{x:N}'.format(**{'x': Decimal(4), **{'x': Other()}})",
        "from decimal import Decimal\n'{x:N}'.format(**{'x': Decimal(4), 'x': Other()})",
        "from decimal import Decimal\nkw = {'x': Other()}\n'{x:N}'.format(**{'x': Decimal(4), **kw})",
        "from decimal import Decimal\nkw = {'x': Other()}\n'{x:N}'.format(**{'x': Decimal(4), **{**kw}})",
        "from decimal import Decimal\nk = 'x'\n'{x:N}'.format(**{'x': Decimal(4), k: Other()})",
        "from decimal import Decimal\nk = 'x'\n'{x:N}'.format(**{'x': Decimal(4), **{**{k: Other()}}})",
        "from decimal import Decimal\npow(**{'base': Decimal(4), 'exp': 2, **{'base': Other()}})",
        "from decimal import Decimal\nkw = {'base': Other()}\npow(**{'base': Decimal(4), 'exp': 2, **kw})",
        "from decimal import Decimal\npow(Decimal(4), **{'exp': 2, **{'exp': 2.5}})",
        "from decimal import Decimal\n'{x:N}'.format_map({'x': Decimal(4), **{'x': Other()}})",
        "from decimal import Decimal\n'{0:N}'.format_map({'0': Decimal(4)})",
        "from decimal import Decimal\n'{0}|{x:N}'.format_map({'x': Decimal(4)})",
        "from decimal import Decimal\nkw = {}\n'{y}|{x:N}'.format(**{'x': Decimal(2), **kw})",
        "from decimal import Decimal\nkw = {}\nDecimal(2) ** round(Decimal('2.5'), **kw)",
        "from decimal import Decimal\nkw = {}\nDecimal(2) ** round(Decimal('2.5'), **{**kw})",
        "from decimal import Decimal\nkw = {}\nDecimal(2) ** round(Decimal('2.5'), **{'ndigits': None, **kw})",
        "from decimal import Decimal\n'{x:N}'.format_map(mapping={'x': Decimal(4)})",
        "from decimal import Decimal\nm = {'x': Decimal(4)}\n'{x:N}'.format_map(m)",
        // the CALL's merge raises on a repeated keyword (`DICT_MERGE`), a non-string keyword raises under a signature
        "from decimal import Decimal\npow(**{'base': Decimal(4)}, **{'base': 3, 'exp': 2})",
        "from decimal import Decimal\npow(base=Decimal(4), **{'exp': 2, **{'base': 3}})",
        "from decimal import Decimal\npow(**{1: 0, 'base': Decimal(4), 'exp': 2})",
        "from decimal import Decimal\npow(Decimal(4), 2, **{**{None: 0}})",
        // a nested operand that is not static hides everything after it
        "from decimal import Decimal\nxs = [2]\npow(*[Decimal(4), *xs])",
        "from decimal import Decimal\nxs = []\npow(*[*xs, Decimal(4), 2])",
        "from decimal import Decimal\npow(Decimal(4), *{2, 3})",
        "from decimal import Decimal\n'{x:N}'.format_map(*{{'x': Decimal(4)}})",
        "from decimal import Decimal\npow(Decimal(4), *{2: 0})",
        "from decimal import Decimal\npow(*[Decimal(4), *[2, *[3, *[4]]]])",
        "from decimal import Decimal\nxs = [2]\na, b = [Decimal(4), *xs]\na ** b",
        "from decimal import Decimal\na, b = [Other(), *[2]]\na ** b",
    ];

    const ADMITTED: &[&str] = &[
        "from decimal import Decimal\ndef f(d):\n    return d.sqrt()",
        "from decimal import Decimal\n[Decimal(4)][0].sqrt()",
        "from decimal import Decimal\nclass M(Decimal):\n    pass\nM(4).sqrt()",
        "from decimal import Decimal\nx = Decimal(1)\nx = 5\nx ** 2",
        "from decimal import Decimal\ndef f():\n    Decimal = list\n    return Decimal().sqrt()",
        "from decimal import Decimal\nDecimal(2) ** 2.5",
        "from decimal import Decimal\nf'{Decimal(2):.2f}'",
        "from decimal import Decimal\nDecimal('1E+2251799813685248')",
        // every exponent inside CPython's exact-conversion limits is admitted (no exponent row: one authority)
        "from decimal import Decimal\nDecimal('1E+999999999999999999')",
        "from decimal import Decimal\nDecimal(*['1E+999999999999999999'])",
        "from decimal import Decimal\nDecimal(**{'value': '1E+999999999999999999'})",
        "from decimal import Decimal\nDecimal('1E+999999999999999999', context=None)",
        "from decimal import Decimal\nDecimal(**{'value': '1', **{'value': '1E+999999999999999999'}})",
        "from decimal import Decimal\nDecimal('1E-2251799813685249')",
        "from decimal import Decimal\nDecimal('12.5E+2251799813685248', None)",
        "from decimal import Decimal\nDecimal(value='1E-1999999999999999997')",
        "import decimal\ngetattr(decimal, 'ROUND_UP')",
        "from decimal import Decimal\nhasattr(Decimal(1), 'sqrt')",
        "from decimal import Decimal\nhasattr(Decimal(1), '__pow__')",
        "from decimal import Decimal\n[x.sqrt() for x in [Decimal(4)]]",
        "import math\nx = 4\nmath.sqrt(x) + x ** 2",
        "from decimal import Decimal\nclass B:\n    pass\nb = B()\nb.sqrt = Decimal(1)",
        "def sqrt(x):\n    return x\nclass D:\n    def sqrt(self):\n        return 1\nD().sqrt() ** 2",
        // round 3: the review's class-body witness and its statement-order siblings
        "from decimal import Decimal\nx = Other()\nclass C:\n    result = x.sqrt()\n    x = Decimal(4)\nprint(C.result)",
        "from decimal import Decimal\nx = Other()\nclass C:\n    r = x ** 2\n    x = Decimal(4)",
        "from decimal import Decimal\nx = Other()\nclass C:\n    if len('a'):\n        x = Decimal(4)\n    y = x.sqrt()",
        "from decimal import Decimal\nx = Other()\nclass C:\n    x = Decimal(4)\n    del x\n    y = x.sqrt()",
        "from decimal import Decimal\nx = Other()\nclass C:\n    for i in range(2):\n        y = x.sqrt()\n        x = Decimal(4)",
        "from decimal import Decimal\ndef f():\n    x = Decimal(4)\n    class C:\n        y = x.sqrt()\n        x = 2\n    return C",
        "from decimal import Decimal\ntry:\n    max.sqrt\nexcept AttributeError:\n    pass\nmax = Decimal(1)",
        "from decimal import Decimal\ndef f():\n    return max.sqrt\nf()\nmax = Decimal(1)",
        "from decimal import Decimal\nx = Other()\nclass C:\n    y = (x := Decimal(4)) if 0 else x.sqrt()",
        "from decimal import Decimal\n'{!r:N}'.format(Decimal(1))",
        "from decimal import Decimal\nimport operator\noperator.pow(2, 3)",
        "from decimal import Decimal\np = pow\np(2, 3)\npow = 5",
    ];

    fn with_other(src: &str) -> String {
        // the `Other` class (its own `sqrt` / `__pow__`) before the program's first statement after the import
        match src.split_once('\n') {
            Some((first, rest)) if first.starts_with("import") || first.starts_with("from") => {
                format!("{first}\n{OTHER}{rest}")
            }
            _ => format!("{OTHER}{src}"),
        }
    }

    #[test]
    fn test_decimal_refusal_refused_rows() {
        for (src, key) in REFUSED {
            let src = with_other(src);
            let ks = keys(&src);
            assert!(
                ks.iter().any(|k| k == key),
                "expected {key:?} for:\n{src}\ngot {ks:?}"
            );
        }
    }

    #[test]
    fn test_decimal_refusal_admitted_twins() {
        for src in ADMITTED.iter().chain(ADMITTED_SHAPES) {
            let src = with_other(src);
            assert!(
                keys(&src).is_empty(),
                "admitted twin was refused:\n{src}\n{:?}",
                keys(&src)
            );
        }
    }

    #[test]
    fn test_decimal_refusal_list_is_the_runtimes() {
        let u = unported_methods();
        assert_eq!(u.len(), 33, "the runtime's _UNPORTED list changed: {u:?}");
        for m in ["sqrt", "exp", "ln", "as_tuple", "to_integral_value"] {
            assert!(u.iter().any(|x| x == m));
        }
        assert_eq!(unported_slots(), vec!["__pow__", "__rpow__"]);
        // the table: every attribute the runtime refuses at lookup is exactly one row's spelling, and nothing else is
        let t = operations();
        let mut attrs: Vec<String> = t.iter().flat_map(|o| o.attrs.clone()).collect();
        attrs.sort();
        let mut want: Vec<String> = u.iter().cloned().chain(unported_slots()).collect();
        want.sort();
        assert_eq!(attrs, want);
        assert_eq!(t.len(), 33 + 2 + 1);
        assert_eq!(t.iter().filter(|o| o.power.is_some()).count(), 2);
        let e = exported_names();
        assert!(e.contains("Decimal") && e.contains("ROUND_05UP") && !e.contains("getcontext"));
        // no row is about an exponent, and the runtime refuses no value for its exponent (one admission authority)
        assert!(!DECIMAL_JS.contains("an exponent beyond +-2**51"));
        assert!(DECIMAL_JS.contains("function _exactExp(") && !DECIMAL_JS.contains("_EXP_BOUND"));
        assert_eq!(PY_BUILTINS.len(), 159);
        assert!(PY_BUILTINS.contains(&"max") && PY_BUILTINS.contains(&"ValueError"));
        // the template parser (unicode_format.h numbering)
        let fld =
            |arg: FieldRef, attrs: &[&str], indexed: bool, conversion: bool, spec: Option<&str>| {
                Field {
                    arg,
                    attrs: attrs.iter().map(|a| a.to_string()).collect(),
                    indexed,
                    conversion,
                    spec: spec.map(|x| x.to_string()),
                }
            };
        assert_eq!(
            template_fields("{:N} {{x}} {:>3}"),
            vec![
                fld(FieldRef::Pos(0), &[], false, false, Some("N")),
                fld(FieldRef::Pos(1), &[], false, false, Some(">3"))
            ]
        );
        // the iterator stops where CPython raises; the fields before it were rendered
        assert_eq!(
            template_fields("{:N} {0}"),
            vec![fld(FieldRef::Pos(0), &[], false, false, Some("N"))]
        );
        assert_eq!(
            template_fields("{0:N} }"),
            vec![fld(FieldRef::Pos(0), &[], false, false, Some("N"))]
        );
        assert_eq!(
            template_fields("{0:N}{0.}"),
            vec![fld(FieldRef::Pos(0), &[], false, false, Some("N"))]
        );
        assert_eq!(
            template_fields("{0!r:N}{a.b.c[1]:N}{x:{w}}"),
            vec![
                fld(FieldRef::Pos(0), &[], false, true, Some("N")),
                fld(
                    FieldRef::Name("a".into()),
                    &["b", "c"],
                    true,
                    false,
                    Some("N")
                ),
                fld(FieldRef::Name("x".into()), &[], false, false, None)
            ]
        );
    }

    /// Each planted fault turns at least one row of the tables RED (the controls see their property).
    #[test]
    fn test_decimal_refusal_faults_go_red() {
        for (fault, needle) in [
            ("js_decimal_refusal_off", "Decimal('4').sqrt()"),
            ("js_decimal_no_alias", "as D"),
            ("js_decimal_no_getattr_path", "getattr(Decimal(2), 'sqrt')"),
            ("js_decimal_spelling_only", "__pow__"),
            ("js_decimal_spelling_only", "operator"),
            ("js_decimal_spelling_only", "type(d)"),
            ("js_decimal_spelling_only", ".format("),
            ("js_decimal_call_shape_syntactic", "mod=None"),
            ("js_decimal_call_shape_syntactic", "*["),
            ("js_decimal_call_shape_syntactic", "**{"),
            ("js_decimal_args_shallow", "*[2, *[]]"),
            ("js_decimal_args_shallow", "**{'exp': 2}}"),
            ("js_decimal_args_shallow", "a, b = (*[Decimal(4), *[2]],)"),
            ("js_decimal_args_no_overwrite", "**{'x': Decimal(4)}}"),
            ("js_decimal_args_no_overwrite", "'exp': 2.5, **{'exp': 3}}"),
        ] {
            crate::test_faults::set_thread(Some(fault));
            let missed = REFUSED
                .iter()
                .filter(|(s, k)| s.contains(needle) && !keys(&with_other(s)).iter().any(|x| x == k))
                .count();
            crate::test_faults::set_thread(None);
            assert!(missed > 0, "fault {fault} survived ({needle})");
        }
        for (fault, needle) in [
            ("js_decimal_flow_insensitive", "x = 5"),
            ("js_decimal_namespace_fast_locals", "result = x.sqrt()"),
            ("js_decimal_namespace_fast_locals", "max.sqrt"),
            ("js_decimal_args_no_overwrite", "**{'x': Other()}}"),
            ("js_decimal_args_no_overwrite", "**kw})"),
            ("js_decimal_args_no_overwrite", "k: Other()"),
            ("js_decimal_args_no_overwrite", "**{'exp': 2.5}}"),
        ] {
            crate::test_faults::set_thread(Some(fault));
            let wrongly = ADMITTED
                .iter()
                .chain(ADMITTED_SHAPES)
                .filter(|s| s.contains(needle) && !keys(&with_other(s)).is_empty())
                .count();
            crate::test_faults::set_thread(None);
            assert!(wrongly > 0, "fault {fault} survived ({needle})");
        }
    }
}
