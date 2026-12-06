"""Run the local durable worker against an explicitly owned loopback database."""

import argparse
import os
import signal
import threading

from sqlalchemy import create_engine

from app.agent.runtime import work_once
from app.agent.store import RunStore
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.db.migrate import local_url


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--worker-id", default="local-worker")
    args = parser.parse_args()
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    engine = None
    try:
        url = local_url(os.environ["OPSPILOT_DATABASE_URL"])
        engine = create_engine(
            url,
            hide_parameters=True,
            echo=False,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "hostaddr": "127.0.0.1",
                "options": "-c statement_timeout=5000 -c lock_timeout=2000",
            },
        )
        store = RunStore(AuthorizationService(SessionStore(engine)))
        while not stopped.is_set():
            found = work_once(store, args.worker_id)
            if args.once:
                return 0
            if not found:
                stopped.wait(0.25)
        return 0
    except Exception:
        print("Worker stopped: local dependency or configuration unavailable.")
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
