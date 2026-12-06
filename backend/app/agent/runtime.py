"""One claimed job at a time; cancellation and recovery live in PostgreSQL."""

from app.agent.store import RunStore


def work_once(store: RunStore, worker_id: str) -> bool:
    claim = store.claim(worker_id)
    if claim is None:
        return False
    store.run_claim(claim)
    return True
