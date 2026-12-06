"""PostgreSQL relational contracts; runtime authorization remains service-owned."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.types import UserDefinedType


class PgVector(UserDefinedType[str]):
    """Fixed-dimensional pgvector storage; callers bind a validated vector literal."""

    cache_ok = True

    def __init__(self, dimensions: int = 256) -> None:
        if type(dimensions) is not int or dimensions not in {256, 384}:
            raise ValueError(
                "Only versioned 256- and 384-dimensional storage is supported"
            )
        self.dimensions = dimensions

    def get_col_spec(self, **kwargs: Any) -> str:
        return f"vector({self.dimensions})"


# Reflection keeps migration comparisons meaningful without a numerical dependency.
ischema_names["vector"] = PgVector

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)


def identifier(
    name: str, *, primary: bool = False, nullable: bool = False
) -> Column[str]:
    return Column(name, String(64), primary_key=primary, nullable=nullable)


def timestamp(name: str, *, nullable: bool = False) -> Column[datetime]:
    return Column(name, DateTime(timezone=True), nullable=nullable)


def scope() -> list[Column[str]]:
    return [identifier("org_id"), identifier("user_id")]


def fk(columns: list[str], target: str, keys: list[str]) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(columns, [f"{target}.{key}" for key in keys])


def check(expression: str, name: str) -> CheckConstraint:
    return CheckConstraint(expression, name=name)


imports = Table(
    "fixture_imports",
    metadata,
    identifier("id", primary=True),
    Column("dataset_version", String(80), nullable=False),
    Column("manifest_sha256", String(64), nullable=False, unique=True),
    timestamp("imported_at"),
    timestamp("as_of"),
    check("manifest_sha256 ~ '^[0-9a-f]{64}$'", "digest"),
)
organizations = Table("organizations", metadata, identifier("id", primary=True))
users = Table(
    "users",
    metadata,
    identifier("id", primary=True),
    Column("identity_subject", String(256), nullable=True, unique=True),
)
memberships = Table(
    "memberships",
    metadata,
    identifier("org_id", primary=True),
    identifier("user_id", primary=True),
    Column("role", String(16), nullable=False),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    fk(["org_id"], "organizations", ["id"]),
    fk(["user_id"], "users", ["id"]),
    check("role IN ('service','analyst','admin')", "role"),
    check("version > 0", "version"),
)
customers = Table(
    "customers",
    metadata,
    identifier("id", primary=True),
    identifier("org_id"),
    fk(["org_id"], "organizations", ["id"]),
    UniqueConstraint("id", "org_id"),
)
orders = Table(
    "orders",
    metadata,
    identifier("id", primary=True),
    identifier("org_id"),
    identifier("owner_user_id"),
    identifier("customer_id"),
    identifier("source_import_id"),
    Column("status", String(16), nullable=False),
    Column("region", String(2), nullable=False),
    Column("currency", String(3), nullable=False),
    Column("amount", Numeric(12, 2), nullable=False),
    timestamp("created_at"),
    timestamp("promised_at"),
    timestamp("delivered_at", nullable=True),
    timestamp("cancelled_at", nullable=True),
    fk(["org_id", "owner_user_id"], "memberships", ["org_id", "user_id"]),
    fk(["customer_id", "org_id"], "customers", ["id", "org_id"]),
    fk(["source_import_id"], "fixture_imports", ["id"]),
    UniqueConstraint("id", "org_id", "owner_user_id"),
    check("status IN ('pending','shipped','delivered','cancelled')", "status"),
    check(
        "(region='SG' AND currency='SGD') OR (region='MY' AND currency='MYR')",
        "currency",
    ),
    check("amount >= 0 AND amount < 100000", "amount"),
    check("promised_at >= created_at", "promise"),
    check("(status='delivered') = (delivered_at IS NOT NULL)", "delivered"),
    check("(status='cancelled') = (cancelled_at IS NOT NULL)", "cancelled"),
    check("delivered_at >= created_at AND cancelled_at >= created_at", "terminal_time"),
)
policies = Table(
    "policy_versions",
    metadata,
    identifier("document_id", primary=True),
    Column("version", Integer, primary_key=True),
    identifier("org_id"),
    identifier("source_import_id"),
    Column("region", String(2), nullable=False),
    Column("acl_roles", ARRAY(String(16)), nullable=False),
    Column("title", String(500), nullable=False),
    Column("status", String(16), nullable=False),
    Column("source_path", String(500), nullable=False),
    Column("source_sha256", String(71), nullable=False),
    timestamp("valid_from"),
    timestamp("valid_to", nullable=True),
    fk(["org_id"], "organizations", ["id"]),
    fk(["source_import_id"], "fixture_imports", ["id"]),
    check("version > 0", "version"),
    check("region IN ('SG','MY')", "region"),
    check("status IN ('draft','published','retired')", "status"),
    check(
        "cardinality(acl_roles)>0 AND acl_roles <@ "
        "ARRAY['service','analyst','admin']::varchar[]",
        "acl",
    ),
    check("source_sha256 ~ '^sha256:[0-9a-f]{64}$'", "digest"),
    check("valid_to IS NULL OR valid_to > valid_from", "interval"),
    ExcludeConstraint(
        ("document_id", "="),
        (text("tstzrange(valid_from, valid_to, '[)')"), "&&"),
        name="policy_versions_no_overlap",
        using="gist",
    ),
)
retrieval_indexes = Table(
    "retrieval_indexes",
    metadata,
    identifier("id", primary=True),
    Column("config_sha256", String(64), nullable=False),
    Column("embedding_model", String(80), nullable=False),
    Column("dimensions", Integer, nullable=False),
    Column("chunker_version", String(80), nullable=False),
    Column("source_manifest_sha256", String(64), nullable=False),
    timestamp("created_at"),
    check(
        "config_sha256 ~ '^[0-9a-f]{64}$' AND "
        "source_manifest_sha256 ~ '^[0-9a-f]{64}$'",
        "digests",
    ),
    check("dimensions = 256", "dimensions"),
    check("length(embedding_model)>0 AND length(chunker_version)>0", "versions"),
)
policy_chunks = Table(
    "policy_chunks",
    metadata,
    identifier("index_id", primary=True),
    identifier("document_id", primary=True),
    Column("version", Integer, primary_key=True),
    Column("ordinal", Integer, primary_key=True),
    Column("content", Text, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    Column("source_sha256", String(71), nullable=False),
    Column("citation_location", String(512), nullable=False),
    Column("source_start_line", Integer, nullable=False),
    Column("source_end_line", Integer, nullable=False),
    Column("embedding", PgVector(256), nullable=False),
    fk(["index_id"], "retrieval_indexes", ["id"]),
    fk(["document_id", "version"], "policy_versions", ["document_id", "version"]),
    check("version>0 AND ordinal>=0", "position"),
    check("length(content)>0 AND length(content)<=8000", "content"),
    check(
        "content_sha256 ~ '^[0-9a-f]{64}$' AND source_sha256 ~ '^sha256:[0-9a-f]{64}$'",
        "digests",
    ),
    check(
        "length(citation_location)>0 AND source_start_line>0 "
        "AND source_end_line>=source_start_line",
        "citation",
    ),
    check("vector_norm(embedding)>0", "nonzero_embedding"),
)
Index(
    "ix_policy_chunks_embedding_hnsw",
    policy_chunks.c.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
    postgresql_with={"m": 16, "ef_construction": 64},
)
# Semantic vectors remain separate from the frozen 256-dimensional baseline.
semantic_indexes = Table(
    "semantic_indexes",
    metadata,
    identifier("id", primary=True),
    identifier("base_index_id"),
    Column("config_sha256", String(64), nullable=False),
    Column("embedding_model", String(192), nullable=False),
    Column("dimensions", Integer, nullable=False),
    Column("source_manifest_sha256", String(64), nullable=False),
    timestamp("created_at"),
    fk(["base_index_id"], "retrieval_indexes", ["id"]),
    UniqueConstraint("id", "base_index_id"),
    check("dimensions = 384", "dimensions"),
    check("length(embedding_model)>0", "model"),
    check(
        "config_sha256 ~ '^[0-9a-f]{64}$' AND "
        "source_manifest_sha256 ~ '^[0-9a-f]{64}$'",
        "digests",
    ),
)
semantic_vectors = Table(
    "semantic_vectors",
    metadata,
    identifier("index_id", primary=True),
    identifier("base_index_id"),
    identifier("document_id", primary=True),
    Column("version", Integer, primary_key=True),
    Column("ordinal", Integer, primary_key=True),
    Column("content_sha256", String(64), nullable=False),
    Column("embedding", PgVector(384), nullable=False),
    fk(["index_id", "base_index_id"], "semantic_indexes", ["id", "base_index_id"]),
    fk(
        ["base_index_id", "document_id", "version", "ordinal"],
        "policy_chunks",
        ["index_id", "document_id", "version", "ordinal"],
    ),
    check("content_sha256 ~ '^[0-9a-f]{64}$'", "digest"),
    check("vector_norm(embedding)>0", "nonzero_embedding"),
)
historical_tickets = Table(
    "historical_tickets",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("order_id"),
    identifier("source_import_id"),
    Column("source_kind", String(32), nullable=False),
    Column("category", String(32), nullable=False),
    Column("status", String(16), nullable=False),
    timestamp("created_at"),
    timestamp("resolved_at", nullable=True),
    fk(["order_id", "org_id", "user_id"], "orders", ["id", "org_id", "owner_user_id"]),
    fk(["source_import_id"], "fixture_imports", ["id"]),
    check("source_kind='synthetic_history'", "historical_only"),
    check("status IN ('open','resolved')", "status"),
    check(
        "(status='resolved')=(resolved_at IS NOT NULL) AND resolved_at >= created_at",
        "resolved",
    ),
)

# Durable-work relationships are schema contracts, not a worker or login implementation.
sessions = Table(
    "sessions",
    metadata,
    identifier("id", primary=True),
    *scope(),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("csrf_hash", String(64), nullable=True),
    timestamp("created_at"),
    timestamp("expires_at"),
    timestamp("revoked_at", nullable=True),
    fk(["org_id", "user_id"], "memberships", ["org_id", "user_id"]),
    UniqueConstraint("id", "org_id", "user_id"),
    check("token_hash ~ '^[0-9a-f]{64}$'", "token_hash"),
    check("csrf_hash IS NULL OR csrf_hash ~ '^[0-9a-f]{64}$'", "csrf_hash"),
    check("expires_at > created_at AND revoked_at >= created_at", "time"),
)
login_attempts = Table(
    "login_attempts",
    metadata,
    Column("state_hash", String(64), primary_key=True),
    Column("binding_hash", String(64), nullable=False),
    Column("nonce_hash", String(64), nullable=False),
    Column("verifier", String(128), nullable=False),
    timestamp("created_at"),
    timestamp("expires_at"),
    check(
        "state_hash ~ '^[0-9a-f]{64}$' AND binding_hash ~ '^[0-9a-f]{64}$' "
        "AND nonce_hash ~ '^[0-9a-f]{64}$'",
        "hashes",
    ),
    check("verifier ~ '^[A-Za-z0-9._~-]{43,128}$'", "verifier"),
    check(
        "expires_at > created_at AND expires_at <= created_at + interval '5 minutes'",
        "time",
    ),
)
runs = Table(
    "agent_runs",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("session_id"),
    Column("workflow", String(32), nullable=False),
    Column("status", String(32), nullable=False),
    Column("request_key", String(128), nullable=False),
    Column("input_hash", String(64), nullable=False),
    timestamp("created_at"),
    fk(["session_id", "org_id", "user_id"], "sessions", ["id", "org_id", "user_id"]),
    UniqueConstraint("id", "org_id", "user_id"),
    UniqueConstraint("org_id", "user_id", "workflow", "request_key"),
    check("workflow IN ('order_support','service_analysis')", "workflow"),
    check(
        "status IN "
        "('queued','running','waiting_confirmation','completed','failed','cancelled')",
        "status",
    ),
    check("input_hash ~ '^[0-9a-f]{64}$' AND length(request_key)>0", "input"),
)
confirmations = Table(
    "confirmations",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("run_id"),
    Column("action", String(32), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("credential_hash", String(64), nullable=False, unique=True),
    timestamp("created_at"),
    timestamp("expires_at"),
    timestamp("consumed_at", nullable=True),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    UniqueConstraint("id", "org_id", "user_id", "run_id"),
    UniqueConstraint("id", "action", "payload_hash"),
    check("action='create_mock_ticket'", "action"),
    check(
        "payload_hash ~ '^[0-9a-f]{64}$' AND credential_hash ~ '^[0-9a-f]{64}$'",
        "hashes",
    ),
    check(
        "expires_at > created_at AND consumed_at >= created_at AND "
        "consumed_at < expires_at",
        "time",
    ),
)
intents = Table(
    "resume_intents",
    metadata,
    identifier("confirmation_id", primary=True),
    *scope(),
    identifier("run_id"),
    Column("action", String(32), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("idempotency_key", String(128), nullable=False),
    timestamp("created_at"),
    fk(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        "confirmations",
        ["id", "org_id", "user_id", "run_id"],
    ),
    fk(
        ["confirmation_id", "action", "payload_hash"],
        "confirmations",
        ["id", "action", "payload_hash"],
    ),
    UniqueConstraint("org_id", "user_id", "action", "idempotency_key"),
    check("length(idempotency_key)>0", "key"),
)
jobs = Table(
    "jobs",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("run_id"),
    identifier("confirmation_id", nullable=True),
    Column("status", String(16), nullable=False),
    Column("lease_epoch", BigInteger, nullable=False, server_default=text("0")),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    identifier("worker_id", nullable=True),
    timestamp("lease_until", nullable=True),
    timestamp("created_at"),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    fk(["confirmation_id"], "resume_intents", ["confirmation_id"]),
    fk(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        "confirmations",
        ["id", "org_id", "user_id", "run_id"],
    ),
    UniqueConstraint("confirmation_id"),
    check("status IN ('queued','leased','completed','failed','cancelled')", "status"),
    check("lease_epoch>=0 AND attempts>=0", "counters"),
    check(
        "(status='leased' AND worker_id IS NOT NULL AND lease_until "
        "IS NOT NULL AND lease_epoch>0) OR (status<>'leased' AND "
        "worker_id IS NULL AND lease_until IS NULL)",
        "lease",
    ),
)
events = Table(
    "run_events",
    metadata,
    identifier("run_id", primary=True),
    Column("sequence", BigInteger, primary_key=True),
    *scope(),
    Column("kind", String(64), nullable=False),
    Column("payload", JSONB, nullable=False),
    timestamp("created_at"),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    UniqueConstraint("run_id", "sequence", "org_id", "user_id"),
    check("sequence>0", "sequence"),
)
checkpoints = Table(
    "checkpoints",
    metadata,
    identifier("run_id", primary=True),
    Column("step_key", String(128), primary_key=True),
    *scope(),
    Column("graph_version", String(80), nullable=False),
    Column("state_version", Integer, nullable=False),
    Column("lease_epoch", BigInteger, nullable=False),
    Column("state", JSONB, nullable=False),
    timestamp("created_at"),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    check("state_version>0 AND lease_epoch>0", "versions"),
)
agent_runtime = Table(
    "agent_runtime",
    metadata,
    identifier("run_id", primary=True),
    *scope(),
    Column("graph_version", String(80), nullable=False),
    Column("state_version", Integer, nullable=False),
    Column("skill_version", String(80), nullable=False),
    Column("next_phase", String(32), nullable=False),
    Column("request", JSONB, nullable=False),
    Column("context", JSONB, nullable=False),
    timestamp("context_created_at", nullable=True),
    timestamp("deadline"),
    Column("steps_used", Integer, nullable=False, server_default=text("0")),
    Column("context_units_used", Integer, nullable=False, server_default=text("0")),
    Column("model_tokens_used", Integer, nullable=False, server_default=text("0")),
    Column("failure_code", String(64), nullable=True),
    Column("reservation_epoch", BigInteger, nullable=True),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    check("state_version>0", "version"),
    check("steps_used>=0 AND context_units_used>=0 AND model_tokens_used=0", "budgets"),
    check(
        "next_phase IN ('route','retrieve','tool','confirmation',"
        "'completed','failed','cancelled')",
        "phase",
    ),
)
Index(
    "ix_jobs_status_lease_until_created_at",
    jobs.c.status,
    jobs.c.lease_until,
    jobs.c.created_at,
)
audits = Table(
    "audit_events",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("run_id"),
    identifier("confirmation_id", nullable=True),
    Column("kind", String(64), nullable=False),
    Column("details", JSONB, nullable=False),
    timestamp("created_at"),
    fk(["run_id", "org_id", "user_id"], "agent_runs", ["id", "org_id", "user_id"]),
    fk(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        "confirmations",
        ["id", "org_id", "user_id", "run_id"],
    ),
    UniqueConstraint("id", "org_id", "user_id", "run_id", "confirmation_id"),
)
tickets = Table(
    "tickets",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("run_id"),
    identifier("confirmation_id"),
    identifier("order_id"),
    Column("category", String(32), nullable=False),
    timestamp("created_at"),
    fk(["order_id", "org_id", "user_id"], "orders", ["id", "org_id", "owner_user_id"]),
    fk(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        "confirmations",
        ["id", "org_id", "user_id", "run_id"],
    ),
    UniqueConstraint("confirmation_id"),
    UniqueConstraint("id", "org_id", "user_id", "run_id", "confirmation_id"),
)
results = Table(
    "action_results",
    metadata,
    identifier("confirmation_id", primary=True),
    *scope(),
    identifier("run_id"),
    Column("status", String(16), nullable=False),
    identifier("ticket_id", nullable=True),
    identifier("audit_event_id", nullable=True),
    Column("event_sequence", BigInteger, nullable=True),
    fk(["confirmation_id"], "resume_intents", ["confirmation_id"]),
    fk(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        "confirmations",
        ["id", "org_id", "user_id", "run_id"],
    ),
    fk(
        ["ticket_id", "org_id", "user_id", "run_id", "confirmation_id"],
        "tickets",
        ["id", "org_id", "user_id", "run_id", "confirmation_id"],
    ),
    fk(
        ["audit_event_id", "org_id", "user_id", "run_id", "confirmation_id"],
        "audit_events",
        ["id", "org_id", "user_id", "run_id", "confirmation_id"],
    ),
    fk(
        ["run_id", "event_sequence", "org_id", "user_id"],
        "run_events",
        ["run_id", "sequence", "org_id", "user_id"],
    ),
    check(
        "(status='pending' AND ticket_id IS NULL AND audit_event_id "
        "IS NULL AND event_sequence IS NULL) OR (status='committed' "
        "AND ticket_id IS NOT NULL AND audit_event_id IS NOT NULL "
        "AND event_sequence IS NOT NULL)",
        "outcome",
    ),
)


ticket_drafts = Table(
    "ticket_drafts",
    metadata,
    identifier("id", primary=True),
    *scope(),
    identifier("run_id"),
    Column("confirmation_id", String(64), nullable=False, unique=True),
    Column("payload_hash", String(64), nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("evidence", JSONB, nullable=False),
    timestamp("created_at"),
    timestamp("superseded_at", nullable=True),
    ForeignKeyConstraint(
        ["confirmation_id", "org_id", "user_id", "run_id"],
        [
            "confirmations.id",
            "confirmations.org_id",
            "confirmations.user_id",
            "confirmations.run_id",
        ],
        name="fk_ticket_drafts_confirmation_scope",
    ),
    check("payload_hash ~ '^[0-9a-f]{64}$'", "hash"),
    check("superseded_at >= created_at", "time"),
)
Index(
    "uq_ticket_drafts_current_run",
    ticket_drafts.c.run_id,
    unique=True,
    postgresql_where=ticket_drafts.c.superseded_at.is_(None),
)

BUSINESS_TABLES = (
    "fixture_imports",
    "organizations",
    "users",
    "memberships",
    "customers",
    "orders",
    "policy_versions",
    "historical_tickets",
)
