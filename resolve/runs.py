from time import monotonic
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from starlette.exceptions import HTTPException

from resolve import analysis, db, demo, graph, knowledge
from resolve.demo import Principal, scoped
from resolve.states import CaseState, Role

Record = dict[str, Any]


def find(conn: sa.Connection, actor: Principal, run_id: UUID) -> Record:
    r, c, a = db.runs.c, db.cases.c, db.analyses.c
    row = (
        conn.execute(
            sa.select(db.runs, c.state, a.input_hash, a.result)
            .join(db.cases, sa.and_(r.organization_id == c.organization_id, r.case_id == c.id))
            .join(
                db.analyses,
                sa.and_(
                    a.organization_id == r.organization_id,
                    a.case_id == r.case_id,
                    a.revision == r.revision,
                ),
            )
            .where(scoped(db.cases, actor), scoped(db.analyses, actor), r.id == run_id)
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        raise HTTPException(404, "Run not found")
    return dict(row, current=row.input_hash == analysis.snapshot(conn, actor, row.case_id))


def view(conn: sa.Connection, actor: Principal, run_id: UUID) -> Record:
    data = find(conn, actor, run_id)
    s = db.steps.c
    events = conn.execute(
        sa.select(
            s.sequence,
            s.node,
            s.outcome,
            s.attempt,
            s.duration_ms,
            s.step_elapsed_ms,
            s.checkpoint_id,
            s.created_at,
            s.knowledge,
        )
        .where(s.organization_id == actor.organization_id, s.run_id == run_id)
        .order_by(s.sequence)
    ).mappings()
    return {
        **{k: data[k] for k in db.runs.c.keys() if k != "organization_id"},
        "current": data["current"],
        "simulated": True,
        "events": [dict(e) for e in events],
    }


def current(conn: sa.Connection, actor: Principal, case_id: UUID, revision: int) -> UUID | None:
    r = db.runs.c
    identifier: UUID | None = conn.scalar(
        sa.select(r.id).where(
            r.organization_id == actor.organization_id, r.case_id == case_id, r.revision == revision
        )
    )
    return identifier


def ensure(conn: sa.Connection, actor: Principal, case_id: UUID, expected_revision: int) -> UUID:
    if not conn.scalar(
        sa.select(db.cases.c.id)
        .where(db.cases.c.id == case_id, scoped(db.cases, actor))
        .with_for_update()
    ):
        raise HTTPException(404, "Case not found")
    result = analysis.latest(conn, actor, case_id, analysis.snapshot(conn, actor, case_id))
    if not result or result["revision"] != expected_revision:
        raise HTTPException(409, "Stale analysis")
    existing = current(conn, actor, case_id, result["revision"])
    if existing:
        return existing
    run_id = uuid4()
    conn.execute(
        db.runs.insert().values(
            id=run_id,
            organization_id=actor.organization_id,
            case_id=case_id,
            revision=result["revision"],
            thread_id=str(uuid4()),
            graph_version=graph.VERSION,
            status="paused",
            step_limit=graph.STEP_LIMIT,
            next_node="route_case",
        )
    )
    return run_id


def step(conn: sa.Connection, actor: Principal, run: Record, retry_step: int | None) -> None:
    used = run["step_count"]
    if used >= min(run["step_limit"], graph.STEP_LIMIT):
        raise HTTPException(409, "Step limit reached")
    search = None
    search_ms = 0
    started = monotonic()
    with conn.begin_nested() as transaction:
        if run["next_node"] == "support" and run["graph_version"] == "triage-1":
            run = dict(run, graph_version=graph.VERSION)
        if run["next_node"] == "support" and run["graph_version"] == graph.VERSION:
            start = monotonic()
            search = knowledge.trace(
                knowledge.search_kb(conn, actor, run["case_id"], run["result"])
            )
            search_ms = round(1000 * (monotonic() - start))
            run = dict(run, search_status=search["status"])
        progress = graph.advance(conn, run, run["result"])
        if progress.status == "failed":
            transaction.rollback()
    elapsed = round(1000 * (monotonic() - started))
    org, run_id = run["organization_id"], run["id"]
    s = db.steps.c
    sequence = (
        conn.scalar(
            sa.select(sa.func.max(s.sequence)).where(s.organization_id == org, s.run_id == run_id)
        )
        or 0
    )
    for i, event in enumerate(progress.events, 1):
        conn.execute(
            db.steps.insert().values(
                organization_id=org,
                run_id=run_id,
                sequence=sequence + i,
                retry_step=retry_step if i == 1 else None,
                node=event.node,
                attempt=event.attempt,
                duration_ms=event.duration_ms + (search_ms if i == 1 else 0),
                step_elapsed_ms=elapsed if i == 1 else 0,
                knowledge=search if event.outcome != "unavailable" else None,
                outcome=event.outcome,
                checkpoint_id=progress.checkpoint if event.outcome != "unavailable" else None,
            )
        )
    limited = (
        used + 1 >= min(run["step_limit"], graph.STEP_LIMIT) and progress.next_node is not None
    )
    conn.execute(
        db.runs.update()
        .where(db.runs.c.organization_id == org, db.runs.c.id == run_id)
        .values(
            status="failed" if limited else progress.status,
            graph_version=run["graph_version"],
            step_count=used + 1,
            next_node=progress.next_node,
            last_good_checkpoint=progress.checkpoint,
            outcome="step_limit" if limited else progress.outcome,
        )
    )


def execute(
    engine: sa.Engine,
    token: str,
    *,
    case_id: UUID | None = None,
    run_id: UUID | None = None,
    expected_revision: int | None = None,
    pause_after_route: bool = False,
    retry_step: int | None = None,
) -> Record:
    owner = None
    for _ in range(graph.STEP_LIMIT + 1):
        with engine.begin() as conn:
            actor = demo.lookup(conn, token)
            if not actor:
                raise HTTPException(401, "Session missing or expired")
            if actor.role != Role.OPERATOR or (owner and actor.user_id != owner):
                raise HTTPException(403, "Permission denied")
            owner = actor.user_id
            if run_id is None:
                if case_id is None or expected_revision is None:
                    raise HTTPException(422, "Missing case or revision")
                run_id = ensure(conn, actor, case_id, expected_revision)
            run = find(conn, actor, run_id)
            if retry_step is not None:
                s = db.steps.c
                if conn.scalar(
                    sa.select(s.id).where(
                        s.organization_id == actor.organization_id,
                        s.run_id == run_id,
                        s.retry_step == retry_step,
                    )
                ):
                    return view(conn, actor, run_id)
            if not run["current"] or run["state"] not in (
                CaseState.PROCESSING,
                CaseState.NEEDS_INPUT,
            ):
                raise HTTPException(409, "Stale analysis")
            if retry_step is not None:
                if (
                    run["step_count"] != retry_step
                    or run["status"] != "failed"
                    or run["outcome"] != "unavailable"
                ):
                    raise HTTPException(409, "Retry unavailable")
            elif run["status"] != "paused" or (pause_after_route and run["step_count"]):
                return view(conn, actor, run_id)
            step(conn, actor, run, retry_step)
            retry_step = None
            data = view(conn, actor, run_id)
            if data["status"] != "paused" or pause_after_route:
                return data
    raise HTTPException(409, "Step limit reached")
