//! A.4 A4-F (spec `specs/22-10-26-lib-a4-string-subset`, plan F.2; requirements R-A4-40..R-A4-42, R-A4-51, R-A4-57):
//! the FORMATTING lowerings of the emitter (a `#[path]` child of `emit.rs`, like `str_lower.rs`).
//!
//! A formatting form (`str(x)`, `repr(x)`, an f-string, `format(x, 'spec')`, `'template'.format(args)`, read by the
//! ONE syntactic reader `pyths_hir::...::fmt_admit::form_of`, the admission's) is a list of PIECES: literal runs (the
//! pooled data bytes, finished as `DataBytes`), `str` values (their views, unchanged), and CODEC pieces -- one
//! `num_format` request each (a 32-byte record in the heap: the value, its kind and the packed spec of THE grammar
//! `pyths_numtext::spec`), measured, written into an `OutBuf` of that size, finished from its own bytes. The pieces
//! are concatenated left to right (each step one `OutBuf`, finished from its own bytes, R-A4-51). The codec is the
//! spliced `num` unit of the #534 blob (the placeholder import `pythscribe:crm.num_format`, decision Q2). No new
//! `StrView` constructor: every view comes from `emit_str_finish` or the sealed local / operand paths.

use pyths_hir::wasm_analysis::str_subset::fmt_admit::{self, Form, Part, SpecSrc, TPart};
use pyths_numtext::spec::{Kind, Spec};
use pyths_syntax::ast::{Expr, ExprKind};
use wasm_encoder::Instruction;

use super::{FuncContext, Function, WasmEmitter};
use crate::str_view::{
    emit_str_finish, emit_str_local_get, mem, FinishSrc, OutBuf, StrLocal, StrView, VIEW_LEN,
    VIEW_PTR,
};
use crate::types::WasmType;

/// The placeholder-import key of the codec entry `num_<entry>` in `import_indices`.
pub(crate) fn num_key(entry: &str) -> String {
    format!("num:{entry}")
}

/// One piece of a formatting form.
enum Piece<'e> {
    /// literal text (its pooled bytes)
    Data(String),
    /// a `str` value, copied as is
    Str(&'e Expr),
    /// MU3: `repr(s)` / `{s!r}` of a `str` value
    ReprStr(&'e Expr),
    /// one codec request
    Codec {
        value: &'e Expr,
        kind: Kind,
        conv: bool,
        spec: Spec,
    },
}

/// The literals of a VALUE position, for the per-invocation hoisting set (`str_lower::value_literals`): a format
/// helper's spec operand (`$rt:pyFormatSpec(e, {..})`, `$rt:pyFixed(e, N)`, `$rt:pyFormatDynamic(e, ..)`) and a
/// `'template'.format(..)` receiver are not values (the lowering reads them at compile time), so they are skipped.
pub(crate) fn walk_value_literals(e: &Expr, f: &mut dyn FnMut(&str)) {
    if let ExprKind::StringLiteral(s) = &e.kind {
        f(s);
        return;
    }
    if let ExprKind::Call { func, args, .. } = &e.kind {
        if let ExprKind::Name(n) = &func.kind {
            if matches!(
                pyths_syntax::ast::runtime_ref_helper(n),
                Some("pyFixed" | "pyFormatSpec" | "pyFormatDynamic")
            ) {
                if let Some(x) = args.first() {
                    walk_value_literals(x, f);
                }
                return;
            }
        }
        if let ExprKind::Attribute { value, attr, .. } = &func.kind {
            if attr == "format" && matches!(value.kind, ExprKind::StringLiteral(_)) {
                for a in args {
                    walk_value_literals(a, f);
                }
                return;
            }
            // MU3: a constant `translate` table is data, never a value (`str_binder::trans_table`)
            if attr == "translate" {
                walk_value_literals(value, f);
                return;
            }
        }
    }
    pyths_syntax::walk::for_each_child_expr(e, &mut |c| walk_value_literals(c, f));
}

/// Is `e` syntactically a `str` that formats to itself (no codec needed)? A conservative reading: anything else
/// takes the codec (an unused codec import is spliced, never a wrong value).
fn syn_str(e: &Expr, str_params: &[&str]) -> bool {
    match &e.kind {
        ExprKind::StringLiteral(_) | ExprKind::FString { .. } => true,
        ExprKind::Name(n) => str_params.contains(&n.as_str()),
        _ => false,
    }
}

/// Does a function body hold a formatting form that needs the codec (R-A4-57: the codec is spliced only then)?
pub(crate) fn body_needs_codec(body: &[pyths_syntax::ast::Stmt], str_params: &[&str]) -> bool {
    let mut need = false;
    pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
        let Some(form) = fmt_admit::form_of(e) else {
            return;
        };
        // a str value formats without the codec: as itself, or through `__s_repr` (MU3)
        let plain = |v: &Expr, conv: Option<char>, spec: &SpecSrc| {
            matches!(conv, None | Some('s') | Some('r'))
                && matches!(spec, SpecSrc::None)
                && syn_str(v, str_params)
        };
        need |= match &form {
            Form::FString(parts) => parts.iter().any(|p| match p {
                Part::Field(fd) => !plain(fd.value, fd.conv, &fd.spec),
                Part::Lit(_) => false,
            }),
            Form::Builtin(_, x, spec) => !plain(x, None, spec),
            Form::Template(Ok(parts), args) => parts.iter().any(|p| match p {
                TPart::Field { index, conv, spec } => args.get(*index).is_none_or(|v| {
                    !plain(
                        v,
                        *conv,
                        &if spec.is_empty() {
                            SpecSrc::None
                        } else {
                            SpecSrc::Text(spec.clone())
                        },
                    )
                }),
                TPart::Lit(_) => false,
            }),
            Form::Template(Err(_), _) => false,
        };
    });
    need
}

/// Every literal run of every `'template'.format(..)` in `body` (the pool must hold their bytes).
pub(crate) fn template_runs(body: &[pyths_syntax::ast::Stmt]) -> Vec<String> {
    let mut out = vec![];
    pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
        if let Some(Form::Template(Ok(parts), _)) = fmt_admit::form_of(e) {
            for p in parts {
                if let TPart::Lit(s) = p {
                    out.push(s);
                }
            }
        }
    });
    out
}

impl WasmEmitter {
    /// Is `e` a formatting form this str kernel lowers (a `str` / `repr` / `format` callee that is the builtin:
    /// not a user def, not a local)?
    pub(super) fn is_format_expr(&self, e: &Expr, ctx: &FuncContext) -> bool {
        match fmt_admit::form_of(e) {
            Some(Form::Builtin(n, ..)) => {
                !self.user_def_names.contains(n) && ctx.get_local(n).is_none()
            }
            Some(_) => true,
            None => false,
        }
    }

    /// The codec kind of a formatted operand, from the WASM type the lowering computes it in (the source of truth
    /// for the value the kernel holds).
    fn fmt_kind(&self, value: &Expr, ctx: &FuncContext) -> Option<Kind> {
        if matches!(value.kind, ExprKind::NoneLiteral) {
            return Some(Kind::NoneK);
        }
        Some(match self.expr_type(value, ctx) {
            WasmType::I64 => Kind::Int,
            WasmType::F64 => Kind::Float,
            WasmType::I32 => Kind::Bool,
            WasmType::Ptr => Kind::Str,
            _ => return None,
        })
    }

    /// One field `{value[!conv][:spec]}` as a piece (`Err`: an internal compiler error, the admission refuses it).
    fn field_piece<'e>(
        &self,
        value: &'e Expr,
        conv: Option<char>,
        spec: &SpecSrc,
        ctx: &FuncContext,
    ) -> Result<Piece<'e>, String> {
        let kind = self
            .fmt_kind(value, ctx)
            .ok_or("a formatted value of a type the codec does not format")?;
        let (conv, after) = match (conv, kind) {
            (None, k) => (false, k),
            (Some('s'), Kind::Str) => (false, Kind::Str),
            (Some('s' | 'r'), k) if k != Kind::Str => (true, Kind::Str),
            (Some('r'), Kind::Str) if matches!(spec, SpecSrc::None) => {
                return Ok(Piece::ReprStr(value))
            }
            _ => return Err("a conversion the admission refuses (a spec on `!r`, `!a`)".into()),
        };
        let spec = match spec {
            SpecSrc::None => Spec::default(),
            SpecSrc::Text(t) => {
                let numeric = matches!(after, Kind::Int | Kind::Float | Kind::Bool);
                let sp = Spec::parse(t, numeric).map_err(|r| format!("the spec {t:?}: {r:?}"))?;
                sp.check(after)
                    .map_err(|r| format!("the spec {t:?} for {after:?}: {r:?}"))?;
                sp
            }
            _ => return Err("a computed / unparseable format spec".into()),
        };
        if kind == Kind::Str && spec == Spec::default() {
            return Ok(Piece::Str(value));
        }
        Ok(Piece::Codec {
            value,
            kind,
            conv,
            spec,
        })
    }

    fn pieces_of<'e>(&self, form: &Form<'e>, ctx: &FuncContext) -> Result<Vec<Piece<'e>>, String> {
        let mut out = vec![];
        match form {
            Form::FString(parts) => {
                for p in parts {
                    match p {
                        Part::Lit(s) => out.push(Piece::Data(s.clone())),
                        Part::Field(fd) => {
                            out.push(self.field_piece(fd.value, fd.conv, &fd.spec, ctx)?)
                        }
                    }
                }
            }
            Form::Builtin(n, x, spec) => {
                let conv = match *n {
                    "repr" => Some('r'),
                    "str" => Some('s'),
                    _ => None,
                };
                out.push(self.field_piece(x, conv, spec, ctx)?);
            }
            Form::Template(Ok(parts), args) => {
                fmt_admit::template_in_order(parts, args.len())?;
                for p in parts {
                    match p {
                        TPart::Lit(s) => out.push(Piece::Data(s.clone())),
                        TPart::Field { index, conv, spec } => {
                            let s = if spec.is_empty() {
                                SpecSrc::None
                            } else {
                                SpecSrc::Text(spec.clone())
                            };
                            out.push(self.field_piece(&args[*index], *conv, &s, ctx)?);
                        }
                    }
                }
            }
            Form::Template(Err(w), _) => return Err(w.clone()),
        }
        Ok(out)
    }

    /// THE formatting lowering (the dispatch arm of `emit_str_operand`): `None` = `e` is not a formatting form.
    pub(super) fn try_emit_format(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<Option<StrView>> {
        if !self.is_format_expr(e, ctx) {
            return None;
        }
        let form = fmt_admit::form_of(e)?;
        let pieces = match self.pieces_of(&form, ctx) {
            Ok(p) => p,
            Err(w) => {
                self.ice_str(&format!("a formatting form ({w})"), func);
                return Some(None);
            }
        };
        Some(self.emit_pieces(&pieces, ctx, func))
    }

    /// The pieces, concatenated left to right into one finished view.
    fn emit_pieces(
        &self,
        pieces: &[Piece<'_>],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        if let [p] = pieces {
            // one piece: its own view (no copy)
            return self.emit_piece(p, ctx, func);
        }
        let d = ctx.str_depth;
        let (t, _) = self.fmt_scratch(ctx, d, func)?;
        if pieces.is_empty() {
            // f'': the empty string (R-A4-6: len 0, its ptr never read)
            return Some(emit_str_finish(
                &env,
                FinishSrc::DataBytes { ptr: 0, len: 0 },
                "format",
                func,
            ));
        }
        ctx.str_depth = d + 1;
        let mut first = true;
        for p in pieces {
            let v = self.emit_piece(p, ctx, func);
            let Some(v) = v else {
                ctx.str_depth = d;
                return None;
            };
            if first {
                v.store_local(&env, t[0], func);
                first = false;
                continue;
            }
            v.store_local(&env, t[1], func);
            let acc = self.concat_view_locals(t, func);
            acc.store_local(&env, t[0], func);
        }
        ctx.str_depth = d;
        Some(emit_str_local_get(&env, &StrLocal { idx: t[0] }, func))
    }

    fn fmt_scratch(
        &self,
        ctx: &FuncContext,
        d: usize,
        func: &mut Function,
    ) -> Option<([u32; 8], [u32; 2])> {
        // the formatting pieces use the first 8 / 2 slots of the ONE per-depth str scratch (A4-O widened it to
        // 12 / 4 for the structural lowerings; `str_lower::sv_at` is the authority on its shape)
        match (ctx.sv.get(d), ctx.sv64.get(d)) {
            (Some(a), Some(b)) => Some((
                a[..8]
                    .try_into()
                    .expect("the str scratch has >= 8 i32 slots"),
                b[..2]
                    .try_into()
                    .expect("the str scratch has >= 2 i64 slots"),
            )),
            _ => {
                self.ice_str(
                    "a formatting form nested past the pre-sized str scratch",
                    func,
                );
                None
            }
        }
    }

    /// `t[0] + t[1]` (two views in locals): ONE OutBuf of the summed length, both runs copied, finished from its
    /// own bytes (R-A4-51).
    fn concat_view_locals(&self, t: [u32; 8], func: &mut Function) -> StrView {
        let env = self.str_env();
        for (view, slot, off) in [
            (t[0], t[2], VIEW_LEN),
            (t[1], t[3], VIEW_LEN),
            (t[0], t[6], VIEW_PTR),
            (t[1], t[7], VIEW_PTR),
        ] {
            func.instruction(&Instruction::LocalGet(view));
            func.instruction(&Instruction::I32Load(mem(off, 2)));
            func.instruction(&Instruction::LocalSet(slot));
        }
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::LocalGet(t[3]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[4]));
        let buf = OutBuf::alloc(&env, t[4], t[5], func);
        // the two operands' bytes through the string helpers' ONE copy (`__s_copy`)
        let cp = self.str_helper(super::str_ops::H::Copy);
        buf.write_with(func, |func, q| {
            for (off, src, n) in [(None, t[6], t[2]), (Some(t[2]), t[7], t[3])] {
                func.instruction(&Instruction::LocalGet(q));
                if let Some(o) = off {
                    func.instruction(&Instruction::LocalGet(o));
                    func.instruction(&Instruction::I32Add);
                }
                func.instruction(&Instruction::LocalGet(src));
                func.instruction(&Instruction::LocalGet(n));
                func.instruction(&Instruction::Call(cp));
            }
        });
        emit_str_finish(&env, FinishSrc::OutBuf(buf), "format", func)
    }

    fn emit_piece(
        &self,
        p: &Piece<'_>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        match p {
            Piece::Data(s) => {
                let Some(&off) = self.string_dedup.get(s.as_str()) else {
                    self.ice_str("a format literal run missing from the data section", func);
                    return None;
                };
                Some(emit_str_finish(
                    &env,
                    FinishSrc::DataBytes {
                        ptr: off + 4,
                        len: s.len() as u32,
                    },
                    "format",
                    func,
                ))
            }
            Piece::Str(e) => self.emit_str_operand(e, ctx, func),
            Piece::ReprStr(e) => {
                let d = ctx.str_depth;
                let (t, l) = self.fmt_scratch(ctx, d, func)?;
                ctx.str_depth = d + 1;
                let v = self.emit_str_operand(e, ctx, func);
                ctx.str_depth = d;
                v?.store_local(&env, t[0], func);
                Some(self.emit_ucd_repr(t[0], t[1], t[2], t[3], l[0], func))
            }
            Piece::Codec {
                value,
                kind,
                conv,
                spec,
            } => self.emit_codec_piece(value, *kind, *conv, spec, ctx, func),
        }
    }

    /// One `num_format` request: the record built in the heap, measured, an OutBuf of that size written, finished.
    fn emit_codec_piece(
        &self,
        value: &Expr,
        kind: Kind,
        conv: bool,
        spec: &Spec,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        let Some(&num) = self.import_indices.get(&num_key("format")) else {
            self.ice_str(
                "a codec piece in a module without the `num_format` placeholder",
                func,
            );
            return None;
        };
        let d = ctx.str_depth;
        let (t, _) = self.fmt_scratch(ctx, d, func)?;
        // t0 = the request record (32 bytes)
        func.instruction(&Instruction::I32Const(pyths_numtext::REQ_BYTES as i32));
        func.instruction(&Instruction::Call(env.alloc_idx));
        func.instruction(&Instruction::LocalSet(t[0]));
        ctx.str_depth = d + 1;
        match kind {
            Kind::Int | Kind::Float | Kind::Bool => {
                func.instruction(&Instruction::LocalGet(t[0]));
                self.emit_expr(value, ctx, func);
                match kind {
                    Kind::Int => func.instruction(&Instruction::I64Store(mem(0, 0))),
                    Kind::Float => func.instruction(&Instruction::F64Store(mem(0, 0))),
                    _ => {
                        func.instruction(&Instruction::I64ExtendI32U);
                        func.instruction(&Instruction::I64Store(mem(0, 0)))
                    }
                };
            }
            Kind::Str => {
                let v = self.emit_str_operand(value, ctx, func);
                let Some(v) = v else {
                    ctx.str_depth = d;
                    return None;
                };
                v.store_local(&env, t[1], func);
                for (src, dst) in [(VIEW_PTR, 0u64), (VIEW_LEN, 4u64)] {
                    func.instruction(&Instruction::LocalGet(t[0]));
                    func.instruction(&Instruction::LocalGet(t[1]));
                    func.instruction(&Instruction::I32Load(mem(src, 2)));
                    func.instruction(&Instruction::I32Store(mem(dst, 0)));
                }
            }
            Kind::NoneK => {}
        }
        ctx.str_depth = d;
        let words = spec.pack();
        let kc = (kind as u32) | (u32::from(conv) << 8);
        for (off, w) in std::iter::once((pyths_numtext::REQ_KIND, kc)).chain(
            words
                .iter()
                .enumerate()
                .map(|(k, w)| (pyths_numtext::REQ_SPEC + 4 * k as u32, *w)),
        ) {
            func.instruction(&Instruction::LocalGet(t[0]));
            func.instruction(&Instruction::I32Const(w as i32));
            func.instruction(&Instruction::I32Store(mem(u64::from(off), 0)));
        }
        // measure: n = num_format(req, 0, 0)
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::Call(num));
        func.instruction(&Instruction::LocalSet(t[2]));
        let buf = OutBuf::alloc(&env, t[2], t[3], func);
        // write: num_format(req, buf, n)
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::LocalGet(buf.ptr_local()));
        func.instruction(&Instruction::LocalGet(buf.len_local()));
        func.instruction(&Instruction::Call(num));
        func.instruction(&Instruction::Drop);
        Some(emit_str_finish(
            &env,
            FinishSrc::OutBuf(buf),
            "format",
            func,
        ))
    }
}
