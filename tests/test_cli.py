import json
from pathlib import Path

from bibd_media.cli import _select_default_treatments, main
from bibd_media.catalog import Catalog
from bibd_media.compare import create_review_session
from bibd_media.ffmpeg import FFmpegError
import bibd_media.cli as cli_module


def test_cli_checks_parameters(capsys):
    status = main([
        "check-parameters", "--v", "7", "--b", "7", "--k", "3",
        "--lambda", "1",
    ])

    assert status == 0
    output = json.loads(capsys.readouterr().out)
    assert output["parameters"]["r"] == 3
    assert output["design_existence_proven"] is False


def test_cli_design_compare_and_rank_flow(tmp_path, capsys):
    database = tmp_path / "catalog.sqlite"
    catalog = Catalog(database)
    clip_ids = []
    for index in range(8):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic source")
        media_id = catalog.add_media_file(
            source, "audio", 15, source.stat().st_size,
            source.stat().st_mtime_ns,
        )
        clip = tmp_path / "clip-{}.m4a".format(index)
        clip.write_bytes(b"synthetic clip")
        clip_ids.append(catalog.add_clip(
            media_id, 0, 0, 15, clip, "audio", clip.stat().st_size
        ))
    selected_clips = tmp_path / "selected-clips.json"
    selected_clips.write_text(json.dumps(clip_ids[:7]), encoding="utf-8")

    status = main([
        "design", "--database", str(database), "--media-type", "audio",
        "--plane-order", "2", "--review-budget", "63",
        "--clip-ids-json", str(selected_clips),
    ])
    design_output = json.loads(capsys.readouterr().out)
    assert status == 0
    design_id = design_output["design_id"]
    assert design_output["resolution"] == 21
    assert design_output["ordered_pair_coverage"]["coverage"] == 1
    assert catalog.get_design(design_id)["treatment_clip_ids"] == clip_ids[:7]
    status = main([
        "--config", "configs/example.yaml", "design",
        "--database", str(database), "--media-type", "audio",
        "--plane-order", "2",
    ])
    second_design = json.loads(capsys.readouterr().out)
    assert status == 0
    assert second_design["design_id"] != design_id
    assert second_design["selected_clip_ids"] == clip_ids[:7]

    session_id = create_review_session(catalog, design_id, 63, seed=2)
    comparisons = catalog.list_comparisons(session_id)
    for comparison in comparisons:
        catalog.record_comparison(comparison["comparison_id"], "tie")

    status = main([
        "rank", "--database", str(database), "--bootstrap-samples", "20",
        design_id,
    ])
    result = json.loads(capsys.readouterr().out)

    assert status == 0
    assert result["completed_comparisons"] == 63
    assert result["primary"] == "bradley_terry"
    assert result["secondary"] == "elo"
    assert len(result["rankings"]) == 21


def test_cut_command_is_resumable_and_reuses_clips(tmp_path, capsys, monkeypatch):
    database = tmp_path / "catalog.sqlite"
    catalog = Catalog(database)
    source = tmp_path / "source.wav"
    source.write_bytes(b"synthetic audio")
    media_id = catalog.add_media_file(
        source, "audio", 1.0, source.stat().st_size,
        source.stat().st_mtime_ns,
    )
    ram_limits = []

    def allow_cut_with_recorded_limit(*args, **kwargs):
        ram_limits.append(kwargs["minimum_ram_mb"])

    monkeypatch.setattr(
        cli_module, "assert_render_resources", allow_cut_with_recorded_limit
    )

    def fake_clip(_, destination, *args, **kwargs):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"synthetic clip")
        return destination

    monkeypatch.setattr(cli_module, "create_clip", fake_clip)
    command = [
        "cut", "--database", str(database), "--media-type", "audio",
        "--clip-duration", "0.5", "--output-dir", str(tmp_path / "clips"),
    ]
    assert main(command) == 0
    first = json.loads(capsys.readouterr().out)["clips"]
    assert main(command) == 0
    second = json.loads(capsys.readouterr().out)["clips"]

    assert len(catalog.list_clips("audio")) == 2
    assert ram_limits == [640, 640]
    assert [clip["clip_id"] for clip in first] == [
        clip["clip_id"] for clip in second
    ]
    assert all(clip["reused"] for clip in second)


def test_cut_can_be_limited_to_selected_source_paths(
    tmp_path, capsys, monkeypatch
):
    database = tmp_path / "catalog.sqlite"
    catalog = Catalog(database)
    media_ids = []
    for index in range(2):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic audio")
        media_ids.append(catalog.add_media_file(
            source, "audio", 1.0, source.stat().st_size,
            source.stat().st_mtime_ns,
        ))

    monkeypatch.setattr(
        cli_module, "assert_render_resources", lambda *args, **kwargs: None
    )

    def fake_clip(_, destination, *args, **kwargs):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"synthetic clip")
        return destination

    monkeypatch.setattr(cli_module, "create_clip", fake_clip)
    selected_source = tmp_path / "source-1.wav"
    assert main([
        "cut", "--database", str(database), "--media-type", "audio",
        "--clip-duration", "0.5", "--output-dir", str(tmp_path / "clips"),
        "--source-path", str(selected_source),
    ]) == 0
    generated = json.loads(capsys.readouterr().out)["clips"]

    assert generated
    assert {clip["media_id"] for clip in generated} == {media_ids[1]}
    assert {clip["media_id"] for clip in catalog.list_clips("audio")} == {
        media_ids[1]
    }


def test_ingest_recursively_accepts_more_than_seven_files(
    tmp_path, capsys, monkeypatch,
):
    database = tmp_path / "catalog.sqlite"
    media_dir = tmp_path / "raw audio"
    nested_dir = media_dir / "nested"
    nested_dir.mkdir(parents=True)
    paths = []
    for index in range(10):
        destination = (
            nested_dir if index % 2 else media_dir
        ) / "track-{}.wav".format(index)
        destination.write_bytes(b"synthetic audio")
        paths.append(destination.resolve())
    (media_dir / ".gitkeep").write_text("", encoding="utf-8")
    (nested_dir / "notes.txt").write_text("not media", encoding="utf-8")

    def fake_probe(path):
        path = path.resolve()
        if path.suffix == ".txt":
            raise FFmpegError("unsupported media file")
        stat = path.stat()
        return {
            "path": str(path),
            "media_type": "audio",
            "duration_seconds": 20.0,
            "size_bytes": stat.st_size,
            "modified_ns": stat.st_mtime_ns,
            "width": None,
            "height": None,
            "sample_rate": 48000,
            "channels": 1,
            "streams": [{"codec_type": "audio"}],
        }

    monkeypatch.setattr(cli_module, "probe_media", fake_probe)
    monkeypatch.setattr(cli_module, "ensure_ffprobe", lambda: None)
    status = main([
        "ingest", "--database", str(database), "--media-type", "audio",
        str(media_dir),
    ])
    result = json.loads(capsys.readouterr().out)

    assert status == 0
    assert result["discovered"] == 11
    assert len(result["ingested"]) == 10
    assert len(result["skipped"]) == 1
    assert len(Catalog(database).list_media_files("audio")) == 10
    assert {Path(item["path"]) for item in result["ingested"]} == set(paths)


def test_default_treatments_prefer_distinct_sources():
    clips = [
        {
            "clip_id": "a-0", "media_id": "a", "ordinal": 0,
            "source_path": "a.wav",
        },
        {
            "clip_id": "a-1", "media_id": "a", "ordinal": 1,
            "source_path": "a.wav",
        },
        {
            "clip_id": "b-0", "media_id": "b", "ordinal": 0,
            "source_path": "b.wav",
        },
        {
            "clip_id": "c-0", "media_id": "c", "ordinal": 0,
            "source_path": "c.wav",
        },
    ]

    selected = _select_default_treatments(clips, 3)

    assert [clip["clip_id"] for clip in selected] == [
        "a-0", "b-0", "c-0",
    ]
