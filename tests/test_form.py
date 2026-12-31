from unittest.mock import patch
from uuid import UUID

import sqlalchemy as sa
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException
from starlette.requests import Request

from resolve import db


def test_reply_closes_during_validation(client: TestClient, engine: sa.Engine) -> None:
    client.base_url = "http://testserver/"
    client.get("/")
    form = client.get("/?reply=R-101")
    key = UUID(form.url.path.split("/")[-1])

    async def concurrent_answer(request: Request) -> None:
        with engine.begin() as conn:
            target = conn.scalar(
                sa.select(db.attempts.c.target_case_id).where(db.attempts.c.id == key)
            )
            conn.execute(
                db.cases.update().where(db.cases.c.id == target).values(state="processing")
            )
        raise HTTPException(413)

    with patch("resolve.form.read_payload", side_effect=concurrent_answer):
        response = client.post(form.url, json={"text": "2028"})
    assert response.status_code == 409
    assert "<textarea" not in response.text
    assert 'href="/mine"' in response.text


def test_draft_survives_attachment_errors(client: TestClient) -> None:
    client.base_url = "http://testserver/"
    form = client.get("/")
    for parts, code in (([b"a"] * 4, 400), ([b"b" * (11 * 1024 * 1024)], 413)):
        response = client.post(
            form.url,
            data={"text": "Срок <май> & июнь"},
            files=[("files", ("note.txt", part)) for part in parts],
        )
        assert response.status_code == code
        assert "Срок &lt;май&gt; &amp; июнь" in response.text


def test_second_reply_form_expires(client: TestClient) -> None:
    client.base_url = "http://testserver/"
    client.get("/")
    first = client.get("/?reply=R-101")
    other = client.get("/?reply=R-101")
    answer = client.post(first.url, json={"text": "2027"})
    assert "Ответ принят" in answer.text
    stale = client.post(other.url, json={"text": "2028"})
    assert stale.status_code == 409
    assert client.get(other.url).status_code == 409
    assert 'href="/mine"' in stale.text
    assert "Ответ принят" in client.get(first.url).text


def test_browser_isolation_and_changed_body(client: TestClient) -> None:
    client.base_url = "http://testserver/"
    form = client.get("/")
    assert "Новое обращение" in form.text
    assert "Обращение принято" in client.post(form.url, json={"text": "Экспорт"}).text
    assert client.post(form.url, json={"text": "Экспорт Excel"}).status_code == 409
    client.cookies.clear()
    client.get("/")
    assert client.get(form.url).status_code == 404
    assert client.post(form.url, json={"text": "Экспорт"}).status_code == 404
