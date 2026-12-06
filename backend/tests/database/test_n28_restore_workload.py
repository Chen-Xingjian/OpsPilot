"""Recovery-oracle fault tests; full archive restoration belongs to the CLI proof."""

from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.db.restore_workload import (
    RestoreWorkload,
    constraint_snapshots_match,
    prepare_source,
    record_post_backup_marker,
    resume_restored,
    snapshot,
    verify_restored,
)


def test_persisted_action_boundaries_resume_without_duplicate_effects(
    db: Engine,
) -> None:
    context = prepare_source(db, lambda _: None)
    original = snapshot(db)
    marker = record_post_backup_marker(db, context)
    assert marker["acknowledged_at"] >= marker["recorded_at"]
    observations: dict[str, Any] = {}
    with pytest.raises(ValueError, match="snapshot differs"):
        verify_restored(db, context, original, observations=observations)
    assert observations["status"] == "failed"
    assert observations["snapshot"]["tables"] != original["tables"]
    assert observations["mismatched_sections"] == ["tables"]
    # Reset only this proof marker to exercise the oracle's expected-state path.
    # This is not claimed as a pg_restore; the separate actual CLI does that.
    with db.begin() as connection:
        connection.execute(
            text("DELETE FROM n28_rehearsal_markers WHERE id=:id"), {"id": marker["id"]}
        )
    checked = verify_restored(db, context, original)
    assert checked["post_backup_acknowledged_write_absent"] is True
    result = resume_restored(db, context)
    assert result["totals"] == {"tickets": 2, "audits": 2}
    assert result["new_worker_processes"] == 2
    for phase, scenario in result["scenarios"].items():
        assert context.source_preparation[phase]["process_exit_code"] == -9
        assert scenario["after_recovery"]["tickets"] == 1
        assert scenario["after_recovery"]["audits"] == 1
        assert scenario["same_committed_replay"] is True
    assert result["business"]["denials"] == {
        "anonymous": 401,
        "analyst": 403,
        "cross_organization": 404,
        "cross_owner": 404,
    }
    assert snapshot(db) != original  # Resumption intentionally changed durable rows.


def test_snapshot_rejects_orphan_even_when_constraint_was_bypassed(db: Engine) -> None:
    with db.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role='replica'"))
        connection.execute(
            text(
                "INSERT INTO memberships(org_id,user_id,role) "
                "VALUES ('n28-missing-organization','syn-actor-a-01','service')"
            )
        )
    with pytest.raises(ValueError, match="Broken restored relationship"):
        snapshot(db)


def test_changed_money_fails_restore_oracle_before_business_read(db: Engine) -> None:
    original = snapshot(db)
    context = RestoreWorkload({}, "", {})
    context.lost_marker = {"id": "unit-test-expected-missing-marker"}
    with db.begin() as connection:
        connection.execute(
            text("UPDATE orders SET amount=amount+1 WHERE id='syn-order-000101'")
        )
    observations: dict[str, Any] = {}
    with pytest.raises(ValueError, match="snapshot differs"):
        verify_restored(db, context, original, observations=observations)
    assert observations["status"] == "failed"
    assert observations["snapshot"]["tables"] != original["tables"]
    assert observations["mismatched_sections"] == ["tables"]


ENUM_SOURCE = (
    "CHECK (role::text = ANY (ARRAY['service'::character varying, "
    "'analyst'::character varying]::text[]))"
)
ENUM_RESTORED = (
    "CHECK (role::text = ANY (ARRAY['service'::character varying::text, "
    "'analyst'::character varying::text]))"
)


@pytest.mark.parametrize(
    ("definition", "matches"),
    [
        (ENUM_RESTORED, True),
        (ENUM_SOURCE, True),
        (ENUM_RESTORED.replace("role::", "status::"), False),
        (ENUM_RESTORED.replace("'analyst'", "'admin'"), False),
        (ENUM_RESTORED.replace("::character varying", "::character(10)"), False),
        (ENUM_RESTORED.replace(" = ANY", " <> ALL"), False),
        (ENUM_RESTORED.replace("::character varying::text", "::text", 1), False),
        (ENUM_RESTORED.replace("])", ", 'admin'::character varying::text])"), False),
        (ENUM_RESTORED.replace(", 'analyst'::character varying::text", ""), False),
    ],
)
def test_only_proven_enum_cast_relocation_is_equivalent(
    definition: str, matches: bool
) -> None:
    before = {
        "name": "ck_memberships_role",
        "table_name": "memberships",
        "kind": "c",
        "validated": True,
        "definition": ENUM_SOURCE,
    }
    assert (
        constraint_snapshots_match([before], [{**before, "definition": definition}])
        is matches
    )
    assert not constraint_snapshots_match(
        [before], [{**before, "definition": definition, "validated": False}]
    )
    assert not constraint_snapshots_match(
        [before], [{**before, "definition": definition, "name": "different_constraint"}]
    )


def test_relaxed_actual_constraint_is_not_accepted_as_a_cast_rewrite(
    db: Engine,
) -> None:
    original = snapshot(db)
    context = RestoreWorkload({}, "", {})
    context.lost_marker = {"id": "unit-test-expected-missing-marker"}
    with db.begin() as connection:
        connection.execute(
            text("ALTER TABLE memberships DROP CONSTRAINT ck_memberships_role")
        )
        connection.execute(
            text(
                "ALTER TABLE memberships ADD CONSTRAINT ck_memberships_role "
                "CHECK(role IN ('service','analyst','admin','unapproved'))"
            )
        )
    observations: dict[str, Any] = {}
    with pytest.raises(ValueError, match="snapshot differs"):
        verify_restored(db, context, original, observations=observations)
    assert observations["constraint_semantics_match"] is False
    assert observations["mismatched_sections"] == ["constraints"]
    assert observations["snapshot"]["tables"] == original["tables"]


def test_public_metrics_execution_grant_fails_restore_oracle(db: Engine) -> None:
    original = snapshot(db)
    assert original["access"]["metrics_function"]["public_execute"] is False
    identity = original["access"]["metrics_function"]["identity"]
    assert len(identity) > 63 and identity.endswith(")")
    context = RestoreWorkload({}, "", {})
    context.lost_marker = {"id": "unit-test-expected-missing-marker"}
    with db.begin() as connection:
        connection.execute(
            text(
                "GRANT EXECUTE ON FUNCTION "
                "public.opspilot_service_metrics(text,text,date,date,date,date) "
                "TO PUBLIC"
            )
        )
    observations: dict[str, Any] = {}
    with pytest.raises(ValueError, match="privileges must not grant PUBLIC"):
        verify_restored(db, context, original, observations=observations)
    assert (
        observations["snapshot"]["access"]["metrics_function"]["public_execute"] is True
    )
    assert observations["mismatched_sections"] == ["access"]
    assert observations["snapshot"]["tables"] == original["tables"]
