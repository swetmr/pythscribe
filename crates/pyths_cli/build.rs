// Embeds the build-identity stamp read by the hidden `pyths build-info` subcommand
// (spec 25-09-26 unified-evidence-schema, req 4.1 items 1-2). Never fails a build: without
// git (a source archive, a vendored crate) the stamp is `unknown`.

include!("build_stamp.rs");

fn main() {
    let manifest = std::env::var_os("CARGO_MANIFEST_DIR").unwrap_or_default();
    let workspace = std::path::PathBuf::from(manifest).join("..").join("..");
    let s = stamp(&workspace);
    println!("cargo:rustc-env=PYTHS_BUILD_COMMIT={}", s.commit);
    println!("cargo:rustc-env=PYTHS_BUILD_DIRTY={}", s.dirty);
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=build_stamp.rs");
    for p in &s.rerun {
        println!("cargo:rerun-if-changed={}", p.display());
    }
}
