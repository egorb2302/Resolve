import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from typing import Any
from unicodedata import normalize
from uuid import UUID

import sqlalchemy as sa

from resolve import analysis, db
from resolve.demo import Principal, scoped

Record = dict[str, Any]


def fingerprint(value: object) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(canonical.encode()).hexdigest()


def get_customer_summary(
    conn: sa.Connection, actor: Principal, case_id: UUID
) -> dict[str, str] | None:
    c, r, m = db.cases.c, db.crm.c, db.memberships.c
    row = conn.execute(
        sa.select(r.reference, r.subscription)
        .select_from(db.cases)
        .join(db.crm, sa.and_(r.organization_id == c.organization_id, r.sender_id == c.sender_id))
        .join(
            db.memberships,
            sa.and_(m.organization_id == c.organization_id, m.user_id == c.sender_id),
        )
        .where(
            scoped(db.cases, actor),
            scoped(db.crm, actor),
            c.id == case_id,
            m.role == "sender",
            r.kind == "customer",
            r.subscription.is_not(None),
        )
    ).one_or_none()
    return {"reference": row.reference, "subscription": row.subscription} if row else None


def key_part(raw: str) -> str:
    return " ".join(normalize("NFKC", raw).split()).casefold()


@dataclass(frozen=True)
class Invoice:
    supplier: str
    number: str
    period: date

    @property
    def key(self) -> str:
        return fingerprint([self.supplier, self.number, self.period.isoformat()])

    @classmethod
    def from_fields(cls, fields: dict[str, str]) -> "Invoice|None":
        if not all(fields.get(k) for k in ("supplier", "invoice_number", "invoice_date")):
            return None
        return cls(
            key_part(fields["supplier"]),
            key_part(fields["invoice_number"]),
            date.fromisoformat(fields["invoice_date"]).replace(day=1),
        )


def find_duplicate(
    conn: sa.Connection,
    actor: Principal,
    case_id: UUID,
    team_id: UUID,
    invoice: Invoice,
    fields: dict[str, str],
) -> Record:
    matches = []
    conflicts: set[str] = set()

    def compare(source: str, ref: str, amount: Decimal | None, currency: str | None) -> None:
        differences = []
        if amount is not None and "amount" in fields and amount != Decimal(fields["amount"]):
            differences.append("amount")
        if currency and "currency" in fields and currency != fields["currency"]:
            differences.append("currency")
        conflicts.update(differences)
        matches.append(
            {
                "source": source,
                "reference": ref,
                "amount": str(amount) if amount is not None else None,
                "currency": currency,
                "differences": differences,
            }
        )

    crm = db.crm.c
    rows = conn.execute(
        sa.select(crm.reference, crm.amount, crm.currency)
        .where(
            scoped(db.crm, actor),
            crm.team_id == team_id,
            crm.kind == "invoice",
            crm.supplier_key == invoice.supplier,
            crm.invoice_number == invoice.number,
            crm.period == invoice.period,
        )
        .order_by(crm.reference)
    )
    for row in rows:
        compare("crm", row.reference, row.amount, row.currency)
    d, r, c, a = db.drafts.c, db.runs.c, db.cases.c, db.analyses.c
    previous = conn.execute(
        sa.select(c.id, c.number, a.input_hash, a.result, d.id.label("draft_id"))
        .select_from(db.analyses)
        .join(db.cases, sa.and_(c.organization_id == a.organization_id, c.id == a.case_id))
        .outerjoin(
            db.runs,
            sa.and_(
                a.organization_id == r.organization_id,
                a.case_id == r.case_id,
                a.revision == r.revision,
            ),
        )
        .outerjoin(
            db.drafts,
            sa.and_(
                d.organization_id == r.organization_id,
                d.run_id == r.id,
                d.team_id == team_id,
                scoped(db.drafts, actor),
            ),
        )
        .where(
            scoped(db.cases, actor),
            sa.or_(c.team_id == team_id, c.team_id.is_(None)),
            a.result["route"].as_string() == "Operations",
            sa.or_(d.id.is_(None), d.invoice_key == invoice.key),
            c.id != case_id,
        )
        .order_by(c.number)
    )
    for old in previous:
        values = {f["field"]: f["value"] for f in old.result["fields"]}
        if Invoice.from_fields(values) != invoice or old.input_hash != analysis.snapshot(
            conn, actor, old.id
        ):
            continue
        compare(
            "draft" if old.draft_id else "analysis",
            old.number,
            Decimal(values["amount"]) if "amount" in values else None,
            values.get("currency"),
        )
    return {
        "status": "conflict" if conflicts else "possible_duplicate" if matches else "clear",
        "period": invoice.period.strftime("%Y-%m"),
        "conflicts": sorted(conflicts),
        "matches": matches,
    }


class DemoCRM:
    def preview(
        self, action_type: str, team_id: UUID, sender_id: UUID, fields: dict[str, str]
    ) -> Record:
        return {
            "action_type": action_type,
            "target_id": str(team_id),
            "sender_id": str(sender_id),
            "fields": fields,
        }


class DemoMailbox:
    def preview(self, route: str, missing: list[str]) -> str:
        if route == "Sales":
            if "year" in missing and "deadline" not in missing:
                return "Уточните, пожалуйста, на какой год запланирован запуск?"
            return (
                "Подскажите, пожалуйста, детали проекта."
                if missing
                else "Спасибо за описание проекта. Условия и сроки требуют отдельного согласования."
            )
        if route == "Support":
            if "version" in missing:
                return "Уточните, пожалуйста, версию продукта и шаги, после которых возникает проблема."
            return "Спасибо за описание проблемы. Для ответа потребуется проверка специалиста."
        return (
            "Уточните, пожалуйста, недостающие реквизиты счёта."
            if missing
            else "Счёт получен. Реквизиты требуют сверки."
        )
