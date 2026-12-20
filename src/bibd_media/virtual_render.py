"""On-demand rendering of selected virtual segments and candidate pairs."""

import shutil
from pathlib import Path

from bibd_media.ffmpeg import create_clip
from bibd_media.memory import (
    assert_render_resources,
    minimum_free_ram_mb_for_media_type,
)
from bibd_media.render import LazyProxyRenderer


class VirtualSegmentRenderer:
    def __init__(
        self,
        catalog,
        output_dir,
        media_type,
        width=640,
        height=360,
        frame_rate=30,
        threads=2,
        minimum_free_ram_mb=None,
        minimum_free_disk_gb=10,
    ):
        self.catalog = catalog
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.segment_dir = self.output_dir / "segments"
        self.candidate_dir = self.output_dir / "candidates"
        self.media_type = media_type
        self.width = width
        self.height = height
        self.frame_rate = frame_rate
        self.threads = threads
        self.minimum_free_ram_mb = (
            minimum_free_ram_mb
            if minimum_free_ram_mb is not None
            else minimum_free_ram_mb_for_media_type(media_type)
        )
        self.minimum_free_disk_gb = minimum_free_disk_gb
        self.candidate_renderer = LazyProxyRenderer(
            self.candidate_dir,
            media_type,
            width=width,
            height=height,
            workers=1,
            threads=threads,
            keep=True,
            minimum_free_ram_mb=self.minimum_free_ram_mb,
            minimum_free_disk_gb=minimum_free_disk_gb,
        )

    def _render_segment(self, segment):
        suffix = ".mp4" if self.media_type == "video" else ".m4a"
        destination = self.segment_dir / (segment["segment_id"] + suffix)
        source = Path(segment["path"])
        stat = source.stat()
        if (
            stat.st_size != segment["size_bytes"]
            or stat.st_mtime_ns != segment["modified_ns"]
        ):
            raise ValueError(
                "source changed since ingest; refusing to render a stale "
                "beat-grid segment: {}".format(source)
            )
        if destination.is_file() and destination.stat().st_size:
            return destination
        self.segment_dir.mkdir(parents=True, exist_ok=True)
        assert_render_resources(
            self.segment_dir,
            minimum_ram_mb=self.minimum_free_ram_mb,
            minimum_disk_gb=self.minimum_free_disk_gb,
        )
        return create_clip(
            source,
            destination,
            segment["start_seconds"],
            segment["duration_seconds"],
            self.media_type,
            threads=self.threads,
            video_has_audio=segment["channels"] is not None,
            width=self.width,
            height=self.height,
            frame_rate=self.frame_rate,
        )

    def render_candidate(self, candidate_id, ordered_segment_ids):
        segments = self.catalog.get_virtual_segments(ordered_segment_ids)
        if any(segment["media_type"] != self.media_type for segment in segments):
            raise ValueError("candidate segment media_type does not match")
        clip_paths = [self._render_segment(segment) for segment in segments]
        self.candidate_dir.mkdir(parents=True, exist_ok=True)
        return self.candidate_renderer.render(candidate_id, clip_paths)

    def render_comparison(
        self,
        comparison_id,
        candidate_a_id,
        segment_ids_a,
        candidate_b_id,
        segment_ids_b,
    ):
        proxy_a = self.render_candidate(candidate_a_id, segment_ids_a)
        proxy_b = self.render_candidate(candidate_b_id, segment_ids_b)
        comparison_dir = self.output_dir / ("review-" + comparison_id)
        comparison_dir.mkdir(parents=True, exist_ok=True)
        anonymous_a = comparison_dir / ("A" + proxy_a.suffix)
        anonymous_b = comparison_dir / ("B" + proxy_b.suffix)
        shutil.copyfile(str(proxy_a), str(anonymous_a))
        shutil.copyfile(str(proxy_b), str(anonymous_b))
        return {
            "path_a": anonymous_a,
            "path_b": anonymous_b,
            "comparison_dir": comparison_dir,
        }

    @staticmethod
    def discard_comparison(rendered):
        comparison_dir = Path(rendered["comparison_dir"]).resolve()
        if comparison_dir.name.startswith("review-"):
            shutil.rmtree(comparison_dir, ignore_errors=False)
