import pytest

from bibd_media.segments import (
    SegmentPlanError,
    count_segments,
    segment_duration_seconds,
    select_virtual_segments,
)


def test_beat_grid_duration_and_complete_segment_count():
    duration = segment_duration_seconds(120, 4, 16)

    assert duration == 2.0
    assert count_segments(9.9, duration) == 4
    assert count_segments(9.9, duration, offset_seconds=1) == 4


@pytest.mark.parametrize(
    ("bpm", "subdivisions", "units"),
    [
        (39, 4, 16),
        (120, 3, 16),
        (240, 8, 1),
        (120, 4, 65),
    ],
)
def test_beat_grid_rejects_out_of_bounds_settings(
    bpm, subdivisions, units
):
    with pytest.raises(SegmentPlanError):
        segment_duration_seconds(bpm, subdivisions, units)


def test_virtual_selection_is_deterministic_and_does_not_expand_full_grid():
    sources = [
        {
            "media_id": "media-{}".format(index),
            "path": "source-{}.wav".format(index),
            "duration_seconds": 200,
        }
        for index in range(10)
    ]

    first = select_virtual_segments(sources, 7, 2, "plan-id")
    second = select_virtual_segments(sources, 7, 2, "plan-id")

    assert first == second
    assert first["total_available"] == 1000
    assert len(first["segments"]) == 7
    assert len({
        segment.media_id for segment in first["segments"]
    }) == 7
    assert all(
        segment.start_seconds < 200
        for segment in first["segments"]
    )


def test_virtual_selection_rejects_too_few_available_windows():
    with pytest.raises(SegmentPlanError, match="chosen BIBD needs 3"):
        select_virtual_segments(
            [{
                "media_id": "short",
                "path": "short.wav",
                "duration_seconds": 3.9,
            }],
            3,
            2,
            "plan-id",
        )
