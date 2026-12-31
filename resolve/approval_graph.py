from typing import Any, TypedDict, cast

import psycopg
import sqlalchemy as sa
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from starlette.exceptions import HTTPException


class State(TypedDict):
    proposal_id: str
    revision: int
    payload_hash: str
    decision: str


def review(state: State) -> dict[str, str]:
    decision = interrupt({"proposal_id": state["proposal_id"], "revision": state["revision"]})
    return {"decision": str(decision)}


def advance(conn: sa.Connection, row: dict[str, Any], decision: str | None = None) -> None:
    builder = StateGraph(State)
    builder.add_node("review", review)
    builder.add_edge(START, "review")
    builder.add_edge("review", END)
    config: RunnableConfig = {"configurable": {"thread_id": row["thread_id"]}}
    initial = State(
        proposal_id=str(row["proposal_id"]),
        revision=row["revision"],
        payload_hash=row["payload_hash"],
        decision="",
    )
    raw = cast(psycopg.Connection[Any], conn.connection.driver_connection)
    conn.exec_driver_sql("SET LOCAL search_path TO resolve_approval")
    graph = builder.compile(checkpointer=PostgresSaver(raw))
    with tracing_context(enabled=False, parent=False):
        if decision is None:
            graph.invoke(initial, config, durability="sync")
        pending = graph.get_state(config)
        if pending.values != initial or pending.next != ("review",) or not pending.interrupts:
            raise HTTPException(409, "Approval checkpoint mismatch")
        if decision is not None:
            graph.invoke(Command(resume=decision), config, durability="sync")
            finished = graph.get_state(config)
            if finished.next or finished.values.get("decision") != decision:
                raise HTTPException(409, "Approval resume failed")
    conn.exec_driver_sql("SET LOCAL search_path TO public")
