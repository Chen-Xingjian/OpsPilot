"""A real killed process and fresh worker must recover the same durable run."""

from sqlalchemy import Engine

from app.agent.lab import exercise


def test_actual_process_death_recovery_and_public_boundaries(db: Engine) -> None:
    result = exercise(db)
    assert result["status"] == "passed"
    assert len(result["scenarios"]) == 6
    assert result["scenarios"]["process_death"]["exit_code"] == -9
    assert result["scenarios"]["recovery"]["attempts"] == 2
    assert result["real_model_calls"] == 0
    assert not result["effects_performed"]
