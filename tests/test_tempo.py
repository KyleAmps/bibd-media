import pytest

import bibd_media.tempo as tempo
from bibd_media.tempo import (
    TempoDetectionError,
    detect_bpm_from_first_sources,
    estimate_bpm_from_envelope,
)


def test_periodic_onset_envelope_recovers_tempo():
    envelope = [0.0] * 500
    for frame in range(0, len(envelope), 25):
        envelope[frame] = 1.0

    candidates = estimate_bpm_from_envelope(envelope)

    assert candidates[0]["bpm"] == 120.0
    assert candidates[0]["score"] > 0.9


def test_tempo_detector_requires_eight_seconds_of_audio():
    with pytest.raises(TempoDetectionError, match="at least 8 seconds"):
        estimate_bpm_from_envelope([0.0] * 200)


def test_file_tempo_scan_uses_bounded_downsampled_pcm(monkeypatch):
    observed = {}

    def fake_chunks(
        _path, sample_rate, channels, samples_per_chunk, threads
    ):
        observed.update({
            "sample_rate": sample_rate,
            "channels": channels,
            "samples_per_chunk": samples_per_chunk,
            "threads": threads,
        })
        for _ in range(1000):
            observed["chunks"] = observed.get("chunks", 0) + 1
            yield b"\0\0" * samples_per_chunk

    monkeypatch.setattr(tempo, "iter_pcm_chunks", fake_chunks)
    with pytest.raises(TempoDetectionError, match="no repeating onset"):
        tempo.estimate_bpm_from_file("source.wav")

    assert observed == {
        "sample_rate": 8000,
        "channels": 1,
        "samples_per_chunk": 160,
        "threads": 2,
        "chunks": 750,
    }


def test_low_confidence_estimate_falls_back_to_next_source(monkeypatch):
    sources = [
        {
            "media_id": "first",
            "path": "first.wav",
            "channels": 1,
        },
        {
            "media_id": "second",
            "path": "second.wav",
            "channels": 1,
        },
        {
            "media_id": "third",
            "path": "third.wav",
            "channels": 1,
        },
        {
            "media_id": "fourth",
            "path": "fourth.wav",
            "channels": 1,
        },
    ]

    observed_windows = []

    def estimate(path, seconds=15):
        observed_windows.append(seconds)
        if path == "first.wav":
            return [{"bpm": 90.0, "score": 0.04}]
        return [{"bpm": 120.0, "score": 0.8}]

    monkeypatch.setattr(tempo, "estimate_bpm_from_file", estimate)
    result = detect_bpm_from_first_sources(
        sources, analysis_seconds=12
    )

    assert result["media_id"] == "second"
    assert result["bpm"] == 120.0
    assert observed_windows == [12, 12]
    assert len(result["attempts"]) == 2
    assert "weak periodicity score" in result["attempts"][0]["error"]


def test_detection_returns_manual_fallback_after_first_three_fail(monkeypatch):
    sources = [
        {
            "media_id": "source-{}".format(index),
            "path": "source-{}.wav".format(index),
            "channels": 1,
        }
        for index in range(4)
    ]

    def estimate(_path, seconds=15):
        raise TempoDetectionError("no periodic beat")

    monkeypatch.setattr(tempo, "estimate_bpm_from_file", estimate)
    result = detect_bpm_from_first_sources(sources)

    assert result["bpm"] is None
    assert len(result["attempts"]) == 3
