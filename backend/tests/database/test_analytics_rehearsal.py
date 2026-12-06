"""The reusable local proof exercises actual restricted privileges and HTTP scope."""

from sqlalchemy import Engine

from app.analytics.lab import exercise


def test_actual_restricted_analytics_rehearsal(db: Engine) -> None:
    result = exercise(db)
    assert result["status"] == "passed"
    assert len(result["scenarios"]) == 4
    assert result["scenarios"]["reader_cleanup"]["owned_reader_role_removed"] is True
    assert result["real_model_calls"] == 0
