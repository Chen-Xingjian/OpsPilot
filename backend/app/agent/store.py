"""Durable jobs with short authority transactions and fenced graph checkpoints."""

import hashlib
import hmac
import json
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import Connection, and_, func, or_, select, text

from app.agent.contracts import (
    CONTEXT_SECONDS,
    LEASE_SECONDS,
    MAX_ACTIVE_RUNS,
    MAX_ATTEMPTS,
    MAX_CONTEXT_UNITS,
    MAX_STEPS,
    RUN_SECONDS,
    AgentError,
    Claim,
    LostClaim,
)
from app.agent.graph import GRAPH_VERSION, STATE_VERSION, GraphState, advance
from app.agent.skills import (
    CONTEXT_VERSION,
    SKILL_VERSION,
    ContextLimitError,
    context_units,
)
from app.answers.contracts import Viewer
from app.answers.rules import determine
from app.answers.service import AnswerService, Snapshot
from app.auth.store import SessionIdentity, SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError, _identifier
from app.db import models as m
from app.observability import span
from app.observability.core import attach_run, workflow_outcome

Record = dict[str, Any]
TERMINAL = frozenset({"completed", "failed", "cancelled"})


def _now(connection: Connection) -> datetime:
    return cast(datetime, connection.scalar(select(func.clock_timestamp())))


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _csrf(connection: Connection, identity: SessionIdentity, value: str) -> None:
    stored = connection.scalar(
        select(m.sessions.c.csrf_hash).where(m.sessions.c.id == identity.session_id)
    )
    if (
        not re.fullmatch(r"[0-9a-f]{64}", value)
        or not stored
        or not hmac.compare_digest(stored, digest(value))
    ):
        raise AuthzError(403, "FORBIDDEN")


def _context(snapshot: Snapshot, query: str) -> Record:
    with span("tool", "tool.execute", attributes={"tool_name": "evaluate_delay_rule"}):
        finding, _, _, _ = determine(
            order=snapshot.order,
            viewer=Viewer(
                user_id=snapshot.identity.user_id,
                org_id=snapshot.identity.org_id,
                role=cast(Any, snapshot.identity.role),
            ),
            observed_at=snapshot.observed_at,
            query=query,
            policies=snapshot.policies,
            chunks=snapshot.chunks,
        )
    # Only the decision identity and fingerprint survive a node boundary. Facts
    # and source passages are freshly read, not reused as conversation memory.
    return {
        "context_version": CONTEXT_VERSION,
        "fingerprint": snapshot.fingerprint,
        "finding_code": finding.code,
        "ruleset_version": finding.ruleset_version,
        "citation_ids": finding.citation_ids,
        "threshold_seconds": finding.threshold_seconds,
    }


@dataclass(frozen=True)
class Work:
    phase: str
    step: int
    query: str
    context: Record
    snapshot: Snapshot | None
    started_at: datetime


class RunStore:
    def __init__(self, authorization: AuthorizationService) -> None:
        self.authorization = authorization
        self.engine = authorization.store.engine
        self.answers = AnswerService(authorization)

    def enqueue(
        self,
        token: str,
        *,
        order_id: str,
        query: str,
        request_key: str,
        csrf: str,
    ) -> Record:
        with span(
            "agent",
            "agent.enqueue",
            attributes={"graph_version": GRAPH_VERSION, "state_version": STATE_VERSION},
        ) as event:
            result = self._enqueue(
                token,
                order_id=order_id,
                query=query,
                request_key=request_key,
                csrf=csrf,
            )
            event.attach_run(result["run_id"])
        attach_run(result["run_id"])
        return result

    def _enqueue(
        self,
        token: str,
        *,
        order_id: str,
        query: str,
        request_key: str,
        csrf: str,
    ) -> Record:
        _identifier(order_id)
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 2000
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", request_key)
        ):
            raise AgentError(422, "INVALID_REQUEST")
        request = {"order_id": order_id, "query": query}
        try:
            context_units(request)
        except ContextLimitError:
            raise AgentError(422, "INVALID_REQUEST") from None
        with self.authorization._transaction(token) as (connection, identity):
            _csrf(connection, identity, csrf)
            self.authorization._order(connection, identity, order_id)
            existing = (
                connection.execute(
                    select(m.runs)
                    .where(
                        m.runs.c.org_id == identity.org_id,
                        m.runs.c.user_id == identity.user_id,
                        m.runs.c.workflow == "order_support",
                        m.runs.c.request_key == request_key,
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None:
                if (
                    existing["input_hash"] != _hash(request)
                    or existing["session_id"] != identity.session_id
                    or connection.scalar(
                        select(m.agent_runtime.c.run_id).where(
                            m.agent_runtime.c.run_id == existing["id"]
                        )
                    )
                    is None
                ):
                    raise AgentError(409, "RUN_CONFLICT")
                return {"run_id": existing["id"], "status": existing["status"]}
            active = connection.scalar(
                select(func.count())
                .select_from(m.runs)
                .where(
                    m.runs.c.org_id == identity.org_id,
                    m.runs.c.user_id == identity.user_id,
                    m.runs.c.status.in_(("queued", "running", "waiting_confirmation")),
                )
            )
            if active is not None and active >= MAX_ACTIVE_RUNS:
                raise AgentError(429, "ADMISSION_LIMIT")
            now = _now(connection)
            run_id = "run-" + uuid.uuid4().hex
            scope = {"org_id": identity.org_id, "user_id": identity.user_id}
            connection.execute(
                m.runs.insert().values(
                    id=run_id,
                    **scope,
                    session_id=identity.session_id,
                    workflow="order_support",
                    status="queued",
                    request_key=request_key,
                    input_hash=_hash(request),
                    created_at=now,
                )
            )
            connection.execute(
                m.agent_runtime.insert().values(
                    run_id=run_id,
                    **scope,
                    graph_version=GRAPH_VERSION,
                    state_version=STATE_VERSION,
                    skill_version=SKILL_VERSION,
                    next_phase="route",
                    request=request,
                    context={},
                    deadline=now + timedelta(seconds=RUN_SECONDS),
                )
            )
            connection.execute(
                m.jobs.insert().values(
                    id="job-" + uuid.uuid4().hex,
                    **scope,
                    run_id=run_id,
                    status="queued",
                    created_at=now,
                )
            )
            connection.execute(
                m.events.insert().values(
                    run_id=run_id,
                    **scope,
                    sequence=1,
                    kind="queued",
                    payload={"code": "QUEUED"},
                    created_at=now,
                )
            )
            return {"run_id": run_id, "status": "queued"}

    def claim(self, worker_id: str) -> Claim | None:
        _identifier(worker_id)
        with self.engine.begin() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            job = (
                connection.execute(
                    select(m.jobs)
                    .join(m.agent_runtime, m.agent_runtime.c.run_id == m.jobs.c.run_id)
                    .where(
                        or_(
                            m.jobs.c.status == "queued",
                            and_(
                                m.jobs.c.status == "leased",
                                m.jobs.c.lease_until <= func.clock_timestamp(),
                            ),
                        ),
                    )
                    .order_by(m.jobs.c.created_at, m.jobs.c.id)
                    .limit(1)
                    .with_for_update(of=m.jobs, skip_locked=True)
                )
                .mappings()
                .one_or_none()
            )
            if job is None:
                return None
            now = _now(connection)
            epoch = job["lease_epoch"] + 1
            exhausted = job["attempts"] >= MAX_ATTEMPTS
            attempt = min(job["attempts"] + 1, MAX_ATTEMPTS)
            connection.execute(
                m.jobs.update()
                .where(m.jobs.c.id == job["id"])
                .values(
                    status="leased",
                    worker_id=worker_id,
                    lease_epoch=epoch,
                    attempts=attempt,
                    lease_until=now + timedelta(seconds=LEASE_SECONDS),
                )
            )
            # An exhausted job is claimed only for durable failure finalization;
            # it is never silently excluded or allowed another graph operation.
            return Claim(job["id"], job["run_id"], worker_id, epoch, attempt, exhausted)

    def renew(self, claim: Claim) -> bool:
        with self.engine.begin() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            job = (
                connection.execute(
                    select(m.jobs).where(m.jobs.c.id == claim.job_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            now = _now(connection)
            if job is None or not self._owns(job, claim, now):
                return False
            connection.execute(
                m.jobs.update()
                .where(m.jobs.c.id == claim.job_id)
                .values(lease_until=now + timedelta(seconds=LEASE_SECONDS))
            )
            return True

    @staticmethod
    def _owns(job: Any, claim: Claim, now: datetime) -> bool:
        return bool(
            job["run_id"] == claim.run_id
            and job["status"] == "leased"
            and job["worker_id"] == claim.worker_id
            and job["lease_epoch"] == claim.epoch
            and job["lease_until"] is not None
            and job["lease_until"] > now
        )

    @contextmanager
    def _locked(
        self, claim: Claim
    ) -> Iterator[tuple[Connection, Record, Record, Record, SessionIdentity | None]]:
        with self.engine.begin() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            session_id = connection.scalar(
                select(m.runs.c.session_id).where(m.runs.c.id == claim.run_id)
            )
            if session_id is None:
                raise LostClaim()
            identity = SessionStore.identity_by_id(connection, session_id)
            run = (
                connection.execute(
                    select(m.runs).where(m.runs.c.id == claim.run_id).with_for_update()
                )
                .mappings()
                .one()
            )
            job = (
                connection.execute(
                    select(m.jobs).where(m.jobs.c.id == claim.job_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            runtime = (
                connection.execute(
                    select(m.agent_runtime)
                    .where(m.agent_runtime.c.run_id == claim.run_id)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            now = _now(connection)
            if (
                job is None
                or not self._owns(job, claim, now)
                or run["status"] not in {"queued", "running"}
            ):
                raise LostClaim()
            if identity is not None and (
                identity.session_id != run["session_id"]
                or identity.org_id != run["org_id"]
                or identity.user_id != run["user_id"]
                or identity.role not in {"service", "admin"}
                or identity.expires_at <= now
            ):
                identity = None
            yield connection, dict(run), dict(runtime), dict(job), identity
            # The original locked lease remains the commit authority even after
            # a terminal update clears lease columns. Roll back every write if
            # local processing or lock waits outlast that lease.
            final_status = connection.scalar(
                select(m.runs.c.status).where(m.runs.c.id == run["id"])
            )
            committed_at = _now(connection)
            if job["lease_until"] <= committed_at:
                raise LostClaim()
            if final_status not in {"failed", "cancelled"}:
                if identity is None or identity.expires_at <= committed_at:
                    raise LostClaim()
                if job["confirmation_id"] is None and (
                    runtime["deadline"] <= committed_at
                    or (
                        runtime["context_created_at"] is not None
                        and runtime["context_created_at"]
                        + timedelta(seconds=CONTEXT_SECONDS)
                        <= committed_at
                    )
                ):
                    raise LostClaim()

    @staticmethod
    def _event(
        connection: Connection,
        run: Record,
        job: Record,
        runtime: Record,
        kind: str,
        code: str,
    ) -> None:
        sequence = (
            cast(
                int,
                connection.scalar(
                    select(func.coalesce(func.max(m.events.c.sequence), 0)).where(
                        m.events.c.run_id == run["id"]
                    )
                ),
            )
            + 1
        )
        now = _now(connection)
        scope = {"org_id": run["org_id"], "user_id": run["user_id"]}
        connection.execute(
            m.events.insert().values(
                run_id=run["id"],
                **scope,
                sequence=sequence,
                kind=kind,
                payload={"code": code},
                created_at=now,
            )
        )
        if job["lease_epoch"] > 0:
            connection.execute(
                m.checkpoints.insert().values(
                    run_id=run["id"],
                    **scope,
                    step_key=f"event-{sequence:06d}",
                    graph_version=GRAPH_VERSION,
                    state_version=STATE_VERSION,
                    lease_epoch=job["lease_epoch"],
                    created_at=now,
                    state={
                        "next_phase": runtime["next_phase"],
                        "steps_used": runtime["steps_used"],
                        "context_units_used": runtime["context_units_used"],
                        "model_tokens_used": 0,
                        "skill_version": SKILL_VERSION,
                        "context_version": CONTEXT_VERSION,
                        "finding_code": runtime["context"].get("finding_code"),
                        "context_fingerprint": runtime["context"].get("fingerprint"),
                        "effects_performed": False,
                    },
                )
            )

    @classmethod
    def _finish(
        cls,
        connection: Connection,
        run: Record,
        job: Record,
        runtime: Record,
        status: str,
        code: str,
    ) -> None:
        workflow_outcome(status)
        runtime = {
            **runtime,
            "next_phase": "failed"
            if status == "failed"
            else "cancelled"
            if status == "cancelled"
            else runtime["next_phase"],
        }
        connection.execute(
            m.runs.update().where(m.runs.c.id == run["id"]).values(status=status)
        )
        connection.execute(
            m.jobs.update()
            .where(m.jobs.c.id == job["id"])
            .values(
                status="completed" if status == "waiting_confirmation" else status,
                worker_id=None,
                lease_until=None,
            )
        )
        connection.execute(
            m.agent_runtime.update()
            .where(m.agent_runtime.c.run_id == run["id"])
            .values(
                next_phase=runtime["next_phase"],
                context={},
                context_created_at=None,
                reservation_epoch=None,
                failure_code=code if status == "failed" else None,
            )
        )
        cls._event(connection, run, job, runtime, status, code)

    @staticmethod
    def _invalid(runtime: Record, claim: Claim, now: datetime) -> str | None:
        if (
            runtime["graph_version"],
            runtime["state_version"],
            runtime["skill_version"],
        ) != (GRAPH_VERSION, STATE_VERSION, SKILL_VERSION):
            return "VERSION_CONFLICT"
        if claim.exhausted:
            return "ATTEMPTS_EXHAUSTED"
        if runtime["deadline"] <= now:
            return "RUN_TIMEOUT"
        if runtime["steps_used"] >= MAX_STEPS:
            return "STEP_BUDGET_EXCEEDED"
        if runtime["context_units_used"] >= MAX_CONTEXT_UNITS:
            return "TOKEN_BUDGET_EXCEEDED"
        if (
            runtime["context_created_at"] is not None
            and runtime["context_created_at"] + timedelta(seconds=CONTEXT_SECONDS)
            <= now
        ):
            return "CONTEXT_EXPIRED"
        return None

    def _reserve(self, claim: Claim) -> Work | None:
        with self._locked(claim) as (connection, run, runtime, job, identity):
            now = _now(connection)
            failure = (
                "AUTH_CONTEXT_EXPIRED"
                if identity is None
                else self._invalid(runtime, claim, now)
            )
            if not failure and (
                runtime["deadline"] > run["created_at"] + timedelta(seconds=RUN_SECONDS)
                or runtime["deadline"] <= run["created_at"]
                or (
                    runtime["context_created_at"] is not None
                    and (
                        runtime["context_created_at"] > now
                        or runtime["context_created_at"] < run["created_at"]
                    )
                )
            ):
                failure = "INVALID_STATE"
            request = runtime["request"]
            if not failure and (
                not isinstance(request, dict)
                or set(request) != {"order_id", "query"}
                or _hash(request) != run["input_hash"]
                or not isinstance(request["query"], str)
                or not request["query"].strip()
                or len(request["query"]) > 2000
            ):
                failure = "INVALID_STATE"
            if failure:
                self._finish(connection, run, job, runtime, "failed", failure)
                return None
            checkpoint = (
                connection.execute(
                    select(m.checkpoints)
                    .where(m.checkpoints.c.run_id == run["id"])
                    .order_by(m.checkpoints.c.step_key.desc())
                    .limit(1)
                    .with_for_update(read=True)
                )
                .mappings()
                .one_or_none()
            )
            if checkpoint is not None:
                saved = checkpoint["state"]
                if (
                    checkpoint["org_id"] != run["org_id"]
                    or checkpoint["user_id"] != run["user_id"]
                    or checkpoint["graph_version"] != GRAPH_VERSION
                    or checkpoint["state_version"] != STATE_VERSION
                    or checkpoint["lease_epoch"] > claim.epoch
                    or not isinstance(saved, dict)
                    or saved.get("skill_version") != SKILL_VERSION
                    or saved.get("context_version") != CONTEXT_VERSION
                    or saved.get("next_phase") != runtime["next_phase"]
                    or type(saved.get("steps_used")) is not int
                    or not 0 <= saved["steps_used"] <= runtime["steps_used"]
                    or type(saved.get("context_units_used")) is not int
                    or not 0
                    <= saved["context_units_used"]
                    <= runtime["context_units_used"]
                    or type(saved.get("model_tokens_used")) is not int
                    or saved["model_tokens_used"] != 0
                    or saved.get("effects_performed") is not False
                ):
                    self._finish(
                        connection, run, job, runtime, "failed", "VERSION_CONFLICT"
                    )
                    return None
                # Recovery reads its cursor from the last atomic checkpoint;
                # reserved-but-uncommitted budgets remain in agent_runtime.
                runtime["next_phase"] = saved["next_phase"]
            elif runtime["next_phase"] != "route":
                self._finish(connection, run, job, runtime, "failed", "INVALID_STATE")
                return None
            if runtime["reservation_epoch"] == claim.epoch:
                raise LostClaim()
            try:
                units = context_units(
                    {"request": request, "context": runtime["context"]}
                )
            except ContextLimitError:
                self._finish(
                    connection, run, job, runtime, "failed", "TOKEN_BUDGET_EXCEEDED"
                )
                return None
            if runtime["context_units_used"] + units > MAX_CONTEXT_UNITS:
                self._finish(
                    connection, run, job, runtime, "failed", "TOKEN_BUDGET_EXCEEDED"
                )
                return None
            snapshot = None
            try:
                if runtime["next_phase"] != "route":
                    assert identity is not None
                    snapshot = self.answers.snapshot_for_identity(
                        connection, identity, request["order_id"]
                    )
            except AuthzError:
                self._finish(
                    connection, run, job, runtime, "failed", "AUTH_CONTEXT_EXPIRED"
                )
                return None
            now = _now(connection)
            if not self._owns(job, claim, now):
                raise LostClaim()
            if identity is None or identity.expires_at <= now:
                self._finish(
                    connection, run, job, runtime, "failed", "AUTH_CONTEXT_EXPIRED"
                )
                return None
            late_failure = self._invalid(runtime, claim, now)
            if late_failure:
                self._finish(connection, run, job, runtime, "failed", late_failure)
                return None
            step = runtime["steps_used"] + 1
            connection.execute(
                m.agent_runtime.update()
                .where(m.agent_runtime.c.run_id == run["id"])
                .values(
                    steps_used=step,
                    context_units_used=runtime["context_units_used"] + units,
                    reservation_epoch=claim.epoch,
                )
            )
            connection.execute(
                m.runs.update().where(m.runs.c.id == run["id"]).values(status="running")
            )
            return Work(
                runtime["next_phase"],
                step,
                request["query"],
                runtime["context"],
                snapshot,
                now,
            )

    def advance(self, claim: Claim) -> bool:
        """Perform at most one reserved graph step; False means stop this claim."""
        try:
            from app.tickets.service import TicketService

            effects = TicketService(self)
            if effects.is_effect(claim):
                with span(
                    "tool",
                    "tool.execute",
                    run_id=claim.run_id,
                    attributes={"tool_name": "create_mock_ticket"},
                ):
                    effects.execute(claim)
                return False
            work = self._reserve(claim)
            if work is None:
                return False
            context = _context(work.snapshot, work.query) if work.snapshot else {}
            failure = None
            if (
                work.phase in {"tool", "confirmation", "completed"}
                and context != work.context
            ):
                failure = "CONTEXT_CHANGED"
            transition = advance(
                GraphState(
                    phase=cast(Any, "failed" if failure else work.phase),
                    finding_code=cast(Any, context.get("finding_code")),
                    failure_code=cast(Any, failure),
                )
            )
            with self._locked(claim) as (connection, run, runtime, job, identity):
                now = _now(connection)
                if (
                    runtime["reservation_epoch"] != claim.epoch
                    or runtime["steps_used"] != work.step
                    or runtime["next_phase"] != work.phase
                ):
                    raise LostClaim()
                failure = "AUTH_CONTEXT_EXPIRED" if identity is None else failure
                # The reserved step is already counted; only a further step is
                # forbidden at MAX_STEPS. Deadline and context time still apply.
                if runtime["deadline"] <= now:
                    failure = failure or "RUN_TIMEOUT"
                if (
                    runtime["context_created_at"] is not None
                    and runtime["context_created_at"]
                    + timedelta(seconds=CONTEXT_SECONDS)
                    <= now
                ):
                    failure = failure or "CONTEXT_EXPIRED"
                if not failure and work.snapshot is not None:
                    assert identity is not None
                    try:
                        fresh = self.answers.snapshot_for_identity(
                            connection, identity, runtime["request"]["order_id"]
                        )
                        if _context(fresh, work.query) != context:
                            failure = "CONTEXT_CHANGED"
                    except AuthzError:
                        failure = "AUTH_CONTEXT_EXPIRED"
                now = _now(connection)
                if not self._owns(job, claim, now):
                    raise LostClaim()
                if identity is None or identity.expires_at <= now:
                    failure = failure or "AUTH_CONTEXT_EXPIRED"
                if runtime["deadline"] <= now:
                    failure = failure or "RUN_TIMEOUT"
                if runtime["context_created_at"] is not None and (
                    runtime["context_created_at"] + timedelta(seconds=CONTEXT_SECONDS)
                    <= now
                ):
                    failure = failure or "CONTEXT_EXPIRED"
                if failure:
                    self._finish(connection, run, job, runtime, "failed", failure)
                    return False
                runtime = {
                    **runtime,
                    "next_phase": transition.next_phase,
                    "context": context,
                }
                connection.execute(
                    m.agent_runtime.update()
                    .where(m.agent_runtime.c.run_id == run["id"])
                    .values(
                        next_phase=transition.next_phase,
                        context=context,
                        context_created_at=(
                            runtime["context_created_at"] or work.started_at
                        )
                        if context
                        else None,
                        reservation_epoch=None,
                    )
                )
                if transition.run_status != "running":
                    self._finish(
                        connection,
                        run,
                        job,
                        runtime,
                        transition.run_status,
                        transition.event_code,
                    )
                    return False
                self._event(
                    connection,
                    run,
                    job,
                    runtime,
                    transition.phase,
                    transition.event_code,
                )
                return True
        except LostClaim:
            return False
        except Exception:
            # Local dependency faults are durable and sanitized when the fence
            # still exists; otherwise leave recovery to the next live claimant.
            self.fail(claim, "DEPENDENCY_UNAVAILABLE")
            return False

    def fail(self, claim: Claim, code: str = "WORKFLOW_UNAVAILABLE") -> None:
        safe = {"DEPENDENCY_UNAVAILABLE", "WORKFLOW_UNAVAILABLE"}
        if code not in safe:
            code = "WORKFLOW_UNAVAILABLE"
        try:
            with self._locked(claim) as (connection, run, runtime, job, _):
                self._finish(connection, run, job, runtime, "failed", code)
        except Exception:
            # A lost fence or unavailable database cannot be converted to success.
            return

    def run_claim(
        self, claim: Claim, after_step: Callable[[Claim], None] | None = None
    ) -> None:
        with span(
            "agent",
            "agent.run",
            run_id=claim.run_id,
            attributes={
                "graph_version": GRAPH_VERSION,
                "state_version": STATE_VERSION,
                "attempt": claim.attempt,
            },
        ):
            self._run_claim(claim, after_step)

    def _run_claim(
        self, claim: Claim, after_step: Callable[[Claim], None] | None = None
    ) -> None:
        for _ in range(MAX_STEPS + 1):
            with span("agent", "agent.step", run_id=claim.run_id):
                continued = self.advance(claim)
            if after_step is not None:
                after_step(claim)
            if not continued or not self.renew(claim):
                return
        self.fail(claim)

    def cancel(self, token: str, run_id: str, *, csrf: str) -> Record:
        with self.authorization._transaction(token) as (connection, identity):
            _csrf(connection, identity, csrf)
            self.authorization._run(
                connection, identity, run_id, originating_session=True
            )
            run = dict(
                connection.execute(
                    select(m.runs).where(m.runs.c.id == run_id).with_for_update()
                )
                .mappings()
                .one()
            )
            if (
                connection.scalar(
                    select(m.agent_runtime.c.run_id).where(
                        m.agent_runtime.c.run_id == run_id
                    )
                )
                is None
            ):
                raise AgentError(409, "RUN_CONFLICT")
            job = dict(
                connection.execute(
                    select(m.jobs)
                    .where(m.jobs.c.run_id == run_id)
                    .order_by(m.jobs.c.created_at.desc(), m.jobs.c.id.desc())
                    .limit(1)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            runtime_row = (
                connection.execute(
                    select(m.agent_runtime)
                    .where(m.agent_runtime.c.run_id == run_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if runtime_row is None:
                raise AgentError(409, "RUN_CONFLICT")
            if run["status"] in TERMINAL:
                return {"run_id": run_id, "status": run["status"]}
            self._finish(
                connection, run, job, dict(runtime_row), "cancelled", "CANCELLED"
            )
            return {"run_id": run_id, "status": "cancelled"}

    def status(self, token: str, run_id: str) -> Record:
        # Preserve N09's scoped minimal metadata contract. No checkpoint body,
        # raw question, private fact or failure detail is exposed by this read.
        return self.authorization.run(token, run_id)
