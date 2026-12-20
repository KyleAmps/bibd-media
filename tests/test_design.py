import pytest

from bibd_media.bibd import (
    DesignValidationError,
    generate_projective_plane,
)
from bibd_media.design import iter_candidates
from bibd_media.ordering import (
    OrderingError,
    generate_orderings,
    ordered_pair_coverage,
)


@pytest.mark.parametrize(
    "q,v,k",
    [(2, 7, 3), (3, 13, 4), (4, 21, 5), (5, 31, 6)],
)
def test_projective_plane_families_are_exact(q, v, k):
    plane = generate_projective_plane(q)

    assert plane["parameters"]["v"] == v
    assert len(plane["blocks"]) == v
    assert all(len(block) == k for block in plane["blocks"])


def test_projective_plane_rejects_unsupported_order():
    with pytest.raises(DesignValidationError, match="supported"):
        generate_projective_plane(6)


def test_cyclic_and_dihedral_have_expected_unique_orders():
    cyclic = list(generate_orderings(3, "cyclic"))
    dihedral = list(generate_orderings(3, "dihedral"))

    assert len({order.positions for order in cyclic}) == 3
    assert len({order.positions for order in dihedral}) == 6


def test_fixed_order_emits_only_the_identity_order():
    fixed = list(generate_orderings(2, "fixed"))

    assert len(fixed) == 1
    assert fixed[0].positions == (0, 1)


def test_exhaustive_ordering_needs_explicit_finalist_opt_in():
    with pytest.raises(OrderingError, match="allow_exhaustive"):
        list(generate_orderings(5, "all_permutations"))

    assert len(list(generate_orderings(
        5, "all_permutations", allow_exhaustive=True
    ))) == 120


def test_group_orbit_records_representatives_and_rejects_overlap():
    subgroup = [(0, 1, 2), (1, 2, 0), (2, 0, 1)]
    orders = list(generate_orderings(
        3,
        "group_orbit",
        subgroup=subgroup,
        orbit_representatives=[(0, 1, 2), (0, 2, 1)],
    ))

    assert len(orders) == 6
    assert sum(item.is_orbit_representative for item in orders) == 2
    with pytest.raises(OrderingError, match="overlapping"):
        list(generate_orderings(
            3,
            "group_orbit",
            subgroup=subgroup,
            orbit_representatives=[(0, 1, 2), (1, 2, 0)],
        ))


def test_directed_design_requires_explicit_distinct_orders():
    with pytest.raises(OrderingError, match="directed_orders"):
        list(generate_orderings(3, "directed_design"))
    with pytest.raises(OrderingError, match="duplicate"):
        list(generate_orderings(
            3, "directed_design",
            directed_orders=[(0, 1, 2), (0, 1, 2)],
        ))


def test_fano_cyclic_candidates_measure_directional_imbalance():
    blocks = generate_projective_plane(2)["blocks"]
    clip_ids = ["c{}".format(index) for index in range(7)]
    candidates = list(iter_candidates(blocks, clip_ids))
    report = ordered_pair_coverage(
        candidate.clip_ids for candidate in candidates
    )

    assert len(candidates) == 21
    assert report["coverage"] == 1.0
    assert report["reverse_balanced"] is False
    assert all(candidate.block_id for candidate in candidates)
    assert all(candidate.group_element for candidate in candidates)
    assert sum(candidate.is_orbit_representative for candidate in candidates) == 7


def test_candidate_generation_enforces_review_budget_before_yielding():
    blocks = generate_projective_plane(2)["blocks"]

    with pytest.raises(ValueError, match="exceeding limit"):
        list(iter_candidates(blocks, list("abcdefg"), max_candidates=20))
