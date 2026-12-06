"""Synthetic backup oracles and persisted-action recovery in owned databases.

This host-only helper is called by the owned restore laboratory and isolated
PostgreSQL tests. It accepts no customer data or external-effect implementation.
Credential-bearing context stays in memory and is never an evidence record.
"""

import hashlib
import re
import selectors
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Engine, func, inspect, select, text

from app.agent.lab import child_environment, worker_once
from app.agent.store import RunStore
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.migrate import ROOT, current, local_url
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions
from app.tickets.service import TicketService

type Record = dict[str, Any]
MARKERS = "n28_rehearsal_markers"
ORDER = "syn-order-000101"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


@dataclass(repr=False)
class RestoreWorkload:
    """Sensitive synthetic continuation material; never serialize this object."""

    tokens: dict[tuple[str, str], str] = field(repr=False)
    csrf: str = field(repr=False)
    scenarios: dict[str, Record] = field(repr=False)
    source_preparation: Record = field(default_factory=dict)
    backup_marker: Record = field(default_factory=dict)
    lost_marker: Record = field(default_factory=dict)


def _identifier(name: str) -> str:
    require(
        re.fullmatch(r"[a-z_][a-z0-9_]*", name) is not None, "Unexpected identifier"
    )
    return '"' + name + '"'


def _access_snapshot(connection: Connection) -> Record:
    """Default-expanded ACLs use role names, never database-specific OIDs."""
    objects = [
        dict(row)
        for row in connection.execute(
            text(
                "WITH objects AS ("
                "SELECT 'schema' AS kind,n.nspname::text AS identity,"
                "n.nspowner AS owner,"
                "n.nspacl AS acl,'n'::\"char\" AS aclkind,"
                "NULL::boolean AS security_definer,NULL::text[] AS settings "
                "FROM pg_namespace n WHERE n.nspname='public' "
                "UNION ALL "
                "SELECT 'relation',n.nspname||'.'||c.relname,c.relowner,c.relacl,"
                "(CASE WHEN c.relkind='S' THEN 's' ELSE 'r' END)::\"char\","
                "NULL::boolean,NULL::text[] FROM pg_class c "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f') "
                "UNION ALL "
                "SELECT 'function',n.nspname||'.'||p.proname||'('||"
                "pg_get_function_identity_arguments(p.oid)||')',p.proowner,p.proacl,"
                "'f'::\"char\",p.prosecdef,p.proconfig FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'"
                ") SELECT kind,identity,pg_get_userbyid(owner) AS owner,"
                "security_definer,settings,COALESCE((SELECT jsonb_agg("
                "jsonb_build_object('grantor',pg_get_userbyid(a.grantor),"
                "'grantee',CASE WHEN a.grantee=0 THEN 'PUBLIC' "
                "ELSE pg_get_userbyid(a.grantee) END,'privilege',a.privilege_type,"
                "'grantable',a.is_grantable) ORDER BY "
                "pg_get_userbyid(a.grantor),CASE WHEN a.grantee=0 THEN 'PUBLIC' "
                "ELSE pg_get_userbyid(a.grantee) END,a.privilege_type,a.is_grantable) "
                "FROM aclexplode(COALESCE(acl,acldefault(aclkind,owner))) a),"
                "'[]'::jsonb) AS grants FROM objects ORDER BY kind,identity"
            )
        ).mappings()
    ]
    require(
        len({(item["kind"], item["identity"]) for item in objects}) == len(objects),
        "Duplicate or truncated access object identity",
    )
    metrics = [
        item
        for item in objects
        if item["kind"] == "function"
        and item["identity"].startswith("public.opspilot_service_metrics(")
    ]
    require(len(metrics) == 1, "Expected exactly one metrics function")
    critical = metrics[0]
    return {
        "objects": objects,
        "metrics_function": {
            "identity": critical["identity"],
            "owner": critical["owner"],
            "security_definer": critical["security_definer"],
            "settings": critical["settings"],
            "public_execute": any(
                grant["grantee"] == "PUBLIC" and grant["privilege"] == "EXECUTE"
                for grant in critical["grants"]
            ),
        },
        "scope": (
            "Default-expanded catalog ACLs for public schema, relations and functions; "
            "not a live cloud role-membership or identity-revocation audit"
        ),
    }


def snapshot(engine: Engine) -> Record:
    """Independently fingerprint every public table before any recovery writes."""
    local_url(engine.url.render_as_string(hide_password=False))
    inspector = inspect(engine)
    tables: Record = {}
    relationships: Record = {}
    with engine.connect() as connection:
        connection.execute(text("SET LOCAL statement_timeout = '15s'"))
        connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        for name in sorted(inspector.get_table_names(schema="public")):
            table = "public." + _identifier(name)
            rows = list(
                connection.execute(
                    text(f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1")
                ).scalars()
            )
            timestamp_columns = list(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name=:name "
                        "AND data_type IN ('timestamp with time zone', "
                        "'timestamp without time zone') ORDER BY column_name"
                    ),
                    {"name": name},
                ).scalars()
            )
            latest = {
                column: connection.scalar(
                    text(f"SELECT MAX({_identifier(column)})::text FROM {table}")
                )
                for column in timestamp_columns
            }
            tables[name] = {
                "count": len(rows),
                "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
                "latest_timestamps": latest,
            }
            for foreign in inspector.get_foreign_keys(name, schema="public"):
                require(
                    foreign["referred_schema"] in (None, "public"),
                    "Unexpected relationship outside the proof schema",
                )
                columns = foreign["constrained_columns"]
                referred = foreign["referred_columns"]
                require(len(columns) == len(referred) > 0, "Invalid relationship")
                nonnull = " AND ".join(
                    f"c.{_identifier(column)} IS NOT NULL" for column in columns
                )
                match = " AND ".join(
                    f"c.{_identifier(a)}=p.{_identifier(b)}"
                    for a, b in zip(columns, referred, strict=True)
                )
                parent = "public." + _identifier(foreign["referred_table"])
                violations = int(
                    connection.scalar(
                        text(
                            f"SELECT COUNT(*) FROM {table} c WHERE {nonnull} "
                            f"AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {match})"
                        )
                    )
                    or 0
                )
                relationships[str(foreign["name"])] = {
                    "table": name,
                    "columns": columns,
                    "parent": foreign["referred_table"],
                    "parent_columns": referred,
                    "violations": violations,
                }
        constraints = [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT c.conname AS name,t.relname AS table_name, "
                    "c.contype AS kind,c.convalidated AS validated, "
                    "pg_get_constraintdef(c.oid,true) AS definition "
                    "FROM pg_constraint c JOIN pg_class t ON c.conrelid=t.oid "
                    "JOIN pg_namespace n ON t.relnamespace=n.oid "
                    "WHERE n.nspname='public' ORDER BY t.relname,c.conname"
                )
            ).mappings()
        ]
        require(all(c["validated"] for c in constraints), "Unvalidated constraint")
        require(
            all(r["violations"] == 0 for r in relationships.values()),
            "Broken restored relationship",
        )
        return {
            "schema_revision": current(connection),
            "tables": tables,
            "relationships": relationships,
            "constraints": constraints,
            "proof_only_table": MARKERS,
            "access": _access_snapshot(connection),
        }


def _marker(engine: Engine, identifier: str) -> Record:
    with engine.begin() as connection:
        recorded = connection.execute(
            text(
                f"INSERT INTO {MARKERS}(id,recorded_at) "
                "VALUES (:identifier,clock_timestamp()) RETURNING recorded_at"
            ),
            {"identifier": identifier},
        ).scalar_one()
    with engine.connect() as connection:
        acknowledged = connection.scalar(select(func.clock_timestamp()))
    if acknowledged is None:
        raise ValueError("Marker acknowledgement missing")
    return {
        "id": identifier,
        "recorded_at": recorded.isoformat(),
        "acknowledged_at": acknowledged.isoformat(),
        "meaning": "Recorded before commit, acknowledged after commit; not commit time",
    }


def _facts(engine: Engine, run_id: str) -> Record:
    """Direct SQL oracle independent of the action's returned success value."""
    with engine.connect() as connection:
        counts = {
            name: int(
                connection.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.run_id == run_id)
                )
                or 0
            )
            for name, table in {
                "tickets": m.tickets,
                "audits": m.audits,
                "intents": m.intents,
            }.items()
        }
        result = dict(
            connection.execute(select(m.results).where(m.results.c.run_id == run_id))
            .mappings()
            .one()
        )
        facts: Record = {
            **counts,
            "result_status": result["status"],
            "ticket_id": result["ticket_id"],
            "audit_event_id": result["audit_event_id"],
            "action_events": int(
                connection.scalar(
                    select(func.count())
                    .select_from(m.events)
                    .where(
                        m.events.c.run_id == run_id,
                        m.events.c.kind == "action_committed",
                    )
                )
                or 0
            ),
            "consumed": int(
                connection.scalar(
                    select(func.count())
                    .select_from(m.confirmations)
                    .where(
                        m.confirmations.c.run_id == run_id,
                        m.confirmations.c.consumed_at.is_not(None),
                    )
                )
                or 0
            ),
            "run_status": connection.scalar(
                select(m.runs.c.status).where(m.runs.c.id == run_id)
            ),
        }
        if result["status"] == "committed":
            ticket = (
                connection.execute(
                    select(m.tickets).where(m.tickets.c.id == result["ticket_id"])
                )
                .mappings()
                .one()
            )
            audit = (
                connection.execute(
                    select(m.audits).where(m.audits.c.id == result["audit_event_id"])
                )
                .mappings()
                .one()
            )
            event = (
                connection.execute(
                    select(m.events).where(
                        m.events.c.run_id == run_id,
                        m.events.c.sequence == result["event_sequence"],
                    )
                )
                .mappings()
                .one()
            )
            require(
                ticket["confirmation_id"]
                == audit["confirmation_id"]
                == result["confirmation_id"]
                and ticket["run_id"] == audit["run_id"] == event["run_id"] == run_id
                and audit["details"]["ticket_id"] == ticket["id"]
                and event["kind"] == "action_committed",
                "Committed effect relationships are inconsistent",
            )
        return facts


def _kill_at_boundary(engine: Engine, phase: str) -> int:
    process = subprocess.Popen(
        [sys.executable, "-m", "app.tickets.lab_worker", "--pause", phase],
        cwd=ROOT,
        env=child_environment(engine),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        require(process.stdout is not None, "Missing worker channel")
        assert process.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            if not selector.select(timeout=20):
                raise TimeoutError("Worker did not reach the commit boundary")
            require(
                process.stdout.readline().strip() == f"Paused {phase}.",
                "Worker stopped before the declared boundary",
            )
        process.kill()
        code = process.wait(timeout=5)
        require(code == -9, "Worker death was not observed")
        return code
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()


def prepare_source(
    engine: Engine, emit: Callable[[str], None] = print
) -> RestoreWorkload:
    """Require a fresh owned current-schema database with frozen fixtures loaded."""
    local_url(engine.url.render_as_string(hide_password=False))
    with engine.begin() as connection:
        require(current(connection) == "0009_operational_metrics", "Unexpected schema")
        for table in (m.runs, m.sessions, m.tickets, m.audits):
            require(
                connection.scalar(select(func.count()).select_from(table)) == 0,
                "The source must contain only fresh fixtures",
            )
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
        connection.execute(
            text(
                f"CREATE TABLE {MARKERS} (id text PRIMARY KEY, "
                "recorded_at timestamptz NOT NULL)"
            )
        )
    runs = RunStore(AuthorizationService(SessionStore(engine)))
    service = TicketService(runs)
    scenarios: dict[str, Record] = {}
    preparation: Record = {}
    # Leave the pending lease last; a generic worker must never consume it
    # while preparing another scenario after the lease expires naturally.
    for phase in ("after_commit", "before_commit"):
        run_id = str(
            runs.enqueue(
                token,
                order_id=ORDER,
                query="Why is my delivery delayed?",
                request_key="n28-restore-" + phase,
                csrf=csrf,
            )["run_id"]
        )
        worker_once(engine, "n28-prepare-" + phase)
        proposal = service.draft(
            token,
            run_id,
            category="delivery_follow_up",
            summary="Review the synthetic delayed delivery after recovery.",
            csrf=csrf,
        )
        arguments = {
            "draft_id": str(proposal["draft_id"]),
            "payload_hash": str(proposal["payload_hash"]),
            "credential": str(proposal["confirmation_token"]),
            "idempotency_key": "n28-restore-" + phase,
            "csrf": csrf,
        }
        require(
            service.confirm(token, run_id, **arguments)["status"] == "queued",
            "Synthetic confirmed intent was not queued",
        )
        code = _kill_at_boundary(engine, phase)
        facts = _facts(engine, run_id)
        expected = 1 if phase == "after_commit" else 0
        require(
            all(
                facts[k] == expected
                for k in ("tickets", "audits", "action_events", "consumed")
            ),
            "Killed worker produced unexpected effects",
        )
        require(
            facts["result_status"] == ("committed" if expected else "pending"),
            "Killed worker result is inconsistent",
        )
        scenarios[phase] = {"run_id": run_id, "arguments": arguments}
        preparation[phase] = {"process_exit_code": code, "after_kill": facts}
        emit(f"Prepared {phase}: actual worker killed; persisted state checked.")
    context = RestoreWorkload(tokens, csrf, scenarios, preparation)
    context.backup_marker = _marker(engine, "backup-watermark")
    return context


def record_post_backup_marker(engine: Engine, context: RestoreWorkload) -> Record:
    """Commit one explicit proof-only write after the archive was captured."""
    require(not context.lost_marker, "Post-backup marker already recorded")
    context.lost_marker = _marker(engine, "post-backup-acknowledged")
    return context.lost_marker


def business_checks(engine: Engine, context: RestoreWorkload) -> Record:
    """Recreate service/session objects against restored rows, checking scope."""
    authority = AuthorizationService(SessionStore(engine))
    token = context.tokens[("syn-org-a", "service")]
    order = authority.order(token, ORDER)
    require(
        str(order["amount"]) == "1168.01" and order["currency"] == "SGD",
        "Restored order differs from the frozen fixture oracle",
    )
    denied = {}
    for name, actor, order_id, status in (
        ("anonymous", "", ORDER, 401),
        ("analyst", context.tokens[("syn-org-a", "analyst")], ORDER, 403),
        ("cross_organization", context.tokens[("syn-org-b", "service")], ORDER, 404),
        ("cross_owner", token, "syn-order-000001", 404),
    ):
        try:
            authority.order(actor, order_id)
        except AuthzError as error:
            require(error.status_code == status, "Unexpected restored denial")
            denied[name] = error.status_code
        else:
            raise ValueError("Restored authorization unexpectedly allowed access")
    return {
        "status": "passed",
        "order": {
            "id": ORDER,
            "amount": str(order["amount"]),
            "currency": order["currency"],
        },
        "denials": denied,
        "scope": (
            "Fresh service objects using restored synthetic sessions; "
            "not live identity fencing"
        ),
    }


def _enum_check(definition: str) -> tuple[str, tuple[str, ...]] | None:
    """Recognize only the observed PostgreSQL text-array enum cast rewrite.

    pg_dump/pg_restore can move an unconstrained varchar-to-text array cast
    onto each varchar literal. Values, column, operator and all other syntax
    remain strict; unknown expressions receive no normalization.
    """
    parsed = re.fullmatch(
        r"CHECK \(([a-z_][a-z0-9_]*)::text = ANY "
        r"\(ARRAY\[([^\[\]]+)\](::text\[\])?\)\)",
        definition,
    )
    if parsed is None:
        return None
    literal = r"'([A-Za-z0-9_]+)'::character varying"
    if parsed[3] is None:
        literal += r"::text"
    values = []
    for item in parsed[2].split(", "):
        match = re.fullmatch(literal, item)
        if match is None:
            return None
        values.append(match[1])
    return parsed[1], tuple(values)


def constraint_snapshots_match(expected: list[Record], observed: list[Record]) -> bool:
    """Keep identities and semantics, accepting only one proven cast relocation."""
    if len(expected) != len(observed):
        return False
    for before, after in zip(expected, observed, strict=True):
        if before == after:
            continue
        if before.get("kind") != "c" or {
            k: v for k, v in before.items() if k != "definition"
        } != {k: v for k, v in after.items() if k != "definition"}:
            return False
        old = _enum_check(str(before.get("definition", "")))
        new = _enum_check(str(after.get("definition", "")))
        if old is None or old != new:
            return False
    return True


def verify_restored(
    engine: Engine,
    context: RestoreWorkload,
    expected: Record,
    observations: Record | None = None,
) -> Record:
    """Verify restored data before writes, preserving safe failure observations."""
    if observations is None:
        observations = {}
    observations["status"] = "failed"
    require(bool(context.lost_marker), "Missing acknowledged post-backup marker")
    observed = snapshot(engine)
    observations["snapshot"] = observed
    observations["raw_snapshot_equal"] = observed == expected
    same_constraints = constraint_snapshots_match(
        expected["constraints"], observed["constraints"]
    )
    mismatch = [
        name
        for name in sorted(set(expected) | set(observed))
        if name != "constraints" and expected.get(name) != observed.get(name)
    ]
    if not same_constraints:
        mismatch.append("constraints")
    observations["mismatched_sections"] = mismatch
    observations["constraint_semantics_match"] = same_constraints
    observations["constraint_definition_rewrites"] = [
        {"before": before, "after": after}
        for before, after in zip(
            expected["constraints"], observed["constraints"], strict=False
        )
        if before != after
    ]
    observations["snapshot_matches"] = not mismatch
    require(
        expected["access"]["metrics_function"]["public_execute"] is False
        and observed["access"]["metrics_function"]["public_execute"] is False,
        "Metrics function privileges must not grant PUBLIC execution",
    )
    require(not mismatch, "Restored data/schema snapshot differs from backup")
    with engine.connect() as connection:
        markers = dict(
            connection.execute(
                text(f"SELECT id,recorded_at FROM {MARKERS} ORDER BY id")
            )
            .tuples()
            .all()
        )
    require(
        set(markers) == {context.backup_marker["id"]},
        "Post-backup write unexpectedly restored or backup watermark lost",
    )
    require(
        markers[context.backup_marker["id"]].isoformat()
        == context.backup_marker["recorded_at"],
        "Restored watermark changed",
    )
    observations.update(
        restored_watermark=context.backup_marker,
        post_backup_acknowledged_write_absent=True,
        business=business_checks(engine, context),
        status="passed",
    )
    return observations


def resume_restored(
    engine: Engine, context: RestoreWorkload, observations: Record | None = None
) -> Record:
    """Wait natural lease expiry and start real workers without state surgery."""
    if observations is None:
        observations = {}
    scenarios: Record = {}
    observations.update(
        status="failed",
        stage="waiting_original_lease",
        scenarios=scenarios,
        new_worker_processes=0,
        lease_clock_modified=False,
        real_customer_effects=False,
        model_calls=0,
    )
    token = context.tokens[("syn-org-a", "service")]
    runs = RunStore(AuthorizationService(SessionStore(engine)))
    service = TicketService(runs)
    pending = context.scenarios["before_commit"]["run_id"]
    deadline = time.monotonic() + 15
    while True:
        with engine.connect() as connection:
            live = connection.scalar(
                select(func.count())
                .select_from(m.jobs)
                .where(
                    m.jobs.c.run_id == pending,
                    m.jobs.c.status == "leased",
                    m.jobs.c.lease_until > func.clock_timestamp(),
                )
            )
        if not live:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Original restored lease did not expire")
        time.sleep(0.1)
    observations["stage"] = "restarting_worker"
    worker_once(engine, "n28-restored-worker")
    observations["new_worker_processes"] = 1
    worker_once(engine, "n28-restarted-idle-worker")
    observations["new_worker_processes"] = 2
    for phase, scenario in context.scenarios.items():
        run_id = scenario["run_id"]
        facts = _facts(engine, run_id)
        observations["stage"] = "checking_" + phase
        scenarios[phase] = {"status": "failed", "after_recovery": facts}
        require(
            all(
                facts[k] == 1
                for k in ("tickets", "audits", "action_events", "intents", "consumed")
            ),
            "Resumed work must have exactly one matching effect",
        )
        require(
            facts["result_status"] == "committed"
            and facts["run_status"] == "completed",
            "Resumed work did not complete",
        )
        if phase == "after_commit":
            require(
                facts == context.source_preparation[phase]["after_kill"],
                "Already committed effect changed after restart",
            )
        replay = service.confirm(token, run_id, **scenario["arguments"])
        require(
            replay["status"] == "committed"
            and replay["ticket_id"] == facts["ticket_id"],
            "Committed confirmation replay changed its effect",
        )
        require(_facts(engine, run_id) == facts, "Replay duplicated effect")
        scenarios[phase] = {
            "status": "passed",
            "after_recovery": facts,
            "same_committed_replay": True,
        }
    with engine.connect() as connection:
        totals = {
            name: int(connection.scalar(select(func.count()).select_from(table)) or 0)
            for name, table in {"tickets": m.tickets, "audits": m.audits}.items()
        }
    observations["totals"] = totals
    require(totals == {"tickets": 2, "audits": 2}, "Unexpected global effect count")
    observations["stage"] = "business_recheck"
    observations["business"] = business_checks(engine, context)
    observations.update(status="passed", stage="completed")
    return observations
