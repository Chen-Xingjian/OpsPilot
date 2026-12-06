"""Run mandatory integration tests against a fresh real PostgreSQL container."""

import os
import subprocess
import sys

from app.db.local import IMAGE, database
from app.db.migrate import ROOT


def main() -> None:
    with database() as local:
        print(f"Database image: {IMAGE}\nServer: {local.version}", flush=True)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "backend/tests/database", "-q"],
            cwd=ROOT,
            env={**os.environ, "OPSPILOT_TEST_DATABASE_URL": local.url},
            check=False,
            timeout=300,
        )
    print("Owned disposable database removed.", flush=True)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
