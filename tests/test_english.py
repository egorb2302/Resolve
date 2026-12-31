from uuid import uuid4

import pytest

from resolve.classifier import Source, Topic, classify

STORE = (
    "We’re planning an online store with 3,000 products and an inventory integration. "
    "Our budget is $80,000.\n\nCould we launch by March?"
)
EXPORT = "My Excel export stops at 90%. Can you help?"
INVOICE = "Invoice 8041 dated 2026-02-12. Supplier: Northwind. Total: $1,420."


def message(text: str) -> Source:
    return Source(uuid4(), "message", text)


@pytest.mark.parametrize(
    ("text", "route", "missing", "fields"),
    [
        (
            STORE,
            Topic.SALES,
            ["year"],
            {
                "service": "online store",
                "volume": "3000",
                "integration": "inventory",
                "amount": "80000.00",
                "currency": "USD",
                "deadline": "by March",
            },
        ),
        (EXPORT, Topic.SUPPORT, ["version"], {"product": "Excel", "symptom": "stops at 90%"}),
        (
            INVOICE,
            Topic.OPERATIONS,
            [],
            {
                "supplier": "Northwind",
                "invoice_number": "8041",
                "invoice_date": "2026-02-12",
                "amount": "1420.00",
                "currency": "USD",
            },
        ),
    ],
)
def test_english_examples(
    text: str, route: Topic, missing: list[str], fields: dict[str, str]
) -> None:
    source = message(text)
    result = classify([source])
    assert result.route == route and result.missing == missing and result.issues == []
    assert result.requires_operator == bool(missing)
    assert {f.field: f.value for f in result.fields} == fields
    for quote in [*result.fields, *result.signals[route]]:
        assert quote.source_id == source.id and text[quote.start : quote.end] == quote.quote


@pytest.mark.parametrize("reply", ["2028", "March 2028"])
def test_launch_reply(reply: str) -> None:
    answer = message(reply)
    result = classify([message(STORE.replace("’", "'")), answer])
    assert result.route == Topic.SALES and not result.requires_operator
    (year,) = [f for f in result.fields if f.field == "year"]
    assert year.value == year.quote == "2028" and year.source_id == answer.id


def test_support_reply() -> None:
    result = classify([message("Excel export error"), message("Version 2.4.1")])
    assert result.route == Topic.SUPPORT and not result.requires_operator
    assert any(f.field == "version" and f.value == "2.4.1" for f in result.fields)


def test_invoice_conflict() -> None:
    original = "Could you process invoice 8041 for $1,240? The attached invoice lists $1,420."
    result = classify([message(original)])
    assert result.route == Topic.MANUAL and result.topics == [Topic.OPERATIONS]
    assert {"conflict:amount", "invalid_amount"} <= set(result.issues)
    assert "amount" in result.missing


@pytest.mark.parametrize(
    ("text", "issue"),
    [
        ("Excel export", "uncertain_route"),
        ("We are not planning an online store.", "uncertain_route"),
        (STORE + " " + EXPORT, "multiple_topics"),
        (STORE.replace("March", "March 2028 or 2029"), "ambiguous_date"),
        (STORE.replace("March", "March or April 2028"), "ambiguous_date"),
        (INVOICE.replace("Total", "VAT total"), "invalid_amount"),
    ],
)
def test_uncertain_requests(text: str, issue: str) -> None:
    result = classify([message(text)])
    assert result.route == Topic.MANUAL and result.requires_operator and issue in result.issues


@pytest.mark.parametrize(
    "value",
    [
        "$0",
        "-$123",
        "$80,00",
        "$1,240.123",
        "$123456789012345",
        "$1 240",
        "$1 million",
        "$80,000 EUR",
        "$80,000–90,000",
    ],
)
def test_invalid_budget(value: str) -> None:
    result = classify([message(STORE.replace("$80,000", value)), message("2028")])
    assert result.requires_operator and "amount" in result.missing


def test_invoice_attachment() -> None:
    invoice = Source(uuid4(), "attachment", INVOICE.replace("$1,420", "$1,420.50"))
    result = classify([message("Please check the attached invoice."), invoice])
    assert result.route == Topic.OPERATIONS and not result.requires_operator
    (total,) = [f for f in result.fields if f.field == "amount"]
    assert total.value == "1420.50" and total.quote == "$1,420.50"
    assert total.source_id == invoice.id and total.source_kind == "attachment"


def test_conflicting_month() -> None:
    result = classify([message(STORE), message("April 2028")])
    assert result.route == Topic.MANUAL and "conflict:deadline" in result.issues
