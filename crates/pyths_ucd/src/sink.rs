//! Output sinks: every length-changing operation is written ONCE against [`Sink`], so the measuring pass
//! ([`Measure`]) and the writing pass ([`Write`]) cannot disagree (R-U-W6: exact output sizing).
use crate::{utf8, Error};

/// Receives the output code points of an operation, in order.
pub trait Sink {
    fn put(&mut self, cp: u32) -> Result<(), Error>;
}

/// The measuring pass: counts the UTF-8 bytes (checked; an overflow is [`Error::TooLong`]).
#[derive(Debug, Default, Clone, Copy)]
pub struct Measure {
    pub bytes: usize,
}

impl Sink for Measure {
    #[inline]
    fn put(&mut self, cp: u32) -> Result<(), Error> {
        self.bytes = self
            .bytes
            .checked_add(utf8::len_utf8(cp))
            .ok_or(Error::TooLong)?;
        Ok(())
    }
}

/// The writing pass: UTF-8 into a caller buffer; a short buffer is [`Error::OutOfSpace`], never a truncation.
#[derive(Debug)]
pub struct Write<'o> {
    buf: &'o mut [u8],
    pos: usize,
}

impl<'o> Write<'o> {
    pub fn new(buf: &'o mut [u8]) -> Self {
        Write { buf, pos: 0 }
    }

    /// Bytes written so far.
    pub fn len(&self) -> usize {
        self.pos
    }

    pub fn is_empty(&self) -> bool {
        self.pos == 0
    }
}

impl Sink for Write<'_> {
    #[inline]
    fn put(&mut self, cp: u32) -> Result<(), Error> {
        let n = utf8::len_utf8(cp);
        let end = self.pos.checked_add(n).ok_or(Error::TooLong)?;
        if end > self.buf.len() {
            return Err(Error::OutOfSpace);
        }
        utf8::encode(cp, &mut self.buf[self.pos..end]);
        self.pos = end;
        Ok(())
    }
}

/// Receives code points into a `u32` scratch area (normalization works on code points).
pub trait CpSink {
    fn push(&mut self, cp: u32) -> Result<(), Error>;
}

/// Counts code points (the scratch-size measuring pass).
#[derive(Debug, Default, Clone, Copy)]
pub struct CountCps {
    pub n: usize,
}

impl CpSink for CountCps {
    #[inline]
    fn push(&mut self, _cp: u32) -> Result<(), Error> {
        self.n = self.n.checked_add(1).ok_or(Error::TooLong)?;
        Ok(())
    }
}

/// Writes code points into a caller slice.
#[derive(Debug)]
pub struct CpWrite<'o> {
    pub buf: &'o mut [u32],
    pub n: usize,
}

impl CpSink for CpWrite<'_> {
    #[inline]
    fn push(&mut self, cp: u32) -> Result<(), Error> {
        if self.n >= self.buf.len() {
            return Err(Error::OutOfSpace);
        }
        self.buf[self.n] = cp;
        self.n += 1;
        Ok(())
    }
}

/// Run a sink-generic operation twice: measure, then write into `out` (which must be at least the measured length).
/// Returns the byte length. A convenience for tests and native callers; a kernel allocates between the two passes.
pub fn measure_then_write<F>(out: &mut [u8], mut op: F) -> Result<usize, Error>
where
    F: FnMut(&mut dyn Sink) -> Result<(), Error>,
{
    let mut m = Measure::default();
    op(&mut m)?;
    if m.bytes > out.len() {
        return Err(Error::OutOfSpace);
    }
    let mut w = Write::new(&mut out[..m.bytes]);
    op(&mut w)?;
    debug_assert_eq!(w.len(), m.bytes);
    Ok(w.len())
}
