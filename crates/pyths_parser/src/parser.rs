use std::cell::Cell;

use pyths_lexer::indent::SpannedToken;
use pyths_lexer::Token;
use pyths_syntax::ast::*;
use pyths_syntax::operators::*;
use pyths_syntax::span::Span;

use crate::ParseError;

/// Maximum nesting depth for recursive-descent parsing — both nested
/// expressions (`((((…))))`, `[[[…]]]`, nested f-strings) and nested statement
/// blocks (`if:` inside `if:` …). Sits in the same ballpark as CPython's
/// default recursion limit (~1000) while remaining far above any realistic
/// program (hand- or machine-written source nests well under ~30). The compile
/// driver runs on a large-stack worker thread (see `pyths_cli::main`), so this
/// bound is reached and reported as a clean diagnostic long before the native
/// stack could overflow.
pub const MAX_PARSE_DEPTH: usize = 1000;

/// The key of every refusal of a parameter list CPython's compiler refuses (`parse_param_list`).
pub const PARAM_LIST_KEY: &str = "parameter-list";
/// The key of the refusal of a call that gives one keyword twice (`parse_call_args`).
pub const KEYWORD_REPEATED_KEY: &str = "keyword-repeated";

thread_local! {
    /// Current recursive-descent nesting depth for the active thread. Held in a
    /// thread-local (rather than a `Parser` field) so it survives the nested
    /// sub-`Parser`s spun up for f-string interpolations — a fresh `Parser`
    /// shares this counter, so `f'{f'{…}'}'` can't reset the depth and slip
    /// past the guard.
    static PARSE_DEPTH: Cell<usize> = const { Cell::new(0) };
}

/// RAII depth counter. Increments `PARSE_DEPTH` on construction and decrements
/// it on drop, so the count stays correct across every exit path — normal
/// return, `?`-propagated `Err`, and the nested sub-parser boundary alike.
struct DepthGuard;

impl DepthGuard {
    /// Enter one nesting level. Returns `None` (leaving the counter unchanged)
    /// when the bound is exceeded, so the caller can emit a clean parse error
    /// instead of recursing into a stack overflow.
    fn enter() -> Option<DepthGuard> {
        let depth = PARSE_DEPTH.with(|d| {
            let next = d.get() + 1;
            d.set(next);
            next
        });
        if depth > MAX_PARSE_DEPTH {
            PARSE_DEPTH.with(|d| d.set(d.get() - 1));
            None
        } else {
            Some(DepthGuard)
        }
    }
}

impl Drop for DepthGuard {
    fn drop(&mut self) {
        PARSE_DEPTH.with(|d| d.set(d.get().saturating_sub(1)));
    }
}

pub struct Parser<'a> {
    tokens: Vec<SpannedToken>,
    pos: usize,
    source: &'a str,
    errors: Vec<ParseError>,
    /// `(byte offset, one-based line there)` of the last `line_at` query: queries come in source order, so each
    /// one counts only the bytes after the previous one.
    line_cursor: (usize, usize),
    /// B12: nesting depth of enclosing `def`/`async def` bodies. `return` is
    /// only legal when this is > 0 (Python: "'return' outside function").
    function_depth: usize,
    /// B12: nesting depth of enclosing `for`/`while` bodies WITHIN the current
    /// function. `break`/`continue` are only legal when this is > 0. Reset to 0
    /// when entering a nested function or class body — a loop in an enclosing
    /// scope does not make `break` legal inside a nested def/class.
    loop_depth: usize,
    /// #529: nesting depth of `parse_stmt` calls. A statement parsed at depth
    /// 1 is a MODULE-level statement; anything deeper sits inside a compound
    /// statement's suite (def/class/if/for/while/with/try/match body).
    stmt_depth: usize,
    /// #529: number of module-level statements parsed so far.
    top_level_stmts: usize,
    /// #529: `from __future__ import …` is still legal here — true until the
    /// first module-level statement that is neither the module docstring (the
    /// FIRST statement, a plain string literal) nor another future import
    /// (CPython: "from __future__ imports must occur at the beginning of the
    /// file").
    future_allowed: bool,
    /// The construction seal: only [`boundary`] can make one, so a `Parser` is built only by its two
    /// constructors (the root parser and the nested-unit parser), and no nested unit bypasses the boundary that
    /// propagates its diagnostics. Enforced by the type checker, whatever spelling a new construction uses.
    _seal: boundary::Seal,
}

/// The ONE place a `Parser` is built. `Seal`'s field is private to this module, so `Parser { .. }` or
/// `Parser::new(..)` anywhere else does not compile.
pub(crate) mod boundary {
    use super::{Parser, SpannedToken};

    /// Proof of construction at the boundary (its field is private to this module).
    pub(crate) struct Seal(());

    /// The root parser of a module (`crate::parse`).
    pub(crate) fn root<'a>(tokens: Vec<SpannedToken>, source: &'a str) -> Parser<'a> {
        Parser::new(tokens, source, Seal(()))
    }

    /// The temporary parser of a nested unit (an f-string replacement field), built only by
    /// `parse_nested_unit`, which propagates its diagnostics.
    pub(super) fn nested<'a>(tokens: Vec<SpannedToken>, source: &'a str) -> Parser<'a> {
        Parser::new(tokens, source, Seal(()))
    }
}

/// #529: the `__future__` feature names CPython 3.14 defines
/// (`__future__.all_feature_names`). Every one of them except `barry_as_FLUFL`
/// is mandatory (a no-op) in Python 3; `annotations` only changes the RUNTIME
/// representation of `__annotations__` (strings) — PythScribe reads annotations
/// at compile time only, so its compile-time behaviour is identical with or
/// without it (and under 3.14's lazy annotations anyway).
pub const FUTURE_FEATURES: &[&str] = &[
    "nested_scopes",
    "generators",
    "division",
    "absolute_import",
    "with_statement",
    "print_function",
    "unicode_literals",
    "barry_as_FLUFL",
    "generator_stop",
    "annotations",
];

/// #529: true iff `stmt` is a `from __future__ import …` compile-time
/// directive (absolute, level 0 — `from .__future__ import x` is an ordinary
/// relative import of a sibling module, exactly as in CPython).
pub fn is_future_import(stmt: &Stmt) -> bool {
    matches!(&stmt.kind, StmtKind::ImportFrom { module, level: 0, .. } if module == "__future__")
}

impl<'a> Parser<'a> {
    fn new(tokens: Vec<SpannedToken>, source: &'a str, seal: boundary::Seal) -> Self {
        Self {
            _seal: seal,
            tokens,
            pos: 0,
            source,
            errors: Vec::new(),
            line_cursor: (0, 1),
            function_depth: 0,
            loop_depth: 0,
            stmt_depth: 0,
            top_level_stmts: 0,
            future_allowed: true,
        }
    }

    /// The one-based source line of byte `offset` (a line ends at `\n`, `\r\n` or a lone `\r`, as the lexer's
    /// NEWLINE). Diagnostic metadata only: no parse decision reads it.
    fn line_at(&mut self, offset: usize) -> usize {
        let (from, mut line) = match self.line_cursor {
            (at, line) if at <= offset => (at, line),
            _ => (0, 1),
        };
        let bytes = self.source.as_bytes();
        let offset = offset.min(bytes.len());
        line += (from..offset)
            .filter(|&i| {
                bytes[i] == b'\n' || (bytes[i] == b'\r' && bytes.get(i + 1) != Some(&b'\n'))
            })
            .count();
        self.line_cursor = (offset, line);
        line
    }

    // ── Token access ──────────────────────────────────────

    fn peek(&self) -> &Token {
        self.tokens
            .get(self.pos)
            .map(|t| &t.token)
            .unwrap_or(&Token::Eof)
    }

    /// `true` when the upcoming tokens introduce a comprehension clause —
    /// either `for ...` or `async for ...`. Used at the list / set /
    /// dict / generator-expression dispatch sites to decide between a
    /// plain literal and a comprehension.
    fn at_comprehension_start(&self) -> bool {
        let here = self.peek();
        if here == &Token::For {
            return true;
        }
        if here == &Token::Async {
            // Peek ahead one token; `async for` is the only valid form
            // here. Bare `async` in this position is a parse error.
            return self
                .tokens
                .get(self.pos + 1)
                .map(|t| t.token == Token::For)
                .unwrap_or(false);
        }
        false
    }

    fn peek_span(&self) -> Span {
        self.tokens
            .get(self.pos)
            .map(|t| Span::new(t.span.start, t.span.end))
            .unwrap_or(Span::dummy())
    }

    fn prev_span(&self) -> Span {
        if self.pos > 0 {
            self.tokens
                .get(self.pos - 1)
                .map(|t| Span::new(t.span.start, t.span.end))
                .unwrap_or(Span::dummy())
        } else {
            Span::dummy()
        }
    }

    fn advance(&mut self) -> SpannedToken {
        let tok = self.tokens.get(self.pos).cloned().unwrap_or(SpannedToken {
            token: Token::Eof,
            span: 0..0,
        });
        self.pos += 1;
        tok
    }

    fn expect(&mut self, expected: &Token) -> Result<SpannedToken, ParseError> {
        if self.peek() == expected {
            Ok(self.advance())
        } else {
            Err(self.error(format!("Expected {}, found {}", expected, self.peek())))
        }
    }

    fn expect_identifier(&mut self) -> Result<(String, Span), ParseError> {
        match self.peek().clone() {
            Token::Identifier(name) => {
                let span = self.peek_span();
                self.advance();
                Ok((name, span))
            }
            _ => Err(self.error(format!("Expected identifier, found {}", self.peek()))),
        }
    }

    /// Attribute names after `.` / `?.` may be any Python keyword — a JS-
    /// interop deviation (`p.finally(cb)`, `s.match(re)`, `params.class`).
    /// JS objects routinely expose such members and ES5+ allows reserved
    /// words as property names. Keywords stay reserved in every other
    /// position; this fires only in postfix attribute position
    /// (parse_postfix), never for bindings.
    fn expect_attr_name(&mut self) -> Result<(String, Span), ParseError> {
        if let Token::Identifier(name) = self.peek() {
            let name = name.clone();
            let span = self.peek_span();
            self.advance();
            return Ok((name, span));
        }
        let kw = match self.peek() {
            Token::False => "False",
            Token::None_ => "None",
            Token::True_ => "True",
            Token::And => "and",
            Token::As => "as",
            Token::Assert => "assert",
            Token::Async => "async",
            Token::Await => "await",
            Token::Break => "break",
            Token::Class => "class",
            Token::Continue => "continue",
            Token::Def => "def",
            Token::Del => "del",
            Token::Elif => "elif",
            Token::Else => "else",
            Token::Except => "except",
            Token::Finally => "finally",
            Token::For => "for",
            Token::From => "from",
            Token::Global => "global",
            Token::If => "if",
            Token::Import => "import",
            Token::In => "in",
            Token::Is => "is",
            Token::Lambda => "lambda",
            Token::Match => "match",
            Token::Nonlocal => "nonlocal",
            Token::Not => "not",
            Token::Or => "or",
            Token::Pass => "pass",
            Token::Raise => "raise",
            Token::Return => "return",
            Token::Try => "try",
            Token::While => "while",
            Token::With => "with",
            Token::Yield => "yield",
            _ => {
                return Err(self.error(format!("Expected identifier, found {}", self.peek())));
            }
        };
        let span = self.peek_span();
        self.advance();
        Ok((kw.to_string(), span))
    }

    fn at(&self, token: &Token) -> bool {
        std::mem::discriminant(self.peek()) == std::mem::discriminant(token)
    }

    fn at_any(&self, tokens: &[Token]) -> bool {
        tokens.iter().any(|t| self.at(t))
    }

    fn eat(&mut self, token: &Token) -> bool {
        if self.at(token) {
            self.advance();
            true
        } else {
            false
        }
    }

    fn skip_newlines(&mut self) {
        while self.at(&Token::Newline) {
            self.advance();
        }
    }

    /// Consume the terminator that ends a SIMPLE statement.
    ///
    /// A simple statement ends at NEWLINE, at `;` (inside a one-line suite),
    /// at DEDENT, or at EOF. Nothing else may follow it on the line.
    ///
    /// Every simple-statement parser used to end with a bare
    /// `self.eat(&Token::Newline)`, which is a NO-OP when the next token is not
    /// a newline. The statement loop then simply started a fresh statement
    /// wherever the last one stopped, so the parser silently accepted token
    /// soup with no separator at all: `x = 1 y = 2`, `pass pass`, `a b`,
    /// `import os x = 1` all "parsed" (as two statements). grammar/pyths.lark
    /// requires `simple_stmt: small_stmt _NEWLINE` and correctly rejected them,
    /// so this was a PARSER over-acceptance, not a grammar gap. Found by
    /// scripts/grammar-fuzz.py (direction B).
    fn expect_stmt_end(&mut self) -> Result<(), ParseError> {
        if self.at(&Token::Newline) {
            self.advance();
            return Ok(());
        }
        // Left for the caller to handle; they delimit the statement too.
        if self.at(&Token::Semicolon) || self.at(&Token::Dedent) || self.at(&Token::Eof) {
            return Ok(());
        }
        Err(self.error(format!(
            "Unexpected token after statement: {}; a statement ends at a              newline, a `;` (inside a one-line suite), or the end of the block",
            self.peek()
        )))
    }

    fn error(&self, message: String) -> ParseError {
        ParseError {
            message,
            span: self.peek_span(),
            notes: vec![],
        }
    }

    /// Like `error`, but points at a caller-supplied span rather than the
    /// current token — used where the offending construct was already consumed
    /// (e.g. B12 parameter-list diagnostics point at the parameter itself).
    fn error_at(&self, message: String, span: Span) -> ParseError {
        ParseError {
            message,
            span,
            notes: vec![],
        }
    }

    fn error_with_notes(&self, message: String, notes: Vec<String>) -> ParseError {
        ParseError {
            message,
            span: self.peek_span(),
            notes,
        }
    }

    /// Clean diagnostic emitted when the recursive-descent depth guard trips,
    /// in place of a native stack overflow. `what` names the construct
    /// (`"expression"` / `"block"`) for a more helpful message.
    fn error_too_deep(&self, what: &str) -> ParseError {
        self.error_with_notes(
            format!(
                "{} nested too deeply (exceeds the maximum of {} levels)",
                what, MAX_PARSE_DEPTH
            ),
            vec![format!(
                "simplify or split the deeply-nested {} — this limit guards against \
                 stack exhaustion on pathological input",
                what
            )],
        )
    }

    /// Expect a colon in a block-introducing statement context, with a helpful hint if missing.
    fn expect_colon_for(&mut self, keyword: &str) -> Result<SpannedToken, ParseError> {
        if self.peek() == &Token::Colon {
            Ok(self.advance())
        } else {
            Err(self.error_with_notes(
                format!("Expected ':', found {}", self.peek()),
                vec![format!(
                    "add ':' after the '{}' statement to start a block",
                    keyword
                )],
            ))
        }
    }

    /// Expect an RParen with a helpful hint if missing.
    fn expect_rparen(&mut self) -> Result<SpannedToken, ParseError> {
        if self.peek() == &Token::RParen {
            Ok(self.advance())
        } else {
            Err(self.error_with_notes(
                format!("Expected ')', found {}", self.peek()),
                vec!["you may have an unmatched '(' — add the closing ')'".to_string()],
            ))
        }
    }

    /// Skip tokens until we reach a newline, dedent, or EOF — used for block-level recovery.
    fn synchronize_block(&mut self) {
        loop {
            match self.peek() {
                Token::Newline => {
                    self.advance();
                    break;
                }
                Token::Dedent | Token::Eof => break,
                _ => {
                    self.advance();
                }
            }
        }
    }

    // ── Module ────────────────────────────────────────────

    /// The parts of one f-string token. A lone-surrogate refusal (a literal part, a format spec, or
    /// a string literal inside a replacement field) is recorded and the f-string stands as an empty
    /// one, so the refusal is the diagnostic, not a cascade after a statement the recovery dropped
    /// (the lexer does the same for a plain str literal).
    fn fstring_parts(
        &mut self,
        s: &pyths_lexer::FStr,
        start: Span,
    ) -> Result<Vec<pyths_syntax::ast::FStringPart>, ParseError> {
        match parse_fstring_parts(&s.body, s.raw, start) {
            Err(e) if e.message.contains(pyths_lexer::LONE_SURROGATE_KEY) => {
                self.errors.push(e);
                Ok(Vec::new())
            }
            r => r,
        }
    }

    pub fn parse_module(&mut self) -> Result<Module, Vec<ParseError>> {
        let start = self.peek_span();
        self.skip_newlines();
        let mut body = Vec::new();
        let mut errors = Vec::new();

        while !self.at(&Token::Eof) {
            self.skip_newlines();
            if self.at(&Token::Eof) {
                break;
            }
            match self.parse_stmt_line(&mut body) {
                Ok(()) => {}
                Err(e) => {
                    errors.push(e);
                    // Recovery: skip to next newline
                    while !self.at(&Token::Newline) && !self.at(&Token::Eof) {
                        self.advance();
                    }
                    if self.at(&Token::Newline) {
                        self.advance();
                    }
                }
            }
        }

        // Merge block-level recovery errors
        errors.append(&mut self.errors);

        if errors.is_empty() {
            let end = self.peek_span();
            Ok(Module {
                body,
                span: start.merge(end),
            })
        } else {
            Err(errors)
        }
    }

    // ── Statements ────────────────────────────────────────

    /// Parse one logical line as `;`-separated simple statements (with an
    /// optional trailing `;`), pushing each onto `out`. #218: `x = 1; y = 2`
    /// and a trailing `frq[i] += 1;` are legal Python outside a one-line suite
    /// too, but only `parse_block`'s inline form handled `;` before — the
    /// module loop and indented-block loop required a NEWLINE after each stmt.
    fn parse_stmt_line(&mut self, out: &mut Vec<Stmt>) -> Result<(), ParseError> {
        out.push(self.parse_stmt()?);
        while self.at(&Token::Semicolon) {
            self.advance();
            if self.at(&Token::Newline) || self.at(&Token::Eof) || self.at(&Token::Dedent) {
                break;
            }
            out.push(self.parse_stmt()?);
        }
        Ok(())
    }

    fn parse_stmt(&mut self) -> Result<Stmt, ParseError> {
        // #529: track statement nesting + the `__future__` position rule in
        // ONE place — every statement (module-level, suite, one-line suite,
        // `;`-separated) is parsed through here.
        self.stmt_depth += 1;
        let r = self.parse_stmt_inner();
        self.stmt_depth -= 1;
        if self.stmt_depth == 0 {
            let is_docstring = self.top_level_stmts == 0
                && matches!(&r, Ok(s) if matches!(&s.kind,
                    StmtKind::Expr(e) if matches!(e.kind, ExprKind::StringLiteral(_))));
            let keeps_future = matches!(&r, Ok(s) if is_future_import(s)) || is_docstring;
            if !keeps_future {
                self.future_allowed = false;
            }
            self.top_level_stmts += 1;
        }
        r
    }

    fn parse_stmt_inner(&mut self) -> Result<Stmt, ParseError> {
        // Recursion-depth guard for nested statement blocks: `if`/`while`/`for`/
        // `with`/`try`/… suites recurse `parse_stmt → parse_*_stmt → parse_block
        // → parse_stmt`. Sequential (non-nested) statements each enter and drop
        // this guard in turn, so a long flat body never trips it — only genuine
        // block nesting accumulates depth.
        let _guard = match DepthGuard::enter() {
            Some(g) => g,
            None => return Err(self.error_too_deep("block")),
        };
        self.skip_newlines();
        let start = self.peek_span();

        match self.peek().clone() {
            Token::Def => self.parse_func_def(false),
            Token::Async => {
                self.advance();
                match self.peek() {
                    Token::Def => self.parse_func_def(true),
                    Token::For => self.parse_for_stmt(true),
                    Token::With => self.parse_with_stmt(true),
                    _ => Err(self.error("Expected 'def', 'for', or 'with' after 'async'".into())),
                }
            }
            Token::Class => self.parse_class_def(),
            Token::If => self.parse_if_stmt(),
            Token::While => self.parse_while_stmt(),
            Token::For => self.parse_for_stmt(false),
            Token::Return => {
                // B12: `return` outside any function is invalid Python. Left
                // unchecked it emitted a top-level JS `return`, which Node
                // rejects with its own SyntaxError downstream.
                if self.function_depth == 0 {
                    return Err(self.error("'return' outside function".into()));
                }
                self.parse_return_stmt()
            }
            Token::Break => {
                // B12: `break` outside a loop is invalid Python.
                if self.loop_depth == 0 {
                    return Err(self.error("'break' outside loop".into()));
                }
                self.advance();
                self.expect_stmt_end()?;
                Ok(Stmt::new(StmtKind::Break, start))
            }
            Token::Continue => {
                // B12: `continue` outside a loop is invalid Python.
                if self.loop_depth == 0 {
                    return Err(self.error("'continue' outside loop".into()));
                }
                self.advance();
                self.expect_stmt_end()?;
                Ok(Stmt::new(StmtKind::Continue, start))
            }
            Token::Pass => {
                self.advance();
                self.expect_stmt_end()?;
                Ok(Stmt::new(StmtKind::Pass, start))
            }
            Token::Import => self.parse_import_stmt(),
            Token::From => self.parse_from_import_stmt(),
            Token::Try => self.parse_try_stmt(),
            Token::Raise => self.parse_raise_stmt(),
            Token::Assert => self.parse_assert_stmt(),
            Token::Global => self.parse_global_stmt(),
            Token::Nonlocal => self.parse_nonlocal_stmt(),
            Token::Del => self.parse_del_stmt(),
            Token::With => self.parse_with_stmt(false),
            Token::At => self.parse_decorated(),
            // `match` is a soft keyword: only a match statement as the leading
            // word of `match SUBJECT:` (with a top-level trailing colon);
            // otherwise it is an ordinary identifier and falls through to the
            // expression/assignment path below.
            Token::Identifier(ref name) if name == "match" && self.looks_like_match_stmt() => {
                self.parse_match_stmt()
            }
            Token::Identifier(ref name) => {
                if let Some(suggestion) = suggest_keyword(name) {
                    Err(self.error_with_notes(
                        format!("Unknown statement '{}', found {}", name, self.peek()),
                        vec![format!("did you mean '{}'?", suggestion)],
                    ))
                } else {
                    self.parse_expr_or_assign_stmt()
                }
            }
            _ => self.parse_expr_or_assign_stmt(),
        }
    }

    fn parse_func_def(&mut self, is_async: bool) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Def)?;
        let (name, _) = self.expect_identifier()?;
        self.expect(&Token::LParen)?;
        let params = self.parse_params()?;
        self.expect_rparen()?;

        let return_type = if self.eat(&Token::Arrow) {
            Some(self.parse_expr()?)
        } else {
            None
        };

        self.expect_colon_for("def")?;
        // B12: the body opens a new function scope. `return` becomes legal
        // (function_depth > 0) and any enclosing loop no longer makes `break`/
        // `continue` legal here (loop_depth resets, restored after the body).
        let saved_loop = self.loop_depth;
        self.function_depth += 1;
        self.loop_depth = 0;
        let body_result = self.parse_block();
        self.function_depth -= 1;
        self.loop_depth = saved_loop;
        let body = body_result?;
        let end = body.last().map(|s| s.span).unwrap_or(start);

        Ok(Stmt::new(
            StmtKind::FuncDef {
                source_name: None,
                name,
                params,
                body,
                decorator_list: vec![],
                return_type,
                is_async,
            },
            start.merge(end),
        ))
    }

    fn parse_params(&mut self) -> Result<Vec<Param>, ParseError> {
        self.parse_param_list(&Token::RParen, true)
    }

    /// The refusal of a parameter list CPython's grammar or symbol table refuses.
    fn param_list_error(&self, what: &str, span: Span) -> ParseError {
        self.error_at(format!("{what} [{PARAM_LIST_KEY}]"), span)
    }

    /// THE parameter list of a `def` (`end` = `)`, annotations allowed) and of a `lambda` (`end` = `:`), without the
    /// closing token. Every list CPython refuses is refused here with [`PARAM_LIST_KEY`]: `Grammar/python.gram`
    /// (`parameters` / `lambda_parameters` and their `invalid_*` rules) and the duplicate-name check of
    /// `Python/symtable.c:symtable_add_def_helper`. The `/` and the bare `*` are markers, not parameters: they are
    /// kept as `Param::pos_only` and `Param::kw_only`.
    fn parse_param_list(
        &mut self,
        end: &Token,
        annotations: bool,
    ) -> Result<Vec<Param>, ParseError> {
        let mut params: Vec<Param> = Vec::new();
        let mut seen_names: std::collections::HashSet<String> = std::collections::HashSet::new();
        let mut seen_default = false; // an optional positional parameter was seen (a `/` does not reset it)
        let mut seen_slash = false;
        let mut after_star = false; // past a `*` / `*args`: the keyword-only group
        let mut seen_kwargs = false; // past a `**kwargs`: nothing may follow
        let mut bare_star: Option<Span> = None; // a bare `*` that no named parameter follows yet

        while !self.at(end) {
            let start = self.peek_span();
            if seen_kwargs {
                return Err(self.param_list_error(
                    "parameter after **kwargs — the var-keyword parameter must be last",
                    start,
                ));
            }

            if self.eat(&Token::Slash) {
                if seen_slash {
                    return Err(self.param_list_error("`/` may appear only once", start));
                }
                if after_star {
                    return Err(self.param_list_error("`/` must be ahead of `*`", start));
                }
                if params.is_empty() {
                    return Err(
                        self.param_list_error("at least one parameter must precede `/`", start)
                    );
                }
                seen_slash = true;
                // every parameter so far is positional-only
                for p in &mut params {
                    p.pos_only = true;
                }
                if !self.eat(&Token::Comma) {
                    break;
                }
                continue;
            }

            let mut is_args = false;
            let is_kwargs = self.eat(&Token::DoubleStar);
            if !is_kwargs && self.eat(&Token::Star) {
                if after_star {
                    return Err(self.param_list_error("`*` may appear only once", start));
                }
                after_star = true;
                if self.at(&Token::Comma) || self.at(end) {
                    bare_star = Some(start);
                    if !self.eat(&Token::Comma) {
                        break;
                    }
                    continue;
                }
                is_args = true;
            }

            if is_kwargs {
                if let Some(star) = bare_star {
                    return Err(
                        self.param_list_error("named parameters must follow a bare `*`", star)
                    );
                }
            }
            bare_star = None;
            let (name, name_span) = self.expect_identifier()?;
            if !seen_names.insert(name.clone()) {
                return Err(self.param_list_error(
                    &format!("duplicate parameter '{name}' in function definition"),
                    name_span,
                ));
            }

            let annotation = if annotations && self.eat(&Token::Colon) {
                Some(Box::new(self.parse_expr()?))
            } else {
                None
            };

            let default_span = self.peek_span();
            let default = if self.eat(&Token::Eq) {
                if is_args || is_kwargs {
                    return Err(self.param_list_error(
                        "a `*args` / `**kwargs` parameter cannot have a default value",
                        default_span,
                    ));
                }
                Some(self.parse_expr()?)
            } else {
                None
            };

            // among the positional parameters a required one may not follow an optional one
            if !is_args && !is_kwargs && !after_star {
                if default.is_some() {
                    seen_default = true;
                } else if seen_default {
                    return Err(self.param_list_error(
                        "non-default parameter follows a default parameter",
                        start,
                    ));
                }
            }

            params.push(Param {
                name,
                annotation,
                default,
                is_args,
                is_kwargs,
                kw_only: after_star && !is_args && !is_kwargs,
                pos_only: false,
                span: start,
            });
            seen_kwargs = is_kwargs;

            if !self.eat(&Token::Comma) {
                break;
            }
        }
        if let Some(star) = bare_star {
            return Err(self.param_list_error("named parameters must follow a bare `*`", star));
        }

        Ok(params)
    }

    fn parse_class_def(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Class)?;
        let (name, _) = self.expect_identifier()?;

        let bases = if self.eat(&Token::LParen) {
            let mut bases = Vec::new();
            if !self.at(&Token::RParen) {
                loop {
                    bases.push(self.parse_expr()?);
                    if self.at(&Token::Eq) {
                        // `class C(B, metaclass=M)` / `class C(B, k=v)`: CPython passes these to the metaclass
                        // (`builtin___build_class__`, `__init_subclass__`); not supported -- refused by name
                        return Err(self.error(
                            "class keyword arguments (`metaclass=...`, `k=v`) are not supported [class-keywords]"
                                .into(),
                        ));
                    }
                    if !self.eat(&Token::Comma) {
                        break;
                    }
                    if self.at(&Token::RParen) {
                        break;
                    }
                }
            }
            self.expect(&Token::RParen)?;
            bases
        } else {
            vec![]
        };

        self.expect_colon_for("class")?;
        // B12: a class body is not a function and not a loop — a bare `break`/
        // `continue`/`return` directly in it is invalid Python even when the
        // class is nested in a loop. Reset loop_depth for the body (function
        // scope is unchanged; methods re-enter via parse_func_def).
        let saved_loop = self.loop_depth;
        self.loop_depth = 0;
        let body_result = self.parse_block();
        self.loop_depth = saved_loop;
        let body = body_result?;
        let end = body.last().map(|s| s.span).unwrap_or(start);

        Ok(Stmt::new(
            StmtKind::ClassDef {
                source_name: None,
                name,
                bases,
                body,
                decorator_list: vec![],
            },
            start.merge(end),
        ))
    }

    fn parse_if_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::If)?;
        let test = self.parse_expr()?;
        self.expect_colon_for("if")?;
        let body = self.parse_block()?;

        let mut elif_clauses = Vec::new();
        let mut else_body = None;

        self.skip_newlines();
        while self.eat(&Token::Elif) {
            let cond = self.parse_expr()?;
            self.expect(&Token::Colon)?;
            let elif_body = self.parse_block()?;
            elif_clauses.push((cond, elif_body));
            self.skip_newlines();
        }

        if self.eat(&Token::Else) {
            self.expect(&Token::Colon)?;
            else_body = Some(self.parse_block()?);
        }

        let end_span = else_body
            .as_ref()
            .and_then(|b| b.last().map(|s| s.span))
            .or(elif_clauses
                .last()
                .and_then(|(_, b)| b.last().map(|s| s.span)))
            .or(body.last().map(|s| s.span))
            .unwrap_or(start);

        Ok(Stmt::new(
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            },
            start.merge(end_span),
        ))
    }

    fn parse_while_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::While)?;
        let test = self.parse_expr()?;
        self.expect_colon_for("while")?;
        // B12: `break`/`continue` are legal inside the loop body (loop_depth > 0)
        // but NOT inside the `else` clause, which runs after the loop finishes.
        self.loop_depth += 1;
        let body_result = self.parse_block();
        self.loop_depth -= 1;
        let body = body_result?;

        let mut else_body = None;
        self.skip_newlines();
        if self.eat(&Token::Else) {
            self.expect(&Token::Colon)?;
            else_body = Some(self.parse_block()?);
        }

        let end = else_body
            .as_ref()
            .and_then(|b| b.last().map(|s| s.span))
            .or(body.last().map(|s| s.span))
            .unwrap_or(start);

        Ok(Stmt::new(
            StmtKind::While {
                test,
                body,
                else_body,
            },
            start.merge(end),
        ))
    }

    fn parse_for_stmt(&mut self, is_async: bool) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::For)?;
        let target = self.parse_target_list()?;
        self.expect(&Token::In)?;
        // The iterable is an exprlist: `for obj in c, cc:` iterates a bare
        // (unparenthesized) tuple, like CPython (autotester data_classes).
        let mut iter = self.parse_expr()?;
        if self.at(&Token::Comma) {
            let start_span = iter.span;
            let mut elts = vec![iter];
            while self.eat(&Token::Comma) {
                if self.at(&Token::Colon) {
                    break; // trailing comma: `for x in a, b,:`
                }
                elts.push(self.parse_expr()?);
            }
            let end_span = elts.last().map(|e| e.span).unwrap_or(start_span);
            iter = Expr::new(ExprKind::Tuple(elts), start_span.merge(end_span));
        }
        self.expect_colon_for("for")?;
        // B12: `break`/`continue` legal inside the loop body, not the `else`.
        self.loop_depth += 1;
        let body_result = self.parse_block();
        self.loop_depth -= 1;
        let body = body_result?;

        let mut else_body = None;
        self.skip_newlines();
        if self.eat(&Token::Else) {
            self.expect(&Token::Colon)?;
            else_body = Some(self.parse_block()?);
        }

        let end = else_body
            .as_ref()
            .and_then(|b| b.last().map(|s| s.span))
            .or(body.last().map(|s| s.span))
            .unwrap_or(start);

        Ok(Stmt::new(
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            },
            start.merge(end),
        ))
    }

    fn parse_target_list(&mut self) -> Result<Expr, ParseError> {
        let first = self.parse_target_item()?;
        if self.at(&Token::Comma) && !self.at(&Token::In) {
            let start = first.span;
            let mut elts = vec![first];
            while self.eat(&Token::Comma) {
                if self.at(&Token::In) || self.at(&Token::Eq) {
                    break;
                }
                elts.push(self.parse_target_item()?);
            }
            let end = elts.last().map(|e| e.span).unwrap_or(start);
            Ok(Expr::new(ExprKind::Tuple(elts), start.merge(end)))
        } else {
            Ok(first)
        }
    }

    /// One element of a for-target list. Round-2 pythonic sweep: targets
    /// may be starred (`for x, *ys in ...`) in both plain for statements
    /// and comprehension clauses — previously `*` here was a parse error
    /// ("Expected in, found ...").
    fn parse_target_item(&mut self) -> Result<Expr, ParseError> {
        if self.at(&Token::Star) {
            let start = self.peek_span();
            self.advance();
            let inner = self.parse_primary()?;
            let end = inner.span;
            return Ok(Expr::new(
                ExprKind::Starred(Box::new(inner)),
                start.merge(end),
            ));
        }
        self.parse_primary()
    }

    fn parse_return_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Return)?;
        // A bare `return` is terminated by NEWLINE, EOF, or — inside a one-line
        // suite — a SEMICOLON (`if x: return; y = 1`). Without the Semicolon
        // arm we fall into parse_expr() and report "Unexpected token: ;", even
        // though every other simple statement (`pass;`, `break;`, `del a;`,
        // and even `return 1;`) accepts the same terminator. Found by
        // scripts/grammar-fuzz.py.
        let value =
            if self.at(&Token::Newline) || self.at(&Token::Eof) || self.at(&Token::Semicolon) {
                None
            } else {
                // A return value is a testlist, so `return a, b` yields a tuple —
                // parse_expr_list, not parse_expr (which stops at the first comma
                // and reports "Unexpected token: ,"). Issue #200.
                Some(self.parse_expr_list()?)
            };
        let end = value.as_ref().map(|e| e.span).unwrap_or(start);
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Return(value), start.merge(end)))
    }

    fn parse_import_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Import)?;

        // PythScribe extension: `import "./styles.css"` — a bare string
        // literal names a side-effect-only asset import (CSS/SCSS/images/
        // etc.), emitted verbatim to JS. Not valid Python syntax; only this
        // exact shape (a single string literal, nothing else on the line)
        // takes this path — anything else falls through to the normal
        // `import module[, module ...]` grammar below.
        if let Token::String_(s) = self.peek().clone() {
            let end = self.peek_span();
            self.advance();
            // Only the exact shape `import "<string>"` (nothing else on the
            // line) takes this path — `import "./x.css" as y`, trailing
            // commas, etc. are malformed and must still be parse errors,
            // not silently truncated.
            // SEMICOLON terminates the statement just as NEWLINE does, inside a
            // one-line suite (`if dev: import "./debug.css"; run()`).
            if !self.at(&Token::Newline) && !self.at(&Token::Eof) && !self.at(&Token::Semicolon) {
                return Err(self.error(
                    "Unexpected token after side-effect import string literal; \
                     `import \"<path>\"` accepts no alias, no trailing comma, \
                     and no further names"
                        .to_string(),
                ));
            }
            self.expect_stmt_end()?;
            return Ok(Stmt::new(StmtKind::ImportSideEffect(s), start.merge(end)));
        }

        let mut names = Vec::new();
        loop {
            let (name, _) = self.expect_identifier()?;
            let mut full_name = name;
            while self.eat(&Token::Dot) {
                let (part, _) = self.expect_identifier()?;
                full_name = format!("{}.{}", full_name, part);
            }
            let alias = if self.eat(&Token::As) {
                let (alias, _) = self.expect_identifier()?;
                Some(alias)
            } else {
                None
            };
            names.push(ImportAlias {
                source_module: None,
                name: full_name,
                alias,
            });
            if !self.eat(&Token::Comma) {
                break;
            }
        }
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Import { names }, start))
    }

    fn parse_from_import_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::From)?;

        // Python relative imports: count leading dots as the level.
        // `from . import x`     → level=1, module=""
        // `from ..foo import x` → level=2, module="foo"
        // `from ...foo import x`→ level=3, module="foo" (lexer fuses ... into Ellipsis)
        // `from foo import x`   → level=0, module="foo"
        let mut level: u32 = 0;
        loop {
            if self.eat(&Token::Ellipsis) {
                level += 3;
            } else if self.eat(&Token::Dot) {
                level += 1;
            } else {
                break;
            }
        }

        // If level > 0, the module name is optional (`from . import x`).
        // If level == 0, an identifier is required.
        let full_module = if self.peek() == &Token::Import {
            // No identifier — must be a bare relative import (`from . import x`).
            if level == 0 {
                return Err(self.error("Expected module name after 'from'".to_string()));
            }
            String::new()
        } else {
            let (module, _) = self.expect_identifier()?;
            let mut full_module = module;
            while self.eat(&Token::Dot) {
                let (part, _) = self.expect_identifier()?;
                full_module = format!("{}.{}", full_module, part);
            }
            full_module
        };

        self.expect(&Token::Import)?;
        let mut names = Vec::new();
        // `from module import *` — represented by a single "*" sentinel alias.
        // Codegen no-ops the erased modules (typing/dataclasses/pydantic) and
        // emits a namespace import for the rest.
        if self.eat(&Token::Star) {
            names.push(ImportAlias {
                source_module: None,
                name: "*".to_string(),
                alias: None,
            });
        } else {
            // Python allows the imported-name list to be wrapped in
            // parentheses — `from x import (a, b as c,)` — which enables
            // multi-line lists (the lexer already suppresses NEWLINE inside
            // brackets) and a trailing comma. Purely syntactic: same AST as
            // the unparenthesized form. Plain `import (a)` stays an error.
            let parenthesized = self.eat(&Token::LParen);
            loop {
                let (name, _) = self.expect_identifier()?;
                let alias = if self.eat(&Token::As) {
                    let (alias, _) = self.expect_identifier()?;
                    Some(alias)
                } else {
                    None
                };
                names.push(ImportAlias {
                    source_module: None,
                    name,
                    alias,
                });
                if !self.eat(&Token::Comma) {
                    break;
                }
                // Trailing comma is only legal in the parenthesized form.
                if parenthesized && self.at(&Token::RParen) {
                    break;
                }
            }
            if parenthesized {
                self.expect(&Token::RParen)?;
            }
        }
        // #529: `from __future__ import …` is a COMPILE-TIME DIRECTIVE, not a
        // module import. Validate it exactly like CPython 3.14 (the feature
        // names, `braces`, and the beginning-of-file rule) at the one parser
        // authority; `crate::parse` then drops it from the module body so no
        // backend (JS, WASM/routing, bundle/relstar import graph) ever sees an
        // import of a `__future__` module.
        if level == 0 && full_module == "__future__" {
            if self.stmt_depth > 1 || !self.future_allowed {
                return Err(self.error_at(
                    "from __future__ imports must occur at the beginning of the file".to_string(),
                    start,
                ));
            }
            for n in &names {
                if n.name == "braces" {
                    return Err(self.error_at("not a chance".to_string(), start));
                }
                if !FUTURE_FEATURES.contains(&n.name.as_str()) {
                    return Err(
                        self.error_at(format!("future feature {} is not defined", n.name), start)
                    );
                }
                if n.name == "barry_as_FLUFL" {
                    // Valid in CPython, but it changes the grammar (`<>` for
                    // `!=`), which PythScribe does not implement — refuse
                    // loudly rather than compile under the wrong grammar.
                    return Err(self.error_at(
                        "future feature barry_as_FLUFL is not supported by PythScribe (it swaps `!=` for `<>`)"
                            .to_string(),
                        start,
                    ));
                }
            }
        }
        self.expect_stmt_end()?;
        Ok(Stmt::new(
            StmtKind::ImportFrom {
                module: full_module,
                names,
                level,
            },
            start,
        ))
    }

    fn parse_try_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Try)?;
        self.expect(&Token::Colon)?;
        let body = self.parse_block()?;

        let mut handlers = Vec::new();
        let mut else_body = None;
        let mut finally_body = None;

        self.skip_newlines();
        while self.at(&Token::Except) {
            let except_start = self.peek_span().start;
            self.expect(&Token::Except)?;
            let handler_start = self.peek_span();
            let exc_type = if !self.at(&Token::Colon) {
                Some(self.parse_expr()?)
            } else {
                None
            };
            let name = if self.eat(&Token::As) {
                let (n, _) = self.expect_identifier()?;
                Some(n)
            } else {
                None
            };
            self.expect(&Token::Colon)?;
            let line = self.line_at(except_start);
            let handler_body = self.parse_block()?;
            handlers.push(ExceptHandler {
                exc_type,
                name,
                body: handler_body,
                span: handler_start,
                line,
            });
            self.skip_newlines();
        }

        if self.eat(&Token::Else) {
            self.expect(&Token::Colon)?;
            else_body = Some(self.parse_block()?);
            self.skip_newlines();
        }

        if self.eat(&Token::Finally) {
            self.expect(&Token::Colon)?;
            finally_body = Some(self.parse_block()?);
        }

        Ok(Stmt::new(
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            },
            start,
        ))
    }

    fn parse_raise_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Raise)?;
        // Same one-line-suite terminator as `return` — `if x: raise;` is legal.
        let value =
            if self.at(&Token::Newline) || self.at(&Token::Eof) || self.at(&Token::Semicolon) {
                None
            } else {
                Some(self.parse_expr()?)
            };
        // `raise X from Y` — explicit exception chaining (PEP 3134).
        let cause = if value.is_some() && self.at(&Token::From) {
            self.expect(&Token::From)?;
            Some(self.parse_expr()?)
        } else {
            None
        };
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Raise(value, cause), start))
    }

    fn parse_assert_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Assert)?;
        let test = self.parse_expr()?;
        let msg = if self.eat(&Token::Comma) {
            Some(self.parse_expr()?)
        } else {
            None
        };
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Assert { test, msg }, start))
    }

    fn parse_global_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Global)?;
        let mut names = Vec::new();
        loop {
            let (name, _) = self.expect_identifier()?;
            names.push(name);
            if !self.eat(&Token::Comma) {
                break;
            }
        }
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Global(names), start))
    }

    fn parse_nonlocal_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Nonlocal)?;
        let mut names = Vec::new();
        loop {
            let (name, _) = self.expect_identifier()?;
            names.push(name);
            if !self.eat(&Token::Comma) {
                break;
            }
        }
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Nonlocal(names), start))
    }

    fn parse_del_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::Del)?;
        let mut targets = Vec::new();
        loop {
            // #101: `del d[k]` / `del obj.attr` need the postfix trailers
            // (subscript / attribute); parse_primary stopped at the bare
            // name, leaving `[k]` as a detached statement.
            targets.push(self.parse_postfix()?);
            if !self.eat(&Token::Comma) {
                break;
            }
        }
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Del(targets), start))
    }

    fn parse_with_stmt(&mut self, is_async: bool) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        self.expect(&Token::With)?;
        let mut items = Vec::new();
        loop {
            let context_expr = self.parse_expr()?;
            let optional_var = if self.eat(&Token::As) {
                Some(self.parse_primary()?)
            } else {
                None
            };
            items.push(WithItem {
                context_expr,
                optional_var,
            });
            if !self.eat(&Token::Comma) {
                break;
            }
        }
        self.expect(&Token::Colon)?;
        let body = self.parse_block()?;

        Ok(Stmt::new(
            StmtKind::With {
                items,
                body,
                is_async,
            },
            start,
        ))
    }

    fn parse_match_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        // `match` is a soft keyword — it lexes as `Identifier("match")`, so
        // consume it directly rather than `expect(Token::Match)`.
        debug_assert!(self.at_soft_match());
        self.advance();
        let subject = self.parse_expr()?;
        self.expect(&Token::Colon)?;
        self.expect(&Token::Newline)?;
        self.expect(&Token::Indent)?;

        let mut cases = Vec::new();
        // #79: `case` is a SOFT keyword — it lexes as a plain Identifier
        // and is only special as the leading word of a clause directly
        // inside a `match` suite (mirroring CPython).
        while self.at_soft_case() {
            cases.push(self.parse_match_case()?);
            self.skip_newlines();
        }

        self.expect(&Token::Dedent)?;

        Ok(Stmt::new(StmtKind::Match { subject, cases }, start))
    }

    /// True when the next token is the soft keyword `case` (a plain
    /// Identifier whose text is "case") — see #79.
    fn at_soft_case(&self) -> bool {
        matches!(self.peek(), Token::Identifier(s) if s == "case")
    }

    /// True when the next token is the soft keyword `match` (Identifier "match").
    fn at_soft_match(&self) -> bool {
        matches!(self.peek(), Token::Identifier(s) if s == "match")
    }

    /// Disambiguate `match` (Identifier at statement start) as a match STATEMENT
    /// vs an ordinary identifier. A match statement is `match SUBJECT:` — the
    /// token after `match` must begin a subject expression (not an assignment,
    /// call, attribute, subscript, etc.), and the logical line must carry a
    /// top-level trailing colon. `match (x)` / `match [x]` are treated as a
    /// call / subscript (the common case); a parenthesised-subject match needs
    /// no parens (`match x:`), so nothing correct is lost.
    fn looks_like_match_stmt(&self) -> bool {
        let next = match self.tokens.get(self.pos + 1) {
            Some(st) => &st.token,
            None => return false,
        };
        // Tokens that mean `match` is being USED as a name.
        match next {
            Token::Eq
            | Token::Dot
            | Token::Comma
            | Token::Colon
            | Token::Semicolon
            | Token::Newline
            | Token::Eof
            | Token::RParen
            | Token::RBracket
            | Token::RBrace
            | Token::PlusEq
            | Token::MinusEq
            | Token::StarEq
            | Token::SlashEq
            | Token::PercentEq
            | Token::DoubleStarEq
            | Token::DoubleSlashEq
            | Token::AmpEq
            | Token::PipeEq
            | Token::CaretEq
            | Token::ShiftLeftEq
            | Token::ShiftRightEq
            | Token::Plus
            | Token::Minus
            | Token::Star
            | Token::Slash
            | Token::Percent
            | Token::DoubleSlash
            | Token::EqEq
            | Token::NotEq
            | Token::Lt
            | Token::Gt
            | Token::LtEq
            | Token::GtEq
            | Token::And
            | Token::Or
            | Token::In
            | Token::Is
            | Token::If => return false,
            // #288 (C): `match [7]:` / `match (x):` — a list/parenthesised
            // SUBJECT, previously auto-rejected as a subscript/call of a
            // variable named `match` ("Unexpected token: INDENT"). Still
            // ambiguous with a subscript statement (`match[1:]`), a call
            // (`match(x)`), or an annotated subscript target
            // (`match[7]: int`) — so require the logical line to END with a
            // top-level colon (a match suite header); anything else stays an
            // expression statement. CPython's PEG resolves the same shapes
            // in favour of the match statement only when the full
            // `match SUBJECT ':'` header fits.
            Token::LBracket | Token::LParen => {
                let mut depth = 0i32;
                let mut i = self.pos + 1;
                let mut trailing_toplevel_colon = false;
                while let Some(st) = self.tokens.get(i) {
                    match &st.token {
                        Token::Newline | Token::Eof => break,
                        Token::LParen | Token::LBracket | Token::LBrace => {
                            depth += 1;
                            trailing_toplevel_colon = false;
                        }
                        Token::RParen | Token::RBracket | Token::RBrace => {
                            depth -= 1;
                            trailing_toplevel_colon = false;
                        }
                        Token::Colon if depth == 0 => trailing_toplevel_colon = true,
                        _ => trailing_toplevel_colon = false,
                    }
                    i += 1;
                }
                return trailing_toplevel_colon;
            }
            _ => {}
        }
        // Otherwise require a top-level trailing colon on this logical line.
        let mut depth = 0i32;
        let mut i = self.pos + 1;
        while let Some(st) = self.tokens.get(i) {
            match &st.token {
                Token::Newline | Token::Eof => break,
                Token::LParen | Token::LBracket | Token::LBrace => depth += 1,
                Token::RParen | Token::RBracket | Token::RBrace => depth -= 1,
                Token::Colon if depth == 0 => return true,
                _ => {}
            }
            i += 1;
        }
        false
    }

    fn parse_match_case(&mut self) -> Result<MatchCase, ParseError> {
        if !self.at_soft_case() {
            return Err(self.error("Expected `case` clause in match statement".into()));
        }
        self.advance(); // consume the soft `case` identifier
        let mut pattern = self.parse_pattern()?;

        // #323: bare (unparenthesized) tuple pattern `case 1, 2:` — a
        // top-level comma makes the case a sequence pattern, identical to
        // the parenthesized `case (1, 2):` form. A trailing comma before the
        // guard/colon is allowed (`case 1, 2,:`).
        if self.at(&Token::Comma) {
            let mut patterns = vec![pattern];
            while self.eat(&Token::Comma) {
                if self.at(&Token::Colon) || self.at(&Token::If) {
                    break; // trailing comma
                }
                if self.eat(&Token::Star) {
                    if matches!(self.peek(), Token::Identifier(_)) {
                        let (name, _) = self.expect_identifier()?;
                        if name == "_" {
                            patterns.push(Pattern::Star(None));
                        } else {
                            patterns.push(Pattern::Star(Some(name)));
                        }
                    } else {
                        patterns.push(Pattern::Star(None));
                    }
                } else {
                    patterns.push(self.parse_pattern()?);
                }
            }
            pattern = Pattern::Sequence(patterns);
        }

        // Optional guard: `if condition`
        let guard = if self.eat(&Token::If) {
            Some(self.parse_expr()?)
        } else {
            None
        };

        self.expect(&Token::Colon)?;
        let body = self.parse_block()?;

        Ok(MatchCase {
            pattern,
            guard,
            body,
        })
    }

    fn parse_pattern(&mut self) -> Result<Pattern, ParseError> {
        let mut pattern = self.parse_pattern_atom()?;

        // OR pattern: `pat1 | pat2`
        if self.at(&Token::Pipe) {
            let mut alternatives = vec![pattern];
            while self.eat(&Token::Pipe) {
                alternatives.push(self.parse_pattern_atom()?);
            }
            pattern = Pattern::Or(alternatives);
        }

        // AS pattern: `pattern as name`
        if self.eat(&Token::As) {
            let (name, _) = self.expect_identifier()?;
            pattern = Pattern::As {
                pattern: Box::new(pattern),
                name,
            };
        }

        Ok(pattern)
    }

    /// port: Grammar/python.gram `literal_pattern` -> `signed_number !('+' | '-')` | `complex_number`, with
    /// `complex_number: signed_real_number ('+' | '-') imaginary_number` (`_PyPegen_ensure_real` /
    /// `_PyPegen_ensure_imaginary` give the two messages). The AST is CPython's: a negative float or imaginary
    /// NUMBER is `UnaryOp(Neg, number)`, a complex is `BinOp(real, Add | Sub, imaginary)`; an integer keeps the
    /// folded `Expr::int(-n)` / `BigIntLiteral("-d")`.
    fn parse_number_pattern(&mut self) -> Result<Pattern, ParseError> {
        let (real, real_is_imag) = self.parse_signed_number_pattern()?;
        let op = match self.peek() {
            Token::Plus => BinOp::Add,
            Token::Minus => BinOp::Sub,
            _ => return Ok(Pattern::Literal(real)),
        };
        if real_is_imag {
            return Err(self.error("real number required in complex literal".into()));
        }
        self.advance();
        let imag = match self.peek().clone() {
            Token::Imaginary(n) => {
                self.advance();
                Expr::new(ExprKind::ImagLiteral(n), self.prev_span())
            }
            Token::Integer(_) | Token::BigInteger(_) | Token::Float(_) => {
                return Err(self.error("imaginary number required in complex literal".into()));
            }
            _ => return Err(self.error(format!("Unexpected token in pattern: {:?}", self.peek()))),
        };
        let span = real.span.merge(imag.span);
        Ok(Pattern::Literal(Expr::new(
            ExprKind::BinOp {
                left: Box::new(real),
                op,
                right: Box::new(imag),
            },
            span,
        )))
    }

    /// `signed_number: NUMBER | '-' NUMBER` -> (the literal, whether the NUMBER is imaginary).
    fn parse_signed_number_pattern(&mut self) -> Result<(Expr, bool), ParseError> {
        let neg_span = self.peek_span();
        let neg = self.eat(&Token::Minus);
        let negate = |e: Expr, neg: bool| {
            if !neg {
                return e;
            }
            let span = neg_span.merge(e.span);
            Expr::new(
                ExprKind::UnaryOp {
                    op: UnaryOp::Neg,
                    operand: Box::new(e),
                },
                span,
            )
        };
        match self.peek().clone() {
            Token::Integer(n) => {
                self.advance();
                Ok((Expr::int(if neg { -n } else { n }, self.prev_span()), false))
            }
            Token::BigInteger(d) => {
                self.advance();
                let d = if neg { format!("-{d}") } else { d };
                Ok((
                    Expr::new(ExprKind::BigIntLiteral(d), self.prev_span()),
                    false,
                ))
            }
            Token::Float(n) => {
                self.advance();
                let lit = Expr::new(ExprKind::FloatLiteral(n), self.prev_span());
                Ok((negate(lit, neg), false))
            }
            Token::Imaginary(n) => {
                self.advance();
                let lit = Expr::new(ExprKind::ImagLiteral(n), self.prev_span());
                Ok((negate(lit, neg), true))
            }
            _ if neg => Err(self.error("Expected number after '-' in pattern".into())),
            _ => Err(self.error(format!("Unexpected token in pattern: {:?}", self.peek()))),
        }
    }

    fn parse_pattern_atom(&mut self) -> Result<Pattern, ParseError> {
        match self.peek().clone() {
            // Wildcard: _
            Token::Identifier(ref name) if name == "_" => {
                self.advance();
                Ok(Pattern::Wildcard)
            }
            // None/True/False literals
            Token::None_ => {
                self.advance();
                Ok(Pattern::Literal(Expr::none(self.prev_span())))
            }
            Token::True_ => {
                self.advance();
                Ok(Pattern::Literal(Expr::bool_lit(true, self.prev_span())))
            }
            Token::False => {
                self.advance();
                Ok(Pattern::Literal(Expr::bool_lit(false, self.prev_span())))
            }
            // Number literal: Grammar/python.gram `literal_pattern`'s `signed_number` and `complex_number`
            Token::Integer(_)
            | Token::BigInteger(_)
            | Token::Float(_)
            | Token::Imaginary(_)
            | Token::Minus => self.parse_number_pattern(),
            // String literal
            Token::String_(ref s) => {
                let s = s.clone();
                self.advance();
                Ok(Pattern::Literal(Expr::string(s, self.prev_span())))
            }
            // Sequence pattern: [a, b, c]
            Token::LBracket => {
                self.advance();
                let mut patterns = Vec::new();
                while !self.at(&Token::RBracket) {
                    if self.eat(&Token::Star) {
                        // Star pattern: *rest
                        if self.at(&Token::Identifier(String::new()))
                            || matches!(self.peek(), Token::Identifier(_))
                        {
                            let (name, _) = self.expect_identifier()?;
                            if name == "_" {
                                patterns.push(Pattern::Star(None));
                            } else {
                                patterns.push(Pattern::Star(Some(name)));
                            }
                        } else {
                            patterns.push(Pattern::Star(None));
                        }
                    } else {
                        patterns.push(self.parse_pattern()?);
                    }
                    if !self.eat(&Token::Comma) {
                        break;
                    }
                }
                self.expect(&Token::RBracket)?;
                Ok(Pattern::Sequence(patterns))
            }
            // Mapping pattern: {key: pattern}
            Token::LBrace => {
                self.advance();
                let mut pairs = Vec::new();
                while !self.at(&Token::RBrace) {
                    let key = self.parse_expr()?;
                    self.expect(&Token::Colon)?;
                    let pattern = self.parse_pattern()?;
                    pairs.push((key, pattern));
                    if !self.eat(&Token::Comma) {
                        break;
                    }
                }
                self.expect(&Token::RBrace)?;
                Ok(Pattern::Mapping(pairs))
            }
            // Identifier — could be capture, class pattern, or value pattern
            Token::Identifier(ref name) => {
                let name = name.clone();
                self.advance();

                // A class-pattern diagnostic is recorded and the pattern still parses, so the diagnostic is
                // the one the user sees, not a cascade after a `case` the recovery dropped.
                let mut diag = None;
                let mut cls = name.clone();
                let cls_span = self.prev_span();

                // Check for dotted value pattern: Color.RED
                if self.at(&Token::Dot) {
                    let mut expr = Expr::name(&name, self.prev_span());
                    while self.eat(&Token::Dot) {
                        let (attr, _) = self.expect_identifier()?;
                        cls = format!("{cls}.{attr}");
                        let span = expr.span.merge(self.prev_span());
                        expr = Expr::new(
                            ExprKind::Attribute {
                                value: Box::new(expr),
                                attr,
                                optional: false,
                            },
                            span,
                        );
                    }
                    if !self.at(&Token::LParen) {
                        return Ok(Pattern::Value(expr));
                    }
                    let last = cls.rsplit('.').next().unwrap_or_default();
                    diag = Some(self.error_at(format!(
                        "match-form:class-pattern-dotted-class: `case {cls}(...)`: a class pattern whose \
                         class is a dotted name is not supported by PythScribe; bind the class to a plain name \
                         (`{last} = {cls}`) and write `case {last}(...)`"
                    ), cls_span));
                }

                // Class pattern: `Point(x, y)`, `Point(x=a, y=b)` (Grammar/python.gram `class_pattern`: the
                // positional sub-patterns, then the keyword ones)
                if self.at(&Token::LParen) {
                    self.advance();
                    let mut args = Vec::new();
                    let mut attrs: Vec<String> = Vec::new();
                    while !self.at(&Token::RParen) {
                        let keyword = matches!(self.peek(), Token::Identifier(_))
                            && self
                                .tokens
                                .get(self.pos + 1)
                                .is_some_and(|t| t.token == Token::Eq);
                        let span = self.peek_span();
                        if keyword {
                            let (attr, _) = self.expect_identifier()?;
                            self.advance(); // `=`
                            if attrs.contains(&attr) && diag.is_none() {
                                // Python/codegen.c `validate_kwd_attrs`
                                diag = Some(self.error_at(
                                    format!("attribute name repeated in class pattern: {attr}"),
                                    span,
                                ));
                            }
                            attrs.push(attr.clone());
                            let pattern = Box::new(self.parse_pattern()?);
                            args.push(Pattern::Keyword { attr, pattern });
                        } else {
                            args.push(self.parse_pattern()?);
                            if !attrs.is_empty() {
                                // Grammar/python.gram `invalid_class_pattern` (a parse error: it wins)
                                diag = Some(self.error_at(
                                    "positional patterns follow keyword patterns".into(),
                                    span,
                                ));
                            }
                        }
                        if !self.eat(&Token::Comma) {
                            break;
                        }
                    }
                    self.expect(&Token::RParen)?;
                    self.errors.extend(diag);
                    return Ok(Pattern::Class { cls, args });
                }

                // Simple capture
                Ok(Pattern::Capture(name))
            }
            // Parenthesized pattern (#323). CPython: `(p)` is grouping, but
            // `(p1, p2)` / `(p,)` / `()` is a sequence pattern — identical to
            // the `[...]` form. Parse comma-separated patterns (star patterns
            // allowed) and use the trailing/interior comma to distinguish a
            // 1-tuple `(p,)` from a mere grouping `(p)`.
            Token::LParen => {
                self.advance();
                let mut patterns = Vec::new();
                let mut saw_comma = false;
                while !self.at(&Token::RParen) {
                    if self.eat(&Token::Star) {
                        if matches!(self.peek(), Token::Identifier(_)) {
                            let (name, _) = self.expect_identifier()?;
                            if name == "_" {
                                patterns.push(Pattern::Star(None));
                            } else {
                                patterns.push(Pattern::Star(Some(name)));
                            }
                        } else {
                            patterns.push(Pattern::Star(None));
                        }
                    } else {
                        patterns.push(self.parse_pattern()?);
                    }
                    if self.eat(&Token::Comma) {
                        saw_comma = true;
                    } else {
                        break;
                    }
                }
                self.expect(&Token::RParen)?;
                if saw_comma || patterns.is_empty() {
                    Ok(Pattern::Sequence(patterns))
                } else {
                    Ok(patterns.into_iter().next().unwrap())
                }
            }
            _ => Err(self.error(format!("Unexpected token in pattern: {:?}", self.peek()))),
        }
    }

    fn parse_decorated(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        let mut decorators = Vec::new();

        while self.eat(&Token::At) {
            let decorator = self.parse_expr()?;
            self.eat(&Token::Newline);
            self.skip_newlines();
            decorators.push(decorator);
        }

        let mut stmt = match self.peek() {
            Token::Def => self.parse_func_def(false)?,
            Token::Async => {
                self.advance();
                self.parse_func_def(true)?
            }
            Token::Class => self.parse_class_def()?,
            _ => return Err(self.error("Expected 'def' or 'class' after decorator".into())),
        };

        // Inject decorators
        match &mut stmt.kind {
            StmtKind::FuncDef { decorator_list, .. } => {
                *decorator_list = decorators;
            }
            StmtKind::ClassDef { decorator_list, .. } => {
                *decorator_list = decorators;
            }
            _ => unreachable!(),
        }
        stmt.span = start.merge(stmt.span);

        Ok(stmt)
    }

    fn parse_expr_or_assign_stmt(&mut self) -> Result<Stmt, ParseError> {
        let start = self.peek_span();
        let expr = self.parse_expr_list()?;

        // Check for augmented assignment: +=, -=, etc.
        if let Some(op) = self.peek_aug_assign() {
            self.advance();
            let value = self.parse_expr()?;
            let end = value.span;
            self.expect_stmt_end()?;
            return Ok(Stmt::new(
                StmtKind::AugAssign {
                    target: expr,
                    op,
                    value,
                },
                start.merge(end),
            ));
        }

        // Check for assignment: = (including chained `a = b = 5`, #99 —
        // every `=`-separated expr before the last one is a target).
        if self.eat(&Token::Eq) {
            let mut targets = vec![expr];
            let mut value = self.parse_expr_list()?;
            while self.eat(&Token::Eq) {
                targets.push(value);
                value = self.parse_expr_list()?;
            }
            let end = value.span;
            self.expect_stmt_end()?;
            return Ok(Stmt::new(
                StmtKind::Assign { targets, value },
                start.merge(end),
            ));
        }

        // Check for type-annotated assignment: x: type = value
        if self.eat(&Token::Colon) {
            let annotation = self.parse_expr()?;
            let value = if self.eat(&Token::Eq) {
                Some(self.parse_expr()?)
            } else {
                None
            };
            let end = value.as_ref().map(|v| v.span).unwrap_or(annotation.span);
            self.expect_stmt_end()?;
            return Ok(Stmt::new(
                StmtKind::AnnAssign {
                    target: expr,
                    annotation,
                    value,
                },
                start.merge(end),
            ));
        }

        // F7: Python-2 `print "x"` / `print x` statement. A bare `print`
        // (no `(`) directly followed on the same line by a value-starting
        // token is the Python-2 print statement, which would otherwise
        // parse as two silent expression statements (`print;` then the
        // value) and emit wrong-but-compiling output. Reject it explicitly.
        if let ExprKind::Name(n) = &expr.kind {
            if n == "print"
                && matches!(
                    self.peek(),
                    Token::String_(_)
                        | Token::FString(_)
                        | Token::Integer(_)
                        | Token::BigInteger(_)
                        | Token::Float(_)
                        | Token::Identifier(_)
                        | Token::True_
                        | Token::False
                        | Token::None_
                        | Token::Minus
                )
            {
                return Err(self.error(
                    "Python 2-style print statement — use print(...) instead. \
                     In Python 3 (and PythScribe), print is a function: write \
                     `print(x)`, not `print x`."
                        .into(),
                ));
            }
        }

        let end = expr.span;
        self.expect_stmt_end()?;
        Ok(Stmt::new(StmtKind::Expr(expr), start.merge(end)))
    }

    fn peek_aug_assign(&self) -> Option<AugAssignOp> {
        match self.peek() {
            Token::PlusEq => Some(AugAssignOp::Add),
            Token::MinusEq => Some(AugAssignOp::Sub),
            Token::StarEq => Some(AugAssignOp::Mul),
            Token::SlashEq => Some(AugAssignOp::Div),
            Token::DoubleSlashEq => Some(AugAssignOp::FloorDiv),
            Token::PercentEq => Some(AugAssignOp::Mod),
            Token::DoubleStarEq => Some(AugAssignOp::Pow),
            Token::AtEq => Some(AugAssignOp::MatMul),
            Token::AmpEq => Some(AugAssignOp::BitAnd),
            Token::PipeEq => Some(AugAssignOp::BitOr),
            Token::CaretEq => Some(AugAssignOp::BitXor),
            Token::ShiftLeftEq => Some(AugAssignOp::ShiftLeft),
            Token::ShiftRightEq => Some(AugAssignOp::ShiftRight),
            _ => None,
        }
    }

    /// Parse the suite after a colon: an indented block, or (Python's
    /// one-line form) simple statement(s) on the same line.
    fn parse_block(&mut self) -> Result<Vec<Stmt>, ParseError> {
        // Gen-eval round-5: `if cond: return x` / `if v: f(v); g(v)` are
        // legal Python one-line suites and a common model-generated shape
        // (3 of 5 remaining compile-failure samples). If the token after
        // the colon is NOT a newline, parse `;`-separated simple
        // statements on this line instead of requiring NEWLINE INDENT.
        if !self.at(&Token::Newline) && !self.at(&Token::Indent) && !self.at(&Token::Eof) {
            let mut stmts = Vec::new();
            loop {
                stmts.push(self.parse_stmt()?);
                if self.eat(&Token::Semicolon) {
                    // Trailing `;` before the line break is legal Python.
                    if self.at(&Token::Newline) || self.at(&Token::Eof) {
                        break;
                    }
                    continue;
                }
                break;
            }
            self.eat(&Token::Newline);
            return Ok(stmts);
        }
        self.eat(&Token::Newline);
        self.skip_newlines();
        self.expect(&Token::Indent)?;
        let mut stmts = Vec::new();

        loop {
            self.skip_newlines();
            if self.at(&Token::Dedent) || self.at(&Token::Eof) {
                break;
            }
            match self.parse_stmt_line(&mut stmts) {
                Ok(()) => {}
                Err(e) => {
                    self.errors.push(e);
                    self.synchronize_block();
                }
            }
        }

        self.eat(&Token::Dedent);

        if stmts.is_empty() {
            return Err(self.error("Expected at least one statement in block".into()));
        }

        Ok(stmts)
    }

    // ── Expressions ───────────────────────────────────────

    fn parse_expr_list(&mut self) -> Result<Expr, ParseError> {
        // TUPLE_END: tokens that close a bare (unparenthesised) tuple, i.e. a
        // trailing comma is legal immediately before any of them. SEMICOLON
        // belongs here because a one-line suite ends a statement with `;`
        // exactly as a NEWLINE does: `if x: a,;` is `if x: (a,)`. Its absence
        // made the trailing comma try to parse `;` as another element
        // ("Unexpected token: ;") even though `a,` and `if x: a, b;` both
        // parse. Found by scripts/grammar-fuzz.py.
        const TUPLE_END: &[Token] = &[
            Token::Eq,
            Token::Newline,
            Token::Eof,
            Token::Semicolon,
            Token::RParen,
            Token::RBracket,
            Token::RBrace,
        ];
        let first = self.parse_expr()?;
        if self.at(&Token::Comma) && !self.at_any(TUPLE_END) {
            let start = first.span;
            let mut elts = vec![first];
            while self.eat(&Token::Comma) {
                if self.at_any(TUPLE_END) {
                    break;
                }
                elts.push(self.parse_expr()?);
            }
            let end = elts.last().map(|e| e.span).unwrap_or(start);
            Ok(Expr::new(ExprKind::Tuple(elts), start.merge(end)))
        } else {
            Ok(first)
        }
    }

    pub fn parse_expr(&mut self) -> Result<Expr, ParseError> {
        // Recursion-depth guard: every nested expression (parenthesised,
        // bracketed, braced, f-string interpolation, …) re-enters through
        // `parse_expr`, so a single guard here bounds expression nesting. The
        // `_guard` decrements on drop, covering the `?`-propagation paths below.
        let _guard = match DepthGuard::enter() {
            Some(g) => g,
            None => return Err(self.error_too_deep("expression")),
        };
        self.parse_named_expr()
    }

    /// Walrus operator: `name := expr`
    fn parse_named_expr(&mut self) -> Result<Expr, ParseError> {
        let expr = self.parse_ternary()?;
        if self.eat(&Token::ColonEq) {
            let value = self.parse_named_expr()?;
            let span = expr.span.merge(value.span);
            return Ok(Expr::new(
                ExprKind::NamedExpr {
                    target: Box::new(expr),
                    value: Box::new(value),
                },
                span,
            ));
        }
        Ok(expr)
    }

    fn parse_ternary(&mut self) -> Result<Expr, ParseError> {
        let expr = self.parse_lambda()?;

        if self.eat(&Token::If) {
            let test = self.parse_or()?;
            self.expect(&Token::Else)?;
            let else_body = self.parse_ternary()?;
            let span = expr.span.merge(else_body.span);
            return Ok(Expr::new(
                ExprKind::IfExpr {
                    test: Box::new(test),
                    body: Box::new(expr),
                    else_body: Box::new(else_body),
                },
                span,
            ));
        }

        Ok(expr)
    }

    fn parse_lambda(&mut self) -> Result<Expr, ParseError> {
        if self.at(&Token::Lambda) {
            let start = self.peek_span();
            self.advance();
            let params = self.parse_param_list(&Token::Colon, false)?;
            self.expect(&Token::Colon)?;
            let body = self.parse_ternary()?;
            let end = body.span;
            return Ok(Expr::new(
                ExprKind::Lambda {
                    params,
                    body: Box::new(body),
                },
                start.merge(end),
            ));
        }
        self.parse_pipeline()
    }

    /// Pipeline operator: `expr |> func` or `expr |> func(args)`
    fn parse_pipeline(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_nullish()?;
        while self.eat(&Token::PipeGt) {
            let right = self.parse_nullish()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::Pipeline,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    /// Nullish coalescing: `expr ?? default`
    fn parse_nullish(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_or()?;
        while self.eat(&Token::QuestionQuestion) {
            let right = self.parse_or()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::NullishCoalesce,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_or(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_and()?;
        while self.eat(&Token::Or) {
            let right = self.parse_and()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::Or,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_and(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_not()?;
        while self.eat(&Token::And) {
            let right = self.parse_not()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::And,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_not(&mut self) -> Result<Expr, ParseError> {
        if self.eat(&Token::Not) {
            let start = self.peek_span();
            let operand = self.parse_not()?;
            let span = start.merge(operand.span);
            return Ok(Expr::new(
                ExprKind::UnaryOp {
                    op: UnaryOp::Not,
                    operand: Box::new(operand),
                },
                span,
            ));
        }
        self.parse_comparison()
    }

    fn parse_comparison(&mut self) -> Result<Expr, ParseError> {
        let left = self.parse_bitor()?;
        let mut comparisons = Vec::new();

        loop {
            let op = match self.peek() {
                Token::EqEq => Some(BinOp::Eq),
                Token::NotEq => Some(BinOp::NotEq),
                Token::Lt => Some(BinOp::Lt),
                Token::LtEq => Some(BinOp::LtEq),
                Token::Gt => Some(BinOp::Gt),
                Token::GtEq => Some(BinOp::GtEq),
                Token::In => Some(BinOp::In),
                Token::Is => {
                    self.advance();
                    if self.eat(&Token::Not) {
                        comparisons.push((BinOp::IsNot, self.parse_bitor()?));
                        continue;
                    }
                    comparisons.push((BinOp::Is, self.parse_bitor()?));
                    continue;
                }
                Token::Not => {
                    // "not in"
                    let saved = self.pos;
                    self.advance();
                    if self.eat(&Token::In) {
                        comparisons.push((BinOp::NotIn, self.parse_bitor()?));
                        continue;
                    }
                    self.pos = saved;
                    None
                }
                _ => None,
            };

            if let Some(op) = op {
                self.advance();
                comparisons.push((op, self.parse_bitor()?));
            } else {
                break;
            }
        }

        if comparisons.is_empty() {
            Ok(left)
        } else {
            let span = left.span.merge(comparisons.last().unwrap().1.span);
            Ok(Expr::new(
                ExprKind::Compare {
                    left: Box::new(left),
                    comparisons,
                },
                span,
            ))
        }
    }

    fn parse_bitor(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_bitxor()?;
        while self.eat(&Token::Pipe) {
            let right = self.parse_bitxor()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::BitOr,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_bitxor(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_bitand()?;
        while self.eat(&Token::Caret) {
            let right = self.parse_bitand()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::BitXor,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_bitand(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_shift()?;
        while self.eat(&Token::Amp) {
            let right = self.parse_shift()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op: BinOp::BitAnd,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_shift(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_additive()?;
        loop {
            let op = match self.peek() {
                Token::ShiftLeft => BinOp::ShiftLeft,
                Token::ShiftRight => BinOp::ShiftRight,
                _ => break,
            };
            self.advance();
            let right = self.parse_additive()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_additive(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_multiplicative()?;
        loop {
            let op = match self.peek() {
                Token::Plus => BinOp::Add,
                Token::Minus => BinOp::Sub,
                _ => break,
            };
            self.advance();
            let right = self.parse_multiplicative()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_multiplicative(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_unary()?;
        loop {
            let op = match self.peek() {
                Token::Star => BinOp::Mul,
                Token::Slash => BinOp::Div,
                Token::DoubleSlash => BinOp::FloorDiv,
                Token::Percent => BinOp::Mod,
                // PEP 465 `a @ b` (matmul). No ambiguity with decorators:
                // a decorator's `@` is in STATEMENT position; this one
                // follows an operand inside an expression.
                Token::At => BinOp::MatMul,
                _ => break,
            };
            self.advance();
            let right = self.parse_unary()?;
            let span = left.span.merge(right.span);
            left = Expr::new(
                ExprKind::BinOp {
                    left: Box::new(left),
                    op,
                    right: Box::new(right),
                },
                span,
            );
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, ParseError> {
        match self.peek() {
            Token::Minus => {
                let start = self.peek_span();
                self.advance();
                let operand = self.parse_unary()?;
                let span = start.merge(operand.span);
                Ok(Expr::new(
                    ExprKind::UnaryOp {
                        op: UnaryOp::Neg,
                        operand: Box::new(operand),
                    },
                    span,
                ))
            }
            Token::Plus => {
                let start = self.peek_span();
                self.advance();
                let operand = self.parse_unary()?;
                let span = start.merge(operand.span);
                Ok(Expr::new(
                    ExprKind::UnaryOp {
                        op: UnaryOp::Pos,
                        operand: Box::new(operand),
                    },
                    span,
                ))
            }
            Token::Tilde => {
                let start = self.peek_span();
                self.advance();
                let operand = self.parse_unary()?;
                let span = start.merge(operand.span);
                Ok(Expr::new(
                    ExprKind::UnaryOp {
                        op: UnaryOp::BitNot,
                        operand: Box::new(operand),
                    },
                    span,
                ))
            }
            _ => self.parse_power(),
        }
    }

    fn parse_power(&mut self) -> Result<Expr, ParseError> {
        // CPython's grammar: `power: await_primary ['**' factor]`, `await_primary: 'await'
        // primary` — `await` binds TIGHTER than `**` and its operand is a primary, so
        // `await x ** 2` is `(await x) ** 2` (609b: mp async_await2's `await wait(1)**2`).
        let base = if matches!(self.peek(), Token::Await) {
            let start = self.peek_span();
            self.advance();
            let operand = self.parse_postfix()?;
            let span = start.merge(operand.span);
            Expr::new(ExprKind::Await(Box::new(operand)), span)
        } else {
            self.parse_postfix()?
        };
        if self.eat(&Token::DoubleStar) {
            let exp = self.parse_unary()?; // Right-associative
            let span = base.span.merge(exp.span);
            Ok(Expr::new(
                ExprKind::BinOp {
                    left: Box::new(base),
                    op: BinOp::Pow,
                    right: Box::new(exp),
                },
                span,
            ))
        } else {
            Ok(base)
        }
    }

    fn parse_postfix(&mut self) -> Result<Expr, ParseError> {
        let mut expr = self.parse_primary()?;

        loop {
            match self.peek() {
                Token::LParen => {
                    self.advance();
                    let (args, kwargs) = self.parse_call_args()?;
                    let end = self.peek_span();
                    self.expect(&Token::RParen)?;
                    let span = expr.span.merge(end);
                    expr = Expr::new(
                        ExprKind::Call {
                            func: Box::new(expr),
                            args,
                            kwargs,
                            optional: false,
                        },
                        span,
                    );
                }
                Token::LBracket => {
                    self.advance();
                    let index = self.parse_subscript_index()?;
                    let end = self.peek_span();
                    self.expect(&Token::RBracket)?;
                    let span = expr.span.merge(end);
                    expr = Expr::new(
                        ExprKind::Subscript {
                            value: Box::new(expr),
                            index: Box::new(index),
                            optional: false,
                        },
                        span,
                    );
                }
                Token::Dot => {
                    self.advance();
                    let (attr, attr_span) = self.expect_attr_name()?;
                    let span = expr.span.merge(attr_span);
                    expr = Expr::new(
                        ExprKind::Attribute {
                            value: Box::new(expr),
                            attr,
                            optional: false,
                        },
                        span,
                    );
                }
                // Optional chaining: ?. ?[ ?(
                Token::QuestionDot => {
                    self.advance();
                    // ?.attr or ?.[index] or ?.(args)
                    match self.peek() {
                        Token::LBracket => {
                            self.advance();
                            let index = self.parse_subscript_index()?;
                            let end = self.peek_span();
                            self.expect(&Token::RBracket)?;
                            let span = expr.span.merge(end);
                            expr = Expr::new(
                                ExprKind::Subscript {
                                    value: Box::new(expr),
                                    index: Box::new(index),
                                    optional: true,
                                },
                                span,
                            );
                        }
                        Token::LParen => {
                            self.advance();
                            let (args, kwargs) = self.parse_call_args()?;
                            let end = self.peek_span();
                            self.expect(&Token::RParen)?;
                            let span = expr.span.merge(end);
                            expr = Expr::new(
                                ExprKind::Call {
                                    func: Box::new(expr),
                                    args,
                                    kwargs,
                                    optional: true,
                                },
                                span,
                            );
                        }
                        _ => {
                            let (attr, attr_span) = self.expect_attr_name()?;
                            let span = expr.span.merge(attr_span);
                            expr = Expr::new(
                                ExprKind::Attribute {
                                    value: Box::new(expr),
                                    attr,
                                    optional: true,
                                },
                                span,
                            );
                        }
                    }
                }
                _ => break,
            }
        }

        Ok(expr)
    }

    fn parse_call_args(&mut self) -> Result<(Vec<Expr>, Vec<Keyword>), ParseError> {
        let mut args = Vec::new();
        let mut kwargs: Vec<Keyword> = Vec::new();

        if self.at(&Token::RParen) {
            return Ok((args, kwargs));
        }

        loop {
            // Check for **kwargs
            if self.eat(&Token::DoubleStar) {
                let value = self.parse_expr()?;
                kwargs.push(Keyword {
                    name: None,
                    value,
                    span: self.peek_span(),
                });
            }
            // Check for *args
            else if self.eat(&Token::Star) {
                let value = self.parse_expr()?;
                args.push(Expr::new(
                    ExprKind::Starred(Box::new(value.clone())),
                    value.span,
                ));
            }
            // Kwarg shorthand: =name means name=name
            else if self.at(&Token::Eq) {
                let eq_span = self.peek_span();
                self.advance();
                let (name, name_span) = self.expect_identifier()?;
                kwargs.push(Keyword {
                    name: Some(name.clone()),
                    value: Expr::new(ExprKind::Name(name), name_span),
                    span: eq_span.merge(name_span),
                });
            }
            // Check for keyword=value
            else {
                let expr = self.parse_expr()?;
                if self.eat(&Token::Eq) {
                    // keyword argument
                    if let ExprKind::Name(name) = &expr.kind {
                        let value = self.parse_expr()?;
                        kwargs.push(Keyword {
                            name: Some(name.clone()),
                            value,
                            span: expr.span,
                        });
                    } else {
                        return Err(self.error("Invalid keyword argument".into()));
                    }
                } else {
                    // Check if this is a generator expression
                    if self.at_comprehension_start() {
                        let generators = self.parse_comprehension_clauses()?;
                        let span = expr.span;
                        args.push(Expr::new(
                            ExprKind::GeneratorExp {
                                elt: Box::new(expr),
                                generators,
                            },
                            span,
                        ));
                    } else {
                        args.push(expr);
                    }
                }
            }

            if !self.eat(&Token::Comma) {
                break;
            }
            if self.at(&Token::RParen) {
                break;
            }
        }

        // `Python/codegen.c:codegen_validate_keywords`: a name given twice is an error, never "the last one wins"
        let mut seen: std::collections::HashSet<&str> = std::collections::HashSet::new();
        for kw in &kwargs {
            if let Some(name) = &kw.name {
                if !seen.insert(name) {
                    return Err(self.error_at(
                        format!("keyword argument repeated: {name} [{KEYWORD_REPEATED_KEY}]"),
                        kw.span,
                    ));
                }
            }
        }

        Ok((args, kwargs))
    }

    fn parse_subscript_index(&mut self) -> Result<Expr, ParseError> {
        let start = self.peek_span();
        let first = self.parse_subscript_item()?;

        // Comma-separated items form a TUPLE index — each item may itself
        // be a slice (autotester extended_slices: `a[1:2:3, 4:5:6]`,
        // `e[1, 1:2:3, 3]`) or a plain expression (Dict[str, int]).
        if self.at(&Token::Comma) {
            let mut elements = vec![first];
            while self.eat(&Token::Comma) {
                if self.at(&Token::RBracket) {
                    break; // trailing comma
                }
                elements.push(self.parse_subscript_item()?);
            }
            let end = elements.last().map(|e| e.span).unwrap_or(start);
            return Ok(Expr::new(ExprKind::Tuple(elements), start.merge(end)));
        }

        Ok(first)
    }

    /// One subscript item: a slice (`[lower]:[upper][:step]`) or an expr.
    fn parse_subscript_item(&mut self) -> Result<Expr, ParseError> {
        let start = self.peek_span();
        if self.at(&Token::Colon) {
            return self.parse_slice(None, start);
        }
        let first = self.parse_expr()?;
        if self.at(&Token::Colon) {
            return self.parse_slice(Some(first), start);
        }
        Ok(first)
    }

    fn parse_slice(&mut self, lower: Option<Expr>, start: Span) -> Result<Expr, ParseError> {
        self.expect(&Token::Colon)?;

        // Comma also terminates a slice bound (tuple-of-slices subscripts).
        let upper =
            if !self.at(&Token::Colon) && !self.at(&Token::RBracket) && !self.at(&Token::Comma) {
                Some(Box::new(self.parse_expr()?))
            } else {
                None
            };

        let step = if self.eat(&Token::Colon) {
            if !self.at(&Token::RBracket) && !self.at(&Token::Comma) {
                Some(Box::new(self.parse_expr()?))
            } else {
                None
            }
        } else {
            None
        };

        let end = step
            .as_ref()
            .map(|e| e.span)
            .or(upper.as_ref().map(|e| e.span))
            .unwrap_or(start);

        Ok(Expr::new(
            ExprKind::Slice {
                lower: lower.map(Box::new),
                upper,
                step,
            },
            start.merge(end),
        ))
    }

    /// #109: consume any run of adjacent String_/FString tokens following
    /// an (f-)string literal, appending their content to `parts` (Python
    /// implicit literal concatenation, f-string participants included).
    fn parse_adjacent_string_parts(
        &mut self,
        parts: &mut Vec<pyths_syntax::ast::FStringPart>,
        start: Span,
    ) -> Result<(), ParseError> {
        loop {
            match self.peek().clone() {
                Token::String_(more) => {
                    parts.push(pyths_syntax::ast::FStringPart::Literal(more));
                    self.advance();
                }
                Token::FString(more) => {
                    self.advance();
                    parts.extend(self.fstring_parts(&more, start)?);
                }
                _ => return Ok(()),
            }
        }
    }

    fn parse_primary(&mut self) -> Result<Expr, ParseError> {
        let start = self.peek_span();

        match self.peek().clone() {
            Token::Integer(n) => {
                self.advance();
                Ok(Expr::int(n, start))
            }
            Token::BigInteger(d) => {
                self.advance();
                Ok(Expr::new(ExprKind::BigIntLiteral(d), start))
            }
            Token::Float(n) => {
                self.advance();
                Ok(Expr::new(ExprKind::FloatLiteral(n), start))
            }
            Token::Imaginary(n) => {
                self.advance();
                Ok(Expr::new(ExprKind::ImagLiteral(n), start))
            }
            Token::BytesString(b) => {
                self.advance();
                // Decoded code points narrow to bytes (a >255 code point in
                // a bytes literal is a CPython SyntaxError; truncate — the
                // lexer's escape decoding only yields >255 via unicode
                // escapes, which CPython rejects in bytes literals anyway).
                let mut bytes: Vec<u8> = b.chars().map(|c| (c as u32) as u8).collect();
                // Implicit concatenation of ADJACENT bytes literals.
                while let Token::BytesString(more) = self.peek().clone() {
                    bytes.extend(more.chars().map(|c| (c as u32) as u8));
                    self.advance();
                }
                Ok(Expr::new(ExprKind::BytesLiteral(bytes), start))
            }
            Token::String_(s) => {
                self.advance();
                // Python implicit string literal concatenation: `"a" "b"` → `"ab"`,
                // including f-string participants (#109): `'a' f"{x}b"` becomes ONE
                // f-string whose parts are the concatenation of every literal.
                let mut joined = s;
                loop {
                    match self.peek().clone() {
                        Token::String_(more) => {
                            joined.push_str(&more);
                            self.advance();
                        }
                        Token::FString(_) => {
                            // Promote the plain prefix to an f-string literal
                            // part and continue in f-string mode.
                            let mut parts = vec![pyths_syntax::ast::FStringPart::Literal(joined)];
                            self.parse_adjacent_string_parts(&mut parts, start)?;
                            return Ok(Expr::new(ExprKind::FString { parts }, start));
                        }
                        _ => break,
                    }
                }
                Ok(Expr::string(joined, start))
            }
            Token::FString(s) => {
                self.advance();
                let mut parts = self.fstring_parts(&s, start)?;
                // #109: implicit concatenation continues across adjacent
                // String_/FString tokens.
                self.parse_adjacent_string_parts(&mut parts, start)?;
                Ok(Expr::new(ExprKind::FString { parts }, start))
            }
            Token::True_ => {
                self.advance();
                Ok(Expr::bool_lit(true, start))
            }
            Token::False => {
                self.advance();
                Ok(Expr::bool_lit(false, start))
            }
            Token::None_ => {
                self.advance();
                Ok(Expr::none(start))
            }
            Token::Identifier(name) => {
                self.advance();
                Ok(Expr::name(name, start))
            }
            Token::LParen => {
                self.advance();
                if self.at(&Token::RParen) {
                    let end = self.peek_span();
                    self.advance();
                    return Ok(Expr::new(ExprKind::Tuple(vec![]), start.merge(end)));
                }
                let expr = self.parse_expr()?;
                // Check for tuple
                if self.eat(&Token::Comma) {
                    let mut elts = vec![expr];
                    while !self.at(&Token::RParen) {
                        elts.push(self.parse_expr()?);
                        if !self.eat(&Token::Comma) {
                            break;
                        }
                    }
                    let end = self.peek_span();
                    self.expect(&Token::RParen)?;
                    return Ok(Expr::new(ExprKind::Tuple(elts), start.merge(end)));
                }
                // Check for generator expression
                if self.at_comprehension_start() {
                    let generators = self.parse_comprehension_clauses()?;
                    let end = self.peek_span();
                    self.expect(&Token::RParen)?;
                    return Ok(Expr::new(
                        ExprKind::GeneratorExp {
                            elt: Box::new(expr),
                            generators,
                        },
                        start.merge(end),
                    ));
                }
                let end = self.peek_span();
                self.expect(&Token::RParen)?;
                // Parenthesized expression — return the inner expr with updated span
                Ok(Expr::new(expr.kind, start.merge(end)))
            }
            Token::LBracket => {
                self.advance();
                if self.at(&Token::RBracket) {
                    let end = self.peek_span();
                    self.advance();
                    return Ok(Expr::new(ExprKind::List(vec![]), start.merge(end)));
                }
                let first = self.parse_expr()?;
                // Check for list comprehension
                if self.at_comprehension_start() {
                    let generators = self.parse_comprehension_clauses()?;
                    let end = self.peek_span();
                    self.expect(&Token::RBracket)?;
                    return Ok(Expr::new(
                        ExprKind::ListComp {
                            elt: Box::new(first),
                            generators,
                        },
                        start.merge(end),
                    ));
                }
                // Regular list
                let mut elts = vec![first];
                while self.eat(&Token::Comma) {
                    if self.at(&Token::RBracket) {
                        break;
                    }
                    elts.push(self.parse_expr()?);
                }
                let end = self.peek_span();
                self.expect(&Token::RBracket)?;
                Ok(Expr::new(ExprKind::List(elts), start.merge(end)))
            }
            Token::LBrace => {
                self.advance();
                if self.at(&Token::RBrace) {
                    let end = self.peek_span();
                    self.advance();
                    return Ok(Expr::new(
                        ExprKind::Dict { items: vec![] },
                        start.merge(end),
                    ));
                }
                // Check if first item is a spread (**expr)
                if self.at(&Token::DoubleStar) {
                    self.advance();
                    let spread_val = self.parse_expr()?;
                    let mut items = vec![DictItem::Spread(spread_val)];
                    while self.eat(&Token::Comma) {
                        if self.at(&Token::RBrace) {
                            break;
                        }
                        if self.eat(&Token::DoubleStar) {
                            items.push(DictItem::Spread(self.parse_expr()?));
                        } else {
                            let key = self.parse_expr()?;
                            self.expect(&Token::Colon)?;
                            let value = self.parse_expr()?;
                            items.push(DictItem::KeyValue { key, value });
                        }
                    }
                    let end = self.peek_span();
                    self.expect(&Token::RBrace)?;
                    return Ok(Expr::new(ExprKind::Dict { items }, start.merge(end)));
                }
                let first = self.parse_expr()?;
                if self.eat(&Token::Colon) {
                    // Dict literal or dict comprehension
                    let first_val = self.parse_expr()?;
                    if self.at_comprehension_start() {
                        let generators = self.parse_comprehension_clauses()?;
                        let end = self.peek_span();
                        self.expect(&Token::RBrace)?;
                        return Ok(Expr::new(
                            ExprKind::DictComp {
                                key: Box::new(first),
                                value: Box::new(first_val),
                                generators,
                            },
                            start.merge(end),
                        ));
                    }
                    let mut items = vec![DictItem::KeyValue {
                        key: first,
                        value: first_val,
                    }];
                    while self.eat(&Token::Comma) {
                        if self.at(&Token::RBrace) {
                            break;
                        }
                        if self.eat(&Token::DoubleStar) {
                            items.push(DictItem::Spread(self.parse_expr()?));
                        } else {
                            let key = self.parse_expr()?;
                            self.expect(&Token::Colon)?;
                            let value = self.parse_expr()?;
                            items.push(DictItem::KeyValue { key, value });
                        }
                    }
                    let end = self.peek_span();
                    self.expect(&Token::RBrace)?;
                    Ok(Expr::new(ExprKind::Dict { items }, start.merge(end)))
                } else {
                    // Set literal or set comprehension
                    if self.at_comprehension_start() {
                        let generators = self.parse_comprehension_clauses()?;
                        let end = self.peek_span();
                        self.expect(&Token::RBrace)?;
                        return Ok(Expr::new(
                            ExprKind::SetComp {
                                elt: Box::new(first),
                                generators,
                            },
                            start.merge(end),
                        ));
                    }
                    let mut elts = vec![first];
                    while self.eat(&Token::Comma) {
                        if self.at(&Token::RBrace) {
                            break;
                        }
                        elts.push(self.parse_expr()?);
                    }
                    let end = self.peek_span();
                    self.expect(&Token::RBrace)?;
                    Ok(Expr::new(ExprKind::Set(elts), start.merge(end)))
                }
            }
            Token::Star => {
                self.advance();
                let inner = self.parse_expr()?;
                let span = start.merge(inner.span);
                Ok(Expr::new(ExprKind::Starred(Box::new(inner)), span))
            }
            Token::Yield => {
                self.advance();
                if self.eat(&Token::From) {
                    let value = self.parse_expr()?;
                    let span = start.merge(value.span);
                    Ok(Expr::new(ExprKind::YieldFrom(Box::new(value)), span))
                } else if self.at(&Token::Newline)
                    || self.at(&Token::RParen)
                    || self.at(&Token::Eof)
                {
                    Ok(Expr::new(ExprKind::Yield(None), start))
                } else {
                    // `yield a, b` yields a tuple — same testlist rule as
                    // return (issue #200). `yield from` above stays single.
                    let value = self.parse_expr_list()?;
                    let span = start.merge(value.span);
                    Ok(Expr::new(ExprKind::Yield(Some(Box::new(value))), span))
                }
            }
            Token::Ellipsis => {
                self.advance();
                // Treat ... as a special name for now
                Ok(Expr::name("...", start))
            }
            _ => Err(self.error(format!("Unexpected token: {}", self.peek()))),
        }
    }

    fn parse_comprehension_clauses(&mut self) -> Result<Vec<Comprehension>, ParseError> {
        let mut generators = Vec::new();
        loop {
            // Accept either `for ...` or `async for ...` as the
            // start of a comprehension clause. Bare `async` is only
            // valid here when followed by `for`.
            let is_async = if self.peek() == &Token::Async {
                // Lookahead: confirm the next token is `for` before
                // consuming `async` — otherwise leave it for the
                // outer parser (where it might start an async-def).
                let saved = self.pos;
                self.advance();
                if self.peek() == &Token::For {
                    self.advance();
                    true
                } else {
                    self.pos = saved;
                    break;
                }
            } else if self.eat(&Token::For) {
                false
            } else {
                break;
            };
            let target = self.parse_target_list()?;
            self.expect(&Token::In)?;
            let iter = self.parse_or()?; // Not full expression to avoid ambiguity
            let mut ifs = Vec::new();
            while self.eat(&Token::If) {
                ifs.push(self.parse_or()?);
            }
            generators.push(Comprehension {
                target,
                iter,
                ifs,
                is_async,
            });
        }
        Ok(generators)
    }
}

/// Decode one literal part of an f-string with the str decoder
/// (`Parser/action_helpers.c:_PyPegen_decode_fstring_part` -> `_PyPegen_decode_string`); a lone
/// surrogate is refused exactly as in a plain str literal.
///
/// `raw`: the f-string's prefix holds `r` (`_PyPegen_decode_fstring_part`'s `is_raw`, read from the
/// token): the text is kept verbatim.
fn decode_fstring_literal(
    s: &str,
    raw: bool,
    what: &str,
    span: Span,
) -> Result<String, ParseError> {
    if raw {
        return Ok(s.to_string());
    }
    pyths_lexer::decode_py_escapes(s).map_err(|fault| ParseError {
        message: pyths_lexer::decode_fault_message(what, &fault),
        span,
        notes: vec![],
    })
}

/// A format spec split as CPython's tokenizer splits it (`Parser/lexer/lexer.c:tok_get_fstring_mode`
/// with `in_format_spec`): literal runs and nested replacement fields (read by the one field
/// reader). A backslash is read by `read_backslash`, so `\N{...}` is one escape of its run, not a
/// field. `None`: a nested field is not closed.
enum SpecPiece {
    Literal(String),
    Field(pyths_lexer::fstring::FieldText),
}

fn split_format_spec(spec: &str, raw: bool) -> Option<Vec<SpecPiece>> {
    let mut pieces = Vec::new();
    let mut run = String::new();
    let mut chars = spec.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '{' => {
                pieces.push(SpecPiece::Literal(std::mem::take(&mut run)));
                pieces.push(SpecPiece::Field(pyths_lexer::fstring::read_field(
                    raw, &mut chars,
                )?));
            }
            '\\' => {
                run.push(c);
                let _ = pyths_lexer::fstring::read_backslash(raw, None, &mut chars, &mut run);
            }
            _ => run.push(c),
        }
    }
    pieces.push(SpecPiece::Literal(run));
    Some(pieces)
}

/// CPython decodes the literal runs of a format spec with the str decoder too
/// (`Parser/action_helpers.c:_PyPegen_decoded_constant_from_token`): checked here (a lone
/// surrogate or a bad `\N` escape is refused before anything is lowered), decoded where the spec is
/// lowered.
fn check_format_spec_literal_runs(spec: &str, raw: bool, span: Span) -> Result<(), ParseError> {
    for piece in split_format_spec(spec, raw).unwrap_or_default() {
        if let SpecPiece::Literal(run) = piece {
            decode_fstring_literal(&run, raw, "f-string format spec", span)?;
        }
    }
    Ok(())
}

/// A unit of source the parser parses with a TEMPORARY parser of its own (the f-string is one
/// token; its fields are re-lexed and parsed separately). Every kind goes through
/// [`parse_nested_unit`], the one place such a parser is built.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum NestedUnit {
    /// An f-string replacement field `{...}`: a `star_expressions` list
    /// (`Grammar/python.gram:fstring_replacement_field`).
    ReplacementField,
    /// A replacement field nested in an f-string format spec (`{x:{w}}`): the same rule
    /// (`Grammar/python.gram:fstring_format_spec`).
    FormatSpecField,
}

impl NestedUnit {
    #[cfg(test)]
    pub(crate) const ALL: [NestedUnit; 2] =
        [NestedUnit::ReplacementField, NestedUnit::FormatSpecField];

    fn context(self) -> &'static str {
        match self {
            NestedUnit::ReplacementField => "f-string expression",
            NestedUnit::FormatSpecField => "f-string format-spec expression",
        }
    }
}

/// Parse one nested unit and make the temporary parser's verdict the enclosing parse's verdict.
///
/// CPython parses a replacement field with the same parser as the rest of the module
/// (`Grammar/python.gram:fstring_replacement_field`, `Parser/pegen.c:_PyPegen_run_parser`): any
/// diagnostic inside it, at any nesting depth, fails the whole parse. Here the field is parsed by a
/// parser that is dropped afterwards, so the unit fails when
/// 1. the temporary parser RECORDED a diagnostic (`Parser::errors`: a refused nested f-string
///    stands as an empty one and records its refusal) -- the first one is returned, it precedes
///    the point where the parse stopped;
/// 2. the parse itself failed;
/// 3. a token is left after the unit's expression (`f'{1 2}'`; CPython:
///    `Grammar/python.gram:invalid_replacement_field`).
///
/// A keyed lone-surrogate refusal keeps its own text so its key leads the message at every depth
/// (and a message an inner unit already worded is not worded again).
fn parse_nested_unit(src: &str, unit: NestedUnit, span: Span) -> Result<Expr, ParseError> {
    let fail = |message: String| ParseError {
        // a keyed refusal, or a message an inner unit already worded, keeps its text
        message: if message.starts_with(pyths_lexer::LONE_SURROGATE_KEY)
            || message.starts_with("Error in f-string")
        {
            message
        } else {
            format!("Error in {}: {}", unit.context(), message)
        },
        span,
        notes: vec![],
    };
    // The field is lexed inside the bracket its `{` opened (`pyths_lexer::lex_bracketed`): a line
    // break, a comment line or a deeper / shallower next line inside it is not a NEWLINE / INDENT /
    // DEDENT (CPython `Parser/lexer/lexer.c:tok_get_normal_mode`, `tok->level > 0`). So every token
    // left after the expression is a genuine one (`f'{1 2}'`, or the tail after an unmatched closer).
    let tokens = pyths_lexer::lex_bracketed(src).map_err(|e| fail(e.message))?;
    let mut parser = boundary::nested(tokens, src);
    let parsed = parser.parse_expr_list();
    if let Some(recorded) = parser.errors.drain(..).next() {
        return Err(fail(recorded.message));
    }
    let expr = parsed.map_err(|e| fail(e.message))?;
    // a lone starred expression is not a field's value (`f'{*x}'`; `{*x,}` is a tuple): CPython
    // `Python/codegen.c:codegen_visit_expr` (`Starred_kind`: "can't use starred expression here")
    if matches!(expr.kind, pyths_syntax::ast::ExprKind::Starred(_)) {
        return Err(fail("can't use starred expression here".to_string()));
    }
    if !parser.at(&Token::Eof) {
        return Err(fail(format!(
            "invalid syntax: unexpected {} after the expression",
            parser.peek()
        )));
    }
    Ok(expr)
}

/// Parse f-string contents into literal and expression parts.
/// `raw`: the f-string's prefix holds `r` (literal parts and format specs are kept verbatim).
fn parse_fstring_parts(
    s: &str,
    raw: bool,
    _base_span: Span,
) -> Result<Vec<FStringPart>, ParseError> {
    let mut parts = Vec::new();
    let mut chars = s.chars().peekable();
    let mut current_literal = String::new();

    while let Some(ch) = chars.next() {
        if ch == '{' {
            if chars.peek() == Some(&'{') {
                // Escaped brace
                chars.next();
                current_literal.push('{');
            } else {
                // Start of expression
                if !current_literal.is_empty() {
                    // #95: decode escapes in the LITERAL part only —
                    // after brace-splitting, so `\x7b` can't fabricate an
                    // expression part; expression bodies are re-lexed as
                    // normal source (their nested string literals decode
                    // in the sub-lexer).
                    parts.push(FStringPart::Literal(decode_fstring_literal(
                        &std::mem::take(&mut current_literal),
                        raw,
                        "f-string literal part",
                        _base_span,
                    )?));
                }
                // PBT-3: CPython rejects an unterminated expression part
                // (`f'{x`) with "expecting '}'" — the old lenient fallthrough
                // parsed the tail as an expression, silently accepting
                // malformed source the formal grammar (rightly) rejects.
                let Some(field) = pyths_lexer::fstring::read_field(raw, &mut chars) else {
                    return Err(ParseError {
                        message: "f-string: expecting '}'".to_string(),
                        span: _base_span,
                        notes: vec![],
                    });
                };
                parts.extend(replacement_field_parts(
                    &field,
                    NestedUnit::ReplacementField,
                    raw,
                    _base_span,
                )?);
            }
        } else if ch == '}' {
            if chars.peek() == Some(&'}') {
                chars.next();
                current_literal.push('}');
            } else {
                current_literal.push('}');
            }
        } else if ch == '\\' {
            // the escape as the lexer read it (`\N{...}` is one escape, not a field): decoded
            // with the rest of the literal part
            current_literal.push(ch);
            let _ =
                pyths_lexer::fstring::read_backslash(raw, None, &mut chars, &mut current_literal);
        } else {
            current_literal.push(ch);
        }
    }

    if !current_literal.is_empty() {
        // #95: decode escapes in the trailing literal part (see above).
        parts.push(FStringPart::Literal(decode_fstring_literal(
            &current_literal,
            raw,
            "f-string literal part",
            _base_span,
        )?));
    }

    Ok(parts)
}

/// The parts of ONE replacement field (the text between its braces): an optional self-documenting
/// literal, then the expression with its conversion and format spec applied. A field of the
/// f-string and a field nested in a format spec are the same grammar rule
/// (`Grammar/python.gram:fstring_replacement_field`, used by `fstring_format_spec` too), so both go
/// through here and every piece of the field's text is parsed: nothing is dropped unparsed.
fn replacement_field_parts(
    field: &pyths_lexer::fstring::FieldText,
    unit: NestedUnit,
    raw: bool,
    span: Span,
) -> Result<Vec<FStringPart>, ParseError> {
    let mut parts = Vec::new();
    // The format spec (after the top-level `:`, split by `read_field`) is lowered into a JS
    // expression wrapping the parsed expr (e.g., `.2f` → `.toFixed(2)`).
    let format_spec = field.spec.as_deref();
    if let Some(spec) = format_spec {
        check_format_spec_literal_runs(spec, raw, span)?;
    }
    // Pythonic-checks sweep: `!r` / `!s` conversions (PEP 3101) and self-documenting `{expr=}`
    // (3.8+ debug specifier). Both are decided on `field.code` (the expression part with its
    // comments blanked, byte for byte as long as `field.src`), so a `!` / `=` in a comment is never
    // syntax; the EXECUTABLE expression is then the same span of `field.src`, the original
    // source (CPython parses the tokenizer's tokens of the source; the `=` debug text is a
    // separate buffer, `field.debug`, used only for the literal of a `=` field).
    let (code1, mut conversion) = split_fstring_conversion(&field.code);
    let mut exec_len = code1.len();
    {
        // Self-doc: expression text ends with a bare `=` (not `==`/`<=`/`>=`/`!=`).
        let trimmed = trim_field_text_end(code1);
        let is_selfdoc = trimmed.ends_with('=')
            && !trimmed.ends_with("==")
            && !trimmed.ends_with("<=")
            && !trimmed.ends_with(">=")
            && !trimmed.ends_with("!=");
        if is_selfdoc {
            // CPython emits the debug text (with the `=` and the whitespace around it) as a
            // literal, then repr(value), or str via the spec when one is given. The text is
            // CPython's own (`ftstring_expr_text`, its quote-pairing quirk included), verbatim
            // (no escape decoding: it is expression text), without the conversion.
            let (debug1, _) = split_fstring_conversion(&field.debug);
            parts.push(FStringPart::Literal(debug1.to_string()));
            exec_len = trimmed.len() - 1;
            if conversion.is_none() && format_spec.is_none() {
                conversion = Some('r');
            }
        }
    }
    // Gen-eval round-5: CPython allows whitespace padding inside the braces (`f"{ expr }"`) —
    // trimmed before lexing.
    let raw_expr = trim_field_text_end(trim_field_text_start(&field.src[..exec_len]));
    // A.11 C4 (#547): the replacement field holds a `star_expressions` list: a
    // top-level comma makes a TUPLE (`f"{1,=}"` -> `1,=(1,)`, `f"{x, y}"` -> `(x, y)`).
    let expr = parse_nested_unit(raw_expr, unit, span)?;
    // Apply conversion BEFORE the format spec (CPython order:
    // the spec formats the converted string).
    let expr = match conversion {
        Some('r') => wrap_fstring_helper("pyRepr", expr, span),
        Some('s') => wrap_fstring_helper("pyStr", expr, span),
        // public #3: `!a` now has a real ascii() runtime helper
        // (pyAscii) — previously it silently fell through to the
        // plain str() interpolation.
        Some('a') => wrap_fstring_helper("pyAscii", expr, span),
        _ => expr,
    };
    let final_expr = if let Some(spec_str) = format_spec {
        apply_fstring_format_spec(expr, spec_str, raw, span)?
    } else {
        expr
    };
    parts.push(FStringPart::Expr(final_expr));
    Ok(parts)
}

/// Split a trailing f-string conversion (`!r` / `!s` / `!a`) off the
/// expression body (after the format-spec split). Pythonic-checks sweep.
/// public #3: `!a` now splits too — the pyAscii runtime helper implements
/// real ascii() escaping (it previously surfaced as a lex error).
fn split_fstring_conversion(body: &str) -> (&str, Option<char>) {
    let b = trim_field_text_end(body);
    let bytes = b.as_bytes();
    if b.len() >= 2 && bytes[b.len() - 2] == b'!' {
        let last = bytes[b.len() - 1];
        if last == b'r' || last == b's' || last == b'a' {
            return (&b[..b.len() - 2], Some(last as char));
        }
    }
    (body, None)
}

/// A blank inside a replacement field, as CPython's tokenizer skips it between a field's tokens
/// (`Parser/lexer/lexer.c:tok_get_normal_mode`): space, tab and form feed (its "skip spaces" loop),
/// and a line break (inside the field's braces it is an NL token the parser ignores; a CR is read as
/// a line break). Nothing else: U+000B, U+00A0, U+2028 and the other characters Rust's
/// `char::is_whitespace` accepts stay in the text and the expression lexer refuses them, as
/// CPython does ("invalid non-printable character").
fn is_field_blank(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\x0c' | '\n' | '\r')
}

/// `rest` starts with a line continuation: a backslash followed by a line break
/// (`Parser/lexer/lexer.c:tok_get_normal_mode`, `c == '\\'` then a line break, `goto again`).
fn starts_with_continuation(rest: &str) -> bool {
    rest.strip_prefix('\\')
        .is_some_and(|r| r.starts_with('\n') || r.starts_with('\r'))
}

/// A field's text without its leading blanks ([`is_field_blank`]), where a line continuation counts
/// as blank: CPython's tokenizer skips both before the field's first token.
fn trim_field_text_start(text: &str) -> &str {
    let mut t = text.trim_start_matches(is_field_blank);
    while starts_with_continuation(t) {
        t = t[1..].trim_start_matches(is_field_blank);
    }
    t
}

/// A field's text without its trailing blanks ([`is_field_blank`]), where a line continuation
/// counts as blank: CPython's tokenizer skips it before the next token, so `{x\` NL `}` is the field
/// `x` and `{x!r\` NL `}` keeps its conversion. (Outside a string literal a backslash in code is
/// only ever a continuation, and a literal ends at its closing quote, so a trailing one is never
/// literal text.)
fn trim_field_text_end(text: &str) -> &str {
    let mut t = text.trim_end_matches(is_field_blank);
    loop {
        let Some(head) = t.strip_suffix('\\') else {
            return t;
        };
        // the line break this backslash continued (trimmed off above)
        if !starts_with_continuation(&text[head.len()..]) {
            return t;
        }
        t = head.trim_end_matches(is_field_blank);
    }
}

/// Wrap `expr` in a call to a runtime helper (`pyRepr` / `pyStr`) — used
/// by f-string conversions. The helper is a bare Name node spelled with
/// `runtime_ref` (`$rt:pyRepr`, #jsrt): the codegen imports and emits it
/// verbatim, and no user binding can spell or shadow it (same mechanism
/// as pyFormatSpec/pyFixed/pyFormatDynamic below).
fn wrap_fstring_helper(helper: &str, expr: Expr, span: Span) -> Expr {
    use pyths_syntax::ast::{runtime_ref, ExprKind as EK};
    Expr {
        kind: EK::Call {
            func: Box::new(Expr {
                kind: EK::Name(runtime_ref(helper)),
                span,
            }),
            args: vec![expr],
            kwargs: vec![],
            optional: false,
        },
        span,
    }
}

/// Lower a Python format-spec to a JS expression that wraps the parsed
/// expression. Uses the PEP 3101 parser in `format_spec.rs`. For the
/// common simple cases (`.Nf`, `0Nd`, `,`) we emit direct JS forms
/// inline (no runtime helper needed) so the codegen output stays
/// readable. For complex specs (fill/align/sign/grouping/type combos)
/// we delegate to the runtime helper `pyFormatSpec(value, opts)`.
fn apply_fstring_format_spec(
    expr: Expr,
    spec_str: &str,
    raw: bool,
    span: Span,
) -> Result<Expr, ParseError> {
    use crate::format_spec::{is_noop, lower, parse, FormatSpec, FormatType};
    use pyths_syntax::ast::ExprKind as EK;

    // #108: dynamic format spec — nested braces (`{v:{w}}`, `{x:.{p}f}`)
    // mean the spec string is only known at runtime. Build the spec as
    // an FString and delegate the parse to the pyFormatDynamic runtime
    // helper (which mirrors format_spec.rs). Previously this fell into
    // the "unparseable → silently ignore" arm and printed the bare
    // value — wrong output with no diagnostic.
    let pieces = split_format_spec(spec_str, raw);
    if pieces
        .as_ref()
        .is_none_or(|p| p.iter().any(|x| matches!(x, SpecPiece::Field(_))))
    {
        return lower_dynamic_format_spec(expr, spec_str, raw, span);
    }
    // a static spec: its one literal run, decoded (`f'{x:\N{BULLET}>5}'`: the fill is U+2022)
    let decoded = decode_fstring_literal(spec_str, raw, "f-string format spec", span)?;
    let spec_str = decoded.as_str();

    let spec = match parse(spec_str) {
        Some(s) if !is_noop(&s) => s,
        // Empty spec: genuinely a no-op.
        Some(_) => return Ok(expr),
        // E3 (#108 class): an UNPARSEABLE spec is NOT a silent no-op — CPython
        // raises ValueError ("Invalid format specifier ..."). Lower to
        // pyFormatDynamic with the literal spec string so the runtime parser
        // (the same grammar) raises the exact CPython error at the exact
        // moment CPython would.
        None => {
            return Ok(Expr {
                kind: EK::Call {
                    func: Box::new(Expr {
                        kind: EK::Name(pyths_syntax::ast::runtime_ref("pyFormatDynamic")),
                        span,
                    }),
                    args: vec![
                        expr,
                        Expr {
                            kind: EK::StringLiteral(spec_str.to_string()),
                            span,
                        },
                    ],
                    kwargs: vec![],
                    optional: false,
                },
                span,
            });
        }
    };

    // Direct-emission fast paths for the most common shapes — keep the
    // generated JS small + the runtime helper unimported.
    if let Some(direct) = try_direct_emission(&spec, &expr, span) {
        return Ok(direct);
    }

    // Anything else goes through the runtime helper.
    let _ = (FormatSpec::default, FormatType::FixedLower);
    let _ = EK::IntLiteral as fn(i128) -> EK;
    Ok(lower(&spec, spec_str, expr, span))
}

/// #108: lower a dynamic format spec (`{w}`, `.{p}f`, `{a}{w}`) to
/// `pyFormatDynamic(value, <spec-as-fstring>)`. The spec template is
/// itself parsed like a miniature f-string: literal runs + `{expr}`
/// replacement fields (one nesting level, per the PEP 3101 grammar —
/// nested fields cannot contain further format specs).
fn lower_dynamic_format_spec(
    expr: Expr,
    spec_str: &str,
    raw: bool,
    span: Span,
) -> Result<Expr, ParseError> {
    use pyths_syntax::ast::{ExprKind as EK, FStringPart};

    let Some(pieces) = split_format_spec(spec_str, raw) else {
        return Err(ParseError {
            message: format!(
                "Unterminated replacement field in f-string format spec: {:?}",
                spec_str
            ),
            span,
            notes: vec![],
        });
    };
    let mut parts: Vec<FStringPart> = Vec::new();
    for piece in pieces {
        match piece {
            SpecPiece::Literal(run) if run.is_empty() => {}
            // a literal run of the spec, decoded by the one str decoder
            SpecPiece::Literal(run) => parts.push(FStringPart::Literal(decode_fstring_literal(
                &run,
                raw,
                "f-string format spec",
                span,
            )?)),
            SpecPiece::Field(inner) => parts.extend(replacement_field_parts(
                &inner,
                NestedUnit::FormatSpecField,
                raw,
                span,
            )?),
        }
    }

    let spec_fstring = Expr {
        kind: EK::FString { parts },
        span,
    };
    Ok(Expr {
        kind: EK::Call {
            func: Box::new(Expr {
                kind: EK::Name(pyths_syntax::ast::runtime_ref("pyFormatDynamic")),
                span,
            }),
            args: vec![expr, spec_fstring],
            kwargs: vec![],
            optional: false,
        },
        span,
    })
}

/// Fast paths that emit JS inline without the runtime helper:
///   `.Nf` / `.NF` → `pyFixed(expr, N)` (CPython round-half-even)
/// Returns None when the spec needs the full helper (mixes flags).
/// (The former 0Nd/padStart and `,`/toLocaleString fast paths were
/// removed in the Pythonic-checks sweep — see NOTEs below.)
fn try_direct_emission(
    spec: &crate::format_spec::FormatSpec,
    expr: &Expr,
    span: Span,
) -> Option<Expr> {
    use crate::format_spec::{FormatType, Sign};
    use pyths_syntax::ast::ExprKind as EK;

    // Reject any combination — direct emission only for "pure" shapes.
    let mixed_flags = spec.fill.is_some()
        || spec.align.is_some()
        || matches!(spec.sign, Some(Sign::Plus | Sign::Space))
        || spec.alt_form
        // E3: PEP 682 'z' needs the full engine's negative-zero coercion.
        || spec.coerce_zero;
    if mixed_flags {
        return None;
    }

    // .<N>f / .<N>F
    // #86: emits `pyFixed(expr, N)` — a runtime helper implementing
    // CPython's round-half-to-even on the exact decimal value of the
    // double. (Was `expr.toFixed(N)`, whose exact ties round away from
    // zero: f"{1.625:.2f}" gave '1.63' vs CPython's '1.62'.)
    if matches!(
        spec.ty,
        Some(FormatType::FixedLower | FormatType::FixedUpper)
    ) && !spec.zero_pad
        && spec.width.is_none()
        && spec.grouping.is_none()
        && spec.frac_grouping.is_none()
    {
        if let Some(n) = spec.precision {
            let mut args = vec![
                expr.clone(),
                Expr {
                    kind: EK::IntLiteral(n as i128),
                    span,
                },
            ];
            // 609c r1 B6: `.NF` keeps its presentation type (CPython: `INF` / `NAN`, and an
            // object's `__format__` receives the spec as written)
            if matches!(spec.ty, Some(FormatType::FixedUpper)) {
                args.push(Expr {
                    kind: EK::IntLiteral(1),
                    span,
                });
            }
            return Some(Expr {
                kind: EK::Call {
                    func: Box::new(Expr {
                        kind: EK::Name(pyths_syntax::ast::runtime_ref("pyFixed")),
                        span,
                    }),
                    args,
                    kwargs: vec![],
                    optional: false,
                },
                span,
            });
        }
    }

    // NOTE (Pythonic-checks sweep): the former `0Nd → String(x).padStart`
    // fast path was removed — it was sign-unaware (f"{-42:05}" gave
    // "00-42"; CPython gives "-0042"). Zero-pad now routes through
    // pyFormatSpec, whose `=`-align handling pads between sign and digits.

    // NOTE (Pythonic-checks sweep): the former `,`/`,d` →
    // toLocaleString("en-US") fast path was removed — on float values
    // toLocaleString truncates to 3 fraction digits (f"{1234.5678:,}"
    // gave "1,234.568"; CPython keeps "1,234.5678"). Grouping now routes
    // through pyFormatSpec, which separates the integer part only.

    None
}

/// Suggest a corrected keyword for common typos (edit distance 1-2).
pub fn suggest_keyword(name: &str) -> Option<&'static str> {
    match name {
        "defn" | "dfe" | "deff" | "ddef" => Some("def"),
        "clas" | "classs" | "calss" => Some("class"),
        "pritn" | "pirnt" | "prnt" | "prrint" => Some("print"),
        "retrun" | "retunr" | "reutrn" | "retrn" => Some("return"),
        "improt" | "ipmort" | "imoprt" | "imprt" => Some("import"),
        "ture" | "Ture" | "treu" => Some("True"),
        "flase" | "Flase" | "fasle" => Some("False"),
        "elseif" | "elseIf" | "else_if" => Some("elif"),
        "wihle" | "whlie" | "whiel" => Some("while"),
        "brek" | "braek" => Some("break"),
        "contnue" | "contniue" => Some("continue"),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse_ok(source: &str) -> Module {
        crate::parse(source).expect("Parse failed")
    }

    /// Wrap `inner` (an expression's source) in ONE nested unit of `unit`'s kind, behind `wrapper`.
    /// The match is exhaustive: a new `NestedUnit` kind cannot be added without a builder here.
    fn nest(unit: NestedUnit, wrapper: &str, inner: &str) -> String {
        let x = match wrapper {
            "bare" => inner.to_string(),
            "tuple" => format!("({inner},)"),
            "list" => format!("[{inner}]"),
            "call" => format!("str({inner})"),
            _ => unreachable!("{wrapper}"),
        };
        match unit {
            NestedUnit::ReplacementField => format!("f'{{{x}}}'"),
            NestedUnit::FormatSpecField => format!("f'{{7:{{{x}}}>4}}'"),
        }
    }

    /// The sub-parser propagation check. A diagnostic the parser RECORDS (a refused f-string
    /// stands as an empty one and records its refusal) is planted at the bottom of 1..=3 nested
    /// units of every `NestedUnit` kind (mixed per level), behind every wrapper; the top-level
    /// parse must fail with that diagnostic first. The same programs without the planted escape
    /// parse (the shape itself is valid), so the check is not vacuous.
    #[test]
    fn nested_unit_diagnostics_reach_the_top_level() {
        let key = "refusal:lone-surrogate-literal: ";
        let (mut checked, mut planted_n) = (0, 0);
        for depth in 1..=3usize {
            // every sequence of unit kinds of this depth
            let n = NestedUnit::ALL.len().pow(depth as u32);
            for code in 0..n {
                let units: Vec<NestedUnit> = (0..depth)
                    .map(|i| {
                        NestedUnit::ALL
                            [(code / NestedUnit::ALL.len().pow(i as u32)) % NestedUnit::ALL.len()]
                    })
                    .collect();
                for wrapper in ["bare", "tuple", "list", "call"] {
                    for (planted, esc) in [(true, "\\ud800"), (false, "\\ue000")] {
                        // the innermost unit holds an f-string literal part, a static format spec
                        // literal run, or a plain str literal holding the escape
                        for leaf in [
                            format!("f'a{esc}'"),
                            format!("f'{{1:{esc}>2}}'"),
                            format!("'{esc}'"),
                        ] {
                            let mut src = leaf.clone();
                            for u in &units {
                                src = nest(*u, wrapper, &src);
                            }
                            let prog = format!("s = {src}\nt = 1\n");
                            let r = crate::parse(&prog);
                            if planted {
                                let errs = r.expect_err(&prog);
                                assert!(errs[0].message.starts_with(key), "{prog:?}: {errs:?}");
                                planted_n += 1;
                            } else {
                                assert!(r.is_ok(), "{prog:?}: {r:?}");
                            }
                            checked += 1;
                        }
                    }
                }
            }
        }
        // (2 + 4 + 8 unit sequences) x 4 wrappers x 2 escapes x 3 leaves
        assert_eq!((checked, planted_n), (14 * 4 * 2 * 3, 14 * 4 * 3));
        println!("planted {planted_n} diagnostics; {checked} programs checked");
    }

    /// A token left after a nested unit's expression is the unit's syntax error (CPython:
    /// `Grammar/python.gram:invalid_replacement_field`), in both kinds; a field nested in a spec
    /// takes the whole replacement-field grammar (conversion, `=`, its own spec, a tuple, padding).
    #[test]
    fn nested_unit_is_consumed_whole() {
        for (src, ctx) in [
            ("s = f'{1 2}'\n", "f-string expression"),
            ("s = f'{x;}'\n", "f-string expression"),
            ("s = f'{7:{1 2}}'\n", "f-string format-spec expression"),
            ("s = f'{f\"{1 2}\"}'\n", "f-string expression"),
        ] {
            let errs = crate::parse(src).expect_err(src);
            assert!(
                errs[0]
                    .message
                    .starts_with(&format!("Error in {ctx}: invalid syntax")),
                "{src:?}: {errs:?}"
            );
        }
        for src in [
            "s = f'{7:{w!r}}'\n",
            "s = f'{7:{w=}}'\n",
            "s = f'{7:{w:}}'\n",
            "s = f'{7:{w:{x}}}'\n",
            "s = f'{7:{ w }}'\n",
            "s = f'{7:{1,2}}'\n",
            "s = f'{x, y}'\n",
            "s = f'{*x,}'\n",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "{src:?}: {:?}",
                crate::parse(src)
            );
        }
    }

    /// The executable expression of a field is parsed from its original source; the `=` debug
    /// text (CPython's `_PyLexer_update_ftstring_expr`, quirk included) is only the literal of a
    /// `=` field.
    #[test]
    fn field_executable_source_is_not_the_debug_text() {
        use pyths_syntax::ast::{ExprKind as EK, FStringPart as FP, StmtKind as SK};
        let parts_of = |src: &str| {
            let m = crate::parse(src).unwrap_or_else(|e| panic!("{src:?}: {e:?}"));
            let SK::Assign { value, .. } = &m.body[0].kind else {
                panic!("{src:?}")
            };
            let EK::FString { parts } = &value.kind else {
                panic!("{src:?}")
            };
            parts.clone()
        };
        // CPython's debug-text quirk (no escape skipping in its strip loop) would cut `#ok' # c`
        // out of these fields; the EXECUTABLE expression is the original source, so the literal is
        // whole, in a replacement field and in a format-spec field, under every field tail
        for (field, want) in [
            ("{'it\\'s#ok' # c\n}", "it's#ok"),
            ("{\"say \\\"#\\\" x\" # c\n}", "say \"#\" x"),
            ("{'a\\'#' + 'b' # c'\n}", "a'#"),
            ("{'it\\'s#ok' # c\n!r}", "it's#ok"),
            ("{'it\\'s#ok' # c\n:>9}", "it's#ok"),
        ] {
            let src = format!("s = f\"\"\"{field}\"\"\"\n");
            let parts = parts_of(&src);
            let FP::Expr(e) = &parts[0] else {
                panic!("{src:?}: {parts:?}")
            };
            let text = format!("{e:?}");
            assert!(text.contains(&format!("{want:?}")), "{src:?}: {text}");
        }
        let src = "s = f\"\"\"{7:{len('it\\'s#ok') # c\n}}\"\"\"\n";
        let text = format!("{:?}", parts_of(src));
        assert!(text.contains("\"it's#ok\""), "{src:?}: {text}");
        // a `=` field: the literal is CPython's debug text (quirk included), the value is the
        // original expression's
        let parts = parts_of("s = f\"\"\"{'it\\'s#ok' # c\n=}\"\"\"\n");
        assert!(
            matches!(&parts[0], FP::Literal(t) if t == "'it\\'s\n="),
            "{parts:?}"
        );
        assert!(
            format!("{:?}", parts[1]).contains("\"it's#ok\""),
            "{parts:?}"
        );
        // a `!` / `=` in a comment is never the conversion or the debug marker
        let parts = parts_of("s = f\"\"\"{x # !r =\n}\"\"\"\n");
        assert_eq!(parts.len(), 1, "{parts:?}");
        assert!(
            matches!(&parts[0], FP::Expr(e) if matches!(e.kind, EK::Name(_))),
            "{parts:?}"
        );
    }

    /// `\\N{...}` in an f-string literal part (and a spec) is one escape, decoded by the str
    /// decoder (CPython `Parser/lexer/lexer.c:tok_get_fstring_mode`), never a replacement field.
    #[test]
    fn named_escape_is_not_a_field() {
        use pyths_syntax::ast::{ExprKind as EK, FStringPart as FP, StmtKind as SK};
        for (src, want) in [
            ("s = f'\\N{BULLET}{n}'\n", "\u{2022}"),
            ("s = f'\\N{bullet} {n}'\n", "\u{2022} "),
            ("s = f'{n}\\N{HANGUL SYLLABLE GA}'\n", "\u{ac00}"),
        ] {
            let m = crate::parse(src).unwrap_or_else(|e| panic!("{src:?}: {e:?}"));
            let SK::Assign { value, .. } = &m.body[0].kind else {
                panic!("{src:?}")
            };
            let EK::FString { parts } = &value.kind else {
                panic!("{src:?}")
            };
            assert_eq!(parts.len(), 2, "{src:?}: {parts:?}");
            assert!(
                parts
                    .iter()
                    .any(|p| matches!(p, FP::Literal(t) if t == want)),
                "{src:?}: {parts:?}"
            );
        }
        // an escaped backslash before `N{` is not a named escape: the braces are a field
        let m = parse_ok("s = f'\\\\N{n}'\n");
        let SK::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        let EK::FString { parts } = &value.kind else {
            panic!()
        };
        assert!(
            matches!(&parts[0], FP::Literal(t) if t == "\\N"),
            "{parts:?}"
        );
        // an unknown or malformed name is CPython's SyntaxError text, at compile time
        for src in [
            "s = f'\\N{NOSUCH}'\n",
            "s = f'{n:\\N{NOSUCH}>3}'\n",
            "s = '\\N{}'\n",
        ] {
            let e = crate::parse(src).expect_err(src);
            assert!(
                e.iter()
                    .any(|e| e.message.contains("'unicodeescape' codec")),
                "{src:?}: {e:?}"
            );
        }
    }

    /// #603 round 4: a field is lexed inside the bracket its `{` opened (CPython
    /// `Parser/lexer/lexer.c:tok_get_normal_mode`, `tok->level > 0`): a line break, a comment, a
    /// comment-only line, a deeper / shallower / tab-indented next line, `\` and CRLF inside a field
    /// are not statement structure, in both unit kinds and nested; the whole field is the
    /// expression (no tail dropped, no refusal). Genuine leftovers stay errors.
    #[test]
    fn nested_unit_keeps_its_bracket_context() {
        use pyths_syntax::ast::{ExprKind as EK, StmtKind as SK};
        let fields = [
            "{display_name\nor 'anonymous'}",
            "{a\n+ b}",
            "{a\n        + b}",
            "{\n    a\n+ b\n}",
            "{a\n\t+ b}",
            "{a # c } : ! = ' {\n+ b}",
            "{a\n# only a comment\n\n+ b}",
            "{a \\\n+ b}",
            "{a\r\n+ b}",
            "{7:{width\nor 0}}",
            "{7:{w # c }\n}}",
            "{f'{a}' +\n f'{b}'}",
            // a quote in a comment of a field of an f-string nested in the field, a lone quote in
            // a triple-quoted literal, a named escape in a nested f-string
            "{f'''{a,  # it's\nb}''' + c}",
            "{'''it's''' +\n s1}",
            "{f'\\N{BULLET} {a}' +\n c}",
        ];
        for f in fields {
            let src = format!("s = f\"\"\"{f}\"\"\"\n");
            let m = crate::parse(&src).unwrap_or_else(|e| panic!("{src:?}: {e:?}"));
            let SK::Assign { value, .. } = &m.body[0].kind else {
                panic!("{src:?}")
            };
            let EK::FString { parts } = &value.kind else {
                panic!("{src:?}")
            };
            // one part: the whole field's expression (a BoolOp / BinOp, or the dynamic spec call)
            assert_eq!(parts.len(), 1, "{src:?}: {parts:?}");
            let pyths_syntax::ast::FStringPart::Expr(e) = &parts[0] else {
                panic!("{src:?}: {parts:?}")
            };
            assert!(
                !matches!(e.kind, EK::Name(_)),
                "{src:?}: the field's tail was dropped: {e:?}"
            );
        }
        // a tuple across lines keeps both elements
        let m = parse_ok("s = f\"\"\"{a,\n2}\"\"\"\n");
        let SK::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        let EK::FString { parts } = &value.kind else {
            panic!()
        };
        let pyths_syntax::ast::FStringPart::Expr(e) = &parts[0] else {
            panic!()
        };
        assert!(matches!(&e.kind, EK::Tuple(xs) if xs.len() == 2), "{e:?}");
        // the `=` debug text is the source without its comments (CPython: `a \n=`)
        let m = parse_ok("s = f\"\"\"{a # c\n=}\"\"\"\n");
        let SK::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        let EK::FString { parts } = &value.kind else {
            panic!()
        };
        assert!(
            matches!(&parts[0], pyths_syntax::ast::FStringPart::Literal(t) if t == "a \n="),
            "{parts:?}"
        );
        // ... with CPython's own quote tracking: after a lone quote inside a triple-quoted literal it
        // is "inside a string", so the comment stays in the debug text
        let m = parse_ok("s = f\"\"\"{[s, '''it's'''][  # c\n1]=}\"\"\"\n");
        let SK::Assign { value, .. } = &m.body[0].kind else {
            panic!()
        };
        let EK::FString { parts } = &value.kind else {
            panic!()
        };
        assert!(
            matches!(&parts[0], pyths_syntax::ast::FStringPart::Literal(t)
                if t == "[s, '''it's'''][  # c\n1]="),
            "{parts:?}"
        );
        // genuine leftovers: two expressions on two lines, an unmatched closer, a conversion split
        // by a line break, a comment that swallows the rest of a one-line field
        for src in [
            "s = f\"\"\"{a\nb}\"\"\"\n",
            "s = f\"\"\"{a)\n+ b}\"\"\"\n",
            "s = f\"\"\"{7:{w\nw}}\"\"\"\n",
            "s = f\"\"\"{a!\nr}\"\"\"\n",
            "s = f'{a # c}'\n",
            "s = f'{*a}'\n",
            "s = f'{7:{*a}}'\n",
        ] {
            assert!(crate::parse(src).is_err(), "{src:?}");
        }
    }

    /// Structural half of the propagation check: a temporary parser is built ONLY by
    /// `boundary::nested` (called by `parse_nested_unit`) and the root parser by `boundary::root`. The type
    /// checker enforces it (the `Seal`); the paired compile-fail controls (a `Parser { .. }` literal and a
    /// `Seal(())` outside `boundary`) are `plans/sweep14/controls_671_parser.sh`. Here: the seal is a field of
    /// `Parser` and its constructor field is private (removing either turns this RED).
    #[test]
    fn temporary_parsers_are_built_only_at_the_boundary() {
        let code = include_str!("parser.rs");
        let code = &code[..code.find("#[cfg(test)]\nmod tests").expect("test module")];
        assert!(
            code.contains("    _seal: boundary::Seal,\n}"),
            "the seal field of Parser"
        );
        assert!(
            code.contains("    pub(crate) struct Seal(());"),
            "the seal's field is private to `boundary`"
        );
        assert!(!code.contains("pub fn new(tokens"), "no public constructor");
        let b = code
            .find("pub(crate) mod boundary {")
            .expect("the boundary module");
        let b_end = code[b..].find("\n}\n").expect("its end") + b;
        for (i, _) in code.match_indices("Seal(())") {
            assert!(
                b < i && i < b_end,
                "a Seal is made outside `boundary` at byte {i}"
            );
        }
        let nested = code
            .find("fn parse_nested_unit(")
            .expect("the nested-unit boundary");
        assert!(
            code[nested..].contains("boundary::nested("),
            "parse_nested_unit builds the nested parser"
        );
        assert!(
            include_str!("lib.rs").contains("parser::boundary::root("),
            "the root parser"
        );
    }

    /// #603: an f-string literal part or a format-spec literal run holding a lone-surrogate
    /// escape is refused by key; nested replacement fields in a spec are not literal runs; an
    /// f-string without one parses as before.
    #[test]
    fn test_fstring_lone_surrogate_is_a_keyed_refusal() {
        let key = "refusal:lone-surrogate-literal: ";
        for (src, what) in [
            ("s = f'\\ud800{x}'\n", "f-string literal part"),
            ("s = f'{x}a\\uDC00'\n", "f-string literal part"),
            ("s = f'{x:>\\U0000d800}'\n", "f-string format spec"),
            ("s = f'{x:{w}\\udfff}'\n", "f-string format spec"),
        ] {
            let msg = format!("{:?}", crate::parse(src).expect_err(src));
            assert!(msg.contains(key) && msg.contains(what), "{src:?}: {msg}");
        }
        // an f-string refused inside a block, and a str literal in a replacement field: the keyed
        // refusal is the FIRST diagnostic (no cascade before it from the emptied block)
        for src in [
            "def g():\n    return f'{1:>\\ud800}'\n",
            "def g():\n    return f'a\\udc00{1}'\n",
            "def g():\n    return f'{\"\\ud800\"}'\n",
        ] {
            let errs = crate::parse(src).expect_err(src);
            assert!(errs[0].message.starts_with(key), "{src:?}: {errs:?}");
        }
        // a refused str literal is the program's ONLY diagnostic (no cascade after it)
        let errs = crate::parse("s = '\\ud800'\nt = 1\n").expect_err("refused");
        assert_eq!(errs.len(), 1, "{errs:?}");
        assert!(errs[0].message.starts_with(key), "{errs:?}");
        for src in [
            "s = f'\\U000dd800{x}'\n",
            "s = f'{x:>{w}}\\\\ud800'\n",
            "s = f'{x:>10}'\n",
        ] {
            parse_ok(src);
        }
    }

    /// 609b: CPython's `power: await_primary ['**' factor]` — `await` binds tighter than `**`
    /// (`await x ** 2` is `(await x) ** 2`), its operand is a primary (`await f(1).y[0]`), and a
    /// unary minus still applies to the whole power (`-await x` is `-(await x)`). The paired
    /// negative: an explicit parenthesised `await (x ** 2)` keeps the power inside the await.
    #[test]
    fn test_await_binds_tighter_than_power() {
        let value = |src: &str| match &parse_ok(src).body[0].kind {
            StmtKind::Assign { value, .. } => value.clone(),
            k => panic!("not an assignment: {k:?}"),
        };
        let v = value("y = await x ** 2");
        match &v.kind {
            ExprKind::BinOp {
                left,
                op: BinOp::Pow,
                ..
            } => assert!(matches!(left.kind, ExprKind::Await(_)), "{v:?}"),
            k => panic!("`await x ** 2` must be Pow(Await(x), 2): {k:?}"),
        }
        let v = value("y = await (x ** 2)");
        match &v.kind {
            ExprKind::Await(inner) => {
                assert!(matches!(inner.kind, ExprKind::BinOp { op: BinOp::Pow, .. }))
            }
            k => panic!("`await (x ** 2)` must be Await(Pow): {k:?}"),
        }
        let v = value("y = -await x");
        match &v.kind {
            ExprKind::UnaryOp { operand, .. } => {
                assert!(matches!(operand.kind, ExprKind::Await(_)))
            }
            k => panic!("`-await x` must be Neg(Await(x)): {k:?}"),
        }
        let v = value("y = await f(1).y[0] + 1");
        match &v.kind {
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                ..
            } => match &left.kind {
                ExprKind::Await(inner) => {
                    assert!(matches!(inner.kind, ExprKind::Subscript { .. }))
                }
                k => panic!("{k:?}"),
            },
            k => panic!("{k:?}"),
        }
    }

    // #233: `match` is a soft keyword — usable as an identifier (function name,
    // variable, for-target, call) while still introducing a match statement as
    // the leading word of `match SUBJECT:`. Common with `re.match`/`re.search`.
    #[test]
    fn test_match_soft_keyword_as_identifier() {
        // as a function name
        assert!(matches!(
            &parse_ok("def match(t):\n    return t").body[0].kind,
            StmtKind::FuncDef { .. }
        ));
        // as an assignment target + attribute access
        let a = parse_ok("m = 1\nmatch = m\nx = match.start");
        assert_eq!(a.body.len(), 3);
        assert!(matches!(&a.body[1].kind, StmtKind::Assign { .. }));
        // as a for-loop target
        assert!(matches!(
            &parse_ok("for match in items:\n    pass").body[0].kind,
            StmtKind::For { .. }
        ));
        // as a call
        assert!(matches!(
            &parse_ok("y = match(text)").body[0].kind,
            StmtKind::Assign { .. }
        ));
        // still a match STATEMENT when it leads `match SUBJECT:`
        assert!(matches!(
            &parse_ok("match x:\n    case 1:\n        pass").body[0].kind,
            StmtKind::Match { .. }
        ));
    }

    // #288 (C): a list-literal / parenthesised SUBJECT is a match statement
    // when the logical line ends with a top-level colon — previously
    // auto-rejected as a subscript/call of a variable named `match`
    // ("Unexpected token: INDENT").
    #[test]
    fn test_match_bracketed_subject_vs_subscript() {
        assert!(matches!(
            &parse_ok("match [7]:\n    case [x]:\n        pass").body[0].kind,
            StmtKind::Match { .. }
        ));
        assert!(matches!(
            &parse_ok("match (8):\n    case y:\n        pass").body[0].kind,
            StmtKind::Match { .. }
        ));
        assert!(matches!(
            &parse_ok("match [1, 2, 3]:\n    case [a, *rest]:\n        pass").body[0].kind,
            StmtKind::Match { .. }
        ));
        // ...but `match` as a NAME keeps subscript / slice / call / annotated
        // forms as expression statements (no trailing top-level colon, or a
        // mid-line colon).
        assert!(matches!(
            &parse_ok("x = 1\nsub = match[1]").body[1].kind,
            StmtKind::Assign { .. }
        ));
        assert!(matches!(
            &parse_ok("sl = match[1:]").body[0].kind,
            StmtKind::Assign { .. }
        ));
        assert!(!matches!(
            &parse_ok("match(a, b)").body[0].kind,
            StmtKind::Match { .. }
        ));
        assert!(!matches!(
            &parse_ok("match[7] = 5").body[0].kind,
            StmtKind::Match { .. }
        ));
    }

    // #323: parenthesized tuple pattern `case (1, 2):` and the bare form
    // `case 1, 2:` both parse as Sequence patterns; `case (1):` stays a
    // grouping (the inner literal, not a 1-element sequence).
    #[test]
    fn test_case_tuple_patterns() {
        fn first_case_pattern(src: &str) -> Pattern {
            match &parse_ok(src).body[0].kind {
                StmtKind::Match { cases, .. } => cases[0].pattern.clone(),
                other => panic!("expected match, got {:?}", other),
            }
        }
        assert!(matches!(
            first_case_pattern("match v:\n    case (1, 2):\n        pass"),
            Pattern::Sequence(ref ps) if ps.len() == 2
        ));
        assert!(matches!(
            first_case_pattern("match v:\n    case 1, 2:\n        pass"),
            Pattern::Sequence(ref ps) if ps.len() == 2
        ));
        assert!(matches!(
            first_case_pattern("match v:\n    case (a,):\n        pass"),
            Pattern::Sequence(ref ps) if ps.len() == 1
        ));
        assert!(matches!(
            first_case_pattern("match v:\n    case ():\n        pass"),
            Pattern::Sequence(ref ps) if ps.is_empty()
        ));
        // `(1)` is a grouping — the inner literal, NOT a 1-tuple.
        assert!(matches!(
            first_case_pattern("match v:\n    case (1):\n        pass"),
            Pattern::Literal(_)
        ));
    }

    // #218: `;`-separated and trailing semicolons on a logical line, outside a
    // one-line suite (module level and inside a function/indented block).
    #[test]
    fn test_semicolon_separated_statements() {
        assert_eq!(parse_ok("x = 1; y = 2").body.len(), 2);
        assert_eq!(parse_ok("x = 5;").body.len(), 1); // trailing `;`
                                                      // inside an indented block
        let m = parse_ok("def f():\n    a = 1; b = 2\n    return a + b");
        match &m.body[0].kind {
            StmtKind::FuncDef { body, .. } => assert_eq!(body.len(), 3),
            _ => panic!("expected function def"),
        }
    }

    #[test]
    fn test_parse_print() {
        let module = parse_ok("print(\"hello world\")");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::Expr(Expr {
                kind: ExprKind::Call { func, args, .. },
                ..
            }) => {
                assert!(matches!(&func.kind, ExprKind::Name(n) if n == "print"));
                assert_eq!(args.len(), 1);
                assert!(matches!(&args[0].kind, ExprKind::StringLiteral(s) if s == "hello world"));
            }
            other => panic!("Expected call, got: {:?}", other),
        }
    }

    #[test]
    fn test_keyword_attr_names() {
        // JS-interop deviation (Track-A sweep): keywords are legal attribute
        // names after `.` / `?.` — `Promise...finally(cb)`, `"s".match(re)`,
        // JS objects with `class` / `import` members. Reserved elsewhere.
        for src in [
            "p.finally(cb)",
            "s.match(r)",
            "x?.finally",
            "a.class",
            "q.import",
            "obj.lambda.try.if",
        ] {
            parse_ok(src);
        }
        let m = parse_ok("p.finally(cb)");
        match &m.body[0].kind {
            StmtKind::Expr(Expr {
                kind: ExprKind::Call { func, .. },
                ..
            }) => {
                assert!(
                    matches!(&func.kind, ExprKind::Attribute { attr, .. } if attr == "finally")
                );
            }
            other => panic!("Expected call, got: {:?}", other),
        }
        // Keywords stay reserved outside attribute position.
        assert!(crate::parse("finally = 1").is_err());
        assert!(crate::parse("def class(): pass").is_err());
    }

    #[test]
    fn test_star_target_in_for_and_comprehension() {
        // Round-2 pythonic sweep: starred for-targets parse in plain for
        // statements and comprehension clauses.
        let module = parse_ok(
            "for a, *bs in [[1, 2, 3]]:
    print(a, bs)",
        );
        match &module.body[0].kind {
            StmtKind::For { target, .. } => match &target.kind {
                ExprKind::Tuple(elts) => {
                    assert!(matches!(&elts[0].kind, ExprKind::Name(n) if n == "a"));
                    assert!(matches!(&elts[1].kind, ExprKind::Starred(_)));
                }
                other => panic!("Expected tuple target, got: {:?}", other),
            },
            other => panic!("Expected for, got: {:?}", other),
        }
        let module = parse_ok("ys = [x + y for x, *rest in pairs for y in rest]");
        assert_eq!(module.body.len(), 1);
    }

    #[test]
    fn test_python2_print_statement_rejected() {
        // F7: `print "x"` (Python-2 syntax) must produce a targeted parse
        // error, not silently compile to `print; "x";`.
        let errs = crate::parse("print \"hello\"").expect_err("expected parse error");
        assert!(
            errs.iter().any(|e| e.message
                == "Python 2-style print statement — use print(...) instead. \
                    In Python 3 (and PythScribe), print is a function: write \
                    `print(x)`, not `print x`."),
            "expected the Python-2 print diagnostic, got: {:?}",
            errs.iter().map(|e| &e.message).collect::<Vec<_>>()
        );
    }

    #[test]
    fn test_python2_print_name_and_number_rejected() {
        // Non-string operands (`print x`, `print 1`) are also Python-2 syntax.
        assert!(crate::parse("print x").is_err());
        assert!(crate::parse("print 42").is_err());
        // A real Python-3 call must still parse cleanly.
        assert!(crate::parse("print(\"ok\")").is_ok());
        // A bare `print` (the function object) is legal and must not error.
        assert!(crate::parse("print").is_ok());
    }

    #[test]
    fn test_parse_assignment() {
        let module = parse_ok("x = 42");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::Assign { targets, value } => {
                assert!(matches!(&targets[0].kind, ExprKind::Name(n) if n == "x"));
                assert!(matches!(&value.kind, ExprKind::IntLiteral(42)));
            }
            other => panic!("Expected assign, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_func_def() {
        let module = parse_ok("def greet(name):\n    print(name)");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::FuncDef {
                name, params, body, ..
            } => {
                assert_eq!(name, "greet");
                assert_eq!(params.len(), 1);
                assert_eq!(params[0].name, "name");
                assert_eq!(body.len(), 1);
            }
            other => panic!("Expected funcdef, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_if_else() {
        let module = parse_ok("if x > 0:\n    y = 1\nelse:\n    y = 2");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::If {
                body, else_body, ..
            } => {
                assert_eq!(body.len(), 1);
                assert!(else_body.is_some());
            }
            other => panic!("Expected if, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_for_loop() {
        let module = parse_ok("for i in range(10):\n    print(i)");
        assert_eq!(module.body.len(), 1);
        assert!(matches!(&module.body[0].kind, StmtKind::For { .. }));
    }

    #[test]
    fn test_parse_list_literal() {
        let module = parse_ok("x = [1, 2, 3]");
        match &module.body[0].kind {
            StmtKind::Assign { value, .. } => {
                assert!(matches!(&value.kind, ExprKind::List(elts) if elts.len() == 3));
            }
            other => panic!("Expected assign, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_list_comprehension() {
        let module = parse_ok("x = [i * 2 for i in range(10)]");
        match &module.body[0].kind {
            StmtKind::Assign { value, .. } => {
                assert!(matches!(&value.kind, ExprKind::ListComp { .. }));
            }
            other => panic!("Expected assign with listcomp, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_class() {
        let module = parse_ok("class Dog:\n    def bark(self):\n        print(\"woof\")");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::ClassDef { name, body, .. } => {
                assert_eq!(name, "Dog");
                assert_eq!(body.len(), 1);
            }
            other => panic!("Expected classdef, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_binary_ops() {
        let module = parse_ok("x = 1 + 2 * 3");
        match &module.body[0].kind {
            StmtKind::Assign { value, .. } => {
                // Should be 1 + (2 * 3) due to precedence
                match &value.kind {
                    ExprKind::BinOp {
                        op: BinOp::Add,
                        right,
                        ..
                    } => {
                        assert!(matches!(
                            &right.kind,
                            ExprKind::BinOp { op: BinOp::Mul, .. }
                        ));
                    }
                    other => panic!("Expected binop, got: {:?}", other),
                }
            }
            other => panic!("Expected assign, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_fstring() {
        let module = parse_ok("x = f\"hello {name}\"");
        match &module.body[0].kind {
            StmtKind::Assign { value, .. } => match &value.kind {
                ExprKind::FString { parts } => {
                    assert_eq!(parts.len(), 2);
                    assert!(matches!(&parts[0], FStringPart::Literal(s) if s == "hello "));
                    assert!(matches!(&parts[1], FStringPart::Expr(_)));
                }
                other => panic!("Expected fstring, got: {:?}", other),
            },
            other => panic!("Expected assign, got: {:?}", other),
        }
    }

    /// A blank inside a replacement field is what CPython's tokenizer skips between tokens
    /// (space, tab, form feed, a line break, a line continuation); every other character Rust calls
    /// white space is refused at every trim site, with and without a continuation before it.
    #[test]
    fn test_fstring_field_blank_is_cpythons() {
        let sites = [
            "{12X}",
            "{X12}",
            "{12X!r}",
            "{12!rX}",
            "{12X:>5}",
            "{12X=}",
            "{12=X}",
            "{12:>{wX}}",
        ];
        let refused = [
            '\u{0B}', '\u{85}', '\u{A0}', '\u{1680}', '\u{2000}', '\u{200A}', '\u{2028}',
            '\u{2029}', '\u{202F}', '\u{205F}', '\u{3000}', '\u{FEFF}',
        ];
        for site in sites {
            for q in ["'", "'''"] {
                for pre in ["", "\\\n"] {
                    for c in [' ', '\t', '\u{0C}'] {
                        let src = format!(
                            "w = 5\nx = f{q}{}{q}\n",
                            site.replace('X', &format!("{pre}{c}"))
                        );
                        parse_ok(&src);
                    }
                    for c in refused {
                        let src = format!(
                            "w = 5\nx = f{q}{}{q}\n",
                            site.replace('X', &format!("{pre}{c}"))
                        );
                        assert!(crate::parse(&src).is_err(), "accepted: {src:?}");
                    }
                }
            }
        }
    }

    #[test]
    fn test_case_is_soft_keyword() {
        // #79: `case` is only special inside a match suite — it must work
        // as an ordinary identifier everywhere else (CPython soft keyword).
        for src in [
            "case = 1",
            "def f(case):\n    return case",
            "def case():\n    return 1",
            "x = case + 1",
        ] {
            parse_ok(src);
        }
        // ... while match/case statements still parse.
        let module = parse_ok("match x:\n    case 1:\n        pass\n    case _:\n        pass");
        assert!(matches!(&module.body[0].kind, StmtKind::Match { cases, .. } if cases.len() == 2));
    }

    #[test]
    fn test_chained_assignment_parses() {
        // #99: `a = b = 5` — both leading exprs become targets.
        let module = parse_ok("a = b = 5");
        match &module.body[0].kind {
            StmtKind::Assign { targets, value } => {
                assert_eq!(targets.len(), 2);
                assert!(matches!(&targets[0].kind, ExprKind::Name(n) if n == "a"));
                assert!(matches!(&targets[1].kind, ExprKind::Name(n) if n == "b"));
                assert!(matches!(&value.kind, ExprKind::IntLiteral(5)));
            }
            other => panic!("Expected assign, got: {:?}", other),
        }
    }

    #[test]
    fn test_del_postfix_targets_parse() {
        // #101: del must accept subscript and attribute targets (they
        // previously split into `del d` + a detached `["k"];` statement).
        let module = parse_ok("del d[\"k\"]");
        match &module.body[0].kind {
            StmtKind::Del(targets) => {
                assert_eq!(targets.len(), 1);
                assert!(matches!(&targets[0].kind, ExprKind::Subscript { .. }));
            }
            other => panic!("Expected del, got: {:?}", other),
        }
        assert_eq!(parse_ok("del d[\"k\"]").body.len(), 1);

        let module2 = parse_ok("del obj.attr");
        match &module2.body[0].kind {
            StmtKind::Del(targets) => {
                assert!(matches!(&targets[0].kind, ExprKind::Attribute { .. }));
            }
            other => panic!("Expected del, got: {:?}", other),
        }
    }

    // --- Error recovery tests ---

    fn parse_errors(source: &str) -> Vec<crate::ParseError> {
        crate::parse(source).unwrap_err()
    }

    #[test]
    fn test_recovery_multiple_errors_in_block() {
        // Two errors inside a def body; both should be reported
        let source = "def foo():\n    x = $\n    y = @#\n    z = 1";
        let errors = parse_errors(source);
        assert!(
            errors.len() >= 2,
            "Expected at least 2 errors, got {}",
            errors.len()
        );
    }

    #[test]
    fn test_recovery_if_body_errors() {
        // Error inside an if body; rest of module should still try to parse
        let source = "if True:\n    x = $\nz = 3";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
    }

    #[test]
    fn test_recovery_class_body() {
        // Error in one method; rest of class should still parse
        let source =
            "class Foo:\n    def bar(self):\n        x = $\n    def baz(self):\n        y = 1";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
    }

    #[test]
    fn test_recovery_nested_blocks() {
        // Error deep in nesting; outer statements should still parse
        let source = "def outer():\n    if True:\n        x = $\n    y = 1\nz = 2";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
    }

    #[test]
    fn test_recovery_preserves_valid_statements() {
        // Module-level recovery: first stmt bad, second and third ok
        let source = "x = $\ny = 2\nz = 3";
        let errors = parse_errors(source);
        // Should have error for $, but still try to parse y and z
        assert!(!errors.is_empty());
    }

    #[test]
    fn test_lex_and_parse_errors_combined() {
        // Bad character (lex error) + parse error from the same source
        let source = "x = $\ndef foo(\n    pass";
        let errors = parse_errors(source);
        // Should get lex error for $ and parse error for incomplete def
        assert!(
            errors.len() >= 2,
            "Expected at least 2 errors, got {}: {:?}",
            errors.len(),
            errors
        );
    }

    #[test]
    fn test_recovery_empty_block_still_errors() {
        // Empty block should still produce an error
        let source = "def foo():\n\nz = 1";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
    }

    #[test]
    fn test_existing_module_recovery_preserved() {
        // Module-level recovery (existing behavior) still works
        let source = "x = 1\n@@@\ny = 2";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
    }

    // --- Contextual error message tests ---

    #[test]
    fn test_missing_colon_hint_if() {
        let source = "if x > 0\n    y = 1";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("add ':'")));
        assert!(has_hint, "Expected colon hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_missing_colon_hint_def() {
        let source = "def foo()\n    pass";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("add ':'")));
        assert!(has_hint, "Expected colon hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_missing_colon_hint_class() {
        let source = "class Foo\n    pass";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("add ':'")));
        assert!(has_hint, "Expected colon hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_missing_colon_hint_for() {
        let source = "for i in range(10)\n    print(i)";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("add ':'")));
        assert!(has_hint, "Expected colon hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_missing_colon_hint_while() {
        let source = "while True\n    pass";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("add ':'")));
        assert!(has_hint, "Expected colon hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_missing_rparen_hint() {
        let source = "def foo(x\n    pass";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_hint = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("unmatched '('")));
        assert!(has_hint, "Expected rparen hint in notes, got: {:?}", errors);
    }

    #[test]
    fn test_suggest_keyword_def() {
        let source = "defn foo():\n    pass";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_suggestion = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("did you mean 'def'")));
        assert!(
            has_suggestion,
            "Expected 'def' suggestion, got: {:?}",
            errors
        );
    }

    #[test]
    fn test_suggest_keyword_return() {
        let source = "def foo():\n    retrun 1";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_suggestion = errors
            .iter()
            .any(|e| e.notes.iter().any(|n| n.contains("did you mean 'return'")));
        assert!(
            has_suggestion,
            "Expected 'return' suggestion, got: {:?}",
            errors
        );
    }

    #[test]
    fn test_improved_indent_message() {
        // Inconsistent indentation should include expected/actual space counts
        let source = "if True:\n    x = 1\n   y = 2";
        let errors = parse_errors(source);
        assert!(!errors.is_empty());
        let has_detail = errors
            .iter()
            .any(|e| e.message.contains("expected") && e.message.contains("found"));
        assert!(
            has_detail,
            "Expected detailed indent message, got: {:?}",
            errors
        );
    }

    #[test]
    fn test_notes_render_in_diagnostic() {
        // Verify that notes survive through ParseError to string representation
        let error = crate::ParseError {
            message: "test error".to_string(),
            span: pyths_syntax::span::Span::new(0, 1),
            notes: vec!["this is a hint".to_string()],
        };
        let display = format!("{}", error);
        assert!(
            display.contains("this is a hint"),
            "Notes should appear in display: {}",
            display
        );
    }

    // --- A2: side-effect string-literal import (`import "./styles.css"`) ---

    #[test]
    fn test_parse_import_side_effect_string() {
        let module = parse_ok("import \"./styles.css\"");
        assert_eq!(module.body.len(), 1);
        match &module.body[0].kind {
            StmtKind::ImportSideEffect(path) => assert_eq!(path, "./styles.css"),
            other => panic!("Expected ImportSideEffect, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_import_side_effect_arbitrary_extension() {
        // Codegen/parser don't validate the extension — bundler's job.
        let module = parse_ok("import \"./logo.png\"");
        match &module.body[0].kind {
            StmtKind::ImportSideEffect(path) => assert_eq!(path, "./logo.png"),
            other => panic!("Expected ImportSideEffect, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_regular_import_still_works() {
        // Normal `import module[, module ...]` grammar must not be loosened
        // or otherwise disturbed by the new bare-string form.
        let module = parse_ok("import os, sys as system");
        match &module.body[0].kind {
            StmtKind::Import { names } => {
                assert_eq!(names.len(), 2);
                assert_eq!(names[0].name, "os");
                assert_eq!(names[1].name, "sys");
                assert_eq!(names[1].alias.as_deref(), Some("system"));
            }
            other => panic!("Expected Import, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_from_import_still_works() {
        let module = parse_ok("from math import sqrt");
        assert!(matches!(&module.body[0].kind, StmtKind::ImportFrom { .. }));
    }

    // --- Parenthesized from-import list (`from x import (a, b,)`) ---

    /// Extract (module, names-as-(name, alias) pairs, level) from a module
    /// whose single statement is an ImportFrom — for AST-equality assertions
    /// that ignore spans.
    fn import_from_parts(module: &Module) -> (String, Vec<(String, Option<String>)>, u32) {
        match &module.body[0].kind {
            StmtKind::ImportFrom {
                module,
                names,
                level,
            } => (
                module.clone(),
                names
                    .iter()
                    .map(|a| (a.name.clone(), a.alias.clone()))
                    .collect(),
                *level,
            ),
            other => panic!("Expected ImportFrom, got: {:?}", other),
        }
    }

    #[test]
    fn test_parse_from_import_parenthesized_single_line() {
        let module = parse_ok("from x import (a, b)");
        let (mod_name, names, level) = import_from_parts(&module);
        assert_eq!(mod_name, "x");
        assert_eq!(level, 0);
        assert_eq!(
            names,
            vec![("a".to_string(), None), ("b".to_string(), None)]
        );
    }

    #[test]
    fn test_parse_from_import_parenthesized_same_ast_as_unparenthesized() {
        // Parens are purely syntactic — identical AST either way.
        let with_parens = parse_ok("from x import (a, b as c)");
        let without = parse_ok("from x import a, b as c");
        assert_eq!(import_from_parts(&with_parens), import_from_parts(&without));
    }

    #[test]
    fn test_parse_from_import_parenthesized_multiline_trailing_comma() {
        let src = "from .fixtures import (\n    PIECES,\n    KICKS,\n    SEED as seed,\n)";
        let module = parse_ok(src);
        let (mod_name, names, level) = import_from_parts(&module);
        assert_eq!(mod_name, "fixtures");
        assert_eq!(level, 1);
        assert_eq!(
            names,
            vec![
                ("PIECES".to_string(), None),
                ("KICKS".to_string(), None),
                ("SEED".to_string(), Some("seed".to_string())),
            ]
        );
    }

    #[test]
    fn test_parse_from_import_unclosed_paren_is_error() {
        let errors = parse_errors("from x import (a, b");
        assert!(!errors.is_empty(), "Expected error for unclosed paren");
    }

    #[test]
    fn test_parse_from_import_trailing_comma_without_parens_is_error() {
        // Trailing comma is only legal inside parentheses (matches CPython).
        let errors = parse_errors("from x import a, b,");
        assert!(
            !errors.is_empty(),
            "Expected error for trailing comma without parens"
        );
    }

    #[test]
    fn test_parse_plain_import_parenthesized_is_error() {
        // Python does not allow parens on a plain `import` statement.
        let errors = parse_errors("import (a)");
        assert!(!errors.is_empty(), "Expected error for 'import (a)'");
    }

    #[test]
    fn test_parse_import_side_effect_with_alias_is_error() {
        // `import "<string>" as x` is not a supported shape — a side-effect
        // import binds no name, so `as` makes no sense here.
        let errors = parse_errors("import \"./styles.css\" as x");
        assert!(
            !errors.is_empty(),
            "Expected a parse error for 'import \"...\" as x'"
        );
    }

    #[test]
    fn test_parse_import_side_effect_with_trailing_comma_is_error() {
        // Multiple bare-string imports on one line are not supported.
        let errors = parse_errors("import \"./a.css\", \"./b.css\"");
        assert!(
            !errors.is_empty(),
            "Expected a parse error for comma-separated string imports"
        );
    }

    #[test]
    fn test_parse_import_mixed_string_and_name_is_error() {
        // `import "x", os` — malformed mixed form must still error.
        let errors = parse_errors("import \"./a.css\", os");
        assert!(
            !errors.is_empty(),
            "Expected a parse error for mixed string/name import"
        );
    }

    #[test]
    fn test_bare_return_and_raise_accept_semicolon_terminator() {
        // Regression, found by scripts/grammar-fuzz.py (differential fuzzing
        // against grammar/pyths.lark).
        //
        // A one-line suite separates simple statements with `;`, so a bare
        // `return` / `raise` inside one is terminated by SEMICOLON rather than
        // NEWLINE. parse_return_stmt / parse_raise_stmt previously only
        // recognised NEWLINE and EOF as "no value here", so they fell through
        // to parse_expr() and failed with "Unexpected token: ;" — even though
        // `pass;`, `break;`, `continue;`, `del a;` and `return 1;` all worked.
        //
        // B12 note: `return` must be inside a function (a bare module-level
        // `return` is now correctly rejected as "'return' outside function"),
        // so the return cases are wrapped in a `def`. This test isolates the
        // `;`-terminator behavior, not scope validity. `raise` is legal at
        // module scope and stays there.
        for src in [
            "def f():\n    if x: return;",
            "if x: raise;",
            "def f():\n    if x: return; y = 1",
            "if x: raise; y = 1",
            "def f():\n    while x:\n        if y: return;\n",
            "def f():\n    if x: return;\n",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse (bare return/raise before `;`)",
                src.escape_debug()
            );
        }

        // The value-carrying forms must keep working, and `;` must still not
        // be swallowed as an expression.
        for src in [
            "def f():\n    if x: return 1;",
            "if x: raise E;",
            "if x: raise E from C;",
        ] {
            assert!(crate::parse(src).is_ok(), "expected `{}` to parse", src);
        }
    }

    #[test]
    fn test_bare_tuple_in_return_and_yield() {
        // Issue #200: `return a, b` / `yield a, b` are testlists (bare tuples).
        // parse_return_stmt / the yield atom used parse_expr (stops at the first
        // comma) instead of parse_expr_list.
        for src in [
            "def g():\n    return 1, 2\n",
            "def g():\n    return a, b, c\n",
            "def g():\n    yield 1, 2\n",
            "def g():\n    x = 1\n    return x, x + 1\n",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse",
                src.escape_debug()
            );
        }
        // The single-value and bare forms must still parse (no over-consumption).
        for src in [
            "def g():\n    return 5\n",
            "def g():\n    return\n",
            "def g():\n    yield\n",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse",
                src.escape_debug()
            );
        }
    }

    #[test]
    fn test_semicolon_terminates_bare_tuple_and_side_effect_import() {
        // Regression, found by scripts/grammar-fuzz.py. Same root cause as the
        // bare-return case above: SEMICOLON is a statement terminator inside a
        // one-line suite, but several terminator sets only listed NEWLINE/EOF.
        for src in [
            // trailing comma on a bare tuple, terminated by `;`
            "if x: a,;",
            "if x: a,; b = 1",
            "if x: a, b,;",
            // side-effect import terminated by `;`
            "if dev: import \"./debug.css\";",
            "if dev: import \"./debug.css\"; run()",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse",
                src.escape_debug()
            );
        }

        // The guard must NOT have been widened: a side-effect import still
        // takes no alias, no trailing comma, and no further names.
        for src in [
            "import \"./a.css\" as x",
            "import \"./a.css\", \"./b.css\"",
            "import \"./a.css\", os",
        ] {
            assert!(
                !parse_errors(src).is_empty(),
                "expected `{}` to still be rejected",
                src.escape_debug()
            );
        }
    }

    #[test]
    fn test_simple_statements_require_a_terminator() {
        // Regression, found by scripts/grammar-fuzz.py (direction B).
        //
        // Every simple-statement parser ended with `self.eat(&Token::Newline)`,
        // which is a NO-OP when the next token is not a newline. The statement
        // loop then started a fresh statement wherever the previous one
        // stopped, so the parser accepted token soup with NO separator at all —
        // each of these silently parsed as two statements. grammar/pyths.lark
        // (`simple_stmt: small_stmt _NEWLINE`) always rejected them, so the
        // authoritative parser was the over-accepting one.
        for src in [
            "x = 1 y = 2",
            "pass pass",
            "a b",
            "import os x = 1",
            "return 1 return 2",
            // A NAME adjacent to a STRING is not implicit concatenation:
            // only string-to-string is. This used to parse as `abc` followed
            // by a second statement `"z"`.
            "greet = abc\"z\"",
            "del a del b",
            "global g x = 1",
        ] {
            assert!(
                !parse_errors(src).is_empty(),
                "expected `{}` to be REJECTED (no statement terminator)",
                src.escape_debug()
            );
        }

        // ...while every legitimate terminator still works: NEWLINE, `;` in a
        // one-line suite, DEDENT at the end of a block, and EOF.
        for src in [
            "x = 1\ny = 2",
            "if x: y = 1; z = 2",
            "def f():\n    x = 1\ny = 2",
            "x = 1",
            "g = f\"Hi {name}\"",
            "g = \"a\" \"b\"", // real implicit string concatenation
            "from a import b\nx = 1",
            "@app.route(\"/x\")\ndef f():\n    pass",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse",
                src.escape_debug()
            );
        }
    }

    #[test]
    fn test_multiline_string_statement_is_terminated() {
        // REGRESSION (#193). The #190/#191 tightening above is correct and
        // stays, but it exposed a latent LEXER bug: the closing line of a
        // triple-quoted string never emitted the statement's NEWLINE (the
        // `ends_inside_string` test was off by one, so a closing line was
        // misclassified as an interior line). With the terminator check now
        // strict, EVERY multi-line string followed by another statement was
        // rejected — which broke real code (reference-app's WasmDemo.psc).
        //
        // These all parse in CPython, so they must parse here.
        for src in [
            // The minimal repro.
            "W = \"\"\"\nfoo\n\"\"\"\nX = 1",
            // Module docstring followed by code.
            "\"\"\"\ndoc\n\"\"\"\nx = 1",
            // Triple-single-quoted sibling.
            "a = '''\nx\n'''\nb = 2",
            // f-string sibling (#109).
            "g = f\"\"\"\nval {n}\n\"\"\"\nh = 3",
            // Closing line carrying trailing tokens.
            "print(\"\"\"a\nb\"\"\")\nx = 1",
            // Inside a function body, and inside a nested block.
            "def f():\n    \"\"\"\n    doc\n    \"\"\"\n    return 1\ny = 2",
            "if True:\n    s = \"\"\"\n  a\n\"\"\"\n    t = 1",
            // Inside brackets (no NEWLINE should be emitted there at all).
            "L = [\n    \"\"\"\na\n\"\"\",\n    \"b\",\n]\nm = 1",
            // String content that LOOKS like code must not disturb the
            // statement stream that follows it.
            "W = \"\"\"\ndef g():\n    return 1\n\"\"\"\nX = 1",
            // Two adjacent multi-line strings, then a statement.
            "p = \"\"\"\n1\n\"\"\"\nq = \"\"\"\n2\n\"\"\"\nr = 3",
            // Last statement in the file — with and without a trailing newline.
            "x = 1\nW = \"\"\"\nfoo\n\"\"\"",
            "x = 1\nW = \"\"\"\nfoo\n\"\"\"\n",
        ] {
            assert!(
                crate::parse(src).is_ok(),
                "expected `{}` to parse: {:?}",
                src.escape_debug(),
                crate::parse(src).err()
            );
        }

        // And the tightening is NOT weakened by the fix: a multi-line string
        // followed by a statement ON THE SAME LINE is still token soup.
        assert!(
            !parse_errors("W = \"\"\"\nfoo\n\"\"\" X = 1").is_empty(),
            "no terminator after the closing quotes — must still be REJECTED"
        );
    }

    // ── B12: invalid-Python that previously parsed but miscompiled ──────────

    fn err_contains(source: &str, needle: &str) {
        let errs = crate::parse(source).unwrap_err();
        assert!(
            errs.iter().any(|e| e.message.contains(needle)),
            "source {source:?} should be rejected with a message containing {needle:?}; got {:?}",
            errs.iter().map(|e| &e.message).collect::<Vec<_>>()
        );
    }

    #[test]
    fn test_b12_duplicate_params_rejected() {
        err_contains("def f(a, a):\n    return a", "duplicate parameter");
        err_contains("def f(a, *a):\n    return a", "duplicate parameter");
        err_contains("def f(a, **a):\n    return a", "duplicate parameter");
    }

    #[test]
    fn test_b12_non_default_after_default_rejected() {
        err_contains("def f(a=1, b):\n    return a", "non-default parameter");
        err_contains("def f(a, b=1, c):\n    return a", "non-default parameter");
    }

    #[test]
    fn test_b12_param_after_kwargs_rejected() {
        err_contains("def f(**k, a):\n    return a", "parameter after **kwargs");
        err_contains("def f(**k, *a):\n    return a", "parameter after **kwargs");
    }

    #[test]
    fn test_b12_module_level_return_break_continue_rejected() {
        err_contains("return 5", "'return' outside function");
        err_contains("break", "'break' outside loop");
        err_contains("continue", "'continue' outside loop");
        // In a class body (not a function / loop) too.
        err_contains(
            "class C:\n    x = 1\n    return 1",
            "'return' outside function",
        );
        err_contains("def f():\n    x = 1\n    break", "'break' outside loop");
    }

    #[test]
    fn test_b12_valid_param_forms_still_accepted() {
        // Keyword-only required param after a default is legal (after `*`).
        assert!(crate::parse("def f(a=1, *, b):\n    return b").is_ok());
        // Required keyword-only after *args.
        assert!(crate::parse("def f(a, *args, b):\n    return b").is_ok());
        // All-defaults, **kwargs-last, positional-only slash.
        assert!(crate::parse("def f(a=1, b=2):\n    return a").is_ok());
        assert!(crate::parse("def f(a, **k):\n    return a").is_ok());
        assert!(crate::parse("def f(a, b, /, c):\n    return c").is_ok());
    }

    #[test]
    fn test_b12_valid_return_break_continue_still_accepted() {
        assert!(crate::parse("def f():\n    return 1").is_ok());
        assert!(crate::parse("for i in range(3):\n    break").is_ok());
        assert!(crate::parse("for i in range(3):\n    continue").is_ok());
        assert!(crate::parse("def f():\n    while True:\n        break").is_ok());
        // A nested function does NOT inherit the enclosing loop for break, but a
        // return inside it is fine.
        assert!(crate::parse("for i in range(2):\n    def g():\n        return i").is_ok());
    }
}
