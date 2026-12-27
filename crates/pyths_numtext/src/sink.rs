//! Every output of the codec is written ONCE against a [`Sink`]: run it measuring ([`Sink::measure`]) for the exact
//! output length (measure, then write: requirements R11), then writing ([`Sink::write`]) into a buffer of that length.
//!
//! ONE concrete type (no trait, no generics): the codec is compiled once, and no indirect call or function table
//! reaches the wasm unit (the #534 splice mechanism's S4 invariant refuses both).

#[derive(Debug)]
pub struct Sink<'a> {
    buf: Option<&'a mut [u8]>,
    /// every byte offered so far (`n > capacity` = the buffer was too short; bytes past its end are dropped)
    pub n: usize,
}

impl Sink<'static> {
    /// Count only.
    pub fn measure() -> Sink<'static> {
        Sink { buf: None, n: 0 }
    }
}

impl<'a> Sink<'a> {
    /// Write into `buf` (never past its end).
    pub fn write(buf: &'a mut [u8]) -> Sink<'a> {
        Sink {
            buf: Some(buf),
            n: 0,
        }
    }
    pub fn overflowed(&self) -> bool {
        self.buf.as_ref().is_some_and(|b| self.n > b.len())
    }
    pub fn put(&mut self, x: u8) {
        if let Some(b) = self.buf.as_deref_mut() {
            if let Some(slot) = b.get_mut(self.n) {
                *slot = x;
            }
        }
        self.n += 1;
    }
    pub fn put_slice(&mut self, s: &[u8]) {
        for &b in s {
            self.put(b);
        }
    }
    pub fn put_char(&mut self, c: char) {
        let mut buf = [0u8; 4];
        self.put_slice(c.encode_utf8(&mut buf).as_bytes());
    }
    pub fn put_n(&mut self, c: char, n: usize) {
        for _ in 0..n {
            self.put_char(c);
        }
    }
}
