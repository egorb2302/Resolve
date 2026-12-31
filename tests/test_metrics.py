import asyncio
from decimal import Decimal
from importlib import import_module
from uuid import uuid4

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from resolve import db, evaluate, model, telemetry
from resolve.classifier import Source, classify
from tests.test_approvals import execute, pending
from tests.test_demo import switch
from tests.test_runs import operator


def test_private_trace_and_decision_metrics(client: TestClient, engine: sa.Engine) -> None:
    assert client.get("health/ready").json() == {"ready": True}
    marker = "PRIVATE_R10_7628"
    h, url, command = pending(
        client,
        "Нужен сайт на 15 товаров за 5000 рублей к марту 2027. "
        + marker
        + " hello@example.invalid",
    )
    run = client.get(url.removesuffix("/approvals"), headers=h).json()["run_id"]
    path = f"runs/{run}/trace"
    with engine.begin() as conn:
        conn.execute(
            db.drafts.update()
            .where(db.drafts.c.run_id == run)
            .values(created_at=db.drafts.c.created_at - sa.text("interval '2 minutes'"))
        )
        conn.execute(
            db.approvals.update()
            .where(db.approvals.c.payload_hash == command["payload_hash"])
            .values(submitted_at=db.approvals.c.submitted_at - sa.text("interval '2 minutes'"))
        )
    first = client.get(path, headers=h)
    assert marker not in first.text and "hello@" not in first.text and "рублей" not in first.text
    data = first.json()
    assert data["approval_wait_ms"] >= 120000 and data["model_ms"] == 0 and data["cost_usd"] == "0"
    assert data["graph_and_model_ms"] == sum(s["step_elapsed_ms"] for s in data["steps"])
    trace = "traces/" + data["trace_id"]
    assert client.get(trace, headers=h).json()["run_id"] == run
    assert client.get("metrics", headers=h).json()["usd_per_completed_case"] is None
    other, _ = operator(client)
    assert client.get(trace, headers=other).status_code == 404
    assert client.get(path, headers=other).status_code == 404
    switch(client, h, "Лидия")
    decision = client.post(
        url + "/decision", headers=h, json=dict(command, decision="approve", reason=marker)
    ).json()
    assert execute(engine, decision["action"]["id"]) == "completed"
    after = client.get(trace, headers=h)
    assert marker not in after.text and after.json()["approval_status"] == "approved"
    assert after.json()["graph_and_model_ms"] == data["graph_and_model_ms"]
    report = client.get("metrics", headers=h).json()
    assert report["first_pass_rate"] == 1 and report["completed_cases"] == 1
    assert report["usd_per_completed_case"] == "0" and report["approval_wait_p95_ms"] >= 120000
    switch(client, h, "Анна")
    assert client.get(trace, headers=h).status_code == 403
    assert client.get("traces/" + str(uuid4()), headers=h).status_code == 403
    assert client.get("metrics", headers=h).status_code == 403


def test_recorded_trace(client: TestClient) -> None:
    h, paths = operator(client)
    run = client.post(paths[2], headers=h).json()
    result = client.get("runs/" + run["id"] + "/trace", headers=h)
    assert "Маяк" not in result.text and "quote" not in result.text
    data = result.json()
    assert data["trace_id"] == run["trace_id"]
    assert data["attempts"][0]["tariff_revision"] == "demo-zero"
    assert data["cost_usd"] == "0" and data["evidence_ids"]


def test_limits() -> None:
    text = next(iter(model.RECORDINGS))
    rules = classify([Source(uuid4(), "message", text)])
    rate = model.Tariff(input_per_million=Decimal(1), output_per_million=Decimal(3))

    def call(
        calls: int = 2,
        usd: str = "0.02",
        tariff: model.Tariff | None = rate,
        seconds: float = 5,
        cap: int = 10000,
    ) -> model.Comparison:
        chat = FakeMessagesListChatModel(
            responses=[
                AIMessage(
                    content=x,
                    usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
                )
                for x in ["bad", model.recording(text)]
            ]
        )
        return asyncio.run(
            model.compare(
                text,
                rules,
                chat,
                "sample",
                simulated=False,
                seconds=seconds,
                tariff=tariff,
                budget=model.Budget(calls=calls, usd=Decimal(usd), input_cap=cap, output_cap=2),
            )
        )

    assert call(0).attempts == [] and call(seconds=0).stopped_by == "deadline"
    assert call(tariff=None).stopped_by == "price_unknown"
    assert call(usd="0").attempts == []
    assert call(1).stopped_by == "calls"
    assert call(cap=10).attempts == [] and call(cap=10).stopped_by == "tokens"
    limited = call(usd="0.010006")
    assert limited.stopped_by == "cost" and len(limited.attempts) == 1
    success = call()
    assert (
        success.suggestion
        and telemetry.total([a.cost_estimate for a in success.attempts]) == "0.000032"
    )
    assert telemetry.total(["0", None]) is None


def test_first_submission_after_correction(client: TestClient) -> None:
    h, paths = operator(client)
    base = paths[0].split("runs?")[0]
    assert client.post(
        base + "edits", headers=h, json={"expected_revision": 1, "fields": {"year": "2028"}}
    ).is_success
    assert client.post(base + "runs?expected_revision=2", headers=h).is_success
    draft = client.post(base + "proposals", headers=h, json={"expected_revision": 2}).json()
    bound = {"expected_revision": 2, "payload_hash": draft["payload_hash"]}
    assert client.post(base + "approvals", headers=h, json=bound).is_success
    switch(client, h, "Лидия")
    assert client.post(
        base + "approvals/decision", headers=h, json=dict(bound, decision="approve")
    ).is_success
    assert client.get("metrics", headers=h).json()["first_pass_rate"] == 1


def test_return_and_resubmission(client: TestClient) -> None:
    h, url, cmd = pending(client)
    switch(client, h, "Лидия")
    assert client.post(
        url + "/decision", headers=h, json=dict(cmd, decision="return", reason="Review")
    ).is_success
    switch(client, h, "Ирина")
    assert client.post(url + "/revise", headers=h, json=cmd).is_success
    base = url.removesuffix("approvals")
    assert client.post(base + "runs?expected_revision=2", headers=h).is_success
    draft = client.post(base + "proposals", headers=h, json={"expected_revision": 2}).json()
    bound = {"expected_revision": 2, "payload_hash": draft["payload_hash"]}
    assert client.post(url, headers=h, json=bound).is_success
    switch(client, h, "Лидия")
    assert client.post(
        url + "/decision", headers=h, json=dict(bound, decision="approve")
    ).is_success
    report = client.get("metrics", headers=h).json()
    assert report["first_pass_rate"] == 0 and report["decided"] == 1


def test_transfer_does_not_grant_old_approval(client: TestClient) -> None:
    h, url, cmd = pending(client)
    case = url.removesuffix("/approvals")
    key = client.get(case, headers=h).json()["run_id"]
    path = f"runs/{key}/trace"
    trace = "traces/" + client.get(path, headers=h).json()["trace_id"]
    switch(client, h, "Лидия")
    assert client.post(
        url + "/decision", headers=h, json=dict(cmd, decision="return", reason="Review")
    ).is_success
    switch(client, h, "Ирина")
    assert client.post(url + "/revise", headers=h, json=cmd).is_success
    assert client.post(
        case + "/edits", headers=h, json={"route": "Support", "fields": {}, "expected_revision": 2}
    ).is_success
    assert client.get(path, headers=h).json()["approval_status"] == "superseded"
    assert client.get("metrics", headers=h).json()["decided"] == 1
    switch(client, h, "Денис")
    for link in (path, trace):
        assert client.get(link, headers=h).status_code == 404
    report = client.get("metrics", headers=h).json()
    assert report["decided"] == 0 and report["approval_wait_p95_ms"] is None
    assert report["runs"] == 0 and report["first_pass_rate"] is None


def test_legacy_current_scope(client: TestClient, engine: sa.Engine) -> None:
    h, paths = operator(client)
    switch(client, h, "Денис")
    with engine.begin() as conn:
        key = paths[1].split("/")[1]
        conn.execute(db.analyses.update().where(db.analyses.c.case_id == key).values(team_id=None))
        with Operations.context(MigrationContext.configure(conn)):
            import_module("migrations.versions.0013_current_scope").upgrade()
    assert client.post(paths[1], headers=h).is_success


def test_transfer_before_draft(client: TestClient) -> None:
    h, paths = operator(client)
    run = client.post(paths[0], headers=h).json()
    base = paths[0].split("runs?")[0]
    assert client.post(
        base + "edits", headers=h, json={"route": "Support", "fields": {}, "expected_revision": 1}
    ).is_success
    switch(client, h, "Денис")
    assert client.get(base.rstrip("/"), headers=h).is_success
    for path in ("runs/" + run["id"] + "/trace", "traces/" + run["trace_id"], "runs/" + run["id"]):
        assert client.get(path, headers=h).status_code == 404
    summary = client.get("metrics", headers=h).json()
    assert summary["runs"] == 0 and summary["graph_and_model_p95_ms"] is None


def test_quality(engine: sa.Engine) -> None:
    assert telemetry.p95([]) is None and telemetry.p95(list(range(20))) == 18
    report = evaluate.quality()
    assert report["rules"]["escalation_precision"] == 4 / 6
    assert report["rules"]["macro_f1"] == (6 / 7 + 6 / 7 + 1 + 0.8) / 4
    assert report["recording_checks"]["labeled_fields"] == 13 and report["live_model"] is None
    count = sa.select(sa.func.count()).select_from(db.organizations)
    with engine.connect() as conn:
        before = conn.scalar(count)
        assert evaluate.recall(engine)["hits"] == 4
        assert conn.scalar(count) == before
