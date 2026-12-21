from pathlib import Path
import sqlite3

import pytest

from bibd_media.bibd import generate_projective_plane
from bibd_media.catalog import Catalog
from bibd_media.compare import run_interactive_session
from bibd_media.design import iter_candidates


def _create_fano_catalog(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    media_ids = []
    clip_ids = []
    for index in range(7):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic")
        media_id = catalog.add_media_file(
            source, "audio", 1.0, source.stat().st_size,
            source.stat().st_mtime_ns,
        )
        media_ids.append(media_id)
        clip = tmp_path / "clip-{}.m4a".format(index)
        clip.write_bytes(b"clip")
        clip_ids.append(catalog.add_clip(
            media_id, 0, 0, 1, clip, "audio", clip.stat().st_size
        ))
    plane = generate_projective_plane(2)
    candidates = list(iter_candidates(
        plane["blocks"], clip_ids, order_mode="cyclic"
    ))
    design_id = catalog.create_design(
        "audio", plane["parameters"], "cyclic", len(candidates), 63,
        plane["blocks"], candidates, treatment_clip_ids=clip_ids,
    )
    return catalog, design_id, clip_ids, candidates


def test_catalog_persists_design_candidate_metadata(tmp_path):
    catalog, design_id, clip_ids, candidates = _create_fano_catalog(tmp_path)

    assert catalog.get_design(design_id)["resolution"] == 21
    assert catalog.get_design(design_id)["treatment_clip_ids"] == clip_ids
    stored = catalog.list_candidates(design_id)
    assert len(stored) == 21
    assert stored[0]["ordered_clip_ids"]
    assert set(stored[0]["ordered_clip_ids"]).issubset(set(clip_ids))


def test_existing_beat_grid_plans_migrate_with_default_bar_length(tmp_path):
    from bibd_media.catalog import _SCHEMA

    path = tmp_path / "catalog.sqlite"
    old_schema = _SCHEMA.replace(
        "    beats_per_bar INTEGER NOT NULL DEFAULT 4 CHECK (beats_per_bar > 0),\n",
        "",
    )
    with sqlite3.connect(path) as connection:
        connection.executescript(old_schema)
        connection.execute("PRAGMA user_version = 5")
        connection.execute(
            """INSERT INTO beat_grid_plans
               (plan_id, media_type, bpm, subdivisions_per_beat,
                units_per_segment, segment_duration_seconds,
                offset_seconds, bpm_confirmed)
               VALUES ('old', 'audio', 120, 4, 16, 2, 0, 1)"""
        )

    catalog = Catalog(path)

    assert catalog.get_beat_grid_plan("old")["plan"]["beats_per_bar"] == 4
    with catalog.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7


def test_existing_segments_survive_migration_to_variable_durations(tmp_path):
    from bibd_media.catalog import _SCHEMA

    path = tmp_path / "old.sqlite"
    old_schema = _SCHEMA.replace(
        "duration_seconds REAL NOT NULL CHECK (duration_seconds > 0),",
        "duration_seconds REAL NOT NULL CHECK (duration_seconds >= 0.25),",
        1,
    )
    with sqlite3.connect(path) as connection:
        connection.executescript(old_schema)
        connection.execute("PRAGMA user_version = 6")
        connection.execute(
            "INSERT INTO media_files (media_id, path, media_type, duration_seconds, "
            "size_bytes, modified_ns) VALUES ('m', 'old.wav', 'audio', 10, 1, 1)"
        )
        connection.execute(
            "INSERT INTO beat_grid_plans (plan_id, media_type, bpm, "
            "subdivisions_per_beat, units_per_segment, segment_duration_seconds, "
            "offset_seconds, bpm_confirmed) VALUES ('p', 'audio', 120, 4, 16, 2, 0, 1)"
        )
        connection.execute(
            "INSERT INTO virtual_segments VALUES ('old', 'p', 'm', 0, 0, 2)"
        )

    catalog = Catalog(path)
    with catalog.connection() as connection:
        connection.execute(
            "INSERT INTO virtual_segments VALUES ('short', 'p', 'm', 1, 2, 0.1)"
        )
        rows = connection.execute(
            "SELECT segment_id, duration_seconds FROM virtual_segments ORDER BY ordinal"
        ).fetchall()
    assert [tuple(row) for row in rows] == [("old", 2), ("short", 0.1)]


def test_candidate_review_rows_persist_good_only_and_default_to_excluded(
    tmp_path,
):
    catalog, design_id, _, _ = _create_fano_catalog(tmp_path)
    candidates = catalog.list_candidates(design_id)
    selected_id = candidates[0]["candidate_id"]
    unmarked_id = candidates[1]["candidate_id"]

    before = catalog.list_candidate_review_rows(design_id)
    assert before[0]["outcome"] is None
    assert before[1]["outcome"] is None

    catalog.record_candidate_good(selected_id)
    after = {
        row["candidate_id"]: row
        for row in catalog.list_candidate_review_rows(design_id)
    }

    assert after[selected_id]["outcome"] == "good"
    assert after[unmarked_id]["outcome"] is None
    catalog.clear_candidate_good(selected_id)
    assert {
        row["candidate_id"]: row["outcome"]
        for row in catalog.list_candidate_review_rows(design_id)
    }[selected_id] is None
    catalog.clear_candidate_good(selected_id)
    with pytest.raises(KeyError, match="unknown candidate id"):
        catalog.record_candidate_good("missing-candidate")
    with pytest.raises(KeyError, match="unknown candidate id"):
        catalog.clear_candidate_good("missing-candidate")


def test_catalog_comparison_session_can_resume_and_prevents_double_record(
    tmp_path,
):
    catalog, design_id, _, candidates = _create_fano_catalog(tmp_path)
    session_id = catalog.create_comparison_session(
        design_id, 3, 42,
        [
            (candidates[0].candidate_id, candidates[1].candidate_id),
            (candidates[1].candidate_id, candidates[2].candidate_id),
            (candidates[2].candidate_id, candidates[0].candidate_id),
        ],
    )
    comparison = catalog.list_comparisons(session_id)[0]
    catalog.record_comparison(comparison["comparison_id"], "tie")

    assert len(catalog.list_comparisons(session_id, pending_only=True)) == 2
    assert catalog.get_completed_comparisons(design_id)[0]["outcome"] == "tie"
    with pytest.raises(ValueError, match="unknown or has already"):
        catalog.record_comparison(comparison["comparison_id"], "a")


def test_interactive_review_uses_anonymous_labels_and_cleans_proxies(
    tmp_path,
):
    catalog, design_id, _, candidates = _create_fano_catalog(tmp_path)
    session_id = catalog.create_comparison_session(
        design_id, 3, 42,
        [
            (candidates[0].candidate_id, candidates[1].candidate_id),
            (candidates[1].candidate_id, candidates[2].candidate_id),
            (candidates[2].candidate_id, candidates[0].candidate_id),
        ],
    )

    class FakeRenderer:
        output_dir = tmp_path / "proxies"
        keep = False

        def __init__(self):
            self.rendered = []
            self.discarded = []

        def render(self, candidate_id, _):
            self.rendered.append(candidate_id)
            self.output_dir.mkdir(parents=True, exist_ok=True)
            path = self.output_dir / (candidate_id + ".m4a")
            path.write_bytes(b"proxy")
            return path

        def discard(self, path):
            self.discarded.append(Path(path).stem)
            Path(path).unlink(missing_ok=True)
            return True

    shown = []
    renderer = FakeRenderer()
    responses = iter(("tie", "a", "b"))
    result = run_interactive_session(
        catalog,
        session_id,
        renderer,
        input_fn=lambda _: next(responses),
        output_fn=shown.append,
    )

    assert result["completed_this_run"] == 3
    assert result["pending"] == 0
    assert len(renderer.rendered) == 3
    assert sorted(renderer.discarded) == sorted(renderer.rendered)
    assert any("Open A:" in line for line in shown)
    assert any("Open B:" in line for line in shown)
    assert candidates[0].candidate_id not in "\n".join(shown)
    assert not list((tmp_path / "proxies").glob("review-*"))


def test_media_registration_is_idempotent_and_rejects_changed_sources(
    tmp_path,
):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    source = tmp_path / "source.wav"
    source.write_bytes(b"original")
    values = (
        source, "audio", 1.0, source.stat().st_size,
        source.stat().st_mtime_ns,
    )
    first_id = catalog.add_media_file(*values)

    assert catalog.add_media_file(*values) == first_id
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="registered source changed"):
        catalog.add_media_file(
            source, "audio", 1.0, source.stat().st_size,
            source.stat().st_mtime_ns,
        )
