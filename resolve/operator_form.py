from typing import Annotated, Any, Literal
from uuid import UUID

import sqlalchemy as sa
from dominate import tags as t
from fastapi import APIRouter, Form, Request
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse, Response

from resolve import analysis, api, approvals, db, demo, proposals, runs
from resolve.form import COOKIE, notice, page
from resolve.model import ACTION_TYPES
from resolve.states import Role

operator_pages = APIRouter(include_in_schema=False)
TOPICS = {
    "Sales": "Продажи",
    "Support": "Поддержка",
    "Operations": "Документы",
    "Manual": "Ручной разбор",
}
LABELS = {
    "service": "услуга",
    "volume": "число товаров",
    "integration": "интеграция",
    "amount": "сумма",
    "currency": "валюта",
    "deadline": "срок",
    "year": "год",
    "product": "продукт",
    "version": "версия",
    "symptom": "проявление",
    "supplier": "поставщик",
    "invoice_number": "номер счёта",
    "invoice_date": "дата счёта",
}
ISSUES = {
    "multiple_topics": "В обращении несколько тем",
    "uncertain_route": "Недостаточно признаков для выбора отдела",
    "ambiguous_date": "Проверьте дату в оригинале",
    "input_limit": "Слишком много данных для автоматического разбора",
    "field_limit": "Слишком много значений",
    "invalid_amount": "Проверьте сумму",
    "policy_review": "Проверьте инструкции в тексте",
    "model_review": "Проверьте поля и действие модели вручную. Ответ не прошёл проверку",
    "unreadable_attachment": "Не удалось прочитать вложение",
}


@operator_pages.post("/demo/{profile}")
def switch(request: Request, profile: Literal["operator", "sender", "approver"]) -> Response:
    with request.app.state.engine.begin() as conn:
        actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
        if not actor:
            return notice(401)
        name, role, path = {
            "operator": ("Ирина", Role.OPERATOR, "/operator"),
            "sender": ("Анна", Role.SENDER, "/mine"),
            "approver": ("Лидия", Role.APPROVER, "/review"),
        }[profile]
        users, members = db.users.c, db.memberships.c
        target = conn.scalar(
            sa.select(users.id)
            .join(db.memberships, users.id == members.user_id)
            .where(
                users.organization_id == actor.organization_id,
                members.organization_id == actor.organization_id,
                users.name == name,
                members.role == role,
            )
        )
        if not target:
            return notice(404)
        api.select_account(api.Selection(account_id=target), conn, actor)
    return RedirectResponse(path, 303)


def details(result: dict[str, Any]) -> Any:
    section = t.section(style="overflow-wrap:anywhere;white-space:pre-wrap")
    section.add(t.h3(TOPICS[result["route"]]))
    section.add(
        t.p(
            "Нужна проверка оператора"
            if result["requires_operator"]
            else "Обязательные поля заполнены"
        )
    )
    for topic, quotes in result["signals"].items():
        section.add(t.p(TOPICS[topic] + " · «" + quotes[0]["quote"] + "»"))
    for issue in result["issues"]:
        if issue.startswith("conflict:"):
            section.add(t.p("Несколько значений поля «" + LABELS[issue.split(":")[1]] + "»"))
        else:
            section.add(t.p(ISSUES[issue]))
    for date in result["uncertain_dates"]:
        section.add(t.p("Исходная дата · «" + date["quote"] + "»"))
    if result["missing"]:
        section.add(
            t.p(t.strong("Нужно уточнить"), " · " + ", ".join(LABELS[f] for f in result["missing"]))
        )
    for field in result["fields"]:
        source = "Вложение" if field["source_kind"] == "attachment" else "Сообщение"
        section.add(
            t.p(
                t.strong(LABELS[field["field"]].capitalize()),
                " · " + field["value"],
                t.br(),
                t.small(source + " · «" + field["quote"] + "»"),
            )
        )
    label = "Только правила"
    if result["model"]:
        label = "Симуляция LangChain · " + (
            "запись совпала с правилами"
            if result["model"]["suggestion"]
            else "запись не прошла проверку"
        )
    section.add(t.small(f"Разбор № {result['revision']} · {label}"))
    return section


NODES = {
    "route_case": "Выбор маршрута",
    "sales": "Продажи",
    "support": "Поддержка",
    "operations": "Документы",
    "manual": "Ручной разбор",
    "wait": "Ожидание",
    "finish": "Завершение",
}
OUTCOMES = {
    "ask_year": "Нужно уточнить год",
    "ask_version": "Нужно уточнить версию",
    "check_sales_fields": "Нужно уточнить условия заказа",
    "check_support_fields": "Нужно уточнить детали сбоя",
    "check_invoice_fields": "Проверьте реквизиты счёта",
    "manual_review": "Нужно решение оператора",
    "lead_preview": "Тестовый черновик лида",
    "support_preview": "Тестовый разбор проблемы",
    "invoice_preview": "Тестовая сверка счёта",
    "unavailable": "Инструмент недоступен",
    "step_limit": "Лимит шагов исчерпан",
}


KNOWLEDGE = {
    "ask_version": "Нужно уточнить версию продукта",
    "ask_product": "Нужно уточнить название продукта",
    "manual_review": "Нет однозначной инструкции. Передайте вопрос специалисту",
    "conflict": "Конфликт публикаций. Сверьте редакции вручную",
    "changed": "База знаний изменилась. Ответ скрыт до ручной проверки",
    "unavailable": "Инструкции недоступны",
    "matched": "Найдена инструкция",
}


def execution(case_id: UUID, revision: int, run: dict[str, Any] | None) -> Any:
    section = t.section(
        t.hr(), t.h3("Ход обработки"), t.p("Тестовые инструменты · Без записи в CRM")
    )
    if not run:
        section.add(
            t.form(
                t.button("Запустить граф"),
                t.button(
                    "Пауза после выбора отдела",
                    formaction=f"/operator/{case_id}/runs?expected_revision={revision}&pause=true",
                    cls="outline",
                    style="white-space:normal",
                ),
                method="post",
                action=f"/operator/{case_id}/runs?expected_revision={revision}",
            )
        )
        return section
    status = {
        "waiting": "Ждём уточнения",
        "finished": "Граф завершён",
        "paused": "На паузе",
        "failed": "Обработка остановлена",
    }
    section.add(
        t.p(t.strong(status[run["status"]]), f" · {run['step_count']} из {run['step_limit']} шагов")
    )
    history = t.ol()
    for event in run["events"]:
        suffix = f" · попытка {event['attempt']}" if event["attempt"] > 1 else ""
        if event["outcome"] == "unavailable":
            suffix += " · нет связи"
        if event.get("knowledge"):
            suffix += " · " + KNOWLEDGE[event["knowledge"]["status"]]
        history.add(t.li(NODES[event["node"]] + suffix + f" · {event['duration_ms']} мс"))
    section.add(history)
    if run["outcome"] in OUTCOMES:
        section.add(t.p(OUTCOMES[run["outcome"]]))
    section.add(t.p(t.small(f"Запуск {str(run['id'])[:8]} · {run['graph_version']}")))
    if run["status"] == "paused":
        section.add(
            t.form(
                t.button("Продолжить запуск"),
                method="post",
                action=f"/operator/runs/{run['id']}/continue",
            )
        )
    if run["status"] == "failed" and run["outcome"] == "unavailable":
        section.add(
            t.form(
                t.button("Повторить шаг"),
                method="post",
                action=f"/operator/runs/{run['id']}/retry?expected_step={run['step_count']}",
            )
        )
    return section


def draft_panel(case_id: UUID, revision: int, draft: dict[str, Any] | None) -> Any:
    if not draft:
        return t.form(
            t.button("Подготовить черновик", style="white-space:normal"),
            method="post",
            action=f"/operator/{case_id}/proposals?revision={revision}",
        )
    payload = draft["payload"]
    title = {
        "create_lead": "Черновик лида",
        "create_ticket": "Черновик заявки в поддержку",
        "create_review_task": "Черновик задачи по сверке",
    }[payload["action_type"]]
    panel = t.section(
        t.hr(),
        t.h3(title),
        t.p("Отдел · " + TOPICS[draft["route"]]),
        style="overflow-wrap:anywhere",
    )
    if draft["route"] == "Support":
        customer = draft["customer"]
        if customer:
            panel.add(
                t.p(f"Клиент {customer['reference']} · Подписка «{customer['subscription']}»")
            )
        else:
            panel.add(t.p("У отправителя нет привязанной подписки"))
    if "similar_message" in draft["review_reasons"]:
        panel.add(t.p("Похожее обращение уже поступало"))
    if "missing_fields" in draft["review_reasons"]:
        panel.add(t.p("Нужно уточнить недостающие данные"))
    duplicate = draft["duplicate"]
    if draft["route"] == "Operations":
        labels = {
            "clear": "Совпадений не найдено",
            "possible_duplicate": "Возможный повтор счёта",
            "conflict": "Расхождение при сверке",
            "insufficient_fields": "Недостаточно данных для сверки",
        }
        panel.add(t.p(t.strong(labels[duplicate["status"]])))
        if duplicate.get("period"):
            panel.add(t.p("Период · " + duplicate["period"]))
        values = payload["fields"]
        if values.get("amount"):
            panel.add(t.p(f"В обращении · {values['amount']} {values['currency']}"))
        for match in duplicate["matches"]:
            source = {"crm": "CRM", "draft": "Черновик", "analysis": "Обращение"}[match["source"]]
            total = (
                f"{match['amount']} {match['currency']}" if match["amount"] else "сумма не указана"
            )
            panel.add(t.p(f"{source} {match['reference']} · {total}"))
        if duplicate["conflicts"]:
            text = ", ".join(LABELS[field] for field in duplicate["conflicts"])
            panel.add(
                t.p(t.strong("Проверьте поля · " + text), role="alert", style="color:#a52a21")
            )
    if payload["reply"]:
        panel.add(t.strong("Ответ отправителю"), t.p(payload["reply"]))
    if found := payload.get("knowledge"):
        if source_info := found.get("citation"):
            panel.add(
                t.p(
                    t.a(
                        f"Открыть источник · {source_info['title']} · редакция {source_info['edition']}",
                        href=f"/operator/{case_id}/knowledge/{source_info['chunk_id']}",
                    )
                )
            )
        else:
            panel.add(t.p(t.strong(KNOWLEDGE[found["status"]]), role="alert"))
            if draft["status"] == "needs_review":
                panel.add(
                    t.form(
                        t.button("Обновить разбор", style="white-space:normal"),
                        method="post",
                        action=f"/operator/{case_id}/knowledge/refresh?revision={revision}",
                    )
                )
    source = "Симуляция LangChain" if draft["origin"] == "recording" else "Правила"
    panel.add(t.small(f"{source} · Версия {revision} · Без отправки и записи в CRM"))
    return panel


@operator_pages.post("/operator/{case_id}/proposals")
def draft(request: Request, case_id: UUID, revision: int) -> Response:
    try:
        with request.app.state.engine.begin() as conn:
            actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
            if not actor:
                return notice(401)
            if not 0 < revision <= 2147483647:
                return notice(422)
            proposals.prepare(conn, actor, case_id, proposals.Prepare(expected_revision=revision))
    except HTTPException as exc:
        return page(
            "Черновик недоступен",
            t.p("Проверьте профиль и текущую версию обращения"),
            t.a("К обращениям", href="/"),
            status=exc.status_code,
        )
    return RedirectResponse(f"/operator?selected={case_id}#draft-{case_id}", 303)


@operator_pages.post("/operator/{case_id}/knowledge/refresh")
def refresh(request: Request, case_id: UUID, revision: int) -> Response:
    try:
        with request.app.state.engine.begin() as conn:
            actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
            if not actor:
                return notice(401)
            if not 0 < revision <= 2147483647:
                return notice(422)
            proposals.refresh(conn, actor, case_id, proposals.Prepare(expected_revision=revision))
    except HTTPException as exc:
        return page("Обновление недоступно", t.a("К обращениям", href="/"), status=exc.status_code)
    return RedirectResponse(f"/operator?selected={case_id}#case-{case_id}", 303)


@operator_pages.get("/operator/{case_id}/knowledge/{chunk_id}")
def source_page(request: Request, case_id: UUID, chunk_id: UUID) -> Response:
    try:
        with request.app.state.engine.begin() as conn:
            actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
            if not actor:
                return notice(401)
            if actor.role != Role.OPERATOR:
                raise HTTPException(403)
            item = proposals.citation(conn, actor, case_id, chunk_id)
    except HTTPException as exc:
        return page("Источник недоступен", t.a("К обращениям", href="/"), status=exc.status_code)
    return page(
        "Источник ответа",
        t.h2(item["title"], style="overflow-wrap:anywhere"),
        t.p(
            f"{item['product']} {item['release']} · Редакция {item['edition']} · Фрагмент {item['position']}"
        ),
        t.blockquote(item["quote"], style="overflow-wrap:anywhere"),
        t.p(t.small("Учебная инструкция для клиентов")),
        t.a("Вернуться к черновику", href=f"/operator?selected={case_id}#draft-{case_id}"),
    )


STATUS = {
    "pending": "Ждёт согласования",
    "approved": "Согласовано",
    "returned": "Возвращено на доработку",
    "rejected": "Отклонено",
    "expired": "Срок согласования истёк",
    "superseded": "Версия отозвана",
    "queued": "В очереди",
    "executing": "Запись в CRM",
    "retry_wait": "Ожидается повтор",
    "reconciliation_required": "Нужна сверка",
    "completed": "Записано в CRM",
    "failed": "Ошибка записи",
    "cancelled": "Действие отменено",
}
KINDS = {
    "create_lead": "Создать лид",
    "create_ticket": "Создать заявку в поддержку",
    "create_review_task": "Создать задачу на сверку",
}


def review_form(key: UUID, revision: int, digest: str, *controls: Any) -> Any:
    return t.form(
        t.input_(type="hidden", name="revision", value=str(revision)),
        t.input_(type="hidden", name="digest", value=digest),
        *controls,
        method="post",
        action=f"/review/{key}",
    )


def choose(label: str, value: str, cls: str = "") -> Any:
    return t.button(label, name="operation", value=value, cls=cls, style="white-space:normal")


def review_panel(row: dict[str, Any], reviewer: bool) -> Any:
    panel = t.section(style="overflow-wrap:anywhere")
    key = row["case_id"]
    status = row["status"]
    panel.add(t.h3(STATUS[status]), t.p(f"Ревизия {row['revision']} · {KINDS[row['action_kind']]}"))
    if status == "pending":
        limit = (
            "Демосеанс закончится" if row["available_until"] < row["expires_at"] else "Решение до"
        )
        panel.add(t.p(f"{limit} {row['available_until']:%d.%m.%Y %H:%M:%S} UTC"))
    for event in row["events"]:
        if event["reason"]:
            panel.add(t.p("Комментарий · " + event["reason"]))
    draft = row["draft"]
    if reviewer and status == "pending":
        if not draft:
            panel.add(t.p("Данные изменились. Оператору нужно обновить разбор", role="alert"))
            return panel
        payload = draft["payload"]
        panel.add(
            t.p(t.strong("Получатель · CRM, " + TOPICS[draft["route"]])),
            t.p("Отправитель · " + row["sender"]),
        )
        for name, value in payload["fields"].items():
            panel.add(t.p(LABELS.get(name, name).capitalize() + " · " + str(value)))
        if draft["review_reasons"]:
            panel.add(t.p("Проверьте возможный повтор или расхождение данных", role="alert"))
        panel.add(t.p("Ответ останется в черновиках без отправки"))
        panel.add(
            review_form(
                key,
                row["revision"],
                row["payload_hash"],
                t.label(
                    "Комментарий (обязателен при возврате)",
                    t.textarea(name="reason", maxlength=500, rows=2),
                ),
                choose("Согласовать", "approve"),
                choose("Вернуть на доработку", "return", "outline"),
                choose("Отклонить", "reject", "secondary outline"),
            )
        )
    if not reviewer and status in ("pending", "expired", "rejected", "returned"):
        panel.add(
            review_form(
                key,
                row["revision"],
                row["payload_hash"],
                choose("Начать новую ревизию", "revise", "outline"),
            )
        )
    if action := row["action"]:
        panel.add(t.p(t.strong(STATUS[action["state"]])))
        if action["external_id"]:
            panel.add(t.p("Номер в CRM · " + action["external_id"]))
        if action["state"] in ("queued", "executing", "retry_wait"):
            panel.add(
                t.form(
                    t.input_(type="hidden", name="selected", value=str(key)),
                    t.button("Обновить статус", cls="outline", style="white-space:normal"),
                    method="get",
                    action=f"/review#review-{key}" if reviewer else f"/operator#draft-{key}",
                )
            )
        if not reviewer and action["state"] == "reconciliation_required":
            result = row["verification"]
            panel.add(t.p("Искомая запись · " + result["reference"]))
            if result["status"] == "conflict":
                panel.add(t.p("Данные записи расходятся с согласованным действием", role="alert"))
                return panel
            if result["status"] == "absent":
                panel.add(
                    t.p("В CRM запись не найдена"),
                    review_form(
                        key,
                        row["revision"],
                        row["payload_hash"],
                        choose("Проверить отсутствие и переоткрыть", "reopen", "secondary outline"),
                    ),
                )
                return panel
            panel.add(t.p("В CRM найдена совпадающая запись"))
            panel.add(
                review_form(
                    key,
                    row["revision"],
                    row["payload_hash"],
                    t.label("Номер записи в CRM", t.input_(name="external_id", maxlength=80)),
                    choose("Подтвердить по номеру", "confirm"),
                )
            )
    return panel


@operator_pages.get("/review")
def reviews(request: Request) -> Response:
    with request.app.state.engine.begin() as conn:
        actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
        if not actor:
            return notice(401)
        if actor.role != Role.APPROVER:
            return RedirectResponse("/operator", 303)
        items = []
        for case in api.visible_cases(conn, actor):
            key = case["id"]
            if approvals.current(conn, actor, key):
                row = approvals.view(conn, actor, key)
                items.append(
                    t.section(
                        t.hr(), t.h2(case["number"]), review_panel(row, True), id=f"review-{key}"
                    )
                )
    return page(
        "Согласование",
        t.p("Лидия · Тестовая CRM"),
        t.form(
            t.button("Вернуться к Ирине", cls="outline"), method="post", action="/demo/operator"
        ),
        *(items or [t.p("Запросов на согласование пока нет")]),
    )


@operator_pages.post("/review/{case_id}")
def review_command(
    request: Request,
    case_id: UUID,
    revision: Annotated[int, Form()],
    digest: Annotated[str, Form()],
    operation: Annotated[str, Form()],
    reason: Annotated[str, Form()] = "",
    external_id: Annotated[str, Form()] = "",
) -> Response:
    try:
        with request.app.state.engine.begin() as conn:
            actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
            if not actor:
                return notice(401)
            command = approvals.Bound(expected_revision=revision, payload_hash=digest)
            if operation in ("submit", "submit_minute"):
                submission = approvals.Submission(
                    **command.model_dump(), demo_minute=operation == "submit_minute"
                )
                approvals.submit(conn, actor, case_id, submission)
            elif operation == "revise":
                approvals.revise(conn, actor, case_id, command)
            elif operation in ("confirm", "reopen"):
                approvals.reconcile(
                    conn,
                    actor,
                    case_id,
                    approvals.Reconcile.model_validate(
                        dict(
                            command.model_dump(),
                            operation=operation,
                            external_id=external_id.strip(),
                        )
                    ),
                )
            else:
                approvals.decide(
                    conn,
                    actor,
                    case_id,
                    approvals.Decision.model_validate(
                        dict(command.model_dump(), decision=operation, reason=reason)
                    ),
                )
                return RedirectResponse(f"/review#review-{case_id}", 303)
    except (HTTPException, ValidationError) as exc:
        status = exc.status_code if isinstance(exc, HTTPException) else 422
        if operation in ("confirm", "reopen"):
            return page(
                "Сверка не завершена",
                t.p(
                    "Проверьте номер записи в CRM и текущий статус действия"
                    if operation == "confirm"
                    else "Повторно проверьте наличие записи в CRM"
                ),
                t.a("К сверке", href=f"/operator?selected={case_id}#draft-{case_id}"),
                status=status,
            )
        return page(
            "Решение не сохранено",
            t.p(
                "Укажите причину возврата"
                if operation == "return" and not reason.strip()
                else "Проверьте роль, данные и актуальность версии"
            ),
            t.a("К согласованию", href="/review"),
            status=status,
        )
    anchor = "case" if operation in ("revise", "reopen") else "draft"
    return RedirectResponse(f"/operator?selected={case_id}#{anchor}-{case_id}", 303)


@operator_pages.get("/operator")
def operator(request: Request, selected: UUID | None = None) -> Response:
    with request.app.state.engine.begin() as conn:
        actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
        if not actor:
            return notice(401)
        if actor.role != Role.OPERATOR:
            return RedirectResponse("/", 303)
        rows = api.visible_cases(conn, actor)
        items = []
        for row in rows:
            key = row["id"]
            parts = [
                t.h2(row["number"]),
                t.p(
                    row["original"][:500] or "Обращение с вложением", style="overflow-wrap:anywhere"
                ),
            ]
            if selected == key:
                current = analysis.latest(conn, actor, key, analysis.snapshot(conn, actor, key))
                parts.append(
                    details(current) if current else t.p("Переписка изменилась. Повторите разбор")
                )
                if current:
                    run_id = runs.current(conn, actor, key, current["revision"])
                    run_info = runs.view(conn, actor, run_id) if run_id else None
                    parts.append(execution(key, current["revision"], run_info))
                    if (
                        run_info
                        and run_info["status"] in ("finished", "waiting")
                        and current["route"] in ACTION_TYPES
                    ):
                        draft_info = proposals.read(conn, actor, key)
                        block = t.div(id=f"draft-{key}")
                        if (
                            draft_info
                            and approvals.current(conn, actor, key)
                            and draft_info["status"] != "draft"
                        ):
                            info = approvals.view(conn, actor, key)
                            block.add(review_panel(info, False))
                            if info["status"] == "pending":
                                block.add(
                                    t.form(
                                        t.button("Войти как Лидия", style="white-space:normal"),
                                        method="post",
                                        action="/demo/approver",
                                    )
                                )
                        elif row["state"] in ("processing", "needs_input"):
                            block.add(draft_panel(key, current["revision"], draft_info))
                            if (
                                draft_info
                                and draft_info["status"] == "draft"
                                and run_info["status"] == "finished"
                                and row["state"] == "processing"
                            ):
                                block.add(
                                    review_form(
                                        key,
                                        current["revision"],
                                        draft_info["payload_hash"],
                                        choose("Передать на согласование", "submit"),
                                        choose(
                                            "Демо · согласование на 1 минуту",
                                            "submit_minute",
                                            "outline",
                                        ),
                                    )
                                )
                        parts.append(block)
            if row["state"] in (
                "awaiting_approval",
                "approved",
                "rejected",
                "expired",
                "executing",
                "completed",
                "retry_wait",
                "reconciliation_required",
            ) or approvals.current(conn, actor, key):
                parts.append(
                    t.a(
                        "Открыть обращение " + row["number"],
                        href=f"/operator?selected={key}#case-{key}",
                    )
                )
            if row["state"] not in ("processing", "needs_input", "received", "failed"):
                items.append(t.section(*parts, id=f"case-{key}"))
                continue
            label = "Разобрать "
            if row["state"] == "failed":
                if not analysis.retryable(conn, actor, key):
                    parts.append(t.p("Ошибка действия. Требуется проверка", role="alert"))
                    items.append(t.section(*parts, id=f"case-{key}"))
                    continue
                label = "Повторить разбор "
                parts.append(t.p("Фоновый разбор не удался", role="alert"))
            parts.append(
                t.form(
                    t.button(label + row["number"], style="white-space:normal"),
                    method="post",
                    action=f"/operator/{key}",
                )
            )
            items.append(t.section(*parts, id=f"case-{key}"))
    return page(
        "Разбор обращений",
        t.p("Оператор Ирина · Локальное демо без отправки"),
        t.form(
            t.button("Перейти к согласованиям", cls="outline", style="white-space:normal"),
            method="post",
            action="/demo/approver",
        ),
        t.form(
            t.button("Вернуться к Анне", cls="secondary outline"),
            action="/demo/sender",
            method="post",
        ),
        *(items or [t.p("Обращений пока нет")]),
    )


@operator_pages.post("/operator/{case_id}")
def run(request: Request, case_id: UUID) -> Response:
    with request.app.state.engine.begin() as conn:
        actor = demo.lookup(conn, request.cookies.get(COOKIE, ""))
        if not actor:
            return notice(401)
        try:
            api.analyze(case_id, conn, actor)
        except HTTPException as exc:
            return page("Разбор недоступен", t.a("К обращениям", href="/"), status=exc.status_code)
    return RedirectResponse(f"/operator?selected={case_id}#case-{case_id}", 303)


def graph_response(request: Request, **options: Any) -> Response:
    try:
        result = runs.execute(request.app.state.engine, request.cookies.get(COOKIE, ""), **options)
    except HTTPException as exc:
        return page(
            "Запуск недоступен",
            t.p("Проверьте профиль и текущую версию обращения"),
            t.a("К обращениям", href="/"),
            status=exc.status_code,
        )
    key = result["case_id"]
    return RedirectResponse(f"/operator?selected={key}#case-{key}", 303)


@operator_pages.post("/operator/{case_id}/runs")
def start_graph(
    request: Request, case_id: UUID, expected_revision: int, pause: bool = False
) -> Response:
    return graph_response(
        request, case_id=case_id, expected_revision=expected_revision, pause_after_route=pause
    )


@operator_pages.post("/operator/runs/{run_id}/continue")
def continue_graph(request: Request, run_id: UUID) -> Response:
    return graph_response(request, run_id=run_id)


@operator_pages.post("/operator/runs/{run_id}/retry")
def retry_graph(request: Request, run_id: UUID, expected_step: int) -> Response:
    return graph_response(request, run_id=run_id, retry_step=expected_step)
