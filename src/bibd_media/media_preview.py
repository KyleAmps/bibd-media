"""Bounded in-memory timeline previews for the segment editor."""

import math
import struct

from bibd_media.ffmpeg import _run, iter_pcm_chunks


def audio_waveform(path, duration_seconds, points=600):
    if duration_seconds <= 0 or points < 1:
        raise ValueError("waveform duration and point count must be positive")
    sample_rate = 8000
    expected_samples = duration_seconds * sample_rate
    chunk_size = min(4096, max(1, math.ceil(expected_samples / points)))
    bins = [[0, 0] for _ in range(points)]
    offset = 0
    for chunk in iter_pcm_chunks(
        path, sample_rate=sample_rate, channels=1,
        samples_per_chunk=chunk_size, threads=2,
    ):
        values = [sample for (sample,) in struct.iter_unpack("<h", chunk)]
        if not values:
            continue
        index = min(
            points - 1, int((offset + len(values) / 2) * points / expected_samples)
        )
        bins[index][0] = min(bins[index][0], min(values))
        bins[index][1] = max(bins[index][1], max(values))
        offset += len(values)
    if not offset:
        raise ValueError("audio decoder returned no samples")
    return bins


def video_thumbnails(path, duration_seconds, count=6):
    if duration_seconds <= 0 or count < 1:
        raise ValueError("video duration and thumbnail count must be positive")
    frames = []
    for index in range(count):
        position = duration_seconds * index / count
        frame = _run([
            "-nostdin", "-hide_banner", "-loglevel", "error",
            "-threads", "2", "-ss", "{:.6f}".format(position),
            "-i", path, "-an", "-frames:v", "1",
            "-filter_threads", "1", "-vf",
            "scale=120:68:force_original_aspect_ratio=decrease,"
            "pad=120:68:(ow-iw)/2:(oh-ih)/2",
            "-threads", "2", "-f", "image2pipe", "-vcodec", "ppm", "pipe:1",
        ], "ffmpeg")
        if not frame and frames:
            frame = frames[-1]
        if not frame:
            raise ValueError("video decoder returned an empty thumbnail")
        frames.append(frame)
    return frames
