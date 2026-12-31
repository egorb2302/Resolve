from dataclasses import dataclass
from datetime import datetime, timedelta
from random import uniform
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from starlette.exceptions import HTTPException

from resolve import actions, analysis, db
from resolve.demo import Workspace

LIMIT = 3
LEASE = timedelta(seconds=30)
REOFFER = timedelta(seconds=45)
o = db.outbox.c


class UnknownResult(Exception):
    pass


@dataclass(frozen=True)
class Lease:
    event: UUID
    token: UUID


def now(conn: sa.Connection) -> datetime:
    value: datetime = conn.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
    return value


def available(at: datetime) -> sa.ColumnElement[bool]:
    return sa.and_(
        o.outcome.is_(None),
        o.available_at <= at,
        sa.or_(o.lease_until.is_(None), o.lease_until <= at),
    )


def reserve(conn: sa.Connection) -> UUID | None:
    at = now(conn)
    org = db.organizations.c
    event: UUID | None = conn.scalar(
        sa.select(o.id)
        .join(db.organizations, org.id == o.organization_id)
        .where(available(at), o.publish_after <= at, org.expires_at > at)
        .order_by(o.publish_after, o.created_at, o.id)
        .limit(1)
        .with_for_update(of=db.outbox, skip_locked=True)
    )
    if event:
        conn.execute(db.outbox.update().where(o.id == event).values(publish_after=at + REOFFER))
    return event


def locked(conn: sa.Connection, event: UUID) -> dict[str, Any] | None:
    owner = conn.scalar(sa.select(o.organization_id).where(o.id == event, o.outcome.is_(None)))
    if not owner or not actions.lock_active(conn, owner):
        return None
    row = (
        conn.execute(
            sa.select(db.outbox)
            .where(o.id == event, o.organization_id == owner, o.outcome.is_(None))
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def finish(
    conn: sa.Connection,
    event: dict[str, Any],
    outcome: str,
    reason: str | None = None,
    reference: str | None = None,
) -> str:
    due = now(conn)
    if outcome == "retry_wait":
        due += timedelta(seconds=2 ** (event["attempts"] - 1) + uniform(0, 0.5))
    if event["action_id"]:
        action = actions.load(conn, event["organization_id"], event["action_id"])
        actions.transition(conn, action, outcome, reference)
    elif outcome == "failed":
        org = event["organization_id"]
        m, c = db.messages.c, db.cases.c
        case = conn.scalar(
            sa.select(m.case_id).where(m.organization_id == org, m.id == event["message_id"])
        )
        workspace = Workspace(org)
        if (
            case
            and analysis.latest_message(conn, org, case) == event["message_id"]
            and not analysis.latest(conn, workspace, case, analysis.snapshot(conn, workspace, case))
        ):
            conn.execute(
                db.cases.update()
                .where(
                    c.organization_id == org,
                    c.id == case,
                    c.state.in_(["received", "processing", "needs_input"]),
                )
                .values(state="failed")
            )
    conn.execute(
        db.outbox.update()
        .where(o.id == event["id"])
        .values(
            outcome=None if outcome == "retry_wait" else outcome,
            last_error=reason,
            lease_token=None,
            lease_until=None,
            available_at=due,
            publish_after=due,
        )
    )
    return outcome


def claim(conn: sa.Connection, event: UUID) -> Lease | None:
    job = locked(conn, event)
    at = now(conn)
    if not job or job["available_at"] > at or (job["lease_until"] and job["lease_until"] > at):
        return None
    if job["attempts"] >= LIMIT:
        finish(conn, job, "failed", "lease_exhausted")
        return None
    if job["action_id"]:
        action = actions.load(conn, job["organization_id"], job["action_id"])
        if action["state"] not in ("queued", "retry_wait", "executing"):
            conn.execute(db.outbox.update().where(o.id == event).values(outcome=action["state"]))
            return None
        try:
            actions.validate(conn, action, at)
        except actions.InvalidAction:
            finish(conn, job, "cancelled", "invalid_approval")
            return None
        actions.transition(conn, action, "executing")
    token = uuid4()
    conn.execute(
        db.outbox.update()
        .where(o.id == event)
        .values(
            attempts=o.attempts + 1,
            lease_token=token,
            lease_until=at + LEASE,
            publish_after=at + LEASE,
        )
    )
    return Lease(event, token)


def perform(conn: sa.Connection, job: dict[str, Any]) -> str | None:
    org = job["organization_id"]
    if job["action_id"]:
        action = actions.load(conn, org, job["action_id"])
        actions.validate(conn, action, now(conn))
        if action["state"] != "executing":
            raise actions.InvalidAction
        return actions.create_record(conn, action)
    m = db.messages.c
    case = conn.execute(
        sa.select(m.case_id).where(m.organization_id == org, m.id == job["message_id"])
    ).scalar_one()
    analysis.process(conn, Workspace(org), case, db.cases.c.organization_id == org)
    return None


def complete(conn: sa.Connection, lease: Lease) -> str:
    job = locked(conn, lease.event)
    if not job or job["lease_token"] != lease.token or job["lease_until"] <= now(conn):
        return "ignored"
    try:
        with conn.begin_nested():
            reference = perform(conn, job)
    except actions.InvalidAction:
        return finish(conn, job, "cancelled", "invalid_approval")
    except UnknownResult:
        return finish(conn, job, "reconciliation_required", "unknown_result")
    except (TimeoutError, ConnectionError, sa.exc.OperationalError):
        return finish(
            conn, job, "retry_wait" if job["attempts"] < LIMIT else "failed", "temporary_failure"
        )
    except HTTPException:
        return finish(conn, job, "cancelled", "case_unavailable")
    except (ValueError, TypeError, KeyError, sa.exc.DataError, sa.exc.IntegrityError):
        return finish(conn, job, "failed", "invalid_data")
    return finish(conn, job, "completed", reference=reference)


def handle(engine: sa.Engine, event: UUID) -> str:
    with engine.begin() as conn:
        lease = claim(conn, event)
    if lease is None:
        return "ignored"
    with engine.begin() as conn:
        return complete(conn, lease)
