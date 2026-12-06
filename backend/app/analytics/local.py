"""Provision one temporary restricted LOGIN only in an explicitly owned local lab."""

import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from psycopg import sql
from sqlalchemy import Engine, create_engine

from app.db.migrate import local_url

FUNCTION = "public.opspilot_service_metrics(text,text,date,date,date,date)"


@contextmanager
def local_reader(owner: Engine) -> Iterator[Engine]:
    """The caller owns the disposable DB; no HTTP path invokes role provisioning."""
    target = local_url(owner.url.render_as_string(hide_password=False))
    assert target.database is not None
    role = "opspilot_metrics_" + uuid.uuid4().hex
    password = secrets.token_urlsafe(32)
    created = False
    reader = None
    try:
        with owner.begin() as connection:
            raw = connection.connection.driver_connection
            assert raw is not None
            with raw.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 "
                        "PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
                # No inherited public schema/database creation privileges in this
                # newly owned lab. The migration owner keeps its ownership rights.
                cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                cursor.execute(
                    sql.SQL("REVOKE TEMP ON DATABASE {} FROM PUBLIC").format(
                        sql.Identifier(target.database)
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        sql.Identifier(target.database), sql.Identifier(role)
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                        sql.Identifier(role)
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION " + FUNCTION + " TO {}").format(
                        sql.Identifier(role)
                    )
                )
                for setting, value in (
                    ("default_transaction_read_only", "on"),
                    ("statement_timeout", "1500ms"),
                    ("lock_timeout", "1000ms"),
                    ("idle_in_transaction_session_timeout", "5000ms"),
                ):
                    cursor.execute(
                        sql.SQL("ALTER ROLE {} SET {} = {}").format(
                            sql.Identifier(role),
                            sql.Identifier(setting),
                            sql.Literal(value),
                        )
                    )
        created = True
        reader = create_engine(
            target.set(username=role, password=password),
            hide_parameters=True,
            echo=False,
            pool_size=2,
            max_overflow=0,
            pool_timeout=2,
            connect_args={"connect_timeout": 2, "hostaddr": "127.0.0.1"},
        )
        yield reader
    finally:
        if reader is not None:
            reader.dispose()
        if created:
            with owner.begin() as connection:
                raw = connection.connection.driver_connection
                assert raw is not None
                with raw.cursor() as cursor:
                    cursor.execute(
                        sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role))
                    )
                    cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
