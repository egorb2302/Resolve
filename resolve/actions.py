from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from resolve import analysis, crm, db, knowledge
from resolve.demo import Principal, Workspace
from resolve.model import ACTION_TYPES
from resolve.states import CaseState, Role

Record = dict[str, Any]


class InvalidAction(Exception):
    pass


def lock_grant(conn: sa.Connection, actor: Principal, team: UUID, triage: bool = False) -> bool:
    m, g = db.memberships.c, db.grants.c
    query = (
        sa.select(m.user_id)
        .join(db.grants, sa.and_(g.user_id == m.user_id, g.organization_id == m.organization_id))
        .where(
            m.organization_id == actor.organization_id,
            m.user_id == actor.user_id,
            m.role == actor.role,
            g.team_id == team,
        )
    )
    if triage:
        query = query.where(m.triage)
    return bool(conn.scalar(query.with_for_update(read=True)))


def authorized(conn: sa.Connection, org: UUID, proposal_id: UUID, now: datetime) -> Record:
    d, r, c, t = db.drafts.c, db.runs.c, db.cases.c, db.teams.c
    row = conn.execute(
        sa.select(
            d.data,
            d.created_at,
            d.team_id,
            d.payload_hash,
            r.case_id,
            r.revision,
            c.sender_id,
            t.name,
        )
        .select_from(db.drafts)
        .join(db.runs, sa.and_(r.organization_id == org, r.id == d.run_id))
        .join(db.cases, sa.and_(c.organization_id == org, c.id == r.case_id))
        .join(db.teams, sa.and_(t.organization_id == org, t.id == d.team_id))
        .where(
            d.organization_id == org,
            d.id == proposal_id,
            c.team_id == d.team_id,
            r.status == "finished",
            c.state.in_([CaseState.APPROVED, CaseState.RETRY_WAIT, CaseState.EXECUTING]),
        )
        .with_for_update(of=[db.cases, db.drafts])
    ).one_or_none()
    if not row:
        raise InvalidAction
    current = analysis.latest(
        conn, Workspace(org), row.case_id, analysis.snapshot(conn, Workspace(org), row.case_id)
    )
    data = row.data
    payload = data.get("payload")
    p = db.approvals.c
    approval = conn.execute(
        sa.select(db.approvals)
        .where(
            p.organization_id == org,
            p.proposal_id == proposal_id,
            p.case_id == row.case_id,
            p.revision == row.revision,
            p.status == "approved",
            p.team_id == row.team_id,
            p.sender_id == row.sender_id,
            p.payload_hash == row.payload_hash,
            p.action_kind == ACTION_TYPES.get(row.name),
            p.decided_at < p.expires_at,
            p.submitted_at >= row.created_at,
            p.submitted_at <= row.created_at + timedelta(hours=24),
        )
        .with_for_update()
    ).one_or_none()
    if not approval:
        raise InvalidAction
    expires = approval.decided_at + timedelta(hours=24)
    if (
        data.get("status") != "approved"
        or data.get("route") != row.name
        or not current
        or current["route"] != row.name
        or current["requires_operator"]
        or current["revision"] != row.revision
        or data.get("draft_revision") != row.revision
        or not isinstance(payload, dict)
        or payload.get("action_type") != approval.action_kind
        or payload.get("fields") != {f["field"]: f["value"] for f in current["fields"]}
        or payload.get("target_id") != str(row.team_id)
        or payload.get("sender_id") != str(row.sender_id)
        or crm.fingerprint(payload) != row.payload_hash
        or data.get("approved_hash") != row.payload_hash
        or expires <= now
    ):
        raise InvalidAction
    try:
        approver = UUID(str(data.get("approved_by")))
    except ValueError:
        raise InvalidAction from None
    if approver != approval.decided_by or approver == approval.submitted_by:
        raise InvalidAction
    reviewer = Principal(org, approver, Role.APPROVER, expires)
    if not lock_grant(conn, reviewer, row.team_id):
        raise InvalidAction
    if row.name == "Support":
        source = knowledge.search_kb(conn, reviewer, row.case_id, current)
        if source["status"] != "matched" or source != payload.get("knowledge"):
            raise InvalidAction
    return dict(
        organization_id=org,
        proposal_id=proposal_id,
        revision=row.revision,
        action_kind=approval.action_kind,
        target_id=row.team_id,
        approved_by=approver,
        payload_hash=row.payload_hash,
        expires_at=expires,
    )


def lock_active(conn: sa.Connection, org: UUID) -> bool:
    o = db.organizations.c
    expires = conn.scalar(sa.select(o.expires_at).where(o.id == org).with_for_update())
    return bool(expires and expires > conn.scalar(sa.select(sa.func.clock_timestamp())))


def enqueue(conn: sa.Connection, org: UUID, proposal_id: UUID) -> UUID:
    if not lock_active(conn, org):
        raise InvalidAction
    values = authorized(conn, org, proposal_id, conn.scalar(sa.select(sa.func.clock_timestamp())))
    action_id = uuid4()
    created = conn.scalar(
        insert(db.actions)
        .values(id=action_id, **values)
        .on_conflict_do_nothing(constraint="uq_business_action")
        .returning(db.actions.c.id)
    )
    if not created:
        a = db.actions.c
        existing: UUID = conn.execute(
            sa.select(a.id).where(*(a[key] == value for key, value in values.items()))
        ).scalar_one()
        return existing
    conn.execute(
        db.outbox.insert().values(organization_id=org, kind="execute", action_id=action_id)
    )
    return action_id


def load(conn: sa.Connection, org: UUID, action_id: UUID) -> Record:
    a, d, r = db.actions.c, db.drafts.c, db.runs.c
    row = (
        conn.execute(
            sa.select(db.actions, r.case_id)
            .select_from(db.actions)
            .join(db.drafts, sa.and_(d.organization_id == org, d.id == a.proposal_id))
            .join(db.runs, sa.and_(r.organization_id == org, r.id == d.run_id))
            .where(a.organization_id == org, a.id == action_id)
            .with_for_update(of=db.actions)
        )
        .mappings()
        .one()
    )
    return dict(row)


def validate(conn: sa.Connection, action: Record, now: datetime) -> None:
    expected = authorized(conn, action["organization_id"], action["proposal_id"], now)
    if any(action[key] != value for key, value in expected.items()):
        raise InvalidAction


def transition(
    conn: sa.Connection, action: Record, state: str, reference: str | None = None
) -> None:
    org = action["organization_id"]
    a, c = db.actions.c, db.cases.c
    conn.execute(
        db.actions.update()
        .where(a.id == action["id"], a.organization_id == org)
        .values(state=state, external_id=reference)
    )
    if state == "cancelled":
        approval = conn.scalar(
            db.approvals.update()
            .where(
                db.approvals.c.organization_id == org,
                db.approvals.c.proposal_id == action["proposal_id"],
                db.approvals.c.status == "approved",
            )
            .values(status="superseded")
            .returning(db.approvals.c.id)
        )
        if approval:
            conn.execute(
                db.approval_events.insert().values(
                    organization_id=org, approval_id=approval, kind="cancelled"
                )
            )
        d = db.drafts.c
        data = conn.execute(
            sa.select(d.data)
            .where(d.organization_id == org, d.id == action["proposal_id"])
            .with_for_update()
        ).scalar_one()
        if data.get("status") == "approved" and data.get("draft_revision") == action["revision"]:
            conn.execute(
                db.drafts.update()
                .where(d.organization_id == org, d.id == action["proposal_id"])
                .values(data=dict(data, status="superseded"))
            )
        revisions = db.analyses.c
        newest = conn.scalar(
            sa.select(sa.func.max(revisions.revision)).where(
                revisions.organization_id == org, revisions.case_id == action["case_id"]
            )
        )
        if newest != action["revision"]:
            return
        conn.execute(
            db.cases.update()
            .where(c.organization_id == org, c.id == action["case_id"])
            .values(knowledge_revision=c.knowledge_revision + 1)
        )
    conn.execute(
        db.cases.update()
        .where(
            c.organization_id == org,
            c.id == action["case_id"],
            c.state.in_(
                [
                    CaseState.APPROVED,
                    CaseState.RETRY_WAIT,
                    CaseState.EXECUTING,
                    CaseState.RECONCILIATION_REQUIRED,
                ]
            ),
        )
        .values(state=CaseState.PROCESSING if state == "cancelled" else state)
    )


def record(conn: sa.Connection, action: Record) -> Record:
    org = action["organization_id"]
    c, d = db.cases.c, db.drafts.c
    case = conn.execute(
        sa.select(c.sender_id, c.number).where(c.organization_id == org, c.id == action["case_id"])
    ).one()
    data = conn.execute(
        sa.select(d.data).where(d.organization_id == org, d.id == action["proposal_id"])
    ).scalar_one()
    payload = data["payload"]
    if (
        crm.fingerprint(payload) != action["payload_hash"]
        or payload["sender_id"] != str(case.sender_id)
        or payload["target_id"] != str(action["target_id"])
        or payload["action_type"] != action["action_kind"]
    ):
        raise InvalidAction
    fields = payload["fields"]
    kind, prefix, keys = {
        "create_lead": ("lead", "L", ("service", "volume", "deadline", "year")),
        "create_ticket": ("ticket", "T", ("product", "version", "symptom")),
        "create_review_task": ("review_task", "V", ("supplier", "invoice_number", "invoice_date")),
    }[action["action_kind"]]
    return dict(
        organization_id=org,
        team_id=action["target_id"],
        sender_id=case.sender_id,
        kind=kind,
        reference=f"{prefix}-{action['id'].hex}",
        summary=" · ".join([case.number, *(fields[k] for k in keys if k in fields)]),
        amount=Decimal(fields["amount"]) if "amount" in fields else None,
        currency=fields.get("currency"),
    )


def create_record(conn: sa.Connection, action: Record) -> str:
    values = record(conn, action)
    conn.execute(db.crm.insert().values(**values))
    return str(values["reference"])
