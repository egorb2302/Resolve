import re
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field as Input
from starlette.exceptions import HTTPException

from resolve import analysis, approvals, db, proposals
from resolve.classifier import EN_MONTH, MONTH, POLICY, REQUIRED, Field, Topic, iso_date
from resolve.demo import Principal
from resolve.states import CaseState, Role

Record = dict[str, Any]
PATTERNS = {
    Field.YEAR: r"(?:20[0-9]{2}|2100)",
    Field.VOLUME: r"[1-9][0-9]{0,7}",
    Field.AMOUNT: r"[0-9]{1,14}(?:\.[0-9]{1,2})?",
    Field.CURRENCY: r"(?:USD|EUR|RUB)",
    Field.VERSION: r"[0-9]{1,4}(?:\.[0-9]{1,5}){0,3}",
    Field.NUMBER: r"(?=.*[0-9])[A-ZА-ЯЁ0-9][A-ZА-ЯЁ0-9/_-]{0,39}",
    Field.DEADLINE: rf"(?:(?:by )?{EN_MONTH}|(?:(?:к|до|на|в|срок) )?{MONTH})(?: 20[0-9]{{2}}| 2100)?",
}


class Edit(proposals.Prepare):
    fields: dict[str, str] = Input(max_length=len(Field))
    route: Topic | None = Input(default=None, strict=False)


def normalize(field: Field, raw: str) -> str:
    value = raw.strip()
    pattern = PATTERNS.get(field)
    if (
        not value
        or len(raw) > 160
        or not raw.isprintable()
        or POLICY.search(value)
        or (pattern and not re.fullmatch(pattern, value, re.I))
        or (field == Field.DATE and iso_date(value) != value)
    ):
        raise HTTPException(422, f"Invalid {field}")
    if field == Field.AMOUNT:
        amount = Decimal(value)
        if amount <= 0:
            raise HTTPException(422, "Amount must be positive")
        return f"{amount:.2f}"
    return value.upper() if field == Field.CURRENCY else value


def corrected(
    prior: Record,
    command: Edit,
    route: Topic,
    actor_id: UUID,
    message_id: UUID,
    assigning: bool,
) -> Record:
    allowed = set(REQUIRED[route])
    if route == Topic.SALES:
        allowed.add(Field.INTEGRATION)
    if set(command.fields) - allowed:
        raise HTTPException(422, "Invalid field for this department")
    retained = allowed if route == prior["route"] else allowed - {Field.AMOUNT, Field.CURRENCY}
    facts = {f["field"]: f for f in prior["fields"] if f["field"] in retained}
    forced = set()
    for issue in prior["issues"]:
        if issue in {"uncertain_route", "multiple_topics"}:
            continue
        if issue == "ambiguous_date":
            forced.add("invoice_date" if route == Topic.OPERATIONS else "deadline")
        elif issue == "invalid_amount":
            forced.add("amount")
        elif issue.startswith("conflict:"):
            forced.add(issue.split(":")[1])
        else:
            raise HTTPException(409, "Manual review required")
    if forced - command.fields.keys():
        raise HTTPException(409, "Confirm the disputed fields explicitly")
    changed = assigning or route != prior["route"]
    for field, raw in command.fields.items():
        value = normalize(Field(field), raw)
        if field not in forced and facts.get(field, {}).get("value") == value:
            continue
        changed = True
        facts[field] = {
            "field": field,
            "value": value,
            "source_kind": "message",
            "source_id": str(message_id),
            "quote": "",
            "start": 0,
            "end": 0,
            "edited_by": str(actor_id),
        }
    if not changed:
        raise HTTPException(422, "No changes to save")
    deadline = facts.get("deadline", {}).get("value", "")
    year = facts.get("year", {}).get("value")
    if year and any(y != year for y in re.findall(r"\b[0-9]{4}\b", deadline)):
        raise HTTPException(422, "The deadline and year must agree")
    missing = [f.value for f in REQUIRED[route] if f not in facts]
    return dict(
        prior,
        route=route.value,
        signals={route.value: [], **prior["signals"]},
        fields=list(facts.values()),
        missing=missing,
        issues=[],
        resolved_issues=sorted(set(prior.get("resolved_issues", []) + prior["issues"])),
        resolved_through=str(message_id),
        requires_operator=bool(missing),
        edited_by=str(actor_id),
        model=None,
    )


def apply(conn: sa.Connection, actor: Principal, case_id: UUID, command: Edit) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Operator required")
    case = approvals.case_for(conn, actor, case_id)
    if case["state"] not in (CaseState.PROCESSING, CaseState.NEEDS_INPUT):
        raise HTTPException(409, "Editing unavailable in this state")
    prior = analysis.latest(conn, actor, case_id, analysis.snapshot(conn, actor, case_id))
    if not prior or prior["revision"] != command.expected_revision:
        raise HTTPException(409, "Stale analysis")
    p = db.approvals.c
    if conn.scalar(
        sa.select(p.id).where(
            p.organization_id == actor.organization_id,
            p.case_id == case_id,
            p.revision == command.expected_revision,
            p.status != "superseded",
        )
    ):
        raise HTTPException(409, "Revise the approval before editing")
    route = command.route or Topic(prior["route"])
    if route not in REQUIRED:
        raise HTTPException(409, "Manual review required")
    t = db.teams.c
    team = conn.scalar(
        sa.select(t.id).where(t.organization_id == actor.organization_id, t.name == route)
    )
    if not team:
        raise HTTPException(403, "Department unavailable")
    if case["team_id"] and case["team_id"] != team:
        if not command.route:
            raise HTTPException(409, "Choose a department")
        approvals.require_grant(conn, actor, case, case["team_id"])
    approvals.require_grant(conn, actor, case, team)
    message = analysis.latest_message(conn, actor.organization_id, case_id)
    if not message:
        raise HTTPException(409, "Source unavailable")
    target = team if command.route else case["team_id"]
    result = corrected(prior, command, route, actor.user_id, message, target != case["team_id"])
    c = db.cases.c
    conn.execute(
        db.cases.update()
        .where(c.organization_id == actor.organization_id, c.id == case_id)
        .values(
            team_id=target,
            knowledge_revision=c.knowledge_revision + 1,
            state=CaseState.NEEDS_INPUT if result["requires_operator"] else CaseState.PROCESSING,
        )
    )
    return analysis.store(conn, actor, case_id, analysis.snapshot(conn, actor, case_id), result)
