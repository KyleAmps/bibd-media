import builtins

import pytest

from bibd_media.gui import (
    GuiRunError,
    MediaPlanGUI,
    _candidate_page,
    _elapsed_label,
    _sequence_label,
    _source_inventory_lines,
    _source_numbers,
    _time_label,
)


class FakeTable:
    def __init__(self, selection):
        self._selection = selection
        self._state = None

    def selection(self):
        return self._selection

    def state(self, value):
        self._state = value


class FakeVariable:
    def set(self, value):
        self.value = value

    def get(self):
        return getattr(self, "value", "")

    def configure(self, **options):
        for key, value in options.items():
            setattr(self, key, value)


class FakeProgress:
    def __init__(self):
        self.value = None
        self.mode = None

    def stop(self):
        pass

    def configure(self, mode, value):
        self.mode = mode
        self.value = value


class FakeButton:
    def __init__(self):
        self.state = None

    def configure(self, state):
        self.state = state


class FakeRowTable:
    def __init__(self):
        self.items = {}

    def get_children(self):
        return tuple(self.items)

    def delete(self, item):
        del self.items[item]

    def insert(self, _parent, _index, iid, values):
        self.items[iid] = values

    def item(self, item, option=None, **options):
        if "values" in options:
            self.items[item] = options["values"]
        if option == "values":
            return self.items[item]
        return {"values": self.items[item]}


class FakeText:
    def __init__(self):
        self.state = None
        self.insertions = []

    def configure(self, state):
        self.state = state

    def delete(self, _start, _end):
        self.insertions.clear()

    def insert(self, _index, text, tag):
        self.insertions.append((text, tag))


class FakePlayer:
    def __init__(self):
        self.calls = []

    def set_media(self, media):
        self.calls.append(("media", media))

    def audio_set_mute(self, muted):
        self.calls.append(("mute", muted))

    def play(self):
        self.calls.append(("play",))
        return 0


class FakeVLCInstance:
    def media_new(self, path):
        return "vlc-media:" + path


class FakeWindow:
    def winfo_exists(self):
        return True


def test_elapsed_label_uses_minute_and_second_units():
    assert _elapsed_label(0) == "0m 00s"
    assert _elapsed_label(125.9) == "2m 05s"


def test_candidate_pages_bound_rows_and_include_final_partial_page():
    rows = list(range(205))

    first, page_count, start, end = _candidate_page(rows, 0)
    last, _, last_start, last_end = _candidate_page(rows, 2)

    assert page_count == 3
    assert (start, end, len(first)) == (0, 100, 100)
    assert (last_start, last_end, last) == (200, 205, rows[200:])


def test_candidate_table_populates_all_21_pilot_rows():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.candidate_rows = [
        {
            "candidate_id": "candidate-{}".format(index),
            "number": index,
            "label": "Sequence {}".format(index),
            "outcome": None,
        }
        for index in range(1, 22)
    ]
    gui.candidate_page_index = 0
    gui.final_candidate_id = None
    gui.candidates = {}
    gui.table = FakeRowTable()
    gui.page_label = FakeVariable()
    gui.previous_page_button = FakeButton()
    gui.next_page_button = FakeButton()

    gui._populate_candidate_page()

    assert len(gui.table.items) == 21
    assert gui.page_label.text.endswith("sequences 1–21 of 21")
    assert next(iter(gui.table.items.values())) == (
        1, "Sequence 1", "Unmarked (excluded)"
    )


def test_time_label_formats_segment_offsets():
    assert _time_label(0) == "00:00"
    assert _time_label(65.25) == "01:05"
    assert _time_label(59.9) == "01:00"


def test_sequence_label_numbers_sources_and_shows_selected_boundaries():
    label = _sequence_label(
        [
            {
                "media_id": "media-a",
                "start_seconds": 15.0,
                "duration_seconds": 2.5,
            },
            {
                "media_id": "media-b",
                "start_seconds": 7.5,
                "duration_seconds": 2.5,
            },
        ],
        {"media-a": "01", "media-b": "02"},
    )

    assert label == "01 — 00:15–00:17.50; 02 — 00:07.50–00:10"


def test_source_inventory_omits_unselected_without_renumbering():
    details = {"sources": [
        {"media_id": "a", "path": "a.wav", "available_segments": 4,
         "selected_ordinals": [1]},
        {"media_id": "b", "path": "b.wav", "available_segments": 2,
         "selected_ordinals": []},
        {"media_id": "c", "path": "c.wav", "available_segments": 4,
         "selected_ordinals": [0]},
    ]}
    assert _source_numbers(details) == {"a": "01", "b": "02", "c": "03"}
    assert _source_inventory_lines(details) == [
        "Source 01 - a.wav: 1 segment(s) selected",
        "Source 03 - c.wav: 1 segment(s) selected",
    ]


def test_selecting_candidate_starts_render():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.plan_id = "plan"
    gui.busy = False
    gui.table = FakeTable(("candidate-1",))
    gui.rows = {
        "candidate-1": {
            "candidate_id": "candidate-1",
            "outcome": None,
        }
    }
    gui.active_candidate_id = None
    gui.active_rendered = None
    renders = []
    gui._render_selected_candidate = lambda: renders.append(True)

    gui._candidate_selected()

    assert renders == [True]


def test_good_candidate_winners_are_deduplicated_as_sequences():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.final_candidate_id = None
    gui.candidates = {
        "candidate-a": {"ordered_clip_ids": ["seg-1", "seg-2"]},
        "candidate-a-repeat": {"ordered_clip_ids": ["seg-1", "seg-2"]},
        "candidate-b": {"ordered_clip_ids": ["seg-2", "seg-1"]},
    }
    gui.candidate_rows = [
        {
            "candidate_id": "candidate-a",
            "outcome": "good",
        },
        {
            "candidate_id": "candidate-a-repeat",
            "outcome": "good",
        },
        {
            "candidate_id": "candidate-b",
            "outcome": "good",
        },
    ]

    assert gui._winning_candidate_ids() == ["candidate-a", "candidate-b"]


def test_a_is_good_persists_positive_decision(monkeypatch):
    import bibd_media.gui as gui_module

    saved = []

    class FakeCatalog:
        def __init__(self, _database):
            pass

        def record_candidate_good(self, candidate_id):
            saved.append(candidate_id)

    monkeypatch.setattr(gui_module, "Catalog", FakeCatalog)
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_candidate_id = "candidate-1"
    gui.database = "catalog.sqlite"
    gui.rows = {"candidate-1": {"outcome": None}}
    gui.table = FakeRowTable()
    gui.table.items["candidate-1"] = (
        1, "Sequence 1", "Unmarked (excluded)"
    )
    gui.good_button = FakeButton()
    gui.status_var = FakeVariable()
    gui.plan_id = "plan-1"
    gui.busy = False
    gui.closing = False
    gui.workflow_finished = False
    gui.collection_finalized = False
    gui.final_candidate_id = None
    gui.candidates = {"candidate-1": {"ordered_clip_ids": ["one", "two"]}}
    gui.candidate_rows = [gui.rows["candidate-1"]]
    gui.candidate_rows[0]["candidate_id"] = "candidate-1"
    gui.refine_button = FakeButton()

    gui._record_candidate_good()

    assert saved == ["candidate-1"]
    assert gui.rows["candidate-1"]["outcome"] == "good"
    assert gui.table.items["candidate-1"] == [1, "Sequence 1", "Good"]
    assert gui.good_button.state == "disabled"
    assert gui.refine_button.state == "normal"


def test_refine_uses_good_winners_without_requiring_ffmpeg():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    gui.workflow_finished = False
    gui.active_rendered = None
    gui.plan_id = "plan"
    gui.design_id = "design"
    gui.level = 2
    gui.ordering_var = FakeVariable()
    gui.ordering_var.set("fixed")
    gui.final_candidate_id = None
    gui.candidates = {
        "candidate-a": {"ordered_clip_ids": ["seg-a", "seg-b"]},
    }
    gui.candidate_rows = [{
        "candidate_id": "candidate-a",
        "outcome": "good",
    }]
    calls = []
    gui._start_worker = lambda *args, **kwargs: calls.append(
        (args, kwargs)
    )

    gui._refine_from_good()

    args, kwargs = calls[0]
    assert args[1:] == (
        "plan", "design", ["candidate-a"], "fixed", 3,
    )
    assert kwargs == {"require_ffmpeg": False}


def test_render_progress_is_numeric_and_visible():
    import time

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.progress = FakeProgress()
    gui.current_stage = ""
    gui.current_progress_detail = ""
    gui.closing = False
    gui.operation_started_at = time.monotonic()
    gui.status_var = FakeVariable()

    gui._handle_event({
        "kind": "render_progress",
        "stage": "Assembling sequence proxy",
        "completed": 12.5,
        "total": 25,
    })

    assert gui.progress.mode == "determinate"
    assert gui.progress.value == 50
    assert "50.0%" in gui.status_var.value
    assert "12.5/25.0 output-seconds" in gui.status_var.value


def test_design_preview_uses_separate_bold_sections_and_paragraphs():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.design_preview = FakeText()

    gui._set_design_preview([
        ("BIBD structure", "Seven treatments in seven blocks."),
        ("Ordering", "Cyclic; directed coverage is measured."),
    ])

    assert gui.design_preview.state == "disabled"
    assert gui.design_preview.insertions == [
        ("BIBD structure\n", "section"),
        ("Seven treatments in seven blocks.\n\n", "body"),
        ("Ordering\n", "section"),
        ("Cyclic; directed coverage is measured.\n\n", "body"),
    ]


def test_current_sequence_plays_in_embedded_player():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_rendered = "review/candidate.m4a"
    gui.vlc_module = None
    gui.vlc_player = FakePlayer()
    gui.vlc_instance = FakeVLCInstance()
    gui.player_status_var = FakeVariable()
    gui.player_surface = object()
    gui.vlc_surface = gui.player_surface

    gui._play_current()

    assert gui.vlc_player.calls == [
        ("media", "vlc-media:review/candidate.m4a"),
        ("mute", False),
        ("play",),
    ]
    assert gui.player_status_var.value == "Playing the embedded sequence preview."


def test_selected_collection_sequence_starts_lazy_render():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    gui.sequence_preview_context = {
        "table": FakeTable(("candidate-1",)),
        "status_var": FakeVariable(),
        "play_button": FakeButton(),
    }
    gui.candidates = {
        "candidate-1": {
            "ordered_clip_ids": ["segment-1", "segment-2"],
        },
    }
    gui.plan_id = "plan-1"
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set("audio")
    calls = []

    def start_worker(*args, **kwargs):
        gui.busy = True
        calls.append((args, kwargs))

    gui._start_worker = start_worker

    gui._play_selected_sequence(gui.sequence_preview_context["table"])

    args, kwargs = calls[0]
    assert args == (
        gui._render_sequence_preview,
        "candidate-1",
        ["segment-1", "segment-2"],
        "plan-1",
        "audio",
    )
    assert kwargs == {}
    assert gui.sequence_preview_context["table"]._state == ["disabled"]
    assert gui.sequence_preview_context["play_button"].state == "disabled"


def test_selecting_collection_row_starts_playback():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    table = FakeTable(("candidate-1",))
    gui.busy = False
    gui.sequence_preview_context = {
        "table": table,
        "status_var": FakeVariable(),
        "play_button": FakeButton(),
    }
    played = []
    gui._play_selected_sequence = played.append

    gui._sequence_preview_selection_changed()

    assert gui.sequence_preview_context["play_button"].state == "normal"
    assert played == [table]


def test_manual_bpm_enables_confirmation_for_a_selected_folder(tmp_path):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.confirm_button = FakeButton()
    gui.path_var = FakeVariable()
    gui.path_var.set(str(tmp_path))
    gui.bpm_var = FakeVariable()
    gui.bpm_var.set("120")
    gui.busy = False
    gui.closing = False

    gui._update_bpm_controls()

    assert gui.confirm_button.state == "normal"


def test_manual_bpm_confirmation_probes_sources_without_detection(
    tmp_path,
):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    gui.active_rendered = None
    gui.path_var = FakeVariable()
    gui.path_var.set(str(tmp_path))
    gui.bpm_var = FakeVariable()
    gui.bpm_var.set("120")
    gui.notebook = type("Notebook", (), {"tab": lambda *_a, **_kw: None})()
    gui.edit_tab = "edit"
    gui.pending_sources = None
    gui.pending_source_directory = None
    gui.pending_media_type = None
    gui.pending_detection = None
    resets = []
    gui._reset_review = lambda: resets.append(True)
    workers = []
    gui._start_worker = lambda *args, **kwargs: workers.append(
        (args, kwargs)
    )

    gui._confirm_bpm()

    assert workers[0][0] == (
        gui._analyze_sources, tmp_path, "auto", 120, 12,
    )
    assert workers[0][1] == {}
    assert resets == [True]


def test_detection_restarts_review_even_when_bpm_is_already_entered(tmp_path):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    gui.path_var = FakeVariable()
    gui.path_var.set(str(tmp_path))
    gui.bpm_var = FakeVariable()
    gui.bpm_var.set("120")
    gui.notebook = type("Notebook", (), {"tab": lambda *_a, **_kw: None})()
    gui.edit_tab = "edit"
    gui.pending_sources = ["stale"]
    gui.pending_detection = {"bpm": 120}
    calls = []
    gui._reset_review = lambda: calls.append("reset")
    gui._start_worker = lambda *args: calls.append(args)

    gui._start_analysis()

    assert calls == [
        "reset", (gui._analyze_sources, tmp_path, "auto", None, 12)
    ]
    assert gui.pending_sources is None
    assert gui.pending_detection is None


def test_reset_review_clears_previous_iteration_and_preview():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.plan_id = "old-plan"
    gui.design_id = "old-design"
    gui.level = 3
    gui.candidates = {"old": {}}
    gui.rows = {"old": {}}
    gui.candidate_rows = [{"candidate_id": "old"}]
    gui.active_rendered = "old-proxy"
    gui.sequence_preview_context = {"window": "collection-window"}
    gui.review_tab = "review"
    calls = []
    gui._close_sequence_preview = lambda window: calls.append(("close", window))
    gui._clear_candidate_preview = lambda: calls.append(("clear",))
    gui._populate_candidate_page = lambda: calls.append(("populate",))
    gui._set_design_preview = lambda sections: calls.append(("preview",))

    class FakeNotebook:
        def tab(self, tab, state):
            calls.append(("tab", tab, state))

    gui.notebook = FakeNotebook()
    gui._reset_review()

    assert gui.plan_id is None and gui.design_id is None
    assert gui.candidates == gui.rows == {}
    assert gui.candidate_rows == [] and gui.level == 1
    assert ("close", "collection-window") in calls
    assert ("clear",) in calls
    assert ("tab", "review", "disabled") in calls


def test_successful_detection_automatically_prepares_editor():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.analyze_button = FakeButton()
    gui.bpm_var = FakeVariable()
    gui.bpm_note_var = FakeVariable()
    gui.status_var = FakeVariable()
    gui._update_bpm_controls = lambda: None
    builds = []
    gui._prepare_editor = lambda *args: builds.append(args)

    gui._handle_event({
        "kind": "bpm_confirmation",
        "sources": [{"media_id": "one"}],
        "manual_bpm": None,
        "detection": {
            "bpm": 123.0, "score": 0.5,
            "agreeing_sources": 1, "usable_sources": 1,
            "attempts": [
                {"path": "source.wav"},
                {"path": "other.wav", "error": "no audio stream"},
            ],
        },
        "source_directory": "directory",
        "media_type": "audio",
    })

    assert builds[0][0:3] == ([{"media_id": "one"}], "audio", 123.0)
    assert gui.pending_sources == [{"media_id": "one"}]
    assert "50% (1/2 files within 4%)" in gui.bpm_note_var.get()
    assert "Only one file" in gui.bpm_note_var.get()
    assert "other.wav: no audio stream" in gui.bpm_note_var.get()


def test_replanning_replaces_review_with_a_new_first_level(
    tmp_path, monkeypatch,
):
    import time
    import tkinter as tk

    import bibd_media.gui as gui_module
    from bibd_media.catalog import Catalog

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    try:
        gui = MediaPlanGUI(root)
        gui.database = tmp_path / "catalog.sqlite"
        gui.proxy_folder = tmp_path / "proxies"
        catalog = Catalog(gui.database)
        folders = []
        sources = {}
        for index in range(2):
            folder = tmp_path / str(index)
            folder.mkdir()
            source = folder / "source.wav"
            source.write_bytes(b"synthetic")
            stat = source.stat()
            media_id = catalog.add_media_file(
                source, "audio", 40, stat.st_size, stat.st_mtime_ns
            )
            folders.append(folder)
            sources[folder] = [{
                "media_id": media_id, "path": str(source),
                "duration_seconds": 40, "media_type": "audio",
            }]

        gui._ingest_sources = lambda folder, _type: (sources[folder], [])
        monkeypatch.setattr(gui_module, "missing_ffmpeg_tools", lambda: [])
        monkeypatch.setattr(gui_module, "audio_waveform", lambda *_args: [[0, 0]])
        monkeypatch.setattr(
            gui_module, "detect_bpm_from_first_sources",
            lambda *_args, **_kwargs: {
                "bpm": 135, "score": 1.0,
                "agreeing_sources": 1, "usable_sources": 1,
                "attempts": [{"path": str(folders[1] / "source.wav")}],
            },
        )

        def wait_until_ready():
            deadline = time.monotonic() + 10
            while gui.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            assert not gui.busy
        def select_and_build():
            media_id = gui.editor_sources[0]["media_id"]
            for position in (1, 8, 15):
                gui.segment_editor._press(
                    media_id, gui.segment_editor._x(media_id, position)
                )
            gui._confirm_segments()
            gui._build_review()
            wait_until_ready()
            assert gui.plan_id is not None

        gui.path_var.set(str(folders[0]))
        gui.bpm_var.set("120")
        gui._confirm_bpm()
        wait_until_ready()
        select_and_build()
        assert len(gui.candidate_rows) == 6
        assert "selected segments" in gui.design_preview.get("1.0", "end")
        old_plan = gui.plan_id
        old_design = gui.design_id
        gui.level = 3
        gui.rows[gui.candidate_rows[0]["candidate_id"]]["outcome"] = "good"

        gui.path_var.set(str(folders[1]))
        gui._start_analysis()
        assert gui.plan_id is None and gui.candidate_rows == []
        wait_until_ready()
        select_and_build()

        assert gui.plan_id != old_plan and gui.design_id != old_design
        assert gui.level == 1
        assert all(row["outcome"] is None for row in gui.candidate_rows)
        new_plan = Catalog(gui.database).get_beat_grid_plan(gui.plan_id)
        assert new_plan["plan"]["bpm"] == 135
        assert new_plan["sources"][0]["media_id"] == (
            sources[folders[1]][0]["media_id"]
        )
        assert str(gui.confirm_button["state"]) == "normal"

        detected_plan = gui.plan_id
        gui.bpm_var.set("140")
        gui._confirm_bpm()
        assert gui.plan_id is None and gui.candidate_rows == []
        wait_until_ready()
        select_and_build()
        assert gui.plan_id != detected_plan and gui.level == 1
        assert Catalog(gui.database).get_beat_grid_plan(
            gui.plan_id
        )["plan"]["bpm"] == 140
    finally:
        root.destroy()


def test_manual_plan_path_skips_bpm_detection(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    sources = [{"media_id": "media-1", "media_type": "audio"}]
    events = []
    gui._emit = events.append
    gui._ingest_sources = lambda _directory, _media_type: (sources, [])
    monkeypatch.setattr(
        gui_module, "detect_bpm_from_first_sources",
        lambda *_args, **_kwargs: pytest.fail("manual BPM must skip detection"),
    )
    gui._analyze_sources(tmp_path, "auto", 120, 12)
    assert events[-1]["manual_bpm"] == 120
    assert events[-1]["detection"] is None


def test_editor_rejects_mixed_audio_and_video_projects(tmp_path):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.database = tmp_path / "catalog.sqlite"
    gui._run_cli = lambda _args: {
        "ingested": [{"media_type": "audio"}, {"media_type": "video"}],
        "skipped": [],
    }
    with pytest.raises(GuiRunError, match="both audio and video"):
        gui._ingest_sources(tmp_path, "auto")


@pytest.mark.parametrize("source_count", [1, 19, 20, 21])
def test_bpm_scan_processes_all_sources_up_to_20(
    tmp_path, monkeypatch, source_count
):
    import bibd_media.tempo as tempo

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    sources = [
        {"media_id": str(index), "path": str(index), "has_audio": True,
         "media_type": "audio"}
        for index in range(source_count)
    ]
    gui._ingest_sources = lambda *_args: (sources, [])
    events = []
    gui._emit = events.append
    scanned = []

    def estimate(path, seconds=15):
        scanned.append((path, seconds))
        return [{"bpm": 120, "score": 0.8}]

    monkeypatch.setattr(tempo, "estimate_bpm_from_file", estimate)
    gui._analyze_sources(tmp_path, "audio", None, 12)

    expected_count = min(source_count, 20)
    assert scanned == [(str(index), 12) for index in range(expected_count)]
    assert len(events[-1]["detection"]["attempts"]) == expected_count
    assert events[-1]["detection"]["agreeing_sources"] == expected_count


def test_real_wav_ingest_and_bpm_consensus(tmp_path):
    import math
    import shutil
    import struct
    import wave

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("BPM integration test requires ffmpeg and ffprobe")
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    sample_rate = 8000
    for index, bpm in enumerate((90, 120, 118, 120, None)):
        samples = bytearray()
        for sample in range(sample_rate * 9):
            elapsed = sample / sample_rate
            pulse = bpm and elapsed % (60 / bpm) < 0.04
            value = (
                int(20000 * math.sin(2 * math.pi * 440 * elapsed))
                if pulse else 0
            )
            samples.extend(struct.pack("<h", value))
        with wave.open(str(media_dir / "{}.wav".format(index)), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(samples)

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.database = tmp_path / "catalog.sqlite"
    events = []
    gui._emit = events.append
    gui._analyze_sources(media_dir, "audio", None, 8)

    assert events[-1]["kind"] == "bpm_confirmation"
    detection = events[-1]["detection"]
    assert detection["bpm"] == pytest.approx(120, abs=1)
    assert detection["attempts"][0]["candidates"][0]["bpm"] == pytest.approx(
        90, abs=1
    )
    assert detection["attempts"][2]["candidates"][0]["bpm"] == pytest.approx(
        118, abs=1
    )
    assert detection["agreeing_sources"] == 3
    assert detection["usable_sources"] == 4
    assert detection["score"] == 0.6
    assert "no repeating onset" in detection["attempts"][4]["error"]


@pytest.mark.parametrize(
    ("source_count", "expected_mode", "expected_rows"),
    [(9, "all_permutations", 42), (10, "fixed", 21)],
)
def test_gui_plan_automatically_selects_ordering_by_source_count(
    tmp_path, source_count, expected_mode, expected_rows,
):
    from bibd_media.catalog import Catalog

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.database = tmp_path / "catalog.sqlite"
    gui.proxy_folder = tmp_path / "proxies"
    catalog = Catalog(gui.database)
    sources = []
    for index in range(source_count):
        source = tmp_path / "source-{}.wav".format(index)
        source.write_bytes(b"synthetic")
        stat = source.stat()
        media_id = catalog.add_media_file(
            source, "audio", 40, stat.st_size, stat.st_mtime_ns
        )
        sources.append({"media_id": media_id})
    events = []
    gui._emit = events.append

    selections = [
        {"media_id": source["media_id"], "start_seconds": 1, "end_seconds": 3}
        for source in sources[:7]
    ]
    gui._build_selected_plan(sources, "audio", 120, selections, None)

    assert events[-1]["kind"] == "plan_ready"
    assert events[-1]["plan"]["order_mode"] == expected_mode
    assert len(events[-1]["rows"]) == expected_rows
    details = events[-1]["plan_details"]
    unselected = {
        number for source, number in zip(
            details["sources"], _source_numbers(details).values()
        ) if not source["selected_ordinals"]
    }
    for row in events[-1]["rows"]:
        assert "Source" not in row["label"]
        row_numbers = {part.split(" — ")[0] for part in row["label"].split("; ")}
        assert row_numbers.isdisjoint(unselected)
    candidates = catalog.list_candidates(events[-1]["plan"]["design_id"])
    orders = {tuple(candidate["ordered_clip_ids"]) for candidate in candidates}
    if source_count == 9:
        assert all(tuple(reversed(order)) in orders for order in orders)
    else:
        assert all(tuple(reversed(order)) not in orders for order in orders)


def test_gui_cli_subprocess_has_no_console(monkeypatch):
    import subprocess
    import bibd_media.gui as gui_module

    captured = {}
    flags = 0x08000000

    def fake_run(_command, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess([], 0, stdout="{}", stderr="")

    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", flags, raising=False)
    monkeypatch.setattr(gui_module.subprocess, "run", fake_run)

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    assert gui._run_cli(["init"]) == {}
    assert captured["creationflags"] == flags


def test_sequence_preview_render_uses_candidate_renderer():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    events = []

    class FakeRenderer:
        def render_candidate(self, candidate_id, ordered_clip_ids):
            assert candidate_id == "candidate-1"
            assert ordered_clip_ids == ["segment-1"]
            return "proxy.m4a"

    gui._emit = events.append
    gui._renderer = lambda _plan_id, _media_type: FakeRenderer()

    gui._render_sequence_preview(
        "candidate-1", ["segment-1"], "plan-1", "audio"
    )

    assert events[0]["kind"] == "stage"
    assert events[1] == {
        "kind": "sequence_preview_ready",
        "path": "proxy.m4a",
        "candidate_id": "candidate-1",
    }


def test_finished_winner_is_available_for_direct_playback():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.status_var = FakeVariable()
    gui.analyze_button = FakeButton()
    gui.confirm_button = FakeButton()
    gui.finish_button = FakeButton()
    gui.play_final_button = FakeButton()
    gui.refine_button = FakeButton()
    gui.closing = False
    gui.plan_id = "plan-1"
    gui.workflow_finished = False
    gui.collection_finalized = False
    gui.active_rendered = None
    gui.final_candidate_id = None
    gui.candidates = {}
    gui._set_design_preview = lambda _sections: None
    gui._update_bpm_controls = lambda: None

    gui._handle_event({
        "kind": "refinement_complete",
        "result": {"final_candidate_id": "candidate-final"},
        "final_candidate": {
            "candidate_id": "candidate-final",
            "ordered_clip_ids": ["segment-1", "segment-2"],
        },
        "level": 3,
    })

    assert gui.workflow_finished is True
    assert gui.candidates["candidate-final"]["ordered_clip_ids"] == [
        "segment-1", "segment-2",
    ]
    assert gui.play_final_button.state == "normal"


def test_sequence_preview_ready_starts_embedded_playback():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.status_var = FakeVariable()
    gui.analyze_button = FakeButton()
    gui.confirm_button = FakeButton()
    gui.render_button = FakeButton()
    gui.closing = False
    surface = object()
    status_var = FakeVariable()
    context_table = FakeTable(("candidate-final",))
    play_button = FakeButton()
    gui.sequence_preview_context = {
        "window": FakeWindow(),
        "table": context_table,
        "surface": surface,
        "status_var": status_var,
        "play_button": play_button,
    }
    played = []
    gui._play_path = lambda *args: played.append(args)
    gui._update_refinement_controls = lambda: None
    gui._update_bpm_controls = lambda: None

    gui._handle_event({
        "kind": "sequence_preview_ready",
        "path": "final-preview.mp4",
        "candidate_id": "candidate-final",
    })

    assert played == [(
        "final-preview.mp4",
        surface,
        status_var,
        "Cannot play sequence preview",
    )]
    assert context_table._state == ["!disabled"]
    assert play_button.state == "normal"


def test_candidate_ready_autoplays_and_enables_positive_review_controls():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.plan_id = "plan-1"
    gui.analyze_button = FakeButton()
    gui._update_bpm_controls = lambda: None
    gui.status_var = FakeVariable()
    gui.player_status_var = FakeVariable()
    gui.play_current_button = FakeButton()
    gui.good_button = FakeButton()
    gui.pause_button = FakeButton()
    gui.stop_button = FakeButton()
    gui.closing = False
    gui.final_candidate_id = None
    gui.candidates = {}
    gui.candidate_rows = []
    gui.rows = {"candidate-1": {"outcome": None}}
    gui.active_rendered = None
    played = []
    gui._play_current = lambda: played.append(True)

    gui._handle_event({
        "kind": "candidate_ready",
        "candidate_id": "candidate-1",
        "path": "candidate.m4a",
    })

    assert played == [True]
    assert gui.active_rendered == "candidate.m4a"
    assert gui.play_current_button.state == "normal"
    assert gui.good_button.state == "normal"
    assert gui.analyze_button.state == "normal"


def test_missing_vlc_runtime_has_a_specific_install_instruction(monkeypatch):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.vlc_player = None
    gui.vlc_module = None
    original_import = builtins.__import__

    def fail_vlc_import(name, *args, **kwargs):
        if name == "vlc":
            raise OSError("libvlc.dll missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_vlc_import)

    with pytest.raises(GuiRunError, match="winget install.*VideoLAN.VLC"):
        gui._ensure_vlc_player()


def test_missing_python_vlc_binding_has_a_specific_install_instruction(
    monkeypatch,
):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.vlc_player = None
    gui.vlc_module = None
    original_import = builtins.__import__

    def fail_vlc_import(name, *args, **kwargs):
        if name == "vlc":
            raise ImportError("python-vlc missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_vlc_import)

    with pytest.raises(GuiRunError, match="pip install -e"):
        gui._ensure_vlc_player()
