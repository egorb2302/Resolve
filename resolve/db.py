import os
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Table
from sqlalchemy.dialects.postgresql import TSVECTOR

from resolve.states import CaseState, Role


def engine_for(url: str | None = None) -> sa.Engine:
    return sa.create_engine(
        url or os.environ["RESOLVE_DATABASE_URL"],
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 4, "options": "-c timezone=UTC"},
    )


metadata = sa.MetaData()


def identifier() -> Column[object]:
    return Column("id", sa.Uuid, primary_key=True, default=uuid4)


def owner() -> Column[object]:
    return Column(
        "organization_id",
        sa.Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )


def link(field: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["organization_id", field], [f"{table}.organization_id", f"{table}.id"], ondelete="CASCADE"
    )


organizations = Table(
    "organizations",
    metadata,
    identifier(),
    Column("name", sa.Text, nullable=False),
    Column("expires_at", sa.DateTime(timezone=True), index=True, nullable=False),
)
users = Table(
    "users",
    metadata,
    identifier(),
    owner(),
    Column("name", sa.Text, nullable=False),
    sa.UniqueConstraint("organization_id", "id"),
)
teams = Table(
    "teams",
    metadata,
    identifier(),
    owner(),
    Column("name", sa.Text, nullable=False),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "name"),
)
memberships = Table(
    "memberships",
    metadata,
    owner(),
    Column("user_id", sa.Uuid, nullable=False),
    Column("triage", sa.Boolean, nullable=False, server_default=sa.false()),
    Column(
        "role",
        sa.Enum(*(r.value for r in Role), native_enum=False, create_constraint=True, name="role"),
        nullable=False,
    ),
    sa.PrimaryKeyConstraint("organization_id", "user_id"),
    link("user_id", "users"),
)
grants = Table(
    "queue_grants",
    metadata,
    owner(),
    Column("user_id", sa.Uuid, nullable=False),
    Column("team_id", sa.Uuid, nullable=False),
    sa.PrimaryKeyConstraint("organization_id", "user_id", "team_id"),
    ForeignKeyConstraint(
        ["organization_id", "user_id"],
        ["memberships.organization_id", "memberships.user_id"],
        ondelete="CASCADE",
    ),
    link("team_id", "teams"),
)
sessions = Table(
    "demo_sessions",
    metadata,
    owner(),
    Column("token_digest", sa.LargeBinary, primary_key=True),
    Column("user_id", sa.Uuid, nullable=False),
    sa.UniqueConstraint("organization_id"),
    link("user_id", "users"),
)
cases = Table(
    "cases",
    metadata,
    identifier(),
    owner(),
    Column("number", sa.Text, nullable=False),
    Column("team_id", sa.Uuid, nullable=True),
    Column("possible_duplicate", sa.Boolean, nullable=False, server_default=sa.false()),
    Column("knowledge_revision", sa.Integer, nullable=False, server_default="0"),
    Column("sender_id", sa.Uuid, nullable=False),
    Column("original", sa.Text, nullable=False),
    Column(
        "state",
        sa.Enum(
            *(s.value for s in CaseState),
            native_enum=False,
            create_constraint=True,
            name="case_state",
        ),
        nullable=False,
    ),
    sa.UniqueConstraint("organization_id", "number"),
    sa.UniqueConstraint("organization_id", "id"),
    link("sender_id", "users"),
    link("team_id", "teams"),
)
clarifications = Table(
    "clarifications",
    metadata,
    identifier(),
    owner(),
    Column("case_id", sa.Uuid, nullable=False),
    Column("actor_id", sa.Uuid, nullable=False),
    Column("revision", sa.Integer, nullable=False),
    Column("body", sa.Text, nullable=False),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    Column("closed_at", sa.DateTime(timezone=True)),
    link("case_id", "cases"),
    link("actor_id", "users"),
)
sa.Index(
    "uq_open_question",
    clarifications.c.case_id,
    unique=True,
    postgresql_where=clarifications.c.closed_at.is_(None),
)

desk_events = Table(
    "desk_events",
    metadata,
    Column("id", sa.BigInteger, primary_key=True),
    owner(),
    Column("case_id", sa.Uuid, nullable=False),
    link("case_id", "cases"),
)
sa.Index("ix_desk_cursor", desk_events.c.organization_id, desk_events.c.id)

attempts = Table(
    "intake_attempts",
    metadata,
    identifier(),
    owner(),
    Column("sender_id", sa.Uuid, nullable=False),
    Column("target_case_id", sa.Uuid),
    Column("payload_hash", sa.String(64)),
    Column("receipt", sa.JSON),
    sa.CheckConstraint("(receipt is null) = (payload_hash is null)", name="receipt_complete"),
    link("sender_id", "users"),
    link("target_case_id", "cases"),
)
messages = Table(
    "messages",
    metadata,
    identifier(),
    owner(),
    Column("case_id", sa.Uuid, nullable=False),
    Column("sender_id", sa.Uuid, nullable=False),
    Column("channel", sa.Text, nullable=False),
    Column("external_id", sa.Uuid, nullable=False),
    Column("original", sa.Text, nullable=False),
    Column("normalized", sa.Text, nullable=False),
    Column("sha256", sa.String(64), nullable=False),
    Column(
        "received_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "channel", "sender_id", "external_id"),
    link("case_id", "cases"),
    link("sender_id", "users"),
)
analyses = Table(
    "case_analyses",
    metadata,
    identifier(),
    owner(),
    Column("team_id", sa.Uuid),
    sa.ForeignKeyConstraint(
        ["organization_id", "team_id"],
        ["teams.organization_id", "teams.id"],
        name="fk_analysis_scope",
        ondelete="CASCADE",
    ),
    Column("case_id", sa.Uuid, nullable=False),
    Column("revision", sa.Integer, nullable=False),
    Column("input_hash", sa.String(64), nullable=False),
    Column("result", sa.JSON, nullable=False),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    sa.UniqueConstraint("organization_id", "case_id", "revision"),
    sa.UniqueConstraint("organization_id", "case_id", "input_hash"),
    link("case_id", "cases"),
)
runs = Table(
    "graph_runs",
    metadata,
    identifier(),
    owner(),
    Column("case_id", sa.Uuid, nullable=False),
    Column("revision", sa.Integer, nullable=False),
    Column("thread_id", sa.Text, nullable=False, unique=True),
    Column("trace_id", sa.Uuid, nullable=False, default=uuid4),
    Column("graph_version", sa.Text, nullable=False),
    Column("status", sa.Text, nullable=False),
    Column("step_count", sa.Integer, nullable=False, server_default="0"),
    Column("step_limit", sa.Integer, nullable=False),
    Column("last_good_checkpoint", sa.Text),
    Column("next_node", sa.Text),
    Column("outcome", sa.Text),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "case_id", "revision"),
    sa.ForeignKeyConstraint(
        ["organization_id", "case_id", "revision"],
        ["case_analyses.organization_id", "case_analyses.case_id", "case_analyses.revision"],
        ondelete="CASCADE",
    ),
)
steps = Table(
    "step_events",
    metadata,
    identifier(),
    owner(),
    Column("run_id", sa.Uuid, nullable=False),
    Column("sequence", sa.Integer, nullable=False),
    Column("retry_step", sa.Integer),
    Column("node", sa.Text, nullable=False),
    Column("attempt", sa.Integer, nullable=False),
    Column("duration_ms", sa.Integer, nullable=False),
    Column("step_elapsed_ms", sa.Integer),
    Column("outcome", sa.Text, nullable=False),
    Column("checkpoint_id", sa.Text),
    Column("knowledge", sa.JSON),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    sa.UniqueConstraint("organization_id", "run_id", "sequence"),
    sa.UniqueConstraint("organization_id", "run_id", "retry_step", name="uq_step_retry"),
    link("run_id", "graph_runs"),
)
attachments = Table(
    "attachments",
    metadata,
    identifier(),
    owner(),
    Column("message_id", sa.Uuid, nullable=False),
    Column("position", sa.Integer, nullable=False),
    Column("filename", sa.Text, nullable=False),
    Column("media_type", sa.Text, nullable=False),
    Column("content", sa.LargeBinary, nullable=False),
    Column("sha256", sa.String(64), nullable=False),
    Column("parse_status", sa.Text, nullable=False),
    Column("pages", sa.Integer, nullable=False),
    Column("normalized", sa.Text, nullable=False),
    sa.UniqueConstraint("organization_id", "message_id", "position"),
    link("message_id", "messages"),
)
outbox = Table(
    "outbox",
    metadata,
    identifier(),
    owner(),
    Column("message_id", sa.Uuid),
    Column("action_id", sa.Uuid),
    Column(
        "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    Column(
        "publish_after", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    Column("lease_token", sa.Uuid),
    Column("lease_until", sa.DateTime(timezone=True)),
    Column("attempts", sa.Integer, nullable=False, server_default="0"),
    Column("outcome", sa.Text),
    Column("last_error", sa.Text),
    Column("kind", sa.Text, nullable=False),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    Column("published_at", sa.DateTime(timezone=True)),
    sa.UniqueConstraint("organization_id", "message_id", "kind"),
    sa.UniqueConstraint("organization_id", "action_id", name="uq_action_event"),
    sa.CheckConstraint(
        "(message_id IS NOT NULL AND action_id IS NULL AND kind IN ('analyze','manual_review')) OR (message_id IS NULL AND action_id IS NOT NULL AND kind = 'execute')",
        name="ck_event_subject",
    ),
    link("message_id", "messages"),
    link("action_id", "actions"),
)
sa.Index("ix_due_events", outbox.c.publish_after, postgresql_where=outbox.c.outcome.is_(None))
crm = Table(
    "crm_records",
    metadata,
    identifier(),
    owner(),
    Column("team_id", sa.Uuid, nullable=False),
    Column("kind", sa.Text, nullable=False),
    Column("reference", sa.Text, nullable=False),
    Column("summary", sa.Text, nullable=False),
    Column("sender_id", sa.Uuid),
    Column("subscription", sa.Text),
    Column("supplier_key", sa.Text),
    Column("invoice_number", sa.Text),
    Column("period", sa.Date),
    Column("amount", sa.Numeric(16, 2)),
    Column("currency", sa.String(3)),
    sa.UniqueConstraint("organization_id", "reference"),
    ForeignKeyConstraint(
        ["organization_id", "sender_id"],
        ["users.organization_id", "users.id"],
        name="fk_crm_sender",
    ),
    link("team_id", "teams"),
)
sa.Index(
    "uq_customer_profile",
    crm.c.organization_id,
    crm.c.sender_id,
    unique=True,
    postgresql_where=crm.c.kind == "customer",
)
sa.Index(
    "ix_crm_invoice", crm.c.organization_id, crm.c.supplier_key, crm.c.invoice_number, crm.c.period
)
drafts = Table(
    "action_drafts",
    metadata,
    identifier(),
    owner(),
    Column("run_id", sa.Uuid, nullable=False),
    Column("team_id", sa.Uuid, nullable=False),
    Column("prepared_by", sa.Uuid, nullable=False),
    Column("payload_hash", sa.String(64), nullable=False),
    Column("data", sa.JSON, nullable=False),
    Column("invoice_key", sa.String(64)),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    sa.UniqueConstraint("organization_id", "run_id"),
    sa.UniqueConstraint("organization_id", "id", name="uq_draft_org_id"),
    link("run_id", "graph_runs"),
    link("team_id", "teams"),
    link("prepared_by", "users"),
)
sa.Index("ix_draft_invoice", drafts.c.organization_id, drafts.c.invoice_key)

approvals = Table(
    "approvals",
    metadata,
    identifier(),
    owner(),
    Column("proposal_id", sa.Uuid, nullable=False),
    Column("case_id", sa.Uuid, nullable=False),
    Column("team_id", sa.Uuid, nullable=False),
    Column("sender_id", sa.Uuid, nullable=False),
    Column("revision", sa.Integer, nullable=False),
    Column("thread_id", sa.Text, nullable=False, unique=True),
    Column("payload_hash", sa.String(64), nullable=False),
    Column("action_kind", sa.Text, nullable=False),
    Column("status", sa.Text, nullable=False),
    Column("submitted_by", sa.Uuid, nullable=False),
    Column("decided_by", sa.Uuid),
    Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
    Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    Column("decided_at", sa.DateTime(timezone=True)),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "proposal_id"),
    sa.UniqueConstraint("organization_id", "case_id", "revision"),
    sa.ForeignKeyConstraint(
        ["organization_id", "proposal_id"],
        ["action_drafts.organization_id", "action_drafts.id"],
        ondelete="CASCADE",
        name="fk_approval_draft",
    ),
    link("case_id", "cases"),
    link("team_id", "teams"),
    link("sender_id", "users"),
    link("submitted_by", "users"),
    link("decided_by", "users"),
)
sa.Index(
    "ix_pending_deadline", approvals.c.expires_at, postgresql_where=approvals.c.status == "pending"
)
approval_events = Table(
    "approval_events",
    metadata,
    identifier(),
    owner(),
    Column("approval_id", sa.Uuid, nullable=False),
    Column("actor_id", sa.Uuid),
    Column("kind", sa.Text, nullable=False),
    Column("reason", sa.Text),
    Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.clock_timestamp(),
    ),
    link("approval_id", "approvals"),
    link("actor_id", "users"),
)

actions = Table(
    "actions",
    metadata,
    identifier(),
    owner(),
    Column("proposal_id", sa.Uuid, nullable=False),
    Column("revision", sa.Integer, nullable=False),
    Column("action_kind", sa.Text, nullable=False),
    Column("target_id", sa.Uuid, nullable=False),
    Column("approved_by", sa.Uuid, nullable=False),
    Column("payload_hash", sa.String(64), nullable=False),
    Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    Column("state", sa.Text, nullable=False, server_default="queued"),
    Column("external_id", sa.Text),
    Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint(
        "organization_id",
        "proposal_id",
        "revision",
        "action_kind",
        "target_id",
        name="uq_business_action",
    ),
    link("proposal_id", "action_drafts"),
    link("target_id", "teams"),
    link("approved_by", "users"),
)

kb_articles = Table(
    "kb_articles",
    metadata,
    identifier(),
    owner(),
    Column("code", sa.Text, nullable=False),
    Column("product", sa.Text, nullable=False),
    Column("release", sa.Text, nullable=False),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "code"),
)
article_versions = Table(
    "article_versions",
    metadata,
    identifier(),
    owner(),
    Column("article_id", sa.Uuid, nullable=False),
    Column("edition", sa.Integer, nullable=False),
    Column("title", sa.Text, nullable=False),
    Column("audience", sa.Text, nullable=False),
    Column("status", sa.Text, nullable=False),
    sa.CheckConstraint("edition > 0"),
    sa.CheckConstraint("audience IN ('customer', 'internal')"),
    sa.CheckConstraint("status IN ('published', 'archived', 'draft')"),
    sa.UniqueConstraint("organization_id", "id"),
    sa.UniqueConstraint("organization_id", "article_id", "edition"),
    link("article_id", "kb_articles"),
)
chunks = Table(
    "chunks",
    metadata,
    identifier(),
    owner(),
    Column("version_id", sa.Uuid, nullable=False),
    Column("position", sa.Integer, nullable=False),
    Column("keywords", sa.Text, nullable=False),
    Column("body", sa.Text, nullable=False),
    Column(
        "vector",
        TSVECTOR,
        sa.Computed("to_tsvector('russian'::regconfig, keywords || ' ' || body)"),
        nullable=False,
    ),
    sa.UniqueConstraint("organization_id", "version_id", "position"),
    link("version_id", "article_versions"),
)
mailbox = Table(
    "mailbox",
    metadata,
    identifier(),
    owner(),
    Column("team_id", sa.Uuid, nullable=False),
    Column("recipient", sa.Text, nullable=False),
    Column("subject", sa.Text, nullable=False),
    Column("body", sa.Text, nullable=False),
    Column("is_read", sa.Boolean, nullable=False, server_default=sa.false()),
    link("team_id", "teams"),
)
