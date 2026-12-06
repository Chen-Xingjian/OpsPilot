"""The optional local UI worker runs separately and is reaped on every exit."""

import subprocess
import time
from typing import Any

import pytest
from sqlalchemy import Engine

from app.agent.store import RunStore
from app.auth.store import SessionStore, digest
from app.auth.workbench_lab import owned_worker
from app.authz.service import AuthorizationService
from app.db import models as m
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions


@pytest.mark.parametrize("interrupt", [False, True])
def test_local_worker_completes_readonly_run_and_is_reaped(
    db: Engine, monkeypatch: pytest.MonkeyPatch, interrupt: bool
) -> None:
    with db.begin() as connection:
        ingest(connection, SOURCE)
        token = _seed_lab_sessions(connection)[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    store = RunStore(AuthorizationService(SessionStore(db)))
    run_id = str(
        store.enqueue(
            token,
            order_id="syn-order-000101",
            query="Why is my delivery delayed?",
            request_key="local-worker",
            csrf=csrf,
        )["run_id"]
    )
    children: list[subprocess.Popen[Any]] = []
    actual_popen = subprocess.Popen

    def observe(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        child = actual_popen(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr("app.auth.workbench_lab.subprocess.Popen", observe)
    try:
        with owned_worker(db.url.render_as_string(hide_password=False)):
            deadline = time.monotonic() + 15
            while store.status(token, run_id)["status"] != "waiting_confirmation":
                assert time.monotonic() < deadline
                time.sleep(0.1)
            assert len(children) == 1 and children[0].poll() is None
            if interrupt:
                raise InterruptedError("Owned local rehearsal interrupted")
    except InterruptedError:
        assert interrupt
    assert len(children) == 1 and children[0].poll() is not None
    assert store.status(token, run_id)["status"] == "waiting_confirmation"
