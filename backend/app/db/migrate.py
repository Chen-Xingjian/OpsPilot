"""Explicit, serialized migrations for disposable local PostgreSQL only."""

import argparse
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[3]
LOCK_ID = 70720261013


def local_url(value: str) -> URL:
    """Fail closed before connecting; never include connection secrets in errors."""
    url = make_url(value)
    if (
        url.drivername != "postgresql+psycopg"
        or url.host != "127.0.0.1"
        or not url.database
        or not url.database.startswith("opspilot_n07_")
        or url.query
    ):
        raise ValueError("Only explicit loopback opspilot_n07_ databases are allowed")
    return url


def migrate(value: str, revision: str = "head", *, downgrade: bool = False) -> None:
    url = local_url(value)
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "backend/migrations"))
    engine = create_engine(
        url,
        connect_args={
            "connect_timeout": 5,
            "hostaddr": "127.0.0.1",
            "port": url.port or 5432,
        },
    )
    try:
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
            connection.execute(text("SET LOCAL statement_timeout = '30s'"))
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_ID}
            )
            config.attributes["connection"] = connection
            if downgrade:
                command.downgrade(config, revision)
            else:
                command.upgrade(config, revision)
    finally:
        engine.dispose()


def current(connection: Connection) -> str:
    return str(
        connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direction", choices=["upgrade", "downgrade"])
    parser.add_argument("revision")
    parser.add_argument("--allow-local-reset", action="store_true")
    args = parser.parse_args()
    if args.direction == "downgrade" and not args.allow_local_reset:
        parser.error("Downgrade can delete local data; require --allow-local-reset")
    try:
        migrate(
            os.environ["OPSPILOT_DATABASE_URL"],
            args.revision,
            downgrade=args.direction == "downgrade",
        )
    except Exception as error:
        # Driver exceptions may embed DSNs or parameter values; report only the class.
        parser.exit(
            1, f"Migration failed ({type(error).__name__}); no credentials printed.\n"
        )
    print("Migration completed.")


if __name__ == "__main__":
    main()
