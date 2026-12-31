import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("sender_id", sa.Uuid(), nullable=False),
        sa.Column("target_case_id", sa.Uuid(), nullable=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
        sa.Column("receipt", sa.JSON(), nullable=True),
        sa.CheckConstraint("(receipt is null) = (payload_hash is null)", name="receipt_complete"),
        sa.ForeignKeyConstraint(
            ["organization_id", "sender_id"],
            ["users.organization_id", "users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "target_case_id"],
            ["cases.organization_id", "cases.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("sender_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Uuid(), nullable=False),
        sa.Column("original", sa.Text(), nullable=False),
        sa.Column("normalized", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "case_id"],
            ["cases.organization_id", "cases.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "sender_id"],
            ["users.organization_id", "users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "channel", "sender_id", "external_id"),
        sa.UniqueConstraint("organization_id", "id"),
    )
    op.create_table(
        "attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("parse_status", sa.Text(), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("normalized", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "message_id"],
            ["messages.organization_id", "messages.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "message_id", "position"),
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id", "message_id"],
            ["messages.organization_id", "messages.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "message_id", "kind"),
    )
    op.add_column(
        "cases",
        sa.Column(
            "possible_duplicate", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.alter_column("cases", "team_id", existing_type=sa.UUID(), nullable=True)
    op.add_column(
        "memberships",
        sa.Column("triage", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute("""
        UPDATE memberships AS m SET triage = true
        WHERE m.role = 'operator' AND (
            SELECT count(*) FROM queue_grants g
            WHERE g.organization_id = m.organization_id AND g.user_id = m.user_id
        ) = 3
    """)
    op.execute("""
        INSERT INTO messages (id, organization_id, case_id, sender_id, channel, external_id,
                             original, normalized, sha256)
        SELECT gen_random_uuid(), organization_id, id, sender_id, 'fixture', id,
               original, original, encode(sha256(convert_to(original,'UTF8')), 'hex')
        FROM cases
    """)
    op.execute("""
        CREATE FUNCTION protect_original() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'Immutable intake source';
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER freeze_message BEFORE UPDATE OR DELETE ON messages FOR EACH ROW EXECUTE FUNCTION protect_original()"
    )
    op.execute(
        "CREATE TRIGGER freeze_attachment BEFORE UPDATE OR DELETE ON attachments FOR EACH ROW EXECUTE FUNCTION protect_original()"
    )
    op.execute(
        "CREATE TRIGGER freeze_case BEFORE UPDATE OF original ON cases FOR EACH ROW EXECUTE FUNCTION protect_original()"
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("select exists(select 1 from messages where channel != 'fixture')")
    ):
        raise RuntimeError("Cannot downgrade while intake data exists")
    op.execute("DROP TRIGGER freeze_case ON cases")
    op.drop_column("memberships", "triage")
    op.alter_column("cases", "team_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("cases", "possible_duplicate")
    op.drop_table("outbox")
    op.drop_table("attachments")
    op.drop_table("messages")
    op.drop_table("intake_attempts")
    op.execute("DROP FUNCTION protect_original()")
