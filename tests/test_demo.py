import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import db, demo
from resolve.api import create_app


def start(c: TestClient) -> dict[str, str]:
    response = c.post("demo/sessions")
    assert response.status_code == 201
    assert response.json()["mode"] == "demo"
    assert response.headers["cache-control"] == "no-store"
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def account(c: TestClient, headers: dict[str, str], name: str) -> str:
    accounts = c.get("demo/session", headers=headers).json()["accounts"]
    return str(next(a["id"] for a in accounts if a["name"] == name))


def switch(c: TestClient, headers: dict[str, str], name: str) -> None:
    response = c.put(
        "demo/account", headers=headers, json={"account_id": account(c, headers, name)}
    )
    assert response.status_code == 200


def snapshot(c: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    return {
        path: c.get(path, headers=headers).json()
        for path in ["demo/session", "cases", "crm", "mailbox"]
    }


def test_isolated_reset(client: TestClient) -> None:
    a, b = start(client), start(client)
    for h in (a, b):
        switch(client, h, "Ирина")
        mail_id = client.get("mailbox", headers=h).json()[0]["id"]
        for _ in range(2):
            assert client.put(f"mailbox/{mail_id}/read", headers=h).json()["is_read"] is True
    first, second = snapshot(client, a), snapshot(client, b)
    for path in ("cases", "crm", "mailbox"):
        assert {r["id"] for r in first[path]}.isdisjoint(r["id"] for r in second[path])
    foreign = first["cases"][0]["id"]
    assert client.get(f"cases/{foreign}", headers=b).status_code == 404
    assert client.put(f"mailbox/{first['mailbox'][0]['id']}/read", headers=b).status_code == 404
    assert (
        client.put(
            "demo/account", headers=a, json={"account_id": account(client, b, "Ирина")}
        ).status_code
        == 404
    )
    reset = client.post("demo/reset", headers=a)
    assert reset.status_code == 201
    assert client.get("demo/session", headers=a).status_code == 401
    assert client.post("demo/reset", headers=a).status_code == 401
    new = {"Authorization": "Bearer " + reset.json()["access_token"]}
    assert client.get("demo/session", headers=new).json()["role"] == "sender"
    switch(client, new, "Ирина")
    assert client.get(f"cases/{foreign}", headers=new).status_code == 404
    restored = snapshot(client, new)
    assert restored["mailbox"][0]["is_read"] is False
    for path in ("cases", "crm"):
        assert [{k: v for k, v in row.items() if k != "id"} for row in restored[path]] == [
            {k: v for k, v in row.items() if k != "id"} for row in first[path]
        ]
    assert second["mailbox"][0]["is_read"] is True
    assert snapshot(client, b) == second


def test_sender_and_role_inputs(client: TestClient) -> None:
    h = start(client)
    fake = {**h, "X-Role": "admin", "X-User-Id": account(client, h, "Ирина")}
    assert client.get("crm?role=operator", headers=fake).status_code == 403
    assert client.get("mailbox", headers=fake).status_code == 403
    assert (
        client.put(
            "demo/account",
            headers=h,
            json={"account_id": account(client, h, "Анна"), "role": "operator"},
        ).status_code
        == 422
    )
    assert client.get("cases?role=operator", headers=fake).json() == [
        {"number": "R-101", "status": "needs_input"},
        {"number": "R-103", "status": "received"},
    ]
    switch(client, h, "Ирина")
    own, other, _ = client.get("cases", headers=h).json()
    switch(client, h, "Анна")
    assert client.get("cases/" + own["id"], headers=h).json() == {
        "number": "R-101",
        "status": "needs_input",
    }
    assert client.get("cases/" + other["id"], headers=h).status_code == 404
    switch(client, h, "Лев")
    assert client.get("cases", headers=h).json() == [{"number": "R-102", "status": "received"}]


def test_teams_and_read_only_roles(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    data = snapshot(client, h)
    assert {row["team"] for row in data["cases"]} == {"Sales", "Support", "Operations"}
    assert {r["kind"] for r in data["crm"]} == {
        "lead",
        "order",
        "ticket",
        "customer",
        "review_task",
        "invoice",
    }
    assert next(r["amount"] for r in data["crm"] if r["kind"] == "invoice") == "12540.70"
    assert data["mailbox"][0]["recipient"].endswith(".invalid")
    switch(client, h, "Денис")
    assert [row["team"] for row in client.get("cases", headers=h).json()] == ["Support"]
    assert client.get("cases/" + data["cases"][0]["id"], headers=h).status_code == 404
    assert {r["kind"] for r in client.get("crm", headers=h).json()} == {"ticket", "customer"}
    switch(client, h, "Лидия")
    assert client.get("cases", headers=h).json() == data["cases"]
    assert client.put("mailbox/" + data["mailbox"][0]["id"] + "/read", headers=h).status_code == 403
    switch(client, h, "Михаил")
    for path in ("cases", "mailbox", "crm"):
        assert client.get(path, headers=h).status_code == 403


def test_expiry_and_purge(engine: sa.Engine, client: TestClient) -> None:
    a, b = start(client), start(client)
    switch(client, b, "Ирина")
    before = snapshot(client, b)
    with engine.begin() as conn:
        org = conn.scalar(
            sa.select(db.sessions.c.organization_id).where(
                db.sessions.c.token_digest == demo.digest(a["Authorization"].split()[1])
            )
        )
        assert isinstance(org, UUID)
        conn.execute(
            db.organizations.update()
            .where(db.organizations.c.id == org)
            .values(expires_at=sa.func.now())
        )
    assert client.get("demo/session", headers=a).status_code == 401
    demo.purge_expired(engine)
    with engine.begin() as conn:
        for table in db.metadata.sorted_tables:
            key = table.c.id if table is db.organizations else table.c.organization_id
            assert not conn.scalar(sa.select(sa.exists().where(key == org)))
    assert snapshot(client, b) == before


def test_racing_resets(client: TestClient) -> None:
    headers = start(client)
    gate = Barrier(2)

    def attempt() -> int:
        gate.wait(timeout=5)
        return client.post("demo/reset", headers=headers).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(attempt) for _ in range(2)]
        assert sorted(f.result(timeout=10) for f in results) == [201, 401]


def test_purge_at_startup(engine: sa.Engine) -> None:
    org = uuid4()
    with engine.begin() as conn:
        conn.execute(
            db.organizations.insert().values(id=org, name="Expired", expires_at=sa.func.now())
        )
    with TestClient(create_app(engine)):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with engine.connect() as conn:
                if not conn.scalar(sa.select(sa.exists().where(db.organizations.c.id == org))):
                    return
            time.sleep(0.05)
        pytest.fail("Expired demo survived startup")


def test_failed_reset_rolls_back(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    before = snapshot(client, h)
    with patch(
        "resolve.demo.create_demo", side_effect=sa.exc.OperationalError(None, None, Exception())
    ):
        response = client.post("demo/reset", headers=h)
    assert response.status_code == 503
    assert response.json()["retryable"] is True
    assert snapshot(client, h) == before


def test_revocation_and_db_boundary(engine: sa.Engine, client: TestClient) -> None:
    a, b = start(client), start(client)
    switch(client, a, "Ирина")
    actor = UUID(account(client, a, "Ирина"))
    foreign = UUID(account(client, b, "Лев"))
    with engine.begin() as conn:
        conn.execute(
            db.memberships.update().where(db.memberships.c.user_id == actor).values(role="admin")
        )
    assert client.get("crm", headers=a).status_code == 403
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            db.sessions.update().where(db.sessions.c.user_id == actor).values(user_id=foreign)
        )


def test_health_and_errors(client: TestClient) -> None:
    assert client.get("health/live").json() == {"live": True}
    assert client.get("health/ready").json() == {"ready": True}
    for path in ("demo/session", "cases", "crm", "mailbox"):
        res = client.get(path)
        assert res.status_code == 401
        assert set(res.json()) == {"request_id", "retryable", "code", "message"}
        assert res.json()["request_id"] == res.headers["X-Request-ID"]
    res = client.get("cases/" + str(uuid4()), headers=start(client))
    assert res.status_code == 404
