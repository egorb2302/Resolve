import hashlib
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from starlette.exceptions import HTTPException

from resolve import db, intake, model
from resolve.classifier import MAX_INPUT, RULES_VERSION, Source, Topic, classify, limit_result
from resolve.demo import Principal, Workspace
from resolve.states import CaseState, Role


def sources_of(messages: list[dict[str, Any]]) -> list[Source]:
    sources = []
    for message in messages:
        sources.append(Source(message["id"], "message", message["original"]))
        for file in message["attachments"]:
            sources.append(
                Source(file["id"], "attachment", file["normalized"] or "", file["parse_status"])
            )
    return sources


def snapshot(conn: sa.Connection, actor: Workspace, case_id: UUID) -> str:
    c = db.cases.c
    refresh = conn.scalar(
        sa.select(c.knowledge_revision).where(
            c.organization_id == actor.organization_id, c.id == case_id
        )
    )
    return _snapshot(conn, actor, case_id, refresh or 0)


def _snapshot(conn: sa.Connection, actor: Workspace, case_id: UUID, refresh: int) -> str:
    m = db.messages.c
    digest = hashlib.sha256(RULES_VERSION.encode())
    if refresh:
        digest.update(f":kb:{refresh}:".encode())
    ids = (
        sa.select(m.id)
        .where(m.organization_id == actor.organization_id, m.case_id == case_id)
        .order_by(m.received_at, m.id)
    )
    for identifier in conn.scalars(ids):
        digest.update(identifier.bytes)
    return digest.hexdigest()


def latest(conn: sa.Connection, actor: Workspace, case_id: UUID, key: str) -> dict[str, Any] | None:
    a = db.analyses.c
    row = conn.execute(
        sa.select(a.result).where(
            a.organization_id == actor.organization_id, a.case_id == case_id, a.input_hash == key
        )
    ).one_or_none()
    return dict(row.result) if row else None


def latest_message(conn: sa.Connection, org: UUID, case_id: UUID) -> UUID | None:
    m = db.messages.c
    result: UUID | None = conn.scalar(
        sa.select(m.id)
        .where(m.organization_id == org, m.case_id == case_id)
        .order_by(m.received_at.desc(), m.id.desc())
        .limit(1)
    )
    return result


def retryable(conn: sa.Connection, actor: Principal, case_id: UUID) -> bool:
    o = db.outbox.c
    message = latest_message(conn, actor.organization_id, case_id)
    return bool(
        message
        and conn.scalar(
            sa.select(o.id).where(
                o.organization_id == actor.organization_id,
                o.message_id == message,
                o.outcome == "failed",
                o.kind.in_(["analyze", "manual_review"]),
            )
        )
        and latest(conn, actor, case_id, snapshot(conn, actor, case_id)) is None
    )


def analyze(
    conn: sa.Connection, actor: Principal, case_id: UUID, scope: sa.ColumnElement[bool]
) -> dict[str, Any]:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Permission denied")
    return process(conn, actor, case_id, scope)


def carry_edits(
    conn: sa.Connection,
    actor: Workspace,
    case_id: UUID,
    sources: list[Source],
    result: dict[str, Any],
) -> None:
    a = db.analyses.c
    previous = conn.scalar(
        sa.select(a.result)
        .where(a.organization_id == actor.organization_id, a.case_id == case_id)
        .order_by(a.revision.desc())
        .limit(1)
    )
    if not previous or not previous.get("edited_by") or not sources:
        return
    boundary = previous.get("resolved_through")
    if previous.get("resolved_issues") and boundary:
        split = next((i for i, s in enumerate(sources) if str(s.id) == boundary), None)
        if split is not None:
            end = next(
                (i for i in range(split + 1, len(sources)) if sources[i].kind == "message"),
                len(sources),
            )
            fresh = sources[end:]
            if fresh and all(
                s.kind == "message" and not any(ch.isdigit() or ch in "$€₽" for ch in s.text)
                for s in fresh
            ):
                original = classify(sources[:end]).model_dump(mode="json")
                if all(result[k] == v for k, v in original.items()) and not result.get("model"):
                    result.update(previous)
                    return
    if previous["route"] != result["route"] and result["route"] != Topic.MANUAL:
        result.update(route="Manual", requires_operator=True)
        result["issues"].append("multiple_topics")
        return
    order = {str(s.id): i for i, s in enumerate(sources)}
    for edit in previous["fields"]:
        if not edit.get("edited_by"):
            continue
        name = edit["field"]
        matches = [f for f in result["fields"] if f["field"] == name]
        if any(
            f["value"] != edit["value"] and order[f["source_id"]] > order[edit["source_id"]]
            for f in matches
        ):
            issue = "conflict:" + name
            if issue not in result["issues"]:
                result["issues"].append(issue)
            result.update(route="Manual", requires_operator=True)
            continue
        result["fields"] = [f for f in result["fields"] if f["field"] != name] + [edit]
        result["missing"] = [k for k in result["missing"] if k != name]
        result["edited_by"] = previous["edited_by"]
        result["model"] = None
    result["requires_operator"] = bool(result["missing"] or result["issues"])


def process(
    conn: sa.Connection, actor: Workspace, case_id: UUID, scope: sa.ColumnElement[bool]
) -> dict[str, Any]:
    where = sa.and_(
        scope, db.cases.c.id == case_id, db.cases.c.organization_id == actor.organization_id
    )
    case = conn.execute(
        sa.select(db.cases.c.state, db.cases.c.knowledge_revision).where(where).with_for_update()
    ).one_or_none()
    if not case:
        raise HTTPException(404, "Case not found")
    state, refresh = case
    if (
        state == CaseState.FAILED
        and isinstance(actor, Principal)
        and retryable(conn, actor, case_id)
    ):
        state = CaseState.PROCESSING
    if state not in (CaseState.RECEIVED, CaseState.PROCESSING, CaseState.NEEDS_INPUT):
        raise HTTPException(409, "Analysis unavailable in this state")
    key = _snapshot(conn, actor, case_id, refresh)
    cached = latest(conn, actor, case_id, key)
    if cached:
        return cached
    if refresh:
        prior = latest(conn, actor, case_id, _snapshot(conn, actor, case_id, refresh - 1))
        if prior and prior.get("edited_by"):
            return store(conn, actor, case_id, key, prior)
    m, f = db.messages.c, db.attachments.c
    criteria = sa.and_(m.organization_id == actor.organization_id, m.case_id == case_id)
    count, length = conn.execute(
        sa.select(sa.func.count(), sa.func.sum(sa.func.length(m.original))).where(criteria)
    ).one()
    files, size = conn.execute(
        sa.select(sa.func.count(), sa.func.sum(sa.func.length(f.normalized))).where(
            f.organization_id == actor.organization_id,
            f.message_id.in_(sa.select(m.id).where(criteria)),
        )
    ).one()
    if count + files > 64 or (length or 0) + (size or 0) > MAX_INPUT:
        sources = []
        rules = limit_result()
    else:
        sources = sources_of(intake.history(conn, actor, case_id))
        rules = classify(sources)
    comparison = model.replay(sources, rules)
    if comparison and not comparison.suggestion:
        rules.requires_operator = True
        rules.issues.append("model_review")
        rules.route = Topic.MANUAL
    result = dict(
        rules.model_dump(mode="json"),
        rules_version=RULES_VERSION,
        model=comparison.model_dump(mode="json") if comparison else None,
    )
    carry_edits(conn, actor, case_id, sources, result)
    if state != CaseState.NEEDS_INPUT:
        next_state = CaseState.NEEDS_INPUT if result["requires_operator"] else CaseState.PROCESSING
        conn.execute(db.cases.update().where(where).values(state=next_state))
    return store(conn, actor, case_id, key, result)


def store(
    conn: sa.Connection, actor: Workspace, case_id: UUID, key: str, data: dict[str, Any]
) -> dict[str, Any]:
    a = db.analyses.c
    last = conn.scalar(
        sa.select(sa.func.max(a.revision)).where(
            a.organization_id == actor.organization_id, a.case_id == case_id
        )
    )
    result = dict(data, revision=(last or 0) + 1)
    c, t = db.cases.c, db.teams.c
    team = conn.scalar(
        sa.select(c.team_id).where(c.id == case_id, c.organization_id == actor.organization_id)
    )
    if team is None:
        team = conn.scalar(
            sa.select(t.id).where(
                t.organization_id == actor.organization_id, t.name == data["route"]
            )
        )
    conn.execute(
        db.analyses.insert().values(
            team_id=team,
            organization_id=actor.organization_id,
            case_id=case_id,
            revision=result["revision"],
            input_hash=key,
            result=result,
        )
    )
    return result
