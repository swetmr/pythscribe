//! #493a A3 (M3, C.6/C.7; #519): the in-WASM float `//` and `%` of CPython.
//!
//! Three internal (non-exported) functions of type `(f64, f64) -> f64`, emitted once per module
//! that has a non-frozen float `//` / `%` site:
//!
//! * `fmod(x, y)`: the exact IEEE remainder-toward-zero (C `fmod`), by integer long division on
//!   the significands (the musl algorithm). It is exact for every finite operand pair, so no
//!   host `fmod` import is needed (the §5.1 host-neutral ABI).
//! * `float_floor_div(x, y)`: CPython `float_floor_div` = `_float_div_mod(x, y).floordiv`.
//! * `float_rem(x, y)`: CPython `float_rem`.
//!
//! The zero divisor never reaches them on an admitted path: the cell raises
//! `ZeroDivisionError` first (`WasmEmitter::emit_div_cell`); on the placeholder continuation
//! inside a refused shape they return NaN (`fmod(x, 0) = NaN`).
//!
//! CPython 3.14 `Objects/floatobject.c`:
//!
//! ```c
//! mod = fmod(vx, wx);                    /* float_rem */
//! if (mod) { if ((wx < 0) != (mod < 0)) mod += wx; }
//! else     { mod = copysign(0.0, wx); }
//!
//! mod = fmod(vx, wx);                    /* _float_div_mod */
//! div = (vx - mod) / wx;
//! if (mod) { if ((wx < 0.0) != (mod < 0.0)) { mod += wx; div -= 1.0; } }
//! else     { mod = copysign(0.0, wx); }
//! if (div) { floordiv = floor(div); if (div - floordiv > 0.5) floordiv += 1.0; }
//! else     { floordiv = copysign(0.0, vx / wx); }
//! ```
//!
//! `if (mod)` is true for NaN (C truthiness), i.e. `!(mod == 0.0)`.

// The internal functions go through the emitter's ONE instruction sink (`super::Function`,
// the `#[track_caller]` wrapper), not the raw encoder — the `prod-exec` lint
// (`tests/prod_exec_lint.rs`) caught the raw import as a probe bypass (spec 29-09-26 G1).
use super::Function;
use wasm_encoder::{BlockType, Instruction as I, ValType};

const X: u32 = 0;
const Y: u32 = 1;

fn f(func: &mut Function, ins: &[I]) {
    for i in ins {
        func.instruction(i);
    }
}

/// `fmod(x, y)` (musl `src/math/fmod.c`, transcribed): params x, y; i64 locals
/// ux=2, uy=3, ex=4, ey=5, sx=6, i=7.
pub fn fmod_function() -> Function {
    let (ux, uy, ex, ey, sx, i) = (2u32, 3u32, 4u32, 5u32, 6u32, 7u32);
    let mut func = Function::new(vec![(6, ValType::I64)]);
    let fx = &mut func;
    // 0 * x: the signed zero of x's sign (the exact-multiple result)
    let zero_x = [I::F64Const(0.0), I::LocalGet(X), I::F64Mul, I::Return];
    f(
        fx,
        &[
            I::LocalGet(X),
            I::I64ReinterpretF64,
            I::LocalSet(ux),
            I::LocalGet(Y),
            I::I64ReinterpretF64,
            I::LocalSet(uy),
            I::LocalGet(ux),
            I::I64Const(52),
            I::I64ShrU,
            I::I64Const(0x7ff),
            I::I64And,
            I::LocalSet(ex),
            I::LocalGet(uy),
            I::I64Const(52),
            I::I64ShrU,
            I::I64Const(0x7ff),
            I::I64And,
            I::LocalSet(ey),
            I::LocalGet(ux),
            I::I64Const(63),
            I::I64ShrU,
            I::LocalSet(sx),
            // if (uy<<1 == 0 || isnan(y) || ex == 0x7ff) return (x*y)/(x*y);
            I::LocalGet(uy),
            I::I64Const(1),
            I::I64Shl,
            I::I64Eqz,
            I::LocalGet(Y),
            I::LocalGet(Y),
            I::F64Ne,
            I::I32Or,
            I::LocalGet(ex),
            I::I64Const(0x7ff),
            I::I64Eq,
            I::I32Or,
            I::If(BlockType::Empty),
            I::LocalGet(X),
            I::LocalGet(Y),
            I::F64Mul,
            I::LocalGet(X),
            I::LocalGet(Y),
            I::F64Mul,
            I::F64Div,
            I::Return,
            I::End,
            // if (ux<<1 <= uy<<1) { if (ux<<1 == uy<<1) return 0*x; return x; }
            I::LocalGet(ux),
            I::I64Const(1),
            I::I64Shl,
            I::LocalGet(uy),
            I::I64Const(1),
            I::I64Shl,
            I::I64LeU,
            I::If(BlockType::Empty),
            I::LocalGet(ux),
            I::I64Const(1),
            I::I64Shl,
            I::LocalGet(uy),
            I::I64Const(1),
            I::I64Shl,
            I::I64Eq,
            I::If(BlockType::Empty),
        ],
    );
    f(fx, &zero_x);
    f(fx, &[I::End, I::LocalGet(X), I::Return, I::End]);
    // normalize x and y
    for (u, e) in [(ux, ex), (uy, ey)] {
        f(
            fx,
            &[
                I::LocalGet(e),
                I::I64Eqz,
                I::If(BlockType::Empty),
                // for (i = u<<12; i>>63 == 0; e--, i <<= 1);
                I::LocalGet(u),
                I::I64Const(12),
                I::I64Shl,
                I::LocalSet(i),
                I::Block(BlockType::Empty),
                I::Loop(BlockType::Empty),
                I::LocalGet(i),
                I::I64Const(63),
                I::I64ShrU,
                I::I64Eqz,
                I::I32Eqz,
                I::BrIf(1),
                I::LocalGet(e),
                I::I64Const(1),
                I::I64Sub,
                I::LocalSet(e),
                I::LocalGet(i),
                I::I64Const(1),
                I::I64Shl,
                I::LocalSet(i),
                I::Br(0),
                I::End,
                I::End,
                // u <<= -e + 1;
                I::LocalGet(u),
                I::I64Const(1),
                I::LocalGet(e),
                I::I64Sub,
                I::I64Shl,
                I::LocalSet(u),
                I::Else,
                // u &= -1ULL >> 12; u |= 1ULL << 52;
                I::LocalGet(u),
                I::I64Const(-1i64),
                I::I64Const(12),
                I::I64ShrU,
                I::I64And,
                I::I64Const(1i64 << 52),
                I::I64Or,
                I::LocalSet(u),
                I::End,
            ],
        );
    }
    // x mod y: for (; ex > ey; ex--) { i = ux - uy; if (i>>63 == 0) { if (!i) return 0*x; ux = i; } ux <<= 1; }
    f(
        fx,
        &[
            I::Block(BlockType::Empty),
            I::Loop(BlockType::Empty),
            I::LocalGet(ex),
            I::LocalGet(ey),
            I::I64GtS,
            I::I32Eqz,
            I::BrIf(1),
            I::LocalGet(ux),
            I::LocalGet(uy),
            I::I64Sub,
            I::LocalSet(i),
            I::LocalGet(i),
            I::I64Const(63),
            I::I64ShrU,
            I::I64Eqz,
            I::If(BlockType::Empty),
            I::LocalGet(i),
            I::I64Eqz,
            I::If(BlockType::Empty),
        ],
    );
    f(fx, &zero_x);
    f(
        fx,
        &[
            I::End,
            I::LocalGet(i),
            I::LocalSet(ux),
            I::End,
            I::LocalGet(ux),
            I::I64Const(1),
            I::I64Shl,
            I::LocalSet(ux),
            I::LocalGet(ex),
            I::I64Const(1),
            I::I64Sub,
            I::LocalSet(ex),
            I::Br(0),
            I::End,
            I::End,
            // i = ux - uy; if (i>>63 == 0) { if (!i) return 0*x; ux = i; }
            I::LocalGet(ux),
            I::LocalGet(uy),
            I::I64Sub,
            I::LocalSet(i),
            I::LocalGet(i),
            I::I64Const(63),
            I::I64ShrU,
            I::I64Eqz,
            I::If(BlockType::Empty),
            I::LocalGet(i),
            I::I64Eqz,
            I::If(BlockType::Empty),
        ],
    );
    f(fx, &zero_x);
    f(
        fx,
        &[
            I::End,
            I::LocalGet(i),
            I::LocalSet(ux),
            I::End,
            // for (; ux>>52 == 0; ux <<= 1, ex--);
            I::Block(BlockType::Empty),
            I::Loop(BlockType::Empty),
            I::LocalGet(ux),
            I::I64Const(52),
            I::I64ShrU,
            I::I64Eqz,
            I::I32Eqz,
            I::BrIf(1),
            I::LocalGet(ux),
            I::I64Const(1),
            I::I64Shl,
            I::LocalSet(ux),
            I::LocalGet(ex),
            I::I64Const(1),
            I::I64Sub,
            I::LocalSet(ex),
            I::Br(0),
            I::End,
            I::End,
            // scale: if (ex > 0) { ux -= 1<<52; ux |= ex<<52; } else { ux >>= -ex + 1; }
            I::LocalGet(ex),
            I::I64Const(0),
            I::I64GtS,
            I::If(BlockType::Empty),
            I::LocalGet(ux),
            I::I64Const(1i64 << 52),
            I::I64Sub,
            I::LocalGet(ex),
            I::I64Const(52),
            I::I64Shl,
            I::I64Or,
            I::LocalSet(ux),
            I::Else,
            I::LocalGet(ux),
            I::I64Const(1),
            I::LocalGet(ex),
            I::I64Sub,
            I::I64ShrU,
            I::LocalSet(ux),
            I::End,
            // ux |= sx << 63
            I::LocalGet(ux),
            I::LocalGet(sx),
            I::I64Const(63),
            I::I64Shl,
            I::I64Or,
            I::F64ReinterpretI64,
            I::End,
        ],
    );
    func
}

/// `!(v == 0.0)`: C's `if (v)` for a double (NaN is true).
fn truthy(v: u32) -> [I<'static>; 4] {
    [I::LocalGet(v), I::F64Const(0.0), I::F64Eq, I::I32Eqz]
}

/// `(y < 0) != (m < 0)`.
fn signs_differ(m: u32) -> [I<'static>; 7] {
    [
        I::LocalGet(Y),
        I::F64Const(0.0),
        I::F64Lt,
        I::LocalGet(m),
        I::F64Const(0.0),
        I::F64Lt,
        I::I32Ne,
    ]
}

/// CPython `float_floor_div(x, y)`: f64 locals mod=2, div=3, fd=4.
pub fn float_floor_div_function(fmod_idx: u32) -> Function {
    let (m, div, fd) = (2u32, 3u32, 4u32);
    let mut func = Function::new(vec![(3, ValType::F64)]);
    let fx = &mut func;
    f(
        fx,
        &[
            I::LocalGet(X),
            I::LocalGet(Y),
            I::Call(fmod_idx),
            I::LocalSet(m),
            // div = (vx - mod) / wx
            I::LocalGet(X),
            I::LocalGet(m),
            I::F64Sub,
            I::LocalGet(Y),
            I::F64Div,
            I::LocalSet(div),
        ],
    );
    // if (mod) { if ((wx < 0) != (mod < 0)) { mod += wx; div -= 1.0; } }  (the else arm only
    // rewrites mod, which floor division does not return)
    f(fx, &truthy(m));
    f(fx, &[I::If(BlockType::Empty)]);
    f(fx, &signs_differ(m));
    f(
        fx,
        &[
            I::If(BlockType::Empty),
            I::LocalGet(m),
            I::LocalGet(Y),
            I::F64Add,
            I::LocalSet(m),
            I::LocalGet(div),
            I::F64Const(1.0),
            I::F64Sub,
            I::LocalSet(div),
            I::End,
            I::End,
        ],
    );
    // if (div) { fd = floor(div); if (div - fd > 0.5) fd += 1.0; } else fd = copysign(0.0, vx / wx);
    f(fx, &truthy(div));
    f(
        fx,
        &[
            I::If(BlockType::Result(ValType::F64)),
            I::LocalGet(div),
            I::F64Floor,
            I::LocalSet(fd),
            I::LocalGet(div),
            I::LocalGet(fd),
            I::F64Sub,
            I::F64Const(0.5),
            I::F64Gt,
            I::If(BlockType::Empty),
            I::LocalGet(fd),
            I::F64Const(1.0),
            I::F64Add,
            I::LocalSet(fd),
            I::End,
            I::LocalGet(fd),
            I::Else,
            I::F64Const(0.0),
            I::LocalGet(X),
            I::LocalGet(Y),
            I::F64Div,
            I::F64Copysign,
            I::End,
            I::End,
        ],
    );
    func
}

/// CPython `float_rem(x, y)`: f64 local mod=2.
pub fn float_rem_function(fmod_idx: u32) -> Function {
    let m = 2u32;
    let mut func = Function::new(vec![(1, ValType::F64)]);
    let fx = &mut func;
    f(
        fx,
        &[
            I::LocalGet(X),
            I::LocalGet(Y),
            I::Call(fmod_idx),
            I::LocalSet(m),
        ],
    );
    f(fx, &truthy(m));
    f(fx, &[I::If(BlockType::Result(ValType::F64))]);
    f(fx, &signs_differ(m));
    f(
        fx,
        &[
            I::If(BlockType::Result(ValType::F64)),
            I::LocalGet(m),
            I::LocalGet(Y),
            I::F64Add,
            I::Else,
            I::LocalGet(m),
            I::End,
            I::Else,
            I::F64Const(0.0),
            I::LocalGet(Y),
            I::F64Copysign,
            I::End,
            I::End,
        ],
    );
    func
}
