"""Build persisted BIBD plans over virtual beat-aligned media segments."""

from itertools import combinations
import math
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


def supported_block_sizes(treatment_count):
    """Return block sizes backed by small, validated design families."""
    sizes = {2} if treatment_count >= 3 else set()
    if 4 <= treatment_count <= 6:
        sizes.add(treatment_count - 1)
    if 5 <= treatment_count <= 7:
        sizes.add(treatment_count - 2)
    if treatment_count == 6:
        sizes.add(3)
    if treatment_count == 7:
        sizes.update((3, 4))
    elif treatment_count == 13:
        sizes.add(4)
    elif treatment_count == 21:
        sizes.add(5)
    return tuple(sorted(sizes))


def selected_design_parameters(treatment_count, block_size):
    if (
        not isinstance(block_size, int) or isinstance(block_size, bool)
        or block_size not in supported_block_sizes(treatment_count)
    ):
        raise ValueError(
            "no supported design for v={} and k={}; supported k: {}".format(
                treatment_count, block_size,
                ", ".join(map(str, supported_block_sizes(treatment_count))) or "none",
            )
        )
    if block_size == 2:
        return {
            "v": treatment_count, "b": treatment_count * (treatment_count - 1) // 2,
            "r": treatment_count - 1, "k": 2, "lambda": 1,
        }
    if (treatment_count, block_size) == (6, 3):
        return {"v": 6, "b": 10, "r": 5, "k": 3, "lambda": 2}
    if block_size == treatment_count - 2:
        return {
            "v": treatment_count, "b": treatment_count * (treatment_count - 1) // 2,
            "r": (treatment_count - 1) * (treatment_count - 2) // 2,
            "k": block_size,
            "lambda": (treatment_count - 2) * (treatment_count - 3) // 2,
        }
    return {
        "v": treatment_count, "b": treatment_count, "r": block_size,
        "k": block_size,
        "lambda": block_size - 1 if treatment_count == block_size + 1
        else 2 if (treatment_count, block_size) == (7, 4) else 1,
    }


def _selected_support(treatment_count, block_size):
    expected = selected_design_parameters(treatment_count, block_size)
    if block_size == 2:
        return _pairwise_support(treatment_count)
    if (treatment_count, block_size) == (6, 3):
        blocks = [
            [5, index, (index + 1) % 5] for index in range(5)
        ] + [
            [index, (index + 1) % 5, (index + 3) % 5] for index in range(5)
        ]
    elif block_size == treatment_count - 2:
        blocks = [
            [point for point in range(treatment_count) if point not in omitted]
            for omitted in combinations(range(treatment_count), 2)
        ]
    elif treatment_count == block_size + 1:
        blocks = [
            [point for point in range(treatment_count) if point != omitted]
            for omitted in range(treatment_count)
        ]
    else:
        order = {7: 2, 13: 3, 21: 4}[treatment_count]
        blocks = generate_projective_plane(order)["blocks"]
        if (treatment_count, block_size) == (7, 4):
            blocks = [
                [point for point in range(treatment_count) if point not in block]
                for block in blocks
            ]
    parameters = validate_blocks(
        treatment_count, block_size, expected["lambda"], blocks
    )["parameters"]
    if parameters != expected:
        raise ValueError("constructed design does not match expected parameters")
    return {"parameters": parameters, "blocks": blocks}


def create_selected_segment_design(
    catalog, media_files, media_type, bpm, selections,
    ordering_mode="fixed", detected_bpm=None, detection_score=None,
    proxy_path="data/proxies", block_size=2,
):
    """Persist user-selected windows and build a supported BIBD."""
    segment_duration_seconds(bpm, 1, 4)
    if len(selections) < 3:
        raise ValueError("select at least three segments for a BIBD")
    sources_by_id = {source["media_id"]: source for source in media_files}
    if len(sources_by_id) != len(media_files) or any(
        source["media_type"] != media_type for source in media_files
    ):
        raise ValueError("all sources must have the same registered media type")
    plan_id = uuid.uuid4().hex
    segments = []
    ordinals = {media_id: [] for media_id in sources_by_id}
    for selection in selections:
        media_id = selection["media_id"]
        if media_id not in sources_by_id:
            raise ValueError("a selected segment has an unknown source")
        start = float(selection["start_seconds"])
        end = float(selection["end_seconds"])
        if (
            not math.isfinite(start) or not math.isfinite(end)
            or start < 0 or end <= start
            or end > sources_by_id[media_id]["duration_seconds"]
        ):
            raise ValueError("selected segment boundaries are outside the source")
        ordinal = len(ordinals[media_id])
        ordinals[media_id].append(ordinal)
        segments.append({
            "segment_id": uuid.uuid4().hex,
            "media_id": media_id,
            "ordinal": ordinal,
            "start_seconds": start,
            "duration_seconds": end - start,
        })

    count = len(segments)
    parameters = selected_design_parameters(count, block_size)
    orderings = list(generate_orderings(block_size, mode=ordering_mode))
    resolution = parameters["b"] * len(orderings)
    durations = sorted(
        (segment["duration_seconds"] for segment in segments), reverse=True
    )
    storage_estimate = assert_proxy_storage_budget(
        proxy_path, resolution, media_type, sum(durations[:block_size])
    )
    support = _selected_support(count, block_size)
    selected_ids = [segment["segment_id"] for segment in segments]
    catalog.create_beat_grid_plan(
        media_type=media_type, bpm=bpm, subdivisions_per_beat=1,
        units_per_segment=4, beats_per_bar=4,
        segment_duration_seconds=segment_duration_seconds(bpm, 1, 4),
        offset_seconds=0, segments=segments, plan_id=plan_id,
        sources=[
            {
                "media_id": source["media_id"],
                "available_segments": len(ordinals[source["media_id"]]),
                "selected_ordinals": ordinals[source["media_id"]],
            }
            for source in media_files
        ],
        detected_bpm=detected_bpm, detection_score=detection_score,
    )
    design_id = uuid.uuid4().hex

    def candidate_stream():
        return iter_candidates(
            support["blocks"], selected_ids, order_mode=ordering_mode,
            max_candidates=resolution, id_prefix=design_id,
        )

    coverage = ordered_pair_coverage(
        candidate.clip_ids for candidate in candidate_stream()
    )
    catalog.create_virtual_design(
        media_type, support["parameters"], ordering_mode, resolution,
        3 * resolution, support["blocks"], candidate_stream(), plan_id,
        selected_ids, design_id=design_id,
    )
    return {
        "plan_id": plan_id, "design_id": design_id,
        "parameters": support["parameters"],
        "support_design": (
            "complete-pair BIBD" if block_size == 2 else "validated BIBD"
        ),
        "selected_segment_count": count,
        "candidate_count": resolution, "candidate_review_count": resolution,
        "order_mode": ordering_mode, "ordered_pair_coverage": coverage,
        "proxy_storage_estimate": storage_estimate,
    }


def create_beat_grid_design(
    catalog,
    media_files,
    media_type,
    bpm,
    subdivisions_per_beat,
    units_per_segment,
    treatment_count=7,
    ordering_mode="fixed",
    offset_seconds=0.0,
    detected_media_id=None,
    detected_bpm=None,
    detection_score=None,
    proxy_path="data/proxies",
    beats_per_bar=4,
):
    if (
        not isinstance(treatment_count, int)
        or isinstance(treatment_count, bool)
        or treatment_count < 3
    ):
        raise ValueError("the requested treatment count v must be at least 3")
    if (
        not isinstance(beats_per_bar, int)
        or isinstance(beats_per_bar, bool)
        or beats_per_bar < 1
    ):
        raise ValueError("beats per bar must be a positive integer")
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
    if total_available < 3:
        raise ValueError(
            "only {} complete equal-length segment(s) are available; at "
            "least three are required for a comparison design".format(
                total_available
            )
        )

    selected_treatment_count = min(treatment_count, total_available)
    block_size = 2
    if media_type == "video" and block_size > 5:
        raise ValueError("video block size is limited to k<=5")
    if media_type == "audio" and block_size > 6:
        raise ValueError("audio block size is limited to k<=6")
    orderings = list(generate_orderings(block_size, mode=ordering_mode))
    resolution = (
        selected_treatment_count * (selected_treatment_count - 1) // 2
        * len(orderings)
    )
    review_budget = 3 * resolution
    storage_estimate = assert_proxy_storage_budget(
        proxy_path,
        resolution,
        media_type,
        block_size * segment_seconds,
    )
    support = _pairwise_support(selected_treatment_count)
    parameters = support["parameters"]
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
        beats_per_bar=beats_per_bar,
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
        "support_design": "complete-pair BIBD",
        "requested_treatment_count": treatment_count,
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
    block_size=2,
    proxy_path="data/proxies",
):
    """Build the next BIBD from distinct sequences marked good."""
    if (
        not isinstance(block_size, int) or isinstance(block_size, bool)
        or not 2 <= block_size <= 5
    ):
        raise ValueError("block size k must be an integer from 2 to 5")
    plan_details = catalog.get_beat_grid_plan(plan_id)
    plan = plan_details["plan"]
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

    terminal = len(unique_sequences) == 2
    if terminal:
        if block_size != 2:
            raise ValueError("the final two-parent stage requires k=2")
        parameters = {"v": 2, "b": 1, "r": 1, "k": 2, "lambda": 1}
    else:
        parameters = selected_design_parameters(len(unique_sequences), block_size)
    orderings = list(generate_orderings(block_size, mode=ordering_mode))
    resolution = parameters["b"] * len(orderings)
    expanded = catalog.expand_virtual_sequences(
        [candidate["ordered_clip_ids"] for candidate in unique_sequences],
        plan_id=plan_id,
    )
    durations = {
        segment["segment_id"]: segment["duration_seconds"]
        for segment in plan_details["segments"]
    }
    parent_durations = sorted(
        (sum(durations[segment_id] for segment_id in sequence)
         for sequence in expanded),
        reverse=True,
    )
    assert_proxy_storage_budget(
        proxy_path, resolution, plan["media_type"],
        sum(parent_durations[:block_size]),
    )
    support = (
        {"parameters": parameters, "blocks": [[0, 1]]}
        if terminal else _selected_support(len(unique_sequences), block_size)
    )
    blocks = support["blocks"]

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
