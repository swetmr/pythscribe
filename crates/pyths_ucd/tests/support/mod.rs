//! Shared test support for `pyths_ucd`: the oracle/host resolution (no skip switch: a missing oracle FAILS, a skipped
//! oracle is not a passing run), bounded child processes (<= 4 at once, 60 s each, the validation process caps), the
//! expectation-record parser (`tests/oracle/expect.py` / `expect.mjs`), and a SHA-256 for the pin test.
#![allow(dead_code)]

pub mod input_rule;

use std::collections::HashMap;
use std::io::{Read, Write as _};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};

pub const CHILD_TIMEOUT: Duration = Duration::from_secs(60);

/// The per-child cap: [`CHILD_TIMEOUT`] (the validation's 60 s process cap), or `PYTHS_UCD_CHILD_TIMEOUT_S` seconds
/// on a host too loaded for it (a cap on wall time only: a child that exceeds it is still a FAILURE, never a skip).
pub fn child_timeout() -> Duration {
    std::env::var("PYTHS_UCD_CHILD_TIMEOUT_S")
        .ok()
        .and_then(|v| v.parse().ok())
        .map(Duration::from_secs)
        .unwrap_or(CHILD_TIMEOUT)
}
const MAX_CHILDREN: usize = 4;

pub fn repo() -> PathBuf {
    let p = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .canonicalize()
        .expect("repo root");
    // Windows canonical paths carry the verbatim prefix `\\?\`, which node's file-URL resolver rejects
    let s = p.display().to_string();
    PathBuf::from(s.strip_prefix(r"\\?\").unwrap_or(&s))
}

// ------------------------------------------------------------------------------------------------ child processes
struct Slots {
    n: Mutex<usize>,
    cv: Condvar,
}

fn slots() -> &'static Slots {
    static S: OnceLock<Slots> = OnceLock::new();
    S.get_or_init(|| Slots {
        n: Mutex::new(0),
        cv: Condvar::new(),
    })
}

/// Run `argv` with `stdin`, capped at [`CHILD_TIMEOUT`] and at most four children at once; returns stdout. A non-zero
/// exit, a timeout or a spawn failure panics with the child's stderr.
pub fn run_child(argv: &[String], stdin: Option<&[u8]>, what: &str) -> Vec<u8> {
    let s = slots();
    {
        let mut n = s.n.lock().unwrap();
        while *n >= MAX_CHILDREN {
            n = s.cv.wait(n).unwrap();
        }
        *n += 1;
    }
    struct Release;
    impl Drop for Release {
        fn drop(&mut self) {
            let s = slots();
            *s.n.lock().unwrap() -= 1;
            s.cv.notify_one();
        }
    }
    let _release = Release;
    let mut child = Command::new(&argv[0])
        .args(&argv[1..])
        .current_dir(repo())
        .stdin(if stdin.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap_or_else(|e| panic!("{what}: cannot spawn {argv:?}: {e}"));
    if let Some(data) = stdin {
        let mut w = child.stdin.take().unwrap();
        let data = data.to_vec();
        std::thread::spawn(move || {
            let _ = w.write_all(&data);
        });
    }
    let mut out = child.stdout.take().unwrap();
    let mut err = child.stderr.take().unwrap();
    let t_out = std::thread::spawn(move || {
        let mut v = Vec::new();
        out.read_to_end(&mut v).map(|_| v)
    });
    let t_err = std::thread::spawn(move || {
        let mut v = Vec::new();
        let _ = err.read_to_end(&mut v);
        v
    });
    let start = Instant::now();
    let status = loop {
        if let Some(st) = child.try_wait().expect("try_wait") {
            break st;
        }
        if start.elapsed() > child_timeout() {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "{what}: {argv:?} exceeded the {:?} child cap",
                child_timeout()
            );
        }
        std::thread::sleep(Duration::from_millis(25));
    };
    let stdout = t_out.join().unwrap().expect("read child stdout");
    let stderr = t_err.join().unwrap();
    assert!(
        status.success(),
        "{what}: {argv:?} exited {status}:\n{}",
        String::from_utf8_lossy(&stderr)
    );
    stdout
}

// ------------------------------------------------------------------------------------------------ the oracles
/// The pinned CPython 3.14 (unidata 16.0.0). `PYTHS_ORACLE_PYTHON` is whitespace-split into argv; otherwise
/// `py -3.14`, `python3.14`, `python3`, `python`. Nothing found ⇒ the test FAILS (deliberately no skip switch).
pub fn python() -> &'static [String] {
    static P: OnceLock<Vec<String>> = OnceLock::new();
    P.get_or_init(|| {
        let probe = "import sys, unicodedata; raise SystemExit(0 if sys.version_info[:2] == (3, 14) and \
                     unicodedata.unidata_version == '16.0.0' else 1)";
        let ok = |argv: &[String]| {
            Command::new(&argv[0])
                .args(&argv[1..])
                .arg("-c")
                .arg(probe)
                .output()
                .map(|o| o.status.success())
                .unwrap_or(false)
        };
        if let Ok(spec) = std::env::var("PYTHS_ORACLE_PYTHON") {
            let argv: Vec<String> = spec.split_whitespace().map(String::from).collect();
            assert!(!argv.is_empty() && ok(&argv), "PYTHS_ORACLE_PYTHON={spec:?} is not CPython 3.14 / unidata 16.0.0");
            return argv;
        }
        for cand in [&["py", "-3.14"][..], &["python3.14"], &["python3"], &["python"]] {
            let argv: Vec<String> = cand.iter().map(|s| s.to_string()).collect();
            if ok(&argv) {
                return argv;
            }
        }
        panic!(
            "no CPython 3.14 / unidata 16.0.0 oracle (PYTHS_ORACLE_PYTHON / py -3.14 / python3.14 / python3 / \
             python): pyths_ucd's exhaustive checks REQUIRE it; a skipped oracle is NOT a passing run"
        );
    })
}

/// node (the shipped JS runtime's host for the JS-table cross-check). `PYTHS_NODE` overrides; missing ⇒ FAIL.
pub fn node() -> &'static str {
    static N: OnceLock<String> = OnceLock::new();
    N.get_or_init(|| {
        let bin = std::env::var("PYTHS_NODE").unwrap_or_else(|_| "node".to_string());
        let ok = Command::new(&bin).arg("--version").output().map(|o| o.status.success()).unwrap_or(false);
        assert!(ok, "node ({bin}) is required for the JS-table cross-check; a skipped host is NOT a passing run");
        bin
    })
}

/// relfix2 (M3): the V8 heap cap every `expect.mjs` phase runs under, in MB. Without it the limit is the HOST's
/// default (node derives it from the machine's memory: 2096 MB on a 16,086 MB Linux host), so whether the producer
/// fits was a property of the machine. The producer encodes into one byte buffer (largest phase: 51 MB out, 152 MB
/// peak RSS); the pre-relfix2 producer needed about 2.2 GB of heap for `js-lookup` and aborts under this cap
/// (`plans/relfix2_evidence.md`), so a regression to per-value objects is RED on every host, not only small ones.
pub const JS_PRODUCER_HEAP_MB: u32 = 512;

/// The expectation stream of one phase, computed once per test binary (phases are shared between tests).
pub fn phase(name: &str) -> Arc<Vec<u8>> {
    type Cell = Arc<OnceLock<Arc<Vec<u8>>>>;
    static CACHE: OnceLock<Mutex<HashMap<String, Cell>>> = OnceLock::new();
    let cell = {
        let mut m = CACHE.get_or_init(Default::default).lock().unwrap();
        m.entry(name.to_string()).or_default().clone()
    };
    cell.get_or_init(|| {
        let root = repo();
        let bytes = if let Some(js) = name.strip_prefix("js-") {
            let _ = js;
            let script = root.join("crates/pyths_ucd/tests/oracle/expect.mjs");
            let argv = vec![
                node().to_string(),
                format!("--max-old-space-size={JS_PRODUCER_HEAP_MB}"),
                script.display().to_string(),
                root.join("runtime/src/ucd.js").display().to_string(),
                root.join("runtime/src/ucd_norm.js").display().to_string(),
                name.to_string(),
            ];
            let stdin = if name == "js-ctx" {
                Some(corpus_record(&phase("ctx")))
            } else {
                None
            };
            run_child(&argv, stdin.as_deref(), &format!("expect.mjs {name}"))
        } else {
            let mut argv = python().to_vec();
            argv.push(
                root.join("crates/pyths_ucd/tests/oracle/expect.py")
                    .display()
                    .to_string(),
            );
            argv.push(name.to_string());
            run_child(&argv, None, &format!("expect.py {name}"))
        };
        Arc::new(bytes)
    })
    .clone()
}

/// The `PYUCDX1` header + the `C` record of a stream (to hand the same corpus to another producer).
pub fn corpus_record(stream: &[u8]) -> Vec<u8> {
    let p = Stream::parse(stream);
    let mut out = b"PYUCDX1\nC".to_vec();
    out.extend_from_slice(&(p.corpus.len() as u32).to_le_bytes());
    for s in &p.corpus {
        out.extend_from_slice(&(s.len() as u32).to_le_bytes());
        out.extend_from_slice(s);
    }
    out
}

/// The input of a single-cp string op (the shared [`input_rule`]).
pub fn input_for(op: &str, c: &str) -> String {
    input_rule::input_pieces(op)
        .iter()
        .map(|p| match p {
            input_rule::Piece::Lit(l) => *l,
            input_rule::Piece::C => c,
        })
        .collect()
}

// ------------------------------------------------------------------------------------------------ the records
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Val {
    B(bool),
    I(i32),
    S(Vec<u8>),
    L(Vec<Vec<u8>>),
    C(Vec<u32>),
    N,
}

/// One value as it is stored (`Same` = equal to the op's input).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Expect {
    V(Val),
    Same,
}

pub struct OpRec<'a> {
    pub name: String,
    pub domain: u8,
    pub count: usize,
    body: &'a [u8],
}

pub struct Stream<'a> {
    pub corpus: Vec<&'a [u8]>,
    pub ops: Vec<OpRec<'a>>,
}

struct Cur<'a> {
    b: &'a [u8],
    p: usize,
}

impl<'a> Cur<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        let s = &self.b[self.p..self.p + n];
        self.p += n;
        s
    }
    fn u8(&mut self) -> u8 {
        self.take(1)[0]
    }
    fn u16(&mut self) -> u16 {
        u16::from_le_bytes(self.take(2).try_into().unwrap())
    }
    fn u32(&mut self) -> u32 {
        u32::from_le_bytes(self.take(4).try_into().unwrap())
    }
    fn bytes(&mut self) -> &'a [u8] {
        let n = self.u32() as usize;
        self.take(n)
    }
    fn val(&mut self) -> Expect {
        match self.u8() {
            b'b' => Expect::V(Val::B(self.u8() != 0)),
            b'i' => Expect::V(Val::I(i32::from_le_bytes(self.take(4).try_into().unwrap()))),
            b's' => Expect::V(Val::S(self.bytes().to_vec())),
            b'x' => Expect::Same,
            b'l' => {
                let n = self.u32() as usize;
                Expect::V(Val::L((0..n).map(|_| self.bytes().to_vec()).collect()))
            }
            b'c' => {
                let n = self.u8() as usize;
                Expect::V(Val::C((0..n).map(|_| self.u32()).collect()))
            }
            b'n' => Expect::V(Val::N),
            t => panic!("expectation stream: bad value tag {t:#x} at {}", self.p - 1),
        }
    }
    fn skip_val(&mut self) {
        match self.u8() {
            b'b' => self.p += 1,
            b'i' => self.p += 4,
            b's' => {
                self.bytes();
            }
            b'x' | b'n' => {}
            b'l' => {
                let n = self.u32() as usize;
                for _ in 0..n {
                    self.bytes();
                }
            }
            b'c' => {
                let n = self.u8() as usize;
                self.p += 4 * n;
            }
            t => panic!("expectation stream: bad value tag {t:#x}"),
        }
    }
}

impl<'a> Stream<'a> {
    pub fn parse(b: &'a [u8]) -> Stream<'a> {
        assert!(b.starts_with(b"PYUCDX1\n"), "expectation stream: bad magic");
        let mut c = Cur { b, p: 8 };
        let mut corpus = Vec::new();
        let mut ops = Vec::new();
        loop {
            assert!(
                c.p < b.len(),
                "expectation stream TRUNCATED (no end record): a short stream is RED, not GREEN"
            );
            match c.u8() {
                b'C' => {
                    let n = c.u32() as usize;
                    corpus = (0..n).map(|_| c.bytes()).collect();
                }
                b'O' => {
                    let nl = c.u16() as usize;
                    let name = String::from_utf8(c.take(nl).to_vec()).unwrap();
                    let domain = c.u8();
                    let count = c.u32() as usize;
                    let start = c.p;
                    for _ in 0..count {
                        c.skip_val();
                    }
                    ops.push(OpRec {
                        name,
                        domain,
                        count,
                        body: &b[start..c.p],
                    });
                }
                b'E' => {
                    let n = c.u32() as usize;
                    assert_eq!(
                        n,
                        ops.len(),
                        "expectation stream: end record counts {n} ops, read {}",
                        ops.len()
                    );
                    assert_eq!(
                        c.p,
                        b.len(),
                        "expectation stream: bytes after the end record"
                    );
                    return Stream { corpus, ops };
                }
                t => panic!("expectation stream: bad record tag {t:#x}"),
            }
        }
    }
}

impl<'a> OpRec<'a> {
    /// The values in order.
    pub fn values(&self) -> impl Iterator<Item = Expect> + '_ {
        let mut c = Cur { b: self.body, p: 0 };
        (0..self.count).map(move |_| c.val())
    }
}

/// The inputs of a domain: (cp, the element index) for domains 0/1; corpus indices for 2.
pub fn domain_cps(domain: u8) -> Vec<u32> {
    match domain {
        0 => (0..0x110000).collect(),
        1 => (0..0x110000)
            .filter(|c| !(0xD800..=0xDFFF).contains(c))
            .collect(),
        d => panic!("domain {d} has no code points"),
    }
}

// ------------------------------------------------------------------------------------------------ SHA-256
pub fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let mut msg = data.to_vec();
    let bits = (data.len() as u64) * 8;
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bits.to_be_bytes());
    for chunk in msg.chunks(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes(chunk[4 * i..4 * i + 4].try_into().unwrap());
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let mut v = h;
        for i in 0..64 {
            let s1 = v[4].rotate_right(6) ^ v[4].rotate_right(11) ^ v[4].rotate_right(25);
            let ch = (v[4] & v[5]) ^ (!v[4] & v[6]);
            let t1 = v[7]
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = v[0].rotate_right(2) ^ v[0].rotate_right(13) ^ v[0].rotate_right(22);
            let maj = (v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]);
            let t2 = s0.wrapping_add(maj);
            v = [
                t1.wrapping_add(t2),
                v[0],
                v[1],
                v[2],
                v[3].wrapping_add(t1),
                v[4],
                v[5],
                v[6],
            ];
        }
        for i in 0..8 {
            h[i] = h[i].wrapping_add(v[i]);
        }
    }
    h.iter().map(|x| format!("{x:08x}")).collect()
}
