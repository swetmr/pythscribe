// Fixture for branded_repr.test.mjs (spec 29-09-26-lib-js-branded-repr V3):
// an npm-style module whose NAMESPACE object is an unbranded, null-prototype
// plain object exporting functions named like dict methods (#490s B1).
export function keys() { return ["mod.keys"]; }
export function copy() { return "mod.copy"; }
export function pop(k) { return `mod.pop:${k}`; }
export function get(k) { return `mod.get:${k}`; }
export const data = 1;
