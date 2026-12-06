"""Expand with durable work and confirmed-effect relationships."""

from pathlib import Path

from alembic import op

revision = "0002_workflow"
down_revision = "0001_business"
branch_labels = None
depends_on = None
ROOT = Path(__file__).resolve().parents[1]


def upgrade() -> None:
    op.execute((ROOT / "sql/0002_workflow.sql").read_text())
    op.execute((ROOT / "sql/0002_effect_integrity.sql").read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION preserve_effect_binding() CASCADE")
    op.execute("DROP FUNCTION enforce_effect_integrity() CASCADE")
    op.execute("DROP TABLE jobs")
    op.execute("DROP TABLE action_results")
    op.execute("DROP TABLE tickets")
    op.execute("DROP TABLE resume_intents")
    op.execute("DROP TABLE audit_events")
    op.execute("DROP TABLE run_events")
    op.execute("DROP TABLE confirmations")
    op.execute("DROP TABLE checkpoints")
    op.execute("DROP TABLE agent_runs")
    op.execute("DROP TABLE sessions")
