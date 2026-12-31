import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("case_analyses", sa.Column("team_id", sa.Uuid(), nullable=True))
    op.execute("""UPDATE case_analyses a SET team_id=d.team_id
        FROM graph_runs r JOIN action_drafts d ON d.run_id=r.id AND d.organization_id=r.organization_id
        WHERE a.organization_id=r.organization_id AND a.case_id=r.case_id AND a.revision=r.revision""")
    op.create_foreign_key(
        "fk_analysis_scope",
        "case_analyses",
        "teams",
        ["organization_id", "team_id"],
        ["organization_id", "id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_analysis_scope", "case_analyses", type_="foreignkey")
    op.drop_column("case_analyses", "team_id")
