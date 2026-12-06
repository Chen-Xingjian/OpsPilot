"""Aggregate facts from a restricted LOGIN; authority stays locked until disclosure."""

import hashlib
import json
import re
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

from sqlalchemy import Connection, Engine, select, text

from app.analytics.contracts import (
    CUTOFF,
    MAX_COHORT_ROWS,
    MAX_RESPONSE_BYTES,
    SCHEMA_VERSION,
    SMALL_COHORT,
    AnalyticsUnavailable,
    MetricQuery,
)
from app.analytics.local import FUNCTION
from app.answers.rules import _CHUNK_FIELDS, _POLICY_FIELDS, _source
from app.auth.store import SessionIdentity
from app.authz.policy import AGGREGATE_ROLES
from app.authz.service import AuthorizationService, AuthzError
from app.cloud.contracts import DatabaseTarget
from app.db import models as m
from app.retrieval.config import DEFAULT_INDEX_ID, SOURCE_MANIFEST_SHA256

Record = dict[str, Any]
_CALL = text(
    "SELECT public.opspilot_service_metrics(:token_hash,:region,"
    "CAST(:bs AS date),CAST(:be AS date),CAST(:cs AS date),CAST(:ce AS date))"
)


def _ratio(delayed: int, eligible: int) -> str | None:
    if not eligible:
        return None
    with localcontext() as context:
        context.prec = 40
        return format(
            (Decimal(delayed) / Decimal(eligible)).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            ),
            "f",
        )


def _period(query: MetricQuery, label: str, rows: list[Record]) -> Record:
    start = getattr(query, label + "_start")
    end = getattr(query, label + "_end")
    day = datetime.fromisoformat(start).date()
    stop = datetime.fromisoformat(end).date()
    selected = [row for row in rows if row.get("period") == label]
    if len(selected) != (stop - day).days:
        raise AnalyticsUnavailable()
    daily: list[Record] = []
    for row in selected:
        eligible, delayed = row.get("eligible_orders"), row.get("delayed_orders")
        if (
            row.get("day") != day.isoformat()
            or type(eligible) is not int
            or type(delayed) is not int
            or not 0 <= delayed <= eligible <= MAX_COHORT_ROWS
        ):
            raise AnalyticsUnavailable()
        daily.append(
            {
                "day": day.isoformat(),
                "eligible_orders": eligible,
                "delayed_orders": delayed,
                "delay_rate": _ratio(delayed, eligible),
            }
        )
        day += timedelta(days=1)
    eligible = sum(row["eligible_orders"] for row in daily)
    delayed = sum(row["delayed_orders"] for row in daily)
    if eligible > MAX_COHORT_ROWS:
        raise AnalyticsUnavailable()
    return {
        "start": start,
        "end": end,
        "eligible_orders": eligible,
        "delayed_orders": delayed,
        "delay_rate": _ratio(delayed, eligible),
        "status": "no_data"
        if not eligible
        else ("small_cohort" if eligible < SMALL_COHORT else "available"),
        "daily": daily,
    }


def _guidance(connection: Connection, identity: SessionIdentity, region: str) -> Record:
    gap: Record = {
        "status": "evidence_gap",
        "suggestions": [],
        "evidence": [],
        "message": (
            "Verified role-permitted guidance is unavailable. No cause or "
            "operational action is established."
        ),
    }
    try:
        frozen, chunks = _source()
    except (ValueError, OSError):
        return gap
    # A fixed shortlist of general access/version/evidence-gap guidance. It does
    # not borrow the service-only delay or escalation rules for an analyst.
    suffixes = ("05", "06") if region == "SG" else ("09", "11")
    policies = (
        connection.execute(
            select(m.policies)
            .where(
                *AuthorizationService._policy_scope(
                    identity, region, datetime.fromisoformat(CUTOFF)
                )
            )
            .order_by(m.policies.c.document_id, m.policies.c.version)
            .limit(50)
            .with_for_update(read=True)
        )
        .mappings()
        .all()
    )
    evidence = []
    for policy in policies:
        if not any(policy["document_id"].endswith("-" + suffix) for suffix in suffixes):
            continue
        key = (policy["document_id"], policy["version"])
        expected = frozen.get(key)
        if expected is None or any(
            policy[field] != expected[field] for field in _POLICY_FIELDS
        ):
            return gap
        expected_chunk = next(
            (
                c
                for c in chunks
                if (c["document_id"], c["version"]) == key and c["ordinal"] == 1
            ),
            None,
        )
        actual = (
            connection.execute(
                select(m.policy_chunks)
                .where(
                    m.policy_chunks.c.index_id == DEFAULT_INDEX_ID,
                    m.policy_chunks.c.document_id == key[0],
                    m.policy_chunks.c.version == key[1],
                    m.policy_chunks.c.ordinal == 1,
                )
                .with_for_update(read=True)
            )
            .mappings()
            .one_or_none()
        )
        if (
            expected_chunk is None
            or actual is None
            or any(actual[field] != expected_chunk[field] for field in _CHUNK_FIELDS)
        ):
            return gap
        if (
            len(actual["content"]) > 2000
            or len(policy["title"]) > 200
            or len(policy["source_path"]) > 200
        ):
            return gap
        evidence.append(
            {
                "citation_id": (
                    f"policy:{key[0]}:{key[1]}:{actual['citation_location']}"
                ),
                "document_id": key[0],
                "version": key[1],
                "title": policy["title"],
                "source_path": policy["source_path"],
                **{
                    field: actual[field]
                    for field in (
                        "citation_location",
                        "content",
                        "source_sha256",
                        "source_start_line",
                        "source_end_line",
                    )
                },
            }
        )
    if not evidence:
        return gap
    return {
        "status": "limited_scope_guidance",
        "evidence": evidence,
        "suggestions": [
            {
                "text": (
                    "Review the cited scope, time and evidence boundaries before "
                    "planning a separately authorized investigation."
                ),
                "citation_ids": [item["citation_id"] for item in evidence],
            }
        ],
        "message": (
            "Only general scope/time/evidence guidance is supported. No cited "
            "source establishes a carrier or warehouse cause."
        ),
    }


def reader_is_safe(connection: Connection) -> bool:
    """Check effective database privileges, including inherited/public rights."""
    return (
        connection.scalar(
            text("""
SELECT current_user=session_user AND NOT (r.rolsuper OR r.rolcreatedb OR
 r.rolcreaterole OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
 AND NOT EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members WHERE member=r.oid)
 AND NOT EXISTS(SELECT 1 FROM pg_catalog.pg_class c
   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
   AND (has_table_privilege(current_user,c.oid,
     'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
     OR has_any_column_privilege(current_user,c.oid,
       'SELECT,INSERT,UPDATE,REFERENCES')))
 AND NOT has_schema_privilege(current_user,'public','CREATE')
 AND NOT has_database_privilege(current_user,current_database(),'TEMP')
 AND has_function_privilege(current_user,:function,'EXECUTE')
FROM pg_catalog.pg_roles r WHERE r.rolname=current_user
"""),
            {"function": FUNCTION},
        )
        is True
    )


class AnalyticsService:
    def __init__(
        self,
        authorization: AuthorizationService,
        reader: Engine | None,
        *,
        container_target: DatabaseTarget | None = None,
    ) -> None:
        self.authorization = authorization
        self.reader = reader
        self.container_target = container_target
        if container_target is not None and (
            authorization.store.engine.url != container_target.app_url
            or reader is None
            or reader.url != container_target.reader_url
        ):
            raise ValueError(
                "Container analytics must use its validated runtime target"
            )

    def _read(self, token: str, query: MetricQuery) -> Record:
        owner = self.authorization.store.engine
        if self.reader is None or any(
            getattr(self.reader.url, field) != getattr(owner.url, field)
            for field in ("drivername", "host", "port", "database")
        ):
            raise AnalyticsUnavailable()
        if self.reader.url.host != "127.0.0.1" and self.container_target is None:
            raise AnalyticsUnavailable()
        with self.reader.begin() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            connection.execute(text("SET LOCAL lock_timeout = '1000ms'"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            safe = reader_is_safe(connection)
            if safe is not True:
                raise AnalyticsUnavailable()
            result = connection.scalar(
                _CALL,
                {
                    "token_hash": hashlib.sha256(token.encode()).hexdigest(),
                    "region": query.region,
                    "bs": query.baseline_start,
                    "be": query.baseline_end,
                    "cs": query.current_start,
                    "ce": query.current_end,
                },
            )
        if not isinstance(result, dict):
            raise AnalyticsUnavailable()
        return result

    def metrics(self, token: str, query: MetricQuery) -> Record:
        # Locks on live authority are held while the separate restricted reader
        # computes. Concurrent revoke/role changes serialize against disclosure.
        with self.authorization._transaction(token) as (connection, identity):
            if identity.role not in AGGREGATE_ROLES:
                raise AuthzError(403, "FORBIDDEN")
            raw = self._read(token, query)
            if any(
                raw.get(field) != getattr(identity, field)
                for field in ("user_id", "org_id", "role")
            ):
                raise AnalyticsUnavailable()
            rows = raw.get("rows")
            fingerprint = raw.get("snapshot_sha256")
            if (
                not isinstance(rows, list)
                or not 2 <= len(rows) <= 62
                or any(
                    not isinstance(row, dict)
                    or row.get("period") not in {"baseline", "current"}
                    for row in rows
                )
                or not isinstance(fingerprint, str)
                or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
            ):
                raise AnalyticsUnavailable()
            baseline = _period(query, "baseline", rows)
            current = _period(query, "current", rows)
            scoped_rows = raw.get("scoped_rows")
            if (
                type(scoped_rows) is not int
                or not 0 <= scoped_rows <= MAX_COHORT_ROWS
                or baseline["eligible_orders"] + current["eligible_orders"]
                > scoped_rows
            ):
                raise AnalyticsUnavailable()
            delta = None
            if baseline["eligible_orders"] and current["eligible_orders"]:
                with localcontext() as context:
                    context.prec = 40
                    difference = (
                        Decimal(current["delayed_orders"])
                        / Decimal(current["eligible_orders"])
                        - Decimal(baseline["delayed_orders"])
                        / Decimal(baseline["eligible_orders"])
                    ) * 100
                    delta = format(
                        difference.quantize(
                            Decimal("0.000001"), rounding=ROUND_HALF_UP
                        ),
                        "f",
                    )
                    if delta == "-0.000000":
                        delta = "0.000000"
            result = {
                "schema_version": SCHEMA_VERSION,
                "metric": query.metric,
                "identity": {
                    field: getattr(identity, field)
                    for field in ("user_id", "org_id", "role")
                },
                "scope": "own_orders"
                if identity.role == "service"
                else "organization_aggregate",
                "region": query.region,
                "currency": "SGD" if query.region == "SG" else "MYR",
                "group_by": query.group_by,
                "cutoff": CUTOFF,
                "data": {
                    "dataset_version": "synthetic-commerce-v1",
                    "source_manifest_sha256": "sha256:" + SOURCE_MANIFEST_SHA256,
                    "snapshot_sha256": "sha256:" + fingerprint,
                    "basis": "current_scoped_database",
                },
                "baseline": baseline,
                "current": current,
                "change_percentage_points": delta,
                "comparison_status": "no_data"
                if delta is None
                else (
                    "small_cohort"
                    if "small_cohort" in (baseline["status"], current["status"])
                    else "comparable"
                ),
                "limitations": [
                    (
                        "Counts use current scoped database rows and a fixed UTC "
                        "promise cutoff, not a reconstructed historical event log."
                    ),
                    (
                        "Cancelled orders are excluded; undelivered eligible orders "
                        "count as delayed. Empty denominators produce no rate."
                    ),
                    (
                        "Cohorts below 20 are small. Observed differences do not "
                        "establish statistical significance or causation."
                    ),
                    (
                        "No carrier, warehouse, monetary total, production outcome or "
                        "external action is established."
                    ),
                ],
                "guidance": _guidance(connection, identity, query.region),
                "model_status": "not_used",
            }
            if len(json.dumps(result).encode()) > MAX_RESPONSE_BYTES:
                raise AnalyticsUnavailable()
        return result
