import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("step_events", sa.Column("retry_step", sa.Integer))
    op.create_unique_constraint(
        "uq_step_retry", "step_events", ["organization_id", "run_id", "retry_step"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_step_retry", "step_events", type_="unique")
    op.drop_column("step_events", "retry_step")
