"""Versioned policy chunks and a bounded pgvector retrieval baseline."""

from alembic import op

revision = "0005_policy_retrieval"
down_revision = "0004_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector VERSION '0.8.7'")
    op.execute(
        """
        DO $$ BEGIN
          IF (SELECT extversion FROM pg_extension WHERE extname='vector') <> '0.8.7'
          THEN RAISE EXCEPTION 'The retrieval baseline requires pgvector 0.8.7';
          END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TABLE retrieval_indexes (
          id varchar(64) CONSTRAINT pk_retrieval_indexes PRIMARY KEY,
          config_sha256 varchar(64) NOT NULL,
          embedding_model varchar(80) NOT NULL,
          dimensions integer NOT NULL,
          chunker_version varchar(80) NOT NULL,
          source_manifest_sha256 varchar(64) NOT NULL,
          created_at timestamptz NOT NULL,
          CONSTRAINT ck_retrieval_indexes_digests CHECK (
            config_sha256 ~ '^[0-9a-f]{64}$'
            AND source_manifest_sha256 ~ '^[0-9a-f]{64}$'),
          CONSTRAINT ck_retrieval_indexes_dimensions CHECK (dimensions = 256),
          CONSTRAINT ck_retrieval_indexes_versions CHECK (
            length(embedding_model)>0 AND length(chunker_version)>0)
        );
        CREATE TABLE policy_chunks (
          index_id varchar(64) NOT NULL,
          document_id varchar(64) NOT NULL,
          version integer NOT NULL,
          ordinal integer NOT NULL,
          content text NOT NULL,
          content_sha256 varchar(64) NOT NULL,
          source_sha256 varchar(71) NOT NULL,
          citation_location varchar(512) NOT NULL,
          source_start_line integer NOT NULL,
          source_end_line integer NOT NULL,
          embedding vector(256) NOT NULL,
          CONSTRAINT pk_policy_chunks
            PRIMARY KEY (index_id,document_id,version,ordinal),
          CONSTRAINT fk_policy_chunks_index_id_retrieval_indexes
            FOREIGN KEY (index_id) REFERENCES retrieval_indexes (id),
          CONSTRAINT fk_policy_chunks_document_id_version_policy_versions
            FOREIGN KEY (document_id,version)
            REFERENCES policy_versions (document_id,version),
          CONSTRAINT ck_policy_chunks_position CHECK (version>0 AND ordinal>=0),
          CONSTRAINT ck_policy_chunks_content CHECK (
            length(content)>0 AND length(content)<=8000),
          CONSTRAINT ck_policy_chunks_digests CHECK (
            content_sha256 ~ '^[0-9a-f]{64}$'
            AND source_sha256 ~ '^sha256:[0-9a-f]{64}$'),
          CONSTRAINT ck_policy_chunks_citation CHECK (
            length(citation_location)>0 AND source_start_line>0
            AND source_end_line>=source_start_line),
          CONSTRAINT ck_policy_chunks_nonzero_embedding CHECK (vector_norm(embedding)>0)
        );
        CREATE INDEX ix_policy_chunks_embedding_hnsw
          ON policy_chunks USING hnsw (embedding vector_cosine_ops)
          WITH (m=16,ef_construction=64);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE policy_chunks")
    op.execute("DROP TABLE retrieval_indexes")
    # Retain a potentially shared extension; no other feature's vectors are dropped.
