from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from starlette.exceptions import HTTPException

from resolve import db, demo
from resolve.demo import Principal
from resolve.states import CaseState, Role
from resolve.uploads import MAX_PAGES, Parsed, Payload, normalize, parse


class StaleReply(HTTPException):
    def __init__(self) -> None:
        super().__init__(409, "Case is not awaiting input")


def require_sender(actor: Principal) -> None:
    if actor.role != Role.SENDER:
        raise HTTPException(403, "Sender required")


def owned_case(conn: sa.Connection, actor: Principal, case_id: UUID) -> sa.RowMapping:
    cases = db.cases.c
    row = (
        conn.execute(
            sa.select(db.cases)
            .where(
                cases.organization_id == actor.organization_id,
                cases.sender_id == actor.user_id,
                cases.id == case_id,
            )
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Case not found")
    if row.state != CaseState.NEEDS_INPUT:
        raise StaleReply()
    return row


def issue(conn: sa.Connection, actor: Principal, case_id: UUID | None) -> UUID:
    require_sender(actor)
    if case_id is not None:
        owned_case(conn, actor, case_id)
    key = uuid4()
    conn.execute(
        db.attempts.insert().values(
            id=key,
            organization_id=actor.organization_id,
            sender_id=actor.user_id,
            target_case_id=case_id,
        )
    )
    return key


@dataclass(frozen=True)
class Command:
    token: str
    key: UUID
    case_id: UUID | None
    fingerprint: str

    def check(self, conn: sa.Connection) -> tuple[Principal, dict[str, Any] | None]:
        actor = demo.lookup(conn, self.token)
        if not actor:
            raise HTTPException(401, "Session missing or expired")
        require_sender(actor)
        a = db.attempts.c
        attempt = conn.execute(
            sa.select(db.attempts)
            .where(
                a.id == self.key,
                a.organization_id == actor.organization_id,
                a.sender_id == actor.user_id,
            )
            .with_for_update()
        ).one_or_none()
        if not attempt:
            raise HTTPException(404, "Attempt not found")
        if attempt.target_case_id != self.case_id:
            raise HTTPException(409, "Different operation")
        if attempt.receipt is not None:
            if attempt.payload_hash != self.fingerprint:
                raise HTTPException(409, "Different payload for this attempt")
            return actor, dict(attempt.receipt)
        return actor, None


def submit(
    engine: sa.Engine, token: str, key: UUID, target: UUID | None, payload: Payload
) -> dict[str, Any]:
    command = Command(token, key, target, payload.fingerprint())
    with engine.begin() as conn:
        _, receipt = command.check(conn)
        if receipt is not None:
            return receipt
    normalized = normalize(payload.text)
    if not normalized and not payload.files:
        raise HTTPException(422, "Enter text or attach a document")
    documents = []
    pages = 0
    for file in payload.files:
        parsed = parse(file)
        pages += parsed.pages
        if pages > MAX_PAGES:
            raise HTTPException(413, "More than 50 PDF pages")
        documents.append(parsed)
    with engine.begin() as conn:
        actor, receipt = command.check(conn)
        if receipt is not None:
            return receipt
        return persist(conn, actor, command, payload, normalized, documents)


def persist(
    conn: sa.Connection,
    actor: Principal,
    command: Command,
    payload: Payload,
    normalized: str,
    documents: list[Parsed],
) -> dict[str, Any]:
    org = actor.organization_id
    manual = any(doc.status != "parsed" for doc in documents)
    case_id = command.case_id
    next_state = CaseState.NEEDS_INPUT if manual else CaseState.RECEIVED
    if case_id is None:
        case_id = uuid4()
        number = "R-" + case_id.hex[:12].upper()
        m = db.messages.c
        duplicate = bool(normalized) and bool(
            conn.scalar(
                sa.select(
                    sa.exists().where(
                        m.organization_id == org,
                        m.sender_id == actor.user_id,
                        m.normalized == normalized,
                    )
                )
            )
        )
        conn.execute(
            db.cases.insert().values(
                id=case_id,
                organization_id=org,
                sender_id=actor.user_id,
                number=number,
                original=payload.text,
                state=next_state,
                possible_duplicate=duplicate,
            )
        )
    else:
        existing = owned_case(conn, actor, case_id)
        number = existing.number
        q = db.clarifications.c
        conn.execute(
            db.clarifications.update()
            .where(q.organization_id == org, q.case_id == case_id, q.closed_at.is_(None))
            .values(closed_at=sa.func.clock_timestamp())
        )
        next_state = CaseState.NEEDS_INPUT if manual else CaseState.PROCESSING
        conn.execute(
            db.cases.update()
            .where(db.cases.c.organization_id == org, db.cases.c.id == case_id)
            .values(state=next_state)
        )
    message_id = uuid4()
    conn.execute(
        db.messages.insert().values(
            id=message_id,
            case_id=case_id,
            organization_id=org,
            sender_id=actor.user_id,
            channel="web",
            external_id=command.key,
            original=payload.text,
            normalized=normalized,
            sha256=demo.digest(payload.text).hex(),
        )
    )
    for index, (file, doc) in enumerate(zip(payload.files, documents, strict=True)):
        conn.execute(
            db.attachments.insert().values(
                organization_id=org,
                message_id=message_id,
                position=index,
                filename=file.filename,
                media_type=file.media_type,
                content=file.content,
                sha256=file.digest,
                parse_status=doc.status,
                normalized=doc.text,
                pages=doc.pages,
            )
        )
    conn.execute(
        db.outbox.insert().values(
            organization_id=org,
            message_id=message_id,
            kind="manual_review" if manual else "analyze",
        )
    )
    receipt = {
        "case_id": str(case_id),
        "number": number,
        "status": "needs_input" if manual else "received",
    }
    conn.execute(
        db.attempts.update()
        .where(db.attempts.c.id == command.key, db.attempts.c.organization_id == org)
        .values(payload_hash=command.fingerprint, receipt=receipt)
    )
    return receipt


def history(conn: sa.Connection, actor: demo.Workspace, case_id: UUID) -> list[dict[str, Any]]:
    m = db.messages.c
    a = db.attachments.c
    rows = conn.execute(
        sa.select(m.id, m.channel, m.original, m.normalized, m.sha256, m.received_at)
        .where(m.organization_id == actor.organization_id, m.case_id == case_id)
        .order_by(m.received_at, m.id)
    ).mappings()
    result = []
    for row in rows:
        files = conn.execute(
            sa.select(
                a.id, a.filename, a.media_type, a.sha256, a.parse_status, a.pages, a.normalized
            )
            .where(a.organization_id == actor.organization_id, a.message_id == row.id)
            .order_by(a.position)
        )
        result.append(dict(row, attachments=[dict(f) for f in files.mappings()]))
    return result
