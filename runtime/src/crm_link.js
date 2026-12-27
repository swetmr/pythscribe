// PythScribe runtime: THE link table of the correctly rounded routines (#534 C6, requirements §4.10
// mechanism 2b).
//
// No core runtime module imports anything under `crm/`. A program links a routine by importing its
// GENERATED module `pyths-runtime/crm/<f>` as the FIRST import declaration of each emitted module that can
// reach it; that module registers its lazy `crm_<f>` here on evaluation (the ONE registration site). The
// core reads the table (`operators.js::__crm`) and is LOUD on a routine the program did not link. This file
// holds no byte of any routine and imports nothing. An inline (`pyths run`) program that links a routine
// IMPORTS it (one table per module graph); one that links none carries this text as its own EMPTY table.
const __crmTable = new Map();

/** Register `fn` as routine `name`; the first link of a name wins (every link of a name is the same module). */
export function __crmLink(name, fn) {
    if (!__crmTable.has(name)) __crmTable.set(name, fn);
}

/** The linked routine `name`, or `undefined`. */
export function __crmLinked(name) {
    return __crmTable.get(name);
}

//# sourceMappingURL=crm_link.js.map
