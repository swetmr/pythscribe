//! #688 controls: a routed def cannot share a name with a top-level name of the WASM glue.
//!
//! The names are derived from the emitter: the glue of every target, over every feature flag the
//! bridge takes (strings, errors, dicts, overflow twins, array kernels) and every boundary type, is
//! generated and its column-0 declarations are read (`bridge::top_level_declared_names`, the same
//! reader the sink check uses). Each derived name, given to a routed def in a configuration whose
//! glue declares it, must be refused with the key; an ordinary name must not be. The paired control
//! adds a helper the emitter does not have (`EXTRA_HELPER`) and a def of that name: refused.

use std::collections::{BTreeMap, BTreeSet};

use crate::bridge::{
    generate_bridge_for_target_with_sites, top_level_declared_names, BridgeTarget, EXTRA_HELPER,
    GLUE_NAME_KEY,
};
use crate::types::WasmType;
use crate::WasmExportInfo;

const TARGETS: [BridgeTarget; 4] = [
    BridgeTarget::Browser,
    BridgeTarget::CloudflareWorkers,
    BridgeTarget::Wasi,
    BridgeTarget::Deno,
];

fn boundary_types() -> Vec<WasmType> {
    use WasmType::*;
    vec![
        I64,
        F64,
        F32,
        I32,
        Ptr,
        OptStr,
        PtrList(Box::new(I64)),
        PtrList(Box::new(F64)),
        PtrList(Box::new(Ptr)),
        PtrDict(Box::new(Ptr), Box::new(I64)),
        PtrTuple(vec![I64, F64]),
    ]
}

/// One export per boundary type (as its parameter and its return), plus an array kernel.
fn exports(extra: Option<&str>) -> Vec<WasmExportInfo> {
    let mut v: Vec<WasmExportInfo> = boundary_types()
        .into_iter()
        .enumerate()
        .map(|(i, t)| WasmExportInfo {
            name: format!("k{i}"),
            params: vec![("p0".into(), t.clone())],
            return_type: Some(t),
            pos_only: 0,
            array_kernel: false,
            mutates: Vec::new(),
        })
        .collect();
    v.push(WasmExportInfo {
        name: "karr".into(),
        params: vec![("a".into(), WasmType::PtrList(Box::new(WasmType::F64)))],
        return_type: Some(WasmType::F64),
        pos_only: 0,
        array_kernel: true,
        mutates: Vec::new(),
    });
    if let Some(n) = extra {
        v.push(WasmExportInfo {
            name: n.into(),
            params: vec![("x".into(), WasmType::I64)],
            return_type: Some(WasmType::I64),
            pos_only: 0,
            array_kernel: false,
            mutates: Vec::new(),
        });
    }
    v
}

/// The stand-in twin module: one hoisted runtime import, no body declaration.
const TWIN: &str = "import { pyAdd } from \"pyths-runtime\";\n";

/// Every configuration the bridge takes: target x strings x errors x dicts x overflow-twins.
fn configs() -> Vec<(BridgeTarget, [bool; 4])> {
    let mut v = Vec::new();
    for t in TARGETS {
        for bits in 0..16u8 {
            v.push((t, [0, 1, 2, 3].map(|k| bits & (1 << k) != 0)));
        }
    }
    v
}

fn glue(t: BridgeTarget, f: [bool; 4], extra: Option<&str>) -> Result<String, String> {
    let mut exc = BTreeMap::new();
    exc.insert("MyError".to_string(), 100);
    generate_bridge_for_target_with_sites(
        t,
        "m.wasm",
        &[0, 97, 115, 109],
        &exports(extra),
        &BTreeSet::new(),
        f[0],
        f[1],
        &exc,
        &BTreeSet::new(),
        f[2],
        f[3],
        f[3].then_some(TWIN),
    )
    .map(|(g, _)| g)
}

/// The top-level names a configuration's glue declares, less the export wrappers (`k<i>`, `karr`,
/// and their `$`-spelled entries).
fn helper_names(g: &str) -> BTreeSet<String> {
    let wrappers: BTreeSet<String> = exports(None).into_iter().map(|e| e.name).collect();
    g.lines()
        .flat_map(top_level_declared_names)
        .filter(|n| !wrappers.contains(n) && !n.contains('$'))
        .collect()
}

#[test]
fn glue_names_derived_from_the_emitter_are_each_refused_as_a_def_name() {
    let mut union = BTreeSet::new();
    let (mut rows, mut refused, mut ordinary_ok) = (0, 0, 0);
    for (t, f) in configs() {
        let g = glue(t, f, None).expect("the stand-in exports collide with nothing");
        let names = helper_names(&g);
        for n in &names {
            rows += 1;
            let leaked: &'static str = Box::leak(n.clone().into_boxed_str());
            match glue(t, f, Some(leaked)) {
                Err(e) if e.starts_with(&format!("{GLUE_NAME_KEY}: `{n}`")) => refused += 1,
                other => panic!("{t:?} {f:?}: a def named `{n}` was not refused: {other:?}"),
            }
        }
        ordinary_ok += usize::from(glue(t, f, Some("ordinary_kernel")).is_ok());
        union.extend(names);
    }
    println!(
        "[glue-names] {} names over {} configurations: {}",
        union.len(),
        configs().len(),
        union.iter().cloned().collect::<Vec<_>>().join(" ")
    );
    println!("[glue-names] rows {rows}, refused with the key {refused}; ordinary def accepted in {ordinary_ok}/{}", configs().len());
    assert!(union.contains("__wasm") && union.contains("settleCall") && union.contains("pyAdd"));
    assert_eq!(ordinary_ok, configs().len());
}

/// PAIRED CONTROL: a helper added to the emitter (test build) and a def of that name: refused with
/// the key naming it, with no list edited; without the helper the same def is accepted.
#[test]
fn a_helper_added_later_is_covered_without_a_list() {
    let h = "__pyNewHelper";
    for (t, f) in configs() {
        assert!(
            glue(t, f, Some(h)).is_ok(),
            "{t:?} {f:?}: refused without the helper"
        );
        EXTRA_HELPER.with(|c| c.set(Some(h)));
        let r = glue(t, f, Some(h));
        EXTRA_HELPER.with(|c| c.set(None));
        let e = r.expect_err("a def named like the added helper must be refused");
        assert!(e.starts_with(&format!("{GLUE_NAME_KEY}: `{h}`")), "{e}");
    }
}
