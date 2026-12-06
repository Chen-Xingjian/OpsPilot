"""Beginner lab: migrate, import, inspect, optionally open SQL, then clean up."""

import argparse

from sqlalchemy import create_engine, text

from app.db.fixtures import import_fixtures
from app.db.local import database
from app.db.migrate import ROOT, current, migrate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--shell",
        action="store_true",
        help="Open psql; use \\q to finish and delete this disposable database",
    )
    args = parser.parse_args()
    with database() as local:
        print(f"Local disposable database ready. {local.version}", flush=True)
        migrate(local.url)
        engine = create_engine(local.url, connect_args={"hostaddr": "127.0.0.1"})
        try:
            with engine.begin() as connection:
                print(
                    "Imported:",
                    import_fixtures(connection, ROOT / "data/processed/n05"),
                )
            with engine.connect() as connection:
                print("Schema revision:", current(connection))
                print(
                    "Live tickets:",
                    connection.execute(
                        text("SELECT count(*) FROM tickets")
                    ).scalar_one(),
                )
            if args.shell:
                print(
                    "Exit with \\q to delete this disposable SQL sandbox.",
                    flush=True,
                )
                local.docker.run(
                    "exec",
                    "-it",
                    local.container,
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    "opspilot_n07_local",
                    interactive=True,
                )
        finally:
            engine.dispose()
    print("Owned disposable database removed.")


if __name__ == "__main__":
    main()
