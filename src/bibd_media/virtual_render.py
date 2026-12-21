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
        progress_callback=None,
        high_quality=False,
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
        self.progress_callback = progress_callback
        self.high_quality = high_quality
        self.last_work_seconds = 0.0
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
            high_quality=high_quality,
        )

    def _segment_path(self, segment_id):
        suffix = ".mp4" if self.media_type == "video" else ".m4a"
        return self.segment_dir / (segment_id + suffix)

    def _candidate_path(self, candidate_id):
        suffix = ".mp4" if self.media_type == "video" else ".m4a"
        safe_id = "".join(
            character
            if character.isalnum() or character in "-_"
            else "_"
            for character in str(candidate_id)
        )
        return self.candidate_dir / (safe_id + suffix)

    def _render_segment(self, segment, progress_callback=None):
        destination = self._segment_path(segment["segment_id"])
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
            progress_callback=progress_callback,
            high_quality=self.high_quality,
        )

    def candidate_work_seconds(self, candidate_id, ordered_segment_ids):
        return self._work_seconds(((candidate_id, ordered_segment_ids),))

    def candidate_work_seconds_from_segments(self, candidate_id, segments):
        segment_records = {segment["segment_id"]: segment for segment in segments}
        candidate_duration = sum(segment["duration_seconds"] for segment in segments)
        return self._remaining_work_seconds(
            segment_records, {candidate_id: candidate_duration}
        )

    def _work_seconds(self, candidates):
        segment_records = {}
        candidate_durations = {}
        for candidate_id, ordered_segment_ids in candidates:
            ordered_segment_ids = self.catalog.expand_virtual_treatments(
                ordered_segment_ids
            )
            segments = self.catalog.get_virtual_segments(
                ordered_segment_ids
            )
            if any(
                segment["media_type"] != self.media_type
                for segment in segments
            ):
                raise ValueError("candidate segment media_type does not match")
            for segment in segments:
                segment_records.setdefault(segment["segment_id"], segment)
            candidate_durations.setdefault(
                candidate_id,
                sum(segment["duration_seconds"] for segment in segments),
            )

        return self._remaining_work_seconds(segment_records, candidate_durations)

    def _remaining_work_seconds(self, segment_records, candidate_durations):
        total = sum(
            segment["duration_seconds"]
            for segment_id, segment in segment_records.items()
            if not (
                self._segment_path(segment_id).is_file()
                and self._segment_path(segment_id).stat().st_size
            )
        )
        for candidate_id, duration in candidate_durations.items():
            path = self._candidate_path(candidate_id)
            if not (path.is_file() and path.stat().st_size):
                total += duration
        return total

    def _start_progress(self, candidates):
        self._progress_total = self._work_seconds(candidates)
        self.last_work_seconds = self._progress_total
        self._progress_completed = 0.0
        self._report_progress("Preparing render", 0.0)

    def _task_progress(self, stage, duration):
        if self.progress_callback is None:
            return None
        last_seconds = 0.0

        def report(seconds):
            nonlocal last_seconds
            last_seconds = max(last_seconds, min(duration, seconds))
            self._report_progress(stage, last_seconds)

        return report

    def _complete_task(self, stage, duration):
        self._progress_completed += duration
        self._report_progress(stage, 0.0)

    def _report_progress(self, stage, current_seconds):
        if self.progress_callback is None:
            return
        total = self._progress_total
        completed = min(total, self._progress_completed + current_seconds)
        self.progress_callback({
            "stage": stage,
            "completed": completed,
            "total": total,
        })

    def render_candidate(self, candidate_id, ordered_segment_ids):
        self._start_progress(((candidate_id, ordered_segment_ids),))
        return self._render_candidate(candidate_id, ordered_segment_ids)

    def _render_candidate(self, candidate_id, ordered_segment_ids):
        ordered_segment_ids = self.catalog.expand_virtual_treatments(
            ordered_segment_ids
        )
        segments = self.catalog.get_virtual_segments(ordered_segment_ids)
        if any(segment["media_type"] != self.media_type for segment in segments):
            raise ValueError("candidate segment media_type does not match")
        clip_paths = []
        for index, segment in enumerate(segments, start=1):
            cached_path = self._segment_path(segment["segment_id"])
            if cached_path.is_file() and cached_path.stat().st_size:
                self._report(
                    "Using cached segment {}/{} ({})".format(
                        index, len(segments), Path(segment["path"]).name
                    )
                )
            else:
                self._report(
                    "Encoding segment {}/{} ({})".format(
                        index, len(segments), Path(segment["path"]).name
                    )
                )
                self._render_segment(
                    segment,
                    progress_callback=self._task_progress(
                        "Encoding segment {}/{}".format(
                            index, len(segments)
                        ),
                        segment["duration_seconds"],
                    ),
                )
                self._complete_task(
                    "Encoded segment {}/{}".format(index, len(segments)),
                    segment["duration_seconds"],
                )
            clip_paths.append(cached_path)
        self.candidate_dir.mkdir(parents=True, exist_ok=True)
        cached_candidate = self._candidate_path(candidate_id)
        candidate_duration = sum(
            segment["duration_seconds"] for segment in segments
        )
        cached = cached_candidate.is_file() and cached_candidate.stat().st_size
        self._report(
            "Using cached sequence proxy"
            if cached
            else "Assembling sequence proxy"
        )
        if cached:
            return cached_candidate
        result = self.candidate_renderer.render(
            candidate_id,
            clip_paths,
            progress_callback=self._task_progress(
                "Assembling sequence proxy", candidate_duration
            ),
        )
        self._complete_task("Sequence proxy ready", candidate_duration)
        return result

    def render_comparison(
        self,
        comparison_id,
        candidate_a_id,
        segment_ids_a,
        candidate_b_id,
        segment_ids_b,
    ):
        self._start_progress((
            (candidate_a_id, segment_ids_a),
            (candidate_b_id, segment_ids_b),
        ))
        proxy_a = self._render_candidate(candidate_a_id, segment_ids_a)
        proxy_b = self._render_candidate(candidate_b_id, segment_ids_b)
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

    def _report(self, message):
        if self.progress_callback is not None:
            self.progress_callback(message)

    @staticmethod
    def discard_comparison(rendered):
        comparison_dir = Path(rendered["comparison_dir"]).resolve()
        if comparison_dir.name.startswith("review-"):
            shutil.rmtree(comparison_dir, ignore_errors=False)
