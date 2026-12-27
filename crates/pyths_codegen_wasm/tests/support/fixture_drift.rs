//! THE comparison of a committed rule-table fixture with the table the implementation derives, shared by every
//! `*_table_matches_committed_fixture` gate whose fixture is a line table (`verification/route-table.txt`,
//! `wasm-admission-table.txt`, `marshalling-table.txt`), and its paired control: mutants generated from every row
//! of the committed fixture must each be judged a drift by the same comparison.
//!
//! Included by path (`#[path = ...] mod fixture_drift;`) from each gate's test file, so the gates and their
//! controls run one comparison.

/// `Ok` iff the fixture (a CRLF checkout read as LF) equals the implementation's table; `Err` names the first
/// differing row.
pub fn fixture_drift(fixture: &str, ours: &str) -> Result<(), String> {
    let fixture = fixture.replace("\r\n", "\n");
    if fixture == ours {
        return Ok(());
    }
    let (a, b): (Vec<&str>, Vec<&str>) =
        (fixture.split('\n').collect(), ours.split('\n').collect());
    let row = a
        .iter()
        .zip(&b)
        .position(|(x, y)| x != y)
        .unwrap_or(a.len().min(b.len()));
    Err(format!(
        "row {}: fixture {:?} != implementation {:?} ({} vs {} rows)",
        row + 1,
        a.get(row).copied().unwrap_or("<end>"),
        b.get(row).copied().unwrap_or("<end>"),
        a.len(),
        b.len()
    ))
}

/// The paired control of a fixture gate. Mutants are GENERATED from every row of the committed fixture: drop the
/// row, duplicate it, swap it with the next (when they differ), and replace each whitespace-separated field by
/// another value seen in the same column (a fresh token where the column has one value). Every mutant must be judged
/// a drift by `fixture_drift`; the unmutated fixture and its CRLF form must not be. Too few rows or no mutant is
/// itself a failure. Returns the number of mutants judged.
pub fn assert_every_generated_mutant_is_red(fixture: &str, ours: &str) -> usize {
    let fixture = fixture.replace("\r\n", "\n");
    assert_eq!(
        fixture_drift(&fixture, ours),
        Ok(()),
        "the unmutated fixture must be GREEN"
    );
    assert_eq!(
        fixture_drift(&fixture.replace('\n', "\r\n"), ours),
        Ok(()),
        "a CRLF checkout of the fixture is the same fixture"
    );
    let rows: Vec<&str> = fixture.lines().filter(|l| !l.is_empty()).collect();
    assert!(
        rows.len() > 10,
        "the fixture has too few rows: {}",
        rows.len()
    );
    let width = rows
        .iter()
        .map(|r| r.split_whitespace().count())
        .max()
        .unwrap();
    let columns: Vec<Vec<&str>> = (0..width)
        .map(|c| {
            let mut v: Vec<&str> = rows
                .iter()
                .filter_map(|r| r.split_whitespace().nth(c))
                .collect();
            v.sort_unstable();
            v.dedup();
            v
        })
        .collect();
    let end = if fixture.ends_with('\n') { "\n" } else { "" };
    let join = |rs: &[String]| rs.join("\n") + end;
    let base: Vec<String> = rows.iter().map(|r| r.to_string()).collect();
    assert_eq!(
        join(&base),
        fixture,
        "the fixture is not a plain row table (blank lines?): a mutant must differ only by its mutation"
    );
    let mut mutants: Vec<(String, String)> = Vec::new();
    for i in 0..base.len() {
        let mut m = base.clone();
        m.remove(i);
        mutants.push((format!("drop row {}", i + 1), join(&m)));
        let mut m = base.clone();
        m.insert(i, base[i].clone());
        mutants.push((format!("duplicate row {}", i + 1), join(&m)));
        if i + 1 < base.len() && base[i] != base[i + 1] {
            let mut m = base.clone();
            m.swap(i, i + 1);
            mutants.push((format!("swap rows {}/{}", i + 1, i + 2), join(&m)));
        }
        // each field's byte span in the row: the mutant replaces that span only, so the rest of the row (its
        // spacing included) is byte-identical and only the field's value can make the mutant RED
        let row = &base[i];
        let mut spans = Vec::new();
        let mut start = None;
        for (k, ch) in row.char_indices().chain(std::iter::once((row.len(), ' '))) {
            match (ch.is_whitespace(), start) {
                (false, None) => start = Some(k),
                (true, Some(s)) => {
                    spans.push((s, k));
                    start = None;
                }
                _ => {}
            }
        }
        for (c, &(s, e)) in spans.iter().enumerate() {
            let f = &row[s..e];
            let other = columns[c]
                .iter()
                .find(|v| **v != f)
                .map(|v| v.to_string())
                .unwrap_or(format!("{f}x"));
            let mut m = base.clone();
            m[i] = format!("{}{other}{}", &row[..s], &row[e..]);
            mutants.push((format!("row {} field {}", i + 1, c + 1), join(&m)));
        }
    }
    // the mutant space is complete: counted independently of the loop above, so a generator that skips a mutation
    // kind (or a row's fields) is itself a failure, not a smaller all-RED set
    let fields: usize = base.iter().map(|r| r.split_whitespace().count()).sum();
    let swaps = base.windows(2).filter(|w| w[0] != w[1]).count();
    assert_eq!(
        mutants.len(),
        2 * base.len() + swaps + fields,
        "the generator skipped mutants (rows {}, swaps {swaps}, fields {fields})",
        base.len()
    );
    let green: Vec<&String> = mutants
        .iter()
        .filter(|(_, m)| fixture_drift(m, ours).is_ok())
        .map(|(t, _)| t)
        .collect();
    assert!(
        green.is_empty(),
        "{} of {} fixture mutants stayed GREEN: {green:?}",
        green.len(),
        mutants.len()
    );
    mutants.len()
}
