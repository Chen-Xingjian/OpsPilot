"""Require the explicit transaction and migration lock from the local runner."""

from alembic import context
from sqlalchemy import Connection

from app.db.models import metadata

connection = context.config.attributes.get("connection")
if not isinstance(connection, Connection):
    raise RuntimeError(
        "Use python -m app.db.migrate; no automatic or unlocked migration"
    )
context.configure(
    connection=connection, target_metadata=metadata, transaction_per_migration=False
)
with context.begin_transaction():
    context.run_migrations()
