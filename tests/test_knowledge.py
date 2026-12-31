import json
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient

from resolve import crm, db, demo
from tests.test_demo import start, switch
from tests.test_intake import PATH, attempt
from tests.test_proposals import prepare, submit
from tests.test_runs import operator

EXAMPLE = "После обновления не работает экспорт Excel версия 3.2"


def test_filter_before_top_one(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    with engine.begin() as conn:
        actor = demo.lookup(conn, h["Authorization"].split()[1])
        assert actor
        v, b = db.article_versions.c, db.chunks.c
        internal = sa.select(v.id).where(
            v.organization_id == actor.organization_id, v.audience == "internal"
        )
        conn.execute(
            db.chunks.update().where(b.version_id.in_(internal)).values(keywords="экспорт " * 20)
        )
        query = sa.func.plainto_tsquery("russian", "экспорт")
        top = conn.scalar(
            sa.select(v.audience)
            .join(db.chunks, b.version_id == v.id)
            .where(v.organization_id == actor.organization_id)
            .order_by(sa.func.ts_rank_cd(b.vector, query).desc())
            .limit(1)
        )
        assert top == "internal"
    data = prepare(client, h, submit(client, h, EXAMPLE))
    assert data["payload"]["knowledge"]["citation"]["code"] == "EX32"


def test_existing_sessions_and_reset(engine: sa.Engine) -> None:
    migration = import_module("migrations.versions.0007_knowledge")
    with engine.connect() as conn:
        actor = demo.lookup(conn, str(demo.create_demo(conn)["access_token"]))
        assert actor
        org = actor.organization_id
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
            migration.upgrade()
        for table, count in [(db.kb_articles, 12), (db.article_versions, 24), (db.chunks, 24)]:
            assert (
                conn.scalar(sa.select(sa.func.count()).where(table.c.organization_id == org))
                == count
            )
        conn.execute(db.organizations.delete().where(db.organizations.c.id == org))
        for table in (db.kb_articles, db.article_versions, db.chunks):
            assert not conn.scalar(sa.select(table.c.id).where(table.c.organization_id == org))
        conn.rollback()


@pytest.mark.parametrize(
    ("text", "code", "phrase"),
    [
        (EXAMPLE, "EX32", "Выгрузить"),
        ("Excel v3.2 не работает экспорт с 28.12.2026", "EX32", "Выгрузить"),
        ("Ошибка экспорта Excel v3.2, файл 2,5 МБ", "EX32", "Выгрузить"),
        ("Ошибка экспорта Excel версия 3.1", "EX31", "Сохранить копию"),
        ("Ошибка экспорта Word v3.2", "WD32", "Создать PDF"),
        ("Ошибка импорта Excel версия 3.2", "IM32", "разделитель"),
        ("Ошибка отчета 1C версия 8.3", "AC83", "Сформировать"),
        ("Не работает вход в CRM v3.2", "CR32", "свою организацию"),
    ],
)
def test_source_and_trace(client: TestClient, text: str, code: str, phrase: str) -> None:
    h = start(client)
    path = submit(client, h, text)
    data = prepare(client, h, path)
    payload = data["payload"]
    citation = payload["knowledge"]["citation"]
    assert citation["code"] == code and citation["edition"] == 2
    assert phrase in citation["quote"] and citation["quote"] in payload["reply"]
    assert data["payload_hash"] == crm.fingerprint(payload)
    assert prepare(client, h, path) == data
    assert client.get(citation["href"].removeprefix("/api/v1/"), headers=h).json() == citation
    trace = client.get("runs/" + data["run_id"], headers=h).json()
    assert trace["events"][1]["knowledge"] == {
        "status": "matched",
        "chunk_id": citation["chunk_id"],
        "digest": crm.fingerprint(payload["knowledge"]),
    }
    assert phrase not in json.dumps(trace, ensure_ascii=False)


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("Не работает экспорт Excel", "ask_version"),
        ("Не работает экспорт Excel v9.9", "ask_version"),
        ("Не работает экспорт Excel v3.2-beta", "ask_version"),
        ("Не работает экспорт Excel v3.2–beta", "ask_version"),
        ("Не работает экспорт Excel v3.2 – beta", "ask_version"),
        ("Не работает экспорт Excel v3.2 или 3.1", "ask_version"),
        ("Не работает экспорт Excel v3.2/3.1", "ask_version"),
        ("После обновления Excel с версии 3.1 до 3.2 не работает экспорт", "ask_version"),
        ("Не работает экспорт Excel v3.2.0", "ask_version"),
        ("Не работает экспорт версия 3.2", "ask_product"),
        ("Ошибка печати Excel версия 3.2", "manual_review"),
        ("Ошибка импорта и экспорта Excel версия 3.2", "manual_review"),
    ],
)
def test_no_guessing(client: TestClient, text: str, status: str) -> None:
    h = start(client)
    data = prepare(client, h, submit(client, h, text))
    assert data["payload"]["knowledge"] == {"status": status}
    assert "knowledge_" + status in data["review_reasons"]
    assert ("версию" in data["payload"]["reply"]) == (status == "ask_version")
    trace = client.get("runs/" + data["run_id"], headers=h).json()
    assert trace["status"] == "waiting"
    if status == "ask_version":
        assert trace["outcome"] == "ask_version"


def test_changed_before_draft(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    path = submit(client, h, EXAMPLE)
    with engine.begin() as conn:
        actor = demo.lookup(conn, h["Authorization"].split()[1])
        assert actor
        b = db.chunks.c
        conn.execute(
            db.chunks.update()
            .where(b.organization_id == actor.organization_id)
            .values(body="Новая инструкция")
        )
    hidden = prepare(client, h, path)
    assert hidden["status"] == "needs_review"
    assert hidden["payload"]["reply"] == ""
    assert hidden["payload"]["knowledge"] == {"status": "changed"}


@pytest.mark.parametrize("legacy", [True, False])
def test_refresh(client: TestClient, engine: sa.Engine, legacy: bool) -> None:
    h = start(client)
    path = submit(client, h, EXAMPLE)
    base = path.removesuffix("/proposals")
    original = prepare(client, h, path)
    payload = original["payload"]
    citation = payload["knowledge"]["citation"]
    with engine.begin() as conn:
        if legacy:
            data = conn.scalar(
                sa.select(db.drafts.c.data).where(db.drafts.c.id == UUID(original["id"]))
            )
            data["payload"].pop("knowledge")
            data["payload"]["reply"] = "Старый ответ"
            conn.execute(
                db.drafts.update()
                .where(db.drafts.c.id == UUID(original["id"]))
                .values(data=data, payload_hash=crm.fingerprint(data["payload"]))
            )
        else:
            conn.execute(
                db.chunks.update()
                .where(db.chunks.c.id == UUID(citation["chunk_id"]))
                .values(body="Новая инструкция")
            )
    assert prepare(client, h, path)["status"] == "needs_review"
    refresh = base + "/knowledge/refresh"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda _: client.post(refresh, headers=h, json={"expected_revision": 1}), range(2)
            )
        )
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert (
        next(response for response in responses if response.status_code == 200).json()["revision"]
        == 2
    )
    assert client.post(refresh, headers=h, json={"expected_revision": 1}).status_code == 409
    assert client.get(path, headers=h).status_code == 404
    assert not client.get("runs/" + original["run_id"], headers=h).json()["current"]
    assert client.post(base + "/runs?expected_revision=2", headers=h).status_code == 200
    new = client.post(path, headers=h, json={"expected_revision": 2}).json()
    assert new["id"] != original["id"] and new["status"] == "draft"
    assert ("Выгрузить" if legacy else "Новая инструкция") in new["payload"]["reply"]
    with engine.connect() as conn:
        assert conn.scalar(sa.select(db.drafts.c.id).where(db.drafts.c.id == UUID(original["id"])))


def test_legacy_paused_run(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    key = client.post(
        PATH, headers=attempt(client, h), json={"text": "Не работает экспорт Excel v9.9"}
    ).json()["case_id"]
    switch(client, h, "Ирина")
    assert client.post(f"cases/{key}/analysis", headers=h).status_code == 200
    paused = client.post(
        f"cases/{key}/runs?expected_revision=1&pause_after_route=true", headers=h
    ).json()
    with engine.begin() as conn:
        conn.execute(
            db.runs.update()
            .where(db.runs.c.id == UUID(paused["id"]))
            .values(graph_version="triage-1")
        )
    done = client.post("runs/" + paused["id"] + "/continue", headers=h).json()
    assert done["status"] == "waiting" and done["outcome"] == "ask_version"
    assert done["graph_version"] == "triage-2" and done["thread_id"] == paused["thread_id"]
    assert done["events"][1]["knowledge"]["status"] == "ask_version"
    draft = prepare(client, h, f"cases/{paused['case_id']}/proposals")
    assert "версию" in draft["payload"]["reply"]


def test_followup(client: TestClient) -> None:
    h, paths = operator(client)
    key = client.post(paths[1], headers=h).json()["case_id"]
    path = f"cases/{key}/proposals"
    assert "версию" in prepare(client, h, path)["payload"]["reply"]
    switch(client, h, "Лев")
    assert (
        client.post(
            f"cases/{key}/messages", json={"text": "Версия 3.2"}, headers=attempt(client, h, key)
        ).status_code
        == 202
    )
    switch(client, h, "Ирина")
    assert client.get(path, headers=h).status_code == 404
    assert client.post(f"cases/{key}/analysis", headers=h).json()["revision"] == 2
    assert client.post(f"cases/{key}/runs?expected_revision=2", headers=h).status_code == 200
    updated = client.post(path, headers=h, json={"expected_revision": 2}).json()
    assert "Выгрузить" in updated["payload"]["reply"]


def test_source_access(client: TestClient) -> None:
    h, second = start(client), start(client)
    path = submit(client, h, EXAMPLE)
    source = prepare(client, h, path)["payload"]["knowledge"]["citation"]
    url = source["href"].removeprefix("/api/v1/")
    other = submit(client, second, EXAMPLE)
    assert (
        prepare(client, second, other)["payload"]["knowledge"]["citation"]["chunk_id"]
        != source["chunk_id"]
    )
    assert client.get(url, headers=second).status_code == 404
    assert client.get(url.replace(source["chunk_id"], str(uuid4())), headers=h).status_code == 404
    switch(client, h, "Денис")
    assert client.get(url, headers=h).status_code == 404
    switch(client, h, "Анна")
    assert client.get(url, headers=h).status_code == 403


def test_collision_and_retraction(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    path = submit(client, h, EXAMPLE)
    source = prepare(client, h, path)["payload"]["knowledge"]["citation"]
    url = source["href"].removeprefix("/api/v1/")
    v = db.article_versions.c
    with engine.begin() as conn:
        key = conn.scalar(sa.select(v.article_id).where(v.id == UUID(source["version_id"])))
        conn.execute(
            db.article_versions.update()
            .where(v.article_id == key, v.edition == 1)
            .values(status="published")
        )
    hidden = prepare(client, h, path)
    assert hidden["status"] == "needs_review" and hidden["payload_hash"] is None
    assert hidden["payload"]["reply"] == "" and source["quote"] not in json.dumps(
        hidden, ensure_ascii=False
    )
    assert client.get(url, headers=h).status_code == 404
    conflict = prepare(client, h, submit(client, h, "Ошибка экспорта Excel v3.2"))
    assert conflict["payload"]["knowledge"] == {"status": "conflict"}
    with engine.begin() as conn:
        conn.execute(
            db.article_versions.update().where(v.article_id == key).values(audience="internal")
        )
    assert client.get(url, headers=h).status_code == 404
    missing = prepare(client, h, submit(client, h, "Сбой выгрузки Excel v3.2"))
    assert missing["payload"]["knowledge"] == {"status": "manual_review"}
