//! `pyths splice` (hidden; #534 C3, requirements §4.2): the CORE-MATH splice step and publish gate as a
//! subcommand, for the pip `build_kernel` driver (which runs its own `wasm-opt` between `pyths compile
//! --emit-placeholders` and this) and for the tests. It calls the SAME two functions `pyths compile`
//! runs in-process (`crm::finalize`, `crm::verify_final`): no second implementation.

use pyths_codegen_wasm::crm::{self, Blob, Mutant, Options};

pub struct SpliceArgs {
    pub input: Option<String>,
    pub output: Option<String>,
    pub check: bool,
    pub blob_digest: bool,
    pub export_raw: Option<String>,
    pub export_core: bool,
    pub blob_dir: Option<String>,
    pub mutant: Option<Mutant>,
}

/// The test-only mutant names (accepted only by a test-faults build's `--crm-mutant`).
#[cfg_attr(not(feature = "test-faults"), allow(dead_code))]
pub fn parse_mutant(s: &str) -> Result<Mutant, String> {
    Ok(match s {
        "remap-off-by-one" => Mutant::RemapOffByOne,
        "omit-notices" => Mutant::OmitNotices,
        "raw-body-hash" => Mutant::RawBodyHash,
        "call-raw-entry" => Mutant::CallRawEntry,
        "always-emit-map" => Mutant::AlwaysEmitMap,
        "no-canon" => Mutant::NoCanon,
        "no-input-canon" => Mutant::NoInputCanon,
        other => match other.strip_prefix("consumer-tag=") {
            Some(h) => Mutant::ConsumerTag(h.trim_end_matches(":ucd").to_string()),
            None => return Err(format!("unknown --crm-mutant `{other}`")),
        },
    })
}

pub fn run(a: SpliceArgs) -> Result<(), Box<dyn std::error::Error>> {
    let owned;
    let blob: &Blob = match &a.blob_dir {
        Some(d) => {
            owned = Blob::from_dir(std::path::Path::new(d))?;
            &owned
        }
        None => Blob::embedded(),
    };
    if a.blob_digest {
        println!("{}", blob.digest());
        return Ok(());
    }
    let input = a.input.ok_or("pyths splice: an input .wasm is required")?;
    let bytes = std::fs::read(&input)?;
    if a.check {
        return match crm::verify_final_with(&bytes, blob) {
            Ok(_) => Ok(()),
            Err(p) => Err(format!("verify_final RED ({input}):\n  {}", p.join("\n  ")).into()),
        };
    }
    let export_raw = match a.export_raw.as_deref() {
        None => vec![],
        Some("all") => crm::CRM_ROUTINES.iter().map(|s| s.to_string()).collect(),
        Some(list) => list
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect(),
    };
    let opts = Options {
        export_raw,
        export_core: a.export_core,
        export_sp: false,
        mutant: a.mutant,
    };
    // E2.1: the ONE publish authority (the splice, then the gate on its bytes; a mutant the gate refuses fails HERE)
    let fin = match crm::publish(&bytes, blob, &opts) {
        Ok(f) => f,
        Err(crm::Rejected {
            artifact: Some(spliced),
            problems,
            ..
        }) => {
            // a test mutant's rejected bytes are still WRITTEN so the test can run `--check` on them; the status
            // says the module was rejected (3), as the other two drivers do
            eprintln!(
                "pyths splice: (test mutant) verify_final RED: {}",
                problems.join("; ")
            );
            let out = a.output.unwrap_or(input);
            write_atomic(&out, &spliced)?;
            std::process::exit(3);
        }
        Err(r) if r.at_splice => return Err(r.problems.join("; ").into()),
        Err(r) => {
            return Err(format!(
                "verify_final RED after the splice:\n  {}",
                r.problems.join("\n  ")
            )
            .into())
        }
    };
    let out = a.output.unwrap_or(input);
    write_atomic(&out, fin.bytes())?;
    Ok(())
}

fn write_atomic(path: &str, bytes: &[u8]) -> std::io::Result<()> {
    let p = std::path::Path::new(path);
    let tmp = p.with_extension("wasm.crm-tmp");
    std::fs::write(&tmp, bytes)?;
    std::fs::rename(&tmp, p)
}
