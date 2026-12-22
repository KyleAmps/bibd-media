"""Position and mux a separate reference soundtrack with a video sequence."""

import math
import shutil
from pathlib import Path
import uuid

from bibd_media.ffmpeg import _run, probe_media
from bibd_media.memory import assert_render_resources


def soundtrack_position(seconds, duration, bpm, snap=False, origin=0.0):
    values = (seconds, duration, bpm, origin)
    if not all(math.isfinite(float(value)) for value in values):
        raise ValueError("soundtrack positions and BPM must be finite")
    if duration <= 0 or bpm <= 0:
        raise ValueError("soundtrack duration and BPM must be positive")
    position = min(float(duration), max(0.0, float(seconds)))
    if snap:
        beat = 60.0 / float(bpm)
        first = math.ceil((0.0 - origin) / beat - 1e-10)
        last = math.floor((duration - origin) / beat + 1e-10)
        if first > last:
            raise ValueError("No beat-grid point lies within the soundtrack.")
        index = min(last, max(first, round((position - origin) / beat)))
        position = min(float(duration), max(0.0, origin + index * beat))
    return position


def mux_soundtrack(
    video_path, soundtrack, destination, *, threads=2,
    minimum_free_disk_gb=10, high_quality=False, progress_callback=None,
):
    """Create a synchronized video, padding the reference with silence."""
    if not 1 <= threads <= 2:
        raise ValueError("FFmpeg thread count must be between 1 and 2")
    video = Path(video_path).expanduser().resolve()
    audio = Path(soundtrack["path"]).expanduser().resolve()
    target = Path(destination).expanduser().resolve()
    if target in (video, audio):
        raise ValueError("soundtrack output must not overwrite an input")
    if target.exists():
        raise FileExistsError("Refusing to overwrite an existing file: {}".format(target))
    stat = audio.stat()
    if (
        stat.st_size != soundtrack["size_bytes"]
        or stat.st_mtime_ns != soundtrack["modified_ns"]
    ):
        raise ValueError("Reference audio changed since selection; choose it again.")
    position = float(soundtrack["position"])
    duration = float(soundtrack["duration"])
    if not math.isfinite(position) or not 0 <= position <= duration:
        raise ValueError("soundtrack start position is outside the audio file")
    metadata = probe_media(video)
    if metadata["media_type"] != "video":
        raise ValueError("soundtrack can only be combined with video")
    video_duration = float(metadata["duration_seconds"])
    target.parent.mkdir(parents=True, exist_ok=True)
    assert_render_resources(
        target.parent, minimum_ram_mb=0, minimum_disk_gb=minimum_free_disk_gb
    )
    temporary = target.with_name(
        ".{}-{}{}".format(target.stem, uuid.uuid4().hex, target.suffix)
    )
    inputs = "[2:a][1:a]"
    count = 2
    if not soundtrack["mute_video_audio"] and metadata["channels"] is not None:
        inputs += "[0:a]"
        count += 1
    filters = "{}amix=inputs={}:duration=first:normalize=0[a]".format(inputs, count)
    arguments = [
        "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", str(threads),
        "-i", video, "-ss", "{:.9f}".format(position), "-i", audio,
        "-f", "lavfi", "-t", "{:.9f}".format(video_duration),
        "-i", "anullsrc=r=48000:cl=stereo",
        "-filter_complex_threads", "1",
        "-filter_complex", filters, "-map", "0:v:0", "-map", "[a]",
        "-t", "{:.9f}".format(video_duration), "-c:v", "copy",
        "-c:a", "aac", "-b:a", "256k" if high_quality else "96k",
        "-ac", "2", "-ar", "48000", "-threads", str(threads),
        "-movflags", "+faststart",
    ]
    if progress_callback is not None:
        arguments.extend(["-progress", "pipe:1", "-nostats"])
    arguments.extend(["-y", temporary])
    try:
        if progress_callback is None:
            _run(arguments, "ffmpeg")
        else:
            _run(arguments, "ffmpeg", progress_callback=progress_callback)
        if not temporary.is_file() or not temporary.stat().st_size:
            raise RuntimeError("FFmpeg produced an empty soundtrack preview")
        created = False
        complete = False
        try:
            with target.open("xb") as output:
                created = True
                with temporary.open("rb") as source:
                    shutil.copyfileobj(source, output)
            complete = True
        finally:
            if created and not complete:
                target.unlink(missing_ok=True)
        return target
    finally:
        temporary.unlink(missing_ok=True)
