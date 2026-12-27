//! §3.4 T-NUM (`_PyUnicode_TransformDecimalAndSpaceToASCII`, `ucd_ref.UCD.transform_numeric`): a cp < 127 is kept;
//! an `isspace` cp becomes `' '`; a decimal becomes its ASCII digit; any other cp becomes `'?'` and the output is CUT
//! right after it (the walk still validates the rest). ONE transform for `int`, `float` and `complex`; the output is
//! ASCII, so its length is the number of code points emitted (measured through the same [`Sink`]).
use crate::sink::{Measure, Sink, Write};
use crate::{flag, utf8, Error, Ucd};

impl Ucd<'_> {
    pub fn transform_numeric<S: Sink + ?Sized>(&self, s: &[u8], out: &mut S) -> Result<(), Error> {
        let mut cut = false;
        utf8::each_cp(s, |_, cp| {
            if cut {
                return Ok(());
            }
            if cp < 127 {
                return out.put(cp);
            }
            let w = self.props(cp);
            if w & flag::SPACE != 0 {
                return out.put(0x20);
            }
            let d = ((w >> flag::DEC_SHIFT) & 0xF) as i32 - 1;
            if d < 0 {
                cut = true;
                return out.put(b'?' as u32);
            }
            out.put(0x30 + d as u32)
        })
    }

    pub fn transform_numeric_len(&self, s: &[u8]) -> Result<usize, Error> {
        let mut m = Measure::default();
        self.transform_numeric(s, &mut m)?;
        Ok(m.bytes)
    }

    pub fn transform_numeric_into(&self, s: &[u8], out: &mut [u8]) -> Result<usize, Error> {
        let mut w = Write::new(out);
        self.transform_numeric(s, &mut w)?;
        Ok(w.len())
    }
}
