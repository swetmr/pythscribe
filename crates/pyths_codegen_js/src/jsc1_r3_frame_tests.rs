//! A native `async def` / async generator OWNS its handled-exception context (CPython's `_PyErr_StackItem`,
//! linked on resume and unlinked at every suspension), and its SENDER is the frame that awaits it.
//! SPOTs through the shipped package lowering (`codegen` + node), each with its CPython 3.14.7 output, and the
//! paired negative controls: the `js_exc_async_noframe` fault (no context: a suspended task's handled exception
//! leaks into the other task), `js_exc_async_nobind` (the engine's eager `async function`) and
//! `js_exc_host_eager` (Python's call of a host-called coroutine function starts the engine function at the call
//! instead of through its deferred twin). The handled exception is observed by `sys.exception()` and a bare
//! `raise`.
//!
//! A native coroutine runs nothing at its call: its FIRST send runs it (genobject.c `gen_send_ex2`), on the
//! sender's chain: the `await` of it, or the loop for a task, wherever and whenever it was created.
use crate::test_faults;
use std::process::Command;

fn run(src: &str, tag: &str, fault: Option<&str>) -> String {
    run_with(src, tag, fault, "")
}

/// `run` with JS placed before the compiled module's code (its imports are hoisted, so it runs after the
/// runtime loaded and before the program).
fn run_with(src: &str, tag: &str, fault: Option<&str>, preamble: &str) -> String {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    // the package lowering (`codegen`), resolved against THIS tree's runtime package (`pyths-runtime` ->
    // runtime/, `pyths-runtime/asyncio` included), as `pyths compile` output runs
    let js = format!("{preamble}{}", crate::codegen(&module));
    test_faults::set_thread(None);
    let dir = std::env::temp_dir().join(format!("pyths_jsc1r3f_{}_{}", std::process::id(), tag));
    std::fs::create_dir_all(dir.join("node_modules")).unwrap();
    let runtime = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../runtime")
        .canonicalize()
        .unwrap();
    let link = dir.join("node_modules").join("pyths-runtime");
    if !link.exists() {
        #[cfg(unix)]
        std::os::unix::fs::symlink(&runtime, &link).unwrap();
        // #661 r8: the lib-test target compiles on Windows too (a directory junction needs no
        // privilege), so the reserved-name controls in this target run locally
        #[cfg(windows)]
        {
            let st = Command::new("cmd")
                .args(["/C", "mklink", "/J"])
                .arg(&link)
                .arg(runtime.to_string_lossy().trim_start_matches(r"\\?\"))
                .output()
                .expect("cmd");
            assert!(
                st.status.success(),
                "mklink /J: {}",
                String::from_utf8_lossy(&st.stderr)
            );
        }
    }
    let path = dir.join("m.mjs");
    std::fs::write(&path, &js).unwrap();
    let out = Command::new("node")
        .arg(&path)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        out.status.success(),
        "{tag}: node failed: {}\n{js}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim_end().to_string()
}

/// Task A suspends inside its handler; task B reads its own handled exception meanwhile.
const INTERLEAVE: &str = "import asyncio, sys
async def a():
    try:
        raise ValueError('held')
    except ValueError:
        await asyncio.sleep(.01)
    return 'a'
async def b():
    await asyncio.sleep(0)
    return repr(sys.exception())
async def main():
    print(await asyncio.gather(a(), b()))
asyncio.run(main())
";

/// A async generator suspended inside its handler (an `await`, then its own `yield`), consumed by `async for`,
/// beside a second task; and the generator's own view after it resumes.
const AGEN: &str = "import asyncio, sys
log = []
async def agen():
    try:
        raise ValueError('h')
    except ValueError:
        await asyncio.sleep(0.01)
        log.append(repr(sys.exc_info()[1]))
        yield 1
        log.append(repr(sys.exc_info()[1]))
async def other():
    await asyncio.sleep(0)
    log.append(repr(sys.exception()))
async def drain():
    async for _ in agen():
        await asyncio.sleep(0.02)
async def main():
    await asyncio.gather(drain(), other())
    print(log)
asyncio.run(main())
";

#[test]
fn spots_native_activation_owns_its_exc_state() {
    assert_eq!(run(INTERLEAVE, "il", None), "['a', 'None']");
    assert_eq!(
        run(AGEN, "ag", None),
        "['None', \"ValueError('h')\", \"ValueError('h')\"]"
    );
}

#[test]
fn red_control_async_noframe_restores_the_round2_leak() {
    assert_eq!(
        run(INTERLEAVE, "il_red", Some("js_exc_async_noframe")),
        "['a', \"ValueError('held')\"]"
    );
    assert_ne!(
        run(AGEN, "ag_red", Some("js_exc_async_noframe")),
        "['None', \"ValueError('h')\", \"ValueError('h')\"]"
    );
}

/// Witness 1 (round 4): the coroutine is created BEFORE the handler and awaited inside it.
/// CPython links the awaiter's chain where the coroutine is resumed (`_SEND`), whenever it was created.
const CREATED_BEFORE: &str = "import asyncio, sys
async def leaf():
    await asyncio.sleep(0)
    return sys.exception()
async def outer():
    c = leaf()
    try:
        raise ValueError('o')
    except ValueError:
        return repr(await c)
print(asyncio.run(outer()))
";

/// Witness 2: two coroutines created in the handler, the second awaited first; each reads only once it is
/// awaited (its first send has happened by then).
const AWAIT_SECOND_FIRST: &str = "import asyncio, sys
async def leaf(t, gate):
    await gate.pop()
    return repr(sys.exception())
async def outer():
    ga, gb = [asyncio.sleep(0.01)], [asyncio.sleep(0)]
    try:
        raise ValueError('o')
    except ValueError:
        a = leaf('a', ga)
        b = leaf('b', gb)
        rb = await b
        ra = await a
        return [ra, rb]
print(asyncio.run(outer()))
";

/// A coroutine created in a handler that reads once it runs: it runs when it is awaited (its first send), so what it
/// reads is its awaiter's handled exception.
const READS_BEFORE_ANY_AWAIT: &str = "import asyncio, sys
async def leaf(t):
    await asyncio.sleep(0)
    return repr(sys.exception())
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        a = leaf('a')
        await asyncio.sleep(0.01)
        return await a
print(asyncio.run(outer()))
";

/// Witness 3: a comprehension is inlined in its function (PEP 709): its suspension points are the frame's.
const COMPREHENSION: &str = "import asyncio, sys
async def ag():
    yield 1
    await asyncio.sleep(0)
    yield 2
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        r = [repr(sys.exception()) async for x in ag()]
        s = [(await asyncio.sleep(0), repr(sys.exception()))[1] for x in (1, 2)]
        return r + s
print(asyncio.run(outer()))
";

#[test]
fn spots_the_awaited_promise_names_the_activation() {
    assert_eq!(run(CREATED_BEFORE, "cb", None), "ValueError('o')");
    assert_eq!(
        run(AWAIT_SECOND_FIRST, "sf", None),
        "[\"ValueError('o')\", \"ValueError('o')\"]"
    );
    assert_eq!(run(READS_BEFORE_ANY_AWAIT, "rb", None), "ValueError('o')");
    assert_eq!(
        run(COMPREHENSION, "cp", None),
        "[\"ValueError('o')\", \"ValueError('o')\", \"ValueError('o')\", \"ValueError('o')\"]"
    );
}

/// Round 5: the coroutine is created by ANOTHER activation (which completes), then awaited inside a handler:
/// only the `await` of its Promise can name the sender.
const CREATED_BY_OTHER: &str = "import asyncio, sys
async def leaf():
    await asyncio.sleep(0)
    return sys.exception()
async def mk(box):
    box.append(leaf())
async def outer():
    box = []
    await mk(box)
    try:
        raise ValueError('o')
    except ValueError:
        return repr(await box[0])
print(asyncio.run(outer()))
";

/// Round 5: a redefined coroutine method, a rebound one, and a static one: the
/// frame is opened by the method body, so every definition route has it.
const METHOD_ROUTES: &str = "import asyncio, sys
class K:
    async def m(self):
        return 0
    first = m
    async def m(self):
        await asyncio.sleep(0)
        return repr(sys.exception())
    @staticmethod
    async def c():
        await asyncio.sleep(0)
        return repr(sys.exception())
async def outer():
    k = K()
    a, b = k.m(), k.c()
    try:
        raise ValueError('o')
    except ValueError:
        return [await k.first(), await a, await b, await k.m()]
print(asyncio.run(outer()))
";

/// A bare `raise` in a coroutine awaited inside a handler re-raises the awaiter's exception, in its first segment
/// (the `await` of the call is its first send) and after its first suspension.
const SENT_BY_THE_AWAIT: &str = "import asyncio, sys
log = []
async def leaf(t):
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
    await asyncio.sleep(0)
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
def ident(x):
    return x
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        await leaf('imm')
        await leaf(ident('arg'))
    await leaf('outside')
    print(log)
asyncio.run(outer())
";

/// The same coroutine CREATED in a handler and stored: its bare `raise` runs at the `await`, outside the handler, so
/// it is CPython's `RuntimeError`.
const STORED_BARE_RAISE_CAUGHT: &str = "import asyncio, sys
log = []
async def leaf():
    try:
        raise
    except BaseException as e:
        log.append(type(e).__name__)
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        d = leaf()
    await d
    print(log)
asyncio.run(outer())
";

#[test]
fn spots_round5_sender_is_decided_at_the_await() {
    assert_eq!(run(CREATED_BY_OTHER, "co", None), "ValueError('o')");
    assert_eq!(
        run(METHOD_ROUTES, "mr", None),
        "[0, \"ValueError('o')\", \"ValueError('o')\", \"ValueError('o')\"]"
    );
    let imm = "\"ValueError('o')\"";
    assert_eq!(
        run(SENT_BY_THE_AWAIT, "us", None),
        format!("[{imm}, {imm}, {imm}, {imm}, 'None', 'None']")
    );
    assert_eq!(
        run(STORED_BARE_RAISE_CAUGHT, "sbc", None),
        "['RuntimeError']"
    );
    // A SYNC factory / property getter / decorator wrapper / callable object that creates an unrelated coroutine
    // before it returns the awaited one: the unrelated coroutine runs when it is itself awaited, outside the
    // handler (CPython 3.14.7: ['None'] for each), and the awaited one runs at the handler's `await`.
    assert_eq!(run(W1_FACTORY, "w1", None), "['None']");
    assert_eq!(run(W1_GETTER, "w1g", None), "['None']");
    assert_eq!(
        run(W1_DECORATOR, "w1d", None),
        "['None', 'target sees ValueError']"
    );
    assert_eq!(
        run(W1_CALLABLE, "w1c", None),
        "['None', 'target sees ValueError']"
    );
    assert_eq!(run(W1_QUIET, "w1q", None), "[\"ValueError('o')\", 'side']");
    // The same four with the SIDE coroutine a host-called coroutine function (a server action: an engine
    // `async function`), and again with an awaited quiet coroutine before its bare `raise`: Python's call makes
    // the coroutine through the deferred twin, so its first segment runs at its own first send, outside the
    // handler (CPython 3.14.7: the same outputs).
    for (quiet, tag) in [("", "s"), ("    await quiet()\n", "sq")] {
        let host = |src: &str| {
            src.replacen(
                "async def side():\n",
                &format!("async def quiet():\n    return 1\nasync def side():\n    \"use server\"\n{quiet}"),
                1,
            )
        };
        assert_eq!(
            run(&host(W1_FACTORY), &format!("w1{tag}"), None),
            "['None']"
        );
        assert_eq!(
            run(&host(W1_GETTER), &format!("w1g{tag}"), None),
            "['None']"
        );
        assert_eq!(
            run(&host(W1_DECORATOR), &format!("w1d{tag}"), None),
            "['None', 'target sees ValueError']"
        );
        assert_eq!(
            run(&host(W1_CALLABLE), &format!("w1c{tag}"), None),
            "['None', 'target sees ValueError']"
        );
    }
}

const W1_QUIET: &str = "import asyncio, sys
async def side():
    return 'side'
async def target():
    raise KeyError('t')
def make():
    global c
    c = side()
    return target()
async def outer():
    out = []
    try:
        raise ValueError('o')
    except ValueError:
        try:
            await make()
        except KeyError as e:
            out.append(repr(e.__context__))
    out.append(await c)
    return out
print(asyncio.run(outer()))
";

const W1_FACTORY: &str = "import asyncio, sys
log = []
async def side():
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
async def target():
    return 0
def make():
    global c
    c = side()
    return target()
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        await make()
    await c
    return log
print(asyncio.run(outer()))
";

const W1_DECORATOR: &str = "import asyncio, sys
log = []
async def side():
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
def deco(f):
    def w():
        global c
        c = side()
        return f()
    return w
@deco
async def target():
    return 'target sees ' + type(sys.exception()).__name__
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        r = await target()
    await c
    return log + [r]
print(asyncio.run(outer()))
";

const W1_CALLABLE: &str = "import asyncio, sys
log = []
async def side():
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
async def target():
    return 'target sees ' + type(sys.exception()).__name__
class Make:
    def __call__(self):
        self.c = side()
        return target()
make = Make()
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        r = await make()
    await make.c
    return log + [r]
print(asyncio.run(outer()))
";

const W1_GETTER: &str = "import asyncio, sys
log = []
async def side():
    try:
        raise
    except RuntimeError:
        log.append('None')
    except BaseException as e:
        log.append(repr(e))
async def target():
    return 0
class K:
    @property
    def t(self):
        self.c = side()
        return target
k = K()
async def outer():
    try:
        raise ValueError('o')
    except ValueError:
        await k.t()
    await k.c
    return log
print(asyncio.run(outer()))
";

/// Module level (top-level `await`, which CPython's script mode has no counterpart for): the awaited call carries
/// the module's claim, and a catch entry of a plain function the coroutine calls in its first segment does not
/// end it. The coroutine raises with nothing handled: `None`; awaited inside a module-level handler: that
/// handler's exception.
const MODULE_LEVEL: &str = "import asyncio, sys
def helper():
    try:
        raise KeyError('k')
    except KeyError:
        return 1
async def main():
    helper()
    try:
        raise ValueError('v')
    except ValueError as e:
        return [repr(e.__context__), repr(sys.exception())]
print(await main())
try:
    raise OSError('module')
except OSError:
    print(await main())
";

#[test]
fn spots_module_level_await_is_the_first_send() {
    assert_eq!(
        run(MODULE_LEVEL, "ml", None),
        "['None', \"ValueError('v')\"]\n[\"OSError('module')\", \"ValueError('v')\"]"
    );
}

/// A host-called coroutine function (an engine `async function`: a server action) awaited inside a handler, which
/// itself awaits a failing task inside its own handler: the task's exception is thrown into the frames that await
/// it and re-chained at each one that handles an exception (CPython 3.14.7: `act KeyError('aw')`). The awaiting
/// frame awaits the action's coroutine object (its deferred twin's), so it knows the activation it awaits.
const HOST_CALLED_THROW_IN: &str = "import sys, asyncio
async def boom():
    raise ValueError('t')
async def act():
    \"use server\"
    try:
        raise OSError('own')
    except OSError:
        await asyncio.ensure_future(boom())
async def main():
    try:
        raise KeyError('aw')
    except KeyError:
        try:
            await act()
        except ValueError as e:
            print('act', repr(e.__context__))
asyncio.run(main())
";

/// The paired negative controls. `js_exc_async_nobind`: the engine's `async function` with a fresh context instead
/// of the `__pyExcRun` body (the form host-facing kinds keep, called by the host): it runs at its call with nothing
/// handled, so a coroutine created before a handler and awaited inside it reads nothing handled where CPython's
/// (and the head's) first send runs it inside the handler. `js_exc_host_eager`: Python's call of a host-called coroutine function starts
/// the engine function at the call (nothing handled, the host's entry), so an action created before a handler and
/// awaited inside it reads nothing handled, and the awaiting frame does not know the activation it awaits (the
/// task's exception that leaves it is not re-chained there).
#[test]
fn red_control_async_nobind_loses_the_awaiter() {
    assert_eq!(
        run(STORED_BARE_RAISE_CAUGHT, "sbc", None),
        "['RuntimeError']"
    );
    // (the engine function starts at its call with nothing handled: made before the handler, awaited inside it)
    let native_stored = HOST_CALLED_STORED.replace("    \"use server\"\n", "");
    assert_eq!(run(&native_stored, "ns", None), "KeyError('aw')");
    assert_eq!(
        run(&native_stored, "ns_nobind", Some("js_exc_async_nobind")),
        "None"
    );
    assert_eq!(run(HOST_CALLED_THROW_IN, "hc", None), "act KeyError('aw')");
    assert_ne!(
        run(HOST_CALLED_THROW_IN, "hc_eager", Some("js_exc_host_eager")),
        "act KeyError('aw')"
    );
    assert_eq!(run(HOST_CALLED_STORED, "hs", None), "KeyError('aw')");
    assert_eq!(
        run(HOST_CALLED_STORED, "hs_eager", Some("js_exc_host_eager")),
        "None"
    );
}

/// A host-called coroutine function's coroutine made before a handler and awaited inside it: its first segment
/// runs at that `await` (CPython 3.14.7: `KeyError('aw')`).
const HOST_CALLED_STORED: &str = "import sys, asyncio
async def act():
    \"use server\"
    return repr(sys.exception())
async def main():
    c = act()
    try:
        raise KeyError('aw')
    except KeyError:
        print(await c)
asyncio.run(main())
";

/// Every NATIVE async activation that can suspend owns a frame: a native coroutine function / method opens it in
/// its body (`__pyExcRun`, no definition-site hook); an async generator takes the one its resume made
/// (`__pyGenDef`); a sync function and a protocol-mode coroutine (the generator wrapper owns its state) carry none.
/// A coroutine body with no suspension point is one segment run on its sender's context (`__pyExcRun1`).
#[test]
fn frame_in_every_native_async_activation() {
    let js = |src: &str| crate::codegen(&pyths_parser::parse(src).expect("parse"));
    let frame = "return __pyExcRun(async ($xs) => {";
    let one = "return __pyExcRun1(async () => {";
    let t = js("async def f():\n    try:\n        pass\n    except ValueError:\n        pass\n");
    assert!(
        t.contains(one) && !t.contains("$xs") && t.contains("__pyX.cur"),
        "{t}"
    );
    assert!(js("async def f(x):\n    async with x:\n        pass\n").contains(frame));
    let f = js("import asyncio\nasync def f():\n    await asyncio.sleep(0)\n");
    assert!(f.contains(frame) && !f.contains("async function"), "{f}");
    // the receiver of a send is decided at the `await`, on the object awaited
    assert!(f.contains("await __pyExcSuspend($xs, "), "{f}");
    let g = js("async def g():\n    yield 1\n");
    assert!(
        g.contains("const $xs = __pyExcTake();")
            && g.contains("g = __pyGenFn(g")
            && !g.contains("__pyExcRun"),
        "{g}"
    );
    let m = js("class K:\n    async def m(self):\n        return 1\n    async def m(self):\n        return 2\n    @staticmethod\n    async def s():\n        return 2\n");
    assert_eq!(m.matches(one).count(), 3, "{m}");
    assert_eq!(m.matches("async ").count(), 3, "{m}"); // (the three arrows: no engine `async` method)
    let c = js("async def f(xs):\n    return [x async for x in xs]\n");
    assert!(
        c.contains("finally { __pyExcYield($xs); }") && c.contains("__pyExcAsyncIter($xs, "),
        "{c}"
    );
    // No call carries a sender claim (a prediction made at the call): a `Name` callee that is the operand of
    // an `await` is routed through `__pyExcHost` (the runtime chooses a host-called function's deferred twin by
    // the value); in a module that defines no host-called function and imports nothing from the project, its
    // argument calls, a stored call and a task entry point's argument are raw calls.
    let a = js("import asyncio\nasync def f(g, h, x):\n    await g(x)\n    await g(h(x), 1)\n    c = g(x)\n    await c\n    await asyncio.gather(g(x))\n    await g(1, p=2)\n");
    assert!(
        a.contains("await __pyExcSuspend($xs, __pyExcAw($xs, g)(x))")
            && a.contains("await __pyExcSuspend($xs, __pyExcHost(g)(h(x), 1))")
            && a.contains("c = g(x);")
            && a.contains("await __pyExcSuspend($xs, c)")
            && a.contains("asyncio.gather(g(x))")
            && a.contains("__pyCallKw(__pyExcHost(g), [1], {p: 2})")
            && !a.contains("__pyExcClaim"),
        "{a}"
    );
    // A host-called coroutine function stamps its twin at its definition, and every `Name` call of it is routed,
    // in a sync function too; a native one's calls are raw. In such a module a callee whose value is not known
    // (a parameter, a local, a subscript, a call result) is routed too; a static def, a class, an outside import
    // and a method call are not.
    let h = js("import math\nasync def side():\n    \"use server\"\n    return 1\nasync def nat():\n    return 2\nclass K:\n    def m(self):\n        return 1\ndef make(f, fs):\n    c = side()\n    g = f\n    k = K()\n    return nat(), f(1), g(), fs[0](), make(f, fs)(), math.floor(1.5), k.m()\n");
    assert!(
        h.contains("export async function side()")
            && h.contains("__pyExcHostDef(side);")
            && h.contains("c = __pyExcHost(side)();")
            && h.contains("pyTuple(nat(), __pyExcHost(f)(1), __pyExcHost(g)(), __pyExcHost(pyGetItem(fs, 0))(), __pyExcHost(make(f, fs))(), ")
            && h.contains("$cm = $cr.m, ")
            && !h.contains("__pyExcHostDef(nat)")
            && !h.contains("new __pyExcHost"),
        "{h}"
    );
    // a module that imports from the project may receive a host-called function as a value: its value callees are
    // routed; a module with neither keeps the raw call
    let imp = js("from .actions import save\ndef run(f):\n    return f(save)\n");
    assert!(imp.contains("return __pyExcHost(f)(save);"), "{imp}");
    let plain = js("from math import floor\ndef run(f):\n    return f(floor)\n");
    assert!(plain.contains("return f(floor);"), "{plain}");
    assert!(
        !js("def f():\n    try:\n        pass\n    except ValueError:\n        pass\n")
            .contains("$xs")
    );
    let p = js("async def f():\n    try:\n        pass\n    except ValueError:\n        pass\nc = f()\nc.close()\n");
    assert!(
        !p.contains("__pyExcTake") && !p.contains("__pyExcRun"),
        "{p}"
    );
}

/// asyncframe1: the exception contexts ENTERED (distinct contexts the realm's running context is set to; the
/// realm state is shared through `globalThis`, so the count needs no product code) for `n` awaits of a leaf
/// coroutine that observes nothing.
fn frames_entered(n: usize, fault: Option<&str>) -> usize {
    let src = format!(
        "import asyncio
async def leaf(x):
    return x + 1
async def main():
    t = 0
    for i in range({n}):
        t += await leaf(i)
    return t
print(asyncio.run(main()))
"
    );
    let pre = "{ const X = globalThis[Symbol.for(\"pyths.exc.state.v4\")]; const seen = new Set(); let c = X.cur;
Object.defineProperty(X, \"cur\", { get() { return c; }, set(v) { c = v; seen.add(v); }, configurable: true });
process.on(\"exit\", () => console.log(\"FRAMES \" + seen.size)); }
";
    let out = run_with(
        &src,
        &format!("af1count{n}_{}", fault.unwrap_or("none")),
        fault,
        pre,
    );
    let mut lines = out.lines();
    assert_eq!(
        lines.next(),
        Some(format!("{}", (1..=n).sum::<usize>()).as_str()),
        "{out}"
    );
    lines
        .next()
        .and_then(|l| l.strip_prefix("FRAMES "))
        .and_then(|v| v.parse().ok())
        .unwrap_or_else(|| panic!("no frame count: {out}"))
}

/// Frames entered per await of a leaf coroutine with no observer, over the difference of two loop lengths
/// (the fixed frames of `asyncio.run` and `main` cancel).
fn frames_per_plain_await(fault: Option<&str>) -> usize {
    (frames_entered(400, fault) - frames_entered(200, fault)) / 200
}

#[test]
fn asyncframe1_plain_await_enters_no_frame() {
    assert_eq!(frames_per_plain_await(None), 0);
}

/// Paired control: both forms off, every await of the leaf enters the leaf's own frame again.
#[test]
fn control_asyncframe1_off_is_red() {
    assert_eq!(frames_per_plain_await(Some("js_af1_off")), 1);
}

/// A row of corpus.d/asyncframe1.json with its CPython 3.14.7 value.
fn af1_row(site: &str, fault: Option<&str>, tag: &str) -> String {
    let src = format!(
        "import asyncio
import sys
log = []
pending = []
def look():
    return repr(sys.exception())
{site}async def top():
    try:
        raise ValueError('outer')
    except ValueError:
        await site(1)
        log.append(('top', look()))
    log.append(('top_out', look()))
asyncio.run(top())
print(log)
"
    );
    run(&src, tag, fault)
}

const AF1_AFTER_SLEEP: &str = "async def site(x):
    await asyncio.sleep(0)
    log.append(('after_sleep', look()))
";
const AF1_AFTER_SLEEP_PY: &str =
    "[('after_sleep', \"ValueError('outer')\"), ('top', \"ValueError('outer')\"), ('top_out', 'None')]";
const AF1_ARGS: &str = "async def other(x):
    log.append(('other', look()))
def make(x):
    pending.append(other(x))
    return x
async def leaf(x):
    log.append(('leaf', look()))
async def site(x):
    await leaf(make(x))
    log.append(('between', look()))
    await pending.pop()
";
const AF1_ARGS_PY: &str =
    "[('leaf', \"ValueError('outer')\"), ('between', \"ValueError('outer')\"), \
    ('other', \"ValueError('outer')\"), ('top', \"ValueError('outer')\"), ('top_out', 'None')]";

#[test]
fn asyncframe1_value_rows() {
    assert_eq!(
        af1_row(AF1_AFTER_SLEEP, None, "af1sleep"),
        AF1_AFTER_SLEEP_PY
    );
    assert_eq!(af1_row(AF1_ARGS, None, "af1args"), AF1_ARGS_PY);
}

/// A suspending leaf awaited inside a handler while another task suspends inside its own handler.
const AF1_INTERLEAVE: &str = "import asyncio, sys
async def leaf():
    await asyncio.sleep(0.01)
    return repr(sys.exception())
async def a():
    try:
        raise ValueError('a')
    except ValueError:
        return await leaf()
async def b():
    try:
        raise KeyError('b')
    except KeyError:
        await asyncio.sleep(0.005)
        await asyncio.sleep(0.02)
        return repr(sys.exception())
async def main():
    print(await asyncio.gather(a(), b()))
asyncio.run(main())
";
const AF1_INTERLEAVE_PY: &str = "[\"ValueError('a')\", \"KeyError('b')\"]";

#[test]
fn asyncframe1_interleaved_suspending_leaf() {
    assert_eq!(run(AF1_INTERLEAVE, "af1il", None), AF1_INTERLEAVE_PY);
}

/// Paired control: a suspending body taken for one segment resumes on whatever context is running.
#[test]
fn control_asyncframe1_suspends_never_is_red() {
    let out = run(AF1_INTERLEAVE, "af1ilred", Some("js_af1_suspends_never"));
    assert_ne!(out, AF1_INTERLEAVE_PY);
}

/// Paired control: a direct send whose argument builds a marked coroutine runs that coroutine at its creation.
#[test]
fn control_asyncframe1_direct_any_args_is_red() {
    let out = af1_row(AF1_ARGS, Some("js_af1_direct_any_args"), "af1argsred");
    assert_ne!(out, AF1_ARGS_PY);
}

/// #725: a call through a name a never-executed body-local `from asyncio import run as step` binds is awaited
/// by the emitter; the handled exception survives that await (CPython 3.14.7: `True`).
const AF1_LOCAL_RUN: &str = "import asyncio
import sys
async def probe(step):
    if step is None:
        from asyncio import run as step
    try:
        raise ValueError()
    except ValueError:
        step()
        print(sys.exception() is not None)
asyncio.run(probe(lambda: None))
";

#[test]
fn asyncframe1_local_run_alias_keeps_frame() {
    assert_eq!(run(AF1_LOCAL_RUN, "af1lr", None), "True");
}

/// Paired control: the body-local import not counted by the frame choice loses the handled exception.
#[test]
fn control_asyncframe1_local_run_uncounted_is_red() {
    let out = run(
        AF1_LOCAL_RUN,
        "af1lrred",
        Some("js_af1_local_run_uncounted"),
    );
    assert_ne!(out, "True");
}

/// A class whose name `del` unbound: a call of it is CPython's NameError, in a `raise` and in an expression.
const DELETED_CLASS: &str = "class E(Exception):
    pass
def f(x):
    raise E('m')
def g(x):
    return E('m')
def see(fn):
    try:
        return repr(fn(1))
    except Exception as e:
        return type(e).__name__ + ': ' + str(e)
a = see(f) + ', ' + see(g)
del E
print(a, see(f), see(g))
";
const DELETED_CLASS_PY: &str =
    "E: m, E('m') NameError: name 'E' is not defined NameError: name 'E' is not defined";

#[test]
fn deleted_class_call_is_a_name_error() {
    assert_eq!(run(DELETED_CLASS, "delcls", None), DELETED_CLASS_PY);
}

/// Paired control: the bare binding is called (`E is not a constructor`).
#[test]
fn control_deleted_class_unguarded_is_red() {
    let out = run(DELETED_CLASS, "delclsred", Some("deleted_class_unguarded"));
    assert_ne!(out, DELETED_CLASS_PY);
}
