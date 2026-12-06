"""Independent small ranking oracles, limits and deterministic tie behavior."""

import math

import pytest

from app.retrieval.ranking import bm25, reciprocal_rank_fusion, tokenize


def test_ascii_tokenizer_has_explicit_lexical_limits() -> None:
    assert tokenize("SG: DELAY 12-hour; promised_at") == [
        "sg",
        "delay",
        "12",
        "hour",
        "promised",
        "at",
    ]
    assert tokenize("!? \u4e2d\u6587") == []


def test_bm25_matches_hand_calculated_frequency_oracle() -> None:
    # Two documents of length three, one containing "delay" twice. With k1=1.2,
    # b=0.75: IDF=ln(2), length factor=1 and term weight=4.4/3.2=1.375.
    result = bm25(
        "delay",
        {"a": "delay delay shipment", "b": "shipment arrived early"},
    )
    assert [key for key, _ in result] == ["a"]
    assert result[0][1] == pytest.approx(1.375 * math.log(2))


def test_bm25_ubiquitous_term_still_has_positive_idf_and_stable_ties() -> None:
    result = bm25("shipment", {"z": "shipment", "a": "shipment"})
    assert [key for key, _ in result] == ["a", "z"]
    assert [score for _, score in result] == pytest.approx([math.log(1.2)] * 2)


def test_bm25_length_normalization_is_explicit_and_can_be_disabled() -> None:
    documents = {"z-short": "delay", "a-long": "delay package tracking detail"}
    assert bm25("delay", documents)[0][0] == "z-short"
    without_length = bm25("delay", documents, b=0)
    assert without_length[0][0] == "a-long"
    assert without_length[0][1] == pytest.approx(without_length[1][1])


def test_query_repetition_and_mapping_order_do_not_change_results() -> None:
    documents = {"c": "follow up delay", "a": "delay follow", "b": "delivered"}
    expected = bm25("delay follow", documents)
    assert bm25("FOLLOW delay follow delay", documents) == expected
    assert bm25("delay follow", dict(reversed(list(documents.items())))) == expected


def test_statistics_use_only_supplied_candidates() -> None:
    scoped = bm25("delay", {"allowed": "delay"})
    assert [key for key, _ in scoped] == ["allowed"]
    assert scoped[0][1] == pytest.approx(math.log(4 / 3))
    # A corpus change alters IDF: callers must not include unauthorized rows
    # merely to compute global statistics before filtering returned results.
    with_second_document = bm25("delay", {"allowed": "delay", "other": "delivered"})
    assert [key for key, _ in with_second_document] == ["allowed"]
    assert with_second_document[0][1] == pytest.approx(math.log(2))


@pytest.mark.parametrize(
    ("query", "documents"),
    [
        ("delay", {}),
        ("", {"a": "delay"}),
        ("!?", {"a": "delay"}),
        ("\u4e2d\u6587", {"a": "delay"}),
        ("delay", {"a": "", "b": "!?"}),
        ("missing", {"a": "delay"}),
    ],
)
def test_no_matching_terms_return_no_hits(
    query: str, documents: dict[str, str]
) -> None:
    assert bm25(query, documents) == []


@pytest.mark.parametrize("k1", [0.0, -1.0, float("nan"), float("inf"), True])
def test_invalid_bm25_saturation_is_rejected_even_for_empty_corpus(k1: float) -> None:
    with pytest.raises(ValueError, match="k1"):
        bm25("", {}, k1=k1)


@pytest.mark.parametrize("b", [-0.1, 1.1, float("nan"), float("inf"), True])
def test_invalid_bm25_length_factor_is_rejected(b: float) -> None:
    with pytest.raises(ValueError, match="b must"):
        bm25("delay", {"a": "delay"}, b=b)


def test_large_finite_saturation_produces_finite_scores() -> None:
    result = bm25("delay", {"a": "delay delay", "b": "other word"}, k1=1e308)
    assert result[0][1] == pytest.approx(2 * math.log(2))
    assert math.isfinite(result[0][1])


def test_rrf_matches_hand_calculated_rank_oracle() -> None:
    # a has ranks 1 and 2; b appears once at rank 2; c once at rank 1.
    result = reciprocal_rank_fusion([["a", "b"], ["c", "a"]])
    assert [key for key, _ in result] == ["a", "c", "b"]
    assert [score for _, score in result] == pytest.approx(
        [1 / 61 + 1 / 62, 1 / 61, 1 / 62]
    )


def test_rrf_repeated_ids_cannot_boost_or_demote_other_documents() -> None:
    expected = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])
    assert reciprocal_rank_fusion([["a", "a", "b", "a"], ["b", "b", "c"]]) == expected


def test_rrf_arm_order_and_ties_are_stable() -> None:
    rankings = [["z", "a"], ["a", "z"]]
    expected = reciprocal_rank_fusion(rankings)
    assert [key for key, _ in expected] == ["a", "z"]
    assert reciprocal_rank_fusion(list(reversed(rankings))) == expected
    assert reciprocal_rank_fusion([[], *rankings]) == expected


def test_rrf_handles_empty_and_disjoint_inputs() -> None:
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], []]) == []
    assert reciprocal_rank_fusion([["b"], ["a"]], rank_constant=1) == [
        ("a", 0.5),
        ("b", 0.5),
    ]


@pytest.mark.parametrize("constant", [0, -1, True, 0.5, float("inf"), float("nan")])
def test_invalid_rrf_constant_is_rejected(constant: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        reciprocal_rank_fusion([], rank_constant=constant)
