//! #778 -- the emitted text of a module does not depend on a hash seed: a hoisted match capture is declared in the
//! pattern's store order (`Python/symtable.c:symtable_visit_pattern`, `Python/codegen.c:codegen_pattern_as`).
//!
//! Each program is compiled 32 times in this process; every `HashSet` the emitter makes gets fresh random keys, so
//! a declaration order taken from a set's iteration differs between compiles (three names: all 32 agree with
//! probability 6 * 6^-32). The paired control (`js_778_capture_set_order`) walks the set again and must give more
//! than one text.

use crate::test_faults;
use std::collections::BTreeSet;

/// Corpus row `ma1_issue`'s shape: the captures are hoisted to module scope because their names also occur outside
/// the case (another function's parameters).
const MODULE: &str = "class Point:
    __match_args__ = ('y', 'x', 'z')
    def __init__(self, x, y, z):
        self.x = x
        self.y = y
        self.z = z
class Other:
    def __init__(self, a, b, c):
        self.a = a
        self.b = b
        self.c = c
out = []
match Point(1, 2, 3):
    case Point(a, b, c):
        out.append((a, b, c))
print(out)
";

/// A function body: the captures are read after the match, so they are hoisted to the function's scope.
const FUNCTION: &str = "def f(v):
    match v:
        case [a, b, c]:
            pass
    return (a, b, c)
print(f([1, 2, 3]))
";

fn texts(src: &str, fault: Option<&str>) -> BTreeSet<String> {
    let module = pyths_parser::parse(src).expect("parse");
    test_faults::set_thread(fault);
    let out = (0..32).map(|_| crate::codegen(&module)).collect();
    test_faults::set_thread(None);
    out
}

fn hoisted(js: &str) -> Vec<&str> {
    js.lines()
        .map(str::trim)
        .filter(|l| ["let a", "let b", "let c"].iter().any(|p| l.starts_with(p)))
        .collect()
}

#[test]
fn test_778_hoisted_captures_one_text_in_store_order() {
    for (tag, src) in [("module", MODULE), ("function", FUNCTION)] {
        let t = texts(src, None);
        assert_eq!(
            t.len(),
            1,
            "{tag}: {} distinct texts over 32 compiles",
            t.len()
        );
        let js = t.iter().next().unwrap();
        let lets = hoisted(js);
        assert_eq!(lets.len(), 3, "{tag}: the captures are not hoisted:\n{js}");
        assert!(
            lets[0].starts_with("let a")
                && lets[1].starts_with("let b")
                && lets[2].starts_with("let c"),
            "{tag}: not the pattern's order: {lets:?}"
        );
    }
}

#[test]
fn test_778_control_a_hash_set_walk_is_red() {
    for (tag, src) in [("module", MODULE), ("function", FUNCTION)] {
        let t = texts(src, Some("js_778_capture_set_order"));
        assert!(
            t.len() > 1,
            "{tag}: the mutant gave one text over 32 compiles"
        );
    }
}
