import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "action_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("prepared_by", sa.Uuid(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("invoice_key", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "prepared_by"],
            ["users.organization_id", "users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "run_id"],
            ["graph_runs.organization_id", "graph_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "team_id"],
            ["teams.organization_id", "teams.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "run_id"),
    )
    op.create_index(
        "ix_draft_invoice", "action_drafts", ["organization_id", "invoice_key"], unique=False
    )
    op.add_column("crm_records", sa.Column("sender_id", sa.Uuid(), nullable=True))
    op.add_column("crm_records", sa.Column("subscription", sa.Text(), nullable=True))
    op.add_column("crm_records", sa.Column("supplier_key", sa.Text(), nullable=True))
    op.add_column("crm_records", sa.Column("invoice_number", sa.Text(), nullable=True))
    op.add_column("crm_records", sa.Column("period", sa.Date(), nullable=True))
    op.create_index(
        "ix_crm_invoice",
        "crm_records",
        ["organization_id", "supplier_key", "invoice_number", "period"],
        unique=False,
    )
    op.create_index(
        "uq_customer_profile",
        "crm_records",
        ["organization_id", "sender_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'customer'"),
    )
    op.create_foreign_key(
        "fk_crm_sender",
        "crm_records",
        "users",
        ["organization_id", "sender_id"],
        ["organization_id", "id"],
    )
    op.execute("""UPDATE crm_records AS c
        SET sender_id=s.sender_id, subscription='Демо Плюс', summary='Лев · карточка клиента'
        FROM cases AS s JOIN memberships AS m ON m.user_id=s.sender_id AND m.organization_id=s.organization_id
        JOIN messages AS msg ON msg.case_id=s.id AND msg.organization_id=s.organization_id
            AND msg.sender_id=s.sender_id AND msg.external_id=s.id AND msg.channel='fixture'
        WHERE c.organization_id=s.organization_id AND m.role='sender' AND s.number='R-102'
        AND c.kind='customer' AND c.reference='C-037' AND c.summary='Лев · тестовая подписка'""")
    op.execute("""UPDATE crm_records SET supplier_key='маяк', invoice_number='48', period=DATE '2026-02-01'
        WHERE kind='invoice' AND reference='I-048' AND summary='Маяк · № 48 · февраль 2026'""")


def downgrade() -> None:
    op.execute("""UPDATE crm_records SET summary='Лев · тестовая подписка'
        WHERE kind='customer' AND reference='C-037' AND summary='Лев · карточка клиента'""")
    op.drop_constraint("fk_crm_sender", "crm_records", type_="foreignkey")
    op.drop_index(
        "uq_customer_profile",
        table_name="crm_records",
        postgresql_where=sa.text("kind = 'customer'"),
    )
    op.drop_index("ix_crm_invoice", table_name="crm_records")
    op.drop_column("crm_records", "period")
    op.drop_column("crm_records", "invoice_number")
    op.drop_column("crm_records", "supplier_key")
    op.drop_column("crm_records", "subscription")
    op.drop_column("crm_records", "sender_id")
    op.drop_index("ix_draft_invoice", table_name="action_drafts")
    op.drop_table("action_drafts")
