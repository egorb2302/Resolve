import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_draft_org_id", "action_drafts", ["organization_id", "id"])
    op.create_table(
        "actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("action_kind", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.Text(), server_default="queued", nullable=False),
        sa.Column("external_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "approved_by"],
            ["users.organization_id", "users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "proposal_id"],
            ["action_drafts.organization_id", "action_drafts.id"],
            ondelete="CASCADE",
            name="fk_action_draft",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "target_id"],
            ["teams.organization_id", "teams.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "id"),
        sa.UniqueConstraint(
            "organization_id",
            "proposal_id",
            "revision",
            "action_kind",
            "target_id",
            name="uq_business_action",
        ),
    )
    op.add_column("outbox", sa.Column("action_id", sa.Uuid(), nullable=True))
    op.add_column(
        "outbox",
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "outbox",
        sa.Column(
            "publish_after",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column("outbox", sa.Column("lease_token", sa.Uuid(), nullable=True))
    op.add_column("outbox", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outbox", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("outbox", sa.Column("outcome", sa.Text(), nullable=True))
    op.add_column("outbox", sa.Column("last_error", sa.Text(), nullable=True))
    op.alter_column("outbox", "message_id", existing_type=sa.UUID(), nullable=True)
    op.create_index(
        "ix_due_events",
        "outbox",
        ["publish_after"],
        unique=False,
        postgresql_where=sa.text("outcome IS NULL"),
    )
    op.create_unique_constraint("uq_action_event", "outbox", ["organization_id", "action_id"])
    op.create_foreign_key(
        "fk_event_action",
        "outbox",
        "actions",
        ["organization_id", "action_id"],
        ["organization_id", "id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_event_subject",
        "outbox",
        "(message_id IS NOT NULL AND action_id IS NULL AND kind IN ('analyze','manual_review')) OR (message_id IS NULL AND action_id IS NOT NULL AND kind = 'execute')",
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM actions)")):
        raise RuntimeError("Cannot discard an existing action journal")
    op.drop_constraint("ck_event_subject", "outbox", type_="check")
    op.drop_constraint("fk_event_action", "outbox", type_="foreignkey")
    op.drop_constraint("uq_action_event", "outbox", type_="unique")
    op.drop_index("ix_due_events", table_name="outbox", postgresql_where=sa.text("outcome IS NULL"))
    op.alter_column("outbox", "message_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("outbox", "last_error")
    op.drop_column("outbox", "outcome")
    op.drop_column("outbox", "attempts")
    op.drop_column("outbox", "lease_until")
    op.drop_column("outbox", "lease_token")
    op.drop_column("outbox", "publish_after")
    op.drop_column("outbox", "available_at")
    op.drop_column("outbox", "action_id")
    op.drop_table("actions")
    op.drop_constraint("uq_draft_org_id", "action_drafts", type_="unique")
