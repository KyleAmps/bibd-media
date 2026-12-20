import builtins

import pytest

from bibd_media.gui import (
    GuiRunError,
    MediaPlanGUI,
    _comparison_page,
    _elapsed_label,
    _sequence_label,
    _time_label,
)


class FakeTable:
    def __init__(self, selection):
        self._selection = selection

    def selection(self):
        return self._selection


class FakeVariable:
    def set(self, value):
        self.value = value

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


def test_elapsed_label_uses_minute_and_second_units():
    assert _elapsed_label(0) == "0m 00s"
    assert _elapsed_label(125.9) == "2m 05s"


def test_comparison_pages_bound_rows_and_include_final_partial_page():
    rows = list(range(205))

    first, page_count, start, end = _comparison_page(rows, 0)
    last, _, last_start, last_end = _comparison_page(rows, 2)

    assert page_count == 3
    assert (start, end, len(first)) == (0, 100, 100)
    assert (last_start, last_end, last) == (200, 205, rows[200:])


def test_comparison_table_populates_all_63_pilot_rows():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.comparison_rows = [
        {
            "comparison_id": "review-{}".format(index),
            "number": index,
            "label_a": "A {}".format(index),
            "label_b": "B {}".format(index),
            "outcome": None,
        }
        for index in range(1, 64)
    ]
    gui.comparison_page_index = 0
    gui.table = FakeRowTable()
    gui.page_label = FakeVariable()
    gui.previous_page_button = FakeButton()
    gui.next_page_button = FakeButton()

    gui._populate_comparison_page()

    assert len(gui.table.items) == 63
    assert gui.page_label.text.endswith("comparisons 1–63 of 63")


def test_time_label_formats_segment_offsets():
    assert _time_label(0) == "00:00.0"
    assert _time_label(65.25) == "01:05.2"


def test_sequence_label_uses_aliases_and_virtual_windows():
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
        {"media-a": "Source 01", "media-b": "Source 02"},
    )

    assert label == "Source 01 00:15.0+2.5s → Source 02 00:07.5+2.5s"


def test_selecting_pending_comparison_starts_render():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.plan_id = "plan"
    gui.busy = False
    gui.table = FakeTable(("comparison-1",))
    gui.rows = {
        "comparison-1": {
            "comparison_id": "comparison-1",
            "outcome": None,
        }
    }
    gui.active_comparison_id = None
    gui.active_rendered = None
    renders = []
    gui._render_selected = lambda: renders.append(True)

    gui._comparison_selected()

    assert renders == [True]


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


def test_preview_plays_the_requested_side_in_embedded_player():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_rendered = {"path_b": "review/B.m4a"}
    gui.vlc_module = None
    gui.vlc_player = FakePlayer()
    gui.vlc_instance = FakeVLCInstance()
    gui.player_status_var = FakeVariable()

    gui._play("b")

    assert gui.vlc_player.calls == [
        ("media", "vlc-media:review/B.m4a"),
        ("mute", False),
        ("play",),
    ]
    assert gui.player_status_var.value == "Playing B in the embedded player."


def test_comparison_ready_autoplays_a_in_the_player():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.table.state = lambda _state: None
    gui.status_var = FakeVariable()
    gui.play_a_button = FakeButton()
    gui.play_b_button = FakeButton()
    gui.good_a_button = FakeButton()
    gui.good_b_button = FakeButton()
    gui.tie_button = FakeButton()
    gui.dismiss_button = FakeButton()
    gui.pause_button = FakeButton()
    gui.stop_button = FakeButton()
    gui.render_button = FakeButton()
    gui.closing = False
    played = []
    gui._play = played.append

    gui._handle_event({
        "kind": "comparison_ready",
        "comparison_id": "comparison-1",
        "renderer": object(),
        "rendered": {"path_a": "A.m4a", "path_b": "B.m4a"},
    })

    assert played == ["a"]
    assert gui.play_a_button.state == "normal"
    assert gui.render_button.state == "normal"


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
