import pytest

from bibd_media.soundtrack import soundtrack_position


def test_soundtrack_position_supports_free_and_anchored_beat_snap():
    assert soundtrack_position(1.37, 10, 120) == 1.37
    assert soundtrack_position(1.37, 10, 120, snap=True) == 1.5
    assert soundtrack_position(1.37, 10, 120, snap=True, origin=0.1) == 1.6
    assert soundtrack_position(20, 10, 120) == 10
    assert soundtrack_position(-2, 10, 120) == 0
    with pytest.raises(ValueError):
        soundtrack_position(float("nan"), 10, 120)


def test_soundtrack_rejects_changed_source_and_existing_destination(tmp_path):
    from bibd_media.soundtrack import mux_soundtrack

    video = tmp_path / "video.mp4"
    audio = tmp_path / "audio.wav"
    output = tmp_path / "output.mp4"
    video.write_bytes(b"video")
    audio.write_bytes(b"audio")
    stat = audio.stat()
    options = {
        "path": str(audio), "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns, "duration": 1,
        "position": 0, "mute_video_audio": True,
    }
    output.write_bytes(b"original")
    with pytest.raises(FileExistsError, match="overwrite"):
        mux_soundtrack(video, options, output, minimum_free_disk_gb=0)
    assert output.read_bytes() == b"original"
    audio.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed since selection"):
        mux_soundtrack(video, options, tmp_path / "new.mp4", minimum_free_disk_gb=0)


def test_soundtrack_controls_snap_and_change_marker():
    import tkinter as tk

    from bibd_media.soundtrack_controls import SoundtrackControls

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        changes = []
        controls = SoundtrackControls(root, lambda: None, lambda: None, lambda: changes.append(1))
        controls.pack()
        controls.set_audio({"path": "track.wav", "duration": 10}, [(-100, 100)], 120)
        root.update()
        assert controls.snapshot()["mute_video_audio"] is True
        controls.set_position(1.37)
        assert controls.position == 1.5
        controls.snap.set(False)
        controls.set_position(1.37)
        controls._set_beat_anchor()
        controls.snap.set(True)
        controls.set_position(1.70)
        root.update()
        assert controls.position == pytest.approx(1.87)
        assert len(changes) == 3
        controls.mute.set(False)
        controls._mix_changed()
        assert controls.snapshot()["mute_video_audio"] is False
        controls.clear()
        assert controls.snapshot() is None
    finally:
        root.destroy()
