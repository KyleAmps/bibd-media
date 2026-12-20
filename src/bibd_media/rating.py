"""Bradley-Terry maximum-likelihood ratings with bootstrap intervals and Elo."""

import math
import random


class FiniteMLEError(ValueError):
    """Raised when comparison outcomes cannot identify finite BT estimates."""


def _strongly_connected(adjacency, reverse):
    if not adjacency:
        return False

    def reachable(graph):
        visited = {0}
        stack = [0]
        while stack:
            for neighbor in graph[stack.pop()]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)
        return len(visited) == len(graph)

    return reachable(adjacency) and reachable(reverse)


def _fit_bradley_terry(candidate_ids, comparisons, max_iter=10000,
                       tolerance=1e-10):
    identifiers = list(candidate_ids)
    if len(identifiers) < 2:
        raise ValueError("at least two candidates are required for BT ratings")
    indexes = {candidate_id: index
               for index, candidate_id in enumerate(identifiers)}
    wins = [0.0] * len(identifiers)
    exposures = {}
    incident_counts = [0] * len(identifiers)
    adjacency = [set() for _ in identifiers]
    reverse = [set() for _ in identifiers]
    for comparison in comparisons:
        first = comparison["candidate_a"]
        second = comparison["candidate_b"]
        if first not in indexes or second not in indexes:
            raise ValueError("comparison references an unknown candidate")
        outcome = comparison["outcome"]
        if outcome not in ("a", "b", "tie"):
            raise ValueError("comparison outcome must be a, b, or tie")
        i, j = indexes[first], indexes[second]
        if i == j:
            raise ValueError("a candidate cannot be compared against itself")
        key = (min(i, j), max(i, j))
        exposures[key] = exposures.get(key, 0) + 1
        incident_counts[i] += 1
        incident_counts[j] += 1
        if outcome == "a":
            wins[i] += 1.0
            adjacency[i].add(j)
            reverse[j].add(i)
        elif outcome == "b":
            wins[j] += 1.0
            adjacency[j].add(i)
            reverse[i].add(j)
        else:
            wins[i] += 0.5
            wins[j] += 0.5
            adjacency[i].add(j)
            adjacency[j].add(i)
            reverse[i].add(j)
            reverse[j].add(i)

    if len(identifiers) > 1 and not _strongly_connected(adjacency, reverse):
        raise FiniteMLEError(
            "comparison outcomes do not form a strongly connected win graph; "
            "a finite Bradley-Terry MLE is not identifiable"
        )
    neighbors = [[] for _ in identifiers]
    for (first, second), count in exposures.items():
        neighbors[first].append((second, count))
        neighbors[second].append((first, count))
    worth = [1.0] * len(identifiers)
    for iteration in range(max_iter):
        updated = []
        for index in range(len(identifiers)):
            denominator = sum(
                count / (worth[index] + worth[other])
                for other, count in neighbors[index]
            )
            if denominator <= 0 or wins[index] <= 0:
                raise FiniteMLEError(
                    "comparison outcomes do not provide finite "
                    "Bradley-Terry estimates"
                )
            numerator = wins[index]
            updated.append(numerator / denominator)
        difference = max(
            (abs(math.log(new) - math.log(old))
             for new, old in zip(updated, worth)),
            default=0.0,
        )
        worth = updated
        if difference < tolerance:
            break
    else:
        raise RuntimeError(
            "Bradley-Terry MLE failed to converge after {} iterations".format(
                max_iter
            )
        )
    logs = [math.log(value) for value in worth]
    center = sum(logs) / len(logs) if logs else 0.0
    return {
        candidate_id: {
            "rating": logs[index] - center,
            "worth": math.exp(logs[index] - center),
            "comparison_count": incident_counts[index],
        }
        for index, candidate_id in enumerate(identifiers)
    }


def _percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        raise ValueError("cannot compute a percentile of no values")
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def bradley_terry(
    candidate_ids,
    comparisons,
    bootstrap_samples=200,
    seed=0,
):
    """Estimate centered log-worths; ties count as half a win per side."""
    candidate_ids = list(candidate_ids)
    comparisons = list(comparisons)
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError("candidate IDs must be unique")
    if bootstrap_samples < 0:
        raise ValueError("bootstrap_samples must be nonnegative")
    estimates = _fit_bradley_terry(candidate_ids, comparisons)
    bootstrap = {candidate_id: [] for candidate_id in candidate_ids}
    valid_bootstrap_samples = 0
    if comparisons and bootstrap_samples:
        randomizer = random.Random(seed)
        for _ in range(bootstrap_samples):
            sample = [
                comparisons[randomizer.randrange(len(comparisons))]
                for _ in comparisons
            ]
            try:
                fitted = _fit_bradley_terry(candidate_ids, sample)
            except FiniteMLEError:
                continue
            valid_bootstrap_samples += 1
            for candidate_id in candidate_ids:
                bootstrap[candidate_id].append(
                    fitted[candidate_id]["rating"]
                )
        required_samples = max(1, math.ceil(bootstrap_samples * 0.8))
        if valid_bootstrap_samples < required_samples:
            raise FiniteMLEError(
                "only {} of {} bootstrap resamples had a finite MLE; "
                "collect a more connected comparison set".format(
                    valid_bootstrap_samples, bootstrap_samples
                )
            )
    for candidate_id, result in estimates.items():
        samples = bootstrap[candidate_id]
        result["lower_bound"] = (
            _percentile(samples, 0.025) if samples else None
        )
        result["upper_bound"] = (
            _percentile(samples, 0.975) if samples else None
        )
        result["bootstrap_valid_samples"] = valid_bootstrap_samples
    return estimates


def elo_ratings(
    candidate_ids,
    comparisons,
    initial_rating=1500.0,
    k_factor=24.0,
):
    """Calculate secondary Elo ratings; ties score one-half for each side."""
    identifiers = list(candidate_ids)
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("candidate IDs must be unique")
    ratings = {candidate_id: float(initial_rating)
               for candidate_id in identifiers}
    counts = dict.fromkeys(identifiers, 0)
    for comparison in comparisons:
        first = comparison["candidate_a"]
        second = comparison["candidate_b"]
        if first not in ratings or second not in ratings:
            raise ValueError("comparison references an unknown candidate")
        outcome = comparison["outcome"]
        if outcome not in ("a", "b", "tie"):
            raise ValueError("comparison outcome must be a, b, or tie")
        expected_first = 1.0 / (
            1.0 + 10 ** ((ratings[second] - ratings[first]) / 400.0)
        )
        score_first = {"a": 1.0, "b": 0.0, "tie": 0.5}[outcome]
        delta = k_factor * (score_first - expected_first)
        ratings[first] += delta
        ratings[second] -= delta
        counts[first] += 1
        counts[second] += 1
    return {
        candidate_id: {
            "rating": ratings[candidate_id],
            "lower_bound": None,
            "upper_bound": None,
            "comparison_count": counts[candidate_id],
        }
        for candidate_id in identifiers
    }
