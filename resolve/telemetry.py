from decimal import Decimal
from math import ceil
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from starlette.exceptions import HTTPException

from resolve import db, runs
from resolve.demo import Principal, scoped

Record = dict[str, Any]


def total(values: list[str | None]) -> str | None:
    if None in values:
        return None
    return format(sum((Decimal(v) for v in values if v is not None), Decimal(0)), "f")


def p95(samples: list[int]) -> int | None:
    return sorted(samples)[ceil(len(samples) * 0.95) - 1] if samples else None


def trace(conn: sa.Connection, actor: Principal, run_id: UUID) -> Record:
    run = runs.find(conn, actor, run_id)
    view = runs.view(conn, actor, run_id)
    result = run["result"]
    model = result.get("model") or {}
    attempts = [
        {
            k: a.get(k)
            for k in (
                "provider",
                "model_id",
                "prompt_revision",
                "schema_revision",
                "latency_ms",
                "input_tokens",
                "output_tokens",
                "tariff_revision",
                "cost_estimate",
                "outcome",
            )
        }
        for a in model.get("attempts", [])
    ]
    steps = []
    for event in view["events"]:
        step = {k: event[k] for k in ("sequence", "node", "attempt", "duration_ms", "outcome")}
        step["step_elapsed_ms"] = event["step_elapsed_ms"]
        knowledge = event.get("knowledge")
        if knowledge:
            step.update(search=knowledge["status"], chunk_id=knowledge.get("chunk_id"))
        steps.append(step)
    p = db.approvals.c
    row = conn.execute(
        sa.select(
            p.submitted_at,
            p.decided_at,
            p.expires_at,
            p.status,
            sa.func.clock_timestamp().label("now"),
        ).where(
            p.organization_id == actor.organization_id,
            p.case_id == run["case_id"],
            p.revision == run["revision"],
        )
    ).one_or_none()
    wait = 0
    if row:
        wait = max(
            0,
            round(
                (min(row.decided_at or row.now, row.expires_at) - row.submitted_at).total_seconds()
                * 1000
            ),
        )
    model_ms = sum(a["latency_ms"] for a in attempts)
    graph_ms = sum(
        s["step_elapsed_ms"] if s["step_elapsed_ms"] is not None else s["duration_ms"]
        for s in steps
    )
    return dict(
        run_id=run_id,
        trace_id=run["trace_id"],
        revision=run["revision"],
        graph_version=run["graph_version"],
        status=run["status"],
        simulated=True,
        evidence_ids=sorted({f["source_id"] for f in result["fields"] if not f.get("edited_by")}),
        steps=steps,
        attempts=attempts,
        stopped_by=model.get("stopped_by"),
        graph_ms=graph_ms,
        legacy_timing=any(s["step_elapsed_ms"] is None for s in steps),
        model_ms=model_ms,
        machine_ms=graph_ms + model_ms,
        approval_wait_ms=wait,
        approval_status=row.status if row else None,
        cost_usd=total([a["cost_estimate"] for a in attempts]),
    )


def by_id(conn: sa.Connection, actor: Principal, trace_id: UUID) -> Record:
    r = db.runs.c
    run_id = conn.scalar(
        sa.select(r.id)
        .join(db.cases, db.cases.c.id == r.case_id)
        .where(
            scoped(db.cases, actor),
            r.organization_id == actor.organization_id,
            r.trace_id == trace_id,
        )
    )
    if not run_id:
        raise HTTPException(404, "Run not found")
    return trace(conn, actor, run_id)


def report(conn: sa.Connection, actor: Principal) -> Record:
    c, r, p, x = db.cases.c, db.runs.c, db.approvals.c, db.actions.c
    allowed = sa.select(c.id).where(scoped(db.cases, actor))
    org = actor.organization_id
    traces = [
        trace(conn, actor, key)
        for key in conn.scalars(
            sa.select(r.id).where(r.organization_id == org, r.case_id.in_(allowed))
        )
    ]
    successes = (
        conn.scalar(
            sa.select(sa.func.count(sa.distinct(p.case_id)))
            .select_from(db.approvals)
            .join(db.actions, x.proposal_id == p.proposal_id)
            .where(
                p.organization_id == org,
                x.organization_id == org,
                p.case_id.in_(allowed),
                x.state == "completed",
            )
        )
        or 0
    )
    e, a = db.approval_events.c, db.analyses.c
    first_submission = (
        sa.select(p.case_id, sa.func.min(p.revision).label("first_revision"))
        .where(p.organization_id == org, p.case_id.in_(allowed))
        .group_by(p.case_id)
        .subquery()
    )
    accepted, considered = conn.execute(
        sa.select(
            sa.func.count(sa.distinct(p.case_id)).filter(
                e.kind == "approved", p.revision == first_submission.c.first_revision
            ),
            sa.func.count(sa.distinct(p.case_id)),
        )
        .select_from(db.approval_events)
        .join(db.approvals, p.id == e.approval_id)
        .join(first_submission, p.case_id == first_submission.c.case_id)
        .where(
            e.organization_id == org,
            p.organization_id == org,
            p.case_id.in_(allowed),
            e.kind.in_(["approved", "returned", "rejected"]),
        )
    ).one()
    models = conn.scalars(
        sa.select(a.result["model"]).where(a.organization_id == org, a.case_id.in_(allowed))
    )
    cost = total(
        [attempt["cost_estimate"] for model in models if model for attempt in model["attempts"]]
    )
    return dict(
        simulated=True,
        runs=len(traces),
        completed_cases=successes,
        measured_cost_usd=cost,
        usd_per_completed_case=str(Decimal(cost) / successes)
        if successes and cost is not None
        else None,
        first_pass_approved=accepted,
        decided=considered,
        first_pass_rate=accepted / considered if considered else None,
        machine_p95_ms=p95([t["machine_ms"] for t in traces]),
        model_p95_ms=p95([t["model_ms"] for t in traces if t["attempts"]]),
        approval_wait_p95_ms=p95([t["approval_wait_ms"] for t in traces if t["approval_status"]]),
    )
