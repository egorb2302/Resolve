from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import UUID

import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import db
from tests.test_demo import start, switch
from tests.test_intake import PATH, attempt, pdf


def test_access_and_snapshots(client: TestClient, engine: sa.Engine) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    sale, support, invoice = client.get("cases", headers=h).json()
    key = sale["id"]
    path = "cases/" + key
    url = path + "/analysis"
    other = start(client)
    switch(client, other, "Ирина")
    assert client.post(url, headers=other).status_code == 404
    for name, status in [("Анна", 403), ("Лидия", 403), ("Михаил", 403), ("Денис", 404)]:
        switch(client, h, name)
        assert client.post(url, headers=h).status_code == status
    response = client.post("cases/" + support["id"] + "/analysis", headers=h)
    assert response.json()["missing"] == ["version"]
    switch(client, h, "Ирина")
    crm = client.get("crm", headers=h).json()
    assert (
        client.post("cases/" + invoice["id"] + "/analysis", headers=h).json()["route"]
        == "Operations"
    )
    with ThreadPoolExecutor(2) as pool:
        a, b = list(pool.map(lambda _: client.post(url, headers=h).json(), range(2)))
    assert a == b and a["revision"] == 1 and a["missing"] == ["year"]
    with patch("resolve.model.replay", side_effect=AssertionError):
        assert client.get(path, headers=h).json()["analysis"] == a
        assert client.post(url, headers=h).json() == a
    switch(client, h, "Анна")
    assert client.get(path, headers=h).json() == {"number": "R-101", "status": "needs_input"}
    res = client.post(path + "/messages", headers=attempt(client, h, key), json={"text": "2027"})
    assert res.status_code == 202
    switch(client, h, "Ирина")
    assert client.get(path, headers=h).json()["analysis"] is None
    new = client.post(url, headers=h).json()
    assert new["revision"] == 2 and new["model"] is None and not new["requires_operator"]
    (year,) = [f for f in new["fields"] if f["field"] == "year"]
    assert year["quote"] == year["value"] == "2027"
    assert client.get("crm", headers=h).json() == crm
    client.post("demo/reset", headers=h)
    with engine.begin() as conn:
        assert not conn.scalar(
            sa.select(sa.func.count())
            .select_from(db.analyses)
            .where(db.analyses.c.case_id == UUID(key))
        )


def test_pdf_and_triage(client: TestClient) -> None:
    h = start(client)
    file = pdf(1, "Invoice 48 dated 2026-02-12. Supplier: Mayak. Total 12540.70 RUB")
    r = client.post(PATH, headers=attempt(client, h), files={"files": ("bill.pdf", file)})
    path = "cases/" + r.json()["case_id"]
    switch(client, h, "Денис")
    assert client.post(path + "/analysis", headers=h).status_code == 404
    switch(client, h, "Ирина")
    result = client.post(path + "/analysis", headers=h).json()
    assert result["route"] == "Operations" and not result["requires_operator"]
    details = client.get(path, headers=h).json()
    assert details["team"] is None
    file_info = details["messages"][0]["attachments"][0]
    assert {f["field"]: f["value"] for f in result["fields"]} == {
        "supplier": "Mayak",
        "invoice_date": "2026-02-12",
        "invoice_number": "48",
        "amount": "12540.70",
        "currency": "RUB",
    }
    for f in result["fields"]:
        assert f["source_kind"] == "attachment" and f["source_id"] == file_info["id"]
        assert file_info["normalized"][f["start"] : f["end"]] == f["quote"]


def test_review_and_limits(client: TestClient) -> None:
    h = start(client)
    for name, content, issue in [
        ("doc.txt", b"x" * 64001, "input_limit"),
        ("image.jpg", b"data", "unreadable_attachment"),
        ("doc.txt", "Не работает Excel".encode(), "multiple_topics"),
    ]:
        switch(client, h, "Анна")
        r = client.post(
            PATH,
            headers=attempt(client, h),
            data={"text": "Нужен сайт"},
            files={"files": (name, content)},
        )
        path = "cases/" + r.json()["case_id"]
        switch(client, h, "Ирина")
        result = client.post(path + "/analysis", headers=h).json()
        assert (
            result["route"] == "Manual"
            and issue in result["issues"]
            and result["requires_operator"]
        )
        details = client.get(path, headers=h).json()
        assert details["analysis"] == result and details["state"] == "needs_input"


def test_invalid_recording(client: TestClient) -> None:
    h = start(client)
    switch(client, h, "Ирина")
    invoice = client.get("cases", headers=h).json()[-1]
    with patch("resolve.model.recording", return_value="{}"):
        result = client.post("cases/" + invoice["id"] + "/analysis", headers=h).json()
    assert result["requires_operator"] and result["issues"] == ["model_review"]
    assert result["route"] == "Manual" and result["fields"]
    assert [a["outcome"] for a in result["model"]["attempts"]] == ["invalid", "invalid"]
