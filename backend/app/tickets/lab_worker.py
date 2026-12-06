"""Local fault-injection process; never mounted as an application endpoint."""

import argparse
import os
import sys
import threading

from sqlalchemy import create_engine

from app.agent.store import RunStore
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.db.migrate import local_url
from app.tickets.service import TicketService


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pause", required=True, choices=("before_commit", "after_commit")
    )
    args = parser.parse_args()
    engine = None
    try:
        engine = create_engine(
            local_url(os.environ["OPSPILOT_DATABASE_URL"]), hide_parameters=True
        )
        runs = RunStore(AuthorizationService(SessionStore(engine)))
        claim = runs.claim("ticket-fault-worker")
        if claim is None:
            raise RuntimeError("No local queued action")

        def pause(_: object) -> None:
            print(f"Paused {args.pause}.", flush=True)
            threading.Event().wait()

        TicketService(runs).execute(
            claim,
            before_commit=pause if args.pause == "before_commit" else None,
            after_commit=pause if args.pause == "after_commit" else None,
        )
        return 0
    except Exception as error:
        print(f"Ticket lab worker stopped ({type(error).__name__}).", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
