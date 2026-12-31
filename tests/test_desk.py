import asyncio

import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import db, demo, desk
from tests.test_demo import switch


def start(client: TestClient) -> dict[str, str]:
    response = client.post("desk/start")
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def test_replay(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    token = h["Authorization"].split()[1]
    result = client.get("desk", headers=h).json()
    cursor = result["cursor"]
    with engine.begin() as conn:
        actor = demo.lookup(conn, token)
        assert actor
    assert desk.batch(engine, token, actor.user_id, actor.role, cursor) == []
    first = result["rows"][0]
    assert first["analysis"]["missing"] == ["year"]
    path = f"cases/{first['id']}"
    cmd = {"expected_revision": 1, "body": "Which year?"}
    assert client.post(path + "/clarifications", headers=h, json=cmd).status_code == 200
    assert client.post(path + "/clarifications", headers=h, json=cmd).status_code == 409
    assert (
        client.post(
            path + "/edits", headers=h, json={"expected_revision": 1, "fields": {"year": "2028"}}
        ).status_code
        == 409
    )

    async def reconnect() -> int:
        stream = desk.stream(engine, token, actor, cursor)
        await anext(stream)
        frame = await anext(stream)
        await stream.aclose()
        return int(frame.splitlines()[0].split(": ")[1])

    last = asyncio.run(reconnect())
    assert last > cursor
    other = start(client)
    assert client.get(path, headers=other).status_code == 404
    assert desk.batch(engine, token, actor.user_id, actor.role, last) == []
    switch(client, h, "Anna Reed")
    assert desk.batch(engine, token, actor.user_id, actor.role, last) is None
    attempt = client.post("intake/attempts?number=R-101", headers=h).json()
    reply = {**h, "Idempotency-Key": attempt["key"]}
    for _ in range(2):
        assert (
            client.post(path + "/messages", headers=reply, json={"text": "2028"}).status_code == 202
        )
    switch(client, h, "Iris Chen")
    detail = client.get(path, headers=h).json()
    assert len(detail["messages"]) == 2 and not detail["question"]
    assert client.post(path + "/analysis", headers=h).json()["missing"] == []
    ids = desk.batch(engine, token, actor.user_id, actor.role, last)
    assert ids and ids == sorted(set(ids)) and ids[0] > last
    assert desk.batch(engine, token, actor.user_id, actor.role, ids[-1]) == []
    assert client.post("desk/reset", headers=h).status_code == 201
    with engine.connect() as conn:
        for t in (db.desk_events, db.clarifications):
            assert not conn.scalar(
                sa.select(t.c.id).where(t.c.organization_id == actor.organization_id)
            )


def test_document_access(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Anna Reed")
    key = client.post("intake/attempts", headers=h).json()["key"]
    receipt = client.post(
        "intake/messages",
        headers={**h, "Idempotency-Key": key},
        files={"files": ("example.txt", b"invoice 8041", "text/plain")},
    ).json()
    switch(client, h, "Iris Chen")
    path = "cases/" + receipt["case_id"]
    doc = client.get(path, headers=h).json()["messages"][0]["attachments"][0]
    url = path + "/files/" + doc["id"]
    assert client.get(url, headers=h).content == b"invoice 8041"
    assert client.get(url, headers=start(client)).status_code == 404
    switch(client, h, "Daniel Cole")
    assert client.get(url, headers=h).status_code == 404
    switch(client, h, "Anna Reed")
    assert client.get(url, headers=h).status_code == 403


def test_access_change_invalidates_stream(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    token = h["Authorization"].split()[1]
    view = client.get("desk", headers=h).json()
    with engine.begin() as conn:
        actor = demo.lookup(conn, token)
        assert actor
        conn.execute(db.grants.delete().where(db.grants.c.user_id == actor.user_id))
    assert (
        desk.batch(engine, token, actor.user_id, actor.role, view["cursor"], view["scope"]) is None
    )
    assert client.get("desk", headers=h).json()["rows"] == []


def test_edit_survives_reply(client: TestClient) -> None:
    h = start(client)
    path = "cases/" + client.get("desk", headers=h).json()["rows"][0]["id"]
    edit = {"expected_revision": 1, "fields": {"year": "2028"}}
    assert client.post(path + "/edits", headers=h, json=edit).status_code == 200
    for rev, body in [(2, "Thank you"), (3, "2029")]:
        cmd = {"expected_revision": rev, "body": "Any updates?"}
        assert client.post(path + "/clarifications", headers=h, json=cmd).is_success
        switch(client, h, "Anna Reed")
        key = client.post("intake/attempts?number=R-101", headers=h).json()["key"]
        assert client.post(
            path + "/messages", headers={**h, "Idempotency-Key": key}, json={"text": body}
        ).is_success
        switch(client, h, "Iris Chen")
        current = client.post(path + "/analysis", headers=h).json()
        if rev == 2:
            assert any(f.get("edited_by") and f["value"] == "2028" for f in current["fields"])
        else:
            assert "conflict:year" in current["issues"]


def test_explicit_correction(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Anna Reed")
    key = client.post("intake/attempts", headers=h).json()["key"]
    body = "Invoice 350 dated 2026-02-12. Supplier: Northwind. Total: $0."
    path = (
        "cases/"
        + client.post(
            "intake/messages", headers={**h, "Idempotency-Key": key}, json={"text": body}
        ).json()["case_id"]
    )
    switch(client, h, "Iris Chen")
    assert "invalid_amount" in client.post(path + "/analysis", headers=h).json()["issues"]
    cmd = {"route": "Operations", "expected_revision": 1, "fields": {"currency": "USD"}}
    assert client.post(path + "/edits", headers=h, json=cmd).status_code == 409
    assert (
        client.post(
            path + "/edits", headers=h, json=dict(cmd, fields={"amount": "450", "currency": "USD"})
        ).json()["issues"]
        == []
    )
    for rev, reply in [(2, "Thank you"), (3, "Total: $0.")]:
        cmd2 = {"expected_revision": rev, "body": "Anything else?"}
        assert client.post(path + "/clarifications", headers=h, json=cmd2).is_success
        switch(client, h, "Anna Reed")
        key = client.post("intake/attempts?case_id=" + path.split("/")[1], headers=h).json()["key"]
        assert client.post(
            path + "/messages", headers={**h, "Idempotency-Key": key}, json={"text": reply}
        ).is_success
        switch(client, h, "Iris Chen")
        current = client.post(path + "/analysis", headers=h).json()
        if rev == 2:
            assert current["route"] == "Operations" and current["issues"] == []
            assert any(f["value"] == "450.00" for f in current["fields"])
        else:
            assert "invalid_amount" in current["issues"]
