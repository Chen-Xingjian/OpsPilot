"""Keep the original manual oracle and independent frozen cohort expectations."""

import copy
from datetime import timedelta

import pytest
from tests.data.n17_oracle import (
    CUTOFF,
    comparison,
    enumerate_period,
    frozen_orders,
    hand_orders,
    percentage_points,
)


def test_original_one_of_four_oracle_and_scope_boundary_distractors() -> None:
    rows = hand_orders()
    result = enumerate_period(
        rows, start="2026-09-02", end="2026-09-03", org="syn-org-a", region="SG"
    )
    assert (
        result["eligible_orders"],
        result["delayed_orders"],
        result["delay_rate"],
    ) == (4, 1, "0.250000")
    next_day = enumerate_period(
        rows, start="2026-09-03", end="2026-09-04", org="syn-org-a", region="SG"
    )
    assert (next_day["eligible_orders"], next_day["delayed_orders"]) == (1, 1)
    cutoff_day = enumerate_period(
        rows, start="2026-10-01", end="2026-10-02", org="syn-org-a", region="SG"
    )
    assert cutoff_day["delay_rate"] is None and cutoff_day["eligible_orders"] == 0
    foreign = enumerate_period(
        rows, start="2026-09-02", end="2026-09-03", org="syn-org-b", region="SG"
    )
    currency = enumerate_period(
        rows, start="2026-09-02", end="2026-09-03", org="syn-org-a", region="MY"
    )
    assert foreign["eligible_orders"] == currency["eligible_orders"] == 1


def test_half_up_true_tie_and_percentage_point_arithmetic() -> None:
    rows = hand_orders()
    repeated = [copy.deepcopy(rows[0]) for _ in range(127)] + [rows[3]]
    baseline = enumerate_period(
        repeated, start="2026-09-02", end="2026-09-03", org="syn-org-a", region="SG"
    )
    assert baseline["delay_rate"] == "0.007813"
    current = {"delayed_orders": 1, "eligible_orders": 3}
    assert percentage_points(baseline, current) == "32.552083"
    assert (
        percentage_points({"delayed_orders": 0, "eligible_orders": 0}, current) is None
    )


def test_post_cutoff_delivery_cannot_be_reconstructed_from_final_status() -> None:
    row = copy.deepcopy(hand_orders()[0])
    row["delivered_at"] = (CUTOFF + timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match="later event"):
        enumerate_period(
            [row], start="2026-09-02", end="2026-09-03", org="syn-org-a", region="SG"
        )


def test_frozen_org_and_owner_cohorts_have_stable_separate_currency_results() -> None:
    rows = frozen_orders()
    expected = {
        # Filled from an independent enumeration, never generated metric rows.
        ("syn-org-a", "SG"): (114, 111, 206, 194),
        ("syn-org-a", "MY"): (141, 139, 209, 198),
        ("syn-org-b", "SG"): (119, 115, 220, 208),
        ("syn-org-b", "MY"): (112, 110, 235, 223),
    }
    for (org, region), counts in expected.items():
        result = comparison(rows, org, region)
        assert (
            result["baseline"]["eligible_orders"],
            result["baseline"]["delayed_orders"],
            result["current"]["eligible_orders"],
            result["current"]["delayed_orders"],
        ) == counts
        actor = "syn-actor-" + ("a" if org.endswith("a") else "b") + "-01"
        own = comparison(rows, org, region, actor)
        assert (
            own["baseline"]["eligible_orders"] < result["baseline"]["eligible_orders"]
        )
        assert own["current"]["eligible_orders"] < result["current"]["eligible_orders"]


def test_day_bucket_uses_utc_even_for_offset_equivalent_timestamp() -> None:
    row = copy.deepcopy(hand_orders()[3])
    row["promised_at"] = "2026-09-03T03:00:00+13:00"
    row["delivered_at"] = "2026-09-03T03:00:01+13:00"
    result = enumerate_period(
        [row], start="2026-09-02", end="2026-09-03", org="syn-org-a", region="SG"
    )
    assert result["eligible_orders"] == result["delayed_orders"] == 1
