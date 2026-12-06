"""Immutable previews, durable resume intents and one atomic simulated effect."""

import hmac
import re
import secrets
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

from pydantic import ValidationError
from sqlalchemy import Connection, case, func, select, text

from app.agent.contracts import MAX_CONTEXT_UNITS, MAX_STEPS, Claim, LostClaim
from app.agent.graph import GRAPH_VERSION, STATE_VERSION
from app.agent.skills import CONTEXT_VERSION, SKILL_VERSION, context_units
from app.agent.store import RunStore, _context, _csrf, _hash, _now
from app.auth.store import SessionIdentity, digest
from app.authz.service import AuthzError, _identifier
from app.db import models as m
from app.tickets.contracts import (
    EFFECT_SECONDS,
    GRANT_SECONDS,
    MAX_DRAFTS,
    SCHEMA_VERSION,
    DraftPayload,
    TicketError,
)

Record = dict[str, Any]


def _binding(run: Record, draft: Record) -> str:
    return _hash(
        {
            "schema_version": SCHEMA_VERSION,
            "action": "create_mock_ticket",
            "run_id": run["id"],
            "session_id": run["session_id"],
            "org_id": run["org_id"],
            "user_id": run["user_id"],
            "draft_id": draft["id"],
            "payload": draft["payload"],
            "evidence": draft["evidence"],
        }
    )


class TicketService:
    def __init__(self, runs: RunStore) -> None:
        self.runs = runs
        self.authorization = runs.authorization
        self.engine = runs.engine

    def _run(
        self, connection: Connection, identity: SessionIdentity, run_id: str
    ) -> Record:
        self.authorization._run(connection, identity, run_id, originating_session=True)
        self.authorization._order_role(identity)
        run = dict(
            connection.execute(
                select(m.runs).where(m.runs.c.id == run_id).with_for_update()
            )
            .mappings()
            .one()
        )
        runtime = (
            connection.execute(
                select(m.agent_runtime).where(m.agent_runtime.c.run_id == run_id)
            )
            .mappings()
            .one_or_none()
        )
        if run["workflow"] != "order_support" or runtime is None:
            raise TicketError(409, "ACTION_CONFLICT")
        return run

    def _fresh_state(
        self, connection: Connection, identity: SessionIdentity, run: Record
    ) -> tuple[Record, datetime | None]:
        runtime = (
            connection.execute(
                select(m.agent_runtime).where(m.agent_runtime.c.run_id == run["id"])
            )
            .mappings()
            .one()
        )
        if (
            runtime["graph_version"],
            runtime["state_version"],
            runtime["skill_version"],
        ) != (GRAPH_VERSION, STATE_VERSION, SKILL_VERSION):
            raise TicketError(409, "ACTION_CONFLICT")
        # Row locks cannot cover newly inserted or newly authorized policies.
        # These short compatible read locks serialize the complete source set,
        # including ACL arrays and the lexical index metadata, with maintenance.
        connection.execute(
            text(
                "LOCK TABLE policy_versions, policy_chunks, retrieval_indexes "
                "IN SHARE MODE"
            )
        )
        request = runtime["request"]
        if (
            not isinstance(request, dict)
            or set(request) != {"order_id", "query"}
            or _hash(request) != run["input_hash"]
        ):
            raise TicketError(409, "ACTION_CONFLICT")
        snapshot = self.runs.answers.snapshot_for_identity(
            connection, identity, request["order_id"]
        )
        context = _context(snapshot, request["query"])
        if context["finding_code"] != "follow_up_available":
            raise TicketError(409, "NOT_ELIGIBLE")
        # Time can activate an already stored policy without any concurrent write.
        # Include future windows outside today's candidate set, using the same
        # static organization/region/role/publication predicates as the snapshot.
        boundary = cast(
            datetime | None,
            connection.scalar(
                select(
                    func.min(
                        func.least(
                            case(
                                (
                                    m.policies.c.valid_from > snapshot.observed_at,
                                    m.policies.c.valid_from,
                                )
                            ),
                            case(
                                (
                                    m.policies.c.valid_to > snapshot.observed_at,
                                    m.policies.c.valid_to,
                                )
                            ),
                        )
                    )
                ).where(
                    m.policies.c.org_id == identity.org_id,
                    m.policies.c.region == snapshot.order.region,
                    m.policies.c.acl_roles.any(identity.role),
                    m.policies.c.status == "published",
                )
            ),
        )
        return (
            {
                key: context[key]
                for key in ("ruleset_version", "citation_ids", "fingerprint")
            },
            boundary,
        )

    def _fresh(
        self, connection: Connection, identity: SessionIdentity, run: Record
    ) -> Record:
        return self._fresh_state(connection, identity, run)[0]

    def draft(
        self, token: str, run_id: str, *, category: str, summary: str, csrf: str
    ) -> Record:
        with self.authorization._transaction(token) as (connection, identity):
            _csrf(connection, identity, csrf)
            run = self._run(connection, identity, run_id)
            if (
                run["status"] != "waiting_confirmation"
                or connection.scalar(
                    select(m.agent_runtime.c.next_phase).where(
                        m.agent_runtime.c.run_id == run_id
                    )
                )
                != "confirmation"
            ):
                raise TicketError(409, "ACTION_CONFLICT")
            request = connection.scalar(
                select(m.agent_runtime.c.request).where(
                    m.agent_runtime.c.run_id == run_id
                )
            )
            if not isinstance(request, dict):
                raise TicketError(409, "ACTION_CONFLICT")
            try:
                payload = DraftPayload.model_validate(
                    {
                        "order_id": request["order_id"],
                        "category": category,
                        "summary": summary,
                    }
                ).model_dump()
            except (ValidationError, KeyError, TypeError):
                raise TicketError(422, "INVALID_REQUEST") from None
            evidence = self._fresh(connection, identity, run)
            count = connection.scalar(
                select(func.count())
                .select_from(m.ticket_drafts)
                .where(m.ticket_drafts.c.run_id == run_id)
            )
            if count is not None and count >= MAX_DRAFTS:
                raise TicketError(429, "DRAFT_LIMIT")
            now = _now(connection)
            expires_at = now + timedelta(seconds=GRANT_SECONDS)
            draft = {
                "id": "draft-" + uuid.uuid4().hex,
                "payload": payload,
                "evidence": evidence,
            }
            payload_hash = _binding(run, draft)
            confirmation_id = "confirmation-" + uuid.uuid4().hex
            credential = secrets.token_urlsafe(32)
            scope = {
                "org_id": identity.org_id,
                "user_id": identity.user_id,
                "run_id": run_id,
            }
            connection.execute(
                m.ticket_drafts.update()
                .where(
                    m.ticket_drafts.c.run_id == run_id,
                    m.ticket_drafts.c.superseded_at.is_(None),
                )
                .values(superseded_at=now)
            )
            connection.execute(
                m.confirmations.insert().values(
                    id=confirmation_id,
                    **scope,
                    action="create_mock_ticket",
                    payload_hash=payload_hash,
                    credential_hash=digest(credential),
                    created_at=now,
                    expires_at=expires_at,
                )
            )
            connection.execute(
                m.ticket_drafts.insert().values(
                    **draft,
                    **scope,
                    confirmation_id=confirmation_id,
                    payload_hash=payload_hash,
                    created_at=now,
                )
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "run_id": run_id,
                "status": "proposal",
                "draft_id": draft["id"],
                "confirmation_id": confirmation_id,
                "confirmation_token": credential,
                "payload_hash": payload_hash,
                "expires_at": expires_at,
                "simulation": True,
                "payload": payload,
                "evidence": evidence,
            }

    @staticmethod
    def _outcome(run: Record, draft: Record | None, result: Record | None) -> Record:
        committed = result is not None and result["status"] == "committed"
        status = (
            "committed"
            if committed
            else "proposal"
            if run["status"] == "waiting_confirmation"
            else "failed"
            if run["status"] == "completed"
            else run["status"]
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": run["id"],
            "status": status,
            "simulation": True,
            "ticket_id": result["ticket_id"] if committed and result else None,
            "draft_id": draft["id"] if draft else None,
        }

    def action(self, token: str, run_id: str) -> Record:
        with self.authorization._transaction(token) as (connection, identity):
            run = self._run(connection, identity, run_id)
            draft = (
                connection.execute(
                    select(m.ticket_drafts).where(
                        m.ticket_drafts.c.run_id == run_id,
                        m.ticket_drafts.c.superseded_at.is_(None),
                    )
                )
                .mappings()
                .one_or_none()
            )
            result = None
            if draft:
                self.authorization._order(
                    connection, identity, draft["payload"]["order_id"]
                )
                row = (
                    connection.execute(
                        select(m.results).where(
                            m.results.c.confirmation_id == draft["confirmation_id"]
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                result = dict(row) if row else None
            return self._outcome(run, dict(draft) if draft else None, result)

    def confirm(
        self,
        token: str,
        run_id: str,
        *,
        draft_id: str,
        payload_hash: str,
        credential: str,
        idempotency_key: str,
        csrf: str,
    ) -> Record:
        _identifier(draft_id)
        if (
            re.fullmatch(r"[0-9a-f]{64}", payload_hash) is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", credential) is None
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", idempotency_key)
            is None
        ):
            raise TicketError(422, "INVALID_REQUEST")
        with self.authorization._transaction(token) as (connection, identity):
            _csrf(connection, identity, csrf)
            run = self._run(connection, identity, run_id)
            draft_row = (
                connection.execute(
                    select(m.ticket_drafts)
                    .where(
                        m.ticket_drafts.c.id == draft_id,
                        m.ticket_drafts.c.run_id == run_id,
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if draft_row is None:
                raise TicketError(409, "ACTION_CONFLICT")
            draft = dict(draft_row)
            grant = (
                connection.execute(
                    select(m.confirmations)
                    .where(m.confirmations.c.id == draft["confirmation_id"])
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            if (
                draft["superseded_at"] is not None
                or payload_hash != draft["payload_hash"]
                or payload_hash != grant["payload_hash"]
                or payload_hash != _binding(run, draft)
                or grant["action"] != "create_mock_ticket"
                or not hmac.compare_digest(digest(credential), grant["credential_hash"])
            ):
                raise TicketError(409, "ACTION_CONFLICT")
            self.authorization._order(
                connection, identity, draft["payload"]["order_id"]
            )
            intent = (
                connection.execute(
                    select(m.intents)
                    .where(m.intents.c.confirmation_id == grant["id"])
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            result = (
                connection.execute(
                    select(m.results)
                    .where(m.results.c.confirmation_id == grant["id"])
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if intent is not None:
                if (
                    intent["idempotency_key"] != idempotency_key
                    or intent["payload_hash"] != payload_hash
                ):
                    raise TicketError(409, "ACTION_CONFLICT")
                if result is not None and result["status"] == "committed":
                    return self._outcome(run, draft, dict(result))
            now = _now(connection)
            if grant["expires_at"] <= now:
                raise TicketError(410, "CONFIRMATION_EXPIRED")
            if (
                grant["consumed_at"] is not None
                or self._fresh(connection, identity, run) != draft["evidence"]
            ):
                raise TicketError(409, "ACTION_CONFLICT")
            if intent is not None:
                if run["status"] not in {"queued", "running"} or result is None:
                    raise TicketError(409, "ACTION_CONFLICT")
                response = self._outcome(run, draft, dict(result))
                response["status"] = "queued"
                return response
            if run["status"] != "waiting_confirmation":
                raise TicketError(409, "ACTION_CONFLICT")
            conflict = connection.scalar(
                select(m.intents.c.confirmation_id).where(
                    m.intents.c.org_id == identity.org_id,
                    m.intents.c.user_id == identity.user_id,
                    m.intents.c.action == "create_mock_ticket",
                    m.intents.c.idempotency_key == idempotency_key,
                )
            )
            if conflict is not None:
                raise TicketError(409, "ACTION_CONFLICT")
            if grant["expires_at"] <= _now(connection):
                raise TicketError(410, "CONFIRMATION_EXPIRED")
            scope = {
                "org_id": identity.org_id,
                "user_id": identity.user_id,
                "run_id": run_id,
            }
            connection.execute(
                m.intents.insert().values(
                    confirmation_id=grant["id"],
                    **scope,
                    action="create_mock_ticket",
                    payload_hash=payload_hash,
                    idempotency_key=idempotency_key,
                    created_at=now,
                )
            )
            connection.execute(
                m.results.insert().values(
                    confirmation_id=grant["id"], **scope, status="pending"
                )
            )
            connection.execute(
                m.jobs.insert().values(
                    id="job-" + uuid.uuid4().hex,
                    **scope,
                    confirmation_id=grant["id"],
                    status="queued",
                    created_at=now,
                )
            )
            connection.execute(
                m.runs.update().where(m.runs.c.id == run_id).values(status="queued")
            )
            sequence = self._sequence(connection, run_id)
            connection.execute(
                m.events.insert().values(
                    **scope,
                    sequence=sequence,
                    kind="queued",
                    payload={"code": "CONFIRMED_ACTION_QUEUED"},
                    created_at=now,
                )
            )
            return self._outcome({**run, "status": "queued"}, draft, None)

    @staticmethod
    def _sequence(connection: Connection, run_id: str) -> int:
        return (
            int(
                connection.scalar(
                    select(func.coalesce(func.max(m.events.c.sequence), 0)).where(
                        m.events.c.run_id == run_id
                    )
                )
                or 0
            )
            + 1
        )

    def is_effect(self, claim: Claim) -> bool:
        with self.engine.connect() as connection:
            return (
                connection.scalar(
                    select(m.jobs.c.confirmation_id).where(m.jobs.c.id == claim.job_id)
                )
                is not None
            )

    def execute(
        self,
        claim: Claim,
        *,
        before_commit: Callable[[Claim], None] | None = None,
        after_commit: Callable[[Claim], None] | None = None,
    ) -> None:
        """Callbacks are trusted test hooks, never HTTP or environment inputs."""
        committed = False
        try:
            with self.runs._locked(claim) as (connection, run, runtime, job, identity):
                failure = "AUTH_CONTEXT_EXPIRED" if identity is None else None
                if runtime["next_phase"] != "confirmation":
                    failure = failure or "VERSION_CONFLICT"
                if claim.exhausted:
                    failure = failure or "ATTEMPTS_EXHAUSTED"
                if (
                    runtime["graph_version"],
                    runtime["state_version"],
                    runtime["skill_version"],
                ) != (GRAPH_VERSION, STATE_VERSION, SKILL_VERSION):
                    failure = failure or "VERSION_CONFLICT"
                draft_row = (
                    connection.execute(
                        select(m.ticket_drafts)
                        .where(
                            m.ticket_drafts.c.confirmation_id == job["confirmation_id"]
                        )
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                grant = (
                    connection.execute(
                        select(m.confirmations)
                        .where(m.confirmations.c.id == job["confirmation_id"])
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                intent = (
                    connection.execute(
                        select(m.intents)
                        .where(m.intents.c.confirmation_id == job["confirmation_id"])
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                result = (
                    connection.execute(
                        select(m.results)
                        .where(m.results.c.confirmation_id == job["confirmation_id"])
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                if (
                    draft_row is None
                    or grant is None
                    or intent is None
                    or result is None
                ):
                    failure = failure or "INVALID_STATE"
                if failure:
                    self.runs._finish(connection, run, job, runtime, "failed", failure)
                    return
                assert (
                    draft_row is not None
                    and grant is not None
                    and intent is not None
                    and result is not None
                    and identity is not None
                )
                draft = dict(draft_row)
                deadline = min(
                    grant["expires_at"],
                    intent["created_at"] + timedelta(seconds=EFFECT_SECONDS),
                )
                now = _now(connection)
                if result["status"] == "committed":
                    # Normally unreachable: outcome, run and job commit together.
                    raise LostClaim()
                if deadline <= now:
                    failure = "CONFIRMATION_EXPIRED"
                elif (
                    draft["superseded_at"] is not None
                    or grant["consumed_at"] is not None
                    or grant["action"] != "create_mock_ticket"
                    or grant["payload_hash"] != draft["payload_hash"]
                    or intent["payload_hash"] != draft["payload_hash"]
                    or _binding(run, draft) != draft["payload_hash"]
                ):
                    failure = "ACTION_CONFLICT"
                elif runtime["steps_used"] >= MAX_STEPS:
                    failure = "STEP_BUDGET_EXCEEDED"
                units = context_units(draft["payload"])
                if runtime["context_units_used"] + units > MAX_CONTEXT_UNITS:
                    failure = failure or "TOKEN_BUDGET_EXCEEDED"
                if not failure:
                    try:
                        DraftPayload.model_validate(draft["payload"])
                        if self._fresh(connection, identity, run) != draft["evidence"]:
                            failure = "CONTEXT_CHANGED"
                    except (TicketError, ValidationError):
                        failure = "CONTEXT_CHANGED"
                    except AuthzError:
                        failure = "AUTH_CONTEXT_EXPIRED"
                if failure:
                    self.runs._finish(connection, run, job, runtime, "failed", failure)
                    return
                now = _now(connection)
                if (
                    not self.runs._owns(job, claim, now)
                    or identity.expires_at <= now
                    or deadline <= now
                ):
                    raise LostClaim()
                scope = {
                    "org_id": run["org_id"],
                    "user_id": run["user_id"],
                    "run_id": run["id"],
                }
                ticket_id, audit_id = (
                    "ticket-" + uuid.uuid4().hex,
                    "audit-" + uuid.uuid4().hex,
                )
                sequence = self._sequence(connection, run["id"])
                connection.execute(
                    m.tickets.insert().values(
                        id=ticket_id,
                        **scope,
                        confirmation_id=grant["id"],
                        order_id=draft["payload"]["order_id"],
                        category=draft["payload"]["category"],
                        created_at=now,
                    )
                )
                connection.execute(
                    m.confirmations.update()
                    .where(m.confirmations.c.id == grant["id"])
                    .values(consumed_at=now)
                )
                connection.execute(
                    m.audits.insert().values(
                        id=audit_id,
                        **scope,
                        confirmation_id=grant["id"],
                        kind="mock_ticket_committed",
                        details={
                            "simulation": True,
                            "draft_id": draft["id"],
                            "payload_hash": draft["payload_hash"],
                            "ticket_id": ticket_id,
                            "ruleset_version": draft["evidence"]["ruleset_version"],
                        },
                        created_at=now,
                    )
                )
                connection.execute(
                    m.events.insert().values(
                        **scope,
                        sequence=sequence,
                        kind="action_committed",
                        payload={"code": "MOCK_TICKET_COMMITTED"},
                        created_at=now,
                    )
                )
                connection.execute(
                    m.results.update()
                    .where(m.results.c.confirmation_id == grant["id"])
                    .values(
                        status="committed",
                        ticket_id=ticket_id,
                        audit_event_id=audit_id,
                        event_sequence=sequence,
                    )
                )
                connection.execute(
                    m.runs.update()
                    .where(m.runs.c.id == run["id"])
                    .values(status="completed")
                )
                connection.execute(
                    m.jobs.update()
                    .where(m.jobs.c.id == job["id"])
                    .values(status="completed", worker_id=None, lease_until=None)
                )
                connection.execute(
                    m.agent_runtime.update()
                    .where(m.agent_runtime.c.run_id == run["id"])
                    .values(
                        next_phase="completed",
                        steps_used=runtime["steps_used"] + 1,
                        context_units_used=runtime["context_units_used"] + units,
                        context={},
                        context_created_at=None,
                        reservation_epoch=None,
                        failure_code=None,
                    )
                )
                connection.execute(
                    m.checkpoints.insert().values(
                        **scope,
                        step_key=f"event-{sequence:06d}",
                        graph_version=GRAPH_VERSION,
                        state_version=STATE_VERSION,
                        lease_epoch=claim.epoch,
                        state={
                            "next_phase": "completed",
                            "steps_used": runtime["steps_used"] + 1,
                            "context_units_used": runtime["context_units_used"] + units,
                            "model_tokens_used": 0,
                            "skill_version": SKILL_VERSION,
                            "context_version": CONTEXT_VERSION,
                            "effects_performed": True,
                            "confirmation_id": grant["id"],
                            "ticket_id": ticket_id,
                        },
                        created_at=now,
                    )
                )
                if before_commit is not None:
                    before_commit(claim)
                final_evidence, policy_boundary = self._fresh_state(
                    connection, identity, run
                )
                if final_evidence != draft["evidence"]:
                    raise LostClaim()
                # Recheck after every write and test pause: lease, session, grant
                # and effect deadline cannot expire inside an otherwise valid tx.
                final = _now(connection)
                if (
                    not self.runs._owns(job, claim, final)
                    or identity.expires_at <= final
                    or deadline <= final
                    or (policy_boundary is not None and policy_boundary <= final)
                ):
                    raise LostClaim()
                committed = True
            if committed and after_commit is not None:
                after_commit(claim)
        except LostClaim:
            return
