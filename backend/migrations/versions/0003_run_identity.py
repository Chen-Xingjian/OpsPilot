"""Keep each run bound to its originating session and request identity."""

from alembic import op

revision = "0003_run_identity"
down_revision = "0002_workflow"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION preserve_run_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF ROW(NEW.id, NEW.org_id, NEW.user_id, NEW.session_id, NEW.workflow,
                   NEW.request_key, NEW.input_hash, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.org_id, OLD.user_id, OLD.session_id, OLD.workflow,
                   OLD.request_key, OLD.input_hash, OLD.created_at) THEN
                RAISE EXCEPTION 'Run identity is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER immutable_run_identity BEFORE UPDATE ON agent_runs
        FOR EACH ROW EXECUTE FUNCTION preserve_run_identity();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER immutable_run_identity ON agent_runs")
    op.execute("DROP FUNCTION preserve_run_identity()")
