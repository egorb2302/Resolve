from pathlib import Path
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from dominate import document
from dominate import tags as t
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from resolve import db, demo, intake
from resolve.states import CaseState, Role
from resolve.uploads import MAX_TEXT, UnknownPageCount, read_payload

pages = APIRouter(include_in_schema=False)
COOKIE = "resolve_demo"
STYLE = Path(__file__).resolve().parents[1] / "web/node_modules/@picocss/pico/css/pico.blue.min.css"
ERRORS = {
    400: "Можно приложить до трёх файлов. Выберите файлы заново",
    401: "Демосеанс завершён. Начните новый сеанс",
    403: "Для отправки нужен профиль отправителя",
    404: "У этого отправителя нет такой попытки. Откройте новую форму",
    409: "Попытка уже использована или обращение изменилось. Проверьте результат",
    413: "Проверьте общий размер файлов и число страниц. Выберите файлы заново",
    415: "Неверный формат запроса",
    422: "Добавьте сообщение или документ. Проверьте текст и названия файлов",
    503: "Сервис временно недоступен. Повторите попытку с теми же данными",
}


@pages.get("/pico.css")
def stylesheet() -> FileResponse:
    return FileResponse(STYLE, media_type="text/css")


def page(title: str, *controls: Any, status: int = 200) -> HTMLResponse:
    doc = document(title=title + " · Resolve", lang="ru")
    doc["data-theme"] = "light"
    with doc.head:
        t.meta(charset="utf-8")
        t.meta(name="viewport", content="width=device-width, initial-scale=1")
        t.meta(name="description", content="Приём тестовых обращений в Бюро Север")
        t.meta(name="referrer", content="no-referrer")
        t.link(rel="stylesheet", href="/pico.css")
        t.link(rel="icon", href="data:,")
    doc.body["style"] = "background:#f4f6fb;min-height:100vh;--pico-font-size:100%"
    with doc:
        with t.main(cls="container", style="max-width:39rem;padding-block:clamp(1rem,5vh,3rem)"):
            with t.nav(style="align-items:center;margin-bottom:1.4rem"):
                t.strong("Resolve", style="color:#1651cd;font-size:1.35rem;letter-spacing:-.05em")
                t.small("Бюро Север  /  Демо")
            t.article(
                t.h1(title, style="font-size:clamp(1.35rem,4vw,1.8rem);letter-spacing:-.035em"),
                *controls,
                style="padding:clamp(1rem,4vw,2rem);border:1px solid #dfe4ee;box-shadow:none",
            )
    return HTMLResponse(
        doc.render(pretty=False),
        status_code=status,
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline'; img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )


def notice(status: int, key: UUID | None = None) -> Response:
    link = f"/requests/{key}" if key and status in {409, 503} else "/"
    return page(
        "Проверьте обращение",
        t.p(ERRORS.get(status, "Не удалось открыть форму"), role="alert"),
        t.a("Проверить результат" if link != "/" else "Открыть форму", href=link),
        status=status,
    )


def operator_switch() -> Any:
    return t.form(
        t.button("Войти как оператор", cls="secondary outline"),
        method="post",
        action="/demo/operator",
        style="margin-top:1rem",
    )


def entry(
    key: UUID, number: str | None, error: int = 0, text: str = "", reason: str = ""
) -> Response:
    controls = [
        t.p("Отправитель Анна · Только вымышленные данные", style="font-size:.88rem;color:#59667a"),
        t.label("Сообщение", _for="text"),
        t.textarea(
            text,
            id="text",
            name="text",
            rows=5,
            maxlength=MAX_TEXT,
            placeholder="Добавьте уточнение" if number else "Опишите вопрос или приложите документ",
        ),
        t.label("Вложения", _for="files"),
        t.input_(
            type="file",
            id="files",
            name="files",
            multiple=True,
            aria_describedby="limits",
            style="max-width:100%;outline:revert;outline-offset:3px",
        ),
        t.small(
            "PDF или TXT. До 3 файлов, 10 МиБ и 50 страниц суммарно. Другие форматы потребуют ручной проверки",
            id="limits",
        ),
        t.button(
            "Отправить ответ" if number else "Отправить обращение",
            type="submit",
            style="margin: .5rem 0 1rem",
        ),
    ]
    if error:
        controls.insert(1, t.p(reason or ERRORS[error], role="alert", style="color:#ac3227"))
    return page(
        "Ответ на " + number if number else "Новое обращение",
        t.form(*controls, action=f"/requests/{key}", method="post", enctype="multipart/form-data"),
        t.a("Мои обращения", href="/mine"),
        operator_switch(),
        status=error or 200,
    )


@pages.get("/")
def new(request: Request, reply: str | None = None) -> Response:
    with request.app.state.engine.begin() as conn:
        token = request.cookies.get(COOKIE, "")
        actor = demo.lookup(conn, token) if token else None
        if not actor:
            if reply:
                return notice(401)
            token = str(demo.create_demo(conn)["access_token"])
            actor = demo.lookup(conn, token)
        if not actor:
            return notice(401)
        if actor.role == Role.OPERATOR:
            return RedirectResponse("/operator", 303)
        target = None
        if reply:
            cases = db.cases.c
            target = conn.scalar(
                sa.select(cases.id).where(
                    cases.organization_id == actor.organization_id,
                    cases.sender_id == actor.user_id,
                    cases.number == reply,
                    cases.state == CaseState.NEEDS_INPUT,
                )
            )
            if not target:
                return notice(404)
        key = intake.issue(conn, actor, target)
    response = RedirectResponse(f"/requests/{key}", 303)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=86400)
    return response


@pages.get("/mine")
def mine(request: Request) -> Response:
    with request.app.state.engine.begin() as conn:
        actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
        if not actor:
            return notice(401)
        intake.require_sender(actor)
        cases = db.cases.c
        rows = conn.execute(
            sa.select(cases.number, cases.state)
            .where(cases.organization_id == actor.organization_id, cases.sender_id == actor.user_id)
            .order_by(cases.number)
        )
        entries = []
        for number, state in rows:
            status = "Закрыто" if state in {CaseState.COMPLETED, CaseState.REJECTED} else "Принято"
            item = (
                t.a("Нужно уточнение", href="/?reply=" + number)
                if state == CaseState.NEEDS_INPUT
                else t.span(status)
            )
            entries.append(t.li(t.b(number), " · ", item))
    return page(
        "Мои обращения",
        t.ul(*entries) if entries else t.p("Обращений пока нет"),
        t.a("Новое обращение", href="/"),
        operator_switch(),
    )


def fetch_attempt(engine: sa.Engine, token: str, key: UUID) -> sa.RowMapping:
    with engine.begin() as conn:
        actor = demo.lookup(conn, token)
        if not actor:
            raise HTTPException(401)
        intake.require_sender(actor)
        a, c = db.attempts.c, db.cases.c
        row = (
            conn.execute(
                sa.select(a.target_case_id, a.receipt, c.number, c.state)
                .outerjoin(db.cases, c.id == a.target_case_id)
                .where(
                    a.organization_id == actor.organization_id,
                    a.sender_id == actor.user_id,
                    a.id == key,
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(404)
        if row.target_case_id and not row.receipt and row.state != CaseState.NEEDS_INPUT:
            raise intake.StaleReply()
        return row


@pages.get("/requests/{key}")
def show(request: Request, key: UUID) -> Response:
    try:
        row = fetch_attempt(request.app.state.engine, request.cookies.get(COOKIE, ""), key)
    except HTTPException as exc:
        return stale_reply() if exc.status_code == 409 else notice(exc.status_code)
    if row.receipt:
        receipt = row.receipt
        manual = receipt["status"] == "needs_input"
        return page(
            "Ответ принят" if row.target_case_id else "Обращение принято",
            t.h2(receipt["number"]),
            t.p(
                "Вложение требует ручной проверки"
                if manual
                else "Сообщение сохранено в локальном демо"
            ),
            t.p(t.a("Мои обращения", href="/mine")),
            t.a("Новое обращение", href="/"),
            operator_switch(),
        )
    return entry(key, row.number)


def stale_reply() -> Response:
    return page(
        "Ответ уже не требуется",
        t.p("Статус обращения изменился. Новое сообщение не записано", role="alert"),
        t.a("Мои обращения", href="/mine"),
        status=409,
    )


@pages.post("/requests/{key}")
async def send(request: Request, key: UUID) -> Response:
    engine = request.app.state.engine
    token = request.cookies.get(COOKIE, "")
    text = ""
    try:
        row = await run_in_threadpool(fetch_attempt, engine, token, key)
        payload = await read_payload(request)
        text = payload.text
        await run_in_threadpool(intake.submit, engine, token, key, row.target_case_id, payload)
    except HTTPException as exc:
        if exc.status_code in {400, 413, 415, 422}:
            try:
                latest = await run_in_threadpool(fetch_attempt, engine, token, key)
            except intake.StaleReply:
                return stale_reply()
            except HTTPException as revoked:
                return notice(revoked.status_code)
            if latest.receipt:
                return notice(409, key)
            reason = (
                "Не удалось проверить число страниц PDF. Выберите файл заново"
                if isinstance(exc, UnknownPageCount)
                else ""
            )
            return entry(
                key, latest.number, exc.status_code, getattr(request.state, "draft", text), reason
            )
        if isinstance(exc, intake.StaleReply):
            return stale_reply()
        return notice(exc.status_code, key)
    except sa.exc.SQLAlchemyError:
        return notice(503, key)
    return RedirectResponse(f"/requests/{key}", 303)
