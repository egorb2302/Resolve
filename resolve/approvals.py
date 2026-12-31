import logging
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from pydantic import Field
from starlette.exceptions import HTTPException

from resolve import actions, analysis, approval_graph, crm, db, delivery, proposals, runs
from resolve.demo import Principal, scoped
from resolve.model import ACTION_TYPES
from resolve.states import Role

Record = dict[str, Any]
p, d, c = db.approvals.c, db.drafts.c, db.cases.c
EXPIRY_BATCH = 25
ExpiryCursor = tuple[datetime, UUID]


class Bound(proposals.Prepare):
    payload_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class Submission(Bound):
    demo_minute: bool = False


class Decision(Bound):
    decision: Literal["approve", "reject", "return"]
    reason: str = Field(default="", max_length=500)


class Reconcile(Bound):
    operation: Literal["confirm", "reopen"]
    external_id: str = Field(default="", max_length=80)


def conflict() -> HTTPException:
    return HTTPException(409, "Outdated or unavailable approval")


def audit(
    conn: sa.Connection, row: Record, kind: str, actor: Principal | None = None, reason: str = ""
) -> None:
    conn.execute(
        db.approval_events.insert().values(
            organization_id=row["organization_id"],
            approval_id=row["id"],
            actor_id=actor.user_id if actor else None,
            kind=kind,
            reason=reason.strip() or None,
        )
    )


def bind(row: Record, command: Bound) -> None:
    if row["revision"] != command.expected_revision or row["payload_hash"] != command.payload_hash:
        raise conflict()


def case_for(conn: sa.Connection, actor: Principal, case_id: UUID) -> Record:
    row = (
        conn.execute(
            sa.select(db.cases).where(c.id == case_id, scoped(db.cases, actor)).with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        raise HTTPException(404, "Case unavailable")
    return dict(row)


def checked(conn: sa.Connection, actor: Principal, case: Record, command: Bound) -> Record:
    draft = proposals.read(conn, actor, case["id"])
    if (
        not draft
        or draft["draft_revision"] != command.expected_revision
        or draft["payload_hash"] != command.payload_hash
    ):
        raise conflict()
    payload = draft["payload"]
    run = runs.find(conn, actor, draft["run_id"])
    if (
        not run["current"]
        or run["status"] != "finished"
        or run["result"]["requires_operator"]
        or crm.fingerprint(payload) != command.payload_hash
        or payload.get("sender_id") != str(case["sender_id"])
        or payload.get("action_type") != ACTION_TYPES.get(draft["route"])
        or draft["route"] != run["result"]["route"]
        or payload["fields"] != {f["field"]: f["value"] for f in run["result"]["fields"]}
        or draft["route"] == "Support"
        and payload.get("knowledge", {}).get("status") != "matched"
    ):
        raise conflict()
    team = conn.scalar(
        sa.select(d.team_id)
        .join(db.teams, db.teams.c.id == d.team_id)
        .where(d.id == draft["id"], scoped(db.drafts, actor), db.teams.c.name == draft["route"])
        .with_for_update(of=db.drafts)
    )
    if not team or str(team) != payload["target_id"] or case["team_id"] not in (None, team):
        raise conflict()
    return dict(draft, team_id=team, thread_id=run["thread_id"])


def require_grant(conn: sa.Connection, actor: Principal, case: Record, team: UUID) -> None:
    if not actions.lock_grant(conn, actor, team, triage=case["team_id"] is None):
        raise HTTPException(403, "Current membership and queue grant required")


def submit(conn: sa.Connection, actor: Principal, case_id: UUID, command: Submission) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Operator required")
    case = case_for(conn, actor, case_id)
    draft = checked(conn, actor, case, command)
    if case["state"] != "processing" or draft["status"] != "draft":
        raise conflict()
    require_grant(conn, actor, case, draft["team_id"])
    now = delivery.now(conn)
    row = dict(
        id=uuid4(),
        organization_id=actor.organization_id,
        case_id=case_id,
        proposal_id=draft["id"],
        team_id=draft["team_id"],
        sender_id=case["sender_id"],
        thread_id=draft["thread_id"],
        revision=command.expected_revision,
        payload_hash=command.payload_hash,
        action_kind=draft["payload"]["action_type"],
        submitted_by=actor.user_id,
        status="pending",
        submitted_at=now,
        expires_at=now + (timedelta(minutes=1) if command.demo_minute else timedelta(hours=24)),
    )
    conn.execute(db.approvals.insert().values(**row))
    conn.execute(
        db.cases.update()
        .where(c.id == case_id, c.organization_id == actor.organization_id)
        .values(team_id=row["team_id"], state="awaiting_approval")
    )
    update_draft(conn, row, "pending")
    approval_graph.advance(conn, row)
    audit(conn, row, "submitted", actor)
    return row


def update_draft(conn: sa.Connection, row: Record, status: str, **values: Any) -> None:
    where = sa.and_(d.organization_id == row["organization_id"], d.id == row["proposal_id"])
    data = conn.execute(sa.select(d.data).where(where).with_for_update()).scalar_one()
    conn.execute(db.drafts.update().where(where).values(data=dict(data, status=status, **values)))


def close(
    conn: sa.Connection, row: Record, status: str, actor: Principal | None = None, reason: str = ""
) -> None:
    approval_graph.advance(conn, row, status)
    now = delivery.now(conn)
    if status in ("approved", "returned", "rejected") and now >= row["expires_at"]:
        raise conflict()
    if not conn.scalar(
        db.approvals.update()
        .where(
            p.organization_id == row["organization_id"], p.id == row["id"], p.status == "pending"
        )
        .values(status=status, decided_at=now, decided_by=actor.user_id if actor else None)
        .returning(p.id)
    ):
        raise conflict()
    extra = {}
    if status == "approved" and actor:
        extra = {"approved_by": str(actor.user_id), "approved_hash": row["payload_hash"]}
    update_draft(conn, row, status, **extra)
    case_state = "processing" if status in ("returned", "superseded") else status
    if not conn.scalar(
        db.cases.update()
        .where(
            c.organization_id == row["organization_id"],
            c.id == row["case_id"],
            c.state == "awaiting_approval",
        )
        .values(state=case_state)
        .returning(c.id)
    ):
        raise conflict()
    audit(conn, row, status, actor, reason)


def expire_due(engine: sa.Engine, after: ExpiryCursor | None = None) -> ExpiryCursor | None:
    due = sa.and_(p.status == "pending", p.expires_at <= sa.func.clock_timestamp())
    query = sa.select(p.id, p.organization_id, p.expires_at).where(due)
    if after:
        query = query.where(sa.tuple_(p.expires_at, p.id) > sa.tuple_(*after))
    with engine.connect() as conn:
        candidates = conn.execute(query.order_by(p.expires_at, p.id).limit(EXPIRY_BATCH)).all()
    o = db.organizations.c
    for key, org, _ in candidates:
        try:
            with engine.begin() as conn:
                if not conn.scalar(
                    sa.select(o.id).where(o.id == org).with_for_update(skip_locked=True)
                ):
                    continue
                row = (
                    conn.execute(
                        sa.select(db.approvals)
                        .where(p.id == key, p.organization_id == org, due)
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                if row:
                    close(conn, dict(row), "expired")
        except Exception as exc:
            logging.warning("Approval expiry deferred (%s)", type(exc).__name__)
    if len(candidates) == EXPIRY_BATCH:
        return candidates[-1].expires_at, candidates[-1].id
    return None


def current(conn: sa.Connection, actor: Principal, case_id: UUID) -> Record | None:
    row = (
        conn.execute(
            sa.select(db.approvals)
            .join(db.cases, c.id == p.case_id)
            .where(p.case_id == case_id, scoped(db.approvals, actor), scoped(db.cases, actor))
            .order_by(p.revision.desc())
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        return None
    record = dict(row)
    if record["status"] == "pending" and record["expires_at"] <= delivery.now(conn):
        close(conn, record, "expired")
        return current(conn, actor, case_id)
    return record


def view(conn: sa.Connection, actor: Principal, case_id: UUID) -> Record:
    row = current(conn, actor, case_id)
    if not row:
        raise HTTPException(404, "Approval unavailable")
    e, a = db.approval_events.c, db.actions.c
    events = conn.execute(
        sa.select(e.kind, e.actor_id, e.reason, e.created_at)
        .where(e.organization_id == actor.organization_id, e.approval_id == row["id"])
        .order_by(e.created_at, e.id)
    ).mappings()
    action = (
        conn.execute(
            sa.select(a.id, a.state, a.external_id).where(
                a.organization_id == actor.organization_id,
                a.proposal_id == row["proposal_id"],
                a.target_id == row["team_id"],
            )
        )
        .mappings()
        .one_or_none()
    )
    draft = proposals.read(conn, actor, case_id)
    if (
        not draft
        or draft["id"] != row["proposal_id"]
        or draft["payload_hash"] != row["payload_hash"]
        or crm.fingerprint(draft["payload"]) != row["payload_hash"]
    ):
        draft = None
    sender = conn.scalar(
        sa.select(db.users.c.name).where(
            db.users.c.organization_id == actor.organization_id, db.users.c.id == row["sender_id"]
        )
    )
    verification = None
    if action and action["state"] == "reconciliation_required" and actor.role == Role.OPERATOR:
        verification = inspect_result(conn, actions.load(conn, actor.organization_id, action["id"]))
    return dict(
        row,
        available_until=min(row["expires_at"], actor.expires_at),
        events=[dict(item) for item in events],
        verification=verification,
        sender=sender,
        draft=draft,
        action=dict(action) if action else None,
    )


def decide(conn: sa.Connection, actor: Principal, case_id: UUID, command: Decision) -> Record:
    if actor.role != Role.APPROVER:
        raise HTTPException(403, "Approver required")
    case = case_for(conn, actor, case_id)
    row = current(conn, actor, case_id)
    if not row or row["status"] != "pending" or case["state"] != "awaiting_approval":
        raise conflict()
    bind(row, command)
    draft = checked(conn, actor, case, command)
    if (
        draft["id"] != row["proposal_id"]
        or draft["status"] != "pending"
        or draft["team_id"] != row["team_id"]
        or case["team_id"] != row["team_id"]
        or case["sender_id"] != row["sender_id"]
        or row["action_kind"] != draft["payload"]["action_type"]
        or row["submitted_by"] == actor.user_id
    ):
        raise conflict()
    if command.decision == "return" and not command.reason.strip():
        raise HTTPException(422, "Reason required")
    require_grant(conn, actor, case, row["team_id"])
    status = {"approve": "approved", "reject": "rejected", "return": "returned"}[command.decision]
    close(conn, row, status, actor, command.reason)
    if status == "approved":
        try:
            actions.enqueue(conn, actor.organization_id, row["proposal_id"])
        except actions.InvalidAction:
            raise conflict() from None
    return view(conn, actor, case_id)


def revise(conn: sa.Connection, actor: Principal, case_id: UUID, command: Bound) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Operator required")
    case = case_for(conn, actor, case_id)
    row = current(conn, actor, case_id)
    if not row or row["status"] not in ("pending", "expired", "rejected", "returned"):
        raise conflict()
    bind(row, command)
    if case["team_id"] != row["team_id"] or case["sender_id"] != row["sender_id"]:
        raise conflict()
    require_grant(conn, actor, case, row["team_id"])
    if row["status"] == "pending":
        close(conn, row, "superseded", actor)
    else:
        conn.execute(db.approvals.update().where(p.id == row["id"]).values(status="superseded"))
        update_draft(conn, row, "superseded")
        audit(conn, row, "superseded", actor)
    return restart(conn, actor, case_id)


def restart(conn: sa.Connection, actor: Principal, case_id: UUID) -> Record:
    conn.execute(
        db.cases.update()
        .where(c.id == case_id, scoped(db.cases, actor))
        .values(state="processing", knowledge_revision=c.knowledge_revision + 1)
    )
    return analysis.analyze(conn, actor, case_id, scoped(db.cases, actor))


def inspect_result(conn: sa.Connection, action: Record) -> Record:
    try:
        expected = actions.record(conn, action)
    except actions.InvalidAction:
        raise conflict() from None
    r = db.crm.c
    found = (
        conn.execute(
            sa.select(db.crm)
            .where(
                r.organization_id == action["organization_id"], r.reference == expected["reference"]
            )
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    status = (
        "absent"
        if not found
        else "matched"
        if all(found[key] == value for key, value in expected.items())
        else "conflict"
    )
    return {"reference": expected["reference"], "status": status}


def reconcile(conn: sa.Connection, actor: Principal, case_id: UUID, command: Reconcile) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Operator required")
    case = case_for(conn, actor, case_id)
    row = current(conn, actor, case_id)
    if (
        not row
        or case["state"] != "reconciliation_required"
        or row["status"] != "approved"
        or case["team_id"] != row["team_id"]
        or case["sender_id"] != row["sender_id"]
    ):
        raise conflict()
    bind(row, command)
    require_grant(conn, actor, case, row["team_id"])
    action_id = conn.scalar(
        sa.select(db.actions.c.id).where(
            db.actions.c.organization_id == actor.organization_id,
            db.actions.c.proposal_id == row["proposal_id"],
            db.actions.c.state == "reconciliation_required",
        )
    )
    if not action_id:
        raise conflict()
    action = actions.load(conn, actor.organization_id, action_id)
    if (
        action["payload_hash"] != row["payload_hash"]
        or action["target_id"] != row["team_id"]
        or action["revision"] != row["revision"]
        or action["action_kind"] != row["action_kind"]
    ):
        raise conflict()
    expected = inspect_result(conn, action)
    found = expected["status"] == "matched"
    if command.operation == "confirm":
        if not found or command.external_id != expected["reference"]:
            raise conflict()
        status = "completed"
        actions.transition(conn, action, status, expected["reference"])
    else:
        if expected["status"] != "absent" or command.external_id:
            raise conflict()
        status = "cancelled"
        actions.transition(conn, action, status)
    audit(conn, row, "reconciled" if found else "absence_confirmed", actor)
    return {"state": status, "external_id": expected["reference"] if found else None}
