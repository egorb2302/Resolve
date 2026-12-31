from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""UPDATE case_analyses a SET team_id=c.team_id
        FROM cases c JOIN teams t ON t.organization_id=c.organization_id AND t.id=c.team_id
        WHERE a.team_id IS NULL AND a.organization_id=c.organization_id AND a.case_id=c.id
          AND a.result->>'route'=t.name
          AND NOT EXISTS (SELECT 1 FROM case_analyses newer
              WHERE newer.organization_id=a.organization_id AND newer.case_id=a.case_id
                AND newer.revision>a.revision)""")


def downgrade() -> None:
    pass
