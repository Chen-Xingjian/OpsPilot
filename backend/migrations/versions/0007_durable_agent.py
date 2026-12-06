"""Add versioned run-local execution state; preserve all existing contracts."""

from alembic import op

revision = "0007_durable_agent"
down_revision = "0006_semantic_retrieval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE agent_runtime (
    run_id VARCHAR(64) NOT NULL,
    org_id VARCHAR(64) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    graph_version VARCHAR(80) NOT NULL,
    state_version INTEGER NOT NULL,
    skill_version VARCHAR(80) NOT NULL,
    next_phase VARCHAR(32) NOT NULL,
    request JSONB NOT NULL,
    context JSONB NOT NULL,
    context_created_at TIMESTAMP WITH TIME ZONE,
    deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    steps_used INTEGER DEFAULT 0 NOT NULL,
    context_units_used INTEGER DEFAULT 0 NOT NULL,
    model_tokens_used INTEGER DEFAULT 0 NOT NULL,
    failure_code VARCHAR(64),
    reservation_epoch BIGINT,
    CONSTRAINT pk_agent_runtime PRIMARY KEY(run_id),
    CONSTRAINT fk_agent_runtime_run_id_org_id_user_id_agent_runs
      FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs(id, org_id, user_id),
    CONSTRAINT ck_agent_runtime_version CHECK(state_version>0),
    CONSTRAINT ck_agent_runtime_budgets CHECK(steps_used>=0 AND
      context_units_used>=0 AND model_tokens_used=0),
    CONSTRAINT ck_agent_runtime_phase CHECK(next_phase IN
      ('route','retrieve','tool','confirmation','completed','failed','cancelled'))
)
""")
    op.execute(
        "CREATE INDEX ix_jobs_status_lease_until_created_at "
        "ON jobs(status,lease_until,created_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_jobs_status_lease_until_created_at")
    op.execute("DROP TABLE agent_runtime")
