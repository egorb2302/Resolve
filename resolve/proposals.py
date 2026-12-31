from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException

from resolve import analysis, crm, db, knowledge, runs
from resolve.demo import Principal, scoped
from resolve.model import ACTION_TYPES as ACTIONS
from resolve.model import ActionSuggestion
from resolve.states import CaseState, Role

Record = dict[str, Any]


class Prepare(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(gt=0, le=2147483647)


def propose_action(route: str, suggestion: object) -> ActionSuggestion:
    if route not in ACTIONS:
        raise HTTPException(409, "Human review required")
    if suggestion is None:
        suggestion = {"action_type": ACTIONS[route]}
    try:
        proposal = ActionSuggestion.model_validate(suggestion)
    except ValidationError:
        raise HTTPException(422, "Invalid proposed action") from None
    if proposal.action_type != ACTIONS[route]:
        raise HTTPException(422, "Proposed action does not match route")
    return proposal


def read(conn: sa.Connection, actor: Principal, case_id: UUID) -> Record | None:
    c, r, d, a = db.cases.c, db.runs.c, db.drafts.c, db.analyses.c
    row = conn.execute(
        sa.select(
            d.id,
            d.data,
            d.team_id,
            d.payload_hash,
            d.created_at,
            r.id.label("run_id"),
            a.input_hash,
            a.result,
        )
        .select_from(db.drafts)
        .join(db.runs, sa.and_(d.organization_id == r.organization_id, d.run_id == r.id))
        .join(db.cases, sa.and_(c.organization_id == r.organization_id, c.id == r.case_id))
        .join(
            db.analyses,
            sa.and_(
                a.organization_id == r.organization_id, a.case_id == c.id, a.revision == r.revision
            ),
        )
        .where(
            c.id == case_id,
            scoped(db.cases, actor),
            scoped(db.drafts, actor),
            sa.or_(c.team_id.is_(None), c.team_id == d.team_id),
        )
        .order_by(r.revision.desc())
        .limit(1)
    ).one_or_none()
    if not row or row.input_hash != analysis.snapshot(conn, actor, case_id):
        return None
    customer = (
        crm.get_customer_summary(conn, actor, case_id) if row.data["route"] == "Support" else None
    )
    duplicate: Record = {"status": "not_applicable", "matches": [], "conflicts": []}
    reasons = list(row.data["review_reasons"])
    data = dict(row.data)
    digest = row.payload_hash
    stored = data["payload"].get("knowledge")
    if data["route"] == "Support" and stored != knowledge.search_kb(
        conn, actor, case_id, row.result
    ):
        reasons.append("knowledge_changed")
        data["status"] = "needs_review"
        data["payload"] = dict(data["payload"], knowledge={"status": "changed"}, reply="")
        digest = None
    if row.data["route"] == "Operations":
        fields = row.data["payload"]["fields"]
        invoice = crm.Invoice.from_fields(fields)
        if invoice is None:
            duplicate["status"] = "insufficient_fields"
        else:
            duplicate = crm.find_duplicate(conn, actor, case_id, row.team_id, invoice, fields)
        if duplicate["status"] != "clear":
            reasons.append(duplicate["status"])
    return dict(
        data,
        duplicate=duplicate,
        review_reasons=reasons,
        id=row.id,
        run_id=row.run_id,
        created_at=row.created_at,
        payload_hash=digest,
        customer=customer,
    )


def prepare(conn: sa.Connection, actor: Principal, case_id: UUID, command: Prepare) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Permission denied")
    c = db.cases.c
    case = conn.execute(
        sa.select(c.sender_id, c.team_id, c.possible_duplicate, c.state)
        .where(scoped(db.cases, actor), c.id == case_id)
        .with_for_update()
    ).one_or_none()
    if not case:
        raise HTTPException(404, "Case not found")
    run_id = runs.current(conn, actor, case_id, command.expected_revision)
    if run_id is None:
        raise HTTPException(409, "Run required")
    run = runs.find(conn, actor, run_id)
    if (
        not run["current"]
        or run["status"] not in ("waiting", "finished")
        or case.state not in (CaseState.PROCESSING, CaseState.NEEDS_INPUT)
    ):
        raise HTTPException(409, "Analysis unavailable")
    result = run["result"]
    route = result["route"]
    if route not in ACTIONS or result["issues"]:
        raise HTTPException(409, "Human review required")
    g, t = db.grants.c, db.teams.c
    team = conn.scalar(
        sa.select(t.id)
        .join(db.grants, sa.and_(t.id == g.team_id, t.organization_id == g.organization_id))
        .where(
            g.organization_id == actor.organization_id, g.user_id == actor.user_id, t.name == route
        )
    )
    if not team or (case.team_id and team != case.team_id):
        raise HTTPException(403, "Queue unavailable")
    existing = read(conn, actor, case_id)
    if existing:
        return existing
    suggestion = ((result.get("model") or {}).get("suggestion") or {}).get("action")
    plan = propose_action(route, suggestion)
    fields = {f["field"]: f["value"] for f in result["fields"]}
    invoice = crm.Invoice.from_fields(fields) if route == "Operations" else None
    reasons = []
    if result["missing"]:
        reasons.append("missing_fields")
    if case.possible_duplicate:
        reasons.append("similar_message")
    evidence = sorted(
        {f["source_id"] for f in result["fields"]}
        | {q["source_id"] for q in result["signals"][route]}
    )
    payload = crm.DemoCRM().preview(plan.action_type, team, case.sender_id, fields)
    payload["reply"] = crm.DemoMailbox().preview(route, result["missing"])
    if route == "Support":
        found = knowledge.search_kb(conn, actor, case_id, result)
        s = db.steps.c
        recorded = conn.scalar(
            sa.select(s.knowledge)
            .where(
                s.organization_id == actor.organization_id,
                s.run_id == run_id,
                s.node == "support",
                s.outcome != "unavailable",
            )
            .order_by(s.sequence.desc())
            .limit(1)
        )
        if recorded != knowledge.trace(found):
            found = {"status": "changed"}
        payload["knowledge"] = found
        payload["reply"] = (
            "" if found["status"] == "changed" else knowledge.reply(found, payload["reply"])
        )
        if found["status"] not in ("matched", "changed"):
            reasons.append("knowledge_" + found["status"])
    if (
        conn.scalar(
            sa.select(db.organizations.c.name).where(db.organizations.c.id == actor.organization_id)
        )
        == "Northwind Demo"
    ):
        payload["reply"] = {
            "Sales": "Thanks for your request. Our sales team will review your project.",
            "Operations": "Thanks for the invoice. Our team will check the details.",
            "Support": "Could you confirm your product and version?",
        }[route]
        if route == "Support":
            source = found.get("citation")
            if source:
                payload["reply"] = (
                    f"{source['quote']} {source['code']} · {source['title']} ({source['product']} {source['release']})"
                )
            elif found["status"] != "ask_version":
                payload["reply"] = ""
    data = {
        "status": "draft",
        "route": route,
        "draft_revision": command.expected_revision,
        "policy_version": "preview-2" if route == "Support" else "preview-1",
        "origin": "recording" if suggestion is not None else "rules",
        "payload": payload,
        "evidence_ids": evidence,
        "review_reasons": reasons,
        "executable": False,
    }
    conn.execute(
        db.drafts.insert().values(
            organization_id=actor.organization_id,
            run_id=run_id,
            prepared_by=actor.user_id,
            team_id=team,
            invoice_key=invoice.key if invoice else None,
            payload_hash=crm.fingerprint(payload),
            data=data,
        )
    )
    saved = read(conn, actor, case_id)
    if saved is None:
        raise HTTPException(409, "Draft unavailable")
    return saved


def refresh(conn: sa.Connection, actor: Principal, case_id: UUID, command: Prepare) -> Record:
    if actor.role != Role.OPERATOR:
        raise HTTPException(403, "Permission denied")
    scope = scoped(db.cases, actor)
    c = db.cases.c
    draft = read(conn, actor, case_id)
    if (
        not draft
        or draft["status"] != "needs_review"
        or draft["draft_revision"] != command.expected_revision
    ):
        raise HTTPException(409, "Refresh unavailable")
    conn.execute(
        db.cases.update()
        .where(scope, c.id == case_id)
        .values(knowledge_revision=c.knowledge_revision + 1)
    )
    return analysis.analyze(conn, actor, case_id, scope)


def citation(conn: sa.Connection, actor: Principal, case_id: UUID, chunk_id: UUID) -> Record:
    draft = read(conn, actor, case_id)
    if draft:
        source = draft["payload"].get("knowledge", {}).get("citation")
        if source and source["chunk_id"] == str(chunk_id):
            return dict(source)
    raise HTTPException(404, "Source not found")
