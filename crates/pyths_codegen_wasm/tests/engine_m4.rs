//! Spine M4 (`plans/PLAN_spine_M4.md`): the K2 ROW kernel compiled and executed in-crate (wasmi) -- the field
//! grammar, THE N-4 projection (`engine::project`), the K2 specialisation (one lane per projected field, a SET of
//! tagged slots), the N-column batch entry with the in-kernel DICT reader (TO-SF4), and the K2 `exports` row. The
//! pip-side end-to-end tests (`tests/pythscribe/data_engine/test_m4_*.py`) drive the SHIPPED path.

use pyths_codegen_wasm::abi;
use pyths_codegen_wasm::engine::{self, EngineSpec, RowKey};

fn compile(src: &str, spec: &str) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    pyths_codegen_wasm::codegen_engine(&module, &helpers, &spec).map(|o| o.wasm)
}

fn project(src: &str, f: &str) -> Result<(Vec<RowKey>, usize), engine::EngineRefusal> {
    engine::project(&pyths_parser::parse(src).expect("parse"), f)
}

/// One wire column; `dict` makes it a DICT column (its data the i32 codes) over a numeric dictionary.
#[derive(Clone)]
struct Col {
    tag: u32,
    missing: u32,
    n: u32,
    data: Vec<u8>,
    validity: Option<Vec<u8>>,
    dict: Option<Box<Col>>,
}

fn col(tag: u32, missing: u32, n: u32, data: Vec<u8>, validity: Option<Vec<u8>>) -> Col {
    Col {
        tag,
        missing,
        n,
        data,
        validity,
        dict: None,
    }
}

fn nulls(c: &Col) -> u32 {
    c.validity
        .as_ref()
        .map(|v| {
            (0..c.n)
                .filter(|i| v[(*i >> 3) as usize] >> (i & 7) & 1 == 0)
                .count() as u32
        })
        .unwrap_or(0)
}

/// An InBatch of `cols` (+ ArgSlots) at `base`.
fn image(base: u32, n_rows: u32, cols: &[Col], args: &[(u32, [u8; 8])]) -> Vec<u8> {
    let head = 16 + 48 * cols.len() + 16 * args.len();
    let mut buf = vec![0u8; head];
    fn put(buf: &mut Vec<u8>, base: u32, bytes: &[u8]) -> u32 {
        if bytes.is_empty() {
            return 0;
        }
        let at = (buf.len() + 7) & !7;
        buf.resize(at, 0);
        buf.extend_from_slice(bytes);
        base + at as u32
    }
    fn w(buf: &mut [u8], off: usize, v: u32) {
        buf[off..off + 4].copy_from_slice(&v.to_le_bytes())
    }
    fn desc(buf: &mut Vec<u8>, base: u32, at: usize, c: &Col) {
        let nc = nulls(c);
        let vptr = match &c.validity {
            Some(v) if nc > 0 => put(buf, base, v),
            _ => 0,
        };
        let dptr = put(buf, base, &c.data);
        let dict = match &c.dict {
            Some(d) => {
                let at = (buf.len() + 7) & !7;
                buf.resize(at + 48, 0);
                desc(buf, base, at, d);
                base + at as u32
            }
            None => 0,
        };
        w(buf, at, c.tag);
        w(buf, at + 4, c.missing);
        w(buf, at + 8, c.n);
        w(buf, at + 12, nc);
        w(buf, at + 16, vptr);
        w(buf, at + 24, dptr);
        w(buf, at + 28, c.data.len() as u32);
        w(buf, at + 32, dict);
    }
    w(&mut buf, 0, abi::IN_MAGIC);
    w(&mut buf, 4, n_rows);
    w(&mut buf, 8, cols.len() as u32);
    w(&mut buf, 12, args.len() as u32);
    for (i, c) in cols.iter().enumerate() {
        desc(&mut buf, base, 16 + 48 * i, c);
    }
    for (j, (tag, val)) in args.iter().enumerate() {
        let s = 16 + 48 * cols.len() + 16 * j;
        w(&mut buf, s, *tag);
        buf[s + 8..s + 16].copy_from_slice(val);
    }
    buf
}

#[derive(Debug)]
struct Out {
    status: u32,
    row: u32,
    code: u32,
    values: Vec<Option<[u8; 8]>>,
    bools: Vec<Option<bool>>,
}

fn run(
    wasm: &[u8],
    fname: &str,
    n_rows: u32,
    cols: &[Col],
    args: &[(u32, [u8; 8])],
) -> Result<Out, String> {
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, wasm).expect("load");
    let mut store = wasmi::Store::new(&engine, ());
    let linker = <wasmi::Linker<()>>::new(&engine);
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let mem = inst.get_memory(&store, "memory").expect("memory");
    let alloc = inst
        .get_typed_func::<i32, i32>(&store, "__alloc")
        .expect("__alloc");
    let base = (alloc.call(&mut store, 8192).unwrap() as u32 + 7) & !7;
    let img = image(base, n_rows, cols, args);
    assert!(img.len() < 8000);
    mem.write(&mut store, base as usize, &img).unwrap();
    let out = (alloc.call(&mut store, 104).unwrap() as u32 + 7) & !7;
    mem.write(&mut store, out as usize, &[0u8; 96]).unwrap();
    let batch = inst
        .get_typed_func::<(i32, i32), i32>(&store, &format!("__pyths_batch_{fname}"))
        .expect("batch export");
    let ret = batch
        .call(&mut store, (base as i32, out as i32))
        .map_err(|e| e.to_string())?;
    let mut rec = [0u8; 96];
    mem.read(&store, out as usize, &mut rec).unwrap();
    let u = |o: usize| u32::from_le_bytes(rec[o..o + 4].try_into().unwrap());
    let status = u(0);
    assert_eq!(
        ret as u32, status,
        "the export's return equals OutRecord.status"
    );
    let (tag, n, vptr, dptr) = (u(24), u(32), u(40), u(48));
    let (mut values, mut bools) = (Vec::new(), Vec::new());
    if status == 0 {
        let mut data = vec![
            0u8;
            if tag == abi::TAG_BOOL {
                (n as usize).div_ceil(8)
            } else {
                8 * n as usize
            }
        ];
        if !data.is_empty() {
            mem.read(&store, dptr as usize, &mut data).unwrap();
        }
        let mut valid = vec![0xffu8; (n as usize).div_ceil(8)];
        if vptr != 0 {
            mem.read(&store, vptr as usize, &mut valid).unwrap();
        }
        for i in 0..n as usize {
            let ok = valid[i >> 3] >> (i & 7) & 1 == 1;
            if tag == abi::TAG_BOOL {
                bools.push(ok.then_some(data[i >> 3] >> (i & 7) & 1 == 1));
            } else {
                values.push(ok.then(|| data[8 * i..8 * i + 8].try_into().unwrap()));
            }
        }
    }
    Ok(Out {
        status,
        row: u(4),
        code: u(8),
        values,
        bools,
    })
}

fn f64s(v: &[f64]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}
fn i64s(v: &[i64]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}
fn i32s(v: &[i32]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}
fn ints(o: &Out) -> Vec<Option<i64>> {
    o.values.iter().map(|v| v.map(i64::from_le_bytes)).collect()
}
fn floats(o: &Out) -> Vec<Option<f64>> {
    o.values.iter().map(|v| v.map(f64::from_le_bytes)).collect()
}

const CLEAN_ROW: &str = "\
import math

def clean_row(row) -> float | None:
    price = row[\"price\"]
    qty = row[\"qty\"]
    if qty is None or math.isnan(price) or price < 0.0:
        return None
    if qty <= 0:
        return 0.0
    return price * qty
";

// ------------------------------------------------------------------------------------------- grammar
#[test]
fn the_k2_spec_grammar_round_trips_and_k1_specs_are_unchanged() {
    let s = EngineSpec::parse("f@row:row[\"a;b\"]: float | NA;row[-3]: int;int").unwrap();
    assert_eq!(s.kernel, engine::Kernel::K2);
    assert_eq!(s.fields.len(), 2);
    assert_eq!(s.fields[0].key, RowKey::Str("a;b".into()));
    assert_eq!(s.fields[0].spelling(), "row[\"a;b\"]: float | NA");
    assert_eq!(s.fields[1].key, RowKey::Int(-3));
    assert_eq!(s.lanes.len(), 1);
    let empty = EngineSpec::parse("one@row:").unwrap();
    assert!(empty.fields.is_empty() && empty.lanes.is_empty());
    let k1 = EngineSpec::parse("f:float | None;int").unwrap();
    assert_eq!(k1.kernel, engine::Kernel::K1);
    assert!(k1.fields.is_empty() && k1.lanes.len() == 2);
    // a non-canonical key spelling, a field after a constant, a field in a K1 spec, an escaped key
    for bad in [
        "f@row:row['a']: int",
        "f@row:int;row[\"a\"]: int",
        "f:row[\"a\"]: int",
        "f@row:row[\"a\"]:int",
        "f@row:row[01]: int",
        "f@row:row[1.5]: int",
        "f:",
    ] {
        assert!(EngineSpec::parse(bad).is_err(), "{bad}");
    }
    let esc = EngineSpec::parse("f@row:row[\"q\\\"\u{e9}\\n\"]: int").unwrap();
    assert_eq!(esc.fields[0].key, RowKey::Str("q\"\u{e9}\n".into()));
    assert!(EngineSpec::parse("f@row:row[\"\u{e9}\"]: int").is_ok()); // the canonical non-ASCII spelling is raw
    assert!(EngineSpec::parse("f@row:row[\"\\u00e9\"]: int").is_err()); // ... so its escaped form is not canonical
}

// --------------------------------------------------------------------------------------- projection
#[test]
fn the_projection_lists_the_constant_key_fields_in_first_occurrence_order() {
    assert_eq!(
        project(CLEAN_ROW, "clean_row").unwrap(),
        (
            vec![RowKey::Str("price".into()), RowKey::Str("qty".into())],
            0
        )
    );
    let src = "def f(row, k: int) -> int:\n    return row.b + row[\"a\"] + row[0] + row[-1] + row.b + k\n";
    assert_eq!(
        project(src, "f").unwrap(),
        (
            vec![
                RowKey::Str("b".into()),
                RowKey::Str("a".into()),
                RowKey::Int(0),
                RowKey::Int(-1)
            ],
            1
        )
    );
    assert_eq!(
        project("def one(row) -> int:\n    return 1\n", "one").unwrap(),
        (vec![], 0)
    );
}

#[test]
fn every_non_projection_use_of_the_row_is_refused_with_its_reason() {
    let cases = [
        ("return row.name", "row-attribute-collision"),
        ("return row.index", "row-attribute-collision"),
        ("return row.size", "row-attribute-collision"),
        ("return row._mgr", "row-attribute-collision"),
        ("return len(row)", "row-access-not-projected"),
        ("return row", "row-access-not-projected"),
        ("k = \"a\"\n    return row[k]", "row-access-not-projected"),
        ("return row[1.5]", "row-access-not-projected"),
        ("return row[True]", "row-access-not-projected"),
        ("return row[0:2]", "row-access-not-projected"),
        ("row[\"a\"] = 1\n    return 0", "row-access-not-projected"),
        ("row = 3\n    return row", "row-access-not-projected"),
        (
            "t = 0\n    for v in row:\n        t += v\n    return t",
            "row-access-not-projected",
        ),
        ("return (lambda: row[\"a\"])()", "row-access-not-projected"),
        ("return {row[\"a\"]: 1}[1]", "row-access-not-projected"),
        // A.4 A4-E: a comprehension variable spelling the row re-means it inside the comprehension
        (
            "return [row for row in range(3)][0]",
            "row-access-not-projected",
        ),
    ];
    for (body, want) in cases {
        let src = format!("def f(row) -> int:\n    {body}\n");
        let got = project(&src, "f").expect_err(&src).reason;
        assert_eq!(got, want, "{src}");
        // the K2 compile runs THE same pass: the same refusal
        let got = compile(&src, "f@row:").expect_err(&src).reason;
        assert_eq!(got, want, "{src}");
    }
    // A.4 A4-E (plans/PLAN_a4e.md §5): the forms a str row kernel reads its fields in -- a list / tuple display, a
    // list / generator comprehension, an f-string field, a slice bound -- now PROJECT (the field read rewritten
    // inside them); a numeric K2 kernel is then refused by the engine operation table (its closed world), never
    // left with an unbound row
    for body in [
        "return [row[\"a\"]][0]",
        "return (row[\"a\"], 1)[0]",
        "return sum(v * row[\"a\"] for v in range(3))",
    ] {
        let src = format!("def f(row) -> int:\n    {body}\n");
        assert_eq!(
            project(&src, "f").unwrap(),
            (vec![RowKey::Str("a".into())], 0),
            "{src}"
        );
        let r = compile(&src, "f@row:row[\"a\"]: int").expect_err(&src);
        assert!(
            r.reason == "engine-op-not-admitted" || r.reason == "kernel-not-compilable",
            "{src}: {r}"
        );
    }
}

/// E2.2a: a numeric K2 kernel whose body builds text (`len(f"{row['a']}")`) PROJECTS its field and now compiles: the
/// string machinery is switched on by the projected body (`str_body`), not by the signature; the pip sweep checks
/// its value against CPython.
#[test]
fn a_numeric_row_kernel_that_builds_text_projects_and_compiles() {
    let src = "def f(row) -> int:\n    return len(f\"{row['a']}\")\n";
    assert_eq!(
        project(src, "f").unwrap(),
        (vec![RowKey::Str("a".into())], 0),
        "{src}"
    );
    let w = compile(src, "f@row:row[\"a\"]: int").unwrap_or_else(|e| panic!("{src}: {e}"));
    assert!(pyths_codegen_wasm::crm::verify_final(&w).is_ok());
}

#[test]
fn a_once_bound_top_level_local_is_an_alias_and_anything_else_is_not() {
    // `q` bound once, at top level, unused before: an alias of the field (the slot rules apply to it)
    let alias = "def f(row) -> int:\n    q = row[\"a\"]\n    if q is None:\n        return -1\n    return q + 1\n";
    assert_eq!(
        project(alias, "f").unwrap().0,
        vec![RowKey::Str("a".into())]
    );
    let w = compile(alias, "f@row:row[\"a\"]: int | None").unwrap();
    let c = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        3,
        i64s(&[4, 0, -2]),
        Some(vec![0b101]),
    );
    assert_eq!(
        ints(&run(&w, "f", 3, &[c], &[]).unwrap()),
        vec![Some(5), Some(-1), Some(-1)]
    );
    // a CONDITIONAL binding of a slot field is an ordinary assignment: the M3 slot rule refuses it
    let cond = "def f(row) -> int:\n    if row[\"a\"] is not None:\n        q = row[\"a\"]\n    else:\n        q = 0\n    return q\n";
    assert_eq!(
        compile(cond, "f@row:row[\"a\"]: int | None")
            .unwrap_err()
            .reason,
        "binding-not-modelled"
    );
    // re-bound later: not an alias (same refusal on a slot field)
    let rebound = "def f(row) -> int:\n    q = row[\"a\"]\n    q = 2\n    return q\n";
    assert_eq!(
        compile(rebound, "f@row:row[\"a\"]: int | None")
            .unwrap_err()
            .reason,
        "binding-not-modelled"
    );
    // ... while a PLAIN field may be bound however the scalar subset allows
    let w = compile(cond, "f@row:row[\"a\"]: int").unwrap();
    let c = col(abi::TAG_INT64, 0, 2, i64s(&[4, 7]), None);
    assert_eq!(
        ints(&run(&w, "f", 2, &[c], &[]).unwrap()),
        vec![Some(4), Some(7)]
    );
}

/// Review fold S2 (M4 r1): an alias left inside ANY form `Proj::expr` does not rewrite is refused by the PROJECTION
/// (`row-access-not-projected`), never left unbound for the op table to catch (or, once the form is admitted, for
/// a same-named module constant `n = 10` to be read silently). The paired mutant `engine_alias_unchecked` (the
/// alias arm of the closing walk dropped) is driven through the shipped path in `test_m4_spots.py`.
#[test]
fn an_alias_inside_an_unprojected_form_is_refused_by_the_projection() {
    // A.4 A4-E: tuple / list displays, list / generator comprehensions and f-string fields are WALKED forms now
    // (the str row kernel reads its fields there; `an_alias_in_a_walked_form_is_rewritten...` below), so they
    // left this list (a comprehension variable spelling the name makes it no alias at all: `binding_sites`)
    let forms = [
        "return {n: 1}[n]",
        "return len({n})",
        "return (lambda: n)()",
        "return (m := n)",
        "return max(*[n, 1])",
    ];
    for body in forms {
        let src = format!("n = 10\n\ndef g(row) -> int:\n    n = row[\"a\"]\n    {body}\n");
        let got = project(&src, "g").expect_err(&src);
        assert_eq!(
            got.reason, "row-access-not-projected",
            "{src}: {}",
            got.message
        );
        assert!(
            got.message.contains("`n` (the field"),
            "{src}: {}",
            got.message
        );
        // the K2 compile runs THE same pass: the projection's refusal, not the op table's
        let got = compile(&src, "g@row:row[\"a\"]: int").expect_err(&src);
        assert_eq!(
            got.reason, "row-access-not-projected",
            "{src}: {}",
            got.message
        );
    }
    // positive twins: the walked forms still project (the alias rewritten everywhere it is mentioned)
    for body in [
        "return n",
        "return n if n > 0 else -n",
        "s = 0\n    for i in range(3):\n        s += n\n    return s",
        "return abs(n) + min(n, 2)",
        "return 3 if n in (1, 2) else 4", // `n` is in the walked Compare (rewritten); the tuple holds no alias
        // A.4 A4-E: the walked display / comprehension / f-string forms rewrite the alias too (no unbound `n`)
        "return (n, 1)[0]",
        "return [n][0]",
        "return [v for v in range(n)][0]",
        "return sum(v * n for v in range(3))",
        "return len(f\"{n}\")",
    ] {
        let src = format!("n = 10\n\ndef g(row) -> int:\n    n = row[\"a\"]\n    {body}\n");
        assert_eq!(
            project(&src, "g").unwrap(),
            (vec![RowKey::Str("a".into())], 0),
            "{src}"
        );
    }
}

/// Review fold S1 / N-2 (M4 r1): a CALLED attribute of the first parameter (`x.bit_length()`) is an element's
/// scalar method or a row field (never callable): the role is undetermined, refused `role-undetermined` -- not
/// projected as the field `bit_length`. A `pandas.Series` method keeps its collision refusal (only a row has one).
#[test]
fn a_called_attribute_of_the_first_parameter_is_role_undetermined() {
    for body in [
        "return row.bit_length()",
        "return row.is_integer() + 1",
        "return 1 if row.conjugate() > 0 else 0",
    ] {
        let src = format!("def f(row) -> int:\n    {body}\n");
        let got = project(&src, "f").expect_err(&src);
        assert_eq!(got.reason, "role-undetermined", "{src}: {}", got.message);
    }
    for (body, want) in [
        ("return row.sum()", "row-attribute-collision"),
        ("return row._mgr()", "row-attribute-collision"),
    ] {
        let src = format!("def f(row) -> int:\n    {body}\n");
        assert_eq!(project(&src, "f").expect_err(&src).reason, want, "{src}");
    }
    // a field read that is not called is still a field
    assert_eq!(
        project(
            "def f(row) -> int:\n    return row.bits + abs(row.a)\n",
            "f"
        )
        .unwrap(),
        (vec![RowKey::Str("bits".into()), RowKey::Str("a".into())], 0)
    );
}

// ---------------------------------------------------------------------------------- K2 execution
#[test]
fn the_flagship_row_kernel_runs_over_two_columns_in_one_call() {
    let w = compile(
        CLEAN_ROW,
        "clean_row@row:row[\"price\"]: float;row[\"qty\"]: int | None",
    )
    .unwrap();
    engine::check_engine_module(&w).unwrap();
    let price = col(
        abi::TAG_FLOAT64,
        0,
        4,
        f64s(&[2.5, f64::NAN, 4.0, -1.0]),
        None,
    );
    let qty = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        4,
        i64s(&[3, 2, 0, 5]),
        Some(vec![0b1011]),
    );
    let o = run(&w, "clean_row", 4, &[price, qty], &[]).unwrap();
    assert_eq!(o.status, 0);
    assert_eq!(floats(&o), vec![Some(7.5), None, None, None]);
}

#[test]
fn the_k2_row_spells_every_field_and_exports_no_scalar_target() {
    let w = compile(
        CLEAN_ROW,
        "clean_row@row:row[\"price\"]: float;row[\"qty\"]: int | None",
    )
    .unwrap();
    let text = String::from_utf8_lossy(&w);
    assert!(text.contains(
        "{\"name\":\"__pyths_batch_clean_row\",\"kind\":\"batch\",\"kernel\":\"K2\",\
         \"params\":[\"row[\\\"price\\\"]: float\",\"row[\\\"qty\\\"]: int | None\"],\"returns\":\"float | None\""
    ));
    let module = wasmi::Module::new(&wasmi::Engine::default(), &w[..]).unwrap();
    let exports: Vec<String> = module.exports().map(|e| e.name().to_string()).collect();
    assert!(exports.contains(&"__pyths_batch_clean_row".to_string()));
    assert!(!exports.contains(&"clean_row".to_string()), "{exports:?}");
}

#[test]
fn fields_that_do_not_match_the_projection_are_refused() {
    // the host must read exactly the projection's fields (D-M4-2): another order, a missing or an extra field
    for spec in [
        "clean_row@row:row[\"qty\"]: int | None;row[\"price\"]: float",
        "clean_row@row:row[\"price\"]: float",
        "clean_row@row:row[\"price\"]: float;row[\"qty\"]: int | None;row[\"z\"]: int",
    ] {
        assert_eq!(
            compile(CLEAN_ROW, spec).unwrap_err().reason,
            "binding-not-modelled",
            "{spec}"
        );
    }
}

#[test]
fn two_slot_fields_compare_as_cpython_and_an_na_on_either_side_refuses() {
    let src = "def f(row) -> bool:\n    return row[\"a\"] == row[\"b\"]\n";
    let w = compile(src, "f@row:row[\"a\"]: int | None;row[\"b\"]: int | None").unwrap();
    // (1,1) (None,None) (None,3) (2,None) (4,5)
    let a = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        5,
        i64s(&[1, 0, 0, 2, 4]),
        Some(vec![0b11001]),
    );
    let b = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        5,
        i64s(&[1, 0, 3, 0, 5]),
        Some(vec![0b10101]),
    );
    let o = run(&w, "f", 5, &[a, b], &[]).unwrap();
    assert_eq!(o.status, 0);
    assert_eq!(
        o.bools,
        vec![
            Some(true),
            Some(true),
            Some(false),
            Some(false),
            Some(false)
        ]
    );
    let ne = "def f(row) -> bool:\n    return row[\"a\"] != row[\"b\"]\n";
    let w = compile(ne, "f@row:row[\"a\"]: int | None;row[\"b\"]: int | None").unwrap();
    let a = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        3,
        i64s(&[1, 0, 0]),
        Some(vec![0b001]),
    );
    let b = col(
        abi::TAG_INT64,
        abi::MISSING_AS_NONE,
        3,
        i64s(&[1, 0, 3]),
        Some(vec![0b101]),
    );
    let o = run(&w, "f", 3, &[a, b], &[]).unwrap();
    assert_eq!(o.bools, vec![Some(false), Some(false), Some(true)]);
    // a pd.NA on the RIGHT side refuses even when the left is a value (both kinds are guarded first)
    let w = compile(src, "f@row:row[\"a\"]: int;row[\"b\"]: int | NA")
        .unwrap_or_else(|e| panic!("{e}"));
    let _ = w;
    let src2 = "def f(row) -> bool:\n    return row[\"a\"] == row[\"b\"]\n";
    let w = compile(src2, "f@row:row[\"a\"]: int | None;row[\"b\"]: int | NA").unwrap();
    let a = col(abi::TAG_INT64, abi::MISSING_AS_NONE, 1, i64s(&[1]), None);
    let b = col(
        abi::TAG_INT64,
        abi::MISSING_AS_PD_NA,
        1,
        i64s(&[0]),
        Some(vec![0]),
    );
    let e = run(&w, "f", 1, &[a, b], &[]).unwrap_err();
    assert!(e.contains("unreachable") || e.contains("trap"), "{e}");
}

#[test]
fn a_na_field_follows_d3_bmin() {
    // math.isnan(pd.NA) raises TypeError (the oracle's own exception); `NA + 1` is a channel-R refusal
    let src = "import math\ndef f(row) -> int:\n    return 1 if math.isnan(row[\"x\"]) else 0\n";
    let w = compile(src, "f@row:row[\"x\"]: float | NA").unwrap();
    let x = col(
        abi::TAG_FLOAT64,
        abi::MISSING_AS_PD_NA,
        2,
        f64s(&[1.5, 0.0]),
        Some(vec![0b01]),
    );
    let o = run(&w, "f", 2, &[x], &[]).unwrap();
    assert_eq!((o.status, o.row), (abi::ST_RAISED, 1));
    let add = "def f(row) -> int:\n    return 1 if row[\"x\"] + 1.0 > 0.0 else 0\n";
    let w = compile(add, "f@row:row[\"x\"]: float | NA").unwrap();
    let x = col(
        abi::TAG_FLOAT64,
        abi::MISSING_AS_PD_NA,
        2,
        f64s(&[1.5, 0.0]),
        Some(vec![0b01]),
    );
    assert!(run(&w, "f", 2, &[x], &[]).is_err()); // `unreachable` after `__refuse = 5` (na-operation)
}

#[test]
fn a_dict_field_reads_its_dictionary_and_a_null_dictionary_value_is_missing() {
    let src = "def f(row) -> float:\n    return row[\"c\"] * 2.0\n";
    let w = compile(src, "f@row:row[\"c\"]: float").unwrap();
    let dict = col(abi::TAG_FLOAT64, 0, 2, f64s(&[1.5, 4.0]), None);
    let c = Col {
        dict: Some(Box::new(dict.clone())),
        ..col(
            abi::TAG_DICT,
            abi::MISSING_AS_NAN_FLOAT,
            3,
            i32s(&[1, 0, 1]),
            None,
        )
    };
    let o = run(&w, "f", 3, &[c], &[]).unwrap();
    assert_eq!(floats(&o), vec![Some(8.0), Some(3.0), Some(8.0)]);
    // TO-SF4: a VALID code reaching a NULL dictionary value is the field's missing row (AS_NAN_FLOAT -> nan)
    let ndict = col(abi::TAG_FLOAT64, 0, 2, f64s(&[1.5, 4.0]), Some(vec![0b01]));
    let c = Col {
        dict: Some(Box::new(ndict)),
        ..col(
            abi::TAG_DICT,
            abi::MISSING_AS_NAN_FLOAT,
            2,
            i32s(&[0, 1]),
            None,
        )
    };
    let o = run(&w, "f", 2, &[c], &[]).unwrap();
    let v = floats(&o);
    assert_eq!(v[0], Some(3.0));
    assert!(v[1].unwrap().is_nan(), "{v:?}");
    // an out-of-range code is INTERNAL (a host bug), never a read past the dictionary
    let c = Col {
        dict: Some(Box::new(dict)),
        ..col(
            abi::TAG_DICT,
            abi::MISSING_AS_NAN_FLOAT,
            1,
            i32s(&[2]),
            None,
        )
    };
    assert_eq!(run(&w, "f", 1, &[c], &[]).unwrap().status, abi::ST_INTERNAL);
}

#[test]
fn a_kernel_reading_no_field_still_maps_every_row() {
    let w = compile(
        "def one(row, k: int) -> int:\n    return k\n",
        "one@row:int",
    )
    .unwrap();
    let o = run(&w, "one", 3, &[], &[(abi::TAG_INT64, 7i64.to_le_bytes())]).unwrap();
    assert_eq!(ints(&o), vec![Some(7), Some(7), Some(7)]);
}

#[test]
fn a_wrong_column_count_or_lane_tag_is_internal_never_a_value() {
    let w = compile(
        CLEAN_ROW,
        "clean_row@row:row[\"price\"]: float;row[\"qty\"]: int | None",
    )
    .unwrap();
    let price = col(abi::TAG_FLOAT64, 0, 1, f64s(&[2.5]), None);
    assert_eq!(
        run(&w, "clean_row", 1, std::slice::from_ref(&price), &[])
            .unwrap()
            .status,
        abi::ST_INTERNAL
    );
    let qty_as_float = col(
        abi::TAG_FLOAT64,
        abi::MISSING_AS_NONE,
        1,
        f64s(&[3.0]),
        None,
    );
    assert_eq!(
        run(&w, "clean_row", 1, &[price.clone(), qty_as_float], &[])
            .unwrap()
            .status,
        abi::ST_INTERNAL
    );
    // a K2 field never has a skipped (NONE_POSSIBLE + 0 validity) row
    let qty = col(abi::TAG_INT64, 0, 2, i64s(&[3, 3]), Some(vec![0b01]));
    let price = col(abi::TAG_FLOAT64, 0, 2, f64s(&[2.5, 2.5]), None);
    assert_eq!(
        run(&w, "clean_row", 2, &[price, qty], &[]).unwrap().status,
        abi::ST_INTERNAL
    );
}

#[test]
fn the_k2_overflow_and_raise_name_their_row() {
    let w = compile(
        "def f(row) -> int:\n    return row[\"a\"] * row[\"a\"]\n",
        "f@row:row[\"a\"]: int",
    )
    .unwrap();
    let a = col(abi::TAG_INT64, 0, 2, i64s(&[3, 3_037_000_500]), None);
    let o = run(&w, "f", 2, &[a], &[]).unwrap();
    assert_eq!((o.status, o.row, o.code), (abi::ST_REFUSED_OUTPUT, 1, 2));
    let w = compile(
        "def f(row) -> int:\n    if row[\"a\"] > 5:\n        raise ValueError(\"big\")\n    return row[\"a\"]\n",
        "f@row:row[\"a\"]: int",
    )
    .unwrap();
    let a = col(abi::TAG_INT64, 0, 3, i64s(&[1, 2, 9]), None);
    let o = run(&w, "f", 3, &[a], &[]).unwrap();
    assert_eq!((o.status, o.row), (abi::ST_RAISED, 2));
}

/// e2build2 M-E: in a row kernel that builds text (E2's admission), an operator whose NumPy result differs from
/// CPython's on the Python scalars (the generated table `plans/e2build2/np_scalar_table.py`) with a row field operand
/// is refused (`engine-op-not-admitted`, routed by default: not on the text scope's inclusion list); the same operator
/// over a CONVERTED field (a Python scalar), an agreeing pair, and the numeric twin (no text: outside E2's scope, the merge base's admission) compile.
#[test]
fn a_text_row_kernel_refuses_the_numpy_divergent_operators_of_a_field() {
    let refused: &[(&str, &str)] = &[
        ("f\"{row['a'] / 0.0}\"", "float"),
        ("f\"{1.0 / row['a']}\"", "float"),
        ("f\"{row['a'] // 2.0}\"", "float"),
        ("f\"{row['a'] % 2.0}\"", "float"),
        ("str(row['a'] + 1)", "int"),
        ("str(row['a'] * row['a'])", "int"),
        ("str(-row['a'])", "int"),
        ("str(abs(row['a']))", "int"),
        ("str(row['a'] == 0.5)", "int"),
        ("str(row['a'] < 9007199254740993)", "float"),
        ("str(row['a'] << 1)", "int"),
        // e2build3: not on the inclusion list (a field against an int literal compares the int's double under
        // NumPy; Python ints' `+` grows past the int64 lane)
        ("str(row['a'] > 0)", "float"),
        ("str(int(row['a']) + 1)", "int"),
        // a comparison's `np.bool_` in arithmetic (NumPy's `logical_or`)
        ("str(int((row['a'] > 0.0) + (row['a'] > 0.0)))", "float"),
    ];
    for (e, lane) in refused {
        let src = format!("def f(row) -> str:\n    return {e}\n");
        let err = compile(&src, &format!("f@row:row[\"a\"]: {lane}"))
            .expect_err(&format!("{src} must be refused"));
        assert_eq!(
            err.reason, "engine-op-not-admitted",
            "{src}: {}",
            err.message
        );
        assert!(err.message.contains("NumPy"), "{src}: {}", err.message);
    }
    // a local bound from a field, a numeric signature that builds text
    for src in [
        "def f(row) -> str:\n    y = row['a']\n    return f\"{y / 2.0}\"\n",
        "def f(row) -> int:\n    return len(str(row['a'] / 2.0))\n",
    ] {
        let err = compile(src, "f@row:row[\"a\"]: float").expect_err(src);
        assert_eq!(
            err.reason, "engine-op-not-admitted",
            "{src}: {}",
            err.message
        );
    }
    let admitted: &[(&str, &str)] = &[
        ("f\"{float(row['a']) / 0.0}\"", "float"),
        ("f\"{float(row['a']) + 0.5}\"", "float"),
        ("f\"{row['a'] - 0.5}\"", "float"),
        // NumPy's float `+` / `*` differ from CPython's only in which NaN two NaN operands give: a documented host
        // divergence for float `+ - * /` (`engine_host_divergences.json`), so they are on the list
        ("f\"{row['a'] + 0.5}\"", "float"),
        ("f\"{row['a'] * 2.0}\"", "float"),
        ("f\"{-row['a']}\"", "float"),
        ("str(row['a'] > 0.0)", "float"),
        ("str(float(row['a']) + 1.0)", "float"),
        ("str(row['a'] & 3)", "int"),
    ];
    for (e, lane) in admitted {
        let src = format!("def f(row) -> str:\n    return {e}\n");
        compile(&src, &format!("f@row:row[\"a\"]: {lane}"))
            .unwrap_or_else(|e| panic!("{src}: {e}"));
    }
    // a helper of the row module reached with a field: its float parameter is a possible NumPy scalar, so its
    // division is refused and the helper demoted (the kernel then refuses the call); the same helper formatting the
    // parameter itself compiles (the module is in the text scope either way)
    let helper = |body: &str| {
        format!("@wasm\ndef h(x: float) -> str:\n    return {body}\n\ndef f(row) -> int:\n    return len(h(row['a']))\n")
    };
    let err =
        compile(&helper("f\"{x / 0.0}\""), "f@row:row[\"a\"]: float").expect_err("helper division");
    assert!(err.message.contains("`h`"), "{}", err.message);
    compile(&helper("f\"{x}\""), "f@row:row[\"a\"]: float")
        .unwrap_or_else(|e| panic!("helper: {e}"));
    // the numeric twin keeps the merge base's admission (no text: E2's rule is not read)
    compile(
        "def f(row) -> float:\n    return row['a'] / 2.0\n",
        "f@row:row[\"a\"]: float",
    )
    .unwrap();
}

/// The projection REPORTS every `row.<name>` it admits (the host decides it against the installed pandas'
/// `Series` class), refuses statically only the names that are an attribute on every supported pandas (and private
/// names), and admits the version-dependent names (pandas 2.2's `first`, pandas 3.0's `from_arrow`) as reported
/// attribute reads; a subscript read of the same column is not an attribute read.
#[test]
fn test_projection_reports_attribute_form_reads_for_the_host() {
    let p =
        |src: &str| engine::project_with_attributes(&pyths_parser::parse(src).expect("parse"), "f");
    let (keys, consts, attrs) = p(
        "def f(row, k) -> float:\n    x = row.first\n    return x + row[\"view\"] + row.price \
                                   + row.first + row.from_arrow * k\n",
    )
    .unwrap();
    assert_eq!(
        keys,
        vec![
            RowKey::Str("first".into()),
            RowKey::Str("view".into()),
            RowKey::Str("price".into()),
            RowKey::Str("from_arrow".into()),
        ]
    );
    assert_eq!(consts, 1);
    assert_eq!(attrs, vec!["first", "price", "from_arrow"]);
    let (_, _, attrs) = p("def f(row) -> float:\n    return row[\"first\"]\n").unwrap();
    assert!(attrs.is_empty());
    for name in ["name", "size", "sum", "index", "T", "_mgr", "__class__"] {
        let e = p(&format!("def f(row) -> float:\n    return row.{name}\n")).unwrap_err();
        assert_eq!(e.reason, "row-attribute-collision", "{name}");
    }
    // `project` is the same pass without the attribute list
    assert_eq!(
        project("def f(row) -> float:\n    return row.first\n", "f").unwrap(),
        (vec![RowKey::Str("first".into())], 0)
    );
}

/// e2build4 M-M: a row module's scalar-class provenance crosses every call (`RowProvenance`): a helper's parameter
/// carries the class its CALLERS pass (a comparison's `np.bool_` into a `bool` parameter, a field's `np.int64` /
/// `np.float64` into an `int` / `float` one), a helper's result the class of its `return` values, through nested
/// helpers, in the numeric scope (the protocol and power guards) as in the text scope (the inclusion list). The
/// review's witness and E5's two witnesses are refused (the helper is demoted with its engine-op reason, so the
/// kernel's call is refused and routed); a helper reached only with Python scalars keeps its admission.
/// (source, spec) cases.
type Cases = Vec<(String, &'static str)>;

fn e2build4_cases() -> (Cases, Cases) {
    let refused: Cases = vec![
        // the review r3 witness: `bool` parameter, text scope
        (
            "@wasm\ndef h(b: bool) -> int:\n    return int(b + b)\n\ndef k(row) -> str:\n    return f\"{h(row['a'] > 0.0)}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
        // E5 r1 #3: `math.floor` of an `np.int64` through an `int` parameter, numeric scope
        (
            "import math\n\n@wasm\ndef h(x: int) -> int:\n    return math.floor(x)\n\ndef k(row) -> int:\n    return h(row['x'])\n".into(),
            "k@row:row[\"x\"]: int",
        ),
        // E5 r1 #3: NumPy power through `float` parameters, numeric scope
        (
            "@wasm\ndef h(x: float, y: float) -> float:\n    return x ** y\n\ndef k(row) -> float:\n    return h(row['x'], row['y'])\n".into(),
            "k@row:row[\"x\"]: float;row[\"y\"]: float",
        ),
        // nested: the field reaches `h1` through `h`
        (
            "import math\n\n@wasm\ndef h1(x: int) -> int:\n    return math.floor(x)\n\n@wasm\ndef h(x: int) -> int:\n    return h1(x)\n\ndef k(row) -> int:\n    return h(row['x'])\n".into(),
            "k@row:row[\"x\"]: int",
        ),
        // a helper's RESULT: `g` returns the field's `np.float64`, divided in the text kernel (NumPy's `/` is IEEE)
        (
            "@wasm\ndef g(x: float) -> float:\n    return x * 2.0\n\ndef k(row) -> str:\n    return f\"{g(row['a']) / 0.0}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
        // a local of the helper bound from its parameter
        (
            "@wasm\ndef h(b: bool) -> int:\n    c = b\n    return int(c + c)\n\ndef k(row) -> str:\n    return f\"{h(row['a'] > 0.0)}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
        // a helper called with a Python value at one site and a field at another: the union
        (
            "import math\n\n@wasm\ndef h(x: int) -> int:\n    return math.floor(x)\n\ndef k(row) -> int:\n    return h(3) + h(row['x'])\n".into(),
            "k@row:row[\"x\"]: int",
        ),
    ];
    let admitted: Cases = vec![
        // the same helpers reached only with Python scalars (converted fields, constants)
        (
            "@wasm\ndef h(b: bool) -> int:\n    return int(b + b)\n\ndef k(row) -> str:\n    return f\"{h(not row['a'])}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
        (
            "import math\n\n@wasm\ndef h(x: int) -> int:\n    return math.floor(x)\n\ndef k(row) -> int:\n    return h(int(row['x']))\n".into(),
            "k@row:row[\"x\"]: int",
        ),
        (
            "@wasm\ndef g(x: float) -> float:\n    return x * 2.0\n\ndef k(row) -> str:\n    return f\"{g(float(row['a'])) / 0.0}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
        // a helper whose result is a Python object whatever it receives
        (
            "@wasm\ndef g(x: float) -> float:\n    return float(x)\n\ndef k(row) -> str:\n    return f\"{g(row['a']) / 0.0}\"\n".into(),
            "k@row:row[\"a\"]: float",
        ),
    ];
    (refused, admitted)
}

#[test]
fn test_e2build4_helper_provenance_carries_the_numpy_class() {
    let (refused, admitted) = e2build4_cases();
    for (src, spec) in &refused {
        let err = compile(src, spec).expect_err(&format!("{src} must be refused"));
        // the helper is demoted with its engine-op reason; the kernel's call of it is then refused
        assert!(
            err.message.contains("is not WASM-eligible") || err.reason == "engine-op-not-admitted",
            "{src}: [{}] {}",
            err.reason,
            err.message
        );
    }
    for (src, spec) in &admitted {
        compile(src, spec).unwrap_or_else(|e| panic!("{src}: [{}] {}", e.reason, e.message));
    }
}

/// The paired control: with the provenance stopped at the call boundary (`engine_provenance_call_boundary_dropped`,
/// round 3's helpers seen with Python scalars), every refused case compiles again.
#[cfg(feature = "test-faults")]
#[test]
fn test_e2build4_helper_provenance_control_boundary_dropped_is_red() {
    let (refused, _) = e2build4_cases();
    pyths_codegen_wasm::test_faults::set_thread(Some("engine_provenance_call_boundary_dropped"));
    let admitted: Vec<&String> = refused
        .iter()
        .filter(|(src, spec)| compile(src, spec).is_ok())
        .map(|(src, _)| src)
        .collect();
    pyths_codegen_wasm::test_faults::set_thread(None);
    assert_eq!(
        admitted.len(),
        refused.len(),
        "admitted under the control: {admitted:?}"
    );
}

/// A kernel with no str lane that the engine refuses names the form the NUMERIC admission refuses first, whether or
/// not its body holds a string (in the form, before it or after it): the typed str admission's own walk never
/// supplies the refusal of a kernel that is not a text kernel. A kernel that IS one (it compiles once the text
/// scope's own rules are lifted) keeps the rule that refuses it, and a text kernel on the list compiles.
#[test]
fn test_engine_refusal_of_a_body_string_kernel_is_the_numeric_admissions() {
    const STR_LIT: &str = "string literals are not supported on the WASM fast path";
    const DICT: &str = "dict literals are not supported on the WASM fast path";
    let numeric: &[(&str, &str, &str)] = &[
        // the string INSIDE the refused form (the typer stops in it)
        ("    d = {\"a\": x}\n    return d[\"a\"]\n", "int", DICT),
        ("    return min(x, float('inf'))\n", "float", STR_LIT),
        // the string BEFORE / AFTER the refused form (the typer completes)
        (
            "    s = \"ab\"\n    d = {1: x}\n    return d[1] + len(s)\n",
            "int",
            STR_LIT,
        ),
        (
            "    d = {1: x}\n    s = \"ab\"\n    return d[1] + len(s)\n",
            "int",
            DICT,
        ),
        (
            "    s = \"a\"\n    return (lambda y: y)(x)\n",
            "int",
            STR_LIT,
        ),
        ("    return len(\"ab\") * x.bit_length()\n", "int", STR_LIT),
        (
            "    return len(\"ab\".upper()) * 2\n",
            "int",
            "method 'upper' is not on the WASM numeric-kernel whitelist",
        ),
        // no string at all
        ("    d = {1: x}\n    return d[1]\n", "int", DICT),
    ];
    for (body, lane, want) in numeric {
        let src = format!("def f(x: {lane}) -> {lane}:\n{body}");
        let err = compile(&src, &format!("f:{lane}")).expect_err(&src);
        assert_eq!(
            err.reason, "kernel-not-compilable",
            "{src}: {}",
            err.message
        );
        assert_eq!(
            err.message,
            format!("`f` cannot be compiled to an engine kernel: {want} (function stays JS)"),
            "{src}"
        );
    }
    // a text kernel refused by the text scope's own rule keeps that refusal
    let err = compile(
        "def f(x: int) -> int:\n    return len(\"ab\") * 2\n",
        "f:int",
    )
    .expect_err("listed out");
    assert_eq!(err.reason, "engine-op-not-admitted", "{}", err.message);
    assert!(
        err.message
            .contains("is not on the engine's inclusion list"),
        "{}",
        err.message
    );
    // a text kernel on the list compiles
    compile(
        "def f(x: float) -> int:\n    return len(f\"{x / 3}\")\n",
        "f:float",
    )
    .expect("a text kernel");
}
