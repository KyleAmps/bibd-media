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
