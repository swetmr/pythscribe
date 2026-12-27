//! M-1 (validation 3.0): each `fault-<name>` Cargo feature compiles ONE planted wrong method into the engine; the
//! `sre_diff` binary built with it runs the named witnesses and reports which faults it carries (`faults`). A release
//! build carries none (V-C0 searches for this module's marker, `PYTHS_SRE_FAULT_SELECTOR`, in the shipped artifacts).
#[cfg(any(
    feature = "fault-c4-range-uni-ignore",
    feature = "fault-c27-z-literal",
    feature = "fault-c28-range-pos",
    feature = "fault-c39-overflow-as-error",
    feature = "fault-c45-alloc",
    feature = "fault-c1-digit-ascii",
    feature = "fault-c2-at-end",
    feature = "fault-c3-literal-rule",
    feature = "fault-c5-es-empty-iteration",
    feature = "fault-c6-advance-one",
    feature = "fault-c7-split-drops-groups",
    feature = "fault-c10-match-as-search",
    feature = "fault-c17-groupref-empty",
    feature = "fault-c18-reset-marks",
    feature = "fault-c19-assert-no-back",
    feature = "fault-c34-no-must-advance",
    feature = "fault-c43-simple-upper",
    feature = "fault-casefix-cap1",
    feature = "fault-casefix-ignore-neg"
))]
pub const PYTHS_SRE_FAULT_SELECTOR: &str = "PYTHS_SRE_FAULT_SELECTOR";

/// The compiled faults, by name.
pub const FAULTS: &[&str] = &[
    #[cfg(feature = "fault-c4-range-uni-ignore")]
    "c4-range-uni-ignore",
    #[cfg(feature = "fault-c27-z-literal")]
    "c27-z-literal",
    #[cfg(feature = "fault-c28-range-pos")]
    "c28-range-pos",
    #[cfg(feature = "fault-c39-overflow-as-error")]
    "c39-overflow-as-error",
    #[cfg(feature = "fault-c45-alloc")]
    "c45-alloc",
    #[cfg(feature = "fault-c1-digit-ascii")]
    "c1-digit-ascii",
    #[cfg(feature = "fault-c2-at-end")]
    "c2-at-end",
    #[cfg(feature = "fault-c3-literal-rule")]
    "c3-literal-rule",
    #[cfg(feature = "fault-c5-es-empty-iteration")]
    "c5-es-empty-iteration",
    #[cfg(feature = "fault-c6-advance-one")]
    "c6-advance-one",
    #[cfg(feature = "fault-c7-split-drops-groups")]
    "c7-split-drops-groups",
    #[cfg(feature = "fault-c10-match-as-search")]
    "c10-match-as-search",
    #[cfg(feature = "fault-c17-groupref-empty")]
    "c17-groupref-empty",
    #[cfg(feature = "fault-c18-reset-marks")]
    "c18-reset-marks",
    #[cfg(feature = "fault-c19-assert-no-back")]
    "c19-assert-no-back",
    #[cfg(feature = "fault-c34-no-must-advance")]
    "c34-no-must-advance",
    #[cfg(feature = "fault-c43-simple-upper")]
    "c43-simple-upper",
    #[cfg(feature = "fault-casefix-cap1")]
    "casefix-cap1",
    #[cfg(feature = "fault-casefix-ignore-neg")]
    "casefix-ignore-neg",
];
