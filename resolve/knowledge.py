import re
from typing import Any
from uuid import UUID

import sqlalchemy as sa

from resolve import analysis, crm, db, intake
from resolve.classifier import VERSION
from resolve.demo import Principal, scoped

Record = dict[str, Any]
AMBIGUOUS_SUFFIX = re.compile(
    r"(?:[.,]\d|\.\w|[+‐‑–—-]\w|\s*(?:[/+→]|->|[‐‑–—-])\s*(?:v?\d|[a-z]|бета|альфа)"
    r"|\s*(?:[,;]\s*)?(?:до|на|или|либо|и|теперь|to|or|→)\s+v?\d+(?:\.\d+)+"
    r"|\s*(?:[,;]\s*)?(?:beta|alpha|rc|бета|альфа)\d*\b)",
    re.I,
)
TOPICS = {
    "экспорт": r"\b(?:экспорт|выгруз|export\b)",
    "импорт": r"\b(?:импорт|import\b)",
    "отчёт": r"\bотч[её]т",
    "вход": r"\b(?:вход|войти|авторизаци)",
    "печать": r"\bпечат",
}
QUESTIONS = {
    "ask_version": "Уточните, пожалуйста, точную версию продукта из раздела «О программе».",
    "ask_product": "Уточните, пожалуйста, в каком продукте возникла проблема?",
}


def trace(found: Record) -> Record:
    return {
        "status": found["status"],
        "chunk_id": found.get("citation", {}).get("chunk_id"),
        "digest": crm.fingerprint(found),
    }


def search_kb(
    conn: sa.Connection,
    actor: Principal,
    case_id: UUID,
    result: Record,
    *,
    ranked: list[str] | None = None,
) -> Record:
    c, t, g = db.cases.c, db.teams.c, db.grants.c
    org = actor.organization_id
    allowed = (
        sa.select(c.id)
        .select_from(db.cases)
        .join(db.teams, sa.and_(t.organization_id == c.organization_id, t.name == "Support"))
        .join(
            db.grants,
            sa.and_(g.organization_id == org, g.team_id == t.id, g.user_id == actor.user_id),
        )
        .where(
            c.id == case_id, scoped(db.cases, actor), sa.or_(c.team_id.is_(None), c.team_id == t.id)
        )
    )
    if result["route"] != "Support" or result["issues"] or not conn.scalar(allowed):
        return {"status": "unavailable"}
    fields = {f["field"]: f for f in result["fields"]}
    if "version" not in fields:
        return {"status": "ask_version"}
    if "product" not in fields:
        return {"status": "ask_product"}
    product = fields["product"]["value"].lower().replace("1c", "1с")
    version = fields["version"]
    sources = analysis.sources_of(intake.history(conn, actor, case_id))
    topics: set[str] = set()
    for source in sources:
        if source.status != "parsed":
            continue
        for marker in VERSION.finditer(source.text):
            if marker[1] != version["value"] or AMBIGUOUS_SUFFIX.match(source.text, marker.end()):
                return {"status": "ask_version"}
        topics.update(k for k, pattern in TOPICS.items() if re.search(pattern, source.text, re.I))
    a, v, b = db.kb_articles.c, db.article_versions.c, db.chunks.c
    editions = (
        sa.select(
            a.code,
            a.product,
            a.release,
            v.id,
            v.edition,
            v.title,
            sa.func.count().over(partition_by=a.id).label("publications"),
        )
        .select_from(db.kb_articles)
        .join(
            db.article_versions,
            sa.and_(v.organization_id == a.organization_id, v.article_id == a.id),
        )
        .where(
            a.organization_id == org,
            sa.func.lower(a.product) == product,
            a.release == version["value"],
            v.status == "published",
            v.audience == "customer",
        )
        .cte("eligible")
        .prefix_with("MATERIALIZED")
    )
    if not conn.scalar(sa.select(editions.c.id).limit(1)):
        return {"status": "ask_version"}
    if len(topics) != 1:
        return {"status": "manual_review"}
    query = sa.func.plainto_tsquery("russian", topics.pop())
    rank = sa.func.ts_rank_cd(b.vector, query)
    hits = conn.execute(
        sa.select(editions, b.id.label("chunk_id"), b.position, b.body)
        .join(db.chunks, sa.and_(b.organization_id == org, b.version_id == editions.c.id))
        .where(b.vector.op("@@")(query))
        .order_by(rank.desc(), editions.c.code, b.position)
        .limit(5)
    ).all()
    if ranked is not None:
        ranked.extend(row.code for row in hits)
    if not hits:
        return {"status": "manual_review"}
    if any(row.publications > 1 for row in hits) or len({row.code for row in hits}) > 1:
        return {"status": "conflict"}
    best = hits[0]
    return {
        "status": "matched",
        "citation": {
            "code": best.code,
            "title": best.title,
            "product": best.product,
            "release": best.release,
            "edition": best.edition,
            "version_id": str(best.id),
            "chunk_id": str(best.chunk_id),
            "position": best.position,
            "quote": best.body,
            "href": f"/api/v1/cases/{case_id}/knowledge/{best.chunk_id}",
        },
    }


def reply(found: Record, fallback: str) -> str:
    citation = found.get("citation")
    if citation:
        return f"{citation['quote']} Инструкция «{citation['title']}» ({citation['product']} {citation['release']}, редакция {citation['edition']})."
    return QUESTIONS.get(found["status"], fallback)
