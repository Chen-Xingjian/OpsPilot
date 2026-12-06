"""A killed process cannot split the ticket transaction or duplicate its result."""

from sqlalchemy import Engine

from app.tickets.lab import exercise


def test_real_process_death_before_and_after_ticket_commit(db: Engine) -> None:
    result = exercise(db)
    assert result["status"] == "passed"
    assert set(result["scenarios"]) == {"before_commit", "after_commit"}
    for scenario in result["scenarios"].values():
        assert scenario["process_exit_code"] == -9
        assert scenario["after_recovery"]["tickets"] == 1
        assert scenario["after_recovery"]["audits"] == 1
        assert scenario["same_committed_replay"] is True
