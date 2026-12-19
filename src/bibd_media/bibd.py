"""BIBD parameter and imported block-list validation."""

from collections import Counter
from itertools import combinations
from typing import Dict, Iterable, List, Sequence, Tuple


class DesignValidationError(ValueError):
    """Raised when a BIBD parameter set or block list is invalid."""


def validate_parameters(v: int, b: int, k: int, lam: int) -> int:
    """Check necessary BIBD conditions and return the replication number r."""
    failures = []
    for name, value in (("v", v), ("b", b), ("k", k), ("lambda", lam)):
        if not isinstance(value, int) or isinstance(value, bool):
            failures.append("{} must be an integer".format(name))
    if failures:
        raise DesignValidationError("; ".join(failures))
    if v < 2:
        failures.append("v must be at least 2")
    if b < 1:
        failures.append("b must be at least 1")
    if k < 1:
        failures.append("k must be at least 1")
    if k >= v:
        failures.append("k must be less than v")
    if lam < 0:
        failures.append("lambda must be nonnegative")
    if failures:
        raise DesignValidationError("; ".join(failures))

    if b < v:
        failures.append("Fisher's inequality requires b >= v")

    if k == 1:
        if lam != 0:
            failures.append("k=1 requires lambda=0")
        if b % v:
            failures.append("vr=bk requires integer r=b/v")
            r = 0
        else:
            r = b // v
    else:
        numerator = lam * (v - 1)
        denominator = k - 1
        if numerator % denominator:
            failures.append(
                "lambda(v-1)=r(k-1) requires integer r "
                "({} is not divisible by {})".format(numerator, denominator)
            )
            r = 0
        else:
            r = numerator // denominator
            if v * r != b * k:
                failures.append(
                    "vr=bk fails: {} != {}".format(v * r, b * k)
                )

    if failures:
        raise DesignValidationError("; ".join(failures))
    return r


def validate_blocks(
    v: int, k: int, lam: int, blocks: Sequence[Sequence[int]]
) -> Dict[str, object]:
    """Validate exact block sizes, replications, and pair concurrences."""
    b = len(blocks)
    r = validate_parameters(v, b, k, lam)
    treatment_counts = Counter()
    pair_counts = Counter()
    block_errors = []

    for block_index, block in enumerate(blocks):
        if not isinstance(block, (list, tuple)):
            block_errors.append(
                "block {} must be a list of treatments".format(block_index)
            )
            continue
        if len(block) != k:
            block_errors.append(
                "block {} has size {}, expected {}".format(
                    block_index, len(block), k
                )
            )
        valid_treatments = []
        for treatment in block:
            if not isinstance(treatment, int) or isinstance(treatment, bool):
                block_errors.append(
                    "block {} contains a non-integer treatment".format(
                        block_index
                    )
                )
                continue
            if not 0 <= treatment < v:
                block_errors.append(
                    "block {} treatment {} is outside 0..{}".format(
                        block_index, treatment, v - 1
                    )
                )
                continue
            valid_treatments.append(treatment)
            treatment_counts[treatment] += 1
        if len(set(valid_treatments)) != len(valid_treatments):
            block_errors.append(
                "block {} contains duplicate treatments".format(block_index)
            )
        pair_counts.update(combinations(sorted(set(valid_treatments)), 2))

    if block_errors:
        raise DesignValidationError("; ".join(block_errors))

    treatment_replications = [
        treatment_counts[treatment] for treatment in range(v)
    ]
    pair_concurrences = [
        pair_counts[(first, second)]
        for first in range(v)
        for second in range(first + 1, v)
    ]
    if any(count != r for count in treatment_replications):
        raise DesignValidationError(
            "treatment replications are not all r={}: {}".format(
                r, treatment_replications
            )
        )
    if any(count != lam for count in pair_concurrences):
        raise DesignValidationError(
            "pair concurrences are not all lambda={}: {}".format(
                lam, pair_concurrences
            )
        )

    return {
        "valid": True,
        "parameters": {
            "v": v, "b": b, "r": r, "k": k, "lambda": lam
        },
        "treatment_replications": treatment_replications,
        "pair_concurrences": pair_concurrences,
        "ordered_pair_coverage": None,
    }


def load_block_design(path: str) -> Tuple[int, int, int, List[List[int]]]:
    """Load v, k, lambda, and blocks from the project's JSON format."""
    import json

    with open(path, "r", encoding="utf-8") as source:
        payload = json.load(source)
    try:
        v = payload["v"]
        k = payload["k"]
        lam = payload["lambda"]
        blocks = payload["blocks"]
    except (KeyError, TypeError) as error:
        raise DesignValidationError(
            "JSON must contain v, k, lambda, and blocks"
        ) from error
    for name, value in (("v", v), ("k", k), ("lambda", lam)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise DesignValidationError(
                "JSON field {} must be an integer".format(name)
            )
    if not isinstance(blocks, list) or not all(
        isinstance(block, list) for block in blocks
    ):
        raise DesignValidationError("blocks must be a list of treatment lists")
    return v, k, lam, blocks
