use std::fs;
use std::path::Path;
use std::process::Command;

pub struct OptimizeResult {
    pub size_before: usize,
    pub size_after: usize,
    /// Optimization level applied (`"Os"`, `"O2"`, `"O3"`, etc.).
    pub level: &'static str,
    /// The optimized, marker-bearing module bytes. Round-5: this function
    /// NEVER writes the destination itself — the caller places these bytes
    /// through its fd-verified safe writer (`OutputPlan::rewrite`), so the
    /// final placement gets the same no-follow + ownership-on-fd guarantees
    /// as every other generated output (the old `fs::rename` over the target
    /// silently replaced whatever was there).
    pub optimized: Vec<u8>,
}

/// `wasm-opt` optimization profile. PythScribe ships for the web, so
/// `Size` (the `-Os` flag) is the production default. `Speed` (`-O2`)
/// can be useful for compute-heavy WASM workloads. `Aggressive` (`-O3`)
/// is rarely the right tradeoff — it's slower to optimize and the
/// extra reduction usually doesn't beat `-Os` for bundle bytes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OptLevel {
    Size,
    Speed,
    Aggressive,
}

/// WASM feature flags passed to EVERY `wasm-opt` invocation, in this order.
///
/// `--enable-mutable-globals`: the compiler INTENTIONALLY exports MUTABLE
/// globals (`__heap_ptr` / `__err_code` / `__ovf` / `__refuse`, see `emit.rs` — the JS FFI
/// reads and resets them around each call). Exporting a mutable global is the
/// post-MVP `mutable-globals` feature; binaryen builds that do not enable it by
/// default (e.g. version_105 — Ubuntu jammy's apt `binaryen`) REFUSE the
/// module outright:
///
/// ```text
/// [wasm-validator error in module] unexpected true: Exported global cannot be mutable, on global$0
/// Fatal: error validating input
/// ```
///
/// Newer builds (version_116+, version_123) enable it by default, so the flag
/// is a no-op there (byte-identical output) and load-bearing on older ones.
///
/// TWO-COPIES CONTRACT: `pythscribe/build/optimizer.py::WASM_OPT_FEATURE_FLAGS`
/// mirrors this list VERBATIM and `wasm_opt_argv` there mirrors
/// [`wasm_opt_argv`] here; `tests/pythscribe/test_wheel_m3_optimizer.py`
/// (F10) parses this constant out of this file and drives BOTH shipped passes
/// through a logging stub to assert the argv shapes are identical.
pub const WASM_OPT_FEATURE_FLAGS: &[&str] = &["--enable-mutable-globals"];

/// The exact `wasm-opt` argv (after the program): the positional contract
/// `<level> <input> -o <output>` FIRST, then [`WASM_OPT_FEATURE_FLAGS`]. The
/// feature flags trail on purpose — the positional prefix is a stable contract
/// that wrappers/stubs key on by position (`$2`/`%~2` = input, `$4`/`%~4` =
/// output), and binaryen accepts options anywhere on the line.
pub fn wasm_opt_argv(level: OptLevel, input: &str, output: &str) -> Vec<String> {
    let mut argv = vec![
        level.flag().to_string(),
        input.to_string(),
        "-o".to_string(),
        output.to_string(),
    ];
    argv.extend(WASM_OPT_FEATURE_FLAGS.iter().map(|f| f.to_string()));
    argv
}

impl OptLevel {
    fn flag(&self) -> &'static str {
        match self {
            OptLevel::Size => "-Os",
            OptLevel::Speed => "-O2",
            OptLevel::Aggressive => "-O3",
        }
    }

    fn label(&self) -> &'static str {
        match self {
            OptLevel::Size => "Os",
            OptLevel::Speed => "O2",
            OptLevel::Aggressive => "O3",
        }
    }
}

// ---------------------------------------------------------------------------
// Generated-ownership marker for `.wasm` outputs (SEC round-4)
//
// A `.wasm` cannot carry a `//` comment marker, so earlier rounds either
// (a) refused every rebuild of the tool's OWN `.wasm` without `--force`, or
// (b) authorized the overwrite from a sibling's freshness — which let a fresh
// primary destroy an unowned pre-existing file. The root fix: the module
// itself carries ownership, as a WASM *custom section* (id 0, name
// `pythscribe.generated`, contents verified too — an empty section with the
// right name does not count). Custom sections are ignored by every engine
// and validator, may appear after any other section, and can be verified on
// the SAME file descriptor the writer later truncates. `wasm-opt`
// round-trips them; if a binaryen version ever drops the section,
// `run_wasm_opt_at` re-appends it inside the private directory.
//
// WHAT THIS MARKER IS — AND IS NOT (round-5 reframe): it is ACCIDENT
// PREVENTION — it keeps the compiler from clobbering a `.wasm` a human (or
// another tool) put at the destination. It is NOT a security boundary
// against a malicious local process: anyone who can write the build
// directory can append this section and "forge" ownership — and could
// equally write the destination directly. That adversary is out of scope
// for any marker scheme and belongs to filesystem permissions / the OS
// trust boundary (docs/security.md §1/§6). Verifying the contents merely
// raises the ACCIDENTAL-collision bar (a foreign tool that happens to use
// the same section name); it does not and cannot defeat deliberate forgery.
// ---------------------------------------------------------------------------

/// Name of the ownership custom section embedded in every generated `.wasm`.
pub const GENERATED_SECTION_NAME: &str = "pythscribe.generated";

/// Contents of the ownership custom section.
const GENERATED_SECTION_CONTENTS: &[u8] = b"@generated by PythScribe";

fn push_leb128_u32(mut v: u32, out: &mut Vec<u8>) {
    loop {
        let byte = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(byte);
            break;
        }
        out.push(byte | 0x80);
    }
}

/// Read a LEB128 u32 at `pos`. Returns `(value, bytes_consumed)` or `None`
/// on truncated/oversized input (never panics on malformed bytes).
fn read_leb128_u32(bytes: &[u8], pos: usize) -> Option<(u32, usize)> {
    let mut result: u32 = 0;
    let mut shift = 0u32;
    for (i, &b) in bytes.get(pos..)?.iter().enumerate().take(5) {
        result |= u32::from(b & 0x7f) << shift;
        if b & 0x80 == 0 {
            return Some((result, i + 1));
        }
        shift += 7;
    }
    None
}

/// The encoded ownership custom section (id 0 + size + name + contents).
pub fn generated_marker_section() -> Vec<u8> {
    let name = GENERATED_SECTION_NAME.as_bytes();
    let mut payload = Vec::with_capacity(name.len() + GENERATED_SECTION_CONTENTS.len() + 4);
    push_leb128_u32(name.len() as u32, &mut payload);
    payload.extend_from_slice(name);
    payload.extend_from_slice(GENERATED_SECTION_CONTENTS);
    let mut section = Vec::with_capacity(payload.len() + 6);
    section.push(0u8); // custom section id
    push_leb128_u32(payload.len() as u32, &mut section);
    section.extend_from_slice(&payload);
    section
}

/// Append the ownership marker section to a WASM module (idempotent).
pub fn append_generated_marker(bytes: &mut Vec<u8>) {
    if !has_generated_marker(bytes) {
        bytes.extend_from_slice(&generated_marker_section());
    }
}

/// Does this byte stream look like a WASM module that carries the PythScribe
/// ownership custom section? Fail-closed: malformed input returns `false`.
pub fn has_generated_marker(bytes: &[u8]) -> bool {
    if bytes.len() < 8 || &bytes[0..4] != b"\0asm" {
        return false;
    }
    let mut i = 8; // past magic + version
    while i < bytes.len() {
        let id = bytes[i];
        i += 1;
        let Some((size, n)) = read_leb128_u32(bytes, i) else {
            return false;
        };
        i += n;
        let Some(end) = i.checked_add(size as usize) else {
            return false;
        };
        if end > bytes.len() {
            return false;
        }
        if id == 0 {
            if let Some((name_len, m)) = read_leb128_u32(bytes, i) {
                let name_start = i + m;
                if let Some(name_end) = name_start.checked_add(name_len as usize) {
                    if name_end <= end
                        && &bytes[name_start..name_end] == GENERATED_SECTION_NAME.as_bytes()
                        // Round-5: the CONTENTS must match too — an empty (or
                        // differently-filled) section with our name is not
                        // ours. This raises the accidental-collision bar only;
                        // it is NOT forgery-proof (see the reframe above).
                        && &bytes[name_end..end] == GENERATED_SECTION_CONTENTS
                    {
                        return true;
                    }
                }
            }
        }
        i = end;
    }
    false
}

// ---------------------------------------------------------------------------
// Spine 2.7a M-C (plan `plans/PLAN_spine_2_7a.md` §1.7): the ONE section rule of the
// optimizer round-trip. The Python pass (`pythscribe/build/optimizer.py::_preserve_sections`)
// is the second copy; both are bound to ONE committed verdict table over ONE fixture set
// (`tests/fixtures/abi_optimizer_verdicts.json`). No constant section is ever appended: after
// 2.7a the `pyths.abi` payload carries per-module `exports` rows, so only the INPUT's own
// section is the truth.
// ---------------------------------------------------------------------------

/// The custom sections the optimizer must carry across, in re-append order (mirrored by
/// `optimizer.py::PRESERVED_SECTIONS`): the ownership marker, the ABI section, and the binding inventory the
/// loader reads to run a function as WASM (#634; `compile.rs` appends it before this pass runs).
pub const PRESERVED_SECTIONS: [&str; 3] = [
    GENERATED_SECTION_NAME,
    crate::abi::ABI_SECTION_NAME,
    crate::bindings::BINDINGS_SECTION_NAME,
];

/// Why a candidate is not adopted. `reason_id` is the verdict-table spelling (`refuse:<id>`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// the input (`"input"`) or the candidate (`"candidate"`) is not a well-formed section stream.
    Malformed(&'static str),
    /// the INPUT carries no such section: the compiler emitted it wrong (never fixed here).
    InputMissing(&'static str),
    /// the INPUT carries two or more: ambiguous (never fixed here).
    InputDuplicate(&'static str),
    /// the candidate carries one, with a payload different from the input's.
    Altered(&'static str),
    /// the candidate carries two or more (a reader keeping one of them could pick a stale one).
    Duplicate(&'static str),
}

impl Refusal {
    pub fn reason_id(&self) -> &'static str {
        match self {
            Refusal::Malformed(_) => "malformed",
            Refusal::InputMissing(_) => "input-missing",
            Refusal::InputDuplicate(_) => "input-duplicate",
            Refusal::Altered(_) => "altered",
            Refusal::Duplicate(_) => "duplicate",
        }
    }
}

impl std::fmt::Display for Refusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Refusal::Malformed(which) => write!(
                f,
                "the {which} module is not a well-formed WebAssembly section stream; output refused"
            ),
            Refusal::InputMissing(n) => write!(
                f,
                "the compiled module carries no `{n}` custom section (the compiler emitted it wrong); output refused"
            ),
            Refusal::InputDuplicate(n) => write!(
                f,
                "the compiled module carries more than one `{n}` custom section (ambiguous); output refused"
            ),
            Refusal::Altered(n) => {
                write!(f, "wasm-opt altered the `{n}` custom section; output refused")
            }
            Refusal::Duplicate(n) => write!(
                f,
                "wasm-opt output carries more than one `{n}` custom section (ambiguous); output refused"
            ),
        }
    }
}

/// One custom section: its name, its RAW encoded bytes (id + size + payload) and its payload
/// (the bytes after the name — the one equality the rule compares; the LEB header is not).
struct RawCustom<'a> {
    name: &'a [u8],
    raw: &'a [u8],
    payload: &'a [u8],
}

/// Every custom section of `bytes`, STRICT: `None` on any malformed framing.
fn custom_sections_strict(bytes: &[u8]) -> Option<Vec<RawCustom<'_>>> {
    if bytes.len() < 8 || &bytes[0..4] != b"\0asm" {
        return None;
    }
    let mut out = Vec::new();
    let mut i = 8;
    while i < bytes.len() {
        let start = i;
        let id = bytes[i];
        let (size, n) = read_leb128_u32(bytes, i + 1)?;
        let body = i + 1 + n;
        let end = body.checked_add(size as usize)?;
        if end > bytes.len() {
            return None;
        }
        if id == 0 {
            let (name_len, m) = read_leb128_u32(bytes, body)?;
            let name_end = (body + m).checked_add(name_len as usize)?;
            // a custom-section name must be UTF-8 (the wasm spec); the Python copy decodes every name,
            // so a non-UTF-8 one is malformed in BOTH copies (review r1 SF4, fixture `f`)
            if name_end > end || std::str::from_utf8(&bytes[body + m..name_end]).is_err() {
                return None;
            }
            out.push(RawCustom {
                name: &bytes[body + m..name_end],
                raw: &bytes[start..end],
                payload: &bytes[name_end..end],
            });
        }
        i = end;
    }
    Some(out)
}

/// THE rule (§1.7), per [`PRESERVED_SECTIONS`] name, in order: the INPUT must carry exactly one
/// (0 → [`Refusal::InputMissing`], ≥2 → [`Refusal::InputDuplicate`]); a CANDIDATE with 0 gets the
/// INPUT's raw section re-appended; 1 with an equal PAYLOAD is kept; 1 with a different payload →
/// [`Refusal::Altered`]; ≥2 → [`Refusal::Duplicate`]. Returns the final bytes.
pub fn preserve_sections(input: &[u8], candidate: &[u8]) -> Result<Vec<u8>, Refusal> {
    let ins = custom_sections_strict(input).ok_or(Refusal::Malformed("input"))?;
    let outs = custom_sections_strict(candidate).ok_or(Refusal::Malformed("candidate"))?;
    let mut fin = candidate.to_vec();
    for name in PRESERVED_SECTIONS {
        let named = |v: &[RawCustom<'_>]| -> Vec<(Vec<u8>, Vec<u8>)> {
            v.iter()
                .filter(|s| s.name == name.as_bytes())
                .map(|s| (s.raw.to_vec(), s.payload.to_vec()))
                .collect()
        };
        let in_named = named(&ins);
        let (in_raw, in_payload) = match &in_named[..] {
            [one] => one,
            [] => return Err(Refusal::InputMissing(name)),
            _ => return Err(Refusal::InputDuplicate(name)),
        };
        match &named(&outs)[..] {
            [] => fin.extend_from_slice(&reappend_bytes(name, in_raw)),
            [(_, p)] if p == in_payload => {}
            [_] => return Err(Refusal::Altered(name)),
            _ => return Err(Refusal::Duplicate(name)),
        }
    }
    Ok(fin)
}

/// The section re-appended for `name`: the INPUT's raw section. Test-faults builds only:
/// `constant_section_reappend` restores the pre-2.7a bug (the rows-less CONSTANT `pyths.abi`).
fn reappend_bytes(name: &str, input_raw: &[u8]) -> Vec<u8> {
    #[cfg(feature = "test-faults")]
    if name == crate::abi::ABI_SECTION_NAME
        && crate::test_faults::active().as_deref() == Some("constant_section_reappend")
    {
        return crate::abi::abi_section_bytes();
    }
    let _ = name;
    input_raw.to_vec()
}

/// The private per-invocation directory for wasm-opt output: OS-RNG name,
/// exclusive creation, and on unix an EXPLICIT mode 0700 handed to mkdir
/// itself (tempfile's default dir mode is umask-dependent — a permissive
/// umask must not reopen the window this dir exists to close). RAII: drop
/// removes the directory AT ITS RECORDED PATHNAME on every exit path.
/// Honest scope: the cleanup is pathname-based, not bound to the directory
/// the handle created — see the caveat on [`run_wasm_opt_at`].
fn private_dir_in(parent: &Path) -> std::io::Result<tempfile::TempDir> {
    let mut builder = tempfile::Builder::new();
    builder.prefix(".pyths-opt-");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        builder.permissions(std::fs::Permissions::from_mode(0o700));
    }
    builder.tempdir_in(parent)
}

/// Run `wasm-opt` (already resolved to an absolute path by the caller — the
/// ONE exe resolver, `pyths_cli::commands::procutil::resolve_program`) at the
/// requested level, reading the module at `wasm_path` and RETURNING the
/// optimized bytes. This function never touches the destination: the caller
/// places the result through the fd-verified safe writer
/// (`OutputPlan::rewrite`), which binds the placement to the identity of the
/// file that same invocation wrote and re-proves the ownership section on
/// the writing fd (round-5/6; there is no rename step). The placement is an
/// in-place truncate + write on a verified handle — atomicity is NOT
/// claimed: a failure mid-write (e.g. ENOSPC) can leave a partial `.wasm`.
/// A partial module has lost its ownership section, so the next build
/// refuses it with an explicit error (fixed by `--force` or deleting it) —
/// never silently trusts it (see docs/known-limitations.md).
///
/// Returns `Ok(None)` when the binary fails its `--version` probe (treated as
/// "not usable"; the build proceeds with the unoptimized module).
///
/// ## P2 (CWE-59/73) root fix — private per-invocation directory
///
/// `wasm-opt -o` reopens its output BY PATH, so any predictable or
/// world-readable location is swappable by a local watcher between our create
/// and wasm-opt's open. The output therefore lands inside a
/// [`tempfile::TempDir`] created next to the target:
///
///   * **unpredictable name** — `tempfile` draws it from the OS RNG, so a
///     watcher cannot pre-create or guess it;
///   * **0700 atomically** — the mode is applied at `mkdir` time on unix
///     (no create-then-chmod window, immune to a permissive umask);
///   * **RAII cleanup on every exit path** (spawn error, wasm-opt failure,
///     success). Honest scope: the `TempDir` destructor removes whatever is
///     AT ITS RECORDED PATHNAME — it is not identity-bound to the directory
///     it created. An adversary who renames the private dir away can make
///     the original leak and the removal target a successor at that name;
///     such an adversary already has write access to the build directory,
///     which is the OS-permission trust boundary (docs/security.md §6), and
///     the 0700 mode plus RNG name keep the dir's CONTENTS private
///     regardless.
///
/// The PythScribe ownership custom section is re-appended inside the private
/// dir first if wasm-opt stripped it, so the returned bytes always prove
/// their own provenance.
pub fn run_wasm_opt_at(
    wasm_opt: &Path,
    wasm_path: &str,
    level: OptLevel,
) -> Result<Option<OptimizeResult>, String> {
    let check = Command::new(wasm_opt).arg("--version").output();
    if check.is_err() {
        return Ok(None);
    }

    let size_before = fs::metadata(wasm_path)
        .map_err(|e| format!("Cannot read {}: {}", wasm_path, e))?
        .len() as usize;

    let parent = Path::new(wasm_path)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let opt_dir = private_dir_in(parent)
        .map_err(|e| format!("cannot create private wasm-opt directory: {}", e))?;
    let opt_path = opt_dir.path().join("out.wasm");
    let opt_path_str = opt_path.to_string_lossy().to_string();

    // Any early return below (spawn error, non-zero exit, IO failure) drops
    // `opt_dir`, whose destructor removes the directory at its recorded path
    // — cleanup cannot be skipped on any exit path (pathname-based, not
    // identity-bound; see the doc comment above for the honest scope).
    // The ONE argv builder (mirrored verbatim by the Python pass) — the feature
    // flags it appends are REQUIRED on binaryen builds that reject exported
    // mutable globals by default; see `WASM_OPT_FEATURE_FLAGS`.
    let result = Command::new(wasm_opt)
        .args(wasm_opt_argv(level, wasm_path, &opt_path_str))
        .output()
        .map_err(|e| format!("Failed to run wasm-opt: {}", e))?;

    if !result.status.success() {
        let stderr = String::from_utf8_lossy(&result.stderr);
        return Err(format!("wasm-opt failed: {}", stderr));
    }

    // Preserve the ownership + `pyths.abi` custom sections across the optimize
    // round-trip through the ONE rule (`preserve_sections`, spine 2.7a §1.7): the
    // INPUT's own section is re-appended if stripped, never a constant (the input's
    // `pyths.abi` carries per-module `exports` rows); an altered / duplicated section,
    // or an input that does not carry exactly one, REFUSES — the `Err` keeps the
    // original module (the caller never places it). The file lives inside our 0700
    // private dir, so a plain read here is race-free. No rename: the caller performs
    // the fd-verified placement.
    let input = fs::read(wasm_path).map_err(|e| format!("Cannot read {}: {}", wasm_path, e))?;
    let candidate =
        fs::read(&opt_path).map_err(|e| format!("Cannot read wasm-opt output: {}", e))?;
    let optimized = preserve_sections(&input, &candidate).map_err(|r| r.to_string())?;

    let size_after = optimized.len();
    Ok(Some(OptimizeResult {
        size_before,
        size_after,
        level: level.label(),
        optimized,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn opt_level_flags_match_wasm_opt_documented_options() {
        assert_eq!(OptLevel::Size.flag(), "-Os");
        assert_eq!(OptLevel::Speed.flag(), "-O2");
        assert_eq!(OptLevel::Aggressive.flag(), "-O3");
    }

    #[test]
    fn wasm_opt_argv_is_positional_contract_then_feature_flags() {
        // The exact line the Python mirror (`optimizer.py::wasm_opt_argv`)
        // must reproduce: `<level> <in> -o <out> --enable-mutable-globals`.
        // Positions 0..4 are the stable contract stubs key on; the feature
        // flags TRAIL. Dropping the flag (the pre-fix argv) -> RED here, and
        // RED on binaryen version_105 ("Exported global cannot be mutable").
        assert_eq!(
            wasm_opt_argv(OptLevel::Size, "in.wasm", "out.wasm"),
            vec![
                "-Os",
                "in.wasm",
                "-o",
                "out.wasm",
                "--enable-mutable-globals"
            ]
        );
        assert_eq!(WASM_OPT_FEATURE_FLAGS, &["--enable-mutable-globals"]);
        assert_eq!(
            wasm_opt_argv(OptLevel::Speed, "a", "b")[0],
            "-O2",
            "the level flag stays the first positional"
        );
    }

    #[test]
    fn opt_level_labels_are_short_and_distinctive() {
        // Labels surface in CLI verbose output; must be short and
        // unambiguous.
        assert_eq!(OptLevel::Size.label(), "Os");
        assert_eq!(OptLevel::Speed.label(), "O2");
        assert_eq!(OptLevel::Aggressive.label(), "O3");
    }

    /// A minimal valid WASM module: magic + version, no sections.
    fn empty_module() -> Vec<u8> {
        b"\0asm\x01\0\0\0".to_vec()
    }

    #[test]
    fn marker_roundtrip_on_minimal_module() {
        let mut m = empty_module();
        assert!(!has_generated_marker(&m));
        append_generated_marker(&mut m);
        assert!(has_generated_marker(&m));
        // Idempotent — appending again does not grow the module.
        let len = m.len();
        append_generated_marker(&mut m);
        assert_eq!(m.len(), len);
    }

    #[test]
    fn marked_module_still_validates() {
        // The custom section must not break consumers: wasmparser's validator
        // accepts the marked module.
        let mut m = empty_module();
        append_generated_marker(&mut m);
        wasmparser::Validator::new()
            .validate_all(&m)
            .expect("marked module must remain valid WASM");
    }

    #[test]
    fn marker_survives_a_following_section() {
        // Marker detection walks ALL sections, not just the last one.
        let mut m = empty_module();
        append_generated_marker(&mut m);
        // Append another (unknown-name) custom section after ours.
        let mut trailing = vec![0u8];
        let name = b"other.section";
        let mut payload = Vec::new();
        push_leb128_u32(name.len() as u32, &mut payload);
        payload.extend_from_slice(name);
        push_leb128_u32(payload.len() as u32, &mut trailing);
        trailing.extend_from_slice(&payload);
        m.extend_from_slice(&trailing);
        assert!(has_generated_marker(&m));
    }

    #[test]
    fn empty_section_with_our_name_is_not_ours() {
        // Round-5: `00 15 14 "pythscribe.generated"` — an empty, valid custom
        // section bearing our NAME but no contents — must not count as ours
        // (accidental-collision bar; deliberate forgery stays out of scope).
        let mut m = empty_module();
        let name = GENERATED_SECTION_NAME.as_bytes();
        let mut payload = Vec::new();
        push_leb128_u32(name.len() as u32, &mut payload);
        payload.extend_from_slice(name);
        let mut sec = vec![0u8];
        push_leb128_u32(payload.len() as u32, &mut sec);
        sec.extend_from_slice(&payload);
        m.extend_from_slice(&sec);
        assert!(!has_generated_marker(&m));
        // The real section (name + contents) still verifies.
        append_generated_marker(&mut m);
        assert!(has_generated_marker(&m));
    }

    #[test]
    fn marker_check_fails_closed_on_garbage() {
        assert!(!has_generated_marker(b""));
        assert!(!has_generated_marker(b"not wasm at all"));
        assert!(!has_generated_marker(
            b"\0asm\x01\0\0\0\x00\xff\xff\xff\xff\xff"
        )); // truncated/oversized section
            // A DIFFERENT custom section name is not ours.
        let mut m = empty_module();
        let mut sec = vec![0u8];
        let name = b"someone.elses";
        let mut payload = Vec::new();
        push_leb128_u32(name.len() as u32, &mut payload);
        payload.extend_from_slice(name);
        push_leb128_u32(payload.len() as u32, &mut sec);
        sec.extend_from_slice(&payload);
        m.extend_from_slice(&sec);
        assert!(!has_generated_marker(&m));
    }

    #[cfg(unix)]
    #[test]
    fn private_dir_is_0700_at_creation_regardless_of_umask() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir();
        let d = private_dir_in(&base).expect("private dir");
        let mode = std::fs::metadata(d.path()).unwrap().permissions().mode() & 0o777;
        assert_eq!(
            mode, 0o700,
            "private wasm-opt dir must be 0700, got {:o}",
            mode
        );
        let p = d.path().to_path_buf();
        drop(d); // RAII cleanup bound to the handle
        assert!(!p.exists(), "TempDir drop must remove the directory");
    }

    #[test]
    fn private_dir_cleanup_is_raii_bound() {
        let base = std::env::temp_dir();
        let d = private_dir_in(&base).expect("private dir");
        let p = d.path().to_path_buf();
        std::fs::write(p.join("out.wasm"), b"x").unwrap();
        drop(d);
        assert!(!p.exists(), "drop must remove the dir and its contents");
    }

    #[test]
    fn leb128_roundtrip() {
        for v in [0u32, 1, 127, 128, 300, 16384, u32::MAX] {
            let mut buf = Vec::new();
            push_leb128_u32(v, &mut buf);
            let (decoded, n) = read_leb128_u32(&buf, 0).expect("decodable");
            assert_eq!(decoded, v);
            assert_eq!(n, buf.len());
        }
        assert!(
            read_leb128_u32(&[0x80, 0x80], 0).is_none(),
            "truncated LEB fails closed"
        );
    }
}
