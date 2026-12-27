// <pyths-generated-raises:begin>
// GENERATED -- do not edit by hand. Source: verification/message-table.json `generated_raises`; generator:
// scripts/gen_generated_raises.py. #565: code -> [CPython class, CPython `str(e)` (null: value-dependent)] of
// every raise the WASM compiler GENERATES; a user `raise X` keeps X's class code and its own message.
// An errno entry (`PyErr_SetFromErrno`: `(errno, strerror(errno))`) carries the HOST C library's text,
// decided from `process.platform` when this table is built: glibc's on linux, the Windows / macOS / BSD text
// elsewhere and where the platform is unknown (a browser).
const __PY_STRERROR = {
  34: ["Numerical result out of range", "Result too large"],
};
function __pyErrnoStr(n) {
  const p = typeof process === "object" && process !== null ? process.platform : undefined;
  const t = __PY_STRERROR[n];
  return `(${n}, '${p === "linux" ? t[0] : t[1]}')`;
}
const __PY_GENERATED_RAISES = {
  32: ["ZeroDivisionError", "division by zero"],
  33: ["ZeroDivisionError", "division by zero"],
  34: ["ZeroDivisionError", "division by zero"],
  35: ["IndexError", "list index out of range"],
  36: ["IndexError", "list assignment index out of range"],
  37: ["ValueError", "cannot convert float NaN to integer"],
  38: ["OverflowError", "cannot convert float infinity to integer"],
  39: ["ValueError", "negative shift count"],
  40: ["ZeroDivisionError", "zero to a negative power"],
  41: ["ValueError", "math domain error"],
  42: ["OverflowError", "math range error"],
  43: ["OverflowError", __pyErrnoStr(34)],
  44: ["OverflowError", "complex exponentiation"],
  45: ["ValueError", "range() arg 3 must not be zero"],
  46: ["TypeError", "'float' object cannot be interpreted as an integer"],
  47: ["ValueError", "Integers to negative integer powers are not allowed."],
  48: ["IndexError", "string index out of range"],
  49: ["ValueError", "substring not found"],
  50: ["ValueError", "empty separator"],
  51: ["ValueError", "slice step cannot be zero"],
  52: ["TypeError", "The fill character must be exactly one character long"],
  53: ["TypeError", "object of type 'NoneType' has no len()"],
  60: ["ValueError", null],
  61: ["OverflowError", null],
  62: ["OverflowError", null],
  63: ["IndexError", null],
  64: ["TypeError", null],
  65: ["ValueError", null],
  66: ["TypeError", null],
  67: ["AttributeError", null],
};
// <pyths-generated-raises:end>
