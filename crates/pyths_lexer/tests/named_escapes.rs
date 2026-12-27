//! The `\N{...}` decoder against the live CPython 3.14.7 oracle (unidata 16.0.0), exhaustively: every
//! name the oracle gives a code point (`unicodedata.name`), its lower-case spelling, every member of
//! every algorithmic family (and the code points around each range, and a leading-zero spelling),
//! every Hangul syllable, every alias of the generated table, and negative mutations of each name, are
//! decoded by CPython's own `unicode_escape` codec and by `decode_py_escapes`; the two must agree on
//! every probe (the code point, or the rejection). A missing oracle FAILS the test (no skip).

use std::io::Write;
use std::process::{Command, Stdio};

const PROBES: &str = r#"
import codecs, sys, unicodedata
assert sys.version_info[:2] == (3, 14) and unicodedata.unidata_version == "16.0.0"
table = sys.stdin.read().split("\n")
fams, names, prev = [], [], ""
n = int(table[0].split(" ")[1])
for line in table[1:1 + n]:
    p, rs = line.split("\t")
    fams.append((p, [tuple(int(x, 16) for x in r.split("-")) for r in rs.split(",")]))
for line in table[1 + n:]:
    if line:
        body, _ = line.split("\t")
        prev = prev[:ord(body[0]) - 32] + body[1:]
        names.append(prev)
probes = set(names)
for cp in range(0x110000):
    nm = unicodedata.name(chr(cp), None)
    if nm:
        probes.add(nm)
for p, rs in fams:
    for lo, hi in rs:
        for cp in list(range(max(0, lo - 64), lo)) + list(range(lo, hi + 1)) + list(range(hi + 1, hi + 65)):
            probes.add(f"{p}-{cp:X}")
        probes.add(f"{p}-0{lo:X}")
        probes.add(f"{p}-{lo:x}")
for nm in list(probes):
    probes.update([nm.lower(), nm + "X", nm[:-1], " " + nm, nm + " ", nm.replace(" ", "  ", 1), nm.replace(" ", "-", 1)])
probes.update(["", "LATIN CAPITAL LETTER A WITH MACRON AND GRAVE", "KEYCAP NUMBER SIGN", "HANGUL SYLLABLE",
               "HANGUL SYLLABLE G", "BULLEſ", "İ", "KELVIN SIGN"])
out = []
for nm in sorted(probes):
    if "}" in nm or "\n" in nm or "\t" in nm:
        continue
    try:
        v = codecs.decode(("\\N{" + nm + "}").encode("utf-8"), "unicode_escape")
        r = f"{ord(v):X}" if len(v) == 1 else "multi"
    except UnicodeDecodeError:
        r = "-"
    out.append(nm + "\t" + r)
sys.stdout.write("\n".join(out))
"#;

fn python() -> Vec<String> {
    let spec = std::env::var("PYTHS_ORACLE_PYTHON").unwrap_or_else(|_| "python3.14".to_string());
    spec.split_whitespace().map(String::from).collect()
}

/// The probes are not ASCII, and a child's piped streams use the ANSI code page on Windows (cp1252 cannot write
/// U+017F) or whatever `PYTHONIOENCODING` the environment holds: fix both to UTF-8.
fn utf8_streams(oracle: &mut Command) -> &mut Command {
    oracle.env("PYTHONIOENCODING", "utf-8")
}

/// The control of `utf8_streams`, the same on every system: under an inherited `PYTHONIOENCODING=cp1252` the oracle
/// cannot write a probe name, and `utf8_streams` makes it write UTF-8.
#[test]
fn test_oracle_streams_are_utf8_whatever_the_environment() {
    let argv = python();
    let run = |fixed: bool| {
        let mut c = Command::new(&argv[0]);
        c.args(&argv[1..])
            .args(["-c", "print('BULLE\\u017f', end='')"])
            .env("PYTHONIOENCODING", "cp1252");
        if fixed {
            utf8_streams(&mut c);
        }
        c.output().expect("the CPython 3.14.7 oracle is required")
    };
    let (bad, good) = (run(false), run(true));
    assert!(
        !bad.status.success()
            && String::from_utf8_lossy(&bad.stderr).contains("UnicodeEncodeError"),
        "{bad:?}"
    );
    assert!(
        good.status.success() && good.stdout == "BULLE\u{17f}".as_bytes(),
        "{good:?}"
    );
}

#[test]
fn test_named_escape_decoder_matches_the_oracle_exhaustively() {
    let argv = python();
    let mut child = utf8_streams(Command::new(&argv[0]).args(&argv[1..]))
        .arg("-c")
        .arg(PROBES)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap_or_else(|e| {
            panic!("the CPython 3.14.7 oracle ({argv:?}) is required, a skipped oracle is not a pass: {e}")
        });
    let table = include_str!("../src/unicode_names.txt");
    child
        .stdin
        .take()
        .expect("stdin")
        .write_all(table.as_bytes())
        .expect("write the table");
    let out = child.wait_with_output().expect("the oracle");
    assert!(out.status.success(), "the oracle failed");
    let text = String::from_utf8(out.stdout).expect("utf-8");
    let (mut probes, mut accepted, mut bad) = (0usize, 0usize, Vec::new());
    for line in text.lines() {
        let (name, want) = line.split_once('\t').expect("a probe line");
        let got = match pyths_lexer::decode_py_escapes(&format!("\\N{{{name}}}")) {
            Ok(v) if v.chars().count() == 1 => format!("{:X}", v.chars().next().unwrap() as u32),
            Ok(_) => "multi".to_string(),
            Err(_) => "-".to_string(),
        };
        probes += 1;
        accepted += usize::from(want != "-");
        if got != want {
            bad.push(format!("{name:?}: CPython {want}, ours {got}"));
        }
    }
    eprintln!(
        "named escapes: {probes} probes, {accepted} accepted by CPython, {} differ",
        bad.len()
    );
    // the probe set is not vacuous: every named code point (with its lower case) and every family
    // member is in it
    assert!(
        probes > 1_000_000 && accepted > 300_000,
        "{probes} probes, {accepted} accepted"
    );
    assert!(
        bad.is_empty(),
        "{} probes differ, first: {:?}",
        bad.len(),
        &bad[..bad.len().min(10)]
    );
}
