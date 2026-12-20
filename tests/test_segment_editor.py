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
    widget = SegmentEditor(root, lambda: changes.append(True))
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
