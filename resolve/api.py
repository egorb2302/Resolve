import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

import psycopg
import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response, StreamingResponse
from starlette.staticfiles import StaticFiles

from resolve import analysis, approvals, db, demo, desk, edits, intake, proposals, runs, telemetry
from resolve.demo import Principal, scoped
from resolve.states import INBOX, CaseState, Role
from resolve.uploads import Payload, read_payload

router = APIRouter(prefix="/api/v1")
Record = dict[str, Any]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: UUID


def transaction(request: Request) -> Iterator[sa.Connection]:
    with request.app.state.engine.begin() as conn:
        yield conn


Conn = Annotated[sa.Connection, Depends(transaction, scope="function")]


def authenticate(
    conn: Conn,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> Principal:
    principal = demo.lookup(conn, credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(401, "Session missing or expired")
    return principal


Actor = Annotated[Principal, Depends(authenticate, scope="function")]


@router.get("/health/live")
def live() -> Record:
    return {"live": True}


@router.get("/health/ready")
def ready(conn: Conn) -> Record:
    if conn.scalar(sa.text("select version_num from alembic_version")) != "0012":
        raise HTTPException(503, "Schema unavailable")
    conn.execute(sa.select(db.sessions.c.organization_id).limit(0))
    conn.execute(sa.select(db.desk_events.c.id).limit(0))
    conn.execute(sa.select(db.steps.c.step_elapsed_ms).limit(0))
    conn.execute(sa.select(db.analyses.c.team_id).limit(0))
    conn.execute(sa.text("SELECT thread_id FROM resolve_graph.checkpoints LIMIT 0"))
    conn.execute(sa.text("SELECT thread_id FROM resolve_approval.checkpoints LIMIT 0"))
    return {"ready": True}


@router.post("/demo/sessions", status_code=201)
def start(conn: Conn) -> Record:
    return demo.create_demo(conn)


@router.post("/demo/reset", status_code=201)
def reset(conn: Conn, actor: Actor) -> Record:
    conn.execute(db.organizations.delete().where(db.organizations.c.id == actor.organization_id))
    return demo.create_demo(conn)


@router.get("/demo/session")
def session(conn: Conn, actor: Actor) -> Record:
    users, members = db.users.c, db.memberships.c
    accounts = conn.execute(
        sa.select(users.id, users.name, members.role)
        .join(
            db.memberships,
            sa.and_(users.id == members.user_id, users.organization_id == members.organization_id),
        )
        .where(users.organization_id == actor.organization_id)
        .order_by(users.name)
    )
    company = conn.scalar(
        sa.select(db.organizations.c.name).where(db.organizations.c.id == actor.organization_id)
    )
    return {
        "mode": "demo",
        "company": company,
        "account_id": actor.user_id,
        "role": actor.role,
        "accounts": [dict(row) for row in accounts.mappings()],
        "expires_at": actor.expires_at,
    }


@router.put("/demo/account")
def select_account(selection: Selection, conn: Conn, actor: Actor) -> Record:
    members = db.memberships.c
    role = conn.scalar(
        sa.select(members.role).where(
            members.organization_id == actor.organization_id,
            members.user_id == selection.account_id,
        )
    )
    if not role:
        raise HTTPException(404, "Account not found")
    conn.execute(
        db.sessions.update()
        .where(db.sessions.c.organization_id == actor.organization_id)
        .values(user_id=selection.account_id)
    )
    return {"mode": "demo", "account_id": selection.account_id, "role": role}


@router.post("/intake/attempts", status_code=201)
def issue_attempt(
    conn: Conn, actor: Actor, case_id: UUID | None = None, number: str | None = None
) -> Record:
    intake.require_sender(actor)
    if number is not None:
        if case_id is not None:
            raise HTTPException(422, "Choose one case reference")
        cases = db.cases.c
        case_id = conn.scalar(
            sa.select(cases.id).where(
                cases.organization_id == actor.organization_id,
                cases.sender_id == actor.user_id,
                cases.number == number,
            )
        )
        if case_id is None:
            raise HTTPException(404, "Case not found")
    return {"key": intake.issue(conn, actor, case_id), "case_id": case_id}


@router.get("/intake/attempts/{key}")
def check_attempt(key: UUID, conn: Conn, actor: Actor) -> Record:
    intake.require_sender(actor)
    a = db.attempts.c
    row = conn.execute(
        sa.select(a.receipt).where(
            a.id == key, a.organization_id == actor.organization_id, a.sender_id == actor.user_id
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Attempt not found")
    return {"receipt": row.receipt}


Key = Annotated[UUID, Header(alias="Idempotency-Key")]
Body = Annotated[Payload, Depends(read_payload)]
Credential = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]


@router.post("/intake/messages", status_code=202)
def receive(request: Request, credentials: Credential, key: Key, body: Body) -> Record:
    return intake.submit(request.app.state.engine, credentials.credentials, key, None, body)


@router.post("/cases/{case_id}/messages", status_code=202)
def reply(case_id: UUID, request: Request, credentials: Credential, key: Key, body: Body) -> Record:
    return intake.submit(request.app.state.engine, credentials.credentials, key, case_id, body)


def visible_cases(
    conn: sa.Connection, actor: Principal, case_id: UUID | None = None
) -> list[Record]:
    cases, teams = db.cases.c, db.teams.c
    query = sa.select(db.cases, teams.name.label("team")).outerjoin(
        db.teams, cases.team_id == teams.id
    )
    if case_id is not None:
        query = query.where(cases.id == case_id)
    if actor.role == Role.SENDER:
        query = query.where(
            cases.organization_id == actor.organization_id, cases.sender_id == actor.user_id
        )
    else:
        query = query.where(scoped(db.cases, actor))
    result = []
    for row in conn.execute(query.order_by(cases.number)):
        state = CaseState(row.state)
        if actor.role == Role.SENDER:
            status = {
                CaseState.NEEDS_INPUT: "needs_input",
                CaseState.COMPLETED: "closed",
                CaseState.REJECTED: "closed",
            }.get(state, "received")
            result.append({"number": row.number, "status": status})
        else:
            result.append(
                {
                    "id": row.id,
                    "number": row.number,
                    "state": state,
                    "queue": INBOX[state],
                    "team": row.team,
                    "original": row.original,
                    "possible_duplicate": row.possible_duplicate,
                }
            )
    return result


@router.post("/desk/start", status_code=201)
def start_desk(conn: Conn) -> Record:
    return desk.bootstrap(conn)


@router.post("/desk/reset", status_code=201)
def reset_desk(conn: Conn, actor: Actor) -> Record:
    conn.execute(db.organizations.delete().where(db.organizations.c.id == actor.organization_id))
    return desk.bootstrap(conn)


@router.get("/desk")
def workspace(conn: Conn, actor: Actor) -> Record:
    scoped(db.cases, actor)
    return dict(
        cursor=desk.cursor(conn, actor),
        scope=desk.visibility(conn, actor),
        **desk.overview(conn, actor, visible_cases(conn, actor)),
        session=session(conn, actor),
    )


@router.get("/desk/events")
def events(
    request: Request,
    credentials: Credential,
    desk_scope: Annotated[str, Header(min_length=64, max_length=64)],
    last_event_id: Annotated[int, Header(ge=0, le=9223372036854775807)] = 0,
) -> StreamingResponse:
    engine = request.app.state.engine
    with engine.begin() as conn:
        actor = authenticate(conn, credentials)
        scoped(db.cases, actor)
    return StreamingResponse(
        desk.stream(engine, credentials.credentials, actor, last_event_id, desk_scope),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


@router.post("/cases/{case_id}/edits")
def edit(case_id: UUID, command: edits.Edit, conn: Conn, actor: Actor) -> Record:
    approvals.case_for(conn, actor, case_id)
    if desk.pending(conn, actor, case_id):
        raise approvals.conflict()
    return edits.apply(conn, actor, case_id, command)


@router.post("/cases/{case_id}/clarifications")
def question(case_id: UUID, command: desk.Ask, conn: Conn, actor: Actor) -> Record:
    return desk.ask(conn, actor, case_id, command)


@router.get("/cases/{case_id}/files/{file_id}")
def document(case_id: UUID, file_id: UUID, conn: Conn, actor: Actor) -> Response:
    approvals.case_for(conn, actor, case_id)
    f, m = db.attachments.c, db.messages.c
    file = conn.execute(
        sa.select(f.content, f.media_type)
        .join(db.messages, m.id == f.message_id)
        .where(
            f.id == file_id,
            f.organization_id == actor.organization_id,
            m.case_id == case_id,
            m.organization_id == actor.organization_id,
        )
    ).one_or_none()
    if file is None:
        raise HTTPException(404, "Document unavailable")
    return Response(
        bytes(file.content),
        media_type="application/pdf" if file.media_type == "application/pdf" else "text/plain",
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


@router.get("/cases")
def cases(conn: Conn, actor: Actor) -> list[Record]:
    return visible_cases(conn, actor)


@router.get("/cases/{case_id}")
def case_by_id(case_id: UUID, conn: Conn, actor: Actor) -> Record:
    rows = visible_cases(conn, actor, case_id)
    if not rows:
        raise HTTPException(404, "Case not found")
    if actor.role != Role.SENDER:
        rows[0]["messages"] = intake.history(conn, actor, case_id)
        rows[0]["question"] = desk.pending(conn, actor, case_id)
        rows[0]["approval"] = (
            approvals.view(conn, actor, case_id)
            if approvals.current(conn, actor, case_id)
            else None
        )
        rows[0]["revisions"] = [
            dict(r)
            for r in conn.execute(
                sa.select(db.analyses.c.revision, db.analyses.c.created_at, db.analyses.c.result)
                .where(
                    scoped(db.analyses, actor),
                    db.analyses.c.case_id == case_id,
                )
                .order_by(db.analyses.c.revision.desc())
            ).mappings()
        ]
        rows[0]["analysis"] = analysis.latest(
            conn, actor, case_id, analysis.snapshot(conn, actor, case_id)
        )
        current = rows[0]["analysis"]
        rows[0]["run_id"] = (
            runs.current(conn, actor, case_id, current["revision"]) if current else None
        )
    return rows[0]


@router.post("/cases/{case_id}/analysis")
def analyze(case_id: UUID, conn: Conn, actor: Actor) -> Record:
    return analysis.analyze(conn, actor, case_id, scoped(db.cases, actor))


@router.post("/cases/{case_id}/runs")
def start_run(
    case_id: UUID,
    request: Request,
    credentials: Credential,
    expected_revision: int,
    pause_after_route: bool = False,
) -> Record:
    return runs.execute(
        request.app.state.engine,
        credentials.credentials,
        case_id=case_id,
        expected_revision=expected_revision,
        pause_after_route=pause_after_route,
    )


@router.get("/runs/{run_id}/trace")
def execution(run_id: UUID, conn: Conn, actor: Actor) -> Record:
    return telemetry.trace(conn, actor, run_id)


@router.get("/traces/{trace_id}")
def trace_by_id(trace_id: UUID, conn: Conn, actor: Actor) -> Record:
    return telemetry.by_id(conn, actor, trace_id)


@router.get("/metrics")
def metrics(conn: Conn, credentials: Credential) -> Record:
    conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    actor = demo.lookup(conn, credentials.credentials, lock=False)
    if not actor:
        raise HTTPException(401, "Session missing or expired")
    return telemetry.report(conn, actor)


@router.get("/runs/{run_id}")
def read_run(run_id: UUID, conn: Conn, actor: Actor) -> Record:
    return runs.view(conn, actor, run_id)


@router.post("/runs/{run_id}/continue")
def continue_run(run_id: UUID, request: Request, credentials: Credential) -> Record:
    return runs.execute(request.app.state.engine, credentials.credentials, run_id=run_id)


@router.post("/runs/{run_id}/retry")
def retry_run(
    run_id: UUID, request: Request, credentials: Credential, expected_step: int
) -> Record:
    return runs.execute(
        request.app.state.engine, credentials.credentials, run_id=run_id, retry_step=expected_step
    )


@router.post("/cases/{case_id}/proposals")
def prepare_action(case_id: UUID, command: proposals.Prepare, conn: Conn, actor: Actor) -> Record:
    return proposals.prepare(conn, actor, case_id, command)


@router.get("/cases/{case_id}/proposals")
def current_action(case_id: UUID, conn: Conn, actor: Actor) -> Record:
    result = proposals.read(conn, actor, case_id)
    if not result:
        raise HTTPException(404, "Draft not found")
    return result


@router.post("/cases/{case_id}/knowledge/refresh")
def refresh_knowledge(
    case_id: UUID, command: proposals.Prepare, conn: Conn, actor: Actor
) -> Record:
    return proposals.refresh(conn, actor, case_id, command)


@router.get("/cases/{case_id}/knowledge/{chunk_id}")
def read_source(case_id: UUID, chunk_id: UUID, conn: Conn, actor: Actor) -> Record:
    return proposals.citation(conn, actor, case_id, chunk_id)


@router.post("/cases/{case_id}/approvals", status_code=201)
def request_approval(
    case_id: UUID, command: approvals.Submission, conn: Conn, actor: Actor
) -> Record:
    return approvals.submit(conn, actor, case_id, command)


@router.get("/cases/{case_id}/approvals")
def read_approval(case_id: UUID, conn: Conn, actor: Actor) -> Record:
    return approvals.view(conn, actor, case_id)


@router.post("/cases/{case_id}/approvals/decision")
def decide(case_id: UUID, command: approvals.Decision, conn: Conn, actor: Actor) -> Record:
    return approvals.decide(conn, actor, case_id, command)


@router.post("/cases/{case_id}/approvals/revise")
def revise(case_id: UUID, command: approvals.Bound, conn: Conn, actor: Actor) -> Record:
    return approvals.revise(conn, actor, case_id, command)


@router.post("/cases/{case_id}/approvals/reconcile")
def reconcile(case_id: UUID, command: approvals.Reconcile, conn: Conn, actor: Actor) -> Record:
    return approvals.reconcile(conn, actor, case_id, command)


@router.get("/crm")
def crm(conn: Conn, actor: Actor) -> list[Record]:
    records = db.crm.c
    query = (
        sa.select(
            records.id,
            records.kind,
            records.reference,
            records.summary,
            records.amount,
            records.currency,
        )
        .where(scoped(db.crm, actor))
        .order_by(records.reference)
    )
    return [
        dict(row, amount=str(row.amount) if row.amount is not None else None)
        for row in conn.execute(query).mappings()
    ]


@router.get("/mailbox")
def mailbox(conn: Conn, actor: Actor) -> list[Record]:
    mail = db.mailbox.c
    query = (
        sa.select(mail.id, mail.recipient, mail.subject, mail.body, mail.is_read)
        .where(scoped(db.mailbox, actor))
        .order_by(mail.id)
    )
    return [dict(row) for row in conn.execute(query).mappings()]


@router.put("/mailbox/{message_id}/read")
def read_mail(message_id: UUID, conn: Conn, actor: Actor) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Permission denied")
    statement = (
        db.mailbox.update()
        .where(scoped(db.mailbox, actor), db.mailbox.c.id == message_id)
        .values(is_read=True)
        .returning(db.mailbox.c.id)
    )
    if conn.scalar(statement) is None:
        raise HTTPException(404, "Message not found")
    return {"id": message_id, "is_read": True}


async def cleanup(engine: sa.Engine) -> None:
    cursor: approvals.ExpiryCursor | None = None
    while True:
        try:
            await asyncio.to_thread(demo.purge_expired, engine)
            cursor = await asyncio.to_thread(approvals.expire_due, engine, cursor)
        except sa.exc.SQLAlchemyError:
            logging.warning("Demo cleanup unavailable")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(cleanup(app.state.engine))
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        app.state.engine.dispose()


def error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "code": code,
            "message": message,
            "retryable": status == 503,
            "request_id": request.state.request_id,
        },
    )


def create_app(engine: sa.Engine | None = None) -> FastAPI:
    app = FastAPI(
        title="Resolve · Demo",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
    )
    app.state.engine = engine or db.engine_for()
    app.include_router(router)
    from resolve.form import pages
    from resolve.operator_form import operator_pages

    app.include_router(pages)
    app.include_router(operator_pages)
    dist = Path(__file__).resolve().parent.parent / "web" / "dist"
    if dist.is_dir():
        app.mount("/desk", StaticFiles(directory=dist, html=True), name="desk")

    @app.middleware("http")
    async def identify(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            400: "bad_request",
            409: "conflict",
            413: "upload_limit",
            415: "unsupported_type",
            422: "invalid_request",
            503: "unavailable",
        }
        return error(
            request, exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail)
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error(request, 422, "invalid_request", "Invalid request")

    @app.exception_handler(psycopg.Error)
    @app.exception_handler(sa.exc.SQLAlchemyError)
    async def database_error(
        request: Request, exc: sa.exc.SQLAlchemyError | psycopg.Error
    ) -> JSONResponse:
        return error(request, 503, "database_unavailable", "Database unavailable")

    return app
