import pytest

from bibd_media import memory


def test_render_guard_refuses_low_ram(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "free_ram_mb", lambda: 1000)
    monkeypatch.setattr(memory, "free_disk_gb", lambda _: 20)

    with pytest.raises(memory.ResourceGuardError, match="free RAM"):
        memory.assert_render_resources(tmp_path)


def test_render_guard_refuses_low_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "free_ram_mb", lambda: 4000)
    monkeypatch.setattr(memory, "free_disk_gb", lambda _: 5)

    with pytest.raises(memory.ResourceGuardError, match="free disk"):
        memory.assert_render_resources(tmp_path)


def test_disk_guard_remains_active_when_ram_floor_is_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "free_ram_mb", lambda: 994)
    monkeypatch.setattr(memory, "free_disk_gb", lambda _: 5)

    with pytest.raises(memory.ResourceGuardError, match="free disk"):
        memory.assert_render_resources(tmp_path, minimum_ram_mb=0)


def test_audio_safety_margin_can_be_lower_than_video_margin(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(memory, "free_ram_mb", lambda: 670)
    monkeypatch.setattr(memory, "free_disk_gb", lambda _: 20)

    result = memory.assert_render_resources(
        tmp_path, minimum_ram_mb=640
    )

    assert result["free_ram_mb"] == 670

    monkeypatch.setattr(memory, "free_ram_mb", lambda: 639)
    with pytest.raises(memory.ResourceGuardError, match="below 640 MB"):
        memory.assert_render_resources(
            tmp_path, minimum_ram_mb=640
        )


def test_peak_rss_reports_current_process_memory():
    assert memory.peak_rss_mb() > 0


def test_proxy_storage_estimate_obeys_ten_percent_limit():
    estimate = memory.assert_proxy_storage_budget(
        ".", 21, "video", 45, free_disk_bytes=10_000_000_000
    )

    assert estimate["bytes_per_candidate_estimate"] == 1_500_000
    assert estimate["total_bytes_estimate"] == 31_500_000
    with pytest.raises(memory.ResourceGuardError, match="exceeding 10.0%"):
        memory.assert_proxy_storage_budget(
            ".", 1000, "video", 45, free_disk_bytes=100_000_000
        )
