from collections import Counter

import pytest

from bibd_media.compare import (
    ComparisonError,
    create_review_session,
    schedule_pairs,
)
from bibd_media.rating import (
    FiniteMLEError,
    bradley_terry,
    elo_ratings,
)


def test_pair_scheduler_is_deterministic_balanced_and_blinded():
    first = schedule_pairs(["a", "b", "c", "d"], 20, seed=10)
    second = schedule_pairs(["a", "b", "c", "d"], 20, seed=10)

    assert first == second
    assert all(left != right for left, right in first)
    pair_counts = {}
    for left, right in first:
        key = tuple(sorted((left, right)))
        pair_counts[key] = pair_counts.get(key, 0) + 1
    assert max(pair_counts.values()) - min(pair_counts.values()) <= 1


def test_pair_scheduler_requires_two_distinct_candidates():
    with pytest.raises(ComparisonError, match="at least two"):
        schedule_pairs(["only"], 3)


def test_pair_scheduler_scales_without_repeating_pairs_or_unbalancing_load():
    candidate_ids = [str(index) for index in range(40)]
    scheduled = schedule_pairs(candidate_ids, 120, seed=7)
    unordered_pairs = {
        tuple(sorted(pair)) for pair in scheduled
    }
    appearances = Counter(
        candidate_id for pair in scheduled for candidate_id in pair
    )

    assert len(scheduled) == 120
    assert len(unordered_pairs) == 120
    assert set(appearances.values()) == {6}


def test_session_refuses_review_budget_below_three_per_candidate():
    class FakeCatalog:
        def get_design(self, _):
            return {"review_budget": 99}

        def list_candidates(self, _):
            return [{"candidate_id": str(index)} for index in range(4)]

    with pytest.raises(ComparisonError, match="at least 12"):
        create_review_session(FakeCatalog(), "design", 11)


def test_bradley_terry_ranks_consistent_winner_and_produces_ci():
    comparisons = [
        {"candidate_a": "preferred", "candidate_b": "other",
         "outcome": outcome}
        for outcome in ("a", "a", "a", "a", "a", "a",
                        "b", "b", "b", "b", "b", "tie")
    ]

    ratings = bradley_terry(
        ["preferred", "other"], comparisons,
        bootstrap_samples=30, seed=7,
    )

    assert ratings["preferred"]["rating"] > ratings["other"]["rating"]
    assert ratings["preferred"]["lower_bound"] is not None
    assert ratings["preferred"]["comparison_count"] == 12


def test_ties_are_neutral_in_bradley_terry_and_elo():
    comparisons = [
        {"candidate_a": "x", "candidate_b": "y", "outcome": "tie"}
        for _ in range(8)
    ]

    bt = bradley_terry(["x", "y"], comparisons, bootstrap_samples=0)
    elo = elo_ratings(["x", "y"], comparisons)

    assert bt["x"]["rating"] == pytest.approx(bt["y"]["rating"])
    assert elo["x"]["rating"] == pytest.approx(1500)
    assert elo["y"]["rating"] == pytest.approx(1500)


def test_bradley_terry_reports_non_finite_mle_for_separated_results():
    comparisons = [
        {"candidate_a": "winner", "candidate_b": "loser", "outcome": "a"}
        for _ in range(8)
    ]

    with pytest.raises(FiniteMLEError, match="strongly connected"):
        bradley_terry(["winner", "loser"], comparisons, bootstrap_samples=0)
