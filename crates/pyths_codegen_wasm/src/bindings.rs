//! The binding inventory a WASM module carries (#634): which names the kernel reads as GLOBALS, which `math`
//! attributes it reads, and the exact source text it was compiled from, recorded in the module as the custom
//! section [`BINDINGS_SECTION_NAME`].
//!
//! The pip runtime proves, when a batch is about to run, that every binding the lowering fixes by its spelling (a
//! builtin, `math` and its attributes, `reduce`, the `Array` annotation head) is the interpreter's own object. WHICH
//! names need that proof is decided here, by the compiler, from the module it parsed, and read back by the runtime
//! from the module bytes it instantiates: no value a Python program can rebind decides the inventory.
//!
//! The scope rules are CPython 3.14.7's `Python/symtable.c`:
//! - the flags of a name in a block (`symtable_add_def_helper`): bound (`DEF_LOCAL` from a Store / Del target, an
//!   import alias, a def / class name, an `except ... as`, a match capture; `DEF_PARAM`), `DEF_GLOBAL`,
//!   `DEF_NONLOCAL`, and `USE` (a Load);
//! - what runs in the ENCLOSING block (`symtable_visit_stmt` FunctionDef / ClassDef: decorators, defaults, bases;
//!   `symtable_visit_expr` Lambda: defaults; `symtable_handle_comprehension`: the first generator's iterable);
//! - annotations are never evaluated when the function runs (3.14: annotation blocks,
//!   `symtable_visit_annotation`), so their names are not reads;
//! - a walrus inside a comprehension binds in the nearest enclosing function (or module) block
//!   (`symtable_extend_namedexpr_scope`);
//! - resolution (`analyze_name`): `DEF_GLOBAL` -> global; `DEF_NONLOCAL` -> free; bound -> local; bound in an
//!   enclosing FUNCTION block -> free (class blocks never enclose; a `global` declaration there makes it global);
//!   otherwise an implicit global, which `LOAD_GLOBAL` (`Python/bytecodes.c`) resolves through the function's
//!   globals and then its builtins.
//!
//! Two deliberate supersets (more names, never fewer): a comprehension is analysed as its own block (CPython 3.12+
//! inlines it, PEP 709, with the same name resolution); an augmented assignment's target is also a read
//! (`x += 1` loads `x`); a class body's read of a name the class itself binds is also recorded (`LOAD_NAME` falls
//! through to the globals and builtins when the class dict does not hold it yet).
//!
//! Identifiers: CPython NFKC-normalizes a non-ASCII identifier (`Parser/pegen.c:_PyPegen_new_identifier`); this
//! pass does not, so a unit that spells any identifier outside ASCII is marked (`nonascii 1`) and the runtime
//! refuses it (its inventory cannot be established).

use std::collections::{BTreeSet, HashMap, HashSet};

use pyths_syntax::ast::*;

/// The custom section name.
pub const BINDINGS_SECTION_NAME: &str = "pyths.bindings";
/// The first line of the payload (the format version).
pub const BINDINGS_FORMAT: &str = "pyths.bindings v2";

/// The inventory of one compile unit.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Inventory {
    /// Every name some function / lambda / comprehension / class block reads as a global, plus `Array` when the
    /// unit spells it anywhere (the #493a parameter-contract rule, annotations included).
    pub globals: BTreeSet<String>,
    /// Every `math.<attr>` the unit spells (anywhere).
    pub math_attrs: BTreeSet<String>,
    /// Some identifier of the unit is not ASCII.
    pub nonascii: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    Module,
    Function,
    Class,
}

#[derive(Debug, Default, Clone)]
struct Flags {
    bound: bool,
    global: bool,
    nonlocal: bool,
    used: bool,
}

struct Block {
    kind: Kind,
    comprehension: bool,
    parent: Option<usize>,
    names: HashMap<String, Flags>,
}

struct Pass {
    blocks: Vec<Block>,
    cur: usize,
    inv: Inventory,
}

/// A planted mutant of this pass (`pyths --test-fault <name>`, `test-faults` builds only): each flips ONE
/// decision of the port, and the generated scope differential (`tests/pythscribe/data_engine/
/// test_scope_differential_634.py`) must turn RED under it.
#[cfg(feature = "test-faults")]
fn fault(name: &str) -> bool {
    crate::test_faults::active().as_deref() == Some(name)
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn fault(_name: &str) -> bool {
    false
}

/// The inventory of `module`.
pub fn inventory(module: &Module) -> Inventory {
    let mut p = Pass {
        blocks: vec![Block {
            kind: Kind::Module,
            comprehension: false,
            parent: None,
            names: HashMap::new(),
        }],
        cur: 0,
        inv: Inventory::default(),
    };
    for s in &module.body {
        p.stmt(s);
    }
    p.resolve();
    p.inv
}

impl Pass {
    fn ident(&mut self, n: &str) {
        if !n.is_ascii() {
            self.inv.nonascii = true;
        }
        if n == "Array" {
            self.inv.globals.insert("Array".to_string());
        }
    }

    fn flags(&mut self, n: &str) -> &mut Flags {
        self.ident(n);
        self.blocks[self.cur]
            .names
            .entry(n.to_string())
            .or_default()
    }

    fn bind(&mut self, n: &str) {
        self.flags(n).bound = true;
    }

    fn use_(&mut self, n: &str) {
        self.flags(n).used = true;
    }

    fn enter(&mut self, kind: Kind, comprehension: bool) -> usize {
        let id = self.blocks.len();
        self.blocks.push(Block {
            kind,
            comprehension,
            parent: Some(self.cur),
            names: HashMap::new(),
        });
        let prev = self.cur;
        self.cur = id;
        prev
    }

    fn stmts(&mut self, b: &[Stmt]) {
        for s in b {
            self.stmt(s);
        }
    }

    /// An annotation: never evaluated when the function runs; only the identifier facts are kept.
    fn annotation(&mut self, e: &Expr) {
        if fault("bindings_annotation_read") {
            self.expr(e);
            return;
        }
        self.facts(e);
    }

    /// The identifier facts of an expression that is NOT evaluated (non-ASCII, `Array`, `math.<attr>`).
    fn facts(&mut self, e: &Expr) {
        let mut sub = Pass {
            blocks: vec![Block {
                kind: Kind::Module,
                comprehension: false,
                parent: None,
                names: HashMap::new(),
            }],
            cur: 0,
            inv: Inventory::default(),
        };
        sub.expr(e);
        self.inv.nonascii |= sub.inv.nonascii;
        if sub.inv.globals.contains("Array") {
            self.inv.globals.insert("Array".to_string());
        }
        self.inv.math_attrs.extend(sub.inv.math_attrs);
    }

    fn params(&mut self, params: &[Param]) {
        for p in params {
            self.bind(&p.name);
        }
    }

    fn stmt(&mut self, s: &Stmt) {
        match &s.kind {
            StmtKind::Expr(e) => self.expr(e),
            StmtKind::Assign { targets, value } => {
                self.expr(value);
                for t in targets {
                    self.target(t);
                }
            }
            StmtKind::AugAssign { target, value, .. } => {
                self.expr(value);
                // CPython loads the target before it stores it (a superset of `symtable.c`, which flags only the
                // store): the read is recorded, and the name is bound in this block.
                if let ExprKind::Name(n) = &target.kind {
                    if !fault("bindings_augassign_no_read") {
                        self.use_(n);
                    }
                }
                self.target(target);
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                self.annotation(annotation);
                if let Some(v) = value {
                    self.expr(v);
                    self.target(target);
                } else if let ExprKind::Name(n) = &target.kind {
                    // `x: int` alone binds `x` in the block (`symtable_visit_stmt` AnnAssign, `DEF_LOCAL`)
                    self.bind(n);
                } else {
                    self.target(target);
                }
            }
            StmtKind::FuncDef {
                name,
                params,
                body,
                decorator_list,
                return_type,
                ..
            } => {
                let deco_inner = fault("bindings_decorators_inner");
                if !deco_inner {
                    for d in decorator_list {
                        self.expr(d);
                    }
                }
                for p in params {
                    if let Some(d) = &p.default {
                        self.expr(d);
                    }
                    if let Some(a) = &p.annotation {
                        self.annotation(a);
                    }
                }
                if let Some(r) = return_type {
                    self.annotation(r);
                }
                self.bind(name);
                let prev = self.enter(Kind::Function, false);
                self.params(params);
                if deco_inner {
                    for d in decorator_list {
                        self.expr(d);
                    }
                }
                self.stmts(body);
                self.cur = prev;
            }
            StmtKind::ClassDef {
                name,
                bases,
                body,
                decorator_list,
                ..
            } => {
                for d in decorator_list {
                    self.expr(d);
                }
                for b in bases {
                    self.expr(b);
                }
                self.bind(name);
                let prev = self.enter(Kind::Class, false);
                self.stmts(body);
                self.cur = prev;
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    self.expr(v);
                }
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.expr(test);
                self.stmts(body);
                for (t, b) in elif_clauses {
                    self.expr(t);
                    self.stmts(b);
                }
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.expr(test);
                self.stmts(body);
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                self.expr(iter);
                self.target(target);
                self.stmts(body);
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::ImportSideEffect(_) => {}
            StmtKind::Import { names } | StmtKind::ImportFrom { names, .. } => {
                let from = matches!(&s.kind, StmtKind::ImportFrom { .. });
                if let StmtKind::ImportFrom { module, .. } = &s.kind {
                    for part in module.split('.') {
                        self.ident(part);
                    }
                }
                for a in names {
                    for part in a.name.split('.') {
                        self.ident(part);
                    }
                    // `symtable_visit_alias`: the `as` name, else the first dotted component (`import a.b` binds
                    // `a`); `from m import *` binds nothing it can name
                    let bound = match &a.alias {
                        Some(al) => al.as_str(),
                        None if from => a.name.as_str(),
                        None if fault("bindings_import_binds_dotted") => a.name.as_str(),
                        None => a.name.split('.').next().unwrap_or(""),
                    };
                    if bound != "*" && !bound.is_empty() {
                        self.bind(bound);
                    }
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                self.stmts(body);
                for h in handlers {
                    if let Some(t) = &h.exc_type {
                        self.expr(t);
                    }
                    if let Some(n) = &h.name {
                        self.bind(n);
                    }
                    self.stmts(&h.body);
                }
                if let Some(b) = else_body {
                    self.stmts(b);
                }
                if let Some(b) = finally_body {
                    self.stmts(b);
                }
            }
            StmtKind::Raise(e, c) => {
                if let Some(e) = e {
                    self.expr(e);
                }
                if let Some(c) = c {
                    self.expr(c);
                }
            }
            StmtKind::Assert { test, msg } => {
                self.expr(test);
                if let Some(m) = msg {
                    self.expr(m);
                }
            }
            StmtKind::Global(ns) => {
                for n in ns {
                    self.flags(n).global = true;
                }
            }
            StmtKind::Nonlocal(ns) => {
                for n in ns {
                    self.flags(n).nonlocal = true;
                }
            }
            StmtKind::Del(ts) => {
                for t in ts {
                    self.target(t);
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    self.expr(&it.context_expr);
                    if let Some(v) = &it.optional_var {
                        self.target(v);
                    }
                }
                self.stmts(body);
            }
            StmtKind::Match { subject, cases } => {
                self.expr(subject);
                for c in cases {
                    self.pattern(&c.pattern);
                    if let Some(g) = &c.guard {
                        self.expr(g);
                    }
                    self.stmts(&c.body);
                }
            }
        }
    }

    fn pattern(&mut self, p: &Pattern) {
        match p {
            Pattern::Wildcard | Pattern::Star(None) => {}
            Pattern::Capture(n) | Pattern::Star(Some(n)) => self.bind(n),
            Pattern::Literal(e) | Pattern::Value(e) => self.expr(e),
            Pattern::Class { cls, args } => {
                // `case m.Q(...)`: a load of `m`, then attribute reads (`symtable_visit_pattern` MatchClass: the
                // class expression is a Load)
                let mut parts = cls.split('.');
                if let Some(first) = parts.next() {
                    self.use_(first);
                    let rest: Vec<&str> = parts.collect();
                    for r in &rest {
                        self.ident(r);
                    }
                    if first == "math" {
                        if let Some(a) = rest.first() {
                            self.inv.math_attrs.insert((*a).to_string());
                        }
                    }
                }
                for a in args {
                    self.pattern(a);
                }
            }
            Pattern::Keyword { pattern, .. } => self.pattern(pattern),
            Pattern::Sequence(ps) | Pattern::Or(ps) => {
                for q in ps {
                    self.pattern(q);
                }
            }
            Pattern::Mapping(items) => {
                for (k, v) in items {
                    self.expr(k);
                    self.pattern(v);
                }
            }
            Pattern::As { pattern, name } => {
                self.pattern(pattern);
                self.bind(name);
            }
        }
    }

    /// A Store / Del target.
    fn target(&mut self, t: &Expr) {
        match &t.kind {
            ExprKind::Name(n) => self.bind(n),
            ExprKind::Tuple(xs) | ExprKind::List(xs) => {
                for x in xs {
                    self.target(x);
                }
            }
            ExprKind::Starred(x) => self.target(x),
            // an attribute / subscript target loads its object (and index)
            _ => self.expr(t),
        }
    }

    fn comprehension(&mut self, generators: &[Comprehension], elts: &[&Expr]) {
        let inner_first = fault("bindings_comp_first_iter_inner");
        if let Some(first) = generators.first() {
            if !inner_first {
                self.expr(&first.iter); // `symtable_handle_comprehension`: evaluated in the enclosing block
            }
        }
        let prev = self.enter(Kind::Function, true);
        for (i, g) in generators.iter().enumerate() {
            if i > 0 || inner_first {
                self.expr(&g.iter);
            }
            self.target(&g.target);
            for c in &g.ifs {
                self.expr(c);
            }
        }
        for e in elts {
            self.expr(e);
        }
        self.cur = prev;
    }

    /// `symtable_extend_namedexpr_scope`: the target binds in the nearest non-comprehension block; the
    /// comprehension blocks in between see it as nonlocal (a function) or global (the module).
    fn namedexpr(&mut self, n: &str) {
        if !self.blocks[self.cur].comprehension || fault("bindings_walrus_binds_in_comprehension") {
            self.bind(n);
            return;
        }
        let mut chain = vec![self.cur];
        let mut b = self.blocks[self.cur].parent;
        while let Some(id) = b {
            if !self.blocks[id].comprehension {
                break;
            }
            chain.push(id);
            b = self.blocks[id].parent;
        }
        let target = b.unwrap_or(0);
        // the module block, or a function block that declares the name `global`: the comprehension blocks then
        // read it as a global too (`symtable_extend_namedexpr_scope`: `DEF_GLOBAL` on the target block's symbol)
        let module = self.blocks[target].kind == Kind::Module
            || self.blocks[target]
                .names
                .get(n)
                .is_some_and(|f| f.global && !fault("bindings_walrus_global_ignored"));
        let saved = self.cur;
        for id in chain {
            self.cur = id;
            let f = self.flags(n);
            if module {
                f.global = true;
            } else {
                f.nonlocal = true;
            }
        }
        self.cur = target;
        self.bind(n);
        self.cur = saved;
    }

    fn expr(&mut self, e: &Expr) {
        match &e.kind {
            ExprKind::IntLiteral(_)
            | ExprKind::BigIntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::ImagLiteral(_)
            | ExprKind::StringLiteral(_)
            | ExprKind::BytesLiteral(_)
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral => {}
            ExprKind::FString { parts } => {
                for p in parts {
                    if let FStringPart::Expr(x) = p {
                        self.expr(x);
                    }
                }
            }
            ExprKind::Name(n) => {
                // A synthesised runtime-helper reference (`runtime_ref`: the parser's f-string conversions and
                // format specs) is not a Python name: CPython lowers the conversion / format to bytecode
                // (`codegen_formatted_value`: `CONVERT_VALUE`, `FORMAT_SIMPLE` / `FORMAT_WITH_SPEC`) and
                // `symtable_visit_expr` (`FormattedValue_kind`) records no name for it. Its arguments are ordinary
                // expressions, traversed by the enclosing `Call` arm.
                if runtime_ref_helper(n).is_none() || fault("bindings_runtime_ref_recorded") {
                    self.use_(n)
                }
            }
            ExprKind::BinOp { left, right, .. } => {
                self.expr(left);
                self.expr(right);
            }
            ExprKind::UnaryOp { operand, .. } => self.expr(operand),
            ExprKind::Compare { left, comparisons } => {
                self.expr(left);
                for (_, c) in comparisons {
                    self.expr(c);
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                self.expr(func);
                for a in args {
                    self.expr(a);
                }
                for k in kwargs {
                    if let Some(n) = &k.name {
                        self.ident(n);
                    }
                    self.expr(&k.value);
                }
            }
            ExprKind::Attribute { value, attr, .. } => {
                self.ident(attr);
                if let ExprKind::Name(m) = &value.kind {
                    if m == "math" && !fault("bindings_math_attr_dropped") {
                        self.inv.math_attrs.insert(attr.clone());
                    }
                }
                self.expr(value);
            }
            ExprKind::Subscript { value, index, .. } => {
                self.expr(value);
                self.expr(index);
            }
            ExprKind::Slice { lower, upper, step } => {
                for x in [lower, upper, step].into_iter().flatten() {
                    self.expr(x);
                }
            }
            ExprKind::List(xs) | ExprKind::Tuple(xs) | ExprKind::Set(xs) => {
                for x in xs {
                    self.expr(x);
                }
            }
            ExprKind::Dict { items } => {
                for it in items {
                    match it {
                        DictItem::KeyValue { key, value } => {
                            self.expr(key);
                            self.expr(value);
                        }
                        DictItem::Spread(x) => self.expr(x),
                    }
                }
            }
            ExprKind::ListComp { elt, generators }
            | ExprKind::SetComp { elt, generators }
            | ExprKind::GeneratorExp { elt, generators } => self.comprehension(generators, &[elt]),
            ExprKind::DictComp {
                key,
                value,
                generators,
            } => self.comprehension(generators, &[key, value]),
            ExprKind::Lambda { params, body } => {
                let inner = fault("bindings_defaults_inner");
                if !inner {
                    for p in params {
                        if let Some(d) = &p.default {
                            self.expr(d);
                        }
                    }
                }
                let prev = self.enter(Kind::Function, false);
                self.params(params);
                if inner {
                    for p in params {
                        if let Some(d) = &p.default {
                            self.expr(d);
                        }
                    }
                }
                self.expr(body);
                self.cur = prev;
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.expr(test);
                self.expr(body);
                self.expr(else_body);
            }
            ExprKind::Starred(x) | ExprKind::Await(x) | ExprKind::YieldFrom(x) => self.expr(x),
            ExprKind::Yield(x) => {
                if let Some(x) = x {
                    self.expr(x);
                }
            }
            ExprKind::NamedExpr { target, value } => {
                self.expr(value);
                match &target.kind {
                    ExprKind::Name(n) => self.namedexpr(n),
                    _ => self.target(target),
                }
            }
        }
    }

    /// `analyze_name` for every non-module block: the names it reads that resolve to a global.
    fn resolve(&mut self) {
        let mut out: HashSet<String> = HashSet::new();
        for id in 1..self.blocks.len() {
            let blk = &self.blocks[id];
            for (n, f) in &blk.names {
                if !f.used {
                    continue;
                }
                if f.global && !fault("bindings_global_decl_ignored") {
                    out.insert(n.clone());
                    continue;
                }
                if f.nonlocal {
                    continue;
                }
                if f.bound {
                    if blk.kind == Kind::Class && !fault("bindings_class_local_dropped") {
                        // `LOAD_NAME` in a class body falls through to the globals / builtins while the class dict
                        // does not hold the name yet (superset)
                        out.insert(n.clone());
                    }
                    continue;
                }
                if self.global_from(blk.parent, n) {
                    out.insert(n.clone());
                }
            }
        }
        self.inv.globals.extend(out);
    }

    /// Does an unbound read of `n` in a block whose parent is `parent` resolve to a global? Enclosing FUNCTION
    /// blocks that bind it (or declare it nonlocal) make it free; class blocks are skipped; a `global` declaration
    /// in an enclosing function makes it global.
    fn global_from(&self, mut parent: Option<usize>, n: &str) -> bool {
        while let Some(id) = parent {
            let blk = &self.blocks[id];
            if blk.kind == Kind::Module {
                return true;
            }
            if blk.kind == Kind::Function
                || (blk.kind == Kind::Class && fault("bindings_class_encloses"))
            {
                if let Some(f) = blk.names.get(n) {
                    if f.global && !fault("bindings_enclosing_global_ignored") {
                        return true;
                    }
                    if f.bound || f.nonlocal {
                        return false;
                    }
                }
            }
            parent = blk.parent;
        }
        true
    }
}

/// The section payload: UTF-8 lines, then the exact source bytes.
/// ```text
/// pyths.bindings v2
/// digest <sha256 hex>  (of every OTHER byte of the payload: the format line, the lines below, the source)
/// nonascii 0|1
/// global <name>        (sorted, one per line)
/// math <attr>          (sorted, one per line)
/// source <byte length>
/// <the source bytes, exactly>
/// ```
/// The digest makes the record one unit: the runtime recomputes it and refuses a record any line of which was
/// deleted, substituted or reordered after this writer produced it.
pub fn payload(inv: &Inventory, source: &str) -> Vec<u8> {
    let mut s = String::new();
    s.push_str(if inv.nonascii {
        "nonascii 1\n"
    } else {
        "nonascii 0\n"
    });
    for g in &inv.globals {
        s.push_str("global ");
        s.push_str(g);
        s.push('\n');
    }
    for a in &inv.math_attrs {
        s.push_str("math ");
        s.push_str(a);
        s.push('\n');
    }
    s.push_str(&format!("source {}\n", source.len()));
    let mut rest = s.into_bytes();
    rest.extend_from_slice(source.as_bytes());
    let mut signed = Vec::with_capacity(BINDINGS_FORMAT.len() + 1 + rest.len());
    signed.extend_from_slice(BINDINGS_FORMAT.as_bytes());
    signed.push(b'\n');
    signed.extend_from_slice(&rest);
    let digest = crate::crm::sha256::hex(&signed);
    let mut out = Vec::with_capacity(signed.len() + 72);
    out.extend_from_slice(BINDINGS_FORMAT.as_bytes());
    out.push(b'\n');
    out.extend_from_slice(b"digest ");
    out.extend_from_slice(digest.as_bytes());
    out.push(b'\n');
    out.extend_from_slice(&rest);
    out
}

fn push_leb128_u32(mut v: u32, out: &mut Vec<u8>) {
    loop {
        let byte = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(byte);
            return;
        }
        out.push(byte | 0x80);
    }
}

/// One encoded custom section `pyths.bindings` (id 0 + size + name + payload).
pub fn section(module: &Module, source: &str) -> Vec<u8> {
    let name = BINDINGS_SECTION_NAME.as_bytes();
    let body = payload(&inventory(module), source);
    let mut inner = Vec::with_capacity(name.len() + body.len() + 5);
    push_leb128_u32(name.len() as u32, &mut inner);
    inner.extend_from_slice(name);
    inner.extend_from_slice(&body);
    let mut out = Vec::with_capacity(inner.len() + 6);
    out.push(0u8);
    push_leb128_u32(inner.len() as u32, &mut out);
    out.extend_from_slice(&inner);
    out
}

/// Append the section to a module (the compiler's ONE writer of it; every `.wasm` the CLI writes goes through
/// here).
pub fn append_section(bytes: &mut Vec<u8>, module: &Module, source: &str) {
    if fault("bindings_section_drops_globals") {
        // control: the module's record lists no global (the query, `payload`, still does)
        let mut inv = inventory(module);
        inv.globals.clear();
        let name = BINDINGS_SECTION_NAME.as_bytes();
        let body = payload(&inv, source);
        let mut inner = Vec::new();
        push_leb128_u32(name.len() as u32, &mut inner);
        inner.extend_from_slice(name);
        inner.extend_from_slice(&body);
        bytes.push(0u8);
        push_leb128_u32(inner.len() as u32, bytes);
        bytes.extend_from_slice(&inner);
        return;
    }
    bytes.extend_from_slice(&section(module, source));
}

#[cfg(test)]
mod tests {
    use super::*;
    use pyths_syntax::span::Span;

    fn sp() -> Span {
        Span::new(0, 0)
    }

    // (pyths_parser is not a dependency of this crate: the CLI tests and the Python differential parse real
    // sources; these rows pin the resolution rules on hand-built ASTs.)
    fn name(n: &str) -> Expr {
        Expr::name(n, sp())
    }

    fn func(name_: &str, params: Vec<&str>, body: Vec<Stmt>) -> Stmt {
        Stmt {
            kind: StmtKind::FuncDef {
                name: name_.into(),
                params: params
                    .into_iter()
                    .map(|p| Param {
                        name: p.into(),
                        annotation: None,
                        default: None,
                        is_args: false,
                        is_kwargs: false,
                        kw_only: false,
                        pos_only: false,
                        span: sp(),
                    })
                    .collect(),
                body,
                decorator_list: vec![],
                return_type: None,
                is_async: false,
                source_name: None,
            },
            span: sp(),
        }
    }

    fn ret(e: Expr) -> Stmt {
        Stmt {
            kind: StmtKind::Return(Some(e)),
            span: sp(),
        }
    }

    fn module(body: Vec<Stmt>) -> Module {
        Module { body, span: sp() }
    }

    #[test]
    fn test_bindings_a_parameter_is_local_and_an_unbound_read_is_global() {
        let m = module(vec![func(
            "k",
            vec!["x"],
            vec![ret(Expr::new(
                ExprKind::Call {
                    func: Box::new(name("round")),
                    args: vec![name("x")],
                    kwargs: vec![],
                    optional: false,
                },
                sp(),
            ))],
        )]);
        let i = inventory(&m);
        assert_eq!(
            i.globals.iter().cloned().collect::<Vec<_>>(),
            vec!["round".to_string()]
        );
    }

    #[test]
    fn test_bindings_a_module_level_read_is_not_a_kernel_read() {
        let m = module(vec![Stmt {
            kind: StmtKind::Expr(name("len")),
            span: sp(),
        }]);
        assert!(inventory(&m).globals.is_empty());
    }

    #[test]
    fn test_bindings_math_attribute_and_payload_shape() {
        let m = module(vec![func(
            "k",
            vec!["x"],
            vec![ret(Expr::new(
                ExprKind::Attribute {
                    value: Box::new(name("math")),
                    attr: "exp".into(),
                    optional: false,
                },
                sp(),
            ))],
        )]);
        let i = inventory(&m);
        assert!(i.globals.contains("math"));
        assert!(i.math_attrs.contains("exp"));
        let p = String::from_utf8(payload(&i, "src")).unwrap();
        // the digest is the SHA-256 of the record without its digest line (computed independently, CPython
        // `hashlib.sha256`)
        assert_eq!(
            p,
            "pyths.bindings v2\ndigest c669b9a7c4553c3e5c71d50cceb6058011c4f5a293b9e72fe3c3116b39f0ffdb\nnonascii 0\nglobal math\nmath exp\nsource 3\nsrc"
        );
    }

    fn rt_call(helper: &str, args: Vec<Expr>) -> Expr {
        Expr::new(
            ExprKind::Call {
                func: Box::new(name(&runtime_ref(helper))),
                args,
                kwargs: vec![],
                optional: false,
            },
            sp(),
        )
    }

    #[test]
    fn test_bindings_runtime_ref_is_not_a_read_but_its_arguments_are() {
        // f"{len(s)!s}" as the parser lowers it: `$rt:pyStr(len(s))`
        let call_len = Expr::new(
            ExprKind::Call {
                func: Box::new(name("len")),
                args: vec![name("s")],
                kwargs: vec![],
                optional: false,
            },
            sp(),
        );
        for helper in [
            "pyStr",
            "pyRepr",
            "pyAscii",
            "pyFormatSpec",
            "pyFixed",
            "pyFormatDynamic",
        ] {
            let m = module(vec![func(
                "k",
                vec!["s"],
                vec![ret(rt_call(helper, vec![call_len.clone()]))],
            )]);
            let g = inventory(&m).globals;
            assert!(
                g.iter().all(|n| runtime_ref_helper(n).is_none()),
                "{helper}: {g:?}"
            );
            assert!(g.contains("len"), "{helper}: {g:?}");
        }
    }
}
