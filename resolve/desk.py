import asyncio
import hashlib
from collections.abc import AsyncGenerator
from datetime import timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field
from starlette.exceptions import HTTPException

from resolve import analysis, approvals, db, demo, proposals
from resolve.states import Role

Record = dict[str, Any]
q, c, e = db.clarifications.c, db.cases.c, db.desk_events.c


class Ask(proposals.Prepare):
    body: str = Field(min_length=1, max_length=1000)


def bootstrap(conn: sa.Connection) -> Record:
    result = demo.create_demo(conn, english=True)
    token = str(result["access_token"])
    sender = demo.lookup(conn, token)
    assert sender
    org = sender.organization_id
    m = db.memberships.c
    uid = conn.scalar(
        sa.select(m.user_id).where(m.organization_id == org, m.triage, m.role == Role.OPERATOR)
    )
    conn.execute(
        db.sessions.update().where(db.sessions.c.organization_id == org).values(user_id=uid)
    )
    operator = demo.lookup(conn, token)
    assert operator
    for key in conn.scalars(sa.select(c.id).where(c.organization_id == org)):
        analysis.analyze(conn, operator, key, demo.scoped(db.cases, operator))
    return result


def pending(conn: sa.Connection, actor: demo.Principal, key: UUID) -> Record | None:
    row = (
        conn.execute(
            sa.select(db.clarifications).where(
                q.organization_id == actor.organization_id, q.case_id == key, q.closed_at.is_(None)
            )
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def ask(conn: sa.Connection, actor: demo.Principal, key: UUID, command: Ask) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Operator required")
    case = approvals.case_for(conn, actor, key)
    current = analysis.latest(conn, actor, key, analysis.snapshot(conn, actor, key))
    previous = approvals.current(conn, actor, key)
    if (
        not current
        or current["revision"] != command.expected_revision
        or case["state"] not in ("processing", "needs_input")
        or pending(conn, actor, key)
        or previous
        and previous["status"] != "superseded"
    ):
        raise approvals.conflict()
    if not command.body.strip():
        raise HTTPException(422, "Enter a question")
    if case["team_id"]:
        approvals.require_grant(conn, actor, case, case["team_id"])
    else:
        m = db.memberships.c
        if not conn.scalar(
            sa.select(m.user_id)
            .where(
                m.user_id == actor.user_id,
                m.organization_id == actor.organization_id,
                m.role == Role.OPERATOR,
                m.triage,
            )
            .with_for_update(read=True)
        ):
            raise HTTPException(403, "Triage access required")
    conn.execute(
        db.clarifications.insert().values(
            organization_id=actor.organization_id,
            actor_id=actor.user_id,
            case_id=key,
            revision=command.expected_revision,
            body=command.body.strip(),
        )
    )
    conn.execute(db.cases.update().where(c.id == key).values(state="needs_input"))
    return {"waiting": True}


def cursor(conn: sa.Connection, actor: demo.Principal) -> int:
    return int(
        conn.scalar(sa.select(sa.func.max(e.id)).where(e.organization_id == actor.organization_id))
        or 0
    )


def overview(conn: sa.Connection, actor: demo.Principal, rows: list[Record]) -> Record:
    org = actor.organization_id
    m, u = db.messages.c, db.users.c
    for row in rows:
        key = row["id"]
        sender, received, uid = conn.execute(
            sa.select(u.name, m.received_at, m.sender_id)
            .join(db.users, u.id == m.sender_id)
            .where(m.organization_id == org, m.case_id == key)
            .order_by(m.received_at, m.id)
            .limit(1)
        ).one()
        result = analysis.latest(conn, actor, key, analysis.snapshot(conn, actor, key)) or {}
        team = row["team"] or result.get("route")
        editor = result.get("edited_by")
        owner = (
            conn.scalar(sa.select(u.name).where(u.organization_id == org, u.id == UUID(editor)))
            if editor
            else None
        )
        row.update(
            sender=sender,
            sender_id=uid,
            received_at=received,
            owner=owner,
            team=team,
            due_at=received
            + timedelta(hours={"Sales": 4, "Support": 2, "Operations": 8}.get(team or "", 4)),
            risk="High"
            if row["possible_duplicate"] or result.get("issues") or row["queue"] == "Failed"
            else "Normal",
            waiting=bool(pending(conn, actor, key)),
            analysis=result or None,
        )
    return {
        "rows": rows,
    }


def visibility(conn: sa.Connection, actor: demo.Principal) -> str:
    grants = db.grants.c
    teams = conn.scalars(
        sa.select(grants.team_id)
        .where(grants.organization_id == actor.organization_id, grants.user_id == actor.user_id)
        .order_by(grants.team_id)
    )
    cases = conn.scalars(sa.select(c.id).where(demo.scoped(db.cases, actor)).order_by(c.id))
    return hashlib.sha256(
        "|".join(map(str, [actor.user_id, actor.role, *teams, *cases])).encode()
    ).hexdigest()


def batch(
    engine: sa.Engine, token: str, account: UUID, role: Role, cursor: int, scope: str | None = None
) -> list[int] | None:
    with engine.begin() as conn:
        actor = demo.lookup(conn, token)
        if not actor or actor.user_id != account or actor.role != role:
            return None
        if scope is not None and visibility(conn, actor) != scope:
            return None
        return list(
            conn.scalars(
                sa.select(e.id)
                .join(db.cases, c.id == e.case_id)
                .where(
                    e.organization_id == actor.organization_id,
                    e.id > cursor,
                    demo.scoped(db.cases, actor),
                )
                .order_by(e.id)
                .limit(100)
            )
        )


async def stream(
    engine: sa.Engine, token: str, actor: demo.Principal, cursor: int, scope: str | None = None
) -> AsyncGenerator[str]:
    yield "retry: 1500\n\n"
    while True:
        ids = await asyncio.to_thread(
            batch, engine, token, actor.user_id, actor.role, cursor, scope
        )
        if ids is None:
            yield "event: session\ndata: changed\n\n"
            return
        if ids:
            cursor = ids[-1]
            yield f"id: {cursor}\nevent: refresh\ndata: {cursor}\n\n"
        else:
            yield ": alive\n\n"
        await asyncio.sleep(1)
