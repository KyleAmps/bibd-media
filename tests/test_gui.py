from bibd_media.gui import (
    choose_treatment_clip_ids,
    estimate_cut_seconds,
    estimate_initial_seconds,
    format_eta,
)


def test_format_eta_uses_readable_units():
    assert format_eta(None) == "estimating"
    assert format_eta(59) == "59s"
    assert format_eta(61) == "1m 1s"
    assert format_eta(3660) == "1h 1m"


def test_initial_eta_includes_review_budget_and_input_size():
    small = estimate_initial_seconds(2, 1_000_000, 10)
    larger = estimate_initial_seconds(14, 50_000_000, 63)

    assert larger > small
    assert larger >= 63 * 90


def test_cut_eta_counts_only_complete_clips_and_media_type():
    records = [
        {"duration_seconds": 31.4},
        {"duration_seconds": 16.0},
    ]

    assert estimate_cut_seconds(records, 15, "audio") == 3
    assert estimate_cut_seconds(records, 15, "video") == 36


def test_treatment_selection_uses_distinct_sources_first():
    records = [
        {"media_id": "first", "path": r"C:\media\a.wav"},
        {"media_id": "second", "path": r"C:\media\b.wav"},
    ]
    clips = [
        {"clip_id": "a0", "media_id": "first", "ordinal": 0},
        {"clip_id": "a1", "media_id": "first", "ordinal": 1},
        {"clip_id": "b0", "media_id": "second", "ordinal": 0},
    ]

    assert choose_treatment_clip_ids(records, clips, 2) == ["a0", "b0"]
