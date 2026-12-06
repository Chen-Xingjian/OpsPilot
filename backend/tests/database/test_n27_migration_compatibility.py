"""Detect repeated DDL, data changes and lost authorization across schema upgrade."""

from typing import Any

import pytest
from sqlalchemy import Engine

from app.db.rollback_proof import (
    CURRENT_SCHEMA,
    PREVIOUS_SCHEMA,
    exercise,
    schema_snapshot,
)


def test_additive_migration_once_and_old_authorized_surface(empty_db: Engine) -> None:
    report: dict[str, Any] = {}
    exercise(empty_db, report)
    assert report["status"] == "passed"
    assert report["before"]["schema_revision"] == PREVIOUS_SCHEMA
    assert report["after_upgrade"]["schema_revision"] == CURRENT_SCHEMA
    assert report["concurrent_migrations"]["waiting_processes_observed"] == 2
    assert len(report["concurrent_migrations"]["processes"]) == 2
    assert report["concurrent_migrations"]["all_processes_reaped"] is True
    assert report["observed_create_function_statements"] == 1
    assert report["after_upgrade"] == report["after_repeat"]
    assert report["after_repeat"] == report["after_service_recreation"]
    assert report["old_surface_before"] == report["old_surface_after"]
    assert report["old_surface_after"] == report["old_surface_recreated"]
    assert report["old_surface_after"]["denials"] == {
        "same_org_other_owner": {"status_code": 404, "code": "NOT_FOUND"},
        "other_org": {"status_code": 404, "code": "NOT_FOUND"},
        "unauthenticated": {"status_code": 401, "code": "UNAUTHENTICATED"},
    }
    assert report["application_rollback_downgrades_database"] is False
    assert report["current_full_api_on_previous_schema_tested"] is False
    assert report["reviewed_previous_image_compatibility_proven"] is False


def test_populated_database_is_refused_without_mutation(db: Engine) -> None:
    before = schema_snapshot(db)
    with pytest.raises(ValueError, match="fresh empty database"):
        exercise(db, {})
    assert schema_snapshot(db) == before
