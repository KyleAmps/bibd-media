import pytest

from bibd_media.collection_export import high_quality_work_seconds, save_sequence


def test_high_quality_estimate_counts_shared_segments_once_and_each_assembly():
    class Catalog:
        def expand_virtual_sequences(self, _sequences):
            return [["a", "b"], ["b", "a", "b"]]

        def get_virtual_segments(self, ids):
            durations = {"a": 2, "b": 3}
            return [{"segment_id": item, "duration_seconds": durations[item]} for item in ids]

    assert high_quality_work_seconds(Catalog(), [
        {"ordered_clip_ids": ["one"]}, {"ordered_clip_ids": ["two"]},
    ]) == 18


def test_save_sequence_does_not_overwrite_and_cleans_failed_copy(tmp_path, monkeypatch):
    import bibd_media.collection_export as export

    monkeypatch.setattr(export, "assert_render_resources", lambda *args, **kwargs: None)
    source = tmp_path / "source.m4a"
    source.write_bytes(b"output")
    renderer = type("Renderer", (), {
        "render_candidate": lambda self, *_args: source,
    })()
    candidate = {"candidate_id": "id", "ordered_clip_ids": ["segment"]}
    destination = tmp_path / "sequence-001.m4a"
    assert save_sequence(renderer, candidate, destination, 0) == destination
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        save_sequence(renderer, candidate, destination, 0)
    assert destination.read_bytes() == b"output"

    destination = tmp_path / "sequence-002.m4a"

    def fail_copy(_source, output):
        output.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(export.shutil, "copyfileobj", fail_copy)
    with pytest.raises(OSError, match="disk full"):
        save_sequence(renderer, candidate, destination, 0)
    assert not destination.exists()
