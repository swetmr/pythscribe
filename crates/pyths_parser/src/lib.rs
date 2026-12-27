pub mod format_spec;
pub mod parser;

pub use parser::Parser;

/// Parse a source string into a Module AST.
///
/// #529: `from __future__ import …` statements are compile-time DIRECTIVES.
/// They are validated by the parser (feature names, `braces`, the
/// beginning-of-file rule — CPython 3.14's messages) and then DROPPED from the
/// returned module body, so every compile path — JS emit, the WASM/routing
/// analysis, `bundle`/relstar's import graph, `check`, the LSP — sees exactly
/// the program without them, by construction (ONE authority; no consumer can
/// lower a `__future__` "module" import). Source-faithful consumers (the
/// canonical printer) use [`parse_lossless`].
pub fn parse(source: &str) -> Result<pyths_syntax::ast::Module, Vec<ParseError>> {
    let mut module = parse_lossless(source)?;
    module.body.retain(|s| !parser::is_future_import(s));
    // Class-private names (`__x` inside a class) are rewritten here, once, so every consumer of
    // the tree sees the name the program means. `parse_lossless` keeps the source spelling.
    pyths_syntax::mangle::mangle_module(&mut module);
    Ok(module)
}

/// Parse like [`parse`] (same validation, same errors) but KEEP the
/// `from __future__ import …` directives in the module body — for consumers
/// that must reproduce the source faithfully (`pyths_print::canonicalize`).
pub fn parse_lossless(source: &str) -> Result<pyths_syntax::ast::Module, Vec<ParseError>> {
    let lex_result = pyths_lexer::lex_recovering(source);
    let lex_errors: Vec<ParseError> = lex_result
        .errors
        .iter()
        .map(|e| ParseError {
            message: e.message.clone(),
            span: pyths_syntax::span::Span::new(e.span.start, e.span.end),
            notes: vec![],
        })
        .collect();
    let mut parser = parser::boundary::root(lex_result.tokens, source);
    match parser.parse_module() {
        Ok(module) if lex_errors.is_empty() => Ok(module),
        Ok(_) => Err(lex_errors),
        Err(mut parse_errors) => {
            let mut all = lex_errors;
            all.append(&mut parse_errors);
            Err(all)
        }
    }
}

#[derive(Debug, Clone)]
pub struct ParseError {
    pub message: String,
    pub span: pyths_syntax::span::Span,
    pub notes: Vec<String>,
}

impl std::fmt::Display for ParseError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "Parse error at {}-{}: {}",
            self.span.start, self.span.end, self.message
        )?;
        for note in &self.notes {
            write!(f, "\n  note: {}", note)?;
        }
        Ok(())
    }
}
