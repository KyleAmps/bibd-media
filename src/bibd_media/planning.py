"""Build persisted BIBD plans over virtual beat-aligned media segments."""

import uuid

from bibd_media.bibd import generate_projective_plane
from bibd_media.compare import create_review_session
from bibd_media.design import iter_candidates
from bibd_media.memory import assert_proxy_storage_budget
from bibd_media.ordering import generate_orderings, ordered_pair_coverage
from bibd_media.segments import (
    segment_duration_seconds,
    select_virtual_segments,
)


def create_beat_grid_design(
    catalog,
    media_files,
    media_type,
    bpm,
    subdivisions_per_beat,
    units_per_segment,
    plane_order=2,
    ordering_mode="cyclic",
    offset_seconds=0.0,
    detected_media_id=None,
    detected_bpm=None,
    detection_score=None,
    proxy_path="data/proxies",
):
    support = generate_projective_plane(plane_order)
    parameters = support["parameters"]
    block_size = parameters["k"]
    if media_type == "video" and block_size > 5:
        raise ValueError("video block size is limited to k<=5")
    if media_type == "audio" and block_size > 6:
        raise ValueError("audio block size is limited to k<=6")

    segment_seconds = segment_duration_seconds(
        bpm, subdivisions_per_beat, units_per_segment
    )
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
    session_id = create_review_session(
        catalog, design_id, review_budget, seed=0
    )
    return {
        "plan_id": plan_id,
        "design_id": design_id,
        "session_id": session_id,
        "parameters": parameters,
        "segment_duration_seconds": segment_seconds,
        "total_available_segments": selected["total_available"],
        "available_segments_by_media": selected["available_by_media"],
        "selected_segment_count": len(selected_ids),
        "candidate_count": resolution,
        "comparison_count": review_budget,
        "order_mode": ordering_mode,
        "ordered_pair_coverage": coverage,
        "proxy_storage_estimate": storage_estimate,
    }


def summarize_candidate_segments(catalog, candidates):
    all_segment_ids = []
    for candidate in candidates:
        all_segment_ids.extend(candidate["ordered_clip_ids"])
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
            for segment_id in candidate["ordered_clip_ids"]
        ]
    return summaries
