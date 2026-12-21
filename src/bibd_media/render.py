"""Lazy proxy rendering with strict RAM/disk/thread guardrails."""

import os
import tempfile
import uuid
from pathlib import Path

from bibd_media.ffmpeg import _run
from bibd_media.memory import (
    assert_render_resources,
    minimum_free_ram_mb_for_media_type,
)


class LazyProxyRenderer:
    def __init__(
        self,
        output_dir,
        media_type,
        width=640,
        height=360,
        workers=1,
        threads=2,
        keep=False,
        minimum_free_ram_mb=None,
        minimum_free_disk_gb=10,
        high_quality=False,
    ):
        if media_type not in ("video", "audio"):
            raise ValueError("media_type must be 'video' or 'audio'")
        if workers != 1:
            raise ValueError("exactly one render worker is permitted")
        if not 1 <= threads <= 2:
            raise ValueError("FFmpeg thread count must be between 1 and 2")
        if width < 1 or height < 1:
            raise ValueError("proxy dimensions must be positive")
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.media_type = media_type
        self.width = width
        self.height = height
        self.threads = threads
        self.keep = keep
        self.minimum_free_ram_mb = (
            minimum_free_ram_mb
            if minimum_free_ram_mb is not None
            else minimum_free_ram_mb_for_media_type(media_type)
        )
        self.minimum_free_disk_gb = minimum_free_disk_gb
        self.high_quality = high_quality

    def render(
        self, candidate_id, ordered_clip_paths, progress_callback=None
    ):
        clip_paths = [Path(path).expanduser().resolve()
                      for path in ordered_clip_paths]
        if not clip_paths:
            raise ValueError("a candidate must contain at least one clip")
        missing = [str(path) for path in clip_paths if not path.is_file()]
        if missing:
            raise FileNotFoundError(
                "candidate clip files are missing: {}".format(", ".join(missing))
            )
        self.output_dir.mkdir(parents=True, exist_ok=True)
        suffix = ".mp4" if self.media_type == "video" else ".m4a"
        safe_id = "".join(
            character if character.isalnum() or character in "-_" else "_"
            for character in str(candidate_id)
        )
        destination = self.output_dir / (safe_id + suffix)
        if destination.is_file() and destination.stat().st_size:
            return destination
        assert_render_resources(
            self.output_dir,
            minimum_ram_mb=self.minimum_free_ram_mb,
            minimum_disk_gb=self.minimum_free_disk_gb,
        )

        manifest_path = None
        temporary_output = self.output_dir / (
            ".{}-{}.tmp{}".format(safe_id, uuid.uuid4().hex, suffix)
        )
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".concat",
                prefix="bibd-media-", dir=self.output_dir, delete=False,
            ) as manifest:
                manifest_path = Path(manifest.name)
                for path in clip_paths:
                    escaped = path.as_posix().replace("'", "'\\''")
                    manifest.write("file '{}'\n".format(escaped))
            arguments = [
                "-nostdin", "-hide_banner", "-loglevel", "error",
                "-threads", str(self.threads), "-filter_threads", "1",
                "-f", "concat", "-safe", "0", "-i", manifest_path,
            ]
            if self.media_type == "video":
                arguments.extend([
                    "-vf",
                    "scale={}:{}:force_original_aspect_ratio=decrease,"
                    "pad={}:{}:(ow-iw)/2:(oh-ih)/2,setsar=1".format(
                        self.width, self.height, self.width, self.height
                    ),
                    "-c:v", "libx264",
                    "-preset", "medium" if self.high_quality else "ultrafast",
                    "-crf", "18" if self.high_quality else "30",
                    "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-b:a", "256k" if self.high_quality else "64k",
                ])
            else:
                arguments.extend([
                    "-vn", "-ac", "2" if self.high_quality else "1",
                    "-ar", "48000" if self.high_quality else "16000",
                    "-c:a", "aac", "-b:a", "256k" if self.high_quality else "32k",
                ])
            if progress_callback is not None:
                arguments.extend(["-progress", "pipe:1", "-nostats"])
            arguments.extend([
                "-threads", str(self.threads), "-movflags", "+faststart",
                "-y", temporary_output,
            ])
            if progress_callback is None:
                _run(arguments, "ffmpeg")
            else:
                _run(
                    arguments,
                    "ffmpeg",
                    progress_callback=progress_callback,
                )
            if not temporary_output.is_file() or not temporary_output.stat().st_size:
                raise RuntimeError("FFmpeg produced an empty proxy")
            os.replace(str(temporary_output), str(destination))
            return destination
        finally:
            if manifest_path is not None:
                manifest_path.unlink(missing_ok=True)
            temporary_output.unlink(missing_ok=True)

    def discard(self, proxy_path):
        if self.keep:
            return False
        path = Path(proxy_path).resolve()
        if self.output_dir not in path.parents:
            raise ValueError("refusing to delete a proxy outside the output directory")
        if path.exists():
            path.unlink()
            return True
        return False
