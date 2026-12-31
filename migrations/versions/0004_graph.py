import sqlalchemy as sa
from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "graph_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.Uuid(), nullable=False),
        sa.Column("graph_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("step_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("step_limit", sa.Integer(), nullable=False),
        sa.Column("last_good_checkpoint", sa.Text(), nullable=True),
        sa.Column("next_node", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "case_id", "revision"],
            ["case_analyses.organization_id", "case_analyses.case_id", "case_analyses.revision"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "case_id", "revision"),
        sa.UniqueConstraint("organization_id", "id"),
        sa.UniqueConstraint("thread_id"),
    )
    op.create_table(
        "step_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("node", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("checkpoint_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "run_id"],
            ["graph_runs.organization_id", "graph_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "run_id", "sequence"),
    )
    conn = op.get_bind()
    op.execute("CREATE SCHEMA resolve_graph")
    op.execute("SET LOCAL search_path TO resolve_graph")
    for version, statement in enumerate(PostgresSaver.MIGRATIONS[:10]):
        conn.exec_driver_sql(statement.replace("INDEX CONCURRENTLY", "INDEX"))
        conn.execute(
            sa.text("INSERT INTO checkpoint_migrations (v) VALUES (:version)"), {"version": version}
        )
    for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ADD FOREIGN KEY (thread_id) REFERENCES public.graph_runs(thread_id) ON DELETE CASCADE"
        )
    op.execute("SET LOCAL search_path TO public")


def downgrade() -> None:
    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations"):
        op.drop_table(table, schema="resolve_graph")
    op.execute("DROP SCHEMA resolve_graph")
    op.drop_table("step_events")
    op.drop_table("graph_runs")
