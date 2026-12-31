from dataclasses import dataclass
from random import uniform
from time import monotonic, sleep
from typing import Any, TypedDict, cast

import psycopg
import sqlalchemy as sa
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from starlette.exceptions import HTTPException

from resolve.classifier import Topic

VERSION = "triage-2"
STEP_LIMIT = 6
ATTEMPTS = 3


class State(TypedDict):
    revision: int
    route: str
    requires_operator: bool
    missing: list[str]
    branch: str
    tool_result: str
    outcome: str


@dataclass(frozen=True)
class Event:
    node: str
    attempt: int
    duration_ms: int
    outcome: str


@dataclass(frozen=True)
class Progress:
    checkpoint: str
    next_node: str | None
    status: str
    outcome: str
    events: list[Event]


def simulate(branch: str, state: State) -> str:
    if branch == "sales":
        return (
            "ask_year"
            if "year" in state["missing"]
            else "check_sales_fields"
            if state["requires_operator"]
            else "lead_preview"
        )
    if branch == "support":
        return (
            "ask_version"
            if "version" in state["missing"]
            else "check_support_fields"
            if state["requires_operator"]
            else "support_preview"
        )
    if branch == "operations":
        return "check_invoice_fields" if state["requires_operator"] else "invoice_preview"
    return "manual_review"


def advance(conn: sa.Connection, run: dict[str, Any], result: dict[str, Any]) -> Progress:
    if run["graph_version"] not in ("triage-1", VERSION):
        raise HTTPException(409, "Unsupported graph version")
    events: list[Event] = []

    def route(state: State) -> dict[str, str]:
        return {"branch": Topic(state["route"]).value.lower()}

    def choose(state: State) -> str:
        return state["branch"]

    def tool(state: State) -> dict[str, str]:
        for attempt in range(1, ATTEMPTS + 1):
            start = monotonic()
            try:
                value = simulate(state["branch"], state)
                if (
                    state["branch"] == "support"
                    and run["graph_version"] == VERSION
                    and value != "unavailable"
                ):
                    value = {
                        "ask_version": "ask_version",
                        "ask_product": "check_support_fields",
                        "matched": "support_preview",
                    }.get(run["search_status"], "manual_review")
            except (TimeoutError, ConnectionError):
                value = "unavailable"
            events.append(
                Event(state["branch"], attempt, round((monotonic() - start) * 1000), value)
            )
            if value != "unavailable":
                return {"tool_result": value}
            if attempt < ATTEMPTS:
                sleep(uniform(0.01, 0.02) * 2 ** (attempt - 1))
        return {"tool_result": "unavailable"}

    def decide(state: State) -> str:
        if state["tool_result"] == "unavailable":
            return END
        if state["branch"] == "support" and state["tool_result"] != "support_preview":
            return "wait"
        return "wait" if state["requires_operator"] or state["branch"] == "manual" else "finish"

    def finish(state: State) -> dict[str, str]:
        return {"outcome": state["tool_result"]}

    builder = StateGraph(State)
    builder.add_node("route_case", route)
    builder.add_edge(START, "route_case")
    branches = [topic.value.lower() for topic in Topic]
    builder.add_conditional_edges("route_case", choose, branches)
    for branch in branches:
        builder.add_node(branch, tool)
        builder.add_conditional_edges(branch, decide, ["wait", "finish", END])
    for terminal in ["wait", "finish"]:
        builder.add_node(terminal, finish)
        builder.add_edge(terminal, END)

    config: RunnableConfig = {
        "configurable": {"thread_id": run["thread_id"]},
        "recursion_limit": STEP_LIMIT,
    }
    raw = cast(psycopg.Connection[Any], conn.connection.driver_connection)
    conn.exec_driver_sql("SET LOCAL search_path TO resolve_graph")
    compiled = builder.compile(checkpointer=PostgresSaver(raw))
    node = run["next_node"]
    initial: State | None = None
    with tracing_context(enabled=False, parent=False):
        if run["last_good_checkpoint"]:
            saved = compiled.get_state(config)
            if (
                saved.config["configurable"].get("checkpoint_id") != run["last_good_checkpoint"]
                or saved.next != (node,)
                or saved.values.get("revision") != run["revision"]
            ):
                raise HTTPException(409, "Checkpoint mismatch")
        else:
            if node != "route_case" or run["step_count"]:
                raise HTTPException(409, "Checkpoint missing")
            initial = State(
                revision=run["revision"],
                route=result["route"],
                requires_operator=result["requires_operator"],
                missing=result["missing"],
                branch="",
                tool_result="",
                outcome="",
            )
        start = monotonic()
        compiled.invoke(initial, config, interrupt_after="*", durability="sync")
        elapsed = round((monotonic() - start) * 1000)
        saved = compiled.get_state(config)
    conn.exec_driver_sql("SET LOCAL search_path TO public")
    checkpoint = saved.config["configurable"]["checkpoint_id"]
    next_node = saved.next[0] if saved.next else None
    if not events:
        events.append(Event(node, 1, elapsed, saved.values["outcome"] or saved.values["branch"]))
    if saved.values["tool_result"] == "unavailable":
        return Progress(run["last_good_checkpoint"], node, "failed", "unavailable", events)
    if next_node:
        return Progress(
            checkpoint,
            next_node,
            "paused",
            saved.values["tool_result"] or saved.values["branch"],
            events,
        )
    return Progress(
        checkpoint,
        None,
        "waiting" if node == "wait" else "finished",
        saved.values["outcome"],
        events,
    )
