import pytest

from bibd_media.catalog import Catalog
from bibd_media.planning import (
    create_beat_grid_design,
    create_selected_segment_design,
    create_sequence_refinement_design,
    supported_block_sizes,
)
from bibd_media.virtual_render import VirtualSegmentRenderer


def _create_audio_plan(catalog, tmp_path):
    media_files = []
    for index in range(7):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic source")
        media_files.append({
            "media_id": catalog.add_media_file(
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
    return create_beat_grid_design(
        catalog,
        media_files,
        "audio",
        bpm=120,
        subdivisions_per_beat=4,
        units_per_segment=16,
        treatment_count=7,
        ordering_mode="fixed",
        proxy_path=tmp_path / "proxies",
    )


def _create_single_audio_source(catalog, tmp_path, duration_seconds):
    source = tmp_path / "short-source.wav"
    source.write_bytes(b"synthetic source")
    return [{
        "media_id": catalog.add_media_file(
            source,
            "audio",
            duration_seconds,
            source.stat().st_size,
            source.stat().st_mtime_ns,
            sample_rate=48000,
            channels=2,
        ),
        "path": str(source),
        "media_type": "audio",
        "duration_seconds": duration_seconds,
        "size_bytes": source.stat().st_size,
        "modified_ns": source.stat().st_mtime_ns,
        "channels": 2,
    }]


def test_selected_segments_preserve_variable_lengths_and_form_pairwise_design(
    tmp_path,
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    sources = _create_single_audio_source(catalog, tmp_path, 20)
    media_id = sources[0]["media_id"]
    selections = [
        {"media_id": media_id, "start_seconds": start, "end_seconds": end}
        for start, end in [(0.1, 0.2), (2, 5), (10, 11.5)]
    ]

    plan = create_selected_segment_design(
        catalog, sources, "audio", 120, selections,
        ordering_mode="all_permutations", proxy_path=tmp_path,
    )
    saved = catalog.get_beat_grid_plan(plan["plan_id"])

    assert plan["parameters"] == {"v": 3, "b": 3, "r": 2, "k": 2, "lambda": 1}
    assert plan["candidate_count"] == 6
    assert [segment["start_seconds"] for segment in saved["segments"]] == [0.1, 2, 10]
    assert [segment["duration_seconds"] for segment in saved["segments"]] == pytest.approx(
        [0.1, 3, 1.5]
    )
    assert len(catalog.list_candidates(plan["design_id"])) == 6


@pytest.mark.parametrize("start,end", [(-1, 1), (1, 1), (1, 21), (float("nan"), 2)])
def test_selected_segments_reject_invalid_bounds(tmp_path, start, end):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    sources = _create_single_audio_source(catalog, tmp_path, 20)
    selection = {
        "media_id": sources[0]["media_id"], "start_seconds": start,
        "end_seconds": end,
    }
    with pytest.raises(ValueError, match="boundaries"):
        create_selected_segment_design(catalog, sources, "audio", 120, [selection] * 3)


@pytest.mark.parametrize(
    "v,k",
    [(4, 3), (5, 3), (5, 4), (6, 3), (6, 4), (6, 5),
     (7, 3), (7, 4), (7, 5), (13, 4), (21, 5)],
)
def test_selected_block_sizes_create_valid_bibds(tmp_path, v, k):
    from bibd_media.bibd import validate_blocks

    catalog = Catalog(tmp_path / "catalog.sqlite")
    sources = _create_single_audio_source(catalog, tmp_path, 40)
    selections = [
        {
            "media_id": sources[0]["media_id"],
            "start_seconds": index, "end_seconds": index + 0.5,
        }
        for index in range(v)
    ]
    plan = create_selected_segment_design(
        catalog, sources, "audio", 120, selections, block_size=k,
        proxy_path=tmp_path,
    )
    saved = catalog.get_beat_grid_plan(plan["plan_id"])["segments"]
    segment_indices = {
        segment["segment_id"]: index for index, segment in enumerate(saved)
    }
    candidates = catalog.list_candidates(plan["design_id"])
    blocks = [
        [segment_indices[segment_id] for segment_id in item["ordered_clip_ids"]]
        for item in candidates
    ]
    parameters = plan["parameters"]
    assert parameters["v"] == v and parameters["k"] == k
    assert validate_blocks(v, k, parameters["lambda"], blocks)["valid"]
    assert k in supported_block_sizes(v)


def test_unsupported_block_size_does_not_create_plan(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    sources = _create_single_audio_source(catalog, tmp_path, 40)
    selections = [
        {
            "media_id": sources[0]["media_id"],
            "start_seconds": index, "end_seconds": index + 1,
        }
        for index in range(8)
    ]
    with pytest.raises(ValueError, match="no supported design"):
        create_selected_segment_design(
            catalog, sources, "audio", 120, selections, block_size=3,
            proxy_path=tmp_path,
        )
    with catalog.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM beat_grid_plans").fetchone()[0] == 0


def test_refinement_can_choose_a_non_pairwise_bibd(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    initial = _create_audio_plan(catalog, tmp_path)
    parents = catalog.list_candidates(initial["design_id"])[:7]
    level = create_sequence_refinement_design(
        catalog, initial["plan_id"], initial["design_id"],
        [item["candidate_id"] for item in parents],
        block_size=3, proxy_path=tmp_path,
    )
    candidates = catalog.list_candidates(level["design_id"])
    expanded = catalog.expand_virtual_sequences(
        [item["ordered_clip_ids"] for item in candidates]
    )
    assert level["parameters"] == {"v": 7, "b": 7, "r": 3, "k": 3, "lambda": 1}
    assert len(candidates) == 7
    assert all(len(item["ordered_clip_ids"]) == 3 for item in candidates)
    assert all(len(sequence) == 6 for sequence in expanded)


def test_five_parent_refinement_uses_bounded_cyclic_ordering(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    initial = _create_audio_plan(catalog, tmp_path)
    parents = catalog.list_candidates(initial["design_id"])[:7]
    level = create_sequence_refinement_design(
        catalog, initial["plan_id"], initial["design_id"],
        [item["candidate_id"] for item in parents],
        block_size=5, ordering_mode="cyclic", proxy_path=tmp_path,
    )
    candidates = catalog.list_candidates(level["design_id"])
    expanded = catalog.expand_virtual_sequences(
        [item["ordered_clip_ids"] for item in candidates]
    )
    assert level["parameters"] == {"v": 7, "b": 21, "r": 15, "k": 5, "lambda": 10}
    assert len(candidates) == 105
    assert all(len(sequence) == 10 for sequence in expanded)


def test_refinement_checks_storage_before_persisting_treatments(tmp_path, monkeypatch):
    import bibd_media.planning as planning
    from bibd_media.memory import ResourceGuardError

    catalog = Catalog(tmp_path / "catalog.sqlite")
    initial = _create_audio_plan(catalog, tmp_path)
    parents = catalog.list_candidates(initial["design_id"])[:7]

    def reject_budget(*_args, **_kwargs):
        raise ResourceGuardError("storage budget exceeded")

    monkeypatch.setattr(planning, "assert_proxy_storage_budget", reject_budget)
    with pytest.raises(ResourceGuardError, match="storage budget"):
        create_sequence_refinement_design(
            catalog, initial["plan_id"], initial["design_id"],
            [item["candidate_id"] for item in parents],
            block_size=3, proxy_path=tmp_path,
        )
    with catalog.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sequence_treatments").fetchone()[0] == 0


@pytest.mark.parametrize("media_type", ["audio", "video"])
def test_selected_segments_render_real_variable_length_sequences(
    tmp_path, media_type, monkeypatch,
):
    import shutil
    import subprocess

    from bibd_media.ffmpeg import probe_media
    from bibd_media import memory
    from bibd_media.gui import _candidate_rows

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("render integration requires ffmpeg and ffprobe")
    source = tmp_path / ("source.wav" if media_type == "audio" else "source.mp4")
    signal = (
        "sine=frequency=440:duration=4" if media_type == "audio"
        else "testsrc=size=160x90:rate=30:duration=4"
    )
    arguments = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", signal, "-threads", "2",
    ]
    if media_type == "video":
        arguments.extend(["-pix_fmt", "yuv420p"])
    subprocess.run(arguments + ["-y", str(source)], check=True)
    metadata = probe_media(source)
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_id = catalog.add_media_file(
        metadata["path"], media_type, metadata["duration_seconds"],
        metadata["size_bytes"], metadata["modified_ns"],
        metadata["width"], metadata["height"], metadata["sample_rate"],
        metadata["channels"],
    )
    media = catalog.get_media_file(media_id)
    selections = [
        {"media_id": media_id, "start_seconds": start, "end_seconds": end}
        for start, end in [(0, 0.1), (1, 1.8), (2, 3.2)]
    ]
    plan = create_selected_segment_design(
        catalog, [media], media_type, 120, selections, proxy_path=tmp_path,
    )
    candidate = catalog.list_candidates(plan["design_id"])[0]
    _, review_rows = _candidate_rows(
        catalog, plan["design_id"], catalog.get_beat_grid_plan(plan["plan_id"])
    )
    review_row = next(
        row for row in review_rows if row["candidate_id"] == candidate["candidate_id"]
    )
    segments = catalog.get_virtual_segments(candidate["ordered_clip_ids"])
    expected_duration = sum(segment["duration_seconds"] for segment in segments)
    renderer = VirtualSegmentRenderer(
        catalog, tmp_path / "proxies", media_type, width=160, height=90,
        minimum_free_ram_mb=0, minimum_free_disk_gb=10,
    )
    monkeypatch.setattr(memory, "free_ram_mb", lambda: 994)
    monkeypatch.setattr(memory, "free_disk_gb", lambda _path: 20)
    assert renderer.candidate_work_seconds(
        candidate["candidate_id"], candidate["ordered_clip_ids"]
    ) == pytest.approx(2 * expected_duration)
    assert renderer.candidate_work_seconds_from_segments(
        candidate["candidate_id"], review_row["segments"]
    ) == pytest.approx(2 * expected_duration)
    output = renderer.render_candidate(
        candidate["candidate_id"], candidate["ordered_clip_ids"]
    )
    assert renderer.last_work_seconds == pytest.approx(2 * expected_duration)
    assert renderer.candidate_work_seconds(
        candidate["candidate_id"], candidate["ordered_clip_ids"]
    ) == 0
    assert renderer.candidate_work_seconds_from_segments(
        candidate["candidate_id"], review_row["segments"]
    ) == 0
    assert probe_media(output)["duration_seconds"] == pytest.approx(
        expected_duration, abs=0.25
    )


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
        treatment_count=7,
        beats_per_bar=3,
        ordering_mode="fixed",
        proxy_path=tmp_path / "proxies",
    )

    stored_plan = database.get_beat_grid_plan(plan["plan_id"])
    assert stored_plan["plan"]["beats_per_bar"] == 3
    candidates = database.list_candidates(plan["design_id"])
    review_rows = database.list_candidate_review_rows(plan["design_id"])
    segments = database.get_virtual_segments(
        [
            segment["segment_id"] for segment in stored_plan["segments"]
        ]
    )

    assert plan["parameters"] == {
        "v": 7, "b": 21, "r": 6, "k": 2, "lambda": 1,
    }
    assert plan["candidate_count"] == 21
    assert plan["candidate_review_count"] == 21
    assert len(segments) == 7
    assert len(candidates) == 21
    assert len(review_rows) == 21
    assert all(row["outcome"] is None for row in review_rows)
    with database.connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM comparison_sessions"
        ).fetchone()[0] == 0
    assert all(
        segment["duration_seconds"] == 2.0 for segment in segments
    )
    assert all(
        set(candidate["ordered_clip_ids"]).issubset(
            {segment["segment_id"] for segment in segments}
        )
        for candidate in candidates
    )
    assert all(
        len(candidate["ordered_clip_ids"]) == 2
        for candidate in candidates
    )
    session_id = database.create_comparison_session(
        plan["design_id"],
        1,
        0,
        [(candidates[0]["candidate_id"], candidates[1]["candidate_id"])],
    )
    comparisons = database.list_comparisons(session_id)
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
    assert database.list_comparisons(session_id)[0]["outcome"] == "a"
    renderer.discard_comparison(comparison_preview)
    assert not comparison_preview["comparison_dir"].exists()


def test_short_sources_reduce_to_available_treatments(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_files = _create_single_audio_source(catalog, tmp_path, 21)

    plan = create_beat_grid_design(
        catalog,
        media_files,
        "audio",
        bpm=120,
        subdivisions_per_beat=4,
        units_per_segment=16,
        treatment_count=13,
        proxy_path=tmp_path / "proxies",
    )
    segments = catalog.get_virtual_segments(
        [
            segment["segment_id"]
            for segment in catalog.get_beat_grid_plan(
                plan["plan_id"]
            )["segments"]
        ]
    )

    assert plan["requested_treatment_count"] == 13
    assert plan["support_design"] == "complete-pair BIBD"
    assert plan["parameters"]["v"] == 10
    assert plan["parameters"]["k"] == 2
    assert plan["total_available_segments"] == 10
    assert plan["selected_segment_count"] == 10
    assert all(segment["duration_seconds"] == 2 for segment in segments)


@pytest.mark.parametrize("treatment_count", [3, 8, 11])
def test_requested_v_builds_balanced_pair_design(tmp_path, treatment_count):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_files = _create_single_audio_source(catalog, tmp_path, 40)
    plan = create_beat_grid_design(
        catalog, media_files, "audio", 120, 4, 16,
        treatment_count=treatment_count, proxy_path=tmp_path / "proxies",
    )
    candidates = catalog.list_candidates(plan["design_id"])
    pairs = {
        frozenset(candidate["ordered_clip_ids"]) for candidate in candidates
    }

    assert plan["parameters"] == {
        "v": treatment_count,
        "b": treatment_count * (treatment_count - 1) // 2,
        "r": treatment_count - 1,
        "k": 2,
        "lambda": 1,
    }
    assert len(pairs) == plan["parameters"]["b"]
    assert plan["segment_duration_seconds"] == 2


@pytest.mark.parametrize(
    ("treatment_count", "beats_per_bar"), [(2, 4), (True, 4), (7, 0)]
)
def test_invalid_v_or_bar_length_is_rejected(
    tmp_path, treatment_count, beats_per_bar
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_files = _create_single_audio_source(catalog, tmp_path, 40)
    with pytest.raises(ValueError):
        create_beat_grid_design(
            catalog, media_files, "audio", 120, 4, 16,
            treatment_count=treatment_count, beats_per_bar=beats_per_bar,
            proxy_path=tmp_path / "proxies",
        )


def test_three_to_six_sources_use_pairwise_design_and_ignore_short_tail(
    tmp_path,
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_files = _create_single_audio_source(catalog, tmp_path, 13)

    plan = create_beat_grid_design(
        catalog,
        media_files,
        "audio",
        bpm=120,
        subdivisions_per_beat=4,
        units_per_segment=16,
        treatment_count=7,
        proxy_path=tmp_path / "proxies",
    )
    segments = catalog.get_virtual_segments(
        [
            segment["segment_id"]
            for segment in catalog.get_beat_grid_plan(
                plan["plan_id"]
            )["segments"]
        ]
    )

    assert plan["support_design"] == "complete-pair BIBD"
    assert plan["parameters"] == {
        "v": 6, "b": 15, "r": 5, "k": 2, "lambda": 1,
    }
    assert plan["total_available_segments"] == 6
    assert plan["selected_segment_count"] == 6
    assert all(segment["duration_seconds"] == 2 for segment in segments)


def test_fewer_than_three_complete_windows_reports_insufficient_material(
    tmp_path,
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_files = _create_single_audio_source(catalog, tmp_path, 3.9)

    with pytest.raises(ValueError, match="only 1 complete equal-length"):
        create_beat_grid_design(
            catalog,
            media_files,
            "audio",
            bpm=120,
            subdivisions_per_beat=4,
            units_per_segment=16,
            treatment_count=7,
            proxy_path=tmp_path / "proxies",
        )


def test_sequence_refinement_joins_good_sequences_and_ends_with_one(
    tmp_path, monkeypatch,
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    initial = _create_audio_plan(catalog, tmp_path)
    initial_candidates = catalog.list_candidates(initial["design_id"])
    twenty_parent_level = create_sequence_refinement_design(
        catalog,
        initial["plan_id"],
        initial["design_id"],
        [
            candidate["candidate_id"]
            for candidate in initial_candidates[:20]
        ],
    )
    assert twenty_parent_level["parameters"] == {
        "v": 20, "b": 190, "r": 19, "k": 2, "lambda": 1,
    }
    assert twenty_parent_level["candidate_count"] == 190
    assert twenty_parent_level["candidate_review_count"] == 190
    assert twenty_parent_level["ordered_pair_coverage"]["coverage"] == 0.5
    assert twenty_parent_level["ordered_pair_coverage"][
        "reverse_balanced"
    ] is False
    winners = [
        initial_candidates[index]["candidate_id"]
        for index in range(3)
    ]

    next_level = create_sequence_refinement_design(
        catalog,
        initial["plan_id"],
        initial["design_id"],
        winners,
    )

    assert next_level["treatment_count"] == 3
    assert next_level["parameters"] == {
        "v": 3, "b": 3, "r": 2, "k": 2, "lambda": 1,
    }
    assert next_level["candidate_count"] == 3
    assert next_level["candidate_review_count"] == 3
    joined_candidates = catalog.list_candidates(next_level["design_id"])
    assert all(
        len(catalog.expand_virtual_treatments(
            candidate["ordered_clip_ids"]
        )) == 4
        for candidate in joined_candidates
    )
    import bibd_media.virtual_render as virtual_render

    encoded_segments = []

    def fake_create_clip(source, destination, *_args, **_kwargs):
        encoded_segments.append(destination.stem)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"segment proxy")
        return destination

    class FakeCandidateRenderer:
        def __init__(self, output_dir, *_args, **_kwargs):
            self.output_dir = output_dir

        def render(self, candidate_id, _clip_paths, **_kwargs):
            self.output_dir.mkdir(parents=True, exist_ok=True)
            path = self.output_dir / (candidate_id + ".m4a")
            path.write_bytes(b"joined sequence")
            return path

    monkeypatch.setattr(virtual_render, "create_clip", fake_create_clip)
    monkeypatch.setattr(
        virtual_render, "LazyProxyRenderer", FakeCandidateRenderer
    )
    renderer = VirtualSegmentRenderer(
        catalog,
        tmp_path / "proxies",
        "audio",
        minimum_free_ram_mb=0,
        minimum_free_disk_gb=0,
    )
    comparison_session_id = catalog.create_comparison_session(
        next_level["design_id"],
        1,
        0,
        [(
            joined_candidates[0]["candidate_id"],
            joined_candidates[1]["candidate_id"],
        )],
    )
    next_comparison = catalog.list_comparisons(
        comparison_session_id
    )[0]
    candidates_by_id = {
        candidate["candidate_id"]: candidate
        for candidate in joined_candidates
    }
    rendered = renderer.render_comparison(
        next_comparison["comparison_id"],
        next_comparison["candidate_a"],
        candidates_by_id[
            next_comparison["candidate_a"]
        ]["ordered_clip_ids"],
        next_comparison["candidate_b"],
        candidates_by_id[
            next_comparison["candidate_b"]
        ]["ordered_clip_ids"],
    )
    assert rendered["path_a"].is_file()
    expected_segments = set(
        catalog.expand_virtual_treatments(
            candidates_by_id[
                next_comparison["candidate_a"]
            ]["ordered_clip_ids"]
        )
        + catalog.expand_virtual_treatments(
            candidates_by_id[
                next_comparison["candidate_b"]
            ]["ordered_clip_ids"]
        )
    )
    assert set(encoded_segments) == expected_segments
    renderer.discard_comparison(rendered)

    terminal = create_sequence_refinement_design(
        catalog,
        initial["plan_id"],
        initial["design_id"],
        winners[:2],
    )
    assert terminal["terminal"] is True
    assert terminal["complete"] is True
    assert terminal["candidate_review_count"] == 0
    final_candidate = terminal["final_candidate"]
    assert len(catalog.expand_virtual_treatments(
        final_candidate["ordered_clip_ids"]
    )) == 4
    final_progress = []
    final_renderer = VirtualSegmentRenderer(
        catalog,
        tmp_path / "final-preview-proxies",
        "audio",
        minimum_free_ram_mb=0,
        minimum_free_disk_gb=0,
        progress_callback=final_progress.append,
    )
    final_preview = final_renderer.render_candidate(
        final_candidate["candidate_id"],
        final_candidate["ordered_clip_ids"],
    )
    assert final_preview.is_file()
    numeric_progress = [
        item for item in final_progress if isinstance(item, dict)
    ]
    assert numeric_progress[-1]["completed"] == numeric_progress[-1]["total"]
    assert numeric_progress[-1]["total"] > 0

    complete = create_sequence_refinement_design(
        catalog,
        initial["plan_id"],
        initial["design_id"],
        winners[:1],
    )
    assert complete["complete"] is True
    assert complete["final_candidate_id"] == winners[0]


def test_pair_permutations_include_both_orders_at_each_level(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    initial = _create_audio_plan(catalog, tmp_path)
    parents = catalog.list_candidates(initial["design_id"])[:3]

    level = create_sequence_refinement_design(
        catalog, initial["plan_id"], initial["design_id"],
        [parent["candidate_id"] for parent in parents],
        ordering_mode="all_permutations",
    )
    sequences = catalog.list_candidates(level["design_id"])
    ordered = {tuple(item["ordered_clip_ids"]) for item in sequences}
    assert len(ordered) == 6
    assert all(tuple(reversed(sequence)) in ordered for sequence in ordered)
    assert level["ordered_pair_coverage"]["reverse_balanced"]

    terminal = create_sequence_refinement_design(
        catalog, initial["plan_id"], level["design_id"],
        [sequence["candidate_id"] for sequence in sequences[:2]],
        ordering_mode="all_permutations",
    )
    final_orders = catalog.list_candidates(terminal["design_id"])
    assert terminal["terminal"] and not terminal["complete"]
    assert len(final_orders) == 2
    assert final_orders[0]["ordered_clip_ids"] == list(
        reversed(final_orders[1]["ordered_clip_ids"])
    )
    finished = create_sequence_refinement_design(
        catalog, initial["plan_id"], terminal["design_id"],
        [final_orders[0]["candidate_id"]],
        ordering_mode="all_permutations",
    )
    assert finished["complete"]
    assert finished["final_candidate_id"] == final_orders[0]["candidate_id"]
