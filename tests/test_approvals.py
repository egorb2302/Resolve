from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException

from resolve import actions, approvals, db, delivery, demo
from resolve.api import create_app
from tests.test_delivery import SALE
from tests.test_demo import start, switch
from tests.test_proposals import prepare, submit

Headers = dict[str, str]
Body = dict[str, Any]


def pending(client: TestClient, text: str = SALE) -> tuple[Headers, str, Body]:
    h = start(client)
    path = submit(client, h, text)
    draft = prepare(client, h, path)
    url = path.removesuffix("proposals") + "approvals"
    command = {"expected_revision": 1, "payload_hash": draft["payload_hash"]}
    response = client.post(url, headers=h, json=command)
    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    assert client.post(url, headers=h, json=command).status_code == 409
    return h, url, command


def count_actions(engine: sa.Engine, url: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.scalar(
                sa.select(sa.func.count())
                .select_from(db.actions)
                .join(db.approvals, db.approvals.c.proposal_id == db.actions.c.proposal_id)
                .where(db.approvals.c.case_id == UUID(url.split("/")[1]))
            )
            or 0
        )


def execute(engine: sa.Engine, action_id: str) -> str:
    with engine.connect() as conn:
        event = conn.execute(
            sa.select(db.outbox.c.id).where(db.outbox.c.action_id == UUID(action_id))
        ).scalar_one()
    return delivery.handle(engine, event)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (SALE, "lead"),
        ("Ошибка экспорта Excel версия 3.2", "ticket"),
        ("Счёт № 81 от 23.02.2026. Поставщик Маяк. Сумма 12 540,71 RUB", "review_task"),
    ],
)
def test_resume_after_restart(client: TestClient, engine: sa.Engine, text: str, kind: str) -> None:
    h, url, command = pending(client, text)
    before = client.get(url, headers=h).json()
    assert before["action"] is None and before["sender"] == "Анна"
    assert count_actions(engine, url) == 0
    with TestClient(create_app(engine), base_url="http://testserver/api/v1/") as restarted:
        switch(restarted, h, "Лидия")
        assert restarted.get(url, headers=h).json()["thread_id"] == before["thread_id"]
        approved = restarted.post(
            url + "/decision", headers=h, json=dict(command, decision="approve")
        )
        assert approved.status_code == 200
        assert [e["kind"] for e in approved.json()["events"]] == ["submitted", "approved"]
        key = approved.json()["action"]["id"]
        assert execute(engine, key) == "completed"
        assert execute(engine, key) == "ignored"
        final = restarted.get(url, headers=h).json()
        assert final["status"] == "approved" and final["action"]["state"] == "completed"
        records = restarted.get("crm", headers=h).json()
        saved = next(r for r in records if r["reference"] == final["action"]["external_id"])
        fields = before["draft"]["payload"]["fields"]
        for field in ("symptom", "invoice_date", "deadline", "year"):
            if field in fields:
                assert fields[field] in saved["summary"]
        assert [r["kind"] for r in records if r["reference"] == final["action"]["external_id"]] == [
            kind
        ]
        assert len(records) == 7 and count_actions(engine, url) == 1
        assert (
            restarted.post(
                url + "/decision", headers=h, json=dict(command, decision="approve")
            ).status_code
            == 409
        )
        restarted.post("demo/reset", headers=h)
        with engine.connect() as conn:
            assert not conn.scalar(
                sa.text(
                    "select count(*) from resolve_approval.checkpoints where thread_id=:thread"
                ),
                {"thread": before["thread_id"]},
            )


@pytest.mark.parametrize("second", ["approve", "reject", "return"])
def test_race(client: TestClient, engine: sa.Engine, second: str) -> None:
    h, url, cmd = pending(client)
    switch(client, h, "Лидия")

    def decide(value: str) -> int:
        return client.post(
            url + "/decision", headers=h, json=dict(cmd, decision=value, reason="Проверено")
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(decide, ["approve", second])) == [200, 409]
    result = client.get(url, headers=h).json()
    assert len(result["events"]) == 2 and count_actions(engine, url) == int(
        result["status"] == "approved"
    )


@pytest.mark.parametrize("choice", ["return", "reject", "withdraw", "expire"])
def test_revision(client: TestClient, engine: sa.Engine, choice: str) -> None:
    h, url, cmd = pending(client)
    if choice == "expire":
        with engine.begin() as conn:
            conn.execute(
                db.approvals.update()
                .where(db.approvals.c.case_id == UUID(url.split("/")[1]))
                .values(expires_at=delivery.now(conn) - timedelta(seconds=1))
            )
        approvals.expire_due(engine)
        assert client.get(url, headers=h).json()["status"] == "expired"
    if choice in ("return", "reject"):
        switch(client, h, "Лидия")
        if choice == "return":
            assert (
                client.post(
                    url + "/decision", headers=h, json=dict(cmd, decision=choice, reason="  ")
                ).status_code
                == 422
            )
        result = client.post(
            url + "/decision", headers=h, json=dict(cmd, decision=choice, reason="Проверьте срок")
        ).json()
        assert result["status"] == {"return": "returned", "reject": "rejected"}[choice]
        assert result["events"][1]["reason"] == "Проверьте срок"
        switch(client, h, "Ирина")
    assert client.post(url + "/revise", headers=h, json=cmd).json()["revision"] == 2
    assert client.post(url + "/revise", headers=h, json=cmd).status_code == 409
    base = url.removesuffix("approvals")
    assert client.post(base + "runs?expected_revision=2", headers=h).status_code == 200
    updated = client.post(base + "proposals", headers=h, json={"expected_revision": 2}).json()
    fresh = {"expected_revision": 2, "payload_hash": updated["payload_hash"]}
    assert client.post(url, headers=h, json=fresh).status_code == 201
    switch(client, h, "Лидия")
    assert (
        client.post(url + "/decision", headers=h, json=dict(cmd, decision="approve")).status_code
        == 409
    )
    assert count_actions(engine, url) == 0
    assert (
        client.post(url + "/decision", headers=h, json=dict(fresh, decision="approve")).status_code
        == 200
    )


@pytest.mark.parametrize(
    "change", ["digest", "target", "sender", "role", "grant", "stored", "workspace"]
)
def test_no_effect(client: TestClient, engine: sa.Engine, change: str) -> None:
    h, url, cmd = pending(client)
    view = client.get(url, headers=h).json()
    assert (
        client.post(url + "/decision", headers=h, json=dict(cmd, decision="approve")).status_code
        == 403
    )
    switch(client, h, "Лидия")
    if change == "workspace":
        h = start(client)
        switch(client, h, "Лидия")
        assert client.get(url, headers=h).status_code == 404
    if change == "digest":
        cmd["payload_hash"] = "0" * 64
    with engine.begin() as conn:
        org = UUID(view["organization_id"])
        if change == "target":
            alt = conn.scalar(
                sa.select(db.teams.c.id).where(
                    db.teams.c.organization_id == org, db.teams.c.name == "Support"
                )
            )
            conn.execute(
                db.cases.update().where(db.cases.c.id == UUID(view["case_id"])).values(team_id=alt)
            )
        if change == "sender":
            other = conn.scalar(
                sa.select(db.users.c.id).where(
                    db.users.c.organization_id == org, db.users.c.name == "Лев"
                )
            )
            conn.execute(
                db.cases.update()
                .where(db.cases.c.id == UUID(view["case_id"]))
                .values(sender_id=other)
            )
        if change == "role":
            conn.execute(
                db.memberships.update()
                .where(db.memberships.c.organization_id == org, db.memberships.c.role == "approver")
                .values(role="admin")
            )
        if change == "grant":
            conn.execute(db.grants.delete().where(db.grants.c.team_id == UUID(view["team_id"])))
        if change == "stored":
            key = UUID(view["proposal_id"])
            data = conn.scalar(sa.select(db.drafts.c.data).where(db.drafts.c.id == key))
            data["payload"]["fields"]["amount"] = "1"
            conn.execute(db.drafts.update().where(db.drafts.c.id == key).values(data=data))
    assert client.post(
        url + "/decision", headers=h, json=dict(cmd, decision="approve")
    ).status_code in (403, 404, 409)
    assert count_actions(engine, url) == 0


@pytest.mark.parametrize("exists", [True, False])
def test_reconcile(client: TestClient, engine: sa.Engine, exists: bool) -> None:
    h, url, cmd = pending(client)
    switch(client, h, "Лидия")
    result = client.post(url + "/decision", headers=h, json=dict(cmd, decision="approve")).json()
    key = result["action"]["id"]
    with patch("resolve.actions.create_record", side_effect=delivery.UnknownResult):
        assert execute(engine, key) == "reconciliation_required"
    assert execute(engine, key) == "ignored"
    reference = f"L-{UUID(key).hex}"
    if exists:
        with engine.begin() as conn:
            action = actions.load(conn, UUID(result["organization_id"]), UUID(key))
            assert actions.create_record(conn, action) == reference
    confirm = dict(cmd, operation="confirm", external_id=reference)
    reopen = dict(cmd, operation="reopen")
    path = url + "/reconcile"
    assert client.post(path, headers=h, json=confirm).status_code == 403
    switch(client, h, "Ирина")
    assert client.post(path, headers=h, json=dict(confirm, external_id="L-110")).status_code == 409
    if exists:
        key_case = url.split("/")[1]
        client.cookies.set("resolve_demo", h["Authorization"].split()[1])
        error = client.post(
            f"http://testserver/review/{key_case}",
            data={
                "operation": "confirm",
                "revision": 1,
                "digest": cmd["payload_hash"],
                "external_id": "L-110",
            },
        )
        assert error.status_code == 409 and "номер записи" in error.text
        assert f"/operator?selected={key_case}#draft-{key_case}" in error.text
    assert client.post(path, headers=h, json=reopen if exists else confirm).status_code == 409
    accepted = client.post(path, headers=h, json=confirm if exists else reopen)
    assert accepted.json()["state"] == ("completed" if exists else "cancelled")
    assert client.post(path, headers=h, json=confirm if exists else reopen).status_code == 409
    assert execute(engine, key) == "ignored" and count_actions(engine, url) == 1
    assert len(client.get("crm", headers=h).json()) == 6 + int(exists)


def test_incomplete_draft(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    path = submit(client, h, "Не работает экспорт Excel")
    draft = prepare(client, h, path)
    url = path.removesuffix("proposals") + "approvals"
    assert (
        client.post(
            url, headers=h, json={"expected_revision": 1, "payload_hash": draft["payload_hash"]}
        ).status_code
        == 409
    )
    assert count_actions(engine, url) == 0


def test_stale_principal(client: TestClient, engine: sa.Engine) -> None:
    h, url, cmd = pending(client)
    switch(client, h, "Лидия")
    with engine.begin() as conn:
        reviewer = demo.lookup(conn, h["Authorization"].split()[1])
        assert reviewer
        with engine.begin() as other:
            other.execute(
                db.memberships.update()
                .where(db.memberships.c.user_id == reviewer.user_id)
                .values(role="admin")
            )
        with pytest.raises(HTTPException) as error:
            approvals.decide(
                conn,
                reviewer,
                UUID(url.split("/")[1]),
                approvals.Decision(**cmd, decision="reject"),
            )
        assert error.value.status_code == 403
    switch(client, h, "Ирина")
    assert client.get(url, headers=h).json()["status"] == "pending"


@pytest.mark.parametrize("quick", [True, False])
def test_approval_clock(client: TestClient, quick: bool) -> None:
    h = start(client)
    path = submit(client, h, SALE)
    draft = prepare(client, h, path)
    url = path.removesuffix("proposals") + "approvals"
    command = {"expected_revision": 1, "payload_hash": draft["payload_hash"]}
    body = dict(command, demo_minute=True) if quick else command
    assert client.post(url, headers=h, json=body).status_code == 201
    row = client.get(url, headers=h).json()
    ttl = client.get("demo/session", headers=h).json()["expires_at"]
    start_time = datetime.fromisoformat(row["submitted_at"])
    deadline = datetime.fromisoformat(row["expires_at"])
    assert deadline - start_time == (timedelta(minutes=1) if quick else timedelta(hours=24))
    assert datetime.fromisoformat(row["available_until"]) == min(
        deadline, datetime.fromisoformat(ttl)
    )
    if quick:
        with patch("resolve.delivery.now", return_value=deadline):
            assert client.get(url, headers=h).json()["status"] == "expired"
        assert client.post(url + "/revise", headers=h, json=command).json()["revision"] == 2


@pytest.mark.parametrize("locked", [False, True])
def test_isolated_expiration(client: TestClient, engine: sa.Engine, locked: bool) -> None:
    h, url, _ = pending(client)
    h2, url2, _ = pending(client)
    first = UUID(url.split("/")[1])
    with engine.begin() as conn:
        for idx, key in enumerate([first, UUID(url2.split("/")[1])]):
            conn.execute(
                db.approvals.update()
                .where(db.approvals.c.case_id == key)
                .values(expires_at=delivery.now(conn) - timedelta(minutes=2 - idx))
            )
    close = approvals.close

    def fail_one(conn: sa.Connection, row: Body, status: str) -> None:
        if row["case_id"] == first:
            raise HTTPException(409)
        close(conn, row, status)

    with (
        engine.begin() as locker,
        patch("resolve.approvals.close", side_effect=fail_one) as attempt,
        patch("resolve.approvals.EXPIRY_BATCH", 1),
    ):
        if locked:
            assert demo.lookup(locker, h["Authorization"].split()[1])
        cursor = approvals.expire_due(engine)
        assert cursor and attempt.call_count == int(not locked)
        cursor = approvals.expire_due(engine, cursor)
        assert cursor and approvals.expire_due(engine, cursor) is None
    with engine.connect() as conn:
        assert (
            conn.scalar(
                sa.select(db.approvals.c.status).where(
                    db.approvals.c.case_id == UUID(url2.split("/")[1])
                )
            )
            == "expired"
        )
    approvals.expire_due(engine)
    assert client.get(url, headers=h).json()["status"] == "expired"
    assert len(client.get(url2, headers=h2).json()["events"]) == 2
