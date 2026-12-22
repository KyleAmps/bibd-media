import io
import shutil
import subprocess
from pathlib import Path

import pytest

from bibd_media.ffmpeg import (
    FFmpegError,
    create_clip,
    ensure_ffmpeg_tools,
    ensure_ffprobe,
    iter_pcm_chunks,
    iter_rgb_frames,
    missing_ffmpeg_tools,
    probe_media,
)
from bibd_media.render import LazyProxyRenderer
import bibd_media.ffmpeg as ffmpeg_module


HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_FFPROBE = shutil.which("ffprobe") is not None
requires_ffmpeg = pytest.mark.skipif(
    not (HAS_FFMPEG and HAS_FFPROBE),
    reason="synthetic media tests require ffmpeg and ffprobe on PATH",
)


def test_clip_seeks_as_an_input_option(monkeypatch, tmp_path):
    source = tmp_path / "source.wav"
    source.write_bytes(b"synthetic source")
    captured = {}

    def fake_run(arguments, executable, timeout=None):
        captured["arguments"] = arguments
        captured["executable"] = executable
        Path(arguments[-1]).write_bytes(b"encoded clip")
        return b""

    monkeypatch.setattr(ffmpeg_module, "_run", fake_run)

    output = create_clip(
        source, tmp_path / "clip.m4a", 120, 2, "audio"
    )
    arguments = captured["arguments"]

    assert captured["executable"] == "ffmpeg"
    assert arguments.index("-ss") < arguments.index("-i")
    assert arguments.index("-i") < arguments.index("-t")
    assert output.is_file()


def test_video_clip_uses_ultrafast_x264_preset(monkeypatch, tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"synthetic source")
    captured = {}

    def fake_run(arguments, executable, timeout=None):
        captured["arguments"] = arguments
        Path(arguments[-1]).write_bytes(b"encoded clip")
        return b""

    monkeypatch.setattr(ffmpeg_module, "_run", fake_run)

    create_clip(
        source, tmp_path / "clip.mp4", 0, 2, "video", video_has_audio=True
    )

    arguments = captured["arguments"]
    preset_index = arguments.index("-preset")
    assert arguments[preset_index + 1] == "ultrafast"


def test_ffmpeg_run_reports_output_time_progress(monkeypatch):
    class FakeProcess:
        def __init__(self):
            self.stdout = io.BytesIO(
                b"out_time=00:00:00.500000\nprogress=continue\n"
                b"out_time=00:00:01.250000\nprogress=end\n"
            )

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(ffmpeg_module, "_binary", lambda _name: "ffmpeg")
    monkeypatch.setattr(
        ffmpeg_module.subprocess, "Popen",
        lambda *_args, **_kwargs: FakeProcess(),
    )
    progress = []

    ffmpeg_module._run(
        ["-progress", "pipe:1"],
        "ffmpeg",
        progress_callback=progress.append,
    )

    assert progress == [0.5, 1.25]


def test_ffmpeg_subprocesses_use_windowless_creation_flag(monkeypatch):
    flags = 0x08000000
    captured = []

    class FakeProcess:
        def __init__(self):
            self.stdout = io.BytesIO(
                b"out_time=00:00:00.500000\nprogress=end\n"
            )

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def fake_popen(_command, **kwargs):
        captured.append(kwargs["creationflags"])
        return FakeProcess()

    def fake_run(_command, **kwargs):
        captured.append(kwargs["creationflags"])
        return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(ffmpeg_module.subprocess, "CREATE_NO_WINDOW", flags,
                        raising=False)
    monkeypatch.setattr(ffmpeg_module, "_binary", lambda name: name)
    monkeypatch.setattr(ffmpeg_module.subprocess, "run", fake_run)
    monkeypatch.setattr(ffmpeg_module.subprocess, "Popen", fake_popen)

    ffmpeg_module._run([], "ffprobe")
    ffmpeg_module._run([], "ffmpeg", progress_callback=lambda _: None)
    list(ffmpeg_module._stream_command([], 64, allow_final_partial=True))

    assert captured == [flags, flags, flags]


def test_missing_ffmpeg_tools_are_reported_before_media_scan(monkeypatch):
    monkeypatch.setattr(ffmpeg_module.shutil, "which", lambda _: None)

    assert missing_ffmpeg_tools() == ["ffmpeg", "ffprobe"]
    with pytest.raises(FFmpegError, match="required FFmpeg tools"):
        ensure_ffmpeg_tools()
    with pytest.raises(FFmpegError, match="ffprobe was not found on PATH"):
        ensure_ffprobe()


@pytest.fixture
def synthetic_video(tmp_path):
    path = tmp_path / "synthetic.mp4"
    result = subprocess.run(
        [
            shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel",
            "error", "-f", "lavfi", "-i",
            "testsrc=size=32x24:rate=5:duration=1",
            "-f", "lavfi", "-i",
            "sine=frequency=440:sample_rate=16000:duration=1",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-threads", "2", "-y", str(path),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        shell=False,
    )
    if result.returncode:
        pytest.skip(
            "installed FFmpeg lacks required testsrc/libx264/AAC encoders"
        )
    return path


@pytest.fixture
def synthetic_audio(tmp_path):
    path = tmp_path / "synthetic.wav"
    result = subprocess.run(
        [
            shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel",
            "error", "-f", "lavfi", "-i",
            "sine=frequency=660:sample_rate=44100:duration=1",
            "-ac", "1", "-threads", "2", "-y", str(path),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        shell=False,
    )
    if result.returncode:
        pytest.skip("FFmpeg could not generate a synthetic audio fixture")
    return path


@requires_ffmpeg
@pytest.mark.parametrize("position", [0.75, 1.0])
def test_soundtrack_mux_pads_end_with_silence(
    synthetic_video, synthetic_audio, tmp_path, position,
):
    import struct
    from bibd_media.soundtrack import mux_soundtrack

    stat = synthetic_audio.stat()
    options = {
        "path": str(synthetic_audio), "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns, "duration": 1.0,
        "position": position, "mute_video_audio": True,
    }
    output = mux_soundtrack(
        synthetic_video, options, tmp_path / "with-audio.mp4",
        minimum_free_disk_gb=0,
    )
    metadata = probe_media(output)
    assert metadata["media_type"] == "video"
    assert metadata["duration_seconds"] >= 0.9
    samples = b"".join(iter_pcm_chunks(output, sample_rate=16000))
    values = [abs(value[0]) for value in struct.iter_unpack("<h", samples)]
    assert max(values[-4000:]) < 100
    if position == 0.75:
        assert max(values[:3000]) > 200
    else:
        assert max(values) < 100


@requires_ffmpeg
def test_soundtrack_mux_can_mix_video_audio(
    synthetic_video, synthetic_audio, tmp_path,
):
    import struct
    from bibd_media.soundtrack import mux_soundtrack

    stat = synthetic_audio.stat()
    options = {
        "path": str(synthetic_audio), "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns, "duration": 1.0,
        "position": 1.0, "mute_video_audio": False,
    }
    output = mux_soundtrack(
        synthetic_video, options, tmp_path / "mixed.mp4",
        minimum_free_disk_gb=0,
    )
    samples = b"".join(iter_pcm_chunks(output, sample_rate=16000))
    assert max(abs(value[0]) for value in struct.iter_unpack("<h", samples)) > 200


@requires_ffmpeg
def test_probe_streams_frames_and_audio_in_bounded_chunks(synthetic_video):
    metadata = probe_media(synthetic_video)
    frames = list(iter_rgb_frames(synthetic_video, 16, 12))
    chunks = list(iter_pcm_chunks(
        synthetic_video, sample_rate=16000, samples_per_chunk=128
    ))

    assert metadata["media_type"] == "video"
    assert metadata["duration_seconds"] > 0
    assert frames and all(len(frame) == 16 * 12 * 3 for frame in frames)
    assert chunks and all(len(chunk) % 2 == 0 for chunk in chunks)


@requires_ffmpeg
def test_clip_and_lazy_proxy_render_are_synthetic_and_reproducible(
    synthetic_video, tmp_path, monkeypatch,
):
    import bibd_media.render as render_module

    monkeypatch.setattr(render_module, "assert_render_resources", lambda *a, **k: {})
    clip_a = create_clip(
        synthetic_video, tmp_path / "clip-a.mp4", 0, 0.4, "video",
        video_has_audio=True,
    )
    silent_source = tmp_path / "silent.mp4"
    result = subprocess.run(
        [
            shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel",
            "error", "-f", "lavfi", "-i",
            "testsrc=size=48x32:rate=10:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-threads", "2", "-y", str(silent_source),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        shell=False,
    )
    if result.returncode:
        pytest.skip("FFmpeg could not generate a silent video fixture")
    clip_b = create_clip(
        silent_source, tmp_path / "clip-b.mp4", 0.2, 0.4, "video",
        video_has_audio=False,
    )
    renderer = LazyProxyRenderer(
        tmp_path / "proxies", "video", width=16, height=12,
        minimum_free_ram_mb=1500, minimum_free_disk_gb=10,
    )
    proxy = renderer.render("blind-candidate", [clip_a, clip_b])

    assert proxy.is_file()
    proxy_metadata = probe_media(proxy)
    assert proxy_metadata["media_type"] == "video"
    assert any(stream["codec_type"] == "audio"
               for stream in proxy_metadata["streams"])
    assert renderer.discard(proxy) is True
    assert not proxy.exists()


@requires_ffmpeg
def test_audio_clip_and_proxy_render_are_streamable(
    synthetic_audio, tmp_path, monkeypatch,
):
    import bibd_media.render as render_module

    monkeypatch.setattr(render_module, "assert_render_resources", lambda *a, **k: {})
    first = create_clip(
        synthetic_audio, tmp_path / "audio-a.m4a", 0, 0.4, "audio"
    )
    second = create_clip(
        synthetic_audio, tmp_path / "audio-b.m4a", 0.4, 0.4, "audio"
    )
    renderer = LazyProxyRenderer(
        tmp_path / "audio-proxies", "audio",
        minimum_free_ram_mb=1500, minimum_free_disk_gb=10,
    )
    proxy = renderer.render("audio-candidate", [first, second])
    metadata = probe_media(proxy)

    assert metadata["media_type"] == "audio"
    assert metadata["sample_rate"] == 16000
    assert metadata["channels"] == 1
    assert list(iter_pcm_chunks(proxy, samples_per_chunk=128))
    assert renderer.discard(proxy) is True


@requires_ffmpeg
@pytest.mark.parametrize("media_type", ["audio", "video"])
def test_higher_quality_collection_export_from_original_media(
    media_type, request, tmp_path,
):
    from bibd_media.collection_export import save_sequence
    from bibd_media.virtual_render import VirtualSegmentRenderer

    source = request.getfixturevalue("synthetic_" + media_type)
    stat = source.stat()
    segments = {
        "a": {
            "segment_id": "a", "path": str(source), "start_seconds": 0.0,
            "duration_seconds": 0.25, "size_bytes": stat.st_size,
            "modified_ns": stat.st_mtime_ns, "channels": 1,
            "media_type": media_type,
        },
        "b": {
            "segment_id": "b", "path": str(source), "start_seconds": 0.25,
            "duration_seconds": 0.25, "size_bytes": stat.st_size,
            "modified_ns": stat.st_mtime_ns, "channels": 1,
            "media_type": media_type,
        },
    }

    class Catalog:
        def expand_virtual_treatments(self, ids):
            return ids

        def get_virtual_segments(self, ids):
            return [segments[item] for item in ids]

    renderer = VirtualSegmentRenderer(
        Catalog(), tmp_path / "scratch", media_type, width=1920, height=1080,
        frame_rate=30, high_quality=True, minimum_free_ram_mb=0, minimum_free_disk_gb=0,
    )
    destination = tmp_path / ("saved.mp4" if media_type == "video" else "saved.m4a")
    save_sequence(renderer, {
        "candidate_id": "candidate", "ordered_clip_ids": ["a", "b"],
    }, destination, 0)
    metadata = probe_media(destination)
    assert 0.45 <= metadata["duration_seconds"] <= 0.9
    assert metadata["sample_rate"] == 48000
    assert metadata["channels"] == 2
    audio = next(s for s in metadata["streams"] if s["codec_type"] == "audio")
    assert audio["codec_name"] == "aac"
    if media_type == "video":
        assert (metadata["width"], metadata["height"]) == (1920, 1080)
        video = next(s for s in metadata["streams"] if s["codec_type"] == "video")
        assert video["codec_name"] == "h264"
        assert video["r_frame_rate"] == "30/1"


@requires_ffmpeg
@pytest.mark.parametrize("high_quality", [False, True])
def test_collection_window_saves_selected_audio_end_to_end(
    synthetic_audio, tmp_path, monkeypatch, high_quality,
):
    import time
    import tkinter as tk
    import bibd_media.gui as gui_module
    from bibd_media.catalog import Catalog
    from bibd_media.gui import MediaPlanGUI

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        root.update()
        gui.database = tmp_path / "catalog.sqlite"
        gui.proxy_folder = tmp_path / "proxies"
        gui.config["render"]["minimum_free_disk_gb"] = 0
        catalog = Catalog(gui.database)
        stat = synthetic_audio.stat()
        media_id = catalog.add_media_file(
            synthetic_audio, "audio", 1, stat.st_size, stat.st_mtime_ns,
            sample_rate=44100, channels=1,
        )
        gui.plan_id = catalog.create_beat_grid_plan(
            "audio", 120, 4, 1, 0.25, 0,
            [{"media_id": media_id, "available_segments": 2, "selected_ordinals": [0, 1]}],
            [
                {"segment_id": "a", "media_id": media_id, "ordinal": 0,
                 "start_seconds": 0, "duration_seconds": 0.25},
                {"segment_id": "b", "media_id": media_id, "ordinal": 1,
                 "start_seconds": 0.25, "duration_seconds": 0.25},
            ],
        )
        gui.media_type_var.set("audio")
        gui.candidates = {
            "first": {"candidate_id": "first", "ordered_clip_ids": ["a", "b"]},
            "second": {"candidate_id": "second", "ordered_clip_ids": ["b", "a"]},
        }
        gui._open_sequence_preview("Collection", "Choose sequences.", [
            {"candidate_id": "first", "label": "1 - 2"},
            {"candidate_id": "second", "label": "2 - 1"},
        ])
        gui._toggle_collection_save("first")
        context = gui.sequence_preview_context
        context["destination_var"].set(str(tmp_path))
        dialogs = []
        monkeypatch.setattr(
            gui_module.messagebox, "showinfo",
            lambda heading, text, **_kwargs: dialogs.append((heading, text)),
        )
        gui._choose_collection_quality()
        root.update()
        dialog = next(
            child for child in context["window"].winfo_children()
            if isinstance(child, tk.Toplevel)
        )
        buttons = dialog.winfo_children()[0].winfo_children()[1].winfo_children()
        choice = "Render higher quality" if high_quality else "Save previews"
        next(button for button in buttons if button["text"] == choice).invoke()
        deadline = time.monotonic() + 30
        while gui.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        assert not gui.busy
        assert dialogs and dialogs[-1][0] == "Collection saved"
        output = tmp_path / "sequence-001.m4a"
        metadata = probe_media(output)
        assert metadata["sample_rate"] == (48000 if high_quality else 16000)
        assert metadata["channels"] == (2 if high_quality else 1)
        assert not (tmp_path / "sequence-002.m4a").exists()
    finally:
        root.destroy()


def test_missing_ffmpeg_is_reported(monkeypatch, tmp_path):
    import bibd_media.ffmpeg as ffmpeg_module

    missing_input = tmp_path / "input.mp4"
    missing_input.write_bytes(b"synthetic")
    monkeypatch.setattr(ffmpeg_module.shutil, "which", lambda _: None)
    with pytest.raises(FFmpegError, match="ffprobe was not found"):
        probe_media(missing_input)


def test_clip_rejects_thread_limit_violation_and_source_overwrite(tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"synthetic")

    with pytest.raises(ValueError, match="thread count"):
        create_clip(source, tmp_path / "out.mp4", 0, 1, "video", threads=3)
    with pytest.raises(ValueError, match="must not overwrite"):
        create_clip(source, source, 0, 1, "video")


@requires_ffmpeg
@pytest.mark.parametrize("high_quality", [False, True])
def test_video_review_and_collection_reference_audio(
    synthetic_video, synthetic_audio, tmp_path, monkeypatch, high_quality,
):
    import struct
    import time
    import tkinter as tk

    import bibd_media.gui as gui_module
    from bibd_media.catalog import Catalog
    from bibd_media.gui import MediaPlanGUI

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        gui.database = tmp_path / "catalog.sqlite"
        gui.proxy_folder = tmp_path / "proxies"
        gui.config["render"]["minimum_free_disk_gb"] = 0
        catalog = Catalog(gui.database)
        metadata = probe_media(synthetic_video)
        media_id = catalog.add_media_file(
            synthetic_video, "video", metadata["duration_seconds"],
            metadata["size_bytes"], metadata["modified_ns"],
            width=metadata["width"], height=metadata["height"],
            sample_rate=metadata["sample_rate"], channels=metadata["channels"],
        )
        gui.plan_id = catalog.create_beat_grid_plan(
            "video", 120, 4, 1, 0.5, 0,
            [{"media_id": media_id, "available_segments": 2, "selected_ordinals": [0, 1]}],
            [
                {"segment_id": "a", "media_id": media_id, "ordinal": 0,
                 "start_seconds": 0, "duration_seconds": 0.5},
                {"segment_id": "b", "media_id": media_id, "ordinal": 1,
                 "start_seconds": 0.5, "duration_seconds": 0.5},
            ],
        )
        gui.editor_bpm = 120
        gui.media_type_var.set("video")
        gui.candidates = {
            "first": {"candidate_id": "first", "ordered_clip_ids": ["a", "b"]},
            "second": {"candidate_id": "second", "ordered_clip_ids": ["b", "a"]},
        }
        gui.candidate_rows = [
            {"candidate_id": "first", "label": "1; 2", "outcome": None},
            {"candidate_id": "second", "label": "2; 1", "outcome": None},
        ]
        gui.rows = {row["candidate_id"]: row for row in gui.candidate_rows}
        gui._populate_candidate_page()
        reference = probe_media(synthetic_audio)
        gui.soundtrack_controls.set_audio({
            "path": reference["path"], "duration": reference["duration_seconds"],
            "size_bytes": reference["size_bytes"], "modified_ns": reference["modified_ns"],
        }, [], 120)
        gui.soundtrack_controls.snap.set(False)
        played = []
        monkeypatch.setattr(gui, "_play_current", lambda: played.append(gui.active_soundtrack_path))
        dialogs = []
        monkeypatch.setattr(gui_module.messagebox, "showinfo",
                            lambda heading, text, **kwargs: dialogs.append((heading, text)))
        monkeypatch.setattr(gui_module.messagebox, "showerror",
                            lambda heading, text, **kwargs: pytest.fail("{}: {}".format(heading, text)))

        def wait_until_idle():
            deadline = time.monotonic() + 90
            while gui.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            assert not gui.busy

        gui.table.selection_set("first")
        gui._candidate_selected()
        assert gui.busy
        gui.soundtrack_controls.set_position(0.75)
        wait_until_idle()
        assert len(played) == 1
        assert gui.soundtrack_controls.position == pytest.approx(0.75)
        samples = b"".join(iter_pcm_chunks(played[-1], sample_rate=16000))
        values = [abs(value[0]) for value in struct.iter_unpack("<h", samples)]
        assert max(values[:3000]) > 200
        assert max(values[-4000:]) < 100

        previous_preview = Path(played[-1])
        gui.soundtrack_controls.set_position(0.5)
        deadline = time.monotonic() + 30
        while len(played) < 2 and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        assert len(played) == 2
        assert not previous_preview.exists()
        gui.table.selection_set("second")
        gui._candidate_selected()
        wait_until_idle()
        assert gui.soundtrack_controls.position == pytest.approx(0.5)
        assert len(played) == 3

        gui._open_sequence_preview("Collection", "Choose sequences.", [
            {"candidate_id": "first", "label": "1 - 2"},
            {"candidate_id": "second", "label": "2 - 1"},
        ])
        context = gui.sequence_preview_context
        assert context["include_soundtrack_var"].get()
        gui._toggle_collection_save("first")
        context["destination_var"].set(str(tmp_path))
        gui._choose_collection_quality()
        root.update()
        dialog = next(child for child in context["window"].winfo_children()
                      if isinstance(child, tk.Toplevel))
        buttons = dialog.winfo_children()[0].winfo_children()[1].winfo_children()
        choice = "Render higher quality" if high_quality else "Save previews"
        next(button for button in buttons if button["text"] == choice).invoke()
        wait_until_idle()
        assert dialogs[-1][0] == "Collection saved"
        output = tmp_path / "sequence-001.mp4"
        assert probe_media(output)["duration_seconds"] >= 0.9
        samples = b"".join(iter_pcm_chunks(output, sample_rate=16000))
        values = [abs(value[0]) for value in struct.iter_unpack("<h", samples)]
        assert max(values[-4000:]) < 100
        if not high_quality:
            destination = tmp_path / "without"
            destination.mkdir()
            context["destination_var"].set(str(destination))
            context["include_soundtrack_var"].set(False)
            gui._choose_collection_quality()
            root.update()
            dialog = next(child for child in context["window"].winfo_children()
                          if isinstance(child, tk.Toplevel))
            buttons = dialog.winfo_children()[0].winfo_children()[1].winfo_children()
            next(button for button in buttons if button["text"] == "Save previews").invoke()
            wait_until_idle()
            samples = b"".join(iter_pcm_chunks(destination / "sequence-001.mp4", sample_rate=16000))
            values = [abs(value[0]) for value in struct.iter_unpack("<h", samples)]
            assert max(values[-4000:]) > 200
        gui._close_sequence_preview(context["window"])
        gui._destroy_window()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
