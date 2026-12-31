import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import redis
import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import actions, analysis, approvals, db, delivery, demo, proposals
from resolve.states import Role
from tests.test_demo import start, switch
from tests.test_intake import PATH, attempt
from tests.test_proposals import prepare, submit

SALE = "Нужен сайт на 15 товаров за 5000 рублей к марту 2027"


@dataclass(frozen=True)
class Job:
    org: UUID
    case: UUID
    draft: UUID
    action: UUID
    event: UUID


def approved(client: TestClient, engine: sa.Engine) -> Job:
    headers = start(client)
    path = submit(client, headers, SALE)
    draft = UUID(prepare(client, headers, path)["id"])
    case = UUID(path.split("/")[1])
    with engine.begin() as conn:
        actor = demo.lookup(conn, headers["Authorization"].split()[1])
        assert actor
        org = actor.organization_id
        with pytest.raises(actions.InvalidAction):
            actions.enqueue(conn, org, draft)
        d, m = db.drafts.c, db.memberships.c
        approver = conn.scalar(
            sa.select(m.user_id).where(m.organization_id == org, m.role == Role.APPROVER)
        )
        digest = conn.execute(sa.select(d.payload_hash).where(d.id == draft)).scalar_one()
        command = approvals.Decision(expected_revision=1, payload_hash=digest, decision="approve")
        approvals.submit(
            conn, actor, case, approvals.Submission(expected_revision=1, payload_hash=digest)
        )
        reviewer = demo.Principal(org, approver, Role.APPROVER, actor.expires_at)
        with conn.begin_nested() as trial:
            approvals.decide(conn, reviewer, case, command)
            trial.rollback()
        assert not conn.scalar(
            sa.select(db.actions.c.id).where(db.actions.c.organization_id == org)
        )
        action = approvals.decide(conn, reviewer, case, command)["action"]["id"]
        assert action == actions.enqueue(conn, org, draft)
        event = conn.execute(
            sa.select(db.outbox.c.id).where(db.outbox.c.action_id == action)
        ).scalar_one()
        return Job(org, case, draft, action, event)


def check(engine: sa.Engine, job: Job, state: str, attempts: int) -> None:
    with engine.connect() as conn:
        result = conn.execute(sa.select(db.actions).where(db.actions.c.id == job.action)).one()
        assert result.state == state
        event = conn.execute(sa.select(db.outbox).where(db.outbox.c.id == job.event)).one()
        assert event.attempts == attempts
        assert event.outcome == (None if state in ("queued", "executing", "retry_wait") else state)
        assert conn.scalar(sa.select(db.cases.c.state).where(db.cases.c.id == job.case)) == {
            "cancelled": "processing",
            "queued": "approved",
        }.get(state, state)
        records = conn.execute(
            sa.select(db.crm).where(
                db.crm.c.organization_id == job.org,
                db.crm.c.kind == "lead",
                db.crm.c.reference != "L-110",
            )
        ).all()
        if state == "completed":
            assert (
                len(records) == 1
                and result.external_id == records[0].reference == f"L-{job.action.hex}"
            )
            assert records[0].amount == 5000
        else:
            assert records == [] and not result.external_id


def test_background_analysis(client: TestClient, engine: sa.Engine) -> None:
    headers = start(client)
    case = UUID(
        client.post(
            PATH, headers=attempt(client, headers), json={"text": "Не работает экспорт Excel"}
        ).json()["case_id"]
    )
    with engine.begin() as conn:
        msg = conn.scalar(sa.select(db.messages.c.id).where(db.messages.c.case_id == case))
        event = conn.execute(
            sa.select(db.outbox.c.id).where(db.outbox.c.message_id == msg)
        ).scalar_one()
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == event)
            .values(publish_after=delivery.now(conn) - timedelta(days=2))
        )
        assert delivery.reserve(conn) == event
        assert delivery.reserve(conn) != event
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == event)
            .values(publish_after=delivery.now(conn) - timedelta(days=2))
        )
        assert delivery.reserve(conn) == event
    assert delivery.handle(engine, event) == "completed"
    assert delivery.handle(engine, event) == "ignored"
    with engine.connect() as conn:
        result = conn.execute(
            sa.select(db.analyses.c.result).where(db.analyses.c.case_id == case)
        ).scalar_one()
        assert result["route"] == "Support" and "version" in result["missing"]
        assert (
            conn.scalar(sa.select(db.cases.c.state).where(db.cases.c.id == case)) == "needs_input"
        )


def test_exhausted_analysis_and_manual_recovery(client: TestClient, engine: sa.Engine) -> None:
    headers = start(client)
    key = client.post(PATH, headers=attempt(client, headers), json={"text": SALE}).json()["case_id"]
    with engine.connect() as conn:
        event = conn.execute(
            sa.select(db.outbox.c.id)
            .join(db.messages, db.messages.c.id == db.outbox.c.message_id)
            .where(db.messages.c.case_id == UUID(key))
        ).scalar_one()
    with patch("resolve.analysis.process", side_effect=TimeoutError):
        for i in range(3):
            with engine.begin() as conn:
                conn.execute(
                    db.outbox.update()
                    .where(db.outbox.c.id == event)
                    .values(available_at=delivery.now(conn))
                )
            assert delivery.handle(engine, event) == ("failed" if i == 2 else "retry_wait")
    path = f"cases/{key}"
    assert client.post(path + "/analysis", headers=headers).status_code == 403
    switch(client, headers, "Денис")
    assert client.post(path + "/analysis", headers=headers).status_code == 404
    switch(client, headers, "Ирина")
    assert client.get(path, headers=headers).json()["state"] == "failed"
    assert client.post(path + "/analysis", headers=headers).json()["revision"] == 1
    assert client.get(path, headers=headers).json()["state"] == "processing"
    assert delivery.handle(engine, event) == "ignored"


def test_duplicate_workers(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: delivery.handle(engine, job.event), range(2)))
    assert sorted(results) == ["completed", "ignored"]
    check(engine, job, "completed", 1)
    with engine.begin() as conn:
        conn.execute(db.organizations.delete().where(db.organizations.c.id == job.org))
        assert not conn.scalar(sa.select(db.actions.c.id).where(db.actions.c.id == job.action))
    assert delivery.handle(engine, job.event) == "ignored"


def test_expired_lease(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    with engine.begin() as conn:
        original = delivery.claim(conn, job.event)
        assert original and not delivery.claim(conn, job.event)
    check(engine, job, "executing", 1)
    with engine.begin() as conn:
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == job.event)
            .values(lease_until=delivery.now(conn) - timedelta(seconds=1))
        )
        replacement = delivery.claim(conn, job.event)
        assert replacement and original.token != replacement.token
        assert delivery.complete(conn, original) == "ignored"
        assert delivery.complete(conn, replacement) == "completed"
    check(engine, job, "completed", 2)


def test_retry_limit(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    with patch("resolve.actions.create_record", side_effect=TimeoutError):
        for i in range(1, 4):
            expected = "retry_wait" if i < 3 else "failed"
            with engine.connect() as conn:
                before = delivery.now(conn)
            assert delivery.handle(engine, job.event) == expected
            assert delivery.handle(engine, job.event) == "ignored"
            check(engine, job, expected, i)
            if i < 3:
                with engine.begin() as conn:
                    due = conn.scalar(
                        sa.select(db.outbox.c.available_at).where(db.outbox.c.id == job.event)
                    )
                    assert (
                        before + timedelta(seconds=2 ** (i - 1))
                        <= due
                        <= delivery.now(conn) + timedelta(seconds=2 ** (i - 1) + 0.5)
                    )
                    conn.execute(
                        db.outbox.update()
                        .where(db.outbox.c.id == job.event)
                        .values(available_at=delivery.now(conn))
                    )
    assert delivery.handle(engine, job.event) == "ignored"


@pytest.mark.parametrize(
    ("error", "state"),
    [(delivery.UnknownResult, "reconciliation_required"), (ValueError, "failed")],
)
def test_no_blind_retry(
    client: TestClient, engine: sa.Engine, error: type[Exception], state: str
) -> None:
    job = approved(client, engine)
    real = actions.create_record

    def interrupt(conn: sa.Connection, action: actions.Record) -> str:
        real(conn, action)
        raise error

    with patch("resolve.actions.create_record", interrupt):
        assert delivery.handle(engine, job.event) == state
    assert delivery.handle(engine, job.event) == "ignored"
    check(engine, job, state, 1)


@pytest.mark.parametrize("change", ["approval", "grant", "hash", "expiry", "input", "recipient"])
def test_revalidate(client: TestClient, engine: sa.Engine, change: str) -> None:
    job = approved(client, engine)
    with engine.begin() as conn:
        with pytest.raises(actions.InvalidAction):
            actions.enqueue(conn, uuid4(), job.draft)
        lease = delivery.claim(conn, job.event)
        assert lease
    with engine.begin() as conn:
        d = db.drafts.c
        data = conn.scalar(sa.select(d.data).where(d.id == job.draft))
        if change == "approval":
            data["status"] = "rejected"
            conn.execute(db.drafts.update().where(d.id == job.draft).values(data=data))
        if change == "grant":
            conn.execute(db.grants.delete().where(db.grants.c.user_id == UUID(data["approved_by"])))
        if change == "hash":
            data["payload"]["fields"]["amount"] = "1"
            conn.execute(db.drafts.update().where(d.id == job.draft).values(data=data))
        if change == "expiry":
            conn.execute(
                db.drafts.update()
                .where(d.id == job.draft)
                .values(created_at=delivery.now(conn) - timedelta(days=2))
            )
        if change == "input":
            conn.execute(
                db.cases.update().where(db.cases.c.id == job.case).values(knowledge_revision=1)
            )
        if change == "recipient":
            conn.execute(db.cases.update().where(db.cases.c.id == job.case).values(team_id=None))
        assert delivery.complete(conn, lease) == "cancelled"
    check(engine, job, "cancelled", 1)
    if change == "grant":
        with engine.begin() as conn:
            owner = conn.execute(
                sa.select(db.memberships.c.user_id).where(
                    db.memberships.c.organization_id == job.org, db.memberships.c.triage
                )
            ).scalar_one()
            actor = demo.Principal(
                job.org, owner, Role.OPERATOR, delivery.now(conn) + timedelta(hours=1)
            )
            assert proposals.read(conn, actor, job.case) is None
            data = conn.scalar(sa.select(d.data).where(d.id == job.draft))
            assert data["status"] == "superseded"
            assert (
                analysis.analyze(conn, actor, job.case, demo.scoped(db.cases, actor))["revision"]
                == 2
            )


@pytest.mark.parametrize("operation", ["enqueue", "complete"])
def test_expiry_while_waiting(client: TestClient, engine: sa.Engine, operation: str) -> None:
    job = approved(client, engine)
    with engine.begin() as conn:
        lease = delivery.claim(conn, job.event)
        assert lease
        conn.execute(
            db.organizations.update()
            .where(db.organizations.c.id == job.org)
            .values(expires_at=delivery.now(conn) + timedelta(seconds=1))
        )

    def blocked() -> str:
        with engine.begin() as conn:
            if operation == "enqueue":
                with pytest.raises(actions.InvalidAction):
                    actions.enqueue(conn, job.org, job.draft)
                return "ignored"
            return delivery.complete(conn, lease)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as conn:
            conn.execute(
                sa.select(db.organizations.c.id)
                .where(db.organizations.c.id == job.org)
                .with_for_update()
            )
            result = pool.submit(blocked)
            sleep(1.2)
            assert not result.done()
        assert result.result() == "ignored"
    check(engine, job, "executing", 1)


def test_old_cancellation_preserves_new_revision(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    with engine.begin() as conn:
        lease = delivery.claim(conn, job.event)
        assert lease
        c = db.cases.c
        conn.execute(
            db.cases.update()
            .where(c.id == job.case)
            .values(knowledge_revision=1, state="processing")
        )
        workspace = demo.Workspace(job.org)
        assert (
            analysis.process(conn, workspace, job.case, c.organization_id == job.org)["revision"]
            == 2
        )
        conn.execute(db.cases.update().where(c.id == job.case).values(state="approved"))
        assert delivery.complete(conn, lease) == "cancelled"
        assert conn.scalar(sa.select(c.state).where(c.id == job.case)) == "approved"
        assert (
            analysis.latest(conn, workspace, job.case, analysis.snapshot(conn, workspace, job.case))
            is not None
        )


def test_stopped_worker_backpressure(client: TestClient, engine: sa.Engine) -> None:
    from resolve import worker

    job = approved(client, engine)
    broker = redis.Redis.from_url(os.environ["RESOLVE_BROKER_URL"])
    name = f"backlog-{job.event}"

    def due() -> None:
        with engine.begin() as conn:
            conn.execute(
                db.outbox.update()
                .where(db.outbox.c.id == job.event)
                .values(publish_after=delivery.now(conn) - timedelta(days=4))
            )

    with patch.dict(worker.app.conf, task_default_queue=name):
        due()
        assert worker.publish_one()
        assert broker.llen(name) == 1
        due()
        assert not worker.publish_one()
        assert broker.llen(name) == 1
        assert broker.lpop(name)
        assert worker.publish_one()
        assert broker.llen(name) == 1


def test_retry_recovers_after_rollback(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    real = actions.create_record

    def interrupt(conn: sa.Connection, action: actions.Record) -> str:
        real(conn, action)
        raise TimeoutError

    with patch("resolve.actions.create_record", interrupt):
        assert delivery.handle(engine, job.event) == "retry_wait"
    check(engine, job, "retry_wait", 1)
    with engine.begin() as conn:
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == job.event)
            .values(available_at=delivery.now(conn))
        )
    assert delivery.handle(engine, job.event) == "completed"
    check(engine, job, "completed", 2)


def test_interrupted_claim_limit(client: TestClient, engine: sa.Engine) -> None:
    job = approved(client, engine)
    for _ in range(3):
        with engine.begin() as conn:
            assert delivery.claim(conn, job.event)
            conn.execute(
                db.outbox.update()
                .where(db.outbox.c.id == job.event)
                .values(lease_until=delivery.now(conn) - timedelta(seconds=1))
            )
    assert delivery.handle(engine, job.event) == "ignored"
    check(engine, job, "failed", 3)


def test_crash_before_ack(client: TestClient, engine: sa.Engine) -> None:
    url = os.environ["RESOLVE_BROKER_URL"]
    assert url in ("redis://test-broker:6379/0", "redis://127.0.0.1:13722/0")
    broker = redis.Redis.from_url(url)
    job = approved(client, engine)
    with engine.begin() as conn:
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == job.event)
            .values(publish_after=delivery.now(conn) - timedelta(days=3))
        )

    def command(mode: str) -> list[str]:
        return [sys.executable, "-m", "tests.broker_probe", mode, str(job.event)]

    subprocess.run(command("publish"), check=True, timeout=25)
    first = subprocess.run(command("crash"), timeout=35)
    assert first.returncode == 73
    check(engine, job, "completed", 1)
    assert broker.hlen(f"{job.event}:unacked") == 1
    sleep(1.2)
    second = subprocess.Popen(command("recover"))
    try:
        until = monotonic() + 35
        while monotonic() < until:
            assert second.poll() is None
            if broker.get(f"{job.event}:observed") and not broker.hlen(f"{job.event}:unacked"):
                break
            sleep(0.2)
        else:
            pytest.fail("No broker redelivery and acknowledgement")
    finally:
        if second.poll() is None:
            second.terminate()
        second.wait(timeout=15)
    check(engine, job, "completed", 1)
