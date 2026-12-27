// <pyths-str-codec:begin>
// A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-10..R-A4-12): THE one JS str codec of every WASM host:
// the npm js+wasm glue and its edge loaders (bridge.rs include_str!s this file into a module with a str
// in an export signature), the three list_buffer.mjs shims (synced verbatim by
// scripts/sync_settle_call.py) and the built Gradio chunk (the same block). Do not edit a copy: edit
// crates/pyths_codegen_wasm/src/str_codec.js and re-run the sync script.
// STRICT both ways (D-A3: a str crosses as `[u32 len][UTF-8 bytes]`, `0` = None): a lone surrogate is a
// boundary fault naming the argument (a bare TextEncoder would substitute U+FFFD); a return record that
// is not valid UTF-8 is a WasmInternalError (a fatal decoder, never U+FFFD); a leading U+FEFF is KEPT
// (ignoreBOM: true -- a default TextDecoder strips one).
const __pyStrEncoder = new TextEncoder();
const __pyStrDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
function __pyStrWellFormed(s) {
  if (typeof s.isWellFormed === "function") return s.isWellFormed();
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(i + 1);
      if (!(d >= 0xdc00 && d <= 0xdfff)) return false;
      i++;
    } else if (c >= 0xdc00 && c <= 0xdfff) {
      return false;
    }
  }
  return true;
}
function __pyStrInternal(msg) {
  const e = new Error("pythscribe: " + msg);
  e.name = "WasmInternalError";
  return e;
}
function __pyStrToRecord(ex, s, where) {
  if (typeof s !== "string") throw new PythsBoundaryFault("TypeError: " + where + " is not a str");
  if (!__pyStrWellFormed(s)) throw new PythsBoundaryFault("ValueError: " + where + " holds a lone surrogate, which is not encodable as UTF-8; refused at the WASM boundary");
  const bytes = __pyStrEncoder.encode(s);
  const p = ex.__alloc(bytes.length + 4);
  new DataView(ex.memory.buffer).setUint32(p, bytes.length, true);
  new Uint8Array(ex.memory.buffer).set(bytes, p + 4);
  return p;
}
function __pyStrFromRecord(ex, p, optional) {
  if (p === 0) {
    if (optional) return null;
    throw __pyStrInternal("the `str` return record is null (a `str` kernel never returns None)");
  }
  const buf = ex.memory.buffer;
  if (p < 0 || p + 4 > buf.byteLength) throw __pyStrInternal("the str return record " + p + " is outside linear memory");
  const n = new DataView(buf).getUint32(p, true);
  if (p + 4 + n > buf.byteLength) throw __pyStrInternal("the str return record " + p + " (+" + n + " B) is outside linear memory");
  try {
    return __pyStrDecoder.decode(new Uint8Array(buf, p + 4, n));
  } catch (e) {
    throw __pyStrInternal("the kernel returned bytes that are not valid UTF-8; a strict decode never substitutes U+FFFD");
  }
}
// <pyths-str-codec:end>
