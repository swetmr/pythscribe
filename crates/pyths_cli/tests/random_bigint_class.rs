//! BigInt-range guard for the `random` stdlib module — the boundary fence
//! for the #461 class ("Cannot mix BigInt and other types") inside
//! `runtime/src/stdlib/random.js`.
//!
//! Root cause fixed: `randint`/`randrange`/`uniform` (and the cumulative-
//! weight math in `choices`) hand-mixed `_next()` floats with integer
//! arguments; when PythScribe represents a large Python int as a BigInt
//! (the pre-#451 hybrid model), those expressions threw
//! (`Math.floor(BigInt)`, `float * BigInt`). Reproducer: HumanEval/39
//! `prime_fib` calling `random.randint(a, b)` over a BigInt range.
//!
//! The fix routes every integer-domain draw through ONE authority,
//! `Random.prototype._randbelow(n)`:
//!   * Number path (safe-integer n): the ORIGINAL `Math.floor(_next()*n)` —
//!     values bit-for-bit unchanged, which the pinned seeded draws below
//!     prove (captured from the PRE-fix runtime).
//!   * BigInt path: CPython `_randbelow` structure — 32-bit words from
//!     `_next()`, exact bit-length, rejection sampling; returns BigInt.
//!
//! This test drives EVERY integer-domain random API with BigInt-range
//! arguments end-to-end (compile + node via `pyths run`) so the class
//! cannot silently reopen at another site.

use std::process::Command;

fn pyths_bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_pyths"))
}

/// Compile-and-run `src` through `pyths run`, returning stdout.
fn run_ps(name: &str, src: &str) -> String {
    let dir = std::env::temp_dir().join(format!("pyths_randbig_{}", name));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let ps = dir.join(format!("{}.ps", name));
    std::fs::write(&ps, src).unwrap();
    let out = pyths_bin()
        .args(["run", ps.to_str().unwrap()])
        .output()
        .expect("pyths run failed to spawn");
    let stdout = String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n");
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        out.status.success(),
        "pyths run {name} should exit 0; stderr={stderr}\nstdout={stdout}"
    );
    let _ = std::fs::remove_dir_all(&dir);
    stdout
}

/// The full BigInt-range matrix: every integer-domain API must accept a
/// range around 10**30 without throwing, return an in-range value of the
/// correct Python type, and the float-domain `uniform` must return a float.
#[test]
fn bigint_range_matrix_no_throw_in_range() {
    let out = run_ps(
        "matrix",
        r#"
import random

B = 10 ** 30

v = random.randint(B, B + 5)
print("randint", B <= v and v <= B + 5, isinstance(v, int))

w = random.randrange(B)
print("randrange1", 0 <= w and w < B, isinstance(w, int))

x = random.randrange(B, B + 10, 2)
print("randrange3", B <= x and x < B + 10 and (x - B) % 2 == 0, isinstance(x, int))

u = random.uniform(B, B + 1)
print("uniform", isinstance(u, float))

m = random.randint(1, B)
print("mixed", 1 <= m and m <= B, isinstance(m, int))

c = random.choices([1, 2], weights=[1, B], k=3)
print("choices", len(c) == 3, all(e in [1, 2] for e in c))
"#,
    );
    assert_eq!(
        out,
        "randint True True\n\
         randrange1 True True\n\
         randrange3 True True\n\
         uniform True\n\
         mixed True True\n\
         choices True True\n",
        "every BigInt-range integer draw must succeed, land in range, and \
         keep the Python type (int in -> int out; uniform -> float)"
    );
}

/// The Number path is UNCHANGED: pinned draws captured by running the
/// PRE-fix runtime (`new Random(42)` under node, before `_randbelow`
/// existed). If any of these move, the small path stopped being the
/// original `Math.floor(_next() * n)` algorithm — a hard regression for
/// seeded reproducibility.
///
/// RELPREP2 (re-anchored): main's 609a ported CPython's MT19937, so `random.Random(42)` is no longer a
/// `boundary:unseedable-random` refusal and the old mulberry32 pin no longer describes the runtime. The property
/// this test exists for -- the BigInt fix leaves the seeded Number-path values right -- is now pinned to CPython
/// 3.14.7's own stream (`random.Random(42)`: randint(1, 6) x5 = 6 1 1 6 3, randrange(0, 100, 7) = 70), through
/// BOTH the compiled `.ps` form (`pyths run`) and the SHIPPED runtime package under node, in one test.
#[test]
fn seeded_number_path_values_unchanged() {
    const CPYTHON: &str = "6\n1\n1\n6\n3\n70\n"; // python3.14: random.Random(42), as below
    let dir = std::env::temp_dir().join("pyths_randbig_pinned");
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();

    // (1) the compiled seeded form, through `pyths run`
    let ps = dir.join("pinned.ps");
    std::fs::write(
        &ps,
        "import random\nr = random.Random(42)\nfor i in range(5):\n    print(r.randint(1, 6))\n\
         r2 = random.Random(42)\nprint(r2.randrange(0, 100, 7))\n",
    )
    .unwrap();
    let run = pyths_bin()
        .args(["run", ps.to_str().unwrap()])
        .output()
        .expect("pyths run failed to spawn");
    assert!(
        run.status.success(),
        "pyths run: stderr={}",
        String::from_utf8_lossy(&run.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&run.stdout).replace("\r\n", "\n"),
        CPYTHON,
        "the compiled seeded stream must be CPython's"
    );

    // (2) the same pin, through the shipped runtime package under node
    pyths_runtime::materialize_runtime_package(&dir).expect("materialize pyths-runtime");
    let mjs = dir.join("pinned.mjs");
    std::fs::write(
        &mjs,
        r#"import { Random } from "pyths-runtime/stdlib/random";
const r = new Random(42);
for (let i = 0; i < 5; i++) console.log(String(r.randint(1, 6)));
const r2 = new Random(42);
console.log(String(r2.randrange(0, 100, 7)));
"#,
    )
    .unwrap();
    let out = std::process::Command::new("node")
        .arg(&mjs)
        .current_dir(&dir)
        .output()
        .expect("node failed to spawn");
    let stdout = String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n");
    assert!(
        out.status.success(),
        "node should exit 0; stderr={}",
        String::from_utf8_lossy(&out.stderr)
    );
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        stdout, CPYTHON,
        "the runtime package's seeded stream must be CPython's"
    );
}

/// Sequence APIs over normal lists keep working (they index with native
/// `.length` Numbers — the safe sites the audit left untouched).
#[test]
fn sequence_apis_still_work() {
    let out = run_ps(
        "seqs",
        r#"
import random

items = [1, 2, 3, 4, 5]
c = random.choice(items)
print("choice", c in items)

s = random.sample(items, 3)
print("sample", len(s) == 3)

random.shuffle(items)
print("shuffle", len(items) == 5, sorted(items) == [1, 2, 3, 4, 5])
"#,
    );
    assert_eq!(
        out, "choice True\nsample True\nshuffle True True\n",
        "choice/sample/shuffle over a normal list must keep working"
    );
}
