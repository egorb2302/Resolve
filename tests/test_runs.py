import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException

from resolve import db, graph
from tests.test_demo import start, switch
from tests.test_intake import PATH, attempt

Headers = dict[str, str]


def operator(client: TestClient) -> tuple[Headers, list[str]]:
    h = start(client)
    switch(client, h, "Ирина")
    paths = []
    for row in client.get("cases", headers=h).json():
        base = "cases/" + row["id"]
        revision = client.post(base + "/analysis", headers=h).json()["revision"]
        paths.append(f"{base}/runs?expected_revision={revision}")
    return h, paths


def nodes(data: dict[str, Any]) -> list[str]:
    return [e["node"] for e in data["events"]]


def test_demo_branches_and_replay(client: TestClient) -> None:
    h, paths = operator(client)
    crm = client.get("crm", headers=h).json()
    mail = client.get("mailbox", headers=h).json()
    for path, branch, outcome in zip(
        paths,
        ["sales", "support", "operations"],
        ["ask_year", "ask_version", "invoice_preview"],
        strict=True,
    ):
        data = client.post(path, headers=h).json()
        assert nodes(data) == ["route_case", branch, "finish" if branch == "operations" else "wait"]
        assert data["status"] == ("finished" if branch == "operations" else "waiting")
        assert data["simulated"] and data["outcome"] == outcome and data["current"]
        assert data["last_good_checkpoint"] == data["events"][-1]["checkpoint_id"]
        assert data["step_count"] == 3 and data["step_limit"] >= 3
        assert data["graph_version"] == graph.VERSION
        assert client.post(path, headers=h).json() == data
        assert client.post("runs/" + data["id"] + "/continue", headers=h).json() == data
        assert "Маяк" not in json.dumps(data, ensure_ascii=False)
    assert (
        client.get("crm", headers=h).json() == crm
        and client.get("mailbox", headers=h).json() == mail
    )


@pytest.mark.parametrize(
    ("text", "outcome", "status"),
    [
        ("Нужен сайт, не работает вход в CRM", "manual_review", "waiting"),
        ("Что нового?", "manual_review", "waiting"),
        ("Ошибка экспорта Excel версия 3.2", "support_preview", "finished"),
        ("Нужен сайт на 15 товаров за 5000 рублей к марту 2027", "lead_preview", "finished"),
        ("Счёт 7 от 01.01.2026", "check_invoice_fields", "waiting"),
    ],
)
def test_new_case(client: TestClient, text: str, outcome: str, status: str) -> None:
    h = start(client)
    key = client.post(PATH, headers=attempt(client, h), json={"text": text}).json()["case_id"]
    path = f"cases/{key}/runs?expected_revision=1"
    switch(client, h, "Денис")
    assert client.post(path, headers=h).status_code == 404
    switch(client, h, "Ирина")
    assert client.post(path, headers=h).status_code == 409
    assert client.post(f"cases/{key}/analysis", headers=h).status_code == 200
    result = client.post(path, headers=h).json()
    assert result["outcome"] == outcome and result["status"] == status
    if outcome == "manual_review":
        assert nodes(result) == ["route_case", "manual", "wait"]
    assert client.get("cases/" + key, headers=h).json()["team"] is None


def test_stale_start(client: TestClient) -> None:
    h, paths = operator(client)
    key = paths[0].split("/")[1]
    original = client.post(f"cases/{key}/analysis", headers=h).json()
    stale = f"cases/{key}/runs?expected_revision={original['revision']}"
    switch(client, h, "Анна")
    assert (
        client.post(
            f"cases/{key}/messages", json={"text": "2028"}, headers=attempt(client, h, key)
        ).status_code
        == 202
    )
    switch(client, h, "Ирина")
    assert client.post(stale, headers=h).status_code == 409
    assert client.get(f"cases/{key}", headers=h).json()["analysis"] is None
    assert client.post(f"cases/{key}/analysis", headers=h).json()["revision"] == 2
    assert client.post(stale, headers=h).status_code == 409
    assert client.get(f"cases/{key}", headers=h).json()["run_id"] is None


def test_stale_after_reply(client: TestClient) -> None:
    h, paths = operator(client)
    first = client.post(paths[0] + "&pause_after_route=true", headers=h).json()
    assert first["next_node"] == "sales" and first["status"] == "paused"
    switch(client, h, "Анна")
    key = first["case_id"]
    assert (
        client.post(
            f"cases/{key}/messages", json={"text": "2028"}, headers=attempt(client, h, key)
        ).status_code
        == 202
    )
    switch(client, h, "Ирина")
    read = "runs/" + first["id"]
    assert client.post(read + "/continue", headers=h).status_code == 409
    assert client.get(read, headers=h).json() == dict(first, current=False)
    assert client.post(paths[0], headers=h).status_code == 409
    assert client.post(f"cases/{key}/analysis", headers=h).json()["revision"] == 2
    second = client.post(f"cases/{key}/runs?expected_revision=2", headers=h).json()
    assert second["id"] != first["id"] and second["thread_id"] != first["thread_id"]
    assert second["revision"] == 2 and second["outcome"] == "lead_preview"


def test_access_and_cleanup(client: TestClient, engine: sa.Engine) -> None:
    h, paths = operator(client)
    data = client.post(paths[0] + "&pause_after_route=true", headers=h).json()
    path = "runs/" + data["id"]
    other, _ = operator(client)
    assert client.get(path, headers=other).status_code == 404
    assert client.post(path + "/continue", headers=other).status_code == 404
    assert client.post(paths[0], headers=other).status_code == 404
    for name, get, post in [
        ("Анна", 403, 403),
        ("Михаил", 403, 403),
        ("Лидия", 200, 403),
        ("Денис", 404, 404),
    ]:
        switch(client, h, name)
        assert client.get(path, headers=h).status_code == get
        assert client.post(path + "/continue", headers=h).status_code == post
        assert client.post(paths[0], headers=h).status_code == post
    switch(client, h, "Ирина")
    assert client.get(path, headers=h).json() == data
    for before in [True, False]:
        with engine.begin() as conn:
            for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                query = sa.text(
                    f"SELECT count(*) FROM resolve_graph.{table} WHERE thread_id=:thread"
                )
                assert bool(conn.scalar(query, {"thread": data["thread_id"]})) == before
            assert (
                bool(
                    conn.scalar(
                        sa.select(db.steps.c.id).where(db.steps.c.run_id == UUID(data["id"]))
                    )
                )
                == before
            )
        if before:
            client.post("demo/reset", headers=h)
            assert client.get(path, headers=h).status_code == 401


def test_concurrent_start_and_resume(client: TestClient) -> None:
    h, paths = operator(client)
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(
            lambda _: client.post(paths[2] + "&pause_after_route=true", headers=h).json(), range(2)
        )
        assert a == b and a["step_count"] == 1
        path = "runs/" + a["id"] + "/continue"
        c, d = pool.map(lambda _: client.post(path, headers=h).json(), range(2))
        assert c == d and c["id"] == a["id"] and c["step_count"] == 3
        assert nodes(c) == ["route_case", "operations", "finish"]


def test_process_loss_mid_step(client: TestClient) -> None:
    h, paths = operator(client)
    stopped = subprocess.run(
        [sys.executable, "-m", "tests.stop_graph"],
        input=json.dumps({"path": paths[2], "headers": h}),
        text=True,
        timeout=45,
        check=False,
    )
    assert stopped.returncode == 73
    run_id = client.get(paths[2].split("/runs")[0], headers=h).json()["run_id"]
    path = "runs/" + str(run_id)
    before = client.get(path, headers=h).json()
    assert nodes(before) == ["route_case"] and before["next_node"] == "operations"
    after = client.post(path + "/continue", headers=h).json()
    assert after["status"] == "finished" and nodes(after) == ["route_case", "operations", "finish"]
    assert after["events"][0] == before["events"][0]
    for key_name in ("id", "trace_id", "thread_id", "revision", "graph_version"):
        assert after[key_name] == before[key_name]


def test_retries_and_rollback(client: TestClient) -> None:
    h, paths = operator(client)
    paused = client.post(paths[2] + "&pause_after_route=true", headers=h).json()
    path = "runs/" + paused["id"]
    with patch("resolve.graph.simulate", side_effect=TimeoutError) as tool:
        failed = client.post(path + "/continue", headers=h).json()
        assert tool.call_count == 3
    assert failed["status"] == "failed" and failed["outcome"] == "unavailable"
    measured = client.get(path + "/trace", headers=h).json()
    assert measured["graph_ms"] >= 30
    assert [s["step_elapsed_ms"] for s in measured["steps"][-2:]] == [0, 0]
    assert failed["last_good_checkpoint"] == paused["last_good_checkpoint"]
    assert [event["attempt"] for event in failed["events"][1:]] == [1, 2, 3]
    assert client.post(path + "/continue", headers=h).json() == failed
    assert client.post(path + "/retry?expected_step=1", headers=h).status_code == 409
    retry = path + "/retry?expected_step=2"
    with patch("resolve.graph.simulate", side_effect=[ConnectionError, "invoice_preview"]):
        done = client.post(retry, headers=h).json()
    assert done["status"] == "finished" and done["step_count"] == 4
    assert client.post(retry, headers=h).json() == done


def test_retry_response_lost_after_commit(client: TestClient) -> None:
    h, paths = operator(client)
    with patch("resolve.graph.simulate", side_effect=TimeoutError):
        failed = client.post(paths[2], headers=h).json()
    path = "runs/" + failed["id"]
    retry = path + "/retry?expected_step=2"
    advance = graph.advance

    def interrupt(
        conn: sa.Connection, run: dict[str, Any], result: dict[str, Any]
    ) -> graph.Progress:
        if run["next_node"] == "finish":
            raise HTTPException(503, "Interrupted")
        return advance(conn, run, result)

    with patch("resolve.graph.advance", interrupt):
        stopped = client.post(retry, headers=h)
        assert stopped.status_code == 503
    paused = client.get(path, headers=h).json()
    assert paused["next_node"] == "finish" and paused["step_count"] == 3
    with patch("resolve.graph.advance", side_effect=AssertionError):
        replay = client.post(retry, headers=h)
        assert replay.status_code == 200 and replay.json() == paused
    assert client.post(path + "/continue", headers=h).json()["status"] == "finished"


def test_accepted_retry_after_new_reply(client: TestClient) -> None:
    h, paths = operator(client)
    with patch("resolve.graph.simulate", side_effect=TimeoutError):
        failed = client.post(paths[0], headers=h).json()
    path = "runs/" + failed["id"]
    retry = path + "/retry?expected_step=2"
    accepted = client.post(retry, headers=h).json()
    assert accepted["status"] == "waiting"
    key = accepted["case_id"]
    switch(client, h, "Анна")
    assert (
        client.post(
            f"cases/{key}/messages", json={"text": "2028"}, headers=attempt(client, h, key)
        ).status_code
        == 202
    )
    assert client.post(retry, headers=h).status_code == 403
    switch(client, h, "Денис")
    assert client.post(retry, headers=h).status_code == 404
    switch(client, h, "Ирина")
    with patch("resolve.graph.advance", side_effect=AssertionError):
        replay = client.post(retry, headers=h)
        assert replay.status_code == 200 and replay.json() == dict(accepted, current=False)
        assert client.post(path + "/retry?expected_step=1", headers=h).status_code == 409
        assert client.post(path + "/continue", headers=h).status_code == 409


def test_persistent_limit(client: TestClient) -> None:
    h, paths = operator(client)
    with patch("resolve.graph.STEP_LIMIT", 2):
        data = client.post(paths[0] + "&pause_after_route=true", headers=h).json()
    path = "runs/" + data["id"]
    result = client.post(path + "/continue", headers=h).json()
    assert (
        result["outcome"] == "step_limit"
        and result["status"] == "failed"
        and result["step_count"] == 2
    )
    assert client.post(path + "/continue", headers=h).json() == result
    assert client.post(path + "/retry?expected_step=2", headers=h).status_code == 409


def test_incompatible_version_and_forbidden_tool(client: TestClient) -> None:
    h, paths = operator(client)
    data = client.post(paths[0] + "&pause_after_route=true", headers=h).json()
    path = "runs/" + data["id"]
    with patch("resolve.graph.VERSION", "other"):
        assert client.post(path + "/continue", headers=h).status_code == 409
    with patch("resolve.graph.simulate", side_effect=HTTPException(403, "Denied")) as tool:
        assert client.post(path + "/continue", headers=h).status_code == 403
        assert tool.call_count == 1
    assert client.get(path, headers=h).json() == data


def test_missing_checkpoint_does_not_restart(client: TestClient, engine: sa.Engine) -> None:
    h, paths = operator(client)
    data = client.post(paths[2] + "&pause_after_route=true", headers=h).json()
    path = "runs/" + data["id"]
    with engine.begin() as conn:
        conn.execute(
            sa.text("DELETE FROM resolve_graph.checkpoints WHERE thread_id=:thread_id"),
            {"thread_id": data["thread_id"]},
        )
    assert client.post(path + "/continue", headers=h).status_code == 409
    assert client.get(path, headers=h).json() == data
