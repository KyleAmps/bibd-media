"""Streaming, local onset-envelope tempo estimates for user confirmation."""

import math
import statistics
import struct

from bibd_media.ffmpeg import iter_pcm_chunks

MIN_TEMPO_PERIODICITY_SCORE = 0.15
TEMPO_AGREEMENT_TOLERANCE = 0.04


class TempoDetectionError(ValueError):
    """Raised when a source does not yield a useful tempo estimate."""


def estimate_bpm_from_envelope(
    envelope,
    frame_rate=50.0,
    minimum_bpm=40.0,
    maximum_bpm=240.0,
    maximum_candidates=3,
):
    if frame_rate <= 0 or minimum_bpm <= 0 or maximum_bpm <= minimum_bpm:
        raise ValueError("invalid tempo detector bounds")
    values = [float(value) for value in envelope]
    minimum_frames = int(frame_rate * 8)
    if len(values) < minimum_frames:
        raise TempoDetectionError(
            "at least 8 seconds of decoded audio are required"
        )
    if any(not math.isfinite(value) for value in values):
        raise TempoDetectionError("audio onset envelope is not finite")

    onset = [
        max(0.0, values[index] - values[index - 1])
        for index in range(1, len(values))
    ]
    mean = sum(onset) / len(onset)
    centered = [max(0.0, value - mean) for value in onset]
    energy = sum(value * value for value in centered)
    if energy <= 1e-12:
        raise TempoDetectionError(
            "no repeating onset pattern was detected"
        )

    minimum_lag = max(1, int(frame_rate * 60 / maximum_bpm))
    maximum_lag = min(
        len(centered) // 2,
        int(math.ceil(frame_rate * 60 / minimum_bpm)),
    )
    scores = {}
    for lag in range(minimum_lag, maximum_lag + 1):
        overlap_energy = sum(
            centered[index] * centered[index]
            for index in range(lag, len(centered))
        )
        if overlap_energy <= 1e-12:
            continue
        product = sum(
            centered[index] * centered[index - lag]
            for index in range(lag, len(centered))
        )
        denominator = math.sqrt(energy * overlap_energy)
        scores[lag] = product / denominator if denominator else 0.0
    peaks = [
        lag for lag, score in scores.items()
        if score > 0
        and score >= scores.get(lag - 1, -1)
        and score >= scores.get(lag + 1, -1)
    ]
    peaks.sort(key=lambda lag: scores[lag], reverse=True)

    candidates = []
    for lag in peaks:
        bpm = round(frame_rate * 60 / lag, 1)
        if not minimum_bpm <= bpm <= maximum_bpm:
            continue
        if any(abs(bpm - row["bpm"]) < 2.0 for row in candidates):
            continue
        candidates.append({
            "bpm": bpm,
            "score": round(scores[lag], 4),
            "lag_frames": lag,
        })
        if len(candidates) == maximum_candidates:
            break
    if not candidates:
        raise TempoDetectionError(
            "no stable tempo peak was found between {} and {} BPM".format(
                minimum_bpm, maximum_bpm
            )
        )
    return candidates


def estimate_bpm_from_file(
    path,
    sample_rate=8000,
    frame_rate=100,
    seconds=15,
    threads=2,
):
    samples_per_frame = int(sample_rate / frame_rate)
    if samples_per_frame < 1:
        raise ValueError("frame rate exceeds the audio sample rate")
    frames = []
    chunks = iter_pcm_chunks(
        path,
        sample_rate=sample_rate,
        channels=1,
        samples_per_chunk=samples_per_frame,
        threads=threads,
    )
    try:
        for chunk in chunks:
            sample_count = len(chunk) // 2
            if not sample_count:
                continue
            square_sum = sum(
                sample * sample
                for (sample,) in struct.iter_unpack("<h", chunk)
            )
            frames.append(math.sqrt(square_sum / sample_count))
            if len(frames) >= seconds * frame_rate:
                break
    finally:
        chunks.close()
    return estimate_bpm_from_envelope(frames, frame_rate=frame_rate)


def detect_bpm_from_first_sources(
    media_files, maximum_sources=20, analysis_seconds=15
):
    attempts = []
    estimates = []
    for media in list(media_files)[:maximum_sources]:
        if not media["has_audio"]:
            attempts.append({
                "media_id": media["media_id"],
                "path": media["path"],
                "error": "no audio stream",
            })
            continue
        try:
            candidates = estimate_bpm_from_file(
                media["path"], seconds=analysis_seconds
            )
        except (OSError, TempoDetectionError, RuntimeError) as error:
            attempts.append({
                "media_id": media["media_id"],
                "path": media["path"],
                "error": str(error),
            })
            continue
        attempt = {
            "media_id": media["media_id"],
            "path": media["path"],
            "candidates": candidates,
        }
        attempts.append(attempt)
        if candidates[0]["score"] < MIN_TEMPO_PERIODICITY_SCORE:
            attempt["error"] = (
                "weak periodicity score {:.3f}; minimum is {:.2f}".format(
                    candidates[0]["score"], MIN_TEMPO_PERIODICITY_SCORE
                )
            )
            continue
        estimates.append(candidates[0]["bpm"])

    if not estimates:
        return {"bpm": None, "attempts": attempts}

    ordered = sorted(estimates)
    largest_group = []
    for index, lower in enumerate(ordered):
        group = [
            bpm for bpm in ordered[index:]
            if bpm <= lower * (1 + TEMPO_AGREEMENT_TOLERANCE)
        ]
        if len(group) > len(largest_group):
            largest_group = group
    return {
        "bpm": round(statistics.median(largest_group), 1),
        "score": len(largest_group) / len(attempts),
        "agreeing_sources": len(largest_group),
        "usable_sources": len(estimates),
        "attempts": attempts,
    }
