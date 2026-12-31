import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE clarifications (
        id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        case_id uuid NOT NULL, actor_id uuid NOT NULL, revision integer NOT NULL,
        body text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(), closed_at timestamptz,
        FOREIGN KEY(organization_id,case_id) REFERENCES cases(organization_id,id) ON DELETE CASCADE,
        FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id) ON DELETE CASCADE
    )""")
    op.execute(
        "CREATE UNIQUE INDEX uq_open_question ON clarifications(case_id) WHERE closed_at IS NULL"
    )
    op.execute("""CREATE TABLE desk_events (
        id bigserial PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        case_id uuid NOT NULL, FOREIGN KEY(organization_id,case_id) REFERENCES cases(organization_id,id) ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX ix_desk_cursor ON desk_events(organization_id,id)")
    op.execute("""CREATE FUNCTION desk_changed() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtextextended(NEW.organization_id::text, 9010));
        INSERT INTO public.desk_events(organization_id, case_id)
        VALUES (NEW.organization_id, CASE WHEN TG_TABLE_NAME='cases' THEN NEW.id ELSE (to_jsonb(NEW)->>'case_id')::uuid END);
        RETURN NEW;
    END $$""")
    for table in ("cases", "case_analyses", "clarifications", "approvals", "messages"):
        op.execute(
            f"CREATE TRIGGER notify_desk AFTER INSERT OR UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION desk_changed()"
        )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM clarifications)")):
        raise RuntimeError("Cannot discard clarification history")
    for table in ("cases", "case_analyses", "clarifications", "approvals", "messages"):
        op.execute(f"DROP TRIGGER notify_desk ON {table}")
    op.execute("DROP FUNCTION desk_changed()")
    op.drop_table("desk_events")
    op.drop_table("clarifications")
