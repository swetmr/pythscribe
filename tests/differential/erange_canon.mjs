// sweep18b A32: the CPython oracle's errno-34 text is the HOST libc's.
//
// CPython raises a float overflow through errno: Objects/floatobject.c float_pow sets `errno = ERANGE` and
// Python/errors.c PyErr_SetFromErrno builds `OverflowError(errno, strerror(errno))`. So the message is the host C
// library's strerror(ERANGE): "Result too large" on the Windows CRT and on BSD/macOS libc, "Numerical result out of
// range" on glibc. The runtime cannot ask a libc, so it pins one text (runtime/src/operators.js
// `OverflowError("(34, 'Result too large')")`, the #pypow-specials contract in tests/differential/pow_specials_pbt.py).
//
// The canonicalization rewrites ONLY the oracle's own strerror(ERANGE) text, probed from the oracle itself, and only
// inside the exact `(34, '<text>')` form PyErr_SetFromErrno prints. Any other text on either side still differs.
export const RUNTIME_ERANGE_TEXT = "Result too large";

export function canonErange(oracleOut, hostErangeText) {
    if (typeof oracleOut !== "string" || !hostErangeText || hostErangeText === RUNTIME_ERANGE_TEXT) return oracleOut;
    const from = `(34, '${hostErangeText}')`;
    const to = `(34, '${RUNTIME_ERANGE_TEXT}')`;
    // the oracle's repr() of a list of messages escapes the quotes, so both spellings are mapped
    const fromEsc = `(34, \\'${hostErangeText}\\')`;
    const toEsc = `(34, \\'${RUNTIME_ERANGE_TEXT}\\')`;
    return oracleOut.split(fromEsc).join(toEsc).split(from).join(to);
}
