"""Blind pair scheduling, resumable sessions, and local A/B judging."""

import random
import shutil
import uuid
from collections import Counter
from itertools import combinations
from pathlib import Path


class ComparisonError(ValueError):
    """Raised for invalid comparison budgets or outcomes."""


def schedule_pairs(candidate_ids, review_budget, seed=0):
    """Create a balanced, deterministic schedule with randomized A/B labels."""
    candidate_ids = list(candidate_ids)
    if len(candidate_ids) < 2:
        raise ComparisonError("at least two candidates are required")
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ComparisonError("candidate IDs must be unique")
    if not isinstance(review_budget, int) or review_budget < 1:
        raise ComparisonError("review_budget must be a positive integer")
    randomizer = random.Random(seed)
    pairs = list(combinations(candidate_ids, 2))
    pair_counts = {pair: 0 for pair in pairs}
    candidate_counts = {candidate_id: 0 for candidate_id in candidate_ids}
    scheduled = []
    for _ in range(review_budget):
        least_pair_exposure = min(pair_counts.values())
        available = [
            pair for pair in pairs
            if pair_counts[pair] == least_pair_exposure
        ]
        least_judge_load = min(
            candidate_counts[first] + candidate_counts[second]
            for first, second in available
        )
        available = [
            pair for pair in available
            if candidate_counts[pair[0]] + candidate_counts[pair[1]]
            == least_judge_load
        ]
        first, second = randomizer.choice(available)
        pair_counts[(first, second)] += 1
        candidate_counts[first] += 1
        candidate_counts[second] += 1
        if randomizer.random() < 0.5:
            first, second = second, first
        scheduled.append((first, second))
    return scheduled


def create_review_session(catalog, design_id, review_budget, seed=0):
    design = catalog.get_design(design_id)
    candidates = catalog.list_candidates(design_id)
    if not candidates:
        raise ComparisonError("the design has no candidates")
    minimum_budget = len(candidates) * 3
    if review_budget < minimum_budget:
        raise ComparisonError(
            "review budget {} is below 3 comparisons per candidate ({} "
            "candidates require at least {})".format(
                review_budget, len(candidates), minimum_budget
            )
        )
    if review_budget > design["review_budget"]:
        raise ComparisonError(
            "requested review budget exceeds the design's recorded budget"
        )
    pairs = schedule_pairs(
        [candidate["candidate_id"] for candidate in candidates],
        review_budget,
        seed,
    )
    return catalog.create_comparison_session(
        design_id, review_budget, seed, pairs
    )


def resume_pending(catalog, session_id):
    catalog.get_comparison_session(session_id)
    return catalog.list_comparisons(session_id, pending_only=True)


def record_outcome(catalog, comparison_id, outcome):
    catalog.record_comparison(comparison_id, outcome)


def run_interactive_session(
    catalog,
    session_id,
    renderer,
    input_fn=input,
    output_fn=print,
):
    """Present anonymous A/B proxy paths and persist each response."""
    session = catalog.get_comparison_session(session_id)
    design_id = session["design_id"]
    candidates = {
        candidate["candidate_id"]: candidate
        for candidate in catalog.list_candidates(design_id)
    }
    clips = {
        clip["clip_id"]: clip["path"] for clip in catalog.list_clips()
    }
    pending = resume_pending(catalog, session_id)
    completed = 0
    proxy_cache = {}
    remaining = Counter()
    for comparison in pending:
        remaining[comparison["candidate_a"]] += 1
        remaining[comparison["candidate_b"]] += 1
    output_fn("Comparison session: {}".format(session_id))
    try:
        for comparison in pending:
            candidate_a = candidates[comparison["candidate_a"]]
            candidate_b = candidates[comparison["candidate_b"]]
            paths_a = [
                clips[clip_id] for clip_id in candidate_a["ordered_clip_ids"]
            ]
            paths_b = [
                clips[clip_id] for clip_id in candidate_b["ordered_clip_ids"]
            ]
            anonymous_dir = Path(renderer.output_dir) / (
                "review-" + comparison["comparison_id"]
            )
            try:
                proxy_a = proxy_cache.get(candidate_a["candidate_id"])
                if proxy_a is None:
                    proxy_a = renderer.render(
                        candidate_a["candidate_id"], paths_a
                    )
                    proxy_cache[candidate_a["candidate_id"]] = proxy_a
                proxy_b = proxy_cache.get(candidate_b["candidate_id"])
                if proxy_b is None:
                    proxy_b = renderer.render(
                        candidate_b["candidate_id"], paths_b
                    )
                    proxy_cache[candidate_b["candidate_id"]] = proxy_b
                anonymous_dir.mkdir(parents=True, exist_ok=True)
                anonymous_a = anonymous_dir / ("A" + proxy_a.suffix)
                anonymous_b = anonymous_dir / ("B" + proxy_b.suffix)
                shutil.copyfile(str(proxy_a), str(anonymous_a))
                shutil.copyfile(str(proxy_b), str(anonymous_b))
                output_fn("Open A: {}".format(anonymous_a))
                output_fn("Open B: {}".format(anonymous_b))
                outcome = input_fn(
                    "Preferred sequence [a/b/tie/skip]: "
                ).strip().lower()
                if outcome == "skip":
                    break
                if outcome not in ("a", "b", "tie"):
                    raise ComparisonError(
                        "response must be a, b, tie, or skip"
                    )
                catalog.record_comparison(
                    comparison["comparison_id"], outcome
                )
                catalog.update_candidate_status(
                    candidate_a["candidate_id"], "judged"
                )
                catalog.update_candidate_status(
                    candidate_b["candidate_id"], "judged"
                )
                completed += 1
            finally:
                if anonymous_dir.exists():
                    shutil.rmtree(anonymous_dir)
            for candidate_id in (
                comparison["candidate_a"], comparison["candidate_b"]
            ):
                remaining[candidate_id] -= 1
                if remaining[candidate_id] == 0:
                    renderer.discard(proxy_cache.pop(candidate_id))
    finally:
        for proxy in proxy_cache.values():
            renderer.discard(proxy)
    return {
        "session_id": session_id,
        "completed_this_run": completed,
        "pending": len(resume_pending(catalog, session_id)),
    }
