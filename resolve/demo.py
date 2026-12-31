from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection
from starlette.exceptions import HTTPException

from resolve import db, kb_seed_v1
from resolve.states import CaseState, Role

ACCOUNTS = (
    ("Анна", Role.SENDER, ()),
    ("Лев", Role.SENDER, ()),
    ("Ирина", Role.OPERATOR, ("Sales", "Support", "Operations")),
    ("Денис", Role.OPERATOR, ("Support",)),
    ("Лидия", Role.APPROVER, ("Sales", "Support", "Operations")),
    ("Михаил", Role.ADMIN, ()),
)
CASES = (
    (
        "R-101",
        "Sales",
        "Анна",
        CaseState.NEEDS_INPUT,
        "Нужен магазин на 3000 товаров, интеграция 1С, бюджет 800 тысяч рублей, к марту.",
    ),
    ("R-102", "Support", "Лев", CaseState.RECEIVED, "После обновления не работает экспорт Excel."),
    (
        "R-103",
        "Operations",
        "Анна",
        CaseState.PROCESSING,
        "Счёт № 48 от 12.02.2026. Поставщик Маяк. Сумма 12 540,70 RUB.",
    ),
)
RECORDS = (
    ("Sales", "lead", "L-110", "Каталог для студии «Точка»", "95000.00"),
    ("Sales", "order", "O-022", "Поддержка магазина «Кедр»", "21000.00"),
    ("Support", "customer", "C-037", "Лев · карточка клиента", None),
    ("Support", "ticket", "T-514", "Ошибка при выгрузке отчёта", None),
    ("Operations", "review_task", "V-031", "Сверить акт с заказом", None),
    ("Operations", "invoice", "I-048", "Маяк · № 48 · февраль 2026", "12540.70"),
)


def digest(token: str) -> bytes:
    return sha256(token.encode()).digest()


@dataclass(frozen=True)
class Workspace:
    organization_id: UUID


@dataclass(frozen=True)
class Principal(Workspace):
    user_id: UUID
    role: Role
    expires_at: datetime


def create_demo(conn: Connection, *, english: bool = False) -> dict[str, object]:
    org = uuid4()
    token = token_urlsafe(32)
    expires = conn.scalar(sa.select(sa.func.clock_timestamp())) + timedelta(hours=24)
    conn.execute(db.organizations.insert().values(id=org, name="Бюро Север", expires_at=expires))
    kb_seed_v1.seed(conn, org, english=english)
    teams = {name: uuid4() for name in ("Sales", "Support", "Operations")}
    users = {name: uuid4() for name, _, _ in ACCOUNTS}
    for team, team_id in teams.items():
        conn.execute(db.teams.insert().values(id=team_id, organization_id=org, name=team))
    for name, role, queues in ACCOUNTS:
        conn.execute(db.users.insert().values(id=users[name], organization_id=org, name=name))
        conn.execute(
            db.memberships.insert().values(
                organization_id=org,
                user_id=users[name],
                role=role,
                triage=role == Role.OPERATOR and len(queues) == 3,
            )
        )
        for queue in queues:
            conn.execute(
                db.grants.insert().values(
                    organization_id=org, user_id=users[name], team_id=teams[queue]
                )
            )
    examples = (
        (
            "R-101",
            "Sales",
            "Анна",
            CaseState.PROCESSING,
            "Hi Iris,\n\nWe’re planning an online store with 3,000 products and an inventory integration. Our budget is $80,000.\n\nCould we launch by March?\n\nThanks,\nAnna",
        ),
        (
            "R-102",
            "Operations",
            "Анна",
            CaseState.PROCESSING,
            "Invoice 8041 dated 2026-02-12. Supplier: Northwind. Total: $1,420.",
        ),
        (
            "R-103",
            "Support",
            "Лев",
            CaseState.PROCESSING,
            "My Excel export stops at 90%. Can you help?",
        ),
        (
            "R-104",
            "Sales",
            "Лев",
            CaseState.PROCESSING,
            "We need an online store with 120 products. Our budget is $5,000. Could we launch by May 2028?",
        ),
        (
            "R-105",
            "Operations",
            "Лев",
            CaseState.PROCESSING,
            "Invoice 8041 dated 2026-02-12. Supplier: Northwind. Total: $1,420.",
        ),
    )
    for number, team, sender, state, original in examples if english else CASES:
        case_id = uuid4()
        conn.execute(
            db.cases.insert().values(
                id=case_id,
                organization_id=org,
                team_id=teams[team],
                sender_id=users[sender],
                number=number,
                possible_duplicate=english and number == "R-105",
                state=state,
                original=original,
            )
        )
        conn.execute(
            db.messages.insert().values(
                organization_id=org,
                case_id=case_id,
                sender_id=users[sender],
                channel="fixture",
                external_id=case_id,
                original=original,
                normalized=original,
                sha256=digest(original).hex(),
            )
        )
    if english:
        for key, name in zip(
            users,
            ("Anna Reed", "Michael Park", "Iris Chen", "Daniel Cole", "Lydia Ross", "Morgan Lane"),
            strict=True,
        ):
            conn.execute(db.users.update().where(db.users.c.id == users[key]).values(name=name))
        conn.execute(
            db.organizations.update()
            .where(db.organizations.c.id == org)
            .values(name="Northwind Demo")
        )
    for team, kind, reference, summary, price in RECORDS:
        if english:
            if kind != "customer":
                continue
            summary = "Michael Park · Customer profile"
        conn.execute(
            db.crm.insert().values(
                organization_id=org,
                team_id=teams[team],
                kind=kind,
                reference=reference,
                summary=summary,
                sender_id=users["Лев"] if kind == "customer" else None,
                subscription=("Demo Plus" if english else "Демо Плюс")
                if kind == "customer"
                else None,
                supplier_key="маяк" if kind == "invoice" else None,
                invoice_number="48" if kind == "invoice" else None,
                period=date(2026, 2, 1) if kind == "invoice" else None,
                amount=Decimal(price) if price else None,
                currency="RUB" if price else None,
            )
        )
    conn.execute(
        db.mailbox.insert().values(
            organization_id=org,
            team_id=teams["Support"],
            recipient="lev@example.invalid",
            subject="Request received" if english else "Обращение принято",
            body="Welcome to the demo inbox"
            if english
            else "Тестовый тикет T-514 зарегистрирован.",
        )
    )
    conn.execute(
        db.sessions.insert().values(
            organization_id=org, user_id=users["Анна"], token_digest=digest(token)
        )
    )
    return {"mode": "demo", "access_token": token, "token_type": "bearer", "expires_at": expires}


def lookup(conn: Connection, token: str, *, lock: bool = True) -> Principal | None:
    session = db.sessions
    org = db.organizations
    query = (
        sa.select(session.c.organization_id, org.c.expires_at)
        .join(org, org.c.id == session.c.organization_id)
        .where(session.c.token_digest == digest(token))
    )
    row = conn.execute(query.with_for_update(of=org) if lock else query).one_or_none()
    if not row or row.expires_at <= conn.scalar(sa.select(sa.func.clock_timestamp())):
        return None
    member = db.memberships
    active = conn.execute(
        sa.select(member.c.role, member.c.user_id)
        .join(
            session,
            (session.c.organization_id == member.c.organization_id)
            & (session.c.user_id == member.c.user_id),
        )
        .where(member.c.organization_id == row.organization_id)
    ).one_or_none()
    if not active:
        return None
    return Principal(row.organization_id, active.user_id, Role(active.role), row.expires_at)


def scoped(table: sa.Table, actor: Principal) -> sa.ColumnElement[bool]:
    if actor.role not in (Role.OPERATOR, Role.APPROVER):
        raise HTTPException(403, "Permission denied")
    grants = db.grants.c
    allowed = sa.select(grants.team_id).where(
        grants.organization_id == actor.organization_id, grants.user_id == actor.user_id
    )
    access: sa.ColumnElement[bool] = table.c.team_id.in_(allowed)
    if (table is db.cases or table is db.analyses) and actor.role == Role.OPERATOR:
        members = db.memberships.c
        triage = sa.exists().where(
            members.organization_id == actor.organization_id,
            members.user_id == actor.user_id,
            members.triage,
        )
        access = sa.or_(access, sa.and_(table.c.team_id.is_(None), triage))
    return sa.and_(table.c.organization_id == actor.organization_id, access)


def purge_expired(engine: sa.Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            db.organizations.delete().where(db.organizations.c.expires_at <= sa.func.now())
        )
