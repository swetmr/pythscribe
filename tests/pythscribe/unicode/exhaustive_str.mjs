// V-U10 / V-U12 exhaustive legs (A.4-U validation): the SHIPPED runtime's results, one JSON document on stdout.
//   node exhaustive_str.mjs <runtime src dir> repr          -> pyRepr(chr(cp)) for every cp 0..0x10FFFF
//   node exhaustive_str.mjs <runtime src dir> ascii <json>  -> every str op on every ASCII input of <json>.inputs
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import path from "node:path";

const [dir, mode, inputsPath] = process.argv.slice(2);
const mod = (f) => import(pathToFileURL(path.join(dir, f)).href);
if (mode === "repr") {
    const { pyRepr } = await mod("operators.js");
    const out = new Array(0x110000);
    for (let cp = 0; cp < 0x110000; cp++) out[cp] = pyRepr(String.fromCodePoint(cp));
    process.stdout.write(JSON.stringify(out));
} else {
    const R = await mod("runtime.js");
    const OPS = ["Lower", "Upper", "Casefold", "Title", "Capitalize", "Swapcase", "Isalpha", "Isdigit", "Isdecimal",
        "Isnumeric", "Isalnum", "Isspace", "Isupper", "Islower", "Istitle", "Isprintable", "Isidentifier", "Strip",
        "Lstrip", "Rstrip", "Split", "Splitlines"];
    const inputs = JSON.parse(readFileSync(inputsPath, "utf8")).inputs;
    const out = {};
    for (const op of OPS) out[op] = inputs.map((s) => R["pyStr" + op](s));
    process.stdout.write(JSON.stringify(out));
}
