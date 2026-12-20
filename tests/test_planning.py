from bibd_media.catalog import Catalog
from bibd_media.planning import create_beat_grid_design
from bibd_media.virtual_render import VirtualSegmentRenderer


def test_beat_grid_design_persists_virtual_treatments_and_review_rows(
    tmp_path, monkeypatch,
):
    database = Catalog(tmp_path / "catalog.sqlite")
    media_files = []
    for index in range(7):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic source")
        media_files.append({
            "media_id": database.add_media_file(
                source,
                "audio",
                40,
                source.stat().st_size,
                source.stat().st_mtime_ns,
                sample_rate=48000,
                channels=2,
            ),
            "path": str(source),
            "media_type": "audio",
            "duration_seconds": 40,
            "size_bytes": source.stat().st_size,
            "modified_ns": source.stat().st_mtime_ns,
            "channels": 2,
        })

    plan = create_beat_grid_design(
        database,
        media_files,
        "audio",
        bpm=120,
        subdivisions_per_beat=4,
        units_per_segment=16,
        plane_order=2,
        ordering_mode="cyclic",
        proxy_path=tmp_path / "proxies",
    )

    stored_plan = database.get_beat_grid_plan(plan["plan_id"])
    candidates = database.list_candidates(plan["design_id"])
    comparisons = database.list_comparisons(plan["session_id"])
    segments = database.get_virtual_segments(
        [
            segment["segment_id"] for segment in stored_plan["segments"]
        ]
    )

    assert plan["parameters"] == {
        "v": 7, "b": 7, "r": 3, "k": 3, "lambda": 1, "q": 2,
    }
    assert plan["candidate_count"] == 21
    assert plan["comparison_count"] == 63
    assert len(segments) == 7
    assert len(candidates) == 21
    assert len(comparisons) == 63
    assert all(
        segment["duration_seconds"] == 2.0 for segment in segments
    )
    assert all(
        set(candidate["ordered_clip_ids"]).issubset(
            {segment["segment_id"] for segment in segments}
        )
        for candidate in candidates
    )
    assert not (tmp_path / "proxies").exists()
    assert not list(tmp_path.glob("*.m4a"))

    import bibd_media.virtual_render as virtual_render

    rendered_segment_ids = []

    def fake_create_clip(
        source, destination, _start, duration, _media_type, **kwargs
    ):
        rendered_segment_ids.append(destination.stem)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"segment proxy")
        if kwargs.get("progress_callback"):
            kwargs["progress_callback"](duration)
        return destination

    class FakeCandidateRenderer:
        def __init__(self, output_dir, *_args, **_kwargs):
            self.output_dir = output_dir

        def render(
            self, candidate_id, _clip_paths, progress_callback=None
        ):
            self.output_dir.mkdir(parents=True, exist_ok=True)
            path = self.output_dir / (candidate_id + ".m4a")
            path.write_bytes(b"candidate proxy")
            if progress_callback:
                progress_callback(0.25)
            return path

    monkeypatch.setattr(virtual_render, "create_clip", fake_create_clip)
    monkeypatch.setattr(
        virtual_render, "LazyProxyRenderer", FakeCandidateRenderer
    )
    render_progress = []
    renderer = VirtualSegmentRenderer(
        database,
        tmp_path / "proxies",
        "audio",
        minimum_free_ram_mb=0,
        minimum_free_disk_gb=0,
        progress_callback=render_progress.append,
    )
    selected_comparison = comparisons[0]
    candidate_a = next(
        candidate for candidate in candidates
        if candidate["candidate_id"] == selected_comparison["candidate_a"]
    )
    candidate_b = next(
        candidate for candidate in candidates
        if candidate["candidate_id"] == selected_comparison["candidate_b"]
    )
    comparison_preview = renderer.render_comparison(
        selected_comparison["comparison_id"],
        candidate_a["candidate_id"],
        candidate_a["ordered_clip_ids"],
        candidate_b["candidate_id"],
        candidate_b["ordered_clip_ids"],
    )

    assert 0 < len(rendered_segment_ids) < len(segments)
    assert comparison_preview["path_a"].is_file()
    assert comparison_preview["path_b"].is_file()
    assert any(
        isinstance(item, str) and "Encoding segment" in item
        for item in render_progress
    )
    assert any(
        isinstance(item, str) and "Assembling sequence proxy" in item
        for item in render_progress
    )
    numeric_progress = [
        item for item in render_progress if isinstance(item, dict)
    ]
    assert numeric_progress
    assert numeric_progress[-1]["completed"] == numeric_progress[-1]["total"]
    assert all(
        earlier["completed"] <= later["completed"]
        for earlier, later in zip(numeric_progress, numeric_progress[1:])
    )
    rendered_count = len(rendered_segment_ids)
    render_progress.clear()
    renderer.render_comparison(
        selected_comparison["comparison_id"],
        candidate_a["candidate_id"],
        candidate_a["ordered_clip_ids"],
        candidate_b["candidate_id"],
        candidate_b["ordered_clip_ids"],
    )
    assert len(rendered_segment_ids) == rendered_count
    assert any(
        isinstance(item, dict) and item["total"] == 0
        for item in render_progress
    )
    database.record_comparison(
        selected_comparison["comparison_id"], "a"
    )
    assert database.list_comparisons(plan["session_id"])[0]["outcome"] == "a"
    renderer.discard_comparison(comparison_preview)
    assert not comparison_preview["comparison_dir"].exists()
