"""Local lab fault injection only; no HTTP entrypoint or business effect."""

import os
import sys
import threading

from sqlalchemy import create_engine

from app.agent.store import RunStore
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.db.migrate import local_url


def main() -> None:
    engine = create_engine(local_url(os.environ["OPSPILOT_DATABASE_URL"]))
    try:
        store = RunStore(AuthorizationService(SessionStore(engine)))
        claim = store.claim("lab-interrupted-worker")
        if claim is None:
            raise RuntimeError("The lab has no queued claim")

        def pause_after_checkpoint(_: object) -> None:
            print("Checkpoint persisted; fault-injection pause active.", flush=True)
            threading.Event().wait()

        store.run_claim(claim, after_step=pause_after_checkpoint)
    except Exception as error:
        # Driver exceptions can contain connection details; expose only their type.
        print(f"Lab worker stopped ({type(error).__name__}).", file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
