import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from resolve import kb_seed_v1

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kb_articles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("product", sa.Text(), nullable=False),
        sa.Column("release", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "code"),
        sa.UniqueConstraint("organization_id", "id"),
    )
    op.create_table(
        "article_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("article_id", sa.Uuid(), nullable=False),
        sa.Column("edition", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("audience", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.CheckConstraint("audience IN ('customer', 'internal')"),
        sa.CheckConstraint("status IN ('published', 'archived', 'draft')"),
        sa.CheckConstraint("edition > 0"),
        sa.ForeignKeyConstraint(
            ["organization_id", "article_id"],
            ["kb_articles.organization_id", "kb_articles.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "article_id", "edition"),
        sa.UniqueConstraint("organization_id", "id"),
    )
    op.create_table(
        "chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("keywords", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('russian'::regconfig, keywords || ' ' || body)",
            ),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "version_id"],
            ["article_versions.organization_id", "article_versions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "version_id", "position"),
    )
    op.add_column("step_events", sa.Column("knowledge", sa.JSON(), nullable=True))
    op.add_column(
        "cases", sa.Column("knowledge_revision", sa.Integer(), nullable=False, server_default="0")
    )
    conn = op.get_bind()
    for org in conn.scalars(sa.text("SELECT id FROM organizations")):
        kb_seed_v1.seed(conn, org)


def downgrade() -> None:
    op.drop_column("cases", "knowledge_revision")
    op.drop_column("step_events", "knowledge")
    op.drop_table("chunks")
    op.drop_table("article_versions")
    op.drop_table("kb_articles")
