"""Build persisted BIBD plans over virtual beat-aligned media segments."""

from itertools import combinations
import uuid

from bibd_media.bibd import generate_projective_plane, validate_blocks
from bibd_media.design import iter_candidates
from bibd_media.memory import assert_proxy_storage_budget
from bibd_media.ordering import (
    generate_orderings,
    ordered_pair_coverage,
)
from bibd_media.segments import (
    count_segments,
    segment_duration_seconds,
    select_virtual_segments,
)


def _pairwise_support(treatment_count):
    blocks = [
        list(block) for block in combinations(range(treatment_count), 2)
    ]
    parameters = validate_blocks(
        treatment_count, 2, 1, blocks
    )["parameters"]
    return {"parameters": parameters, "blocks": blocks}


def create_beat_grid_design(
    catalog,
    media_files,
    media_type,
    bpm,
    subdivisions_per_beat,
    units_per_segment,
    plane_order=2,
    ordering_mode="fixed",
    offset_seconds=0.0,
    detected_media_id=None,
    detected_bpm=None,
    detection_score=None,
    proxy_path="data/proxies",
):
    segment_seconds = segment_duration_seconds(
        bpm, subdivisions_per_beat, units_per_segment
    )
    available_counts = {
        media["media_id"]: count_segments(
            media["duration_seconds"], segment_seconds, offset_seconds
        )
        for media in media_files
    }
    total_available = sum(available_counts.values())
    requested_support = generate_projective_plane(plane_order)
    requested_treatment_count = requested_support["parameters"]["v"]
    requested_support_name = "PG(2,{})".format(plane_order)
    selected_treatment_count = None

    if total_available >= requested_treatment_count:
        selected_treatment_count = requested_treatment_count
    elif total_available >= 7:
        maximum_plane_order = 4 if media_type == "video" else 5
        for effective_order in range(
            min(plane_order, maximum_plane_order), 1, -1
        ):
            candidate_support = generate_projective_plane(effective_order)
            if (
                candidate_support["parameters"]["v"] <= total_available
            ):
                selected_treatment_count = candidate_support[
                    "parameters"
                ]["v"]
                break

    if selected_treatment_count is None and 3 <= total_available <= 6:
        selected_treatment_count = total_available
    if selected_treatment_count is None:
        raise ValueError(
            "only {} complete equal-length segment(s) are available; at "
            "least three are required for a comparison design".format(
                total_available
            )
        )

    support = _pairwise_support(selected_treatment_count)
    support_name = "complete-pair BIBD"
    parameters = support["parameters"]
    block_size = parameters["k"]
    if media_type == "video" and block_size > 5:
        raise ValueError("video block size is limited to k<=5")
    if media_type == "audio" and block_size > 6:
        raise ValueError("audio block size is limited to k<=6")
    orderings = list(generate_orderings(block_size, mode=ordering_mode))
    resolution = parameters["b"] * len(orderings)
    review_budget = 3 * resolution
    storage_estimate = assert_proxy_storage_budget(
        proxy_path,
        resolution,
        media_type,
        block_size * segment_seconds,
    )
    plan_id = uuid.uuid4().hex
    selected = select_virtual_segments(
        media_files,
        parameters["v"],
        segment_seconds,
        plan_id,
        offset_seconds=offset_seconds,
    )
    selected_ids = [
        segment.segment_id for segment in selected["segments"]
    ]
    sources = [
        {
            "media_id": media["media_id"],
            "available_segments": selected["available_by_media"][
                media["media_id"]
            ],
            "selected_ordinals": selected[
                "selected_ordinals_by_media"
            ].get(media["media_id"], []),
        }
        for media in media_files
    ]
    catalog.create_beat_grid_plan(
        media_type=media_type,
        bpm=bpm,
        subdivisions_per_beat=subdivisions_per_beat,
        units_per_segment=units_per_segment,
        segment_duration_seconds=segment_seconds,
        offset_seconds=offset_seconds,
        sources=sources,
        segments=[segment.as_dict() for segment in selected["segments"]],
        detected_media_id=detected_media_id,
        detected_bpm=detected_bpm,
        detection_score=detection_score,
        bpm_confirmed=True,
        plan_id=plan_id,
    )

    design_id = uuid.uuid4().hex

    def candidate_stream():
        return iter_candidates(
            support["blocks"],
            selected_ids,
            order_mode=ordering_mode,
            max_candidates=resolution,
            id_prefix=design_id,
        )

    coverage = ordered_pair_coverage(
        candidate.clip_ids for candidate in candidate_stream()
    )
    catalog.create_virtual_design(
        media_type,
        parameters,
        ordering_mode,
        resolution,
        review_budget,
        support["blocks"],
        candidate_stream(),
        plan_id,
        selected_ids,
        design_id=design_id,
    )
    return {
        "plan_id": plan_id,
        "design_id": design_id,
        "parameters": parameters,
        "support_design": support_name,
        "requested_support_design": requested_support_name,
        "requested_treatment_count": requested_treatment_count,
        "segment_duration_seconds": segment_seconds,
        "total_available_segments": selected["total_available"],
        "available_segments_by_media": selected["available_by_media"],
        "selected_segment_count": len(selected_ids),
        "candidate_count": resolution,
        "candidate_review_count": resolution,
        "order_mode": ordering_mode,
        "ordered_pair_coverage": coverage,
        "proxy_storage_estimate": storage_estimate,
    }


def create_sequence_refinement_design(
    catalog,
    plan_id,
    parent_design_id,
    winning_candidate_ids,
    ordering_mode="fixed",
):
    """Build the next BIBD from distinct sequences marked good."""
    plan = catalog.get_beat_grid_plan(plan_id)["plan"]
    if catalog.get_design_segment_plan(parent_design_id) != plan_id:
        raise ValueError("the parent design does not belong to this plan")
    candidates = {
        candidate["candidate_id"]: candidate
        for candidate in catalog.list_candidates(parent_design_id)
    }

    unique_sequences = []
    seen_sequences = set()
    seen_candidate_ids = set()
    for candidate_id in winning_candidate_ids:
        if candidate_id in seen_candidate_ids:
            continue
        seen_candidate_ids.add(candidate_id)
        candidate = candidates.get(candidate_id)
        if candidate is None:
            raise KeyError(
                "unknown winning candidate: {}".format(candidate_id)
            )
        sequence = tuple(candidate["ordered_clip_ids"])
        if sequence not in seen_sequences:
            seen_sequences.add(sequence)
            unique_sequences.append(candidate)

    if not unique_sequences:
        raise ValueError(
            "mark at least one sequence as good before refining"
        )
    if len(unique_sequences) == 1:
        return {
            "complete": True,
            "plan_id": plan_id,
            "parent_design_id": parent_design_id,
            "treatment_count": 1,
            "candidate_count": 1,
            "candidate_review_count": 0,
            "parameters": None,
            "ordered_pair_coverage": None,
            "terminal": True,
            "final_candidate_id": unique_sequences[0]["candidate_id"],
            "final_candidate": unique_sequences[0],
        }

    parent_treatments = [
        {
            "treatment_id": "sequence-" + uuid.uuid4().hex,
            "source_design_id": parent_design_id,
            "source_candidate_id": candidate["candidate_id"],
            "ordered_children": candidate["ordered_clip_ids"],
        }
        for candidate in unique_sequences
    ]
    parent_treatment_ids = catalog.create_sequence_treatments(
        plan_id, parent_treatments
    )
    if len(parent_treatment_ids) == 2 and ordering_mode == "fixed":
        final_treatment_id = "sequence-" + uuid.uuid4().hex
        catalog.create_sequence_treatments(plan_id, [{
            "treatment_id": final_treatment_id,
            "source_design_id": parent_design_id,
            "ordered_children": parent_treatment_ids,
        }])
        final_candidate = {
            "candidate_id": final_treatment_id,
            "ordered_clip_ids": [final_treatment_id],
        }
        return {
            "complete": True,
            "plan_id": plan_id,
            "parent_design_id": parent_design_id,
            "treatment_count": 1,
            "candidate_count": 1,
            "candidate_review_count": 0,
            "parameters": None,
            "ordered_pair_coverage": None,
            "order_mode": "fixed",
            "terminal": True,
            "final_candidate_id": final_treatment_id,
            "final_candidate": final_candidate,
        }

    design_id = uuid.uuid4().hex
    terminal = len(parent_treatment_ids) == 2
    support = (
        {
            "parameters": {"v": 2, "b": 1, "r": 1, "k": 2, "lambda": 1},
            "blocks": [[0, 1]],
        }
        if terminal else _pairwise_support(len(parent_treatment_ids))
    )
    blocks = support["blocks"]
    parameters = support["parameters"]
    orderings = list(generate_orderings(2, mode=ordering_mode))
    resolution = len(blocks) * len(orderings)
    review_budget = 3 * resolution

    def candidate_stream():
        return iter_candidates(
            blocks,
            parent_treatment_ids,
            order_mode=ordering_mode,
            max_candidates=resolution,
            id_prefix=design_id,
        )

    coverage = ordered_pair_coverage(
        candidate.clip_ids for candidate in candidate_stream()
    )
    catalog.create_virtual_design(
        plan["media_type"],
        parameters,
        ordering_mode,
        resolution,
        review_budget,
        blocks,
        candidate_stream(),
        plan_id,
        parent_treatment_ids,
        design_id=design_id,
    )
    return {
        "complete": False,
        "plan_id": plan_id,
        "design_id": design_id,
        "parent_design_id": parent_design_id,
        "treatment_count": len(parent_treatment_ids),
        "candidate_count": resolution,
        "candidate_review_count": resolution,
        "parameters": parameters,
        "ordered_pair_coverage": coverage,
        "order_mode": ordering_mode,
        "terminal": terminal,
    }


def summarize_candidate_segments(catalog, candidates):
    candidates = list(candidates)
    expanded = catalog.expand_virtual_sequences(
        candidate["ordered_clip_ids"] for candidate in candidates
    )
    expanded_by_candidate = {
        candidate["candidate_id"]: segment_ids
        for candidate, segment_ids in zip(candidates, expanded)
    }
    all_segment_ids = [
        segment_id
        for segment_ids in expanded_by_candidate.values()
        for segment_id in segment_ids
    ]
    segment_by_id = {
        segment["segment_id"]: segment
        for segment in catalog.get_virtual_segments(
            list(dict.fromkeys(all_segment_ids))
        )
    }
    summaries = {}
    for candidate in candidates:
        summaries[candidate["candidate_id"]] = [
            {
                "segment_id": segment_id,
                "media_id": segment_by_id[segment_id]["media_id"],
                "path": segment_by_id[segment_id]["path"],
                "start_seconds": segment_by_id[segment_id]["start_seconds"],
                "duration_seconds": segment_by_id[segment_id][
                    "duration_seconds"
                ],
            }
            for segment_id in expanded_by_candidate[
                candidate["candidate_id"]
            ]
        ]
    return summaries
