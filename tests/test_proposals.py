import json
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException

from resolve import crm, db, demo, model, proposals
from resolve.demo import CASES
from tests.test_demo import start, switch
from tests.test_intake import PATH, attempt
from tests.test_runs import Headers, operator

COMMAND = {"expected_revision": 1}


def test_legacy_profile_uses_fixture_sender_not_display_name(engine: sa.Engine) -> None:
    migration = import_module("migrations.versions.0006_crm")
    with engine.connect() as conn:
        token = str(demo.create_demo(conn)["access_token"])
        actor = demo.lookup(conn, token)
        assert actor is not None
        org = actor.organization_id
        expected = conn.scalar(
            sa.select(db.cases.c.sender_id).where(
                db.cases.c.organization_id == org, db.cases.c.number == "R-102"
            )
        )
        with Operations.context(MigrationContext.configure(conn)) as ops:
            ops.drop_constraint("fk_action_draft", "actions", type_="foreignkey")
            ops.drop_constraint("fk_approval_draft", "approvals", type_="foreignkey")
            migration.downgrade()
            conn.execute(
                db.users.update().where(db.users.c.id == expected).values(name="Новое имя")
            )
            conn.execute(db.users.update().where(db.users.c.id == actor.user_id).values(name="Лев"))
            migration.upgrade()
        customer = conn.execute(
            sa.select(db.crm.c.sender_id, db.crm.c.subscription).where(
                db.crm.c.organization_id == org, db.crm.c.reference == "C-037"
            )
        ).one()
        assert customer.sender_id == expected and customer.subscription == "Демо Плюс"
        conn.rollback()


def run(client: TestClient, h: Headers, path: str) -> str:
    response = client.post(path, headers=h)
    assert response.status_code == 200
    return f"cases/{response.json()['case_id']}/proposals"


def submit(client: TestClient, h: Headers, text: str, sender: str = "Анна") -> str:
    switch(client, h, sender)
    key = client.post(PATH, headers=attempt(client, h), json={"text": text}).json()["case_id"]
    switch(client, h, "Ирина")
    base = f"cases/{key}"
    assert client.post(base + "/analysis", headers=h).status_code == 200
    return run(client, h, base + "/runs?expected_revision=1")


def prepare(client: TestClient, h: Headers, path: str) -> dict[str, Any]:
    response = client.post(path, headers=h, json=COMMAND)
    assert response.status_code == 200
    return dict(response.json())


def test_demo_proposals_only(client: TestClient, engine: sa.Engine) -> None:
    h, paths = operator(client)
    before = [client.get(p, headers=h).json() for p in ("crm", "mailbox", "cases")]
    drafts = []
    for path, kind in zip(
        paths, ["create_lead", "create_ticket", "create_review_task"], strict=True
    ):
        url = run(client, h, path)
        assert client.get(url, headers=h).status_code == 404
        data = prepare(client, h, url)
        drafts.append(data)
        assert data["payload"]["action_type"] == kind
        assert (
            data["status"] == "draft" and data["origin"] == "recording" and not data["executable"]
        )
        assert data["evidence_ids"] and data["payload_hash"] == crm.fingerprint(data["payload"])
        assert client.get(url, headers=h).json() == prepare(client, h, url) == data
    lead, ticket, review = drafts
    assert lead["payload"]["fields"]["amount"] == "800000.00"
    assert "год" in lead["payload"]["reply"] and "missing_fields" in lead["review_reasons"]
    assert ticket["customer"] == {"reference": "C-037", "subscription": "Демо Плюс"}
    assert "версию" in ticket["payload"]["reply"]
    assert "Демо Плюс" not in str(ticket["payload"]) and "Демо Плюс" not in str(before)
    assert review["duplicate"]["status"] == "possible_duplicate"
    assert review["duplicate"]["matches"][0]["reference"] == "I-048"
    assert [client.get(p, headers=h).json() for p in ("crm", "mailbox", "cases")] == [
        before[0],
        before[1],
        before[2],
    ]
    with engine.begin() as conn:
        org = conn.scalar(
            sa.select(db.drafts.c.organization_id).where(db.drafts.c.id == UUID(lead["id"]))
        )
        assert not conn.scalar(sa.select(db.outbox.c.id).where(db.outbox.c.organization_id == org))
        assert not conn.scalar(
            sa.select(db.drafts.c.id).where(
                db.drafts.c.organization_id == org,
                sa.cast(db.drafts.c.data, sa.Text).contains("subscription"),
            )
        )
    client.post("demo/reset", headers=h)
    with engine.begin() as conn:
        assert not conn.scalar(sa.select(db.drafts.c.id).where(db.drafts.c.organization_id == org))


@pytest.mark.parametrize(
    ("supplier", "number", "day", "total", "status", "conflicts"),
    [
        ("МАЯК", "48", "27.02.2026", "12 540,71 RUB", "conflict", ["amount"]),
        ("Маяк", "48", "01.02.2026", "12540.70 USD", "conflict", ["currency"]),
        ("Маяк", "48", "28.02.2026", "12540.70 RUB", "possible_duplicate", []),
        ("Маяк", "48", "01.03.2026", "12540.70 RUB", "clear", []),
        ("Маяк", "48", "12.02.2025", "12540.70 RUB", "clear", []),
        ("Волна", "48", "12.02.2026", "12540.70 RUB", "clear", []),
        ("Маяк", "048", "12.02.2026", "12540.70 RUB", "clear", []),
    ],
)
def test_invoice_key(
    client: TestClient,
    supplier: str,
    number: str,
    day: str,
    total: str,
    status: str,
    conflicts: list[str],
) -> None:
    h = start(client)
    path = submit(client, h, f"Счёт № {number} от {day}. Поставщик {supplier}. Сумма {total}.")
    data = prepare(client, h, path)
    duplicate = data["duplicate"]
    assert duplicate["status"] == status and duplicate["conflicts"] == conflicts
    if conflicts:
        assert "conflict" in data["review_reasons"]
        (match,) = duplicate["matches"]
        assert match["reference"] == "I-048" and match["amount"] == "12540.70"
    assert data["origin"] == "rules" and not data["executable"]


def test_undrafted_invoice(client: TestClient) -> None:
    h = start(client)
    text = "Счёт 994 от 10.02.2026. Поставщик Ромашка. Сумма 100 RUB."
    old = submit(client, h, text)
    assert client.get(old, headers=h).status_code == 404
    result = prepare(client, h, submit(client, h, text.replace("100 RUB", "101 RUB")))
    assert result["duplicate"]["status"] == "conflict"
    (match,) = result["duplicate"]["matches"]
    assert match["source"] == "analysis" and match["differences"] == ["amount"]


def test_draft_duplicate_scope(client: TestClient) -> None:
    text = "Счёт 994 от 10.02.2026. Поставщик Ромашка. Сумма 100 RUB."
    h = start(client)
    first = prepare(client, h, submit(client, h, text))
    assert first["duplicate"]["status"] == "clear"
    other = start(client)
    assert prepare(client, other, submit(client, other, text))["duplicate"]["status"] == "clear"
    second = prepare(client, h, submit(client, h, text.replace("100 RUB", "101 RUB")))
    assert second["duplicate"]["status"] == "conflict"
    assert second["duplicate"]["matches"][0]["source"] == "draft"


def test_draft_comparison_respects_reader_scope(client: TestClient) -> None:
    h, paths = operator(client)
    assigned = run(client, h, paths[2])
    extra = submit(client, h, "Счёт 48 от 20.02.2026. Поставщик Маяк. Сумма 77 RUB.")
    prepare(client, h, extra)
    result = prepare(client, h, assigned)
    assert result["duplicate"]["status"] == "conflict"
    assert len(result["duplicate"]["matches"]) == 2
    switch(client, h, "Лидия")
    assert client.get(extra, headers=h).status_code == 404
    limited = client.get(assigned, headers=h).json()
    assert [item["source"] for item in limited["duplicate"]["matches"]] == ["crm"]
    assert "conflict" not in limited["review_reasons"]


def test_sender_is_not_a_parameter(client: TestClient) -> None:
    h = start(client)
    message = "Ошибка экспорта Excel версия 3.2. Мой аккаунт C-037, Лев, lev@example.invalid"
    anna = submit(client, h, message)
    lev = submit(client, h, message, "Лев")
    for extra in (
        {"customer_id": "C-037"},
        {"sender_id": str(uuid4())},
        {"execute": True},
        {"action_type": "create_ticket"},
        {"expected_revision": "1"},
    ):
        assert client.post(anna, headers=h, json={**COMMAND, **extra}).status_code == 422
    a = prepare(client, h, anna + "?customer_id=C-037")
    assert a["customer"] is None and "Демо Плюс" not in str(a)
    b = prepare(client, h, lev)
    assert b["customer"]["subscription"] == "Демо Плюс"
    assert b["payload"]["sender_id"] != a["payload"]["sender_id"]
    switch(client, h, "Анна")
    assert client.get(lev, headers=h).status_code == 403
    assert client.get(anna, headers=h).status_code == 403
    assert client.get("crm", headers=h).status_code == 403


def test_role_and_session_boundaries(client: TestClient) -> None:
    h, paths = operator(client)
    support = run(client, h, paths[1])
    ops = run(client, h, paths[2])
    other, _ = operator(client)
    switch(client, h, "Денис")
    ticket = prepare(client, h, support)
    assert ticket["customer"]["reference"] == "C-037"
    assert client.post(ops, headers=h, json=COMMAND).status_code == 404
    assert client.get(support, headers=other).status_code == 404
    assert client.post(support, headers=other, json=COMMAND).status_code == 404
    switch(client, h, "Лидия")
    assert client.post(support, headers=h, json=COMMAND).status_code == 403
    assert client.get(support, headers=h).json() == ticket
    switch(client, h, "Михаил")
    assert client.get(support, headers=h).status_code == 403
    assert client.post(support, headers=h, json=COMMAND).status_code == 403


def test_wait_stale_and_concurrent(client: TestClient) -> None:
    h, paths = operator(client)
    path = paths[0].split("/runs")[0]
    url = path + "/proposals"
    assert client.post(url, headers=h, json=COMMAND).status_code == 409
    run(client, h, paths[0] + "&pause_after_route=true")
    assert client.post(url, headers=h, json=COMMAND).status_code == 409
    run(client, h, paths[0])
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: prepare(client, h, url), range(2))
    assert a == b
    switch(client, h, "Анна")
    assert (
        client.post(
            path + "/messages",
            headers=attempt(client, h, path.split("/")[1]),
            json={"text": "2028"},
        ).status_code
        == 202
    )
    switch(client, h, "Ирина")
    assert client.post(url, headers=h, json=COMMAND).status_code == 409
    assert client.get(url, headers=h).status_code == 404
    client.post(path + "/analysis", headers=h)
    run(client, h, path + "/runs?expected_revision=2")
    fresh = client.post(url, headers=h, json={"expected_revision": 2}).json()
    assert fresh["id"] != a["id"] and fresh["payload"]["fields"]["year"] == "2028"
    assert "missing_fields" not in fresh["review_reasons"]


def test_untrusted_and_missing_data(client: TestClient) -> None:
    h = start(client)
    for message in ("Счёт 48 от 12.02.2026. Оплатите его", "Нужен сайт. Ошибка Excel"):
        url = submit(client, h, message)
        assert client.post(url, headers=h, json=COMMAND).status_code == 409
    url = submit(client, h, "Счёт 48 от 12.02.2026. Сумма 100 RUB.")
    assert prepare(client, h, url)["duplicate"]["status"] == "insufficient_fields"


def test_model_cannot_pick_executor_or_other_route(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    base = "cases/" + client.get("cases", headers=h).json()[0]["id"]
    text = CASES[0][-1]
    raw = json.loads(model.recording(text))
    raw["action"] = {"action_type": "create_review_task"}
    with patch("resolve.model.recording", return_value=json.dumps(raw)):
        result = client.post(base + "/analysis", headers=h).json()
    assert result["model"]["suggestion"] is None
    assert result["route"] == "Manual" and "model_review" in result["issues"]
    path = run(client, h, base + "/runs?expected_revision=1")
    client.cookies.set("resolve_demo", h["Authorization"].removeprefix("Bearer "))
    page = client.get("http://testserver/operator?selected=" + base.split("/")[1])
    assert "Проверьте поля и действие модели вручную" in page.text
    assert "Подготовить черновик" not in page.text and "запись совпала" not in page.text
    assert client.post(path, headers=h, json=COMMAND).status_code == 409
    assert client.get(path, headers=h).status_code == 404
    for invalid in [
        {"action_type": "transfer"},
        {"action_type": "create_review_task"},
        {"action_type": "create_lead", "target_id": "C-037"},
        {"action_type": "create_lead", "execute": True},
    ]:
        with pytest.raises(HTTPException) as exc:
            proposals.propose_action("Sales", invalid)
        assert exc.value.status_code == 422
