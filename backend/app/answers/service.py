"""Authorized snapshots, deterministic explanations and bounded model assistance."""

import asyncio
import copy
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import Connection, func, select, tuple_

from app.answers.contracts import (
    CONTRACT_VERSION,
    PROMPT_VERSION,
    AnswerResponse,
    ClaimId,
    Draft,
    DraftPlan,
    Explanation,
    OrderFacts,
    Viewer,
)
from app.answers.generation import (
    MAX_OUTPUT_TOKENS,
    NOVA_MODEL_ID,
    BedrockGenerator,
    GenerationRejected,
    GenerationResult,
    GenerationTimeout,
    GenerationUnavailable,
    Generator,
)
from app.answers.rules import determine
from app.auth.store import SessionIdentity, digest
from app.authz.service import AuthorizationService, AuthzError, _policy_input
from app.db import models as m
from app.observability import span
from app.retrieval.config import DEFAULT_INDEX_ID
from app.retrieval.hybrid import _check_base_index


class AnswerUnavailable(Exception):
    """No partial answer may escape an invalid or changed authority snapshot."""


@dataclass(frozen=True)
class Snapshot:
    identity: SessionIdentity
    order: OrderFacts
    observed_at: datetime
    policies: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    fingerprint: str


def _fingerprint(value: object) -> str:
    encoded = jsonable_encoder(value, custom_encoder={Decimal: str})
    return hashlib.sha256(
        json.dumps(encoded, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _stamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _empty_draft(status: str) -> Draft:
    return Draft.model_validate(
        {
            "status": status,
            "text": None,
            "citation_ids": [],
            "model_id": None,
            "prompt_version": PROMPT_VERSION,
            "attempts": 0,
            "elapsed_ms": 0.0,
            "input_tokens": None,
            "output_tokens": None,
            "cost_status": "not_incurred",
        }
    )


def validate_plan(plan: DraftPlan, required: list[str], citations: list[str]) -> None:
    if (
        len(set(plan.claim_order)) != len(plan.claim_order)
        or set(plan.claim_order) != set(required)
        or len(set(plan.citation_ids)) != len(plan.citation_ids)
        or set(plan.citation_ids) != set(citations)
    ):
        raise GenerationRejected()


def render_plan(plan: DraftPlan, catalog: dict[str, str]) -> str:
    separator = " " if plan.style == "concise" else "\n\n"
    return separator.join(catalog[key] for key in plan.claim_order)


class AnswerService:
    def __init__(
        self, authorization: AuthorizationService, generator: Generator | None = None
    ) -> None:
        self.authorization = authorization
        self.generator = generator

    def _snapshot(
        self,
        token: str,
        order_id: str,
        *,
        csrf: str | None,
        as_of: datetime | None,
    ) -> Snapshot:
        with self.authorization._transaction(token) as (connection, identity):
            if csrf is not None:
                stored = connection.scalar(
                    select(m.sessions.c.csrf_hash).where(
                        m.sessions.c.id == identity.session_id
                    )
                )
                if stored is None or not hmac.compare_digest(stored, digest(csrf)):
                    raise AuthzError(403, "FORBIDDEN")
            return self.snapshot_for_identity(
                connection, identity, order_id, as_of=as_of
            )

    def snapshot_for_identity(
        self,
        connection: Connection,
        identity: SessionIdentity,
        order_id: str,
        *,
        as_of: datetime | None = None,
    ) -> Snapshot:
        with span(
            "retrieval",
            "retrieval.snapshot",
            attributes={"retrieval_version": "authorized-policy-snapshot-v1"},
        ) as event:
            result = self._snapshot_for_identity(
                connection, identity, order_id, as_of=as_of
            )
            event.attribute("result_count", len(result.chunks))
            return result

    def _snapshot_for_identity(
        self,
        connection: Connection,
        identity: SessionIdentity,
        order_id: str,
        *,
        as_of: datetime | None = None,
    ) -> Snapshot:
        """Internal worker reuse inside an already live-authorized transaction."""
        raw = self.authorization._order(connection, identity, order_id)
        order = OrderFacts.model_validate({**raw, "amount": str(raw["amount"])})
        observed_at = as_of or cast(
            datetime, connection.scalar(select(func.clock_timestamp()))
        )
        _policy_input(order.region, observed_at)
        _check_base_index(connection)
        policies = [
            dict(row)
            for row in connection.execute(
                select(m.policies)
                .where(
                    *self.authorization._policy_scope(
                        identity, order.region, observed_at
                    )
                )
                .order_by(m.policies.c.document_id, m.policies.c.version)
                .limit(51)
                .with_for_update(read=True)
            ).mappings()
        ]
        if len(policies) > 50:
            raise AnswerUnavailable("Authorized policy scope exceeds the limit")
        keys = [(p["document_id"], p["version"]) for p in policies]
        columns = [c for c in m.policy_chunks.c if c.name != "embedding"]
        chunks = [
            dict(row)
            for row in connection.execute(
                select(*columns)
                .where(
                    m.policy_chunks.c.index_id == DEFAULT_INDEX_ID,
                    tuple_(
                        m.policy_chunks.c.document_id, m.policy_chunks.c.version
                    ).in_(keys),
                )
                .order_by(
                    m.policy_chunks.c.document_id,
                    m.policy_chunks.c.version,
                    m.policy_chunks.c.ordinal,
                )
                .limit(151)
                .with_for_update(read=True)
            ).mappings()
        ]
        if len(chunks) > 150:
            raise AnswerUnavailable("Authorized evidence exceeds the limit")
        fingerprint = _fingerprint(
            {
                "identity": identity,
                "order": order,
                "policies": policies,
                "chunks": chunks,
            }
        )
        return Snapshot(identity, order, observed_at, policies, chunks, fingerprint)

    async def answer(
        self,
        token: str,
        order_id: str,
        query: str,
        *,
        include_draft: bool = False,
        csrf: str | None = None,
        as_of: datetime | None = None,
    ) -> AnswerResponse:
        """Historical time is trusted offline input; the HTTP route never accepts it."""
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise AuthzError(422, "INVALID_REQUEST")
        if type(include_draft) is not bool:
            raise AuthzError(422, "INVALID_REQUEST")
        initial = await asyncio.to_thread(
            self._snapshot, token, order_id, csrf=csrf, as_of=as_of
        )
        identity = initial.identity
        viewer = Viewer.model_validate(
            {
                "user_id": identity.user_id,
                "org_id": identity.org_id,
                "role": identity.role,
            }
        )
        finding, evidence, limitations, next_step = determine(
            order=initial.order,
            viewer=viewer,
            observed_at=initial.observed_at,
            query=query,
            policies=initial.policies,
            chunks=initial.chunks,
        )
        order = initial.order
        terminal = (
            f" Recorded delivery: {_stamp(order.delivered_at)}."
            if order.delivered_at is not None
            else (
                f" Recorded cancellation: {_stamp(order.cancelled_at)}."
                if order.cancelled_at is not None
                else " No delivery or cancellation is recorded."
            )
        )
        catalog = {
            "status": f"Order {order.id} has recorded status {order.status}.{terminal}",
            "promise": f"The recorded promise is {_stamp(order.promised_at)}.",
            "observation": (
                f"This finding uses observation time {_stamp(initial.observed_at)}."
            ),
            "determination": finding.reason,
            "next_step": next_step.text,
        }
        if limitations:
            catalog["limitations"] = "Limitations: " + " ".join(limitations)
        required = list(catalog)
        template_plan = DraftPlan(
            claim_order=cast(list[ClaimId], required),
            style="concise",
            citation_ids=finding.citation_ids,
        )
        template = Explanation(
            text=render_plan(template_plan, catalog), citation_ids=finding.citation_ids
        )
        draft = _empty_draft("not_requested")
        if include_draft:
            if finding.code == "insufficient_evidence":
                draft = _empty_draft("skipped")
            elif self.generator is None:
                draft = _empty_draft("not_configured")
            else:
                with span(
                    "model",
                    "model.generate",
                    attributes={
                        "prompt_version": PROMPT_VERSION,
                        "attempted": False,
                        "invocation_kind": "not_attempted",
                    },
                ) as observation:
                    started = time.monotonic()
                    try:
                        model_id = self.generator.model_id
                        if (
                            not isinstance(model_id, str)
                            or re.fullmatch(
                                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}", model_id
                            )
                            is None
                        ):
                            raise ValueError("Invalid provider identity")
                    except Exception:
                        raise AnswerUnavailable(
                            "Configured provider is unavailable"
                        ) from None
                    observation.attribute(
                        "model_version",
                        model_id if model_id == NOVA_MODEL_ID else "custom-adapter",
                    )
                    values: dict[str, Any] = {
                        "status": "unavailable",
                        "text": None,
                        "citation_ids": [],
                        "model_id": model_id,
                        "prompt_version": PROMPT_VERSION,
                        "attempts": 1,
                        "elapsed_ms": 0.0,
                        "input_tokens": None,
                        "output_tokens": None,
                        "cost_status": "unverified",
                    }
                    context = {
                        "contract_version": CONTRACT_VERSION,
                        "prompt_version": PROMPT_VERSION,
                        "question": query,
                        "observed_at": _stamp(initial.observed_at),
                        "claim_catalog": catalog,
                        "required_claim_ids": required,
                        "citation_ids": finding.citation_ids,
                        "evidence": [item.model_dump(mode="json") for item in evidence],
                    }
                    rehearsal = (
                        observation.owner is not None and observation.owner.rehearsal
                    )
                    invocation = (
                        "rehearsal"
                        if rehearsal
                        else (
                            "provider"
                            if isinstance(self.generator, BedrockGenerator)
                            else "unknown"
                        )
                    )
                    # Mark before awaiting so cancellation cannot masquerade as a
                    # call that never started. Explicit provider non-start wins below.
                    observation.attribute("attempted", True)
                    observation.attribute("invocation_kind", invocation)
                    try:
                        async with asyncio.timeout(8.5):
                            generated = await self.generator.generate(
                                copy.deepcopy(context)
                            )
                        if not isinstance(generated, GenerationResult):
                            raise GenerationRejected()
                        for count in (generated.input_tokens, generated.output_tokens):
                            if count is not None and (
                                type(count) is not int or not 0 <= count <= 2**31 - 1
                            ):
                                raise GenerationRejected()
                        if (
                            generated.output_tokens is not None
                            and generated.output_tokens > MAX_OUTPUT_TOKENS
                        ):
                            raise GenerationRejected()
                        try:
                            plan = DraftPlan.model_validate(
                                generated.plan.model_dump(), strict=True
                            )
                        except (ValidationError, AttributeError, TypeError):
                            raise GenerationRejected() from None
                        validate_plan(plan, required, finding.citation_ids)
                        if generated.model_id != model_id:
                            raise GenerationRejected()
                        values.update(
                            status="generated",
                            text=render_plan(plan, catalog),
                            citation_ids=list(finding.citation_ids),
                            input_tokens=generated.input_tokens,
                            output_tokens=generated.output_tokens,
                        )
                    except (TimeoutError, GenerationTimeout):
                        values["status"] = "timeout"
                    except (GenerationRejected, GenerationUnavailable) as error:
                        if not error.attempted:
                            values.update(_empty_draft("not_started").model_dump())
                        else:
                            values["status"] = (
                                "rejected"
                                if isinstance(error, GenerationRejected)
                                else "unavailable"
                            )
                    except Exception:
                        # Provider faults remain a visible failed attempt;
                        # neither error text nor an unchecked partial draft is returned.
                        values["status"] = "unavailable"
                    if values["attempts"]:
                        values["elapsed_ms"] = round(
                            (time.monotonic() - started) * 1000, 3
                        )
                    draft = Draft.model_validate(values)
                    observation.attribute("attempted", bool(values["attempts"]))
                    observation.attribute(
                        "invocation_kind",
                        invocation if values["attempts"] else "not_attempted",
                    )
                    observation.attribute("input_tokens", values["input_tokens"])
                    observation.attribute("output_tokens", values["output_tokens"])
                    if draft.status == "timeout":
                        observation.outcome("error", "model_timeout")
                    elif draft.status == "rejected":
                        observation.outcome("error", "model_rejected")
                    elif draft.status != "generated":
                        observation.outcome("unavailable", "model_unavailable")
        # Even safe partial-generation outcomes must not reveal stale facts.
        final = await asyncio.to_thread(
            self._snapshot, token, order_id, csrf=csrf, as_of=as_of
        )
        if final.fingerprint != initial.fingerprint:
            raise AnswerUnavailable("Answer context changed during processing")
        return AnswerResponse(
            contract_version=CONTRACT_VERSION,
            identity=viewer,
            order=order,
            observed_at=initial.observed_at,
            finding=finding,
            evidence=evidence,
            template=template,
            model_draft=draft,
            limitations=limitations,
            next_step=next_step,
            effects_performed=False,
        )
