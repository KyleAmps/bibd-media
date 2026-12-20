"""Position-group generators and measured directed-order coverage."""

from dataclasses import dataclass
from itertools import permutations
import json
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


class OrderingError(ValueError):
    """Raised when an ordering mode or supplied position group is invalid."""


@dataclass(frozen=True)
class OrderSpec:
    positions: Tuple[int, ...]
    group_element: str
    orbit_id: Optional[str]
    is_orbit_representative: bool


def _validate_permutation(values: Sequence[int], k: int, label: str):
    if (
        len(values) != k
        or any(not isinstance(value, int) or isinstance(value, bool)
               for value in values)
        or set(values) != set(range(k))
    ):
        raise OrderingError(
            "{} must be a permutation of slots 0..{}".format(label, k - 1)
        )
    return tuple(values)


def _compose(outer: Tuple[int, ...], inner: Tuple[int, ...]):
    """Return the composition matching sequence[p[i]] permutation semantics."""
    return tuple(inner[outer[index]] for index in range(len(outer)))


def _validate_subgroup(
    subgroup: Sequence[Sequence[int]], k: int
) -> List[Tuple[int, ...]]:
    elements = [_validate_permutation(item, k, "subgroup element")
                for item in subgroup]
    identity = tuple(range(k))
    element_set = set(elements)
    if len(element_set) != len(elements):
        raise OrderingError("subgroup contains duplicate elements")
    if identity not in element_set:
        raise OrderingError("subgroup must contain the identity permutation")
    for first in elements:
        for second in elements:
            if _compose(first, second) not in element_set:
                raise OrderingError("subgroup is not closed under composition")
    return elements


def generate_orderings(
    k: int,
    mode: str = "cyclic",
    subgroup: Optional[Sequence[Sequence[int]]] = None,
    orbit_representatives: Optional[Sequence[Sequence[int]]] = None,
    directed_orders: Optional[Sequence[Sequence[int]]] = None,
    allow_exhaustive: bool = False,
) -> Iterator[OrderSpec]:
    """Yield distinct position permutations with explicit provenance."""
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        raise OrderingError("k must be a positive integer")
    identity = tuple(range(k))

    if mode == "all_permutations":
        if k > 4 and not allow_exhaustive:
            raise OrderingError(
                "all_permutations is limited to k<=4 unless "
                "allow_exhaustive is explicitly enabled for finalists"
            )
        for index, order in enumerate(permutations(range(k))):
            yield OrderSpec(
                order, json.dumps(list(order)), "orbit-0", order == identity
            )
        return

    if mode == "fixed":
        yield OrderSpec(
            identity, json.dumps(list(identity)), "orbit-0", True
        )
        return

    if mode in ("cyclic", "dihedral"):
        bases = [identity]
        if mode == "dihedral":
            bases.append(tuple(reversed(identity)))
        seen = set()
        for base in bases:
            for shift in range(k):
                order = base[shift:] + base[:shift]
                if order in seen:
                    continue
                seen.add(order)
                yield OrderSpec(
                    order, json.dumps(list(order)), "orbit-0",
                    order == identity,
                )
        return

    if mode == "group_orbit":
        if not subgroup or not orbit_representatives:
            raise OrderingError(
                "group_orbit requires subgroup and orbit_representatives"
            )
        elements = _validate_subgroup(subgroup, k)
        representatives = [
            _validate_permutation(item, k, "orbit representative")
            for item in orbit_representatives
        ]
        seen = set()
        for orbit_index, representative in enumerate(representatives):
            orbit_id = "orbit-{}".format(orbit_index)
            for element in elements:
                order = _compose(element, representative)
                if order in seen:
                    raise OrderingError(
                        "orbit representatives produce overlapping orbits"
                    )
                seen.add(order)
                yield OrderSpec(
                    order,
                    json.dumps(list(element)),
                    orbit_id,
                    element == identity,
                )
        return

    if mode == "directed_design":
        if not directed_orders:
            raise OrderingError(
                "directed_design requires explicit directed_orders"
            )
        seen = set()
        for index, order in enumerate(directed_orders):
            validated = _validate_permutation(
                order, k, "directed order {}".format(index)
            )
            if validated in seen:
                raise OrderingError("directed_orders contains a duplicate")
            seen.add(validated)
            yield OrderSpec(
                validated, json.dumps(list(validated)),
                "directed:{}".format(index), True,
            )
        return

    raise OrderingError(
        "unknown ordering mode {!r}; choose fixed, all_permutations, cyclic, "
        "dihedral, group_orbit, or directed_design".format(mode)
    )


def ordered_pair_coverage(
    ordered_sequences: Iterable[Sequence[object]],
) -> Dict[str, object]:
    """Measure appearances of each directed treatment pair in sequences."""
    counts = {}
    treatments = set()
    sequence_count = 0
    for sequence in ordered_sequences:
        sequence_count += 1
        treatments.update(sequence)
        for left_index, left in enumerate(sequence):
            for right in sequence[left_index + 1:]:
                key = (left, right)
                counts[key] = counts.get(key, 0) + 1
    treatments = sorted(treatments, key=str)
    expected = len(treatments) * max(0, len(treatments) - 1)
    observed = len(counts)
    reverse_balanced = all(
        counts.get((first, second), 0)
        == counts.get((second, first), 0)
        for first in treatments for second in treatments if first != second
    )
    count_values = list(counts.values())
    return {
        "sequence_count": sequence_count,
        "directed_pair_count": observed,
        "directed_pair_total": expected,
        "coverage": observed / expected if expected else 1.0,
        "reverse_balanced": reverse_balanced,
        "min_exposure": min(count_values) if count_values else 0,
        "max_exposure": max(count_values) if count_values else 0,
        "counts": {
            "{}->{}".format(left, right): value
            for (left, right), value in sorted(
                counts.items(), key=lambda item: (str(item[0][0]),
                                                   str(item[0][1]))
            )
        },
    }
