"""A.7a O1.2-O1.3: W1-W4 over the KN kernels, hosted by SS (AppTest) and GS (an in-process Gradio handler).

One scripted LLM stub, one in-memory store, one oracle (the kernels' plain bodies). State is unpacked in Python;
kernels only ever receive exact builtins (I5).
"""
from __future__ import annotations

import random

from pythscribe.decorators import WasmBinding, binding_of, last_record

import kn_kernels as K

LAST: dict = {}  # host -> result (AppTest scripts run in another thread of this process)


def oracle_table() -> dict:
    return {k.__name__: binding_of(k).python_fn for k in K.KN}


def kernel_table() -> dict:
    return {k.__name__: k for k in K.KN}


def kernel_id(fn) -> str | None:
    """`module.qualname` of the `@wasm` kernel behind `fn` (the decorated wrapper, or a binding's bound
    `run_python`/`run_server`); None for a plain callable (the oracle), which makes no record."""
    b = getattr(fn, "__pythscribe__", None) or getattr(fn, "__self__", None)
    if not isinstance(b, WasmBinding):
        return None
    return f"{b.python_fn.__module__}.{b.qualname or b.name}"


def kcall(log: list | None, kt: dict, name: str, *args):
    from a7a_matrix import outcome
    fn = kt[name]
    o = outcome(fn, *args)
    # S5: a record is read only for a kernel entry; the runner checks it is THAT kernel's (Call.kernel_id),
    # so a record inherited from a previous call is a class-2 integrity failure, never silently attributed.
    rec = last_record() if (log is not None and kernel_id(fn) is not None) else None
    if log is not None:
        log.append((name, args, o, rec))
    if o[0] == "raise":
        raise o[1]("kernel raised")
    return o[1]


def w1_inputs(seed: int = 7, n: int = 12) -> list:
    """PBT-style seeded inputs (fixed seed: reproducible) + pinned edges; includes oracle-raising arguments."""
    r = random.Random(seed)
    out = [("price_cents", (1250, 3, 10)), ("per_unit", (3375, 3)), ("per_unit", (10, 0)), ("per_unit", (-7, 2)),
           ("tax_total", (33.75, 0.2)), ("tax_total", (3375.0, 0.2)), ("is_bookable", (11, 9, 17)), ("tax_total", (-0.0, 0.0)), ("is_bookable", (9, 9, 17)), ("is_bookable", (17, 9, 17)),
           ("first_free", ([9, 10], 9, 17)), ("first_free", ([9, 10, 11], 9, 12)), ("price_cents", (0, 0, 100))]
    for _ in range(n):
        out += [("price_cents", (r.randint(-10**6, 10**6), r.randint(-50, 50), r.randint(0, 100))),
                ("per_unit", (r.randint(-10**6, 10**6), r.randint(-5, 5))),
                ("tax_total", (r.uniform(-1e6, 1e6), r.uniform(0, 0.5))),
                ("is_bookable", (r.randint(0, 24), r.randint(0, 12), r.randint(12, 24))),
                ("first_free", ([r.randint(0, 24) for _ in range(r.randint(0, 6))], r.randint(0, 12), r.randint(12, 24)))]
    return out


def run_w1(kt: dict, log: list) -> dict:
    vals = []
    for name, args in w1_inputs():
        try:
            vals.append(kcall(log, kt, name, *args))
        except Exception as e:  # noqa: BLE001 -- the outcome is in the log; W1 keeps going
            vals.append(type(e).__name__)
    return {"values": vals}


# ------------------------------------------------------------------------------- the agentic workflow (W3/W4)
REQUEST = {"base": 1250, "qty": 3, "discount": 10, "rate": 0.2, "busy": [9, 10], "start": 9, "close": 17}


class Store:
    def __init__(self):
        self.bookings: list = []


def step_gather(state: dict, kt, log) -> dict:
    return {**state, **REQUEST}


def step_price(state: dict, kt, log) -> dict:
    sub = kcall(log, kt, "price_cents", int(state["base"]), int(state["qty"]), int(state["discount"]))
    unit = kcall(log, kt, "per_unit", sub, int(state["qty"]))
    total = kcall(log, kt, "tax_total", float(sub), float(state["rate"]))
    return {**state, "subtotal": sub, "unit": unit, "total": total}


def step_schedule(state: dict, kt, log) -> dict:
    slot = kcall(log, kt, "first_free", list(state["busy"]), int(state["start"]), int(state["close"]))
    ok = kcall(log, kt, "is_bookable", slot, int(state["start"]), int(state["close"]))
    return {**state, "slot": slot, "bookable": ok}


def step_confirm(state: dict, store: Store) -> dict:
    if state["bookable"]:
        store.bookings.append({"slot": state["slot"], "total": state["total"]})
    return {**state, "confirmed": bool(state["bookable"])}


KERNEL_STEPS = {"price": 3, "schedule": 2}  # kernel calls per kernel-calling step execution


class ScriptedLLM:
    """The one scripted LLM stub: emits the gather -> price -> schedule -> confirm tool calls."""

    def __init__(self):
        self.plan = ["gather", "price", "schedule", "confirm", None]

    def next_tool_call(self, state: dict):
        return self.plan.pop(0)


def run_w4(kt: dict, log: list) -> dict:
    """W4: the framework-free agent loop (UD-1)."""
    store, llm, state, steps = Store(), ScriptedLLM(), {}, []
    tools = {"gather": step_gather, "price": step_price, "schedule": step_schedule}
    while (tool := llm.next_tool_call(state)) is not None:
        steps.append(tool)
        state = step_confirm(state, store) if tool == "confirm" else tools[tool](state, kt, log)
    return {"state": state, "store": store.bookings, "steps": steps}


def run_w3(kt: dict, log: list) -> dict:
    """W3: the same workflow as a LangGraph graph."""
    from langgraph.graph import END, StateGraph  # MissingDependency when absent (recorded as a RED row)
    store, steps = Store(), []

    def node(name):
        def f(state):
            steps.append(name)
            return step_confirm(state, store) if name == "confirm" else {"gather": step_gather, "price": step_price, "schedule": step_schedule}[name](state, kt, log)
        return f

    g = StateGraph(dict)
    for n in ("gather", "price", "schedule", "confirm"):
        g.add_node(n, node(n))
    g.set_entry_point("gather")
    g.add_edge("gather", "price"); g.add_edge("price", "schedule"); g.add_edge("schedule", "confirm"); g.add_edge("confirm", END)
    state = g.compile().invoke({})
    return {"state": state, "store": store.bookings, "steps": steps}


def run_w2(kt: dict, log: list) -> dict:
    """W2: one LangGraph node calling a kernel."""
    from langgraph.graph import END, StateGraph
    g = StateGraph(dict)
    g.add_node("price", lambda s: step_price({**s, **REQUEST}, kt, log))
    g.set_entry_point("price"); g.add_edge("price", END)
    return {"state": g.compile().invoke({})}


RUNNERS = {"W1": run_w1, "W2": run_w2, "W3": run_w3, "W4": run_w4}


def run_in_host(host: str, wf: str) -> tuple:
    """Run workflow `wf` inside the adapter host; returns (result, log)."""
    if host == "SS":
        from streamlit.testing.v1 import AppTest

        def script():
            import streamlit as st
            import a7a_workflows as W
            log: list = []
            W.LAST["SS"] = (W.RUNNERS[st.session_state.get("wf", "W1")](W.kernel_table(), log), log)
            st.write("done")

        LAST.pop("SS", None)
        at = AppTest.from_function(script, default_timeout=120)
        at.session_state["wf"] = wf
        at.run()
        if at.exception:
            raise RuntimeError(f"AppTest script raised: {at.exception[0].value}")
        return LAST["SS"]
    if host == "GS":
        import gradio as gr

        def handler(w):
            log: list = []
            return RUNNERS[w](kernel_table(), log), log

        with gr.Blocks() as demo:
            box, out = gr.Textbox(), gr.JSON()
            gr.Button().click(handler, box, out)
        fns = demo.fns.values() if isinstance(demo.fns, dict) else demo.fns
        return list(fns)[0].fn(wf)
    raise ValueError(host)
