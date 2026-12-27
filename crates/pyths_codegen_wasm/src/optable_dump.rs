//! WASM production gate G2 (spec 29-09-26 P2, "derive, don't declare"): the operator-admission
//! table (`opcells::op_cell`) dumped as JSON lines for the domain generator
//! (`tests/differential/wasm_net/domain_gen.py`, via the hidden `pyths op-table` subcommand).
//! This module READS the table; it is not lowering code (`tools/prod_exec/regions.py` excludes it
//! from the region scope for that reason). The generator never re-declares the table.

use crate::opcells::{op_cell, op_symbol, OpSite, Opnd, BINARY_OPS, UNARY_OPS};
/// WASM production gate G2 (spec 29-09-26 P2, "derive, don't declare"): THE table as JSON lines,
/// one row per operator site × operand class(es), each row the verdict `op_cell` gives. The
/// generator (`tests/differential/wasm_net/domain_gen.py`) reads this through the hidden
/// `pyths op-table` subcommand; it never re-declares the table.
pub fn table_json() -> String {
    fn esc(s: &str) -> String {
        s.replace('\\', "\\\\").replace('"', "\\\"")
    }
    fn row(site: OpSite, l: Opnd, r: Option<Opnd>) -> String {
        let kind = if r.is_some() { "binary" } else { "unary" };
        let r_s = r.map_or("null".to_string(), |r| format!("\"{}\"", r.name()));
        match op_cell(site, l, r) {
            Ok(cell) => format!(
                "{{\"site\":\"{kind}\",\"op\":\"{}\",\"l\":\"{}\",\"r\":{r_s},\"cell\":\"{cell:?}\",\"reason\":null}}",
                esc(op_symbol(site)),
                l.name()
            ),
            Err(reason) => format!(
                "{{\"site\":\"{kind}\",\"op\":\"{}\",\"l\":\"{}\",\"r\":{r_s},\"cell\":null,\"reason\":\"{}\"}}",
                esc(op_symbol(site)),
                l.name(),
                esc(&reason)
            ),
        }
    }
    let mut out = Vec::new();
    for op in UNARY_OPS {
        for l in Opnd::ALL {
            out.push(row(OpSite::Unary(op), l, None));
        }
    }
    for op in BINARY_OPS {
        for l in Opnd::ALL {
            for r in Opnd::ALL {
                out.push(row(OpSite::Binary(op), l, Some(r)));
            }
        }
    }
    out.join(
        "
",
    )
}
