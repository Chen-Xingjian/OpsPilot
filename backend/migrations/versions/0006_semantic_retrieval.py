"""Separate 384-dimensional semantic vectors; preserve the lexical baseline."""

from alembic import op

revision = "0006_semantic_retrieval"
down_revision = "0005_policy_retrieval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """

CREATE TABLE semantic_indexes (
        id VARCHAR(64) NOT NULL,
        base_index_id VARCHAR(64) NOT NULL,
        config_sha256 VARCHAR(64) NOT NULL,
        embedding_model VARCHAR(192) NOT NULL,
        dimensions INTEGER NOT NULL,
        source_manifest_sha256 VARCHAR(64) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        CONSTRAINT pk_semantic_indexes PRIMARY KEY (id),
        CONSTRAINT fk_semantic_indexes_base_index_id_retrieval_indexes FOREIGN
        KEY(base_index_id) REFERENCES retrieval_indexes (id),
        CONSTRAINT uq_semantic_indexes_id_base_index_id UNIQUE (id, base_index_id),
        CONSTRAINT ck_semantic_indexes_dimensions CHECK (dimensions = 384),
        CONSTRAINT ck_semantic_indexes_model CHECK (length(embedding_model)>0),
        CONSTRAINT ck_semantic_indexes_digests CHECK (config_sha256 ~ '^[0-9a-f]{64}$'
        AND source_manifest_sha256 ~ '^[0-9a-f]{64}$')
)

;

CREATE TABLE semantic_vectors (
        index_id VARCHAR(64) NOT NULL,
        base_index_id VARCHAR(64) NOT NULL,
        document_id VARCHAR(64) NOT NULL,
        version INTEGER NOT NULL,
        ordinal INTEGER NOT NULL,
        content_sha256 VARCHAR(64) NOT NULL,
        embedding vector(384) NOT NULL,
        CONSTRAINT pk_semantic_vectors PRIMARY KEY (index_id, document_id, version,
        ordinal),
        CONSTRAINT fk_semantic_vectors_index_id_base_index_id_semantic_indexes FOREIGN
        KEY(index_id, base_index_id) REFERENCES semantic_indexes (id, base_index_id),
        CONSTRAINT fk_semantic_vectors_base_index_id_document_id_version_o_541e
        FOREIGN KEY(base_index_id, document_id, version, ordinal) REFERENCES
        policy_chunks (index_id, document_id, version, ordinal),
        CONSTRAINT ck_semantic_vectors_digest CHECK (content_sha256 ~
        '^[0-9a-f]{64}$'),
        CONSTRAINT ck_semantic_vectors_nonzero_embedding CHECK
        (vector_norm(embedding)>0)
)

;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE semantic_vectors")
    op.execute("DROP TABLE semantic_indexes")
