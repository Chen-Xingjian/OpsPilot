"""Reviewed synthetic delay rules over verified, currently authorized evidence.

This pure decision boundary performs no authorization lookup, generation or effect.
The caller supplies one authorized snapshot and revalidates it before disclosure.
Intent selection deliberately supports a small English delivery/status vocabulary;
it is not a general language classifier or an injection-detection claim. Query text
never supplies facts, thresholds, policy identity or action authority.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from app.answers.contracts import (
    RULESET_VERSION,
    Evidence,
    Finding,
    NextStep,
    OrderFacts,
    Viewer,
)
from app.retrieval.config import DEFAULT_INDEX_ID, SOURCE_MANIFEST_SHA256
from app.retrieval.ingest import load_chunks

SOURCE = Path(__file__).resolve().parents[3] / "data/processed/n05"
# These are reviewed rule values, not parameters parsed from a question or model.
_THRESHOLDS = {
    ("syn-org-a", "syn-policy-a-01", 1): 24 * 3600,
    ("syn-org-a", "syn-policy-a-01", 2): 12 * 3600,
    ("syn-org-b", "syn-policy-b-01", 1): 48 * 3600,
    ("syn-org-b", "syn-policy-b-01", 2): 24 * 3600,
}
_FAMILIES = {"syn-org-a": "syn-policy-a-01", "syn-org-b": "syn-policy-b-01"}
_POLICY_FIELDS = (
    "document_id",
    "version",
    "org_id",
    "region",
    "acl_roles",
    "title",
    "status",
    "source_path",
    "source_sha256",
    "valid_from",
    "valid_to",
)
_CHUNK_FIELDS = (
    "index_id",
    "document_id",
    "version",
    "ordinal",
    "content",
    "content_sha256",
    "source_sha256",
    "citation_location",
    "source_start_line",
    "source_end_line",
)
_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "at",
        "available",
        "be",
        "can",
        "check",
        "current",
        "delayed",
        "delay",
        "delivery",
        "does",
        "eligible",
        "eligibility",
        "explain",
        "follow",
        "followup",
        "for",
        "has",
        "how",
        "i",
        "inquiry",
        "is",
        "it",
        "late",
        "may",
        "me",
        "my",
        "need",
        "of",
        "on",
        "order",
        "our",
        "parcel",
        "please",
        "policy",
        "promise",
        "promised",
        "propose",
        "qualify",
        "recorded",
        "request",
        "shipment",
        "should",
        "show",
        "status",
        "tell",
        "the",
        "this",
        "threshold",
        "time",
        "triage",
        "up",
        "we",
        "what",
        "when",
        "where",
        "why",
        "with",
        "waiting",
        "window",
        "whether",
    ]
)
_TOPIC = frozenset({"order", "parcel", "shipment", "delivery", "delay", "delayed"})
_INTENT = frozenset(
    {
        "status",
        "delay",
        "delayed",
        "late",
        "follow",
        "followup",
        "eligible",
        "eligibility",
        "threshold",
        "policy",
        "where",
        "promise",
        "promised",
    }
)
_LIMITATIONS = (
    "This determination supports only the reviewed synthetic SG delivery-delay rule.",
    "No ticket was created and no external action was performed.",
)


class _EvidenceGap(ValueError):
    """The supplied snapshot cannot support the reviewed rule."""


def _gap(reason: str) -> tuple[Finding, list[Evidence], list[str], NextStep]:
    return (
        Finding(
            code="insufficient_evidence",
            reason=reason,
            ruleset_version=RULESET_VERSION,
            elapsed_seconds=None,
            threshold_seconds=None,
            citation_ids=[],
        ),
        [],
        list(_LIMITATIONS),
        NextStep(
            kind="manual_review",
            text=(
                "Request human investigation of the evidence gap. "
                "No ticket has been created."
            ),
        ),
    )


def _utc(value: object) -> bool:
    return isinstance(value, datetime) and value.utcoffset() == timedelta(0)


def _supported_query(query: str) -> bool:
    if not isinstance(query, str) or not 1 <= len(query) <= 2000:
        return False
    normalized = query.strip().lower()
    if re.fullmatch(r"[a-z\s?.,-]+", normalized) is None:
        return False
    words = set(re.findall(r"[a-z]+", normalized))
    return words <= _WORDS and bool(words & _TOPIC) and bool(words & _INTENT)


def _source() -> tuple[dict[tuple[str, int], dict[str, Any]], list[dict[str, Any]]]:
    # Validate the exact captured metadata bytes as well as load_chunks' verified
    # source/paragraph derivation. No copied literal source hash can drift apart.
    manifest_bytes = (SOURCE / "manifest.json").read_bytes()
    if hashlib.sha256(manifest_bytes).hexdigest() != SOURCE_MANIFEST_SHA256:
        raise _EvidenceGap("The frozen policy source cannot be verified.")
    manifest = json.loads(manifest_bytes)
    metadata_bytes = (SOURCE / "policies.jsonl").read_bytes()
    if (
        "sha256:" + hashlib.sha256(metadata_bytes).hexdigest()
        != manifest["hashes"]["policies.jsonl"]
    ):
        raise _EvidenceGap("The frozen policy metadata cannot be verified.")
    documents = {}
    for line in metadata_bytes.splitlines():
        row = json.loads(line)
        for field in ("valid_from", "valid_to"):
            row[field] = datetime.fromisoformat(row[field]) if row[field] else None
        documents[(row["document_id"], row["version"])] = row
    return documents, load_chunks(SOURCE)


def _verified(
    viewer: Viewer,
    region: str,
    observed_at: datetime,
    policies: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[Evidence], int]:
    if not policies or len(policies) > 50 or len(chunks) > 150:
        raise _EvidenceGap(
            "A complete bounded set of applicable policy evidence is unavailable."
        )
    frozen, frozen_chunks = _source()
    active: dict[tuple[str, int], dict[str, Any]] = {}
    for policy in policies:
        document, version = policy.get("document_id"), policy.get("version")
        if not isinstance(document, str) or type(version) is not int:
            raise _EvidenceGap("Policy identity is missing or invalid.")
        key = (document, version)
        expected = frozen.get(key)
        if key in active or expected is None:
            raise _EvidenceGap(
                "Policy evidence is duplicated, conflicting or unmapped."
            )
        if any(policy.get(field) != expected[field] for field in _POLICY_FIELDS):
            raise _EvidenceGap("Policy metadata differs from the reviewed source.")
        start, end = policy["valid_from"], policy["valid_to"]
        if (
            policy["org_id"] != viewer.org_id
            or policy["region"] != region
            or viewer.role not in policy["acl_roles"]
            or policy["status"] != "published"
            or not _utc(start)
            or (end is not None and not _utc(end))
            or not (start <= observed_at and (end is None or observed_at < end))
        ):
            raise _EvidenceGap(
                "Policy evidence is outside the current authorized effective scope."
            )
        active[key] = policy
    # Do not accept one ranked fragment while silently omitting an applicable
    # conflicting/changed source. The service supplies complete authorized rows.
    expected_chunks = {
        (c["document_id"], c["version"], c["ordinal"]): c
        for c in frozen_chunks
        if (c["document_id"], c["version"]) in active
    }
    actual_chunks: dict[tuple[str, int, int], dict[str, Any]] = {}
    for chunk in chunks:
        document = chunk.get("document_id")
        version, ordinal = chunk.get("version"), chunk.get("ordinal")
        if (
            not isinstance(document, str)
            or type(version) is not int
            or type(ordinal) is not int
        ):
            raise _EvidenceGap("Policy passage identity is invalid.")
        chunk_key = (document, version, ordinal)
        expected = expected_chunks.get(chunk_key)
        if chunk_key in actual_chunks or expected is None:
            raise _EvidenceGap(
                "Policy passages are duplicated, unexpected or outside scope."
            )
        if any(
            type(chunk.get(field)) is not type(expected[field])
            or chunk.get(field) != expected[field]
            for field in _CHUNK_FIELDS
        ):
            raise _EvidenceGap(
                "Policy passage content or citation provenance has changed."
            )
        if chunk["index_id"] != DEFAULT_INDEX_ID:
            raise _EvidenceGap("The policy passage index is incompatible.")
        actual_chunks[chunk_key] = chunk
    if actual_chunks.keys() != expected_chunks.keys():
        raise _EvidenceGap("The applicable policy passage set is incomplete.")
    family = _FAMILIES.get(viewer.org_id)
    selected = [p for (doc, _), p in active.items() if doc == family]
    if len(selected) != 1:
        raise _EvidenceGap("Exactly one applicable reviewed delay policy is required.")
    policy = selected[0]
    threshold = _THRESHOLDS.get(
        (viewer.org_id, policy["document_id"], policy["version"])
    )
    if threshold is None:
        raise _EvidenceGap("This policy version has no reviewed delay rule.")
    evidence = []
    for ordinal, location in ((1, "P01"), (2, "P02")):
        chunk = actual_chunks[(policy["document_id"], policy["version"], ordinal)]
        if chunk["citation_location"] != location:
            raise _EvidenceGap("The required rule paragraphs cannot be verified.")
        evidence.append(
            Evidence(
                evidence_id=f"policy:{policy['document_id']}:{policy['version']}:{location}",
                **{
                    key: policy[key]
                    for key in (
                        "document_id",
                        "version",
                        "source_sha256",
                        "title",
                        "source_path",
                        "region",
                        "valid_from",
                        "valid_to",
                    )
                },
                **{
                    key: chunk[key]
                    for key in (
                        "citation_location",
                        "content",
                        "content_sha256",
                        "source_start_line",
                        "source_end_line",
                    )
                },
            )
        )
    return policy, evidence, threshold


def determine(
    *,
    order: OrderFacts,
    viewer: Viewer,
    observed_at: datetime,
    query: str,
    policies: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
) -> tuple[Finding, list[Evidence], list[str], NextStep]:
    """Explain an authorized snapshot without granting access or performing effects.

    elapsed_seconds is floor(observation minus promise), including negative values.
    The eligibility comparison uses the full timedelta, never this display value.
    Even terminal orders require verified mapped evidence for policy conclusions.
    """
    if not _supported_query(query):
        return _gap(
            "This question is outside the supported delivery/status inquiry scope."
        )
    timestamps = (observed_at, order.created_at, order.promised_at)
    terminal = (order.delivered_at, order.cancelled_at)
    if (
        not all(_utc(value) for value in timestamps)
        or any(value is not None and not _utc(value) for value in terminal)
        or order.created_at > order.promised_at
        or order.created_at > observed_at
        or (order.status == "delivered") != (order.delivered_at is not None)
        or (order.status == "cancelled") != (order.cancelled_at is not None)
        or any(
            value is not None and not order.created_at <= value <= observed_at
            for value in terminal
        )
    ):
        return _gap(
            "The order timestamps or state cannot support a consistent observation."
        )
    if order.region != "SG" or viewer.org_id not in _FAMILIES:
        return _gap("No reviewed delay rule is mapped to this organization and region.")
    try:
        _, evidence, threshold = _verified(
            viewer, order.region, observed_at, policies, chunks
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        reason = (
            str(error)
            if isinstance(error, _EvidenceGap)
            else "The frozen policy evidence cannot be verified."
        )
        return _gap(reason)
    elapsed = observed_at - order.promised_at
    seconds = elapsed.days * 86400 + elapsed.seconds
    code: Literal["informational", "follow_up_available"] = "informational"
    if order.status == "delivered":
        assert order.delivered_at is not None
        timing = "after" if order.delivered_at > order.promised_at else "at or before"
        reason = (
            f"The order was delivered {timing} its recorded promise. "
            "This undelivered-order follow-up rule does not apply."
        )
    elif order.status == "cancelled":
        reason = (
            "The order is cancelled. This delivery-delay follow-up rule does not apply."
        )
    elif elapsed < timedelta(0):
        reason = (
            "The recorded promise is still in the future at the observation time. "
            "No delay follow-up is proposed."
        )
    elif elapsed < timedelta(seconds=threshold):
        reason = (
            f"The undelivered order is below the reviewed {threshold // 3600}-hour "
            "follow-up threshold. No delay follow-up is proposed."
        )
    else:
        code = "follow_up_available"
        reason = (
            "The undelivered, non-cancelled order meets the reviewed "
            f"{threshold // 3600}-hour threshold for a proposed mock delay follow-up."
        )
    next_step = NextStep(
        kind="proposed_follow_up" if code == "follow_up_available" else "none",
        text=(
            "A mock delay follow-up may be proposed. A separate authorized "
            "confirmation and execution step is required; no ticket has been created."
            if code == "follow_up_available"
            else (
                "No delay follow-up is proposed under this rule. "
                "No ticket has been created."
            )
        ),
    )
    return (
        Finding(
            code=code,
            reason=reason,
            ruleset_version=RULESET_VERSION,
            elapsed_seconds=seconds,
            threshold_seconds=threshold,
            citation_ids=[item.evidence_id for item in evidence],
        ),
        evidence,
        list(_LIMITATIONS),
        next_step,
    )
