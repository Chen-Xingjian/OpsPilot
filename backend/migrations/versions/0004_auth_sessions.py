"""Expand existing sessions and add short-lived, one-use login attempts."""

from alembic import op

revision = "0004_auth_sessions"
down_revision = "0003_run_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE sessions ADD COLUMN csrf_hash varchar(64);
        ALTER TABLE sessions ADD CONSTRAINT ck_sessions_csrf_hash
          CHECK (csrf_hash IS NULL OR csrf_hash ~ '^[0-9a-f]{64}$');
        CREATE TABLE login_attempts (
          state_hash varchar(64) CONSTRAINT pk_login_attempts PRIMARY KEY,
          binding_hash varchar(64) NOT NULL,
          nonce_hash varchar(64) NOT NULL,
          verifier varchar(128) NOT NULL,
          created_at timestamptz NOT NULL,
          expires_at timestamptz NOT NULL,
          CONSTRAINT ck_login_attempts_hashes CHECK (
            state_hash ~ '^[0-9a-f]{64}$' AND binding_hash ~ '^[0-9a-f]{64}$'
            AND nonce_hash ~ '^[0-9a-f]{64}$'),
          CONSTRAINT ck_login_attempts_verifier
            CHECK (verifier ~ '^[A-Za-z0-9._~-]{43,128}$'),
          CONSTRAINT ck_login_attempts_time CHECK (
            expires_at > created_at
            AND expires_at <= created_at + interval '5 minutes')
        );
        """
    )


def downgrade() -> None:
    # Existing sessions and business rows remain; pending login attempts are lost.
    op.execute("DROP TABLE login_attempts")
    op.execute("ALTER TABLE sessions DROP CONSTRAINT ck_sessions_csrf_hash")
    op.execute("ALTER TABLE sessions DROP COLUMN csrf_hash")
