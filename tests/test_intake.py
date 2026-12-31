import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import db
from resolve.uploads import MAX_BYTES
from tests.test_demo import start, switch

Headers = dict[str, str]
PATH = "intake/messages"


def test_unmeasured_pdf_never_consumes_attempt(client: TestClient) -> None:
    headers = attempt(client, start(client))
    docs = [("files", ("unknown.pdf", pdf(1))), ("files", ("full.pdf", pdf(50)))]
    with patch(
        "resolve.uploads.subprocess.run", side_effect=subprocess.TimeoutExpired("pdf_reader", 6)
    ):
        result = client.post(PATH, headers=headers, files=docs)
    assert result.status_code == 422
    assert client.get("intake/attempts/" + headers["Idempotency-Key"], headers=headers).json() == {
        "receipt": None
    }
    assert client.post(PATH, headers=headers, files=docs[1:]).status_code == 202


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.TimeoutExpired("pdf_reader", 6, output=b"25\n"),
        subprocess.CalledProcessError(1, "pdf_reader", output=b"25\r\n"),
    ],
)
def test_pdf_page_budget_on_failure(client: TestClient, failure: Exception) -> None:
    headers = attempt(client, start(client))
    run = subprocess.run
    failing = pdf(25)

    def extract(*args: Any, **kwargs: Any) -> Any:
        if kwargs["input"] == failing:
            raise failure
        return run(*args, **kwargs)

    with patch("resolve.uploads.subprocess.run", side_effect=extract):
        response = client.post(
            PATH,
            headers=headers,
            files=[("files", ("failed.pdf", failing)), ("files", ("invoice.pdf", pdf(26)))],
        )
    assert response.status_code == 413


def attempt(c: TestClient, h: Headers, target: str = "") -> Headers:
    res = c.post("intake/attempts" + (f"?case_id={target}" if target else ""), headers=h)
    assert res.status_code == 201
    return {**h, "Idempotency-Key": res.json()["key"]}


def pdf(count: int, text: str = "Invoice 48") -> bytes:
    stream = f"BT /F1 14 Tf 50 700 Td ({text}) Tj ET".encode()
    refs = " ".join(f"{n + 5} 0 R" for n in range(count))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {count} /Kids [{refs}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ] + [
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>"
    ] * count
    data = b"%PDF-1.4\n"
    xref = b"0000000000 65535 f \n"
    for i, obj in enumerate(objs, 1):
        xref += f"{len(data):010d} 00000 n \n".encode()
        data += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    n = len(objs) + 1
    return (
        data
        + f"xref\n0 {n}\n".encode()
        + xref
        + f"trailer << /Size {n} /Root 1 0 R >>\nstartxref\n{len(data)}\n%%EOF".encode()
    )


@pytest.mark.parametrize("changed", [False, True])
def test_racing_post(engine: sa.Engine, client: TestClient, changed: bool) -> None:
    h = start(client)
    key = attempt(client, h)
    gate = Barrier(2)

    def send(text: str) -> tuple[int, dict[str, Any]]:
        gate.wait(5)
        r = client.post(PATH, headers=key, json={"text": text})
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(send, s) for s in ("Hello", "Other" if changed else "Hello")]
        results = [a.result(10), b.result(10)]
    assert sorted(status for status, _ in results) == [202, 409 if changed else 202]
    if not changed:
        assert results[0] == results[1]
    with engine.connect() as conn:
        m = db.messages.c
        rows = conn.execute(
            sa.select(m.case_id, m.id, db.outbox.c.kind, db.outbox.c.published_at)
            .join(db.outbox, db.outbox.c.message_id == m.id)
            .where(m.external_id == UUID(key["Idempotency-Key"]))
        ).all()
        assert len(rows) == 1
        assert rows[0].kind == "analyze" and rows[0].published_at is None
        assert str(rows[0].case_id) == next(
            body["case_id"] for code, body in results if code == 202
        )
        assert len(client.get("cases", headers=h).json()) == 3


def test_distinct_attempts_and_immutable_source(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    text = "  Cafe\u0301\r\n к марту  "
    key = attempt(client, h)
    first = client.post(PATH, headers=key, json={"text": text}).json()
    assert set(first) == {"case_id", "number", "status"}
    normalized = "Café\n к марту"
    assert client.post(PATH, headers=key, json={"text": normalized}).status_code == 409
    second = client.post(PATH, headers=attempt(client, h), json={"text": normalized}).json()
    assert first["case_id"] != second["case_id"]
    switch(client, h, "Денис")
    assert client.get("cases/" + first["case_id"], headers=h).status_code == 404
    switch(client, h, "Ирина")
    detail = client.get("cases/" + second["case_id"], headers=h).json()
    assert detail["team"] is None and detail["possible_duplicate"] is True
    row = client.get("cases/" + first["case_id"], headers=h).json()["messages"][0]
    assert row["original"] == text and row["normalized"] == normalized
    assert row["sha256"] == sha256(text.encode()).hexdigest()
    for table, id in ((db.messages, row["id"]), (db.cases, first["case_id"])):
        with (
            pytest.raises(sa.exc.DBAPIError, match="Immutable intake source"),
            engine.begin() as conn,
        ):
            conn.execute(table.update().where(table.c.id == UUID(id)).values(original="different"))


def test_files_and_replay(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    key = attempt(client, h)
    document = pdf(2)
    files = [
        ("files", ("invoice.pdf", document, "application/pdf")),
        ("files", ("notes.txt", b"\xef\xbb\xbfA\r\nB", "text/plain")),
    ]
    first = client.post(PATH, headers=key, files=files)
    assert first.status_code == 202 and first.json()["status"] == "received"
    assert client.post(PATH, headers=key, files=files).json() == first.json()
    assert client.post(PATH, headers=key, files=files[::-1]).status_code == 409
    changed = [files[0], ("files", ("notes.txt", b"changed", "text/plain"))]
    assert client.post(PATH, headers=key, files=changed).status_code == 409
    switch(client, h, "Ирина")
    detail = client.get("cases/" + first.json()["case_id"], headers=h).json()
    attachments = detail["messages"][0]["attachments"]
    assert attachments[0]["pages"] == 2
    assert attachments[0]["normalized"].count("Invoice 48") == 2
    assert attachments[1]["normalized"] == "A\nB"
    assert "content" not in attachments[0]
    aid = UUID(attachments[0]["id"])
    with engine.connect() as conn:
        assert (
            conn.scalar(sa.select(db.attachments.c.content).where(db.attachments.c.id == aid))
            == document
        )
    with pytest.raises(sa.exc.DBAPIError, match="Immutable intake source"), engine.begin() as conn:
        conn.execute(db.attachments.delete().where(db.attachments.c.id == aid))
    assert client.post("demo/reset", headers=h).status_code == 201
    with engine.connect() as conn:
        assert not conn.scalar(sa.select(sa.exists().where(db.attachments.c.id == aid)))


@pytest.mark.parametrize(
    "name,data,status",
    [
        ("scan.pdf", pdf(1, ""), "no_text"),
        ("image.png", b"png", "unsupported"),
        ("broken.pdf", b"%PDF-not valid", "invalid_pdf"),
        ("x.txt", b"\xff", "invalid_text"),
    ],
)
def test_manual_review(
    client: TestClient, engine: sa.Engine, name: str, data: bytes, status: str
) -> None:
    h = start(client)
    res = client.post(PATH, headers=attempt(client, h), files={"files": (name, data)})
    assert res.status_code == 202 and res.json()["status"] == "needs_input"
    switch(client, h, "Ирина")
    case = client.get("cases/" + res.json()["case_id"], headers=h).json()
    message = case["messages"][0]
    assert message["attachments"][0]["parse_status"] == status
    with engine.connect() as conn:
        assert (
            conn.scalar(
                sa.select(db.outbox.c.kind).where(db.outbox.c.message_id == UUID(message["id"]))
            )
            == "manual_review"
        )


def test_package_limits(client: TestClient) -> None:
    h = start(client)
    key = attempt(client, h)

    def upload(*parts: tuple[str, bytes]) -> int:
        return int(client.post(PATH, headers=key, files=[("files", p) for p in parts]).status_code)

    assert upload(*[("a.txt", b"ab")] * 4) == 400
    assert upload(("a.txt", b"x" * MAX_BYTES), ("b.txt", b"x")) == 413
    assert upload(("a.pdf", pdf(25)), ("b.pdf", pdf(26))) == 413
    assert upload(("a.pdf", pdf(25)), ("b.pdf", pdf(25)), ("ok.txt", b"x")) == 202


def test_access_and_validation(client: TestClient) -> None:
    a, b = start(client), start(client)
    key = attempt(client, a)
    data = {"text": "Hello"}
    assert client.post(PATH, json=data, headers=a).status_code == 422
    assert client.post(PATH, json=data, headers={**key, **b}).status_code == 404
    assert client.post(PATH, json={"text": "  "}, headers=key).status_code == 422
    assert client.post(PATH, json={"text": "x", "team": "Sales"}, headers=key).status_code == 422
    assert client.post(PATH, json={"text": "a\0b"}, headers=key).status_code == 422
    switch(client, a, "Лев")
    assert client.post(PATH, json=data, headers=key).status_code == 404
    switch(client, a, "Ирина")
    assert client.post(PATH, json=data, headers=key).status_code == 403
    assert client.post("intake/attempts", headers=a).status_code == 403
    assert client.get("cases/" + str(uuid4()), headers=b).status_code == 404


def test_reply_and_sender_scope(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    case = client.get("cases", headers=h).json()[0]
    target = case["id"]
    path = f"cases/{target}/messages"
    switch(client, h, "Лев")
    assert client.post("intake/attempts?case_id=" + target, headers=h).status_code == 404
    switch(client, h, "Анна")
    key = attempt(client, h, target)
    assert client.post(PATH, headers=key, json={"text": "2027"}).status_code == 409
    response = client.post(path, headers=key, json={"text": "2027"})
    assert response.status_code == 202 and response.json()["case_id"] == target
    assert client.post(path, headers=key, json={"text": "2027"}).json() == response.json()
    assert client.post("intake/attempts?case_id=" + target, headers=h).status_code == 409
    assert set(client.get("cases/" + target, headers=h).json()) == {"number", "status"}
    switch(client, h, "Ирина")
    detail = client.get("cases/" + target, headers=h).json()
    assert detail["state"] == "processing"
    assert [row["original"] for row in detail["messages"]] == [case["original"], "2027"]


def test_outbox_failure_rolls_back(engine: sa.Engine, client: TestClient) -> None:
    headers = start(client)
    key = attempt(client, headers)

    def fail(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.startswith("INSERT INTO outbox"):
            raise sa.exc.OperationalError(None, None, Exception())

    sa.event.listen(engine, "before_cursor_execute", fail)
    try:
        assert (
            client.post(PATH, headers=key, files={"files": ("x.txt", b"note")}).status_code == 503
        )
    finally:
        sa.event.remove(engine, "before_cursor_execute", fail)
    assert len(client.get("cases", headers=headers).json()) == 2
    with engine.connect() as conn:
        assert not conn.scalar(
            sa.select(sa.exists().where(db.messages.c.external_id == UUID(key["Idempotency-Key"])))
        )
    assert client.post(PATH, headers=key, files={"files": ("x.txt", b"note")}).status_code == 202
