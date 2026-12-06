"""Persist immutable exact drafts independently from queued confirmation intents."""

from alembic import op

revision = "0008_confirmed_tickets"
down_revision = "0007_durable_agent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE ticket_drafts (
 id VARCHAR(64) PRIMARY KEY,
 org_id VARCHAR(64) NOT NULL,
 user_id VARCHAR(64) NOT NULL,
 run_id VARCHAR(64) NOT NULL,
 confirmation_id VARCHAR(64) NOT NULL,
 CONSTRAINT uq_ticket_drafts_confirmation_id UNIQUE(confirmation_id),
 payload_hash VARCHAR(64) NOT NULL,
 payload JSONB NOT NULL,
 evidence JSONB NOT NULL,
 created_at TIMESTAMPTZ NOT NULL,
 superseded_at TIMESTAMPTZ,
 CONSTRAINT fk_ticket_drafts_confirmation_scope FOREIGN KEY
 (confirmation_id,org_id,user_id,run_id)
 REFERENCES confirmations(id,org_id,user_id,run_id),
 CONSTRAINT ck_ticket_drafts_hash CHECK(payload_hash ~ '^[0-9a-f]{64}$'),
 CONSTRAINT ck_ticket_drafts_time CHECK(superseded_at >= created_at)
);
CREATE UNIQUE INDEX uq_ticket_drafts_current_run
 ON ticket_drafts(run_id) WHERE superseded_at IS NULL;
CREATE FUNCTION preserve_ticket_draft() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.id,NEW.org_id,NEW.user_id,NEW.run_id,NEW.confirmation_id,
        NEW.payload_hash,NEW.payload,NEW.evidence,NEW.created_at)
 IS DISTINCT FROM ROW(OLD.id,OLD.org_id,OLD.user_id,OLD.run_id,OLD.confirmation_id,
        OLD.payload_hash,OLD.payload,OLD.evidence,OLD.created_at)
 OR (OLD.superseded_at IS NOT NULL AND
     NEW.superseded_at IS DISTINCT FROM OLD.superseded_at) THEN
   RAISE EXCEPTION 'Ticket draft is immutable' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER immutable_ticket_draft BEFORE UPDATE ON ticket_drafts
 FOR EACH ROW EXECUTE FUNCTION preserve_ticket_draft();
""")


def downgrade() -> None:
    op.execute("DROP TABLE ticket_drafts")
    op.execute("DROP FUNCTION preserve_ticket_draft()")
