// pyths.asyncio — Pythonic async helpers backed by JS Promises.
//
// Imported via: `from pyths.asyncio import gather, sleep, ...`
// Maps to standard JS Promise APIs at runtime.

/** Run multiple awaitables concurrently. Mirrors asyncio.gather, including
 *  `return_exceptions=True` (exceptions come back in-place in the result
 *  list instead of rejecting).
 *
 *  Kwargs plumbing: gather is variadic, so it carries no __pyparams__
 *  metadata and the compiler's __pyKwArgs helper appends the kwargs as a
 *  trailing plain object — pop it off here (Track-A sweep). */
// A coroutine handed to one of these runs as its own TASK: CPython's event loop sends into a Task's coroutine, so the
// coroutine's handled-exception context is linked in front of the loop's, which is the realm's root context. Each
// awaitable is marked by IDENTITY: the context the runtime tied to the Promise (runtime.js `__pyExcRun`) is a
// task's from now on (runtime.js `__pyExcTask`, reached through the realm state), and an `await` of the same Promise
// links no awaiter to it. A coroutine nothing has sent into yet runs its body there (the task's first step); the
// entry point continues with the Promise that body returned. The realm state is read through THE realm-slot reader
// of this package copy's runtime (runtime.js `__pyRealmSlot`): the global's state when the global holds it, else the
// runtime's own (a global that takes no new property keeps it per copy).
import { __pyRealmSlot } from "./src/runtime.js";
const __PY_EXC_FRAME = Symbol.for("pyths.exc.frame");
const __PY_EXC_STATE = Symbol.for("pyths.exc.state.v4");
let __pyExcX; // (the realm state, read once)
const __pyExcTask = (p) => {
  if (p !== null && p !== undefined) {
    const f = p[__PY_EXC_FRAME];
    if (f !== undefined) return (__pyExcX ??= __pyRealmSlot(__PY_EXC_STATE)).task(f);
  }
  return p;
};
// THE Python-call authority (runtime.js `__pyExcHost`: the deferred twin of a host-called coroutine function),
// reached through the realm state as `task` is.
const __pyExcHost = (f) => (__pyExcX ??= __pyRealmSlot(__PY_EXC_STATE)).host(f);
// THE trusted call primitive (runtime.js `__pyFnCall`): `Function.prototype.call` captured at load, so no `call`
// attribute a Python program sets on the callee is read to invoke it.
const __pyFnCall = Function.prototype.call.bind(Function.prototype.call);
const __pyExcTasks = (ps) => { for (let i = 0; i < ps.length; i++) ps[i] = __pyExcTask(ps[i]); };
// What an entry point returns stands for an asyncio Future: awaiting it re-raises its exception in the awaiting
// frame (`Future.result()`), so the runtime chains it there (runtime.js `__pyExcSuspend`).
const __PY_EXC_FUTURE = Symbol.for("pyths.exc.future");
const __pyExcFuture = (p) => { p[__PY_EXC_FUTURE] = true; return p; };

export function gather(...awaitables) {
  __pyExcTasks(awaitables);
  let returnExceptions = false;
  const last = awaitables[awaitables.length - 1];
  if (
    last !== null &&
    typeof last === "object" &&
    !Array.isArray(last) &&
    typeof last.then !== "function" &&
    Object.prototype.hasOwnProperty.call(last, "return_exceptions")
  ) {
    for (const k of Object.keys(last)) {
      if (k !== "return_exceptions") {
        throw new TypeError(`gather() got an unexpected keyword argument '${k}'`);
      }
    }
    returnExceptions = !!last.return_exceptions;
    awaitables = __pyFnCall(__pyExcHost(awaitables.slice), awaitables, 0, -1);
  }
  if (!returnExceptions) return __pyExcFuture(Promise.all(awaitables));
  return __pyExcFuture(Promise.all(
    __pyFnCall(__pyExcHost(awaitables.map), awaitables, (a) => Promise.resolve(a).then((v) => v, (e) => e)),
  ));
}

/** Sleep for `seconds` seconds. Mirrors asyncio.sleep. */
export function sleep(seconds) {
  return new Promise((resolve) => setTimeout(resolve, seconds * 1000));
}

/** Race multiple awaitables, return the first to resolve. */
export function wait_first(...awaitables) {
  __pyExcTasks(awaitables);
  return __pyExcFuture(Promise.race(awaitables));
}

/** Resolve once all awaitables either resolve or reject (no throw). */
export function gather_settled(...awaitables) {
  __pyExcTasks(awaitables);
  return __pyExcFuture(Promise.allSettled(awaitables));
}

/** Convert any value to a Promise. Mirrors asyncio.ensure_future. */
export function ensure_future(value) {
  return __pyExcFuture(Promise.resolve(__pyExcTask(value)));
}

/** Run a coroutine, return its result synchronously is impossible in JS;
 *  this helper just calls the function and returns the Promise. */
export function run(coro) {
  if (typeof coro === "function") {
    return __pyExcFuture(Promise.resolve().then(() => __pyExcTask(__pyExcHost(coro)())));
  }
  return __pyExcFuture(Promise.resolve(__pyExcTask(coro)));
}

//# sourceMappingURL=asyncio.js.map
