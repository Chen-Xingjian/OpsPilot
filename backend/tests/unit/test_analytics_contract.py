"""Reject inputs that could change the reviewed metric or broaden its scope."""

import pytest
from pydantic import ValidationError

from app.analytics.contracts import MetricQuery

VALID = {
    "region": "SG",
    "baseline_start": "2026-09-01",
    "baseline_end": "2026-09-08",
    "current_start": "2026-09-08",
    "current_end": "2026-09-15",
}


@pytest.mark.parametrize(
    "change",
    [
        {"metric": "sum_amount"},
        {"group_by": "customer_id"},
        {"region": "SG' OR true--"},
        {"org_id": "syn-org-b"},
        {"user_id": "other"},
        {"role": "admin"},
        {"limit": "99999"},
        {"sql": "SELECT * FROM orders"},
        {"current_end": "2026-09-16"},
        {"baseline_start": "2026-09-01T00:00:00Z"},
        {"current_start": "2026-09-07", "current_end": "2026-09-14"},
        {"baseline_start": "2026-08-31", "baseline_end": "2026-09-07"},
        {"current_start": "2026-09-25", "current_end": "2026-10-02"},
        {"current_start": "2026-09-31"},
        {"baseline_end": "2026-09-01"},
        {"metric": None},
    ],
)
def test_reject_outside_fixed_contract(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MetricQuery.model_validate({**VALID, **change})


def test_reversed_nonoverlapping_windows_are_explicitly_supported() -> None:
    query = MetricQuery.model_validate(
        {
            **VALID,
            "baseline_start": "2026-09-08",
            "baseline_end": "2026-09-15",
            "current_start": "2026-09-01",
            "current_end": "2026-09-08",
        }
    )
    assert query.baseline_start == "2026-09-08"
