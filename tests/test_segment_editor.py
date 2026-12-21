import shutil
import subprocess
import pytest

tk = pytest.importorskip("tkinter")

from bibd_media.media_preview import audio_waveform, video_thumbnails
from bibd_media.segment_editor import SegmentEditor


@pytest.fixture
def editor():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    changes = []
    widget = SegmentEditor(root, lambda: changes.append(True), lambda *_args: None)
    widget.set_sources([{
        "media_id": "one", "path": "one.wav", "duration_seconds": 10,
    }], 120)
    yield widget, changes
    root.destroy()


def test_timeline_creates_overlapping_segments_and_resizes(editor):
    widget, changes = editor
    x = lambda seconds: widget._x("one", seconds)
    widget._press("one", x(4.1))
    assert widget.get_selections()[0]["start_seconds"] == 4
    assert widget.get_selections()[0]["end_seconds"] == 6
    assert "4.000 beats" in widget.widgets["one"]["detail"]["text"]

    widget._start_add()
    widget._press("one", x(4))
    assert len(widget.get_selections()) == 2
    widget.free.set(True)
    widget._press("one", x(6))
    widget._drag("one", x(6.37))
    widget._release()
    assert widget.get_selections()[1]["end_seconds"] == pytest.approx(6.37)
    widget.free.set(False)
    widget._press("one", x(6.37))
    widget._drag("one", x(7.24))
    widget._release()
    assert widget.get_selections()[1]["end_seconds"] == 7
    widget.remove_selected()
    assert len(widget.get_selections()) == 1
    assert len(changes) >= 5


def test_segment_timestamp_has_dark_backdrop_and_fits_timeline_edges(editor):
    widget, _changes = editor
    widget.beats.set("1")
    for seconds in (0, 9.5):
        widget._press("one", widget._x("one", seconds))
    canvas = widget.widgets["one"]["canvas"]
    timestamps = [
        item for item in canvas.find_all()
        if canvas.type(item) == "text" and "-" in canvas.itemcget(item, "text")
    ]
    assert len(timestamps) == 2
    for item in timestamps:
        left, top, right, bottom = canvas.bbox(item)
        assert 0 <= left < right <= int(canvas["width"])
        assert any(
            canvas.type(other) == "rectangle"
            and canvas.itemcget(other, "fill") == "#20252b"
            and canvas.bbox(other)[0] <= left
            and canvas.bbox(other)[1] <= top
            and canvas.bbox(other)[2] >= right
            and canvas.bbox(other)[3] >= bottom
            for other in canvas.find_all()
        )


def test_selection_replays_and_resize_uses_final_boundaries(editor):
    widget, _changes = editor
    previews = []
    widget.on_preview = lambda source, segment: previews.append((source, segment))
    x = lambda seconds: widget._x("one", seconds)

    widget._press("one", x(2))
    assert previews[-1][1] == {
        "media_id": "one", "start_seconds": 2, "end_seconds": 4,
    }
    widget._start_add()
    widget._press("one", x(5))
    assert previews[-1][1]["start_seconds"] == 5

    widget._press("one", x(4))
    assert previews[-1][1]["start_seconds"] == 2
    widget._drag("one", x(4.5))
    assert previews[-1] == (None, None)
    widget._drag("one", x(5))
    assert previews[-1] == (None, None)
    widget._release()
    assert previews[-1][1]["end_seconds"] == 5

    widget.play_button.invoke()
    assert previews[-1][1]["end_seconds"] == 5
    widget.stop_button.invoke()
    assert previews[-1] == (None, None)
    widget.remove_selected()
    assert previews[-1] == (None, None)
    assert str(widget.play_button["state"]) == "disabled"


def test_selecting_segments_switches_between_source_files(editor):
    widget, _changes = editor
    previews = []
    widget.on_preview = lambda source, segment: previews.append((source, segment))
    widget.set_sources([
        {"media_id": "one", "path": "one.wav", "duration_seconds": 10},
        {"media_id": "two", "path": "two.wav", "duration_seconds": 10},
    ], 120)
    widget._press("one", widget._x("one", 2))
    widget._press("two", widget._x("two", 5))
    widget._press("one", widget._x("one", 3))

    assert [source["path"] for source, _ in previews if source] == [
        "one.wav", "two.wav", "one.wav",
    ]
    assert previews[-1][1]["start_seconds"] == 2


def test_snap_new_segment_fits_within_source(editor, monkeypatch):
    widget, _changes = editor
    errors = []
    monkeypatch.setattr(
        "bibd_media.segment_editor.messagebox.showerror",
        lambda title, message: errors.append((title, message)),
    )
    widget._press("one", widget._x("one", 7.9))
    assert widget.get_selections()[0]["start_seconds"] == 8
    assert widget.get_selections()[0]["end_seconds"] == 10
    widget._start_add()
    widget._press("one", widget._x("one", 9.9))
    assert len(widget.get_selections()) == 1
    assert errors[0][0] == "Segment does not fit"


def test_reaper_grid_snaps_and_resizes_in_source_time(editor):
    widget, _changes = editor
    widget.set_sources([{
        "media_id": "one", "path": "one.wav", "duration_seconds": 10,
        "snap_origin_seconds": 1.1, "snap_beat_seconds": 1.0,
    }], 120)
    x = lambda seconds: widget._x("one", seconds)
    widget._press("one", x(1.17))
    selection = widget.get_selections()[0]
    assert selection["start_seconds"] == pytest.approx(1.1)
    assert selection["end_seconds"] == pytest.approx(5.1)
    assert "4.000 beats" in widget.widgets["one"]["detail"]["text"]
    widget._press("one", x(5.1))
    widget._drag("one", x(9.9))
    widget._release()
    assert widget.get_selections()[0]["end_seconds"] == pytest.approx(9.1)
    widget.free.set(True)
    widget._press("one", x(9.1))
    widget._drag("one", x(9.67))
    widget._release()
    assert widget.get_selections()[0]["end_seconds"] == pytest.approx(9.67)


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="visual preview test requires FFmpeg",
)
def test_video_thumbnails_and_waveform_are_displayable(tmp_path, editor):
    audio = tmp_path / "tone.wav"
    video = tmp_path / "video.mp4"
    for source, output in (
        ("sine=frequency=440:duration=2", audio),
        ("testsrc=size=160x90:rate=5:duration=2", video),
    ):
        args = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", source, "-threads", "2",
        ]
        if output == video:
            args.extend(["-pix_fmt", "yuv420p"])
        subprocess.run(args + ["-y", str(output)], check=True)
    waveform = audio_waveform(audio, 2)
    frames = video_thumbnails(video, 2)
    assert len(waveform) == 600
    assert any(low < 0 < high for low, high in waveform)
    assert len(frames) == 6 and all(frame.startswith(b"P6") for frame in frames)
    widget, _changes = editor
    widget.set_preview("one", "video", frames)
    assert len(widget.widgets["one"]["images"]) == 6
