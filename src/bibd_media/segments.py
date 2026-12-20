"""Beat-grid arithmetic and deterministic virtual segment selection."""

from dataclasses import dataclass
import math
import uuid


ALLOWED_SUBDIVISIONS_PER_BEAT = (1, 2, 4, 8)
MAX_UNITS_PER_SEGMENT = 64
MIN_SEGMENT_DURATION_SECONDS = 0.25
MIN_BPM = 40.0
MAX_BPM = 240.0


class SegmentPlanError(ValueError):
    """Raised when a beat-grid plan cannot produce usable segments."""


@dataclass(frozen=True)
class SegmentWindow:
    segment_id: str
    media_id: str
    ordinal: int
    start_seconds: float
    duration_seconds: float

    def as_dict(self):
        return {
            "segment_id": self.segment_id,
            "media_id": self.media_id,
            "ordinal": self.ordinal,
            "start_seconds": self.start_seconds,
            "duration_seconds": self.duration_seconds,
        }


def segment_duration_seconds(bpm, subdivisions_per_beat, units_per_segment):
    try:
        bpm = float(bpm)
    except (TypeError, ValueError) as error:
        raise SegmentPlanError("BPM must be numeric") from error
    if not math.isfinite(bpm) or not MIN_BPM <= bpm <= MAX_BPM:
        raise SegmentPlanError(
            "BPM must be between {} and {}".format(MIN_BPM, MAX_BPM)
        )
    if subdivisions_per_beat not in ALLOWED_SUBDIVISIONS_PER_BEAT:
        raise SegmentPlanError(
            "subdivisions per beat must be one of {}".format(
                ", ".join(map(str, ALLOWED_SUBDIVISIONS_PER_BEAT))
            )
        )
    if (
        not isinstance(units_per_segment, int)
        or isinstance(units_per_segment, bool)
        or not 1 <= units_per_segment <= MAX_UNITS_PER_SEGMENT
    ):
        raise SegmentPlanError(
            "grid units per segment must be between 1 and {}".format(
                MAX_UNITS_PER_SEGMENT
            )
        )
    grid_interval = 60.0 / (bpm * subdivisions_per_beat)
    duration = grid_interval * units_per_segment
    if duration < MIN_SEGMENT_DURATION_SECONDS:
        raise SegmentPlanError(
            "segment duration {:.3f}s is too short; use more grid units or "
            "a coarser subdivision (minimum {:.2f}s)".format(
                duration, MIN_SEGMENT_DURATION_SECONDS
            )
        )
    return duration


def count_segments(duration_seconds, segment_seconds, offset_seconds=0.0):
    try:
        duration_seconds = float(duration_seconds)
        offset_seconds = float(offset_seconds)
    except (TypeError, ValueError) as error:
        raise SegmentPlanError(
            "source duration and grid offset must be numeric"
        ) from error
    if (
        not math.isfinite(duration_seconds)
        or not math.isfinite(offset_seconds)
        or duration_seconds < 0
        or offset_seconds < 0
        or segment_seconds <= 0
    ):
        raise SegmentPlanError(
            "source duration and grid offset must be nonnegative"
        )
    if offset_seconds >= duration_seconds:
        return 0
    return int(math.floor(
        (duration_seconds - offset_seconds) / segment_seconds + 1e-9
    ))


def _spread_indices(pool_size, selected_count):
    if not 0 <= selected_count <= pool_size:
        raise ValueError("selected_count must fit within the pool")
    if selected_count == 0:
        return []
    return [
        int((index + 0.5) * pool_size / selected_count)
        for index in range(selected_count)
    ]


def select_virtual_segments(
    media_files,
    treatment_count,
    segment_seconds,
    plan_id,
    offset_seconds=0.0,
):
    """Select only treatment windows; never enumerate or encode the full grid."""
    if (
        not isinstance(treatment_count, int)
        or isinstance(treatment_count, bool)
        or treatment_count < 1
    ):
        raise SegmentPlanError("treatment_count must be a positive integer")
    sources = sorted(
        media_files,
        key=lambda media: str(media["path"]).casefold(),
    )
    counts = {
        media["media_id"]: count_segments(
            media["duration_seconds"], segment_seconds, offset_seconds
        )
        for media in sources
    }
    eligible = [
        media for media in sources if counts[media["media_id"]] > 0
    ]
    total_available = sum(counts.values())
    if total_available < treatment_count:
        raise SegmentPlanError(
            "the selected files provide {} complete segments; the chosen "
            "BIBD needs {}".format(total_available, treatment_count)
        )
    if len(eligible) > treatment_count:
        eligible = [
            eligible[index]
            for index in _spread_indices(len(eligible), treatment_count)
        ]

    quotas = {media["media_id"]: 1 for media in eligible}
    remaining = treatment_count - len(eligible)
    while remaining:
        added = False
        for media in eligible:
            media_id = media["media_id"]
            if quotas[media_id] < counts[media_id]:
                quotas[media_id] += 1
                remaining -= 1
                added = True
                if remaining == 0:
                    break
        if not added:
            raise SegmentPlanError(
                "could not allocate the requested treatment segments"
            )

    selected = []
    selected_by_media = {}
    for media in eligible:
        media_id = media["media_id"]
        quota = quotas[media_id]
        ordinals = _spread_indices(counts[media_id], quota)
        selected_by_media[media_id] = ordinals
        for ordinal in ordinals:
            selected.append(SegmentWindow(
                segment_id=uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    "bibd-media:{}:{}:{}".format(
                        plan_id, media_id, ordinal
                    ),
                ).hex,
                media_id=media_id,
                ordinal=ordinal,
                start_seconds=(
                    float(offset_seconds) + ordinal * segment_seconds
                ),
                duration_seconds=segment_seconds,
            ))
    return {
        "segments": selected,
        "available_by_media": counts,
        "selected_ordinals_by_media": selected_by_media,
        "total_available": total_available,
    }
