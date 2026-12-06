"""Initialize only a freshly owned, marked N20 database, in one transaction."""

import os
from datetime import timedelta

from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Connection, func, select, text

from app.analytics.local import FUNCTION
from app.auth.store import digest
from app.container.config import (
    BOOTSTRAP_DIRECTORY,
    ContainerTarget,
    engine_for,
    secret_file,
    target_url,
)
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.migrate import LOCK_ID, ROOT
from app.orders.fixtures import DEFAULT_DIRECTORY
from app.retrieval.ingest import ingest


def _grant(connection: Connection, target: ContainerTarget) -> None:
    raw = connection.connection.driver_connection
    if raw is None:
        raise ValueError("Database provisioning connection is unavailable")
    with raw.cursor() as cursor:
        cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        cursor.execute(
            sql.SQL("REVOKE TEMP ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(str(target.app_url.database))
            )
        )
        for url in (target.app_url, target.reader_url):
            role = sql.Identifier(str(url.username))
            cursor.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOREPLICATION NOBYPASSRLS "
                    "CONNECTION LIMIT 12 PASSWORD {}"
                ).format(role, sql.Literal(url.password))
            )
            cursor.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(str(url.database)), role
                )
            )
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
        app = sql.Identifier(str(target.app_url.username))
        # Runtime cannot migrate or write the schema-version marker.
        cursor.execute(
            sql.SQL("GRANT SELECT ON TABLE alembic_version TO {}").format(app)
        )
        mutable = {
            "sessions",
            "login_attempts",
            "agent_runs",
            "confirmations",
            "resume_intents",
            "jobs",
            "run_events",
            "checkpoints",
            "agent_runtime",
            "audit_events",
            "tickets",
            "action_results",
            "ticket_drafts",
        }
        locked = {
            "users": "id",
            "memberships": "user_id",
            "orders": "id",
            "policy_versions": "document_id",
            "policy_chunks": "index_id",
            "retrieval_indexes": "id",
        }
        for table in m.metadata.sorted_tables:
            permissions = "SELECT,INSERT,UPDATE" if table.name in mutable else "SELECT"
            cursor.execute(
                sql.SQL("GRANT " + permissions + " ON TABLE {} TO {}").format(
                    sql.Identifier(table.name), app
                )
            )
            if table.name in locked:
                # PostgreSQL row locks require UPDATE on at least one column.
                # Grant only the identity column, never role/amount/policy text.
                cursor.execute(
                    sql.SQL("GRANT UPDATE ({}) ON TABLE {} TO {}").format(
                        sql.Identifier(locked[table.name]),
                        sql.Identifier(table.name),
                        app,
                    )
                )
        cursor.execute(
            sql.SQL("GRANT DELETE ON TABLE login_attempts TO {}").format(app)
        )
        # Confirmed-ticket source revalidation takes short SHARE table locks.
        # PostgreSQL MAINTAIN authorizes those locks without broad table UPDATE
        # or DELETE; only these three policy/index relations need it.
        cursor.execute(
            sql.SQL(
                "GRANT MAINTAIN ON TABLE policy_versions, policy_chunks, "
                "retrieval_indexes TO {}"
            ).format(app)
        )
        reader = sql.Identifier(str(target.reader_url.username))
        cursor.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + FUNCTION + " TO {}").format(reader)
        )
        for setting, value in (
            ("default_transaction_read_only", "on"),
            ("statement_timeout", "1500ms"),
            ("lock_timeout", "1000ms"),
            ("idle_in_transaction_session_timeout", "5000ms"),
        ):
            cursor.execute(
                sql.SQL("ALTER ROLE {} SET {} = {}").format(
                    reader, sql.Identifier(setting), sql.Literal(value)
                )
            )


def bootstrap(target: ContainerTarget) -> None:
    owner = target_url(os.environ["OPSPILOT_BOOTSTRAP_DATABASE_URL"], "postgres")
    if owner.database != target.app_url.database or owner.password in {
        target.app_url.password,
        target.reader_url.password,
    }:
        raise ValueError("Bootstrap target must match the owned runtime database")
    credentials = []
    for role, actor in (("service", "syn-actor-a-01"), ("analyst", "syn-actor-a-04")):
        token = secret_file(
            BOOTSTRAP_DIRECTORY / (role + "-token"), r"[A-Za-z0-9_-]{43}"
        )
        csrf = secret_file(BOOTSTRAP_DIRECTORY / (role + "-csrf"), r"[0-9a-f]{64}")
        if csrf != digest("csrf:" + token):
            raise ValueError("Bootstrap CSRF must match the session contract")
        credentials.append((role, actor, token, csrf))
    if (
        len({row[2] for row in credentials}) != 2
        or len({row[3] for row in credentials}) != 2
    ):
        raise ValueError("Bootstrap sessions must have distinct credentials")
    engine = engine_for(owner)
    try:
        with engine.begin() as connection:
            target.verify(connection, schema=False)
            connection.execute(text("SET LOCAL statement_timeout='30s'"))
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_ID}
            )
            if connection.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' "
                    "AND c.relkind IN ('r','p','v','m','S','f'))"
                )
            ):
                raise ValueError("Bootstrap requires an empty owned database")
            if connection.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_roles "
                    "WHERE rolname IN ('opspilot_app','opspilot_reader'))"
                )
            ):
                raise ValueError("Bootstrap roles already exist")
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "backend/migrations"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            import_fixtures(connection, DEFAULT_DIRECTORY)
            ingest(connection, DEFAULT_DIRECTORY)
            now = connection.scalar(select(func.clock_timestamp()))
            if now is None:
                raise ValueError("Database time is unavailable")
            for role, actor, token, csrf in credentials:
                connection.execute(
                    m.sessions.insert().values(
                        id="n20-session-" + role,
                        org_id="syn-org-a",
                        user_id=actor,
                        token_hash=digest(token),
                        csrf_hash=digest(csrf),
                        created_at=now,
                        expires_at=now + timedelta(seconds=3600),
                    )
                )
            _grant(connection, target)
            target.verify(connection)
    finally:
        engine.dispose()
