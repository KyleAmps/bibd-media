"""Safe FFmpeg/ffprobe wrappers and bounded-memory streaming decoders."""

import json
import math
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Dict, Iterator, Optional


class FFmpegError(RuntimeError):
    """Raised when an FFmpeg operation fails or required tools are missing."""


def subprocess_creation_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def missing_ffmpeg_tools():
    return [
        name for name in ("ffmpeg", "ffprobe")
        if shutil.which(name) is None
    ]


def ensure_ffmpeg_tools():
    missing = missing_ffmpeg_tools()
    if missing:
        raise FFmpegError(
            "required FFmpeg tools are missing from PATH: {}; install a full "
            "FFmpeg build and add its bin directory to PATH".format(
                ", ".join(missing)
            )
        )


def ensure_ffprobe():
    return _binary("ffprobe")


def _optional_integer(value):
    if value in (None, "N/A"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _binary(name):
    path = shutil.which(name)
    if path is None:
        raise FFmpegError(
            "{} was not found on PATH; install a full FFmpeg build".format(name)
        )
    return path


def _progress_seconds(value):
    try:
        hours, minutes, seconds = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except (AttributeError, TypeError, ValueError):
        return None


def _run(arguments, executable, timeout=None, progress_callback=None):
    command = [_binary(executable)] + [str(value) for value in arguments]
    if progress_callback is not None:
        with tempfile.TemporaryFile() as error_output:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=error_output,
                shell=False,
                creationflags=subprocess_creation_flags(),
            )
            progress = {}
            try:
                for line in process.stdout:
                    key, separator, value = (
                        line.decode("utf-8", errors="replace")
                        .strip()
                        .partition("=")
                    )
                    if not separator:
                        continue
                    progress[key] = value
                    if key == "progress":
                        seconds = _progress_seconds(
                            progress.get("out_time")
                        )
                        if seconds is None:
                            try:
                                seconds = (
                                    int(progress["out_time_us"]) / 1_000_000
                                )
                            except (KeyError, TypeError, ValueError):
                                seconds = None
                        if seconds is not None:
                            progress_callback(max(0.0, seconds))
                        progress.clear()
                returncode = process.wait(timeout=timeout)
            finally:
                if process.stdout is not None:
                    process.stdout.close()
                if process.poll() is None:
                    process.kill()
                    process.wait()
            error_output.seek(0)
            error_message = error_output.read().decode(
                "utf-8", errors="replace"
            ).strip()
        if returncode:
            raise FFmpegError(
                "{} failed with exit status {}: {}".format(
                    executable, returncode, error_message
                )
            )
        return b""

    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=timeout,
        shell=False,
        creationflags=subprocess_creation_flags(),
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise FFmpegError(
            "{} failed with exit status {}: {}".format(
                executable, result.returncode, message
            )
        )
    return result.stdout


def probe_media(path) -> Dict[str, object]:
    """Read media metadata from ffprobe without decoding the whole source."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError("media file does not exist: {}".format(source))
    payload = _run(
        [
            "-v", "error", "-show_format", "-show_streams", "-of", "json",
            source,
        ],
        "ffprobe",
    )
    try:
        details = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FFmpegError("ffprobe returned invalid JSON") from error
    if not isinstance(details, dict):
        raise FFmpegError("ffprobe JSON root must be an object")
    streams = details.get("streams", [])
    video = next((
        stream for stream in streams
        if stream.get("codec_type") == "video"
        and not stream.get("disposition", {}).get("attached_pic", 0)
    ), None)
    audio = next((stream for stream in streams
                  if stream.get("codec_type") == "audio"), None)
    if video is None and audio is None:
        raise FFmpegError("media contains no supported audio or video stream")
    format_duration = details.get("format", {}).get("duration")
    try:
        stream_durations = [
            float(stream["duration"]) for stream in streams
            if stream.get("duration") not in (None, "N/A")
        ]
        duration = (
            float(format_duration)
            if format_duration not in (None, "N/A")
            else max(stream_durations, default=0.0)
        )
    except (TypeError, ValueError) as error:
        raise FFmpegError("ffprobe returned an invalid duration") from error
    if not math.isfinite(duration) or duration <= 0:
        raise FFmpegError("media duration is missing or not positive")
    stat = source.stat()
    return {
        "path": str(source),
        "media_type": "video" if video is not None else "audio",
        "duration_seconds": duration,
        "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns,
        "width": _optional_integer(video.get("width")) if video else None,
        "height": _optional_integer(video.get("height")) if video else None,
        "sample_rate": _optional_integer(audio.get("sample_rate")) if audio else None,
        "channels": _optional_integer(audio.get("channels")) if audio else None,
        "streams": streams,
    }


def create_clip(
    source,
    destination,
    start_seconds,
    duration_seconds,
    media_type,
    threads=2,
    video_has_audio=None,
    width=640,
    height=360,
    frame_rate=30,
    progress_callback=None,
    high_quality=False,
):
    """Encode an accurate clip with standard streams; never modify the source."""
    if start_seconds < 0 or duration_seconds <= 0:
        raise ValueError("start must be nonnegative and duration must be positive")
    if media_type not in ("video", "audio"):
        raise ValueError("media_type must be 'video' or 'audio'")
    if not 1 <= threads <= 2:
        raise ValueError("FFmpeg thread count must be between 1 and 2")
    if width < 1 or height < 1 or frame_rate < 1:
        raise ValueError("video dimensions and frame rate must be positive")
    source_path = Path(source).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError("media file does not exist: {}".format(source_path))
    if source_path == destination_path:
        raise ValueError("clip destination must not overwrite the source media")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = destination_path.with_name(
        ".{}-{}{}".format(
            destination_path.stem, uuid.uuid4().hex, destination_path.suffix
        )
    )
    arguments = [
        "-nostdin", "-hide_banner", "-loglevel", "error",
        "-threads", str(threads),
        "-ss", "{:.6f}".format(start_seconds),
        "-i", source_path,
    ]
    if media_type == "video":
        if video_has_audio is None:
            metadata = probe_media(source_path)
            video_has_audio = any(
                stream.get("codec_type") == "audio"
                for stream in metadata["streams"]
            )
        if video_has_audio:
            arguments.extend(["-map", "0:v:0?", "-map", "0:a:0?"])
        else:
            arguments.extend([
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-map", "0:v:0?", "-map", "1:a:0",
            ])
        arguments.extend([
            "-t", "{:.6f}".format(duration_seconds),
            "-filter_threads", "1",
            "-vf",
            "fps={},scale={}:{}:force_original_aspect_ratio=decrease,"
            "pad={}:{}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p".format(
                frame_rate, width, height, width, height
            ),
            "-c:v", "libx264", "-preset", "medium" if high_quality else "ultrafast",
            "-crf", "18" if high_quality else "26",
            "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-b:a", "256k" if high_quality else "96k",
            "-ac", "2", "-ar", "48000",
        ])
    else:
        arguments.extend([
            "-t", "{:.6f}".format(duration_seconds),
            "-map", "0:a:0?", "-vn", "-c:a", "aac",
            "-b:a", "256k" if high_quality else "64k",
            "-ac", "2" if high_quality else "1",
            "-ar", "48000" if high_quality else "16000",
        ])
    if progress_callback is not None:
        arguments.extend(["-progress", "pipe:1", "-nostats"])
    arguments.extend([
        "-threads", str(threads), "-movflags", "+faststart", "-y",
        temporary_output,
    ])
    try:
        if progress_callback is None:
            _run(arguments, "ffmpeg")
        else:
            _run(
                arguments,
                "ffmpeg",
                progress_callback=progress_callback,
            )
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise FFmpegError("FFmpeg did not create a nonempty clip")
        os.replace(str(temporary_output), str(destination_path))
        return destination_path
    finally:
        temporary_output.unlink(missing_ok=True)


def _read_exact(stream, byte_count):
    parts = []
    remaining = byte_count
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b"".join(parts)


def _stream_command(arguments, chunk_bytes, allow_final_partial=False,
                    alignment_bytes=1):
    command = [_binary("ffmpeg")] + [str(value) for value in arguments]
    error_output = tempfile.TemporaryFile()
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=error_output,
        shell=False,
        creationflags=subprocess_creation_flags(),
    )
    try:
        while True:
            chunk = _read_exact(process.stdout, chunk_bytes)
            if not chunk:
                break
            if len(chunk) != chunk_bytes:
                if (
                    allow_final_partial
                    and len(chunk) % alignment_bytes == 0
                ):
                    yield chunk
                    break
                raise FFmpegError(
                    "decoder returned a partial frame/sample chunk "
                    "({} of {} bytes)".format(len(chunk), chunk_bytes)
                )
            yield chunk
        return_code = process.wait()
        error_output.seek(0)
        message = error_output.read().decode("utf-8", errors="replace").strip()
        if return_code:
            raise FFmpegError(
                "ffmpeg decoder failed with exit status {}: {}".format(
                    return_code, message
                )
            )
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if process.stdout is not None:
            process.stdout.close()
        error_output.close()


def iter_rgb_frames(path, width, height, threads=2) -> Iterator[bytes]:
    """Yield one scaled RGB24 frame at a time; no full video is buffered."""
    if width < 1 or height < 1:
        raise ValueError("frame width and height must be positive")
    if not 1 <= threads <= 2:
        raise ValueError("FFmpeg thread count must be between 1 and 2")
    source = Path(path).expanduser().resolve()
    frame_bytes = width * height * 3
    arguments = [
        "-nostdin", "-hide_banner", "-loglevel", "error",
        "-threads", str(threads), "-filter_threads", "1",
        "-i", source,
        "-vf", "scale={}:{}".format(width, height), "-threads", str(threads),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    yield from _stream_command(arguments, frame_bytes)


def iter_pcm_chunks(
    path, sample_rate=16000, channels=1, samples_per_chunk=8192, threads=2
) -> Iterator[bytes]:
    """Yield bounded chunks of signed 16-bit PCM samples from an audio stream."""
    if min(sample_rate, channels, samples_per_chunk) < 1:
        raise ValueError("audio format and chunk sizes must be positive")
    if not 1 <= threads <= 2:
        raise ValueError("FFmpeg thread count must be between 1 and 2")
    source = Path(path).expanduser().resolve()
    chunk_bytes = samples_per_chunk * channels * 2
    arguments = [
        "-nostdin", "-hide_banner", "-loglevel", "error",
        "-threads", str(threads), "-i", source,
        "-vn", "-ac", str(channels), "-ar", str(sample_rate),
        "-threads", str(threads), "-f", "s16le", "pipe:1",
    ]
    yield from _stream_command(
        arguments, chunk_bytes, allow_final_partial=True,
        alignment_bytes=channels * 2,
    )
