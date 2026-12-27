//! 609c (spec 15-10-26-lib-builtin-subclass) I7 — THE native-lowering table.
//!
//! Every lowering the codegen emits from a STATIC kind (a parameter, return or variable annotation,
//! type inference, constructor provenance, `self` typing) is declared HERE, with the static kinds it
//! reads and therefore the builtin bases it assumes EXACT. An entry is **fact-dependent** when its
//! native form would skip a user override or misread a primitive box (`.length`, `===`, spreads,
//! native `for…of`, native renames, inline list mutators, bare arithmetic and comparison, bare
//! truthiness, float pre-formatting). A fact-dependent entry is emitted ONLY while the build fact
//! `subclass-possible(B)` (build_facts.rs, D5) is false for every base it assumes, or when the value
//! is EXACT by its own construction at that node (a literal, a display, a builtin whose result is
//! exactly B — never a binding); otherwise the site emits the dispatching form.
//!
//! The codegen reads static kinds ONLY through the three gated authorities in emit.rs
//! (`kind_at`, `cmp_kind_at`, `float_at`), each taking the `Lw` of the consuming lowering, so a
//! lowering cannot read a kind without naming its row here (an enum: a new consumer must add a
//! variant, i.e. a row). The raw authorities (`infer_type_raw`, `cmp_operand_kind_raw`,
//! `is_definitely_float_raw`) are reserved for type PROPAGATION (recording a binding's kind) and the
//! authorities' own recursion; `lowering_table_tests::raw_authorities_only_propagate` pins every raw
//! call site (the manifest check: a lowering added outside the table is RED).
//!
//! WASM auto-routing is NOT in this table and NOT fact-gated: its per-call exact-kind admission
//! (I8) sends a subclass instance to the JS twin (npm) or refuses it (pip), in every build.
//!
//! A module that emitted at least one fact-dependent entry for base B under a FALSE fact (from a
//! non-exact licence) registers "module M assumes no subclass of B" once at load (I7′, the
//! runtime's `__pySubAssume`), so a subclass created in another build is a LOUD
//! `cross-build:builtin-subclass` error instead of the silent C-S12 value.

/// The static kinds the three authorities answer (the coarse `JsInferredType` / `CmpOperandKind`
/// lattice, plus the `is_definitely_float` predicate).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StaticKind {
    List,
    Tuple,
    Set,
    Dict,
    /// `JsInferredType::Primitive` — int / bool / str / None (bool and None are not subclassable)
    Primitive,
    /// `JsInferredType::Float` and the `is_definitely_float` predicate
    Float,
    /// `CmpOperandKind::Num` — provably int / float / bool
    Num,
    /// `CmpOperandKind::Str` — provably str
    Str,
    /// ANY value: a lowering that assumes no builtin subclass of ANY base overrides a protocol
    /// every builtin implements alike (the f-string's `str()` for `format(x, '')`)
    Any,
}

impl StaticKind {
    /// The subclassable builtin bases a value of this static kind may be an instance of.
    pub fn bases(self) -> &'static [&'static str] {
        match self {
            StaticKind::List => &["list"],
            StaticKind::Tuple => &["tuple"],
            StaticKind::Set => &["set", "frozenset"],
            StaticKind::Dict => &["dict"],
            StaticKind::Primitive => &["int", "str"],
            StaticKind::Float => &["float"],
            StaticKind::Num => &["int", "float"],
            StaticKind::Str => &["str"],
            StaticKind::Any => crate::build_facts::SUBCLASSABLE_BASES,
        }
    }
}

/// One consuming lowering family (a row of the table).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Lw {
    TestTruthiness,
    AndOrTruthiness,
    NotTruthiness,
    CallGuardSkip,
    AugIndexBare,
    AugAttrStrictDict,
    DictAttrFlag,
    SubscriptCert,
    BareFloatArith,
    NativeSinkUnbox,
    LenRangeBound,
    AddConcat,
    EqIdentity,
    NeIdentity,
    UnaryFloat,
    UnaryNumBare,
    LenLength,
    AttrCallMiss,
    NonCallableWrap,
    MethodArityKeep,
    NativeRename,
    InlineListMethod,
    IterDictKeys,
    IterAsArray,
    BareCompare,
    FloatPreformat,
    FloatCtxFlag,
    StrInlineSpec,
    FStringStr,
    UnboundSetCall,
    IsIntegerInline,
    DictValueNoBrand,
}

pub struct Row {
    pub lw: Lw,
    pub kinds: &'static [StaticKind],
    pub fact_dependent: bool,
    pub what: &'static str,
}

use StaticKind as K;

pub const LOWERING_TABLE: &[Row] = &[
    Row { lw: Lw::TestTruthiness, kinds: &[K::Primitive], fact_dependent: true,
          what: "`if x:` / `while x:` bare JS truthiness for a Primitive test (a box is always JS-truthy; `__bool__`/`__len__` skipped)" },
    Row { lw: Lw::AndOrTruthiness, kinds: &[K::Primitive], fact_dependent: true,
          what: "value-position `and`/`or` as raw `&&`/`||`" },
    Row { lw: Lw::NotTruthiness, kinds: &[K::Primitive], fact_dependent: true,
          what: "`not x` as `!x`" },
    Row { lw: Lw::CallGuardSkip, kinds: &[K::List, K::Tuple, K::Set, K::Dict, K::Primitive, K::Float], fact_dependent: false,
          what: "the guarded-call site skips a typed receiver (the receiver's method lowering, itself a table row or a runtime twin, decides)" },
    Row { lw: Lw::AugIndexBare, kinds: &[K::List, K::Tuple], fact_dependent: true,
          what: "`a[i] OP= v` as a bare JS element access (skips `__getitem__`/`__setitem__`)" },
    Row { lw: Lw::AugAttrStrictDict, kinds: &[K::Dict], fact_dependent: false,
          what: "aug-assign on an attribute of a Dict receiver: the strict-dict flag (error kind only; a dict subclass is a dict)" },
    Row { lw: Lw::DictAttrFlag, kinds: &[K::Dict], fact_dependent: false,
          what: "pyBoundMethod's raise-on-absent flag for a Dict receiver (a dict subclass raises the same AttributeError)" },
    Row { lw: Lw::SubscriptCert, kinds: &[K::List, K::Tuple, K::Dict, K::Primitive, K::Float, K::Set], fact_dependent: false,
          what: "the subscript certificate's receiver kind: every typed receiver routes through pyGetItem (only a list LITERAL with an in-bounds int literal is native, and a literal is exact)" },
    Row { lw: Lw::BareFloatArith, kinds: &[K::Float], fact_dependent: true,
          what: "float OP float as `__pyF(__reqNum(a) OP __reqNum(b))` (skips `__add__`…, misreads a float box)" },
    Row { lw: Lw::NativeSinkUnbox, kinds: &[K::Float], fact_dependent: false,
          what: "a value crossing into a native JS sink unwraps through __pyJs for Float AND Unknown (every caller), so the kind decides nothing a subclass changes" },
    Row { lw: Lw::LenRangeBound, kinds: &[K::List], fact_dependent: true,
          what: "`len(xs)` of a List bounded to uint32 in the integer range analysis (a `__len__` override may exceed it)" },
    Row { lw: Lw::AddConcat, kinds: &[K::List, K::Set, K::Float], fact_dependent: true,
          what: "`a + b` as a spread concat / bare `+` (skips `__add__`/`__radd__`)" },
    Row { lw: Lw::EqIdentity, kinds: &[K::Primitive], fact_dependent: true,
          what: "`a == b` as `===` / its kind-specialised form (skips `__eq__`, misreads a box)" },
    Row { lw: Lw::NeIdentity, kinds: &[K::Primitive], fact_dependent: true,
          what: "`a != b` as `!==` (skips `__ne__`)" },
    Row { lw: Lw::UnaryFloat, kinds: &[K::Float], fact_dependent: true,
          what: "unary -/+ of a Float as `__pyF(-__reqNum(x))` (skips `__neg__`/`__pos__`)" },
    Row { lw: Lw::UnaryNumBare, kinds: &[K::Num], fact_dependent: true,
          what: "unary - of a Num as bare `(-x)`" },
    Row { lw: Lw::LenLength, kinds: &[K::List, K::Tuple], fact_dependent: true,
          what: "`len(xs)` as `xs.length` (skips `__len__`)" },
    Row { lw: Lw::AttrCallMiss, kinds: &[K::List, K::Dict, K::Set, K::Tuple, K::Primitive, K::Float], fact_dependent: false,
          what: "a method the runtime does not implement on a typed builtin receiver routes through __pyAttrCall (the dispatching form already; an Unknown receiver keeps the raw call)" },
    Row { lw: Lw::DictValueNoBrand, kinds: &[K::List, K::Tuple, K::Set, K::Dict, K::Primitive, K::Float], fact_dependent: true,
          what: "a dict literal / comprehension value statically a builtin value skips the brand test (a subclass defining `__call__` is callable)" },
    Row { lw: Lw::NonCallableWrap, kinds: &[K::List, K::Dict, K::Set, K::Tuple], fact_dependent: false,
          what: "wrap a call of a statically non-callable value in __pyCall (semantics-preserving either way)" },
    Row { lw: Lw::MethodArityKeep, kinds: &[K::List, K::Dict, K::Set, K::Tuple], fact_dependent: true,
          what: "a container method keeps its fixed-arity lowering (an override may take other arguments)" },
    Row { lw: Lw::NativeRename, kinds: &[K::List, K::Str], fact_dependent: true,
          what: "a str method renamed to its JS namesake (`.toUpperCase()`; misreads a box, skips an override)" },
    Row { lw: Lw::InlineListMethod, kinds: &[K::List], fact_dependent: true,
          what: "list clear/copy/append/extend/insert inlined (`.length = 0`, `.push`, `.splice`; skips an override)" },
    Row { lw: Lw::IterDictKeys, kinds: &[K::List, K::Set, K::Tuple, K::Dict], fact_dependent: true,
          what: "for-loop iterable: native `for…of` over a List/Tuple/str, `pyDictKeys` for a Dict (skips `__iter__`)" },
    Row { lw: Lw::IterAsArray, kinds: &[K::List, K::Tuple, K::Dict], fact_dependent: true,
          what: "comprehension source used as an array without pySeq (skips `__iter__`)" },
    Row { lw: Lw::BareCompare, kinds: &[K::Num], fact_dependent: true,
          what: "`a < b` (and <=, >, >=, ==) as the bare JS operator for two Num operands (skips `__lt__`…)" },
    Row { lw: Lw::FloatPreformat, kinds: &[K::Float], fact_dependent: true,
          what: "print/str/repr/f-string/format-spec of a definitely-float value pre-formatted through pyFormatFloat (skips `__repr__`/`__str__`/`__format__`)" },
    Row { lw: Lw::FloatCtxFlag, kinds: &[K::Float], fact_dependent: false,
          what: "the float-context flag of an arithmetic helper (selects CPython's error text only; the helper dispatches dunders)" },
    Row { lw: Lw::UnboundSetCall, kinds: &[K::Set], fact_dependent: true,
          what: "`set.m(a, ...)` rewritten to `a.m(...)` (a set subclass's `m` override would answer where CPython calls the builtin)" },
    Row { lw: Lw::FStringStr, kinds: &[K::Any], fact_dependent: true,
          what: "an f-string interpolation without a spec as `pyStr(x)` (CPython calls `format(x, '')`: a builtin subclass's `__format__` override)" },
    Row { lw: Lw::StrInlineSpec, kinds: &[K::Str], fact_dependent: true,
          what: "a str method inlined for a provably-str receiver" },
    Row { lw: Lw::IsIntegerInline, kinds: &[K::Num], fact_dependent: true,
          what: "`x.is_integer()` as `Number.isInteger(Number(x))` for ANY receiver (skips an int / float subclass's `is_integer`)" },
];

/// #737 r2: the rows whose KNOWN builtin kind selects the dispatching (or loud) form and whose
/// Unknown selects the raw one: `__pyCall` vs a raw call, `__pyAttrCall` vs the raw method call, the
/// raise-on-absent attribute flags, the certificate's receiver kind. A record of ANY binding that
/// reaches the read is evidence for the general form there, so these rows read the name's record
/// ungated (main's answer, byte for byte); every other row reads it through the union gate.
pub fn reads_ungated(lw: Lw) -> bool {
    !crate::test_faults::is_active("js_tk1_ungated_off")
        && matches!(
            lw,
            Lw::NonCallableWrap
                | Lw::AttrCallMiss
                | Lw::DictAttrFlag
                | Lw::AugAttrStrictDict
                | Lw::SubscriptCert
        )
}

pub fn row(lw: Lw) -> &'static Row {
    LOWERING_TABLE
        .iter()
        .find(|r| r.lw == lw)
        .unwrap_or_else(|| panic!("lowering {lw:?} has no LOWERING_TABLE row"))
}

/// Is `lw` keyed on the build fact (the table's `fact_dependent`)? The test fault
/// `js_609c_unkey_len_length` (TEST BUILDS ONLY) un-keys the `LenLength` row: V5 control (a), the
/// mutant whose subclass-in-build rows must go RED.
pub fn keyed(lw: Lw) -> bool {
    if lw == Lw::LenLength && crate::test_faults::is_active("js_609c_unkey_len_length") {
        return false;
    }
    row(lw).fact_dependent
}

#[cfg(test)]
mod lowering_table_tests {
    use super::*;

    #[test]
    fn every_lowering_has_exactly_one_row() {
        use std::collections::HashSet;
        let mut seen = HashSet::new();
        for r in LOWERING_TABLE {
            assert!(seen.insert(r.lw), "duplicate row for {:?}", r.lw);
            assert!(
                !r.kinds.is_empty(),
                "{:?}: a row names the kinds it reads",
                r.lw
            );
        }
    }

    /// The raw-authority partition over an emit.rs source text: every `*_raw(` call outside the
    /// authorities, the gated wrappers and the PROPAGATION sites (recording a binding's kind).
    fn raw_calls_outside_table(src: &str) -> Vec<String> {
        const ALLOWED: &[&str] = &[
            "infer_type_raw",
            "cmp_operand_kind_raw",
            "is_definitely_float_raw",
            "is_definitely_number",
            "kind_at",
            "kind_peek",
            "cmp_kind_at",
            "float_at",
            // propagation: the kind RECORDED for a binding (gated again where it is read)
            "emit_assign",
        ];
        let mut fn_name = String::new();
        let mut bad = Vec::new();
        for (i, line) in src.lines().enumerate() {
            let t = line.trim_start();
            if t.starts_with("#[cfg(test)]") {
                break;
            }
            if let Some(rest) = t.strip_prefix("fn ").or_else(|| t.strip_prefix("pub fn ")) {
                fn_name = rest.split(['(', '<']).next().unwrap_or("").to_string();
            }
            if t.starts_with("//") {
                continue;
            }
            for raw in [
                "infer_type_raw(",
                "cmp_operand_kind_raw(",
                "is_definitely_float_raw(",
            ] {
                if line.contains(raw)
                    && !t.starts_with("fn ")
                    && !ALLOWED.contains(&fn_name.as_str())
                {
                    bad.push(format!("emit.rs:{}: {} in `{}`", i + 1, raw, fn_name));
                }
            }
        }
        bad
    }

    /// The manifest check (V5 control (c)): a lowering that reads a RAW kind authority is outside
    /// the table: RED.
    #[test]
    fn raw_authorities_only_propagate() {
        let bad = raw_calls_outside_table(include_str!("emit.rs"));
        assert!(
            bad.is_empty(),
            "a raw static-kind authority is read outside the lowering table (route it through \
             kind_at/cmp_kind_at/float_at with its Lw row, or list a PROPAGATION site):\n{}",
            bad.join("\n")
        );
    }

    /// Paired NEGATIVE control of the manifest check: a planted lowering that reads
    /// `infer_type_raw` directly (an unlisted lowering) is reported.
    #[test]
    fn manifest_check_catches_an_unlisted_lowering() {
        let planted = format!(
            "{}\n    fn emit_planted_len(&mut self, e: &Expr) {{\n        if matches!(self.infer_type_raw(e), JsInferredType::List) {{ self.write(\".length\"); }}\n    }}\n",
            include_str!("emit.rs").split("#[cfg(test)]").next().unwrap()
        );
        let bad = raw_calls_outside_table(&planted);
        assert_eq!(bad.len(), 1, "{bad:?}");
        assert!(bad[0].contains("emit_planted_len"), "{bad:?}");
    }

    /// #737: every read of a name's kind RECORD (`local_types`, `local_cmp_kinds`) outside the gated
    /// readers (`lookup_type` / `lookup_cmp_kind`, which keep a record only where every binding that
    /// can reach the read has that kind), the writers, the scope push / pop and the readers of a
    /// record's PRESENCE (which choose no fast form).
    /// The emitter's source up to its unit-test module (`#[cfg(test)]` then `mod tests`): an item
    /// marked `#[cfg(test)]` earlier in the file does not end the scan.
    fn emitter_body(src: &str) -> &str {
        src.find("\n#[cfg(test)]\nmod tests")
            .map_or(src, |i| &src[..i])
    }

    fn record_reads_outside_gate(src: &str) -> Vec<String> {
        const ALLOWED: &[&str] = &[
            "lookup_type",
            "lookup_cmp_kind",
            "name_kind_union",
            "record_type",
            "record_cmp_kind",
            "push_scope",
            "pop_scope",
            // presence only: an annotation-only receiver; #728's binding test of the class walk
            "receiver_annotation_only",
            "lookup_prim_classes_outward",
        ];
        let mut fn_name = String::new();
        let mut bad = Vec::new();
        for (i, line) in emitter_body(src).lines().enumerate() {
            let t = line.trim_start();
            if let Some(rest) = t.strip_prefix("fn ").or_else(|| t.strip_prefix("pub fn ")) {
                fn_name = rest.split(['(', '<']).next().unwrap_or("").to_string();
            }
            if t.starts_with("//") {
                continue;
            }
            for rec in ["self.local_types", "self.local_cmp_kinds"] {
                if line.contains(rec) && !ALLOWED.contains(&fn_name.as_str()) {
                    bad.push(format!("emit.rs:{}: {} in `{}`", i + 1, rec, fn_name));
                }
            }
        }
        bad
    }

    /// #737: a lowering reads a name's kind only through the gated readers: RED otherwise.
    #[test]
    fn test_737_name_kind_records_read_only_through_the_gate() {
        let bad = record_reads_outside_gate(include_str!("emit.rs"));
        assert!(
            bad.is_empty(),
            "a name's kind record is read outside lookup_type / lookup_cmp_kind (the record of one \
             binding would be trusted where other bindings reach the read):\n{}",
            bad.join("\n")
        );
    }

    /// Paired NEGATIVE control: a planted lowering that reads `local_types` directly, placed at the
    /// END of the emitter (after every earlier `#[cfg(test)]` item), is reported.
    #[test]
    fn test_737_record_scan_catches_a_direct_read() {
        let planted = format!(
            "{}\n    fn emit_planted_truth(&mut self, n: &str) {{\n        if self.local_types.last().and_then(|m| m.get(n)).is_some() {{ self.write(\"bare\"); }}\n    }}\n",
            emitter_body(include_str!("emit.rs"))
        );
        let bad = record_reads_outside_gate(&planted);
        assert_eq!(bad.len(), 1, "{bad:?}");
        assert!(bad[0].contains("emit_planted_truth"), "{bad:?}");
    }
}
