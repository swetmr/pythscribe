// The string keys a compiled class constructor owns or inherits (its own object and its prototype chain), as JSON.
// Usage: node class_attr_hostname_names.mjs <runtime index.js>. Read by class_attr_hostname.py (`check_names`).
import { pathToFileURL } from "node:url";
const { PyObject, __pyClassOpen, __pyClassClose, __pyOwnMade } = await import(pathToFileURL(process.argv[2]).href);
const C = { "C": class extends PyObject {} }["C"];
__pyClassOpen(C, []);
__pyOwnMade(C).__name__ = "C";
C.__qualname__ = "C";
__pyClassClose(C);
const names = new Set();
for (let o = C; o !== null; o = Object.getPrototypeOf(o)) {
    for (const k of Object.getOwnPropertyNames(o)) names.add(k);
}
process.stdout.write(JSON.stringify([...names].sort()) + "\n");
