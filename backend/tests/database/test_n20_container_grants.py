"""Exercise exact container role grants against an owned real PostgreSQL DB."""

import secrets
from types import SimpleNamespace
from typing import cast

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.container.bootstrap import _grant
from app.container.config import ContainerTarget


def test_runtime_policy_lock_and_write_boundaries(db: Engine) -> None:
    # Reuse the fixture's loopback-owned DB. Only the internal grant helper uses
    # these test URLs; no container profile or production target guard is bypassed.
    app_url = db.url.set(username="opspilot_app", password=secrets.token_hex(24))
    reader_url = db.url.set(username="opspilot_reader", password=secrets.token_hex(24))
    target = cast(
        ContainerTarget, SimpleNamespace(app_url=app_url, reader_url=reader_url)
    )
    created = False
    app = reader = None
    try:
        with db.begin() as connection:
            _grant(connection, target)
        created = True
        app = create_engine(app_url, hide_parameters=True)
        reader = create_engine(reader_url, hide_parameters=True)
        with app.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='2s'"))
            connection.execute(
                text(
                    "LOCK TABLE policy_versions, policy_chunks, retrieval_indexes "
                    "IN SHARE MODE"
                )
            )
            assert connection.scalar(text("SELECT current_user")) == "opspilot_app"
            assert (
                connection.scalar(
                    text(
                        "SELECT bool_and(has_table_privilege("
                        "current_user,t,'MAINTAIN')) "
                        "FROM unnest(ARRAY['policy_versions','policy_chunks',"
                        "'retrieval_indexes']) t"
                    )
                )
                is True
            )
            assert (
                connection.scalar(
                    text("SELECT has_table_privilege(current_user,'orders','MAINTAIN')")
                )
                is False
            )
        statements = [
            "UPDATE orders SET amount=amount+1 WHERE id='syn-order-000001'",
            "UPDATE policy_versions SET title='changed' "
            "WHERE document_id='syn-policy-a-01'",
            "UPDATE policy_chunks SET content='changed'",
            "UPDATE retrieval_indexes SET embedding_model='changed'",
            "UPDATE memberships SET role='admin' WHERE user_id='syn-actor-a-01'",
            "DELETE FROM policy_versions",
        ]
        for statement in statements:
            with app.connect() as connection:
                try:
                    connection.execute(text(statement))
                except DBAPIError as error:
                    assert getattr(error.orig, "sqlstate", None) == "42501"
                    connection.rollback()
                else:
                    connection.rollback()
                    raise AssertionError("Runtime gained an unauthorized data write")
        with reader.connect() as connection:
            # Its read-only transaction also independently constrains effects;
            # the raw-table read itself must fail with insufficient privilege.
            try:
                connection.execute(text("SELECT * FROM orders LIMIT 1"))
            except DBAPIError as error:
                assert getattr(error.orig, "sqlstate", None) == "42501"
            else:
                raise AssertionError("Restricted reader gained raw order access")
    finally:
        if app is not None:
            app.dispose()
        if reader is not None:
            reader.dispose()
        if created:
            with db.begin() as connection:
                connection.execute(text("DROP OWNED BY opspilot_app, opspilot_reader"))
                connection.execute(text("DROP ROLE opspilot_app, opspilot_reader"))
