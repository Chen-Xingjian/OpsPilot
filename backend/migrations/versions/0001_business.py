"""Scoped synthetic business foundation."""

from pathlib import Path

from alembic import op

revision = "0001_business"
down_revision = None
branch_labels = None
depends_on = None
ROOT = Path(__file__).resolve().parents[1]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute((ROOT / "sql/0001_business.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE historical_tickets")
    op.execute("DROP TABLE policy_versions")
    op.execute("DROP TABLE orders")
    op.execute("DROP TABLE customers")
    op.execute("DROP TABLE memberships")
    op.execute("DROP TABLE users")
    op.execute("DROP TABLE organizations")
    op.execute("DROP TABLE fixture_imports")
