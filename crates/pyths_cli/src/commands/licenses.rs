//! `pyths licenses` (#534, requirements §4.7): print every third-party notice this binary embeds.
//!
//! The binary statically links the crates inventoried in `third_party/` and embeds the CORE-MATH blob
//! (a "copy or substantial portion" of CORE-MATH and musl, which it splices into emitted modules), so
//! the binary itself carries the notices. The source is `include_str!` of the COMMITTED generated
//! notice file, so the binary cannot drift from the wheel's `THIRD_PARTY_NOTICES.md`.

/// The generated notices (`scripts/gen_third_party_notices.py`), byte-for-byte.
pub const THIRD_PARTY_NOTICES: &str =
    include_str!("../../../../third_party/THIRD_PARTY_NOTICES.md");

pub fn run() -> Result<(), Box<dyn std::error::Error>> {
    use std::io::Write;
    let mut out = std::io::stdout().lock();
    out.write_all(THIRD_PARTY_NOTICES.as_bytes())?;
    out.flush()?;
    Ok(())
}
