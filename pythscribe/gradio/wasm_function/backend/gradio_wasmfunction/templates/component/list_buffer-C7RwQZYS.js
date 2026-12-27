import { ft as __toESM } from "./index-client-CN-422Qf.js";
//#region frontend/list_buffer.mjs
var __pyUncurry = (f) => Function.prototype.call.bind(f);
var __pyGOPD = Reflect.getOwnPropertyDescriptor;
var __pyOwnKeys = Reflect.ownKeys;
var __pyHasOwn = __pyUncurry(Object.prototype.hasOwnProperty);
var __pyArrIsArray = Array.isArray;
var __pyIsView = ArrayBuffer.isView;
var __pyNumIsInt = Number.isInteger;
var __pyNumIsSafe = Number.isSafeInteger;
var __pyNumber = Number;
var __pyString = String;
var __pyBigInt = BigInt;
var __pyParseInt = parseInt;
var __pyJSONText = JSON.stringify;
var __pyError = Error;
var __pyTypeError = TypeError;
var __pyAB = ArrayBuffer;
var __pyDV = DataView;
var __pyU8 = Uint8Array;
var __pyI32 = Int32Array;
var __pyF32 = Float32Array;
var __pyF64 = Float64Array;
var __pyBI64 = BigInt64Array;
var __pyReExec = __pyUncurry(RegExp.prototype.exec);
var __pySet = Set;
var __pySetHas = __pyUncurry(Set.prototype.has);
var __pySetAdd = __pyUncurry(Set.prototype.add);
var __pySetValues = __pyUncurry(Set.prototype.values);
var __pySetIterNext = __pyUncurry(Object.getPrototypeOf((/* @__PURE__ */ new Set()).values()).next);
var __pyWM = WeakMap;
var __pyWMGet = __pyUncurry(WeakMap.prototype.get);
var __pyWMSet = __pyUncurry(WeakMap.prototype.set);
var __pyWS = WeakSet;
var __pyWSHas = __pyUncurry(WeakSet.prototype.has);
var __pyWSAdd = __pyUncurry(WeakSet.prototype.add);
var __pyGlobalValue = Object.getOwnPropertyDescriptor(WebAssembly.Global.prototype, "value");
var __pyGGet = __pyUncurry(__pyGlobalValue.get);
var __pyGSet = __pyUncurry(__pyGlobalValue.set);
var __pyDVSetI32 = __pyUncurry(DataView.prototype.setInt32);
var __pyBind = __pyUncurry(Function.prototype.bind);
var __pyIsExtensible = Reflect.isExtensible;
var __pyDefine = Reflect.defineProperty;
function __pyPush(a, x) {
	a[a.length] = x;
}
function __pySetToArray(s) {
	const out = [];
	const it = __pySetValues(s);
	for (;;) {
		const r = __pySetIterNext(it);
		if (r.done) return out;
		__pyPush(out, r.value);
	}
}
var __PyReadBackSet = (() => {
	class ReadBackSet extends __pySet {}
	Object.defineProperty(ReadBackSet.prototype, "add", { value: Set.prototype.add });
	Object.freeze(ReadBackSet.prototype);
	Object.freeze(ReadBackSet);
	return ReadBackSet;
})();
var LAYOUT_VERSION = "pyths-0.2.4-list-v1";
var ELEM_BYTES = {
	"list[int]": 8,
	"list[float]": 8,
	"list[bool]": 4
};
var SCALAR_PARAMS = /* @__PURE__ */ new Set([
	"int",
	"float",
	"bool",
	"str"
]);
var LIST_RETURNS = /* @__PURE__ */ new Set([
	"list[int]",
	"list[float]",
	"list[bool]"
]);
var SCALAR_RETURNS = /* @__PURE__ */ new Set([
	"int",
	"float",
	"bool",
	"None",
	"str",
	"str | None",
	...LIST_RETURNS
]);
var STR_LAYOUT_VERSION = "pyths-0.2.10-str-v1";
var STR_RETURNS = /* @__PURE__ */ new Set(["str", "str | None"]);
var ERROR_NAMES = {
	1: "ValueError",
	2: "TypeError",
	3: "IndexError",
	4: "KeyError",
	5: "ZeroDivisionError",
	6: "AssertionError",
	7: "RuntimeError",
	8: "Exception",
	9: "OverflowError",
	10: "AttributeError"
};
var __PY_STRERROR = { 34: ["Numerical result out of range", "Result too large"] };
function __pyErrnoStr(n) {
	const p = typeof process === "object" && process !== null ? process.platform : void 0;
	const t = __PY_STRERROR[n];
	return `(${n}, '${p === "linux" ? t[0] : t[1]}')`;
}
var __PY_GENERATED_RAISES = {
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
	67: ["AttributeError", null]
};
function isRenderableScalar(r) {
	return typeof r === "bigint" || Number.isFinite(r);
}
function resolveUrl(u) {
	const cfg = typeof window !== "undefined" ? window.gradio_config : null;
	const root = cfg && typeof cfg.root === "string" && cfg.root ? cfg.root : null;
	if (!root || !u.startsWith("/")) return u;
	try {
		return new URL(u.replace(/^\/+/, ""), root.endsWith("/") ? root : root + "/").href;
	} catch (e) {
		return u;
	}
}
var ARRAY_LAYOUT_VERSION = "pyths-0.2.5-array-v2";
var ARR_DTYPES = {
	int32: {
		ctor: Int32Array,
		esize: 4,
		tag: 0
	},
	int64: {
		ctor: BigInt64Array,
		esize: 8,
		tag: 1
	},
	float32: {
		ctor: Float32Array,
		esize: 4,
		tag: 2
	},
	float64: {
		ctor: Float64Array,
		esize: 8,
		tag: 3
	},
	uint8: {
		ctor: Uint8Array,
		esize: 1,
		tag: 4
	}
};
var __PY_DT = (() => {
	const t = Object.create(null);
	for (const k of Object.keys(ARR_DTYPES)) {
		const v = ARR_DTYPES[k];
		v.ctor.prototype;
		t[k] = Object.freeze({
			ctor: v.ctor,
			esize: v.esize,
			tag: v.tag,
			name: v.ctor.name
		});
	}
	return Object.freeze(t);
})();
var _ARRAY_ANN = /^\s*Array\[\s*([A-Za-z0-9_]+)\s*(?:,\s*([0-9]+)\s*)?\]\s*$/;
function arrayParamSpec(t) {
	const m = __pyReExec(_ARRAY_ANN, t || "");
	if (!m) return null;
	const dtype = m[1];
	if (!__pyHasOwn(__PY_DT, dtype)) return null;
	const ndim = m[2] === void 0 ? 1 : __pyParseInt(m[2], 10);
	if (ndim !== 1 && ndim !== 2) return null;
	return {
		dtype,
		ndim
	};
}
function __pyF64ListIn(v, a) {
	const n = __pyLen(a);
	let k = 0, x;
	let x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30, x31;
	for (; k + 32 <= n; k += 32) {
		x = a[k];
		if (typeof x !== "number") return __pyF64ListSlow(v, a, n, k, x);
		v[k] = x;
		x0 = x;
		x = a[k + 1];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 1, x0), a, n, k + 1, x);
		v[k + 1] = x;
		x1 = x;
		x = a[k + 2];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 2, x0, x1), a, n, k + 2, x);
		v[k + 2] = x;
		x2 = x;
		x = a[k + 3];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 3, x0, x1, x2), a, n, k + 3, x);
		v[k + 3] = x;
		x3 = x;
		x = a[k + 4];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 4, x0, x1, x2, x3), a, n, k + 4, x);
		v[k + 4] = x;
		x4 = x;
		x = a[k + 5];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 5, x0, x1, x2, x3, x4), a, n, k + 5, x);
		v[k + 5] = x;
		x5 = x;
		x = a[k + 6];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 6, x0, x1, x2, x3, x4, x5), a, n, k + 6, x);
		v[k + 6] = x;
		x6 = x;
		x = a[k + 7];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 7, x0, x1, x2, x3, x4, x5, x6), a, n, k + 7, x);
		v[k + 7] = x;
		x7 = x;
		x = a[k + 8];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 8, x0, x1, x2, x3, x4, x5, x6, x7), a, n, k + 8, x);
		v[k + 8] = x;
		x8 = x;
		x = a[k + 9];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 9, x0, x1, x2, x3, x4, x5, x6, x7, x8), a, n, k + 9, x);
		v[k + 9] = x;
		x9 = x;
		x = a[k + 10];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 10, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9), a, n, k + 10, x);
		v[k + 10] = x;
		x10 = x;
		x = a[k + 11];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 11, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10), a, n, k + 11, x);
		v[k + 11] = x;
		x11 = x;
		x = a[k + 12];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 12, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11), a, n, k + 12, x);
		v[k + 12] = x;
		x12 = x;
		x = a[k + 13];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 13, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12), a, n, k + 13, x);
		v[k + 13] = x;
		x13 = x;
		x = a[k + 14];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 14, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13), a, n, k + 14, x);
		v[k + 14] = x;
		x14 = x;
		x = a[k + 15];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 15, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14), a, n, k + 15, x);
		v[k + 15] = x;
		x15 = x;
		x = a[k + 16];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 16, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15), a, n, k + 16, x);
		v[k + 16] = x;
		x16 = x;
		x = a[k + 17];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 17, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16), a, n, k + 17, x);
		v[k + 17] = x;
		x17 = x;
		x = a[k + 18];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 18, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17), a, n, k + 18, x);
		v[k + 18] = x;
		x18 = x;
		x = a[k + 19];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 19, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18), a, n, k + 19, x);
		v[k + 19] = x;
		x19 = x;
		x = a[k + 20];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 20, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19), a, n, k + 20, x);
		v[k + 20] = x;
		x20 = x;
		x = a[k + 21];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 21, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20), a, n, k + 21, x);
		v[k + 21] = x;
		x21 = x;
		x = a[k + 22];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 22, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21), a, n, k + 22, x);
		v[k + 22] = x;
		x22 = x;
		x = a[k + 23];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 23, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22), a, n, k + 23, x);
		v[k + 23] = x;
		x23 = x;
		x = a[k + 24];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 24, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23), a, n, k + 24, x);
		v[k + 24] = x;
		x24 = x;
		x = a[k + 25];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 25, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24), a, n, k + 25, x);
		v[k + 25] = x;
		x25 = x;
		x = a[k + 26];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 26, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25), a, n, k + 26, x);
		v[k + 26] = x;
		x26 = x;
		x = a[k + 27];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 27, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26), a, n, k + 27, x);
		v[k + 27] = x;
		x27 = x;
		x = a[k + 28];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 28, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27), a, n, k + 28, x);
		v[k + 28] = x;
		x28 = x;
		x = a[k + 29];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 29, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28), a, n, k + 29, x);
		v[k + 29] = x;
		x29 = x;
		x = a[k + 30];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 30, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29), a, n, k + 30, x);
		v[k + 30] = x;
		x30 = x;
		x = a[k + 31];
		if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 31, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30), a, n, k + 31, x);
		v[k + 31] = x;
		x31 = x;
		if (v[k + 31] === void 0) {
			v = __pyF64Redo();
			v[k] = x0;
			v[k + 1] = x1;
			v[k + 2] = x2;
			v[k + 3] = x3;
			v[k + 4] = x4;
			v[k + 5] = x5;
			v[k + 6] = x6;
			v[k + 7] = x7;
			v[k + 8] = x8;
			v[k + 9] = x9;
			v[k + 10] = x10;
			v[k + 11] = x11;
			v[k + 12] = x12;
			v[k + 13] = x13;
			v[k + 14] = x14;
			v[k + 15] = x15;
			v[k + 16] = x16;
			v[k + 17] = x17;
			v[k + 18] = x18;
			v[k + 19] = x19;
			v[k + 20] = x20;
			v[k + 21] = x21;
			v[k + 22] = x22;
			v[k + 23] = x23;
			v[k + 24] = x24;
			v[k + 25] = x25;
			v[k + 26] = x26;
			v[k + 27] = x27;
			v[k + 28] = x28;
			v[k + 29] = x29;
			v[k + 30] = x30;
			v[k + 31] = x31;
		}
	}
	for (; k < n; k++) {
		x = a[k];
		if (typeof x !== "number") return __pyF64ListSlow(v, a, n, k, x);
		v[k] = x;
		if (v[k] === void 0) return __pyF64ListSlow(__pyF64Redo(), a, n, k, x);
	}
	return n;
}
function __pyF64Live(v, k, j, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30) {
	if (__pyTALength(v) !== 0) return v;
	v = __pyF64Redo();
	switch (j) {
		case 31: v[k + 30] = x30;
		case 30: v[k + 29] = x29;
		case 29: v[k + 28] = x28;
		case 28: v[k + 27] = x27;
		case 27: v[k + 26] = x26;
		case 26: v[k + 25] = x25;
		case 25: v[k + 24] = x24;
		case 24: v[k + 23] = x23;
		case 23: v[k + 22] = x22;
		case 22: v[k + 21] = x21;
		case 21: v[k + 20] = x20;
		case 20: v[k + 19] = x19;
		case 19: v[k + 18] = x18;
		case 18: v[k + 17] = x17;
		case 17: v[k + 16] = x16;
		case 16: v[k + 15] = x15;
		case 15: v[k + 14] = x14;
		case 14: v[k + 13] = x13;
		case 13: v[k + 12] = x12;
		case 12: v[k + 11] = x11;
		case 11: v[k + 10] = x10;
		case 10: v[k + 9] = x9;
		case 9: v[k + 8] = x8;
		case 8: v[k + 7] = x7;
		case 7: v[k + 6] = x6;
		case 6: v[k + 5] = x5;
		case 5: v[k + 4] = x4;
		case 4: v[k + 3] = x3;
		case 3: v[k + 2] = x2;
		case 2: v[k + 1] = x1;
		default: v[k] = x0;
	}
	return v;
}
function __pyF64ListSlow(v, a, n, k, x) {
	for (;;) {
		if (typeof x === "number") v[k] = x;
		else {
			const f = __pyF64Box(x);
			if (f === void 0) {
				__pyF64Refused = x;
				return ~k;
			}
			v[k] = f;
		}
		if (v[k] === void 0) {
			v = __pyF64Redo();
			continue;
		}
		if (++k >= n) return n;
		x = a[k];
	}
}
var __pyF64Refused;
var __pyF64Redo;
var __pyFloatBoxRegistry = (() => {
	const key = Symbol.for("pythscribe.float-box-checkers/2");
	const call = Function.prototype.call, own = call.bind(Object.prototype.hasOwnProperty);
	const src = call.bind(Function.prototype.toString), exec = call.bind(RegExp.prototype.exec);
	const shape = /^(?:static\s+)?[\w$]+\s*\(\s*([\w$]+)\s*\)\s*\{\s*return\s*#[\w$]+\s+in\s+([\w$]+)\s*;?\s*\}$/;
	const native = /\{\s*\[native code\]\s*\}$/;
	const make = () => {
		const checks = [];
		return function reg(x) {
			if (typeof x !== "function") {
				for (let i = 0; i < checks.length; i++) if (checks[i](x) === true) return true;
				return false;
			}
			const m = exec(shape, src(x));
			if (m === null || m[1] !== m[2]) return false;
			for (let i = 0; i < checks.length; i++) if (checks[i] === x) return true;
			checks[checks.length] = x;
			return true;
		};
	};
	const d = Object.getOwnPropertyDescriptor(globalThis, key);
	if (d !== void 0) {
		const r = own(d, "value") ? d.value : void 0;
		return typeof r === "function" && exec(native, src(r)) === null ? r : make();
	}
	const reg = make();
	try {
		Object.defineProperty(globalThis, key, { value: reg });
	} catch (e) {}
	return reg;
})();
var __pyFloatBoxHas = (o) => typeof o === "object" && o !== null && __pyFloatBoxRegistry(o) === true;
var __pyNumData = Function.prototype.call.bind(Number.prototype.valueOf);
function __pyF64Box(x) {
	if (!__pyFloatBoxHas(x)) return void 0;
	try {
		return __pyNumData(x);
	} catch (e) {
		return;
	}
}
function __pyKind(x) {
	if (x === null) return "null";
	const t = typeof x;
	if (t !== "object") return t === "undefined" ? "undefined" : "a " + t;
	if (__pyF64Box(x) !== void 0) return "the runtime's float box";
	try {
		__pyNumData(x);
		return "a Number object (not the runtime's float box)";
	} catch (e) {
		return "an object";
	}
}
function __pyGenuine(a, Ctor) {
	return __pyIsView(a) && a instanceof Ctor;
}
var __pyTAProto = Object.getPrototypeOf(Int8Array.prototype);
var __pyTAGetter = (k) => Function.prototype.call.bind(Object.getOwnPropertyDescriptor(__pyTAProto, k).get);
var __pyTALength = __pyTAGetter("length");
var __pyTABuffer = __pyTAGetter("buffer");
var __pyTATag = __pyTAGetter(Symbol.toStringTag);
var __pyTASet = Function.prototype.call.bind(__pyTAProto.set);
var __PY_TA_CLASSES = {
	Int8Array,
	Uint8Array,
	Uint8ClampedArray,
	Int16Array,
	Uint16Array,
	Int32Array,
	Uint32Array,
	Float32Array,
	Float64Array,
	BigInt64Array,
	BigUint64Array
};
if (typeof Float16Array === "function") __PY_TA_CLASSES.Float16Array = Float16Array;
var __pyIsTA = (a) => __pyIsView(a) && __pyTATag(a) !== void 0;
var __pyTAByteOffset = __pyTAGetter("byteOffset");
__pyTAGetter("byteLength");
var __pyDetached = (() => {
	const g = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "detached");
	if (!g || typeof g.get !== "function") return () => false;
	const detached = Function.prototype.call.bind(g.get);
	return function __pyDetached(a) {
		try {
			return detached(__pyTABuffer(a)) === true;
		} catch (e) {
			return false;
		}
	};
})();
var __pyMemBuffer0 = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get);
var __pyMemReg = (() => {
	const key = Symbol.for("pythscribe.memory-buffers/1");
	const own = Function.prototype.call.bind(Object.prototype.hasOwnProperty);
	const d = Object.getOwnPropertyDescriptor(globalThis, key);
	if (d !== void 0 && own(d, "value")) {
		const r = d.value;
		if (r !== null && typeof r === "object" && Object.isFrozen(r) && r.version === 1) return r;
	}
	const byMem = new __pyWM();
	const all = new __pyWS();
	const note = (mem, b) => {
		let s = __pyWMGet(byMem, mem);
		if (s === void 0) {
			s = new __pyWS();
			__pyWMSet(byMem, mem, s);
		}
		__pyWSAdd(s, b);
		__pyWSAdd(all, b);
		return s;
	};
	const intrinsic = __pyMemBuffer0;
	const pd = Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer");
	let hooked = false;
	if (pd.configurable) {
		const get = Object.getOwnPropertyDescriptor({ get buffer() {
			const b = intrinsic(this);
			note(this, b);
			return b;
		} }, "buffer").get;
		try {
			Object.defineProperty(WebAssembly.Memory.prototype, "buffer", {
				get,
				set: void 0,
				enumerable: pd.enumerable,
				configurable: true
			});
			hooked = true;
		} catch (e) {}
	}
	const r = Object.freeze({
		version: 1,
		hooked,
		current: (mem) => {
			const b = intrinsic(mem);
			note(mem, b);
			return b;
		},
		bufsOf: (mem) => note(mem, intrinsic(mem)),
		all
	});
	try {
		Object.defineProperty(globalThis, key, { value: r });
	} catch (e) {}
	return r;
})();
var __pyMemBuffer = (mem) => __pyMemReg.current(mem);
var __pyLastMem = null;
var __pyLastBuf = null;
var __pyLastBufs = null;
function __pyInstBufs(mem) {
	const b = __pyMemBuffer0(mem);
	if (mem === __pyLastMem && b === __pyLastBuf) return __pyLastBufs;
	const s = __pyMemReg.bufsOf(mem);
	__pyLastMem = mem;
	__pyLastBuf = b;
	__pyLastBufs = s;
	return s;
}
function __pyTrackMemory(mem) {
	if (!(mem instanceof WebAssembly.Memory)) return;
	__pyMemReg.bufsOf(mem);
	if (__pyMemReg.hooked) return;
	const get = Object.getOwnPropertyDescriptor({ get buffer() {
		return __pyMemReg.current(this);
	} }, "buffer").get;
	Object.defineProperty(mem, "buffer", {
		get,
		configurable: true,
		enumerable: false
	});
}
var __pyDVBuffer = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(DataView.prototype, "buffer").get);
var __pyViewBuffer = (a) => !__pyIsView(a) ? void 0 : __pyTATag(a) !== void 0 ? __pyTABuffer(a) : __pyDVBuffer(a);
function __pyAliasOf(ex, bufs, a) {
	const b = __pyViewBuffer(a);
	return b !== void 0 && __pyOwnsBuffer(ex.memory, bufs, __pyMemBuffer(ex.memory), b);
}
function __pyOwnsBuffer(mem, bufs, live, b) {
	if (b === live) return true;
	if (__pyMemShared(mem)) {
		if (__pyIsExtensible(b)) return false;
		if (__pyWSHas(bufs, b)) return true;
		let n;
		try {
			n = __pySABLen(b);
		} catch (e) {
			return false;
		}
		if (live !== __pyLenBuf) {
			__pyLenBuf = live;
			__pyLenLive = __pySABLen(live);
		}
		if (n < __pyLenLive) return false;
	} else {
		if (__pyWSHas(bufs, b)) return true;
		if (live !== __pyProbeBuf) {
			__pyProbeBuf = live;
			__pyProbeView = __pyLiveProbe(live);
		}
		if (__pyProbeView !== null && __pyProbeView[0] !== void 0) return false;
	}
	if (__pyMemBuffer0(mem) === live) return false;
	return b === __pyMemBuffer(mem);
}
var __pyLenBuf = null;
var __pyLenLive = 0;
var __pyProbeBuf = null;
var __pyProbeView = null;
function __pyLiveProbe(buf) {
	return __pyABLen(buf) > 0 ? new __pyU8(buf, 0, 1) : null;
}
var __pySharedMem = new __pyWM();
var __pyKindMem = null;
var __pyKindShared = false;
function __pyMemShared(mem) {
	if (mem === __pyKindMem) return __pyKindShared;
	let s = __pyWMGet(__pySharedMem, mem);
	if (s === void 0) {
		try {
			__pySABLen(__pyMemBuffer0(mem));
			s = true;
		} catch (e) {
			s = false;
		}
		__pyWMSet(__pySharedMem, mem, s);
	}
	__pyKindMem = mem;
	__pyKindShared = s;
	return s;
}
var __pyAliasDatum = (ex, bufs, live, v) => {
	const b = __pyViewBuffer(v);
	if (b !== void 0) return __pyOwnsBuffer(ex.memory, bufs, live, b);
	if (v === ex.memory) return true;
	if (__pyIsArray(v)) return false;
	try {
		__pyBufLength(v);
	} catch (e) {
		return false;
	}
	return __pyOwnsBuffer(ex.memory, bufs, live, v);
};
var __pyIsArray = (v) => {
	try {
		return __pyArrIsArray(v);
	} catch (e) {
		return false;
	}
};
function __pyOwnValue(a, k) {
	try {
		const d = __pyGOPD(a, k);
		return d !== void 0 && __pyHasOwn(d, "value") ? d.value : void 0;
	} catch (e) {
		return;
	}
}
function __pyDeepAlias(ex, bufs, live, root, where, rows) {
	if (typeof root !== "object" || root === null) return null;
	if (__pyAliasDatum(ex, bufs, live, root)) return where;
	if (!__pyIsArray(root)) return null;
	const seen = new __pySet();
	__pySetAdd(seen, root);
	const stack = [];
	let top = 0;
	const open = (a, path, asRows) => {
		const len = __pyOwnValue(a, "length");
		const n = typeof len === "number" && len >= 0 ? len : 0;
		let keys = null;
		if (n > 1048576) {
			keys = [];
			const all = __pyOwnKeys(a);
			for (let q = 0; q < all.length; q++) {
				const k = all[q];
				if (typeof k === "string" && __pyString(k >>> 0) === k && k >>> 0 < n) __pyPush(keys, k);
			}
		}
		__pyDefine(stack, top, {
			value: {
				a,
				keys,
				k: 0,
				end: keys === null ? n : keys.length,
				path,
				asRows
			},
			writable: true,
			enumerable: true,
			configurable: true
		});
		top++;
	};
	open(root, where, rows === true);
	while (top !== 0) {
		const f = stack[top - 1];
		if (f.k >= f.end) {
			top--;
			continue;
		}
		const idx = f.keys === null ? f.k : __pyNumber(f.keys[f.k]);
		f.k++;
		const x = __pyOwnValue(f.a, idx);
		if (typeof x !== "object" || x === null) continue;
		const p = f.asRows ? `${f.path} row ${idx}` : `${f.path}[${idx}]`;
		if (__pyAliasDatum(ex, bufs, live, x)) return p;
		if (__pySetHas(seen, x) || !__pyIsArray(x)) continue;
		__pySetAdd(seen, x);
		open(x, p, false);
	}
	return null;
}
var __pyABLen = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "byteLength").get);
var __pySABLen = (() => {
	let p = typeof SharedArrayBuffer === "function" ? SharedArrayBuffer.prototype : null;
	if (p === null) try {
		p = Object.getPrototypeOf(new WebAssembly.Memory({
			initial: 0,
			maximum: 0,
			shared: true
		}).buffer);
	} catch (e) {
		p = null;
	}
	const d = p === null ? void 0 : Object.getOwnPropertyDescriptor(p, "byteLength");
	return d === void 0 || typeof d.get !== "function" ? null : Function.prototype.call.bind(d.get);
})();
function __pyBufLength(b) {
	try {
		return __pyABLen(b);
	} catch (e) {
		return __pySABLen(b);
	}
}
var ALIAS_KEY = "arg-aliases-linear-memory";
function __pyAliasRefusal(where) {
	const e = new PythsBoundaryFault(`pythscribe ffi: ${where}: ${ALIAS_KEY}: the argument views the kernel's own linear memory (a live view of storage the call allocates in); refused before anything was allocated`);
	e.finding = ALIAS_KEY;
	e.key = ALIAS_KEY;
	return e;
}
function __pyWhole(t, a) {
	if (t === "list[int]") return __pyGenuine(a, __pyI32) || __pyGenuine(a, __pyBI64);
	return t === "list[float]" && (__pyGenuine(a, __pyF64) || __pyGenuine(a, __pyF32));
}
var __PY_ELEM_CTOR = {
	"list[int]": BigInt64Array,
	"list[float]": Float64Array,
	"list[bool]": Int32Array
};
function __pyLen(a) {
	return __pyIsTA(a) ? __pyTALength(a) : a.length;
}
function arrRowOk(row, d) {
	return __pyIsView(row) && row.constructor === d.ctor && row.BYTES_PER_ELEMENT === d.esize;
}
/** The TOTAL runtime check of an Array argument at its turn (the read phase), and its copy into its block's region.
* Mirrors bridge.rs::__array_to_wasm. `blk(nrows, ncols)` lays the block out (no allocation) and returns its
* element destination `(Ctor, len) -> view` (the free heap where the block will be allocated, or JS-owned storage).
* A 1-D argument was decided for aliasing before the read phase (its slots); each 2-D row is decided at its read. */
function arrayToWasm(ex, bufs, live, arr, dtype, ndim, where, blk, ext) {
	const d = __PY_DT[dtype];
	if (ndim === 1) {
		if (!__pyIsView(arr)) throw new __pyTypeError(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer; got ${__pyKind(arr)}, which is not a buffer — refused, never read`);
		if (!arrRowOk(arr, d)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer (dtype/width match); got ${arr.constructor && arr.constructor.name} — refused (never read at the wrong width)`);
		if (__pyTATag(arr) !== d.name) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer (dtype/width match); got a view that is not one — refused (never read at the wrong width)`);
		if (__pyDetached(arr)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}]'s buffer is detached (its storage is gone: a memory growth or a transfer) — refused, never read as empty`);
		const n = __pyTALength(arr);
		if (ext !== null && n > 0) __pyExt(ext, arr, __pyTABuffer(arr), n * d.esize);
		__pyTASet(blk(n, 0)(d.ctor, n), arr);
		return;
	}
	if (!__pyArrIsArray(arr)) throw new __pyTypeError(`pythscribe ffi: ${where}: Array[${dtype}, 2] expects an array of ${d.name} rows; got ${__pyKind(arr)}, which is not an array — refused, never read`);
	const nrows = arr.length;
	if (nrows === 0) {
		blk(0, 0);
		return;
	}
	__pyRows2D(ex, bufs, live, arr, nrows, d, dtype, where, blk, ext);
}
function __pyRows2D(ex, bufs, live, arr, nrows, d, dtype, where, blk, ext) {
	const name = d.name;
	let ncols = 0, n = 0, mk = null, dest = null;
	let okBuf = null, okBuf2 = null;
	const mem = ex.memory;
	for (let r = 0; r < nrows; r++) {
		const row = arr[r];
		const tag = __pyTATag(row);
		if (tag === void 0) __pyRowOther(ex, bufs, live, row, dtype, name, where, r);
		const b = __pyTABuffer(row);
		if (b !== okBuf && b !== okBuf2) {
			if (__pyOwnsBuffer(mem, bufs, live, b)) throw __pyAliasRefusal(`${where} row ${r}`);
			okBuf2 = okBuf;
			okBuf = b;
		}
		if (tag !== name || row.constructor !== d.ctor || row.BYTES_PER_ELEMENT !== d.esize) __pyRowNotTA(dtype, name, where, r);
		if (r === 0) {
			ncols = __pyTALength(row);
			if (ncols === 0) __pyRagged(row, ncols, dtype, where, r);
			n = nrows * ncols;
			mk = blk(nrows, ncols);
			dest = mk(d.ctor, n);
		} else if (row[ncols] !== void 0 || row[ncols - 1] === void 0) __pyRagged(row, ncols, dtype, where, r);
		if (ext !== null) __pyExt(ext, row, b, ncols * d.esize);
		if (dest[0] === void 0) dest = mk(d.ctor, n);
		if (ncols <= 16) for (let j = 0, o = r * ncols; j < ncols; j++, o++) dest[o] = row[j];
		else __pyTASet(dest, row, r * ncols);
	}
}
function __pyRowOther(ex, bufs, live, row, dtype, name, where, r) {
	const w = __pyDeepAlias(ex, bufs, live, row, `${where} row ${r}`, false);
	if (w !== null) throw __pyAliasRefusal(w);
	__pyRowNotTA(dtype, name, where, r);
}
function __pyRowNotTA(dtype, name, where, r) {
	throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] row ${r} must be a ${name} buffer (dtype/width match) — refused`);
}
function __pyRagged(row, ncols, dtype, where, r) {
	const len = __pyTALength(row);
	if (len === 0 && __pyDetached(row)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] row ${r}'s buffer is detached (its storage is gone: a memory growth or a transfer) — refused, never read as empty`);
	if (len !== ncols) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] is ragged (row ${r} length ${len} != ${ncols}); only C-contiguous rectangular 2-D arrays cross — refused`);
}
function __pyArrHead(ex, ptr, d, ndim, nrows, ncols) {
	const view = new __pyDV(__pyMemBuffer0(ex.memory));
	__pyDVSetI32(view, ptr, d.tag, true);
	__pyDVSetI32(view, ptr + 4, ndim, true);
	__pyDVSetI32(view, ptr + 8, nrows, true);
	__pyDVSetI32(view, ptr + 12, ncols, true);
	return ptr;
}
/** Self-checking bulk copy OUT: re-parse + validate the header against the compiled-for
* (tag, ndim, shape) before trusting the element region, then bulk-copy into the caller's
* TypedArray(s) in place. Mirrors bridge.rs::__array_write_back / array_buffer.read_back +
* unpack_array_into (a drifted/corrupted header is a genuine corruption -> loud throw).
* A row re-read here that views this memory is refused by key before it is written: the write-back never writes
* into linear memory. */
function arrayWriteBack(ex, bufs, arr, ptr, dtype, ndim, where) {
	const d = __PY_DT[dtype];
	const view = new DataView(ex.memory.buffer);
	const tag = view.getInt32(ptr, true);
	const hdrNdim = view.getInt32(ptr + 4, true);
	const nrows = view.getInt32(ptr + 8, true);
	const ncols = view.getInt32(ptr + 12, true);
	if (tag !== d.tag) throw new Error(`pythscribe ffi: ${where}: array write-back dtype tag ${tag} != expected ${d.tag} (${dtype}); a wrong-width read would corrupt values — refused`);
	if (hdrNdim !== ndim) throw new Error(`pythscribe ffi: ${where}: array write-back ndim ${hdrNdim} != expected ${ndim} — refused`);
	if (ndim === 1) {
		const len = __pyTALength(arr);
		if (nrows !== len) throw new Error(`pythscribe ffi: ${where}: array out-parameter length changed (${len} -> ${nrows}); a fixed-capacity buffer cannot reflect a length-changing mutation — refused`);
		__pyTASet(arr, new d.ctor(ex.memory.buffer, ptr + 16, nrows));
	} else {
		if (nrows !== arr.length) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row count changed (${arr.length} -> ${nrows}) — refused`);
		for (let r = 0; r < nrows; r++) {
			const row = arr[r];
			if (__pyAliasOf(ex, bufs, row)) throw __pyAliasRefusal(`${where} row ${r}`);
			if (!__pyIsTA(row) || __pyTATag(row) !== d.name) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row ${r} is not a ${d.name} buffer — refused`);
			const len = __pyTALength(row);
			if (len !== ncols) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row ${r} length changed (${len} -> ${ncols}) — refused`);
			__pyTASet(row, new d.ctor(ex.memory.buffer, ptr + 16 + r * ncols * d.esize, ncols));
		}
	}
}
var SAFE_MAX = 9007199254740991n;
var SAFE_MIN = -9007199254740991n;
function isNode() {
	return typeof globalThis.process !== "undefined" && globalThis.process.versions != null && typeof globalThis.process.versions.node === "string";
}
/** The host functions a kernel may import: EXACTLY the codegen's `math.*` list
* (crates/pyths_codegen_wasm/src/bridge.rs::math_import_js), name -> implementation. Never
* `Math[name]`: `math.fabs` is `Math.abs`, and a name lookup would refuse a legal kernel
* (opus m1.5 r2/NEW-3). The server twin is pythscribe/runtime/_jsmath.py::HOST_MATH;
* tests/pythscribe/test_runtime.py::test_r5_host_imports_match_codegen pins all three. */
var HOST_MATH = {
	pow: Math.pow,
	sqrt: Math.sqrt,
	sin: Math.sin,
	cos: Math.cos,
	tan: Math.tan,
	asin: Math.asin,
	acos: Math.acos,
	atan: Math.atan,
	atan2: Math.atan2,
	log: Math.log,
	log2: Math.log2,
	log10: Math.log10,
	exp: Math.exp,
	ceil: Math.ceil,
	floor: Math.floor,
	fabs: Math.abs
};
var ABI_SECTION_NAME = "pyths.abi";
/** #585 round 2: the repeated key of a JSON text (the first one found, in any object at any depth), or null. A
* scanner over the text, run where `JSON.parse` has accepted it: a string followed by `:` inside an object is a key,
* decoded by `JSON.parse` of its own token (so `"a"` and `"\u0061"` are the same key). The pip twin is
* `abi._no_duplicate_keys` (`object_pairs_hook`). */
function __pyJsonDupKey(text) {
	const stack = [];
	const n = text.length;
	let i = 0;
	while (i < n) {
		const c = text[i];
		if (c === "\"") {
			let j = i + 1;
			while (j < n && text[j] !== "\"") j += text[j] === "\\" ? 2 : 1;
			const tok = text.slice(i, j + 1);
			i = j + 1;
			const keys = stack.length ? stack[stack.length - 1] : null;
			if (keys !== null) {
				let k = i;
				while (k < n && (text[k] === " " || text[k] === "	" || text[k] === "\n" || text[k] === "\r")) k++;
				if (text[k] === ":") {
					const key = JSON.parse(tok);
					if (keys.has(key)) return key;
					keys.add(key);
				}
			}
			continue;
		}
		if (c === "{") stack.push(/* @__PURE__ */ new Set());
		else if (c === "[") stack.push(null);
		else if (c === "}" || c === "]") stack.pop();
		i++;
	}
	return null;
}
function readAbiSection(module) {
	const secs = WebAssembly.Module.customSections(module, ABI_SECTION_NAME);
	if (secs.length !== 1) throw new Error(`pythscribe ffi: WASM ABI check failed: expected exactly one \`${ABI_SECTION_NAME}\` custom section, found ${secs.length} (this .wasm was not emitted by a pyths compiler this runtime can load; rebuild the artifact with \`pyths build --force\`)`);
	let got;
	const text = new TextDecoder().decode(new Uint8Array(secs[0]));
	try {
		got = JSON.parse(text);
	} catch (e) {
		throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section is not valid JSON (${e.message})`);
	}
	const dup = __pyJsonDupKey(text);
	if (dup !== null) throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section repeats the key ${JSON.stringify(dup)} in one object (ambiguous); refused`);
	if (!got || typeof got !== "object") throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section is not a JSON object`);
	for (const f of [
		"abi",
		"list_layout",
		"array_layout"
	]) if (!(f in got)) throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section lacks the \`${f}\` field`);
	return got;
}
function abiMismatch(field, got, want) {
	const e = /* @__PURE__ */ new Error(`pythscribe ffi: WASM ABI mismatch on \`${field}\`: module=${JSON.stringify(got)} runtime=${JSON.stringify(want)} -- rebuild the artifact with the matching pyths compiler (a mismatched layout would be read at the wrong width; refused, never silently)`);
	e.name = "AbiMismatchError";
	e.field = field;
	return e;
}
/** Layer 1, tab side: throws unless the module's section agrees on major + both layouts.
* THREE explicit comparisons (not a deep-equal) so each field has its own absent-comparison
* mutant and its own patched-module control (validation §G-ABI-1 / §G-ABI-3 (v)(vi)). */
function checkAbi(module) {
	const got = readAbiSection(module);
	if (got.abi !== 1) throw abiMismatch("abi", got.abi, 1);
	if (got.list_layout !== "pyths-0.2.4-list-v1") throw abiMismatch("list_layout", got.list_layout, LAYOUT_VERSION);
	if (got.array_layout !== "pyths-0.2.5-array-v2") throw abiMismatch("array_layout", got.array_layout, ARRAY_LAYOUT_VERSION);
	return got;
}
function buildImports(module) {
	const imports = {};
	for (const imp of WebAssembly.Module.imports(module)) {
		if (imp.module === "math" && imp.kind === "function" && Object.prototype.hasOwnProperty.call(HOST_MATH, imp.name)) {
			(imports.math ??= {})[imp.name] = HOST_MATH[imp.name];
			continue;
		}
		throw new Error(`pythscribe ffi: unsupported WASM import ${imp.module}.${imp.name} (${imp.kind})`);
	}
	return imports;
}
/** Instantiate a kernel's `.wasm`. `source`: a URL string (browser: streaming fetch; Node: file
* path / file URL), an ArrayBuffer/Uint8Array of bytes, or a compiled WebAssembly.Module. */
async function instantiate(source) {
	let module;
	let how;
	if (source instanceof WebAssembly.Module) {
		module = source;
		how = "module";
	} else if (source instanceof ArrayBuffer || ArrayBuffer.isView(source)) {
		module = await WebAssembly.compile(source);
		how = "bytes";
	} else if (typeof source === "string") {
		if (isNode()) {
			const { readFile } = await import("./__vite-browser-external-B1NCbCb4.js").then((m) => /* @__PURE__ */ __toESM(m.default, 1));
			const { fileURLToPath } = await import("./__vite-browser-external-B1NCbCb4.js").then((m) => /* @__PURE__ */ __toESM(m.default, 1));
			const p = source.startsWith("file:") ? fileURLToPath(source) : source;
			module = await WebAssembly.compile(await readFile(p));
			how = "node-file";
		} else if (typeof WebAssembly.compileStreaming === "function") {
			module = await WebAssembly.compileStreaming(fetch(source));
			how = "streaming";
		} else {
			module = await WebAssembly.compile(await fetch(source).then((r) => r.arrayBuffer()));
			how = "fetch-bytes";
		}
	} else throw new TypeError("pythscribe ffi: instantiate() wants a URL/path, bytes, or a WebAssembly.Module");
	const abi = checkAbi(module);
	const rows = exportsRows(abi);
	checkStrLayout(abi, rows);
	const excs = exceptionsTable(abi);
	const instance = await WebAssembly.instantiate(module, buildImports(module));
	__pyTrackMemory(instance.exports.memory);
	if (excs !== null) __pyWMSet(__pyExcTables, instance.exports, excs);
	const exportNames = WebAssembly.Module.exports(module).map((e) => e.name);
	return {
		module,
		instance,
		exports: instance.exports,
		exportNames,
		how,
		abi,
		rows
	};
}
/** #585: the module's user exception classes from a parsed `pyths.abi` section's `exceptions` field: a
* null-prototype object `code -> {name, mro}` (frozen), or null when the module has none (the field ABSENT).
* Validated as a whole before instantiation, as the pip twin `abi.exceptions_rows` does: present means a non-empty
* array (`null` refused), codes >= 100 and unique, names unique, `mro[0] === name`. A row is ITSELF (identity by
* structure, never a name lookup, round 2): its parent is the OTHER row whose whole MRO is `mro.slice(1)`, else the
* builtin whose CPython `__mro__` is `mro.slice(1)` (`BUILTIN_EXCEPTION_MRO`); a row whose MRO equals a builtin's own
* is refused (names cannot tell it from that builtin). A violation throws (never decoded). */
var BUILTIN_EXCEPTION_MRO = {
	__proto__: null,
	ValueError: [
		"ValueError",
		"Exception",
		"BaseException",
		"object"
	],
	TypeError: [
		"TypeError",
		"Exception",
		"BaseException",
		"object"
	],
	IndexError: [
		"IndexError",
		"LookupError",
		"Exception",
		"BaseException",
		"object"
	],
	KeyError: [
		"KeyError",
		"LookupError",
		"Exception",
		"BaseException",
		"object"
	],
	ZeroDivisionError: [
		"ZeroDivisionError",
		"ArithmeticError",
		"Exception",
		"BaseException",
		"object"
	],
	AssertionError: [
		"AssertionError",
		"Exception",
		"BaseException",
		"object"
	],
	RuntimeError: [
		"RuntimeError",
		"Exception",
		"BaseException",
		"object"
	],
	Exception: [
		"Exception",
		"BaseException",
		"object"
	],
	OverflowError: [
		"OverflowError",
		"ArithmeticError",
		"Exception",
		"BaseException",
		"object"
	],
	AttributeError: [
		"AttributeError",
		"Exception",
		"BaseException",
		"object"
	]
};
var __pyExcIdent = /^[\p{XID_Start}_]\p{XID_Continue}*$/u;
function exceptionsTable(abi) {
	if (!Object.prototype.hasOwnProperty.call(abi, "exceptions")) return null;
	const bad = (why) => /* @__PURE__ */ new Error(`pythscribe ffi: \`pyths.abi\` \`exceptions\`: ${why}; refused`);
	const raw = abi.exceptions;
	if (!Array.isArray(raw) || raw.length === 0) throw bad("not a non-empty array");
	const out = Object.create(null);
	const byName = Object.create(null);
	const rowMros = /* @__PURE__ */ new Set();
	for (let i = 0; i < raw.length; i++) {
		const r = raw[i];
		const keys = r && typeof r === "object" ? Object.keys(r).sort().join(",") : "";
		if (keys !== "code,mro,name" && keys !== "code,live,mro,name") throw bad(`row ${i} is not exactly {code, name, mro[, live]}`);
		if (keys === "code,live,mro,name" && r.live !== true) throw bad(`row ${i}: live ${JSON.stringify(r.live)} is not true`);
		const { code, name, mro } = r;
		if (!Number.isInteger(code) || code < 100 || code in out) throw bad(`row ${i}: code ${code} is not a fresh int >= 100`);
		if (typeof name !== "string" || !__pyExcIdent.test(name) || name in byName) throw bad(`row ${i}: name ${JSON.stringify(name)} is not a fresh identifier`);
		if (!Array.isArray(mro) || mro.length < 2 || mro[0] !== name || !mro.every((n) => typeof n === "string")) throw bad(`row ${i}: mro does not start with its own name`);
		const row = Object.freeze({
			name,
			mro: Object.freeze(mro.slice()),
			live: r.live === true
		});
		out[code] = row;
		byName[name] = true;
		rowMros.add(row.mro.join(","));
	}
	const same = (a, b) => a.length === b.length && a.every((x, j) => x === b[j]);
	for (const code in out) {
		const { name, mro } = out[code];
		const own = BUILTIN_EXCEPTION_MRO[name];
		if (own && same(own, mro)) throw bad(`\`${name}\`'s mro ${JSON.stringify(mro)} is a builtin's own (ambiguous identity)`);
		const tail = mro.slice(1);
		if (rowMros.has(tail.join(","))) continue;
		const base = BUILTIN_EXCEPTION_MRO[tail[0]];
		if (!base || !same(base, tail)) throw bad(`\`${name}\`'s mro ${JSON.stringify(mro)} is neither another row's nor a builtin's`);
	}
	return Object.freeze(out);
}
var __pyExcTables = new __pyWM();
/** A.4 R-A4-13: `str_layout` is REQUIRED iff a row takes or returns a `str`, and must be this shim's
* label; a module carrying it with no str row is refused too (the pip twin is `abi.check_str_layout`). */
function checkStrLayout(abi, rows) {
	if ((rows ? Object.keys(rows).filter((n) => (rows[n].params || []).includes("str") || STR_RETURNS.has(rows[n].returns)) : []).length) {
		if (abi.str_layout !== "pyths-0.2.10-str-v1") throw abiMismatch("str_layout", abi.str_layout, STR_LAYOUT_VERSION);
	} else if (Object.prototype.hasOwnProperty.call(abi, "str_layout")) throw abiMismatch("str_layout", abi.str_layout, null);
}
/** Spine 2.7a: the `exports` table of a parsed `pyths.abi` section, keyed by export name (a
* null-prototype object), or null for a table-less (v0.2.9) module. A non-array table throws. */
function exportsRows(abi) {
	if (!Object.prototype.hasOwnProperty.call(abi, "exports")) return null;
	if (!Array.isArray(abi.exports)) throw new Error("pythscribe ffi: `pyths.abi` `exports` is not an array; refused");
	const rows = Object.create(null);
	for (const r of abi.exports) {
		if (!r || typeof r !== "object" || typeof r.name !== "string") throw new Error("pythscribe ffi: `pyths.abi` `exports` carries a row without a name; refused");
		if (r.name in rows) throw new Error(`pythscribe ffi: \`pyths.abi\` \`exports\` carries two rows for ${r.name}; refused`);
		rows[r.name] = r;
	}
	return rows;
}
/** Spine 2.7a §1.9: THE write-back set of one shim call, and the row's `frozen` column (#493b Mb1a, TO-B6:
* a constant `false`; a row or caller claiming otherwise is refused). Tabled module: W = rows[fn].mutates
* UNION opts.readBack on every row; a missing row / malformed `mutates` / a `frozen` that is not `false` /
* an `opts.frozen` that disagrees with the row throws. Table-less: opts.readBack. */
function effectiveReadBack(kernel, fn, paramTypes, opts) {
	const caller = opts.readBack;
	if (kernel.rows === void 0) throw new __pyError(`pythscribe ffi: ${fn}: kernel has no \`rows\` (instantiate it through this shim)`);
	if (kernel.rows === null) return {
		readBack: caller == null ? new __PyReadBackSet() : new __PyReadBackSet(caller),
		frozen: opts.frozen
	};
	const out = new __PyReadBackSet();
	const row = kernel.rows[fn];
	if (!row) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` table has no row for this export; refused (a tabled module never falls back to the caller's readBack)`);
	const m = row.mutates;
	let bad = !__pyArrIsArray(m);
	if (!bad) for (let k = 0; k < m.length; k++) {
		const x = m[k];
		if (!__pyNumIsInt(x) || x < 0 || x >= paramTypes.length || k > 0 && x <= m[k - 1]) {
			bad = true;
			break;
		}
	}
	if (bad) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` row has a malformed \`mutates\` (${__pyJSONText(m)}); refused`);
	if (row.frozen !== false) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` row has \`frozen\` = ${__pyJSONText(row.frozen)}; only \`false\` exists in this version; refused`);
	if (opts.frozen !== void 0 && opts.frozen !== row.frozen) throw new __pyError(`pythscribe ffi: ${fn}: frozen-bit-mismatch: opts.frozen=${opts.frozen} but the module's exports row says ${row.frozen}; refused`);
	for (let k = 0; k < m.length; k++) __pySetAdd(out, m[k]);
	const nWrites = __pySetToArray(out).length;
	if (caller != null) {
		const c = [...caller];
		for (let i = 0; i < c.length; i++) __pySetAdd(out, c[i]);
	}
	return {
		readBack: out,
		frozen: row.frozen,
		nWrites
	};
}
var I64_MAX = 9223372036854775807n;
var I64_MIN = -9223372036854775808n;
var PythsBoundaryFault = class extends RangeError {
	constructor(message) {
		super(message);
		this.name = "RangeError";
	}
};
var PythsHeapExhausted = class extends PythsBoundaryFault {
	constructor() {
		super("");
		this.name = "MemoryError";
		this.wasmOvf = 4;
		this.detail = __OVF_CAUSES[4].detail;
	}
};
function __pyAlloc8(ex, size) {
	ex.__heap_ptr.value = ex.__heap_ptr.value + 7 & -8;
	return __pyAllocRaw(ex, size, true);
}
function __pyAllocRaw(ex, size, round8) {
	if (!(size >= 0 && size <= 4294967288)) throw new PythsHeapExhausted();
	if (round8) size += (8 - size % 8) % 8;
	return ex.__alloc(size) >>> 0;
}
var __REFUSAL_REASONS = {
	1: "complex-result",
	2: "output-int64-overflow",
	3: "output-unrepresentable",
	4: "uint64-out-of-range",
	5: "na-operation",
	6: "int-truediv-inexact",
	7: "np-int-zero-div",
	8: "np64-wrap",
	9: "np-f64-zero-div",
	10: "f32-zero-div",
	11: "np64-pow-overflow",
	12: "np64-shift-wrap",
	13: "np-unsafe-store",
	14: "agree-refuse"
};
var __OVF_CAUSES = {
	1: {
		name: "OverflowError",
		text: "integer result exceeds the i64 range of the WASM fast path; refused, nothing written back (compile with --target js for arbitrary precision)"
	},
	2: {
		name: "MemoryError",
		text: "",
		detail: "list repeat count out of range for the WASM fast path: the repeated list cannot be held in the kernel's 32-bit heap; refused, nothing written back (compile with --target js to run it on the JS runtime)"
	},
	3: {
		name: "OverflowError",
		text: "int true division `a / b` with an operand that is not an exact double (|x| > 2**53) needs the arbitrary-precision quotient; refused, nothing written back (compile with --target js for the correctly rounded quotient)"
	},
	4: {
		name: "MemoryError",
		text: "",
		detail: "a heap allocation of the WASM fast path cannot be held in the kernel's 32-bit linear memory (or memory.grow was refused); refused before anything was written, nothing written back (compile with --target js to run it on the JS runtime)"
	}
};
function __pyOvfError(code) {
	if (code === 4) return new PythsHeapExhausted();
	const c = __OVF_CAUSES[code];
	const o = new Error(c ? c.text : "the @wasm kernel set the overflow flag with an unknown cause code " + code + "; refused, nothing written back");
	o.name = c ? c.name : "OverflowError";
	o.wasmOvf = code;
	if (c && c.detail) o.detail = c.detail;
	return o;
}
function settleCall(ex, marshal, callFn, writeBack, fallback) {
	if (ex.__ovf) ex.__ovf.value = 0;
	if (ex.__err_code) ex.__err_code.value = 0;
	if (ex.__err_msg) ex.__err_msg.value = 0;
	if (ex.__refuse) ex.__refuse.value = 0;
	let args;
	try {
		args = marshal();
	} catch (e0) {
		let e = e0;
		if (!(e0 instanceof PythsBoundaryFault) && ex.__ovf && ex.__ovf.value === 4) {
			ex.__ovf.value = 0;
			e = new PythsHeapExhausted();
		}
		if (e instanceof PythsBoundaryFault && fallback) return fallback();
		throw e;
	}
	let raw;
	try {
		raw = callFn(args);
	} catch (e) {
		if (e instanceof WebAssembly.RuntimeError) {
			if (ex.__refuse && ex.__refuse.value) {
				const code = ex.__refuse.value;
				ex.__refuse.value = 0;
				if (ex.__err_code) ex.__err_code.value = 0;
				if (ex.__ovf) ex.__ovf.value = 0;
				const reason = __REFUSAL_REASONS[code] || "unknown-reason-" + code;
				const rf = /* @__PURE__ */ new Error("the @wasm kernel refused to compute this value (" + reason + ", refusal code " + code + "): CPython returns a value the WASM lowering cannot represent exactly; refused, never rerouted to the JS twin");
				rf.name = "PythscribeRefused";
				rf.refuseCode = code;
				rf.refuseReason = reason;
				throw rf;
			}
			const heapExhausted = ex.__ovf && ex.__ovf.value === 4;
			if (heapExhausted) ex.__ovf.value = 0;
			if (fallback) return fallback();
			if (heapExhausted) throw new PythsHeapExhausted();
			const r = /* @__PURE__ */ new Error("the @wasm kernel trapped (" + e.message + "); refused, nothing written back (no JS re-run on this path)");
			r.name = "WasmTrap";
			r.cause = e;
			throw r;
		}
		throw e;
	}
	if (ex.__ovf && ex.__ovf.value) {
		const ovf = ex.__ovf.value;
		ex.__ovf.value = 0;
		if (fallback) return fallback();
		throw __pyOvfError(ovf);
	}
	const status = ex.__err_code ? ex.__err_code.value : 0;
	writeBack();
	if (status !== 0) __check_err(ex);
	return raw;
}
var __pyStrEncoder = new TextEncoder();
var __pyStrDecoder = new TextDecoder("utf-8", {
	fatal: true,
	ignoreBOM: true
});
function __pyStrWellFormed(s) {
	if (typeof s.isWellFormed === "function") return s.isWellFormed();
	for (let i = 0; i < s.length; i++) {
		const c = s.charCodeAt(i);
		if (c >= 55296 && c <= 56319) {
			const d = s.charCodeAt(i + 1);
			if (!(d >= 56320 && d <= 57343)) return false;
			i++;
		} else if (c >= 56320 && c <= 57343) return false;
	}
	return true;
}
function __pyStrInternal(msg) {
	const e = /* @__PURE__ */ new Error("pythscribe: " + msg);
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
/** The shim's #508 status decoder, called by settleCall step (4) (AFTER the write-back) when the
* kernel set `__err_code`: a plain Error named from the pinned code table (codes >= 100: the module's
* own CLOSED class row, #585, named as the class with its CPython MRO in `.pyMro`; a `live` row or a code the module does not
* carry -> "Exception" + `.code`), carrying the kernel's
* pooled `raise X("msg")` literal exactly as the npm glue's `__check_err` does (`Name: msg`), read
* bounded from linear memory (`__err_msg` -> `[len:i32][utf-8]`; any inconsistency -> no message). */
function __check_err(ex) {
	const code = ex.__err_code.value;
	ex.__err_code.value = 0;
	let msg = null;
	if (ex.__err_msg) {
		const mp = ex.__err_msg.value;
		ex.__err_msg.value = 0;
		const buf = ex.memory ? ex.memory.buffer : null;
		if (buf && mp > 0 && mp + 4 <= buf.byteLength) {
			const n = new DataView(buf).getInt32(mp, true);
			if (n >= 0 && mp + 4 + n <= buf.byteLength) try {
				msg = __pyStrDecoder.decode(new Uint8Array(buf, mp + 4, n));
			} catch (_) {}
		}
	}
	const tbl = __pyWMGet(__pyExcTables, ex);
	const own = tbl !== void 0 && code >= 100 ? tbl[code] : void 0;
	const row = own !== void 0 && !own.live ? own : void 0;
	const gen = row === void 0 ? __PY_GENERATED_RAISES[code] : void 0;
	if (gen && gen[1] !== null) msg = gen[1];
	const name = row !== void 0 ? row.name : gen ? gen[0] : ERROR_NAMES[code] || "Exception";
	const head = row === void 0 && !gen && code >= 100 ? `${name} (custom exception, code ${code})` : name;
	const e = new Error(msg !== null ? `${head}: ${msg}` : head);
	e.name = name;
	e.code = code;
	if (row !== void 0) e.pyMro = row.mro;
	throw e;
}
/** Exact i64 ingress or a loud refusal -- never a silent round/wrap (review r1/B2):
* a Number must be a SAFE integer (|v| <= 2**53-1; anything larger has already lost
* precision before it reached us), a BigInt must lie within signed i64. A range refusal is a
* `PythsBoundaryFault` (a RangeError): settleCall step (0) re-throws it (no twin on this path). */
function toI64(v, where) {
	if (typeof v === "bigint") {
		if (v > I64_MAX || v < I64_MIN) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: ${v}n is outside the i64 range`);
		return v;
	}
	if (typeof v === "number") {
		if (!__pyNumIsSafe(v)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: ${v} is not a safe integer (|v| <= 2**53-1); pass a BigInt for larger ints`);
		return __pyBigInt(v);
	}
	__pyListRefused = v;
	throw new __pyTypeError(`pythscribe ffi: ${where}: expected an int, got ${typeof v}`);
}
function fromI64(v) {
	return v >= SAFE_MIN && v <= SAFE_MAX ? Number(v) : v;
}
/** Read an i64 list back EXACTLY (review r1/B1): Int32Array when every element fits int32
* (the image fast path), otherwise a plain Array of Numbers (safe range) / BigInts. */
function readI64List(buffer, byteOffset, n) {
	const words = new Int32Array(buffer, byteOffset, n * 2);
	let fits = true;
	for (let k = 0, j = 0; k < n; k++, j += 2) if (words[j + 1] !== words[j] >> 31) {
		fits = false;
		break;
	}
	if (fits) {
		const out = new Int32Array(n);
		for (let k = 0, j = 0; k < n; k++, j += 2) out[k] = words[j];
		return out;
	}
	const big = new BigInt64Array(buffer, byteOffset, n);
	const out = new Array(n);
	for (let k = 0; k < n; k++) out[k] = fromI64(big[k]);
	return out;
}
/** #521 (R-A3-7): mirror a read-back list INTO the caller's own list, in place, so the caller sees
* the kernel's mutation exactly as CPython's aliasing shows it -- also when the kernel then raised
* (settleCall writes back THEN raises). Exact only: a plain Array takes every value (Number/BigInt,
* a real boolean for list[bool]); a TypedArray is written only when its element type holds the
* values exactly (the read-back in `outs` stays the authoritative exact result otherwise). */
function writeListInPlace(a, vals, t) {
	const n = vals.length;
	if (Array.isArray(a)) {
		if (t === "list[bool]") for (let k = 0; k < n; k++) a[k] = vals[k] !== 0;
		else for (let k = 0; k < n; k++) a[k] = vals[k];
		return false;
	}
	if (a instanceof BigInt64Array) {
		for (let k = 0; k < n; k++) a[k] = BigInt(vals[k]);
		return true;
	}
	if (a instanceof Float64Array || a instanceof Int32Array && vals instanceof Int32Array) {
		a.set(vals);
		return true;
	}
	return false;
}
var __gOverlap = (a, b) => a === b || ArrayBuffer.isView(a) && ArrayBuffer.isView(b) && a.buffer === b.buffer && a.byteOffset < b.byteOffset + b.byteLength && b.byteOffset < a.byteOffset + a.byteLength;
var __gAliased = (xs) => {
	for (let i = 0; i < xs.length; i++) for (let j = i + 1; j < xs.length; j++) if (__gOverlap(xs[i], xs[j])) return true;
	return false;
};
var __gMapNew = () => new __pyWM();
var __gMapGet = __pyWMGet;
var __gMapSet = __pyWMSet;
var __gSortIx = (p, n, kg, kl) => {
	const le = (x, y) => kg[x] < kg[y] || kg[x] === kg[y] && kl[x] <= kl[y];
	let rs = [0], nr = 1, src = p, dst = [];
	for (let k = 1; k < n; k++) if (!le(p[k - 1], p[k])) rs[nr++] = k;
	rs[nr] = n;
	while (nr > 1) {
		const ns = [];
		let m = 0;
		for (let q = 0; q < nr; q += 2) {
			const s = rs[q], mid = rs[q + 1], end = q + 2 <= nr ? rs[q + 2] : mid;
			ns[m++] = s;
			let i = s, j = mid, k = s;
			while (k < end) if (j >= end || i < mid && le(src[i], src[j])) dst[k++] = src[i++];
			else dst[k++] = src[j++];
		}
		ns[m] = n;
		rs = ns;
		nr = m;
		const t = src;
		src = dst;
		dst = t;
	}
	return src;
};
var __gArrShare = (a, ea, b, eb) => {
	if (a === b) return true;
	if (eb.length < ea.length) {
		const t = ea;
		ea = eb;
		eb = t;
	}
	const na = ea.length, nb = eb.length;
	if (na === 3 && nb === 3) return ea[0] === eb[0] && ea[1] < eb[2] && eb[1] < ea[2] && ea[1] < ea[2] && eb[1] < eb[2];
	const m = __gMapNew(), hl = [], hh = [], ga = [];
	let last = null, g, nh = 0;
	for (let i = 0, v = 0; i < na; i += 3, v++) {
		const lo = ea[i + 1], hi = ea[i + 2];
		if (lo >= hi) {
			ga[v] = -1;
			continue;
		}
		if (ea[i] !== last) {
			last = ea[i];
			g = __gMapGet(m, last);
			if (g === void 0) {
				g = nh++;
				__gMapSet(m, last, g);
				hl[g] = lo;
				hh[g] = hi;
			}
		}
		ga[v] = g;
		if (lo < hl[g]) hl[g] = lo;
		if (hi > hh[g]) hh[g] = hi;
	}
	const kg = [], kl = [], kh = [], ks = [], hot = [];
	let n = 0;
	last = null;
	g = void 0;
	for (let j = 0; j < nb; j += 3) {
		const lo = eb[j + 1], hi = eb[j + 2];
		if (lo >= hi) continue;
		if (eb[j] !== last) {
			last = eb[j];
			g = __gMapGet(m, last);
		}
		if (g !== void 0 && lo < hh[g] && hl[g] < hi) {
			kg[n] = g;
			kl[n] = lo;
			kh[n] = hi;
			ks[n] = 1;
			n++;
			hot[g] = true;
		}
	}
	if (n === 0) return false;
	for (let i = 0, v = 0; i < na; i += 3, v++) {
		const q = ga[v];
		if (q >= 0 && hot[q] === true) {
			kg[n] = q;
			kl[n] = ea[i + 1];
			kh[n] = ea[i + 2];
			ks[n] = 0;
			n++;
		}
	}
	const p = [];
	for (let k = 0; k < n; k++) p[k] = k;
	const o = __gSortIx(p, n, kg, kl);
	let cg = -1, ma = -1, mb = -1;
	for (let k = 0; k < n; k++) {
		const r = o[k];
		if (kg[r] !== cg) {
			cg = kg[r];
			ma = -1;
			mb = -1;
		}
		if (ks[r] === 0) {
			if (kl[r] < mb) return true;
			if (kh[r] > ma) ma = kh[r];
		} else {
			if (kl[r] < ma) return true;
			if (kh[r] > mb) mb = kh[r];
		}
	}
	return false;
};
var __gShareFault = (f, p, q) => {
	const e = new PythsBoundaryFault("ValueError: args-share-storage: arguments `" + p + "` and `" + q + "` of " + f + "() share storage and the kernel writes one of them (one object in CPython, two independent copies on the WASM fast path); refused before the call, nothing written");
	e.key = e.finding = "args-share-storage";
	return e;
};
var __pyExt = (ext, v, b, len) => {
	const o = __pyTAByteOffset(v), k = ext.length;
	if (k > 0 && ext[k - 1] === o && ext[k - 3] === b) ext[k - 1] = o + len;
	else if (len > 0) {
		ext[k] = b;
		ext[k + 1] = o;
		ext[k + 2] = o + len;
	}
};
function isArgRecord(x) {
	return x !== null && typeof x === "object" && !__pyArrIsArray(x) && !__pyIsView(x) && __pyNumIsInt(x.n) && x.n >= 0;
}
/** `f(r.a0, ..., r.a{n-1})`, every argument read from its record field at the call. Up to 16 arguments the call is
* spelled out; past 16, `f` is bound one argument at a time (a bound function's arguments are tagged values, so the
* bits survive) and called with none. */
function callRecord(f, r) {
	if (!isArgRecord(r)) throw new __pyTypeError("pythscribe ffi: callRecord: expected an argument record { n, a0, a1, ... }");
	switch (r.n) {
		case 0: return f();
		case 1: return f(r.a0);
		case 2: return f(r.a0, r.a1);
		case 3: return f(r.a0, r.a1, r.a2);
		case 4: return f(r.a0, r.a1, r.a2, r.a3);
		case 5: return f(r.a0, r.a1, r.a2, r.a3, r.a4);
		case 6: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5);
		case 7: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6);
		case 8: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7);
		case 9: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8);
		case 10: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9);
		case 11: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10);
		case 12: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11);
		case 13: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12);
		case 14: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13);
		case 15: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13, r.a14);
		case 16: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13, r.a14, r.a15);
		default: {
			let g = f;
			for (let i = 0; i < r.n; i++) g = __pyBind(g, void 0, r["a" + i]);
			return g();
		}
	}
}
function __pyI64ListIn(v, a, n, mk, pre) {
	let k = 0, x;
	let y0, y1, y2, y3, y4, y5, y6, y7;
	for (; k + 8 <= n; k += 8) {
		x = a[k];
		if (typeof x === "boolean") return ~k;
		y0 = toI64(x, `${pre}[${k}]`);
		v[k] = y0;
		x = a[k + 1];
		if (typeof x === "boolean") return ~(k + 1);
		y1 = toI64(x, `${pre}[${k + 1}]`);
		v[k + 1] = y1;
		x = a[k + 2];
		if (typeof x === "boolean") return ~(k + 2);
		y2 = toI64(x, `${pre}[${k + 2}]`);
		v[k + 2] = y2;
		x = a[k + 3];
		if (typeof x === "boolean") return ~(k + 3);
		y3 = toI64(x, `${pre}[${k + 3}]`);
		v[k + 3] = y3;
		x = a[k + 4];
		if (typeof x === "boolean") return ~(k + 4);
		y4 = toI64(x, `${pre}[${k + 4}]`);
		v[k + 4] = y4;
		x = a[k + 5];
		if (typeof x === "boolean") return ~(k + 5);
		y5 = toI64(x, `${pre}[${k + 5}]`);
		v[k + 5] = y5;
		x = a[k + 6];
		if (typeof x === "boolean") return ~(k + 6);
		y6 = toI64(x, `${pre}[${k + 6}]`);
		v[k + 6] = y6;
		x = a[k + 7];
		if (typeof x === "boolean") return ~(k + 7);
		y7 = toI64(x, `${pre}[${k + 7}]`);
		v[k + 7] = y7;
		if (v[k + 7] === void 0) {
			v = mk();
			v[k] = y0;
			v[k + 1] = y1;
			v[k + 2] = y2;
			v[k + 3] = y3;
			v[k + 4] = y4;
			v[k + 5] = y5;
			v[k + 6] = y6;
			v[k + 7] = y7;
		}
	}
	for (; k < n; k++) {
		x = a[k];
		if (typeof x === "boolean") return ~k;
		y0 = toI64(x, `${pre}[${k}]`);
		if (__pyTALength(v) === 0) v = mk();
		v[k] = y0;
	}
	return n;
}
var __pyListRefused;
function __pyListBad(x, k) {
	__pyListRefused = x;
	return ~k;
}
function __pyBoolListIn(v, a, n, mk) {
	let k = 0, x;
	let y0, y1, y2, y3, y4, y5, y6, y7;
	for (; k + 8 <= n; k += 8) {
		x = a[k];
		if (typeof x !== "boolean") return __pyListBad(x, k);
		y0 = x ? 1 : 0;
		v[k] = y0;
		x = a[k + 1];
		if (typeof x !== "boolean") return __pyListBad(x, k + 1);
		y1 = x ? 1 : 0;
		v[k + 1] = y1;
		x = a[k + 2];
		if (typeof x !== "boolean") return __pyListBad(x, k + 2);
		y2 = x ? 1 : 0;
		v[k + 2] = y2;
		x = a[k + 3];
		if (typeof x !== "boolean") return __pyListBad(x, k + 3);
		y3 = x ? 1 : 0;
		v[k + 3] = y3;
		x = a[k + 4];
		if (typeof x !== "boolean") return __pyListBad(x, k + 4);
		y4 = x ? 1 : 0;
		v[k + 4] = y4;
		x = a[k + 5];
		if (typeof x !== "boolean") return __pyListBad(x, k + 5);
		y5 = x ? 1 : 0;
		v[k + 5] = y5;
		x = a[k + 6];
		if (typeof x !== "boolean") return __pyListBad(x, k + 6);
		y6 = x ? 1 : 0;
		v[k + 6] = y6;
		x = a[k + 7];
		if (typeof x !== "boolean") return __pyListBad(x, k + 7);
		y7 = x ? 1 : 0;
		v[k + 7] = y7;
		if (v[k + 7] === void 0) {
			v = mk();
			v[k] = y0;
			v[k + 1] = y1;
			v[k + 2] = y2;
			v[k + 3] = y3;
			v[k + 4] = y4;
			v[k + 5] = y5;
			v[k + 6] = y6;
			v[k + 7] = y7;
		}
	}
	for (; k < n; k++) {
		x = a[k];
		if (typeof x !== "boolean") return __pyListBad(x, k);
		if (__pyTALength(v) === 0) v = mk();
		v[k] = x ? 1 : 0;
	}
	return n;
}
/** nanprop r7: THE argument record of `call`, read ONCE from the caller's arguments (an Array, or an argument record
* `{ n, a0, ... }` such as `decodeArgs` returns): `n` and each slot are read exactly once, into a fresh OBJECT record
* (never a JS number Array, which loses NaN bits; never re-read from the caller). The count is checked against the
* kernel's arity BEFORE any slot is read (a record claiming n = 1e9 is refused, never walked). */
function snapshotArgs(argsIn, fn, want) {
	const isArr = __pyArrIsArray(argsIn);
	const n = isArr ? argsIn.length : argsIn !== null && typeof argsIn === "object" && !__pyIsView(argsIn) ? argsIn.n : void 0;
	if (!isArr && (!__pyNumIsInt(n) || n < 0)) throw new __pyTypeError(`pythscribe ffi: ${fn}: the arguments must be an Array or an argument record { n, a0, a1, ... }`);
	if (n !== want) throw new __pyError(`pythscribe ffi: ${fn} takes ${want} params, got ${n} args`);
	const rec = { n };
	if (isArr) for (let i = 0; i < n; i++) rec[__pyAKey(i)] = argsIn[i];
	else for (let i = 0; i < n; i++) rec[__pyAKey(i)] = argsIn[__pyAKey(i)];
	return rec;
}
var __PY_AKEYS = Array.from({ length: 64 }, (_, i) => "a" + i);
var __pyAKey = (i) => i < 64 ? __PY_AKEYS[i] : "a" + i;
function __pyExactFail(fn, i, what, k) {
	throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}${k === void 0 ? "" : `[${k}]`}: expected exactly ${what} (a repr mismatch is refused, never coerced)`);
}
function __pyLayBlock(st, i, bytes, list, n, d, ndim, nrows, ncols) {
	const ex = st.ex;
	const hp = __pyGGet(ex.__heap_ptr) >>> 0;
	const at = st.layEnd > hp ? st.layEnd : hp;
	const p = at + (8 - at % 8) % 8;
	const size = bytes + (8 - bytes % 8) % 8;
	if (!(p + size <= 4294967288)) throw new PythsHeapExhausted();
	st.layEnd = p + size;
	__pyGSet(ex.__heap_ptr, st.layEnd | 0);
	const b = {
		i,
		p,
		bytes,
		stage: st.layEnd <= __pyBufLength(__pyMemBuffer0(st.mem)) ? null : new __pyAB(bytes),
		list,
		n,
		d,
		ndim,
		nrows,
		ncols
	};
	__pyPush(st.blocks, b);
	st.ptrs[i] = p;
	return b;
}
function __pyListView(st, b, Ctor, len) {
	return b.stage === null ? new Ctor(__pyMemBuffer0(st.mem), b.p + 8, len) : new Ctor(b.stage, 8, len);
}
function __pyListCopy(st, t, src, n, b) {
	if (t === "list[int]" && __pyGenuine(src, __pyI32)) {
		const v = __pyListView(st, b, __pyI32, n * 2);
		for (let k = 0, j = 0; k < n; k++, j += 2) {
			const x = src[k];
			v[j] = x;
			v[j + 1] = x >> 31;
		}
	} else __pyTASet(__pyListView(st, b, __PY_ELEM_CTOR[t], n), src);
}
function __pyElemAlias(st, i, k, x) {
	if (typeof x === "object" && x !== null) {
		const w = __pyDeepAlias(st.ex, st.bufs, __pyMemBuffer0(st.mem), x, `${st.fn} param ${i}[${k}]`, false);
		if (w !== null) throw __pyAliasRefusal(w);
	}
}
function __pyWalk(st, i, t, a, n, mk) {
	const fn = st.fn, bufs = st.bufs;
	if (t === "list[int]") {
		let r;
		__pyListRefused = void 0;
		try {
			r = __pyI64ListIn(mk(), a, n, mk, `${fn} param ${i}`);
		} catch (e) {
			const bad = __pyListRefused;
			__pyListRefused = void 0;
			if (bufs !== void 0 && e instanceof __pyTypeError) {
				const m = __pyReExec(/\[(\d+)\]: expected an int/, e.message);
				if (m !== null) __pyElemAlias(st, i, __pyNumber(m[1]), bad);
			}
			throw e;
		}
		if (r < 0) __pyExactFail(fn, i, "an int (number|bigint)", ~r);
	} else if (t === "list[float]") {
		const outer = __pyF64Redo;
		__pyF64Redo = mk;
		let r;
		try {
			r = __pyF64ListIn(mk(), a);
		} finally {
			__pyF64Redo = outer;
		}
		const bad = __pyF64Refused;
		__pyF64Refused = void 0;
		if (r < 0 && bufs !== void 0) __pyElemAlias(st, i, ~r, bad);
		if (__pyLen(a) !== n) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n} -> ${__pyLen(a)}); refused, never written past its buffer`);
		if (r < 0) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}[${~r}]: expected exactly a float (a number or a float box), got ${__pyKind(bad)} (a repr mismatch is refused, never coerced, and none of its hooks is called)`);
	} else {
		__pyListRefused = void 0;
		const r = __pyBoolListIn(mk(), a, n, mk);
		const bad = __pyListRefused;
		__pyListRefused = void 0;
		if (r < 0 && bufs !== void 0) __pyElemAlias(st, i, ~r, bad);
		if (r < 0) __pyExactFail(fn, i, "a bool", ~r);
	}
}
function __pyListTurn(st, i) {
	const fn = st.fn;
	const a = st.args[__pyAKey(i)];
	if (__pyIsTA(a) && __pyDetached(a)) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's buffer is detached (its storage is gone: a memory growth or a transfer); refused, never read as empty`);
	const n0 = __pyLen(a);
	const t = st.paramTypes[i];
	const b = __pyLayBlock(st, i, 8 + n0 * ELEM_BYTES[t], true, n0, null, 0, 0, 0);
	const n = __pyLen(a);
	if (n !== n0) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n0} -> ${n}); refused, never written past its buffer`);
	if (__pyWhole(t, a)) __pyListCopy(st, t, a, n, b);
	else {
		const Ctor = __PY_ELEM_CTOR[t];
		__pyWalk(st, i, t, a, n, () => __pyListView(st, b, Ctor, n));
	}
	if (__pyLen(a) !== n) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n} -> ${__pyLen(a)}); refused, never written past its buffer`);
}
function __pyScanAll(st, arraySpecs, nArgs) {
	const live = __pyMemBuffer(st.mem);
	for (let i = 0; i < nArgs; i++) {
		const spec = arraySpecs[i];
		const w = __pyDeepAlias(st.ex, st.bufs, live, st.args[__pyAKey(i)], `${st.fn} param ${i}`, spec !== void 0 && spec.ndim === 2);
		if (w !== null) return w;
	}
	return null;
}
var __pyWAGlobal = WebAssembly.Global;
var __pyGlobalProto = WebAssembly.Global.prototype;
function __pySettleTarget(ex, stx) {
	const d = __pyGOPD(__pyGlobalProto, "value");
	if (d !== void 0 && d.get === __pyGlobalValue.get && d.set === __pyGlobalValue.set) return ex;
	const s = stx();
	const t = __pyWMGet(__pyExcTables, ex);
	if (t !== void 0) __pyWMSet(__pyExcTables, s, t);
	return s;
}
var __pyWAMemory = WebAssembly.Memory;
var __pyIsFrozen = Object.isFrozen;
var __pyRecords = new __pyWM();
function __pyGlobalCell(g) {
	return {
		get value() {
			return __pyGGet(g);
		},
		set value(v) {
			__pyGSet(g, v);
		}
	};
}
function __pyStatusOf(ex, mem) {
	const frozen = __pyIsFrozen(ex);
	if (frozen) {
		const r = __pyWMGet(__pyRecords, ex);
		if (r !== void 0) return r;
	}
	const s = { memory: mem instanceof __pyWAMemory ? { get buffer() {
		return __pyMemBuffer0(mem);
	} } : mem };
	const ks = __pyOwnKeys(ex);
	for (let q = 0; q < ks.length; q++) {
		const k = ks[q];
		if (k === "memory") continue;
		const g = ex[k];
		__pyDefine(s, k, {
			value: g instanceof __pyWAGlobal ? __pyGlobalCell(g) : g,
			writable: true,
			enumerable: true,
			configurable: true
		});
	}
	if (frozen) __pyWMSet(__pyRecords, ex, s);
	return s;
}
/** Call `fn` on an instantiated kernel.
*   paramTypes: the kernel's annotations in order, e.g. ["list[int]","int","int","int","list[int]"]
*               or, for M2c typed arrays, ["Array[uint8, 2]","int","int","int","Array[uint8, 2]"]
*   args:       matching JS values -- int: number|bigint, float: number, bool: boolean,
*               list[int]: Int32Array | BigInt64Array | number[]; list[float]: Float64Array | number[];
*               Array[dtype]: the dtype's TypedArray (uint8->Uint8Array, int32->Int32Array,
*               int64->BigInt64Array, float32->Float32Array, float64->Float64Array);
*               Array[dtype, 2]: an Array of `nrows` such TypedArray rows (rectangular)
*   opts.readBack: indices of list/array params to read back from memory after the call (the `out`
*               buffers), UNIONED with the module's `exports` row (spine 2.7a; omitted = the row);
*               a read-back list is also mirrored into the caller's list in place, and an
*               array out-param is written back into the SAME TypedArray(s) in place
*   opts.returnType: "int" | "float" | "bool" | "None" | "str" | "str | None" (default "int"; A.4: a str
*               return is read STRICTLY from its `[u32 len][bytes]` record, `0` = None)
*   opts.frozen: the `frozen` column of the module's `exports` row -- a constant `false` since #493b
*               Mb1a deleted the frozen arm (TO-B6); anything else is refused. Every export's scalars
*               and list elements must be EXACTLY their repr (A4/E.8): a `bool` param takes a JS
*               boolean, an `int` param a number|bigint (never a boolean), a `float` param and a
*               plain-Array `list[float]` element any number or the runtime's own float box (W1 r9:
*               `__pyF64Box`, no user hook called; #580), a list[bool] element a boolean, a list[int] element
*               never a boolean -- else a loud TypeError (no twin on this path). The E.16 range
*               refusal (`toI64`) applies to every export.
* Returns { value, outs: {index: TypedArray}, heapBytes }. The status is settled by the ONE
* `settleCall` (R-A3-7): a trap or an i64 overflow is refused with nothing written back; a
* Python-level raise writes the read-back lists back THEN throws -- never a JS re-run. */
function call(kernel, fn, paramTypes, argsIn, opts = {}) {
	const ex = kernel.exports;
	const f = ex[fn];
	if (typeof f !== "function") throw new __pyError(`pythscribe ffi: wasm exports no function named ${fn}`);
	const args = snapshotArgs(argsIn, fn, paramTypes.length);
	const nArgs = args.n;
	const arg = (i) => args[__pyAKey(i)];
	const lanes = effectiveReadBack(kernel, fn, paramTypes, opts);
	const readBack = __pySetToArray(lanes.readBack);
	const listIdx = [];
	const arraySpecs = [];
	let nArrays = 0;
	for (let i = 0; i < paramTypes.length; i++) {
		const t = paramTypes[i];
		if (t in ELEM_BYTES) {
			__pyPush(listIdx, i);
			continue;
		}
		const spec = arrayParamSpec(t);
		if (spec) {
			arraySpecs[i] = spec;
			nArrays++;
			continue;
		}
		if (!__pySetHas(SCALAR_PARAMS, t)) throw new __pyError(`pythscribe ffi: unsupported param type ${t} (param ${i} of ${fn})`);
	}
	for (let q = 0; q < readBack.length; q++) {
		const i = readBack[q];
		if (!(paramTypes[i] in ELEM_BYTES) && arraySpecs[i] === void 0) throw new __pyError(`pythscribe ffi: readBack index ${i} is not a list or array param`);
	}
	const rt = opts.returnType ?? "int";
	if (!__pySetHas(SCALAR_RETURNS, rt)) {
		const kinds = __pySetToArray(SCALAR_RETURNS);
		let text = "";
		for (let q = 0; q < kinds.length; q++) text += (q === 0 ? "" : ", ") + kinds[q];
		throw new __pyError(`pythscribe ffi: ${fn}: unsupported return type ${rt} (the shim returns ${text}); refused, never decoded as undefined`);
	}
	const frozen = lanes.frozen ?? false;
	if (frozen !== false) throw new __pyError(`pythscribe ffi: ${fn}: the descriptor's frozen bit is ${__pyJSONText(frozen)}; only \`false\` exists in this version; refused`);
	const mem = ex.memory;
	const bufs = mem ? __pyInstBufs(mem) : void 0;
	const live0 = bufs !== void 0 ? __pyMemBuffer0(mem) : void 0;
	if (bufs !== void 0) for (let i = 0; i < nArgs; i++) {
		const v = arg(i);
		if (typeof v === "object" && v !== null && !__pyIsArray(v) && __pyAliasDatum(ex, bufs, live0, v)) throw __pyAliasRefusal(`${fn} param ${i}`);
	}
	if (listIdx.length > 1) {
		const xs = [];
		for (let q = 0; q < listIdx.length; q++) __pyPush(xs, arg(listIdx[q]));
		if (__gAliased(xs)) throw new __pyTypeError(`pythscribe ffi: ${fn}: list arguments alias one object (one object in CPython, two independent buffers on the WASM fast path; refused, never marshalled apart)`);
	}
	let ext = null, inW = null;
	const nw = lanes.nWrites ?? readBack.length;
	if (nArrays > 1 && nw > 0) {
		ext = [];
		inW = [];
		for (let q = 0; q < nw; q++) inW[readBack[q]] = true;
	}
	const exactOr = (ok, i, what, k) => {
		if (!ok) __pyExactFail(fn, i, what, k);
	};
	const hasStr = paramTypes.includes("str");
	if ((listIdx.length || nArrays || hasStr) && (typeof ex.__alloc !== "function" || !ex.__heap_ptr)) throw new __pyError(`pythscribe ffi: ${fn} has list/array/str params but the wasm exports no __alloc/__heap_ptr`);
	const sp = ex.__heap_ptr ? __pyGGet(ex.__heap_ptr) : 0;
	let stx0 = null;
	const stx = () => stx0 === null ? stx0 = __pyStatusOf(ex, mem) : stx0;
	const ptrs = [];
	const outs = {};
	const st = {
		ex,
		mem,
		fn,
		paramTypes,
		args,
		bufs,
		ptrs,
		blocks: [],
		layEnd: 0
	};
	const marshal = () => {
		const callArgs = { n: nArgs };
		const strs = [];
		const blocks = st.blocks;
		st.layEnd = sp >>> 0;
		try {
			for (let i = 0; i < paramTypes.length; i++) {
				const spec = arraySpecs[i];
				if (spec) {
					const d = __PY_DT[spec.dtype];
					arrayToWasm(ex, bufs, __pyMemBuffer0(mem), arg(i), spec.dtype, spec.ndim, `${fn} param ${i}`, (nrows, ncols) => {
						const n = spec.ndim === 1 ? nrows : nrows * ncols;
						const b = __pyLayBlock(st, i, 16 + n * d.esize, false, 0, d, spec.ndim, nrows, ncols);
						return (Ctor, len) => b.stage === null ? new Ctor(__pyMemBuffer0(mem), b.p + 16, len) : new Ctor(b.stage, 16, len);
					}, ext === null ? null : ext[i] = []);
				} else if (paramTypes[i] in ELEM_BYTES) __pyListTurn(st, i);
			}
			for (let i = 0; i < nArgs; i++) {
				const t = paramTypes[i];
				if (t in ELEM_BYTES || arraySpecs[i] !== void 0) {
					callArgs[__pyAKey(i)] = ptrs[i];
					continue;
				}
				const x = arg(i);
				if (t === "int") {
					exactOr(typeof x !== "boolean", i, "an int (number|bigint)");
					callArgs[__pyAKey(i)] = toI64(x, `${fn} param ${i}`);
				} else if (t === "float") {
					exactOr(typeof x === "number", i, "a float (a number)");
					callArgs[__pyAKey(i)] = x;
				} else if (t === "str") __pyPush(strs, i);
				else {
					exactOr(typeof x === "boolean", i, "a bool");
					callArgs[__pyAKey(i)] = x ? 1 : 0;
				}
			}
		} catch (e) {
			if (bufs !== void 0 && !(e instanceof PythsBoundaryFault && e.key === ALIAS_KEY)) {
				const w = __pyScanAll(st, arraySpecs, nArgs);
				if (w !== null) throw __pyAliasRefusal(w);
			}
			throw e;
		}
		if (ext !== null) {
			for (let i = 0; i < arraySpecs.length; i++) for (let j = i + 1; j < arraySpecs.length; j++) if (ext[i] !== void 0 && ext[j] !== void 0 && (inW[i] || inW[j]) && __gArrShare(arg(i), ext[i], arg(j), ext[j])) throw __gShareFault(fn, `param ${i}`, `param ${j}`);
		}
		if (blocks.length !== 0) {
			const hp = __pyGGet(ex.__heap_ptr) >>> 0;
			let moved = false;
			for (let j = 0; j < blocks.length; j++) {
				const b = blocks[j];
				let p;
				if (b.p !== -1) {
					__pyGSet(ex.__heap_ptr, b.p | 0);
					p = __pyAllocRaw(ex, b.bytes, true);
				} else p = __pyAlloc8(stx(), b.bytes);
				if (p !== b.p) {
					moved = true;
					for (let q = j; q < blocks.length; q++) {
						const c = blocks[q];
						if (c.stage === null) {
							c.stage = new __pyAB(c.bytes);
							__pyTASet(new __pyU8(c.stage), new __pyU8(__pyMemBuffer0(mem), c.p, c.bytes));
						}
						c.p = -1;
					}
				}
				if (b.list && (p + 8) % 8 !== 0) throw new __pyError(`pythscribe ffi: list ${b.i} of ${fn} landed at unaligned offset ${p}; the allocator layout changed`);
				if (b.p === -1) {
					ptrs[b.i] = p;
					callArgs[__pyAKey(b.i)] = p;
				}
				if (b.stage !== null) __pyTASet(new __pyU8(__pyMemBuffer0(mem), p, b.bytes), new __pyU8(b.stage, b.list ? 8 : 16, b.bytes - (b.list ? 8 : 16)), b.list ? 8 : 16);
				if (b.list) {
					const dv = new __pyDV(__pyMemBuffer0(mem));
					__pyDVSetI32(dv, p, b.n, true);
					__pyDVSetI32(dv, p + 4, b.n, true);
				} else __pyArrHead(ex, p, b.d, b.ndim, b.nrows, b.ncols);
			}
			if ((hp > st.layEnd || moved) && __pyGGet(ex.__heap_ptr) >>> 0 < hp) __pyGSet(ex.__heap_ptr, hp | 0);
		}
		for (let q = 0; q < strs.length; q++) {
			const i = strs[q];
			callArgs[__pyAKey(i)] = __pyStrToRecord(stx(), arg(i), `${fn} param ${i}`);
		}
		return callArgs;
	};
	const writeBack = () => {
		for (let q = 0; q < readBack.length; q++) {
			const i = readBack[q];
			if (arraySpecs[i]) continue;
			const n = __pyLen(arg(i));
			const hdrN = new DataView(ex.memory.buffer).getInt32(ptrs[i], true);
			if (hdrN !== n) {
				const e = /* @__PURE__ */ new Error(`pythscribe ffi: ${fn}: writeback-length-drift: list param ${i} was passed with ${n} element(s) but the module's list header now says ${hdrN} (a length-changing escape, e.g. an in-place append); refused, nothing written back`);
				e.finding = "writeback-length-drift";
				throw e;
			}
		}
		for (let q = 0; q < readBack.length; q++) {
			const i = readBack[q];
			const p = ptrs[i];
			if (arraySpecs[i]) continue;
			const n = __pyLen(arg(i));
			const t = paramTypes[i];
			if (t === "list[int]") outs[i] = readI64List(ex.memory.buffer, p + 8, n);
			else if (t === "list[float]") outs[i] = new Float64Array(ex.memory.buffer, p + 8, n).slice();
			else outs[i] = new Int32Array(ex.memory.buffer, p + 8, n).slice();
		}
		for (let q = 0; q < readBack.length; q++) {
			const i = readBack[q];
			const spec = arraySpecs[i];
			if (spec) {
				arrayWriteBack(ex, bufs, arg(i), ptrs[i], spec.dtype, spec.ndim, `${fn} param ${i}`);
				outs[i] = arg(i);
				continue;
			}
			writeListInPlace(arg(i), outs[i], paramTypes[i]);
		}
	};
	try {
		const raw = settleCall(__pySettleTarget(ex, stx), marshal, (a) => callRecord(f, a), writeBack);
		let value;
		if (rt === "int") value = typeof raw === "bigint" ? fromI64(raw) : raw;
		else if (rt === "float") value = Number(raw);
		else if (rt === "bool") value = Boolean(raw);
		else if (STR_RETURNS.has(rt)) value = __pyStrFromRecord(ex, raw, rt === "str | None");
		else if (LIST_RETURNS.has(rt)) value = readListReturn(ex, raw, rt, fn);
		else if (rt === "None") value = void 0;
		else throw new Error(`pythscribe ffi: ${fn}: the return decode has no arm for ${rt}; refused`);
		return {
			value,
			outs,
			heapBytes: bufs !== void 0 ? __pyBufLength(__pyMemBuffer0(mem)) : ex.memory.buffer.byteLength
		};
	} finally {
		if (ex.__heap_ptr) __pyGSet(ex.__heap_ptr, sp);
		if (bufs !== void 0) {
			const lb = __pyMemBuffer0(mem);
			if (lb !== live0) __pyWSAdd(bufs, lb);
		}
	}
}
/** E1: read a `list[int|float|bool]` RETURN record EXACTLY into a fresh plain Array: `list[int]`
* elements as Numbers (safe range) or BigInts (`fromI64`, never rounded), `list[float]` as Numbers,
* `list[bool]` as real booleans (an i32 slot other than 0/1 is refused, never coerced). A pointer that
* is not a record inside linear memory is refused. */
function readListReturn(ex, ptr, rt, fn) {
	const buf = ex.memory.buffer;
	if (typeof ptr !== "number" || !Number.isInteger(ptr) || ptr <= 0 || ptr + 8 > buf.byteLength) throw new Error(`pythscribe ffi: ${fn}: the ${rt} return ${String(ptr)} is not a list record in linear memory; refused`);
	const dv = new DataView(buf);
	const n = dv.getInt32(ptr, true);
	const w = ELEM_BYTES[rt];
	const base = ptr + 8;
	if (n < 0 || base + n * w > buf.byteLength) throw new Error(`pythscribe ffi: ${fn}: the ${rt} return record claims ${n} element(s) past the end of linear memory; refused`);
	const out = new Array(n);
	if (rt === "list[int]") for (let k = 0; k < n; k++) out[k] = fromI64(dv.getBigInt64(base + k * 8, true));
	else if (rt === "list[float]") for (let k = 0; k < n; k++) out[k] = dv.getFloat64(base + k * 8, true);
	else for (let k = 0; k < n; k++) {
		const x = dv.getInt32(base + k * 4, true);
		if (x !== 0 && x !== 1) throw new Error(`pythscribe ffi: ${fn}: list[bool] return element [${k}] is ${x}, not 0/1; refused`);
		out[k] = x === 1;
	}
	return out;
}
var RETURN_WIRE_TYPES = /* @__PURE__ */ new Set([
	"float",
	"int",
	"bool",
	"str",
	"None",
	"str | None",
	"int | None",
	"float | None",
	"bool | None",
	"list[int]",
	"list[float]",
	"list[bool]"
]);
/** The `int` wire (twin of `pythscribe.gradio._encode_scalar`'s `hex(v)`): `0x<lower-case hex>`, `-0x...` below 0. */
function intWire(b) {
	return b < 0n ? "-0x" + (-b).toString(16) : "0x" + b.toString(16);
}
function f64Hex(x) {
	const dv = /* @__PURE__ */ new DataView(/* @__PURE__ */ new ArrayBuffer(8));
	dv.setFloat64(0, x, true);
	let s = "";
	for (let i = 0; i < 8; i++) s += dv.getUint8(i).toString(16).padStart(2, "0");
	return s;
}
/** The `str` wire (twin of `pythscribe.gradio._str_wire`; CANONICAL, so a str has exactly one wire): the
* string itself when it is well-formed UTF-16, else the Array of its code points (`Array.from` walks a
* string by code point: a surrogate PAIR is one non-BMP code point, a LONE surrogate is its own entry). */
function strWire(s) {
	return __pyStrWellFormed(s) ? s : Array.from(s, (c) => c.codePointAt(0));
}
/** The DISPLAY-only `value` a frontend publishes beside the wire (never read back: the server decodes the
* wire): JSON-exact or null -- a bigint, undefined and a non-finite number become null, and a lone
* surrogate becomes U+FFFD, so the display value is valid UTF-8 for every framework's serializer. */
function displayReturn(raw) {
	if (Array.isArray(raw) || ArrayBuffer.isView(raw) && !(raw instanceof DataView)) return Array.from(raw, displayReturn);
	const x = raw instanceof Number ? raw.valueOf() : raw;
	if (typeof x === "bigint" || x === void 0 || typeof x === "number" && !Number.isFinite(x)) return null;
	if (typeof x === "string" && !__pyStrWellFormed(x)) return typeof x.toWellFormed === "function" ? x.toWellFormed() : x.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "�");
	return x;
}
function encodeScalar(t, raw, where) {
	const x = raw instanceof Number ? raw.valueOf() : raw;
	const bad = (what) => /* @__PURE__ */ new TypeError(`pythscribe ffi: ${where}: expected ${what}, got ${typeof x === "bigint" ? x + "n" : JSON.stringify(x) ?? String(x)} (${typeof x}); refused, never converted`);
	if (t === "float") {
		if (typeof x !== "number") throw bad("a float (a number)");
		return f64Hex(x);
	}
	if (t === "int") {
		if (typeof x !== "bigint" && (typeof x !== "number" || !Number.isSafeInteger(x))) throw bad("an int (a safe-integer number or a bigint)");
		return intWire(BigInt(x));
	}
	if (t === "bool") {
		if (typeof x !== "boolean") throw bad("a bool (a boolean)");
		return x;
	}
	if (t === "str") {
		if (typeof x !== "string") throw bad("a str (a string)");
		return strWire(x);
	}
	throw new TypeError(`pythscribe ffi: ${where}: no wire encoding for ${t}`);
}
function encodeReturn(rt, raw) {
	if (!RETURN_WIRE_TYPES.has(rt)) throw new TypeError(`pythscribe ffi: encodeReturn: ${rt} is not a crossed return type (${[...RETURN_WIRE_TYPES].join(", ")})`);
	if (rt === "None") {
		if (raw !== void 0 && raw !== null) throw new TypeError(`pythscribe ffi: return: expected None (undefined/null), got ${typeof raw}; refused`);
		return null;
	}
	if (rt.endsWith(" | None")) return raw === void 0 || raw === null ? null : encodeScalar(rt.slice(0, -7), raw, "return");
	if (rt.startsWith("list[")) {
		if (!Array.isArray(raw) && !(ArrayBuffer.isView(raw) && !(raw instanceof DataView))) throw new TypeError(`pythscribe ffi: return: expected ${rt} (an array), got ${typeof raw}; refused`);
		const t = rt.slice(5, -1);
		return Array.from(raw, (x, k) => encodeScalar(t, x, `return[${k}]`));
	}
	return encodeScalar(rt, raw, "return");
}
var INT_WIRE = /^(?:0x(?:0|[1-9a-f][0-9a-f]*)|-0x[1-9a-f][0-9a-f]*)$/;
var F64_WIRE = /^[0-9a-f]{16}$/;
function argError(where, what, w) {
	return /* @__PURE__ */ new TypeError(`pythscribe ffi: ${where}: ${what}, got ${JSON.stringify(w) ?? String(w)}; refused`);
}
function decodeScalarArg(t, w, where) {
	if (t === "int") {
		if (typeof w !== "string" || !INT_WIRE.test(w)) throw argError(where, "an int wire is a canonical signed hex string (0x...)", w);
		const b = w[0] === "-" ? -BigInt(w.slice(1)) : BigInt(w);
		return b >= SAFE_MIN && b <= SAFE_MAX ? Number(b) : b;
	}
	if (t === "float") {
		if (typeof w !== "string" || !F64_WIRE.test(w)) throw argError(where, "a float wire is 16 lower-case hex chars", w);
		const dv = /* @__PURE__ */ new DataView(/* @__PURE__ */ new ArrayBuffer(8));
		for (let i = 0; i < 8; i++) dv.setUint8(i, parseInt(w.slice(2 * i, 2 * i + 2), 16));
		return dv.getFloat64(0, true);
	}
	if (t === "bool") {
		if (w !== true && w !== false) throw argError(where, "a bool wire is true/false", w);
		return w;
	}
	if (t === "str") return strFromWire(w, where);
	throw argError(where, `no argument wire for the parameter type ${t}`, w);
}
/** Inverse of `strWire` (twin of `pythscribe.gradio._str_from_wire`): a well-formed string, or the code-point array
* of a string holding a lone surrogate. A non-canonical wire (a string with a lone surrogate, or a code-point array
* of a well-formed string) throws. */
function strFromWire(w, where = "str wire") {
	if (typeof w === "string") {
		if (!__pyStrWellFormed(w)) throw argError(where, "a str wire string holds a lone surrogate (not canonical)", "<ill-formed>");
		return w;
	}
	if (!Array.isArray(w) || w.some((c) => !Number.isInteger(c) || c < 0 || c > 1114111)) throw argError(where, "a str wire is a string or a code-point array", w);
	let s = "";
	for (const c of w) s += String.fromCodePoint(c);
	if (__pyStrWellFormed(s)) throw argError(where, "a str code-point wire holds no lone surrogate (not canonical)", w);
	return s;
}
/** nanprop r7 (Codex r6 B2): THE argument-wire ABI table: every parameter type `decodeArgs` accepts, with the element
* type of a list (null for a scalar). `decodeArgs` dispatches on THIS table and refuses any other type; the generated
* shim sweep (`tests/pythscribe/data_engine/nanprop_sweep.py`) reads the same table from the shipped host to build its
* parameter-type axis, so an accepted type without a generated arm fails the sweep. */
var ARG_WIRE_TYPES = Object.freeze({
	"int": null,
	"float": null,
	"bool": null,
	"str": null,
	"list[int]": "int",
	"list[float]": "float"
});
function decodeArgs(paramTypes, wires) {
	if (!Array.isArray(paramTypes) || !Array.isArray(wires) || paramTypes.length !== wires.length) throw new TypeError(`pythscribe ffi: decodeArgs: ${JSON.stringify(paramTypes)} does not match ${Array.isArray(wires) ? wires.length : typeof wires} argument wire(s); refused`);
	const rec = { n: wires.length };
	for (let i = 0; i < wires.length; i++) {
		const t = paramTypes[i];
		const w = wires[i];
		const where = `argument ${i} (${t})`;
		if (!Object.prototype.hasOwnProperty.call(ARG_WIRE_TYPES, t)) throw argError(where, `no argument wire for the parameter type ${t}`, w);
		const el = ARG_WIRE_TYPES[t];
		if (el === null) rec["a" + i] = decodeScalarArg(t, w, where);
		else {
			if (!Array.isArray(w)) throw argError(where, "a list wire is an array", w);
			if (el === "float") {
				const xs = new Float64Array(w.length);
				for (let k = 0; k < w.length; k++) xs[k] = decodeScalarArg("float", w[k], `${where}[${k}]`);
				rec["a" + i] = xs;
			} else rec["a" + i] = w.map((x, k) => decodeScalarArg(el, x, `${where}[${k}]`));
		}
	}
	return rec;
}
//#endregion
export { displayReturn as a, isRenderableScalar as c, decodeArgs as i, resolveUrl as l, call as n, encodeReturn as o, callRecord as r, instantiate as s, LAYOUT_VERSION as t };
