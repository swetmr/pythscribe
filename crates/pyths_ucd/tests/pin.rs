//! R-U-G4 / V-U1 on the Rust side: the `include_bytes!` blob IS the pinned blob. Its length is a compile-time
//! assertion (`lib.rs`); here its sha256 and every sub-table's sha256 equal `pin.rs`, and `pin.rs` equals
//! `pythscribe/_pin.py::UCD_PIN` and `ucd/ucd-16.0.0.manifest.json` (one pin, three readers, no drift).
//! Paired control: a one-byte flip of a copy changes the digest (so the equality is discriminating), and the parser
//! refuses a blob whose magic/format byte is changed.
mod support;

use pyths_ucd::{pin, Ucd, BLOB};
use support::{repo, sha256_hex};

#[test]
fn sha256_implementation_matches_the_fips_vectors() {
    assert_eq!(
        sha256_hex(b""),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    assert_eq!(
        sha256_hex(b"abc"),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(
        sha256_hex(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
    );
}

#[test]
fn the_blob_is_the_pinned_blob() {
    assert_eq!(BLOB.len(), pin::BLOB_LEN);
    assert_eq!(
        sha256_hex(BLOB),
        pin::SHA256,
        "include_bytes! blob sha256 != pin::SHA256"
    );
    for (name, off, len, sha) in pin::SUBTABLES {
        assert_eq!(
            sha256_hex(&BLOB[off..off + len]),
            sha,
            "sub-table {name}: sha256 != pin.rs"
        );
    }
    // the committed file on disk is the one compiled in
    let disk = std::fs::read(repo().join("ucd/ucd-16.0.0.bin")).unwrap();
    assert_eq!(
        &disk[..],
        &BLOB[..],
        "ucd/ucd-16.0.0.bin changed after the crate was built"
    );
}

#[test]
fn pin_rs_equals_pin_py_and_the_manifest() {
    let manifest: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(repo().join("ucd/ucd-16.0.0.manifest.json")).unwrap(),
    )
    .unwrap();
    assert_eq!(manifest["pin"]["sha256"], pin::SHA256);
    assert_eq!(manifest["pin"]["unicode"], pin::UNICODE);
    assert_eq!(manifest["pin"]["oracle"], pin::ORACLE);
    assert_eq!(manifest["blob"]["length"], pin::BLOB_LEN as u64);
    assert_eq!(manifest["format_version"], pin::FORMAT_VERSION as u64);
    for (name, off, len, sha) in pin::SUBTABLES {
        let e = &manifest["subtables"][name];
        assert_eq!(
            (e["offset"].as_u64(), e["length"].as_u64()),
            (Some(off as u64), Some(len as u64)),
            "{name}"
        );
        assert_eq!(e["sha256"], sha, "{name}");
    }
    let py = std::fs::read_to_string(repo().join("pythscribe/_pin.py")).unwrap();
    let at = py.find("\nUCD_PIN = {").expect("UCD_PIN in _pin.py");
    let dict = &py[at..at + py[at..].find('}').expect("UCD_PIN dict end")];
    for (key, want) in [
        ("sha256", pin::SHA256),
        ("unicode", pin::UNICODE),
        ("oracle", pin::ORACLE),
    ] {
        assert!(
            dict.contains(&format!("\"{key}\": \"{want}\"")),
            "_pin.py UCD_PIN {dict:?} lacks {key}={want}"
        );
    }
}

#[test]
fn control_a_flipped_byte_is_red() {
    for at in [0usize, 100, pin::SUBTABLES[2].1 + 8, BLOB.len() - 1] {
        let mut b = BLOB.to_vec();
        b[at] ^= 1;
        assert_ne!(
            sha256_hex(&b),
            pin::SHA256,
            "a flip at byte {at} must change the digest"
        );
    }
    let mut b = BLOB.to_vec();
    b[6] = 2; // the format-version byte
    let r = std::panic::catch_unwind(|| {
        Ucd::parse(&b);
    });
    assert!(r.is_err(), "the parser must refuse a format-2 header");
}
