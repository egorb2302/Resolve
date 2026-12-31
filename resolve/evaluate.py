import argparse
import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa

from resolve import db, demo, desk, knowledge, model
from resolve.classifier import Source, Topic, classify

DEV = {
    Topic.SALES: [
        "Создать сайт для кондитерской",
        "Нужен портал для школы",
        "Хотим приложение к июню",
        "Сколько стоит лендинг?",
    ],
    Topic.SUPPORT: [
        "CRM зависает при входе",
        "Ошибка авторизации в API",
        "Не открывается отчёт в Word",
        "Excel закрылся сам",
    ],
    Topic.OPERATIONS: [
        "Счёт 103 от 03.02.2026",
        "Invoice #88 total 18 EUR",
        "Счет № Д-75 на сумму 1400 ₽",
        "Поставщик Север, счёт 54",
    ],
    Topic.MANUAL: [
        "Excel",
        "Нужен сайт. Не работает вход в CRM",
        "Счёт 7 от 05/06/2026",
        "Что нового?",
    ],
}


def matrix() -> dict[Topic, dict[Topic, int]]:
    rows = {label: dict.fromkeys(Topic, 0) for label in Topic}
    for actual, texts in DEV.items():
        for text in texts:
            predicted = classify([Source(uuid4(), "message", text)]).route
            rows[actual][predicted] += 1
    return rows


def scores(rows: dict[Topic, dict[Topic, int]]) -> dict[str, Any]:
    f1 = {}
    for label in Topic:
        actual = sum(rows[label].values())
        predicted = sum(row[label] for row in rows.values())
        f1[label] = 2 * rows[label][label] / (actual + predicted) if actual + predicted else 0
    manual = rows[Topic.MANUAL]
    routed = sum(row[Topic.MANUAL] for row in rows.values())
    return dict(
        escalation_precision=manual[Topic.MANUAL] / routed if routed else None,
        matrix=rows,
        per_class_f1=f1,
        macro_f1=sum(f1.values()) / len(Topic),
        escalation_recall=manual[Topic.MANUAL] / sum(manual.values())
        if sum(manual.values())
        else None,
    )


def quality() -> dict[str, Any]:
    fields = numbers = correct = correct_numbers = verified = routes = 0
    for text, (route, expected) in model.RECORDINGS.items():
        sources = [Source(uuid4(), "message", text)]
        rules = classify(sources)
        replay = model.replay(sources, rules)
        routes += int(rules.route == route)
        verified += int(bool(replay and replay.suggestion and replay.suggestion.route == route))
        actual = {(f.field, f.value) for f in rules.fields}
        for field, value, _ in expected:
            hit = (field, value) in actual
            fields += 1
            correct += int(hit)
            if field in ("volume", "amount", "currency"):
                numbers += 1
                correct_numbers += int(hit)
    return dict(
        dataset="dev-1",
        simulated=True,
        examples=sum(map(len, DEV.values())),
        rules=scores(matrix()),
        recording_checks=dict(
            examples=len(model.RECORDINGS),
            rules_route_hits=routes,
            verified_replays=verified,
            labeled_fields=fields,
            field_accuracy=correct / fields,
            numeric_currency_fields=numbers,
            numeric_currency_accuracy=correct_numbers / numbers,
        ),
        live_model=None,
    )


def recall(engine: sa.Engine) -> dict[str, Any]:
    samples = [
        ("My Excel export stops at 90%. Version 3.2", "EX32"),
        ("My Excel export stops at 90%. Version 3.1", "EX31"),
        ("Ошибка экспорта Word v3.2", "WD32"),
        ("Ошибка импорта Excel версия 3.2", "IM32"),
    ]
    hits = 0
    with engine.connect() as conn:
        actor = demo.lookup(conn, str(desk.bootstrap(conn)["access_token"]))
        assert actor
        c, m = db.cases.c, db.messages.c
        seed = conn.execute(
            sa.select(c.sender_id, c.team_id).where(
                c.organization_id == actor.organization_id, c.number == "R-103"
            )
        ).one()
        for i, (text, expected) in enumerate(samples):
            key = uuid4()
            common = dict(
                organization_id=actor.organization_id, sender_id=seed.sender_id, original=text
            )
            conn.execute(
                db.cases.insert().values(
                    **common,
                    id=key,
                    team_id=seed.team_id,
                    number=f"R-{900 + i}",
                    state="processing",
                )
            )
            mid = conn.scalar(
                db.messages.insert()
                .values(
                    **common,
                    case_id=key,
                    channel="fixture",
                    external_id=key,
                    normalized=text,
                    sha256=demo.digest(text).hex(),
                )
                .returning(m.id)
            )
            assert mid
            result = classify([Source(mid, "message", text)]).model_dump(mode="json")
            ranked: list[str] = []
            knowledge.search_kb(conn, actor, key, result, ranked=ranked)
            hits += int(expected in ranked[:5])
        conn.rollback()
    return dict(queries=len(samples), hits=hits, recall_at_5=hits / len(samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--with-db", action="store_true")
    args = parser.parse_args()
    if args.report or args.with_db:
        report = quality()
        report["knowledge"] = recall(db.engine_for()) if args.with_db else None
        print(json.dumps(report, indent=2))
        raise SystemExit
    print("dev-1 · только правила · строки — разметка, столбцы — прогноз")
    print("".ljust(13), *(label.rjust(11) for label in Topic))
    for label, row in matrix().items():
        print(label.ljust(13), *(str(value).rjust(11) for value in row.values()))
