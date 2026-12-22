import builtins
from types import SimpleNamespace

import pytest

from bibd_media.gui import (
    GuiRunError,
    MediaPlanGUI,
    _candidate_page,
    _elapsed_label,
    _initial_segment_key,
    _ordering_for,
    _sequence_label,
    _source_inventory_lines,
    _source_numbers,
    _time_label,
    _wait_label,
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

    def set(self, item, column, value):
        values = list(self.items[item])
        values[{"sequence": 0, "result": 1, "wait": 2}[column]] = value
        self.items[item] = values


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


def test_soundtrack_restart_waits_for_busy_operation():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    calls = []
    gui.root = SimpleNamespace(
        after_cancel=lambda token: calls.append(("cancel", token)),
        after=lambda delay, callback: calls.append(("after", delay)) or "next",
    )
    gui.soundtrack_restart = "pending"
    gui.closing = False
    gui.plan_id = "plan"
    gui.busy = True
    gui._restart_soundtrack_preview()
    assert gui.soundtrack_restart == "next"
    assert calls == [("cancel", "pending"), ("after", 300)]

    gui.busy = False
    gui.sequence_preview_context = None
    gui.table = FakeTable(["candidate"])
    gui.active_rendered = None
    gui._render_selected_candidate = lambda: calls.append(("render",))
    gui._restart_soundtrack_preview()
    assert calls[-2:] == [("cancel", "next"), ("render",)]


@pytest.mark.parametrize("method", ["showerror", "showinfo", "askyesno"])
def test_native_dialogs_use_app_title_and_preserve_context(monkeypatch, method):
    from bibd_media import dialogs

    calls = []
    monkeypatch.setattr(
        dialogs.messagebox, method,
        lambda *args, **kwargs: calls.append((args, kwargs)) or "result",
    )
    assert getattr(dialogs, method)("Heading", "Details", parent="window") == "result"
    assert calls == [(("B.I.M.B.O.", "Heading\n\nDetails"), {"parent": "window"})]


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_main_starts_maximized(monkeypatch, platform):
    import bibd_media.gui as gui_module

    calls = []
    root = SimpleNamespace(
        state=lambda value: calls.append(("state", value)),
        geometry=lambda value: calls.append(("geometry", value)),
        winfo_screenwidth=lambda: 1920,
        winfo_screenheight=lambda: 1080,
        mainloop=lambda: calls.append(("mainloop",)),
    )
    monkeypatch.setattr(gui_module, "tk", SimpleNamespace(Tk=lambda: root))
    monkeypatch.setattr(gui_module, "MediaPlanGUI", lambda window: calls.append(("gui", window)))
    monkeypatch.setattr(gui_module.sys, "platform", platform)

    gui_module.main()
    expected = ("state", "zoomed") if platform == "win32" else ("geometry", "1920x1080+0+0")
    assert calls == [("gui", root), expected, ("mainloop",)]


def test_review_controls_remain_visible_and_usable_when_resizing(monkeypatch):
    import tkinter as tk
    import tkinter.font as tkfont

    calls = []
    methods = {
        "_play_current": "play",
        "_pause_playback": "pause",
        "_stop_playback": "stop",
    }
    for method, name in methods.items():
        monkeypatch.setattr(
            MediaPlanGUI, method, lambda self, action=name: calls.append(action)
        )
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        root.geometry("820x620")
        gui.notebook.tab(gui.review_tab, state="normal")
        gui.notebook.select(gui.review_tab)
        gui.page_label.configure(text="Page 12 of 123 — sequences 1101–1200 of 12300")
        gui.media_type_var.set("video")
        gui.soundtrack_controls.set_audio({"path": "track.wav", "duration": 10}, [], 120)
        root.update()

        buttons = [
            gui.build_review_button,
            gui.play_current_button, gui.pause_button, gui.stop_button,
            gui.refine_button,
            gui.finish_button, gui.previous_page_button, gui.next_page_button,
        ]

        def assert_buttons_visible():
            left = gui.review_tab.winfo_rootx()
            top = gui.review_tab.winfo_rooty()
            right = left + gui.review_tab.winfo_width()
            bottom = top + gui.review_tab.winfo_height()
            for button in buttons:
                assert button.winfo_ismapped()
                assert button.winfo_width() >= button.winfo_reqwidth()
                assert button.winfo_height() >= button.winfo_reqheight()
                assert left <= button.winfo_rootx()
                assert top <= button.winfo_rooty()
                assert button.winfo_rootx() + button.winfo_width() <= right
                assert button.winfo_rooty() + button.winfo_height() <= bottom
                parent = button.master
                while parent != gui.review_tab:
                    assert button.winfo_rootx() + button.winfo_width() <= (
                        parent.winfo_rootx() + parent.winfo_width()
                    )
                    assert button.winfo_rooty() + button.winfo_height() <= (
                        parent.winfo_rooty() + parent.winfo_height()
                    )
                    parent = parent.master
            font = tkfont.nametofont("TkDefaultFont")
            for button in (
                gui.build_review_button, gui.refine_button, gui.finish_button,
                gui.previous_page_button, gui.next_page_button,
            ):
                assert button.winfo_width() >= font.measure(button["text"]) + 18

        assert_buttons_visible()
        assert gui.soundtrack_controls.canvas.winfo_ismapped()
        assert gui.soundtrack_controls.canvas.winfo_width() > 0
        assert gui.table.winfo_height() > 0
        assert gui.player_surface.winfo_height() > 0
        settings = gui.soundtrack_controls.editor.winfo_children()[0]
        for control in settings.winfo_children():
            assert control.winfo_width() >= control.winfo_reqwidth()
        assert all(button.master is gui.review_controls for button in buttons)
        assert gui.block_size_entry.master is gui.build_review_button.master
        assert gui.block_size_entry.winfo_rootx() < gui.build_review_button.winfo_rootx()
        assert max(button.winfo_rooty() for button in buttons) < min(
            button.winfo_rooty() + button.winfo_height() for button in buttons
        )
        assert [button.winfo_rootx() for button in buttons] == sorted(
            button.winfo_rootx() for button in buttons
        )
        gui.review_split.sash_place(0, 280, 0)
        root.update()
        small_table = gui.table.winfo_width()
        large_player = gui.player_surface.winfo_width()
        gui.review_split.sash_place(0, 450, 0)
        root.update()
        assert gui.table.winfo_width() > small_table
        assert gui.player_surface.winfo_width() < large_player
        assert_buttons_visible()
        for position in (0, 10000):
            gui.review_split.sash_place(0, position, 0)
            root.update()
            assert gui.table.winfo_width() > 0
            assert gui.player_surface.winfo_width() > 0
            assert_buttons_visible()

        root.geometry("1060x760")
        root.update()
        assert_buttons_visible()
        for button in buttons[1:4]:
            button.configure(state="normal")
            button.invoke()
        assert calls == ["play", "pause", "stop"]
    finally:
        root.destroy()


def test_studio_theme_text_contrast_and_plan_controls_at_minimum_size():
    import tkinter as tk
    from tkinter import ttk

    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [
            channel / 12.92 if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
            for channel in channels
        ]
        return sum(weight * channel for weight, channel in zip(
            (0.2126, 0.7152, 0.0722), linear
        ))

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        root.geometry("820x620")
        root.update()
        style = ttk.Style(root)
        for widget_style, background, state in (
            ("TLabel", "background", ()),
            ("TLabelframe.Label", "background", ()),
            ("TButton", "background", ()),
            ("TButton", "background", ("disabled",)),
            ("TEntry", "fieldbackground", ()),
            ("TCombobox", "fieldbackground", ("readonly",)),
            ("TNotebook.Tab", "background", ("selected",)),
            ("TNotebook.Tab", "background", ("disabled",)),
            ("Treeview", "background", ()),
            ("Treeview", "background", ("selected",)),
        ):
            foreground = luminance(style.lookup(widget_style, "foreground", state))
            back = luminance(style.lookup(widget_style, background, state))
            assert (max(foreground, back) + 0.05) / (min(foreground, back) + 0.05) >= 4.5

        for control in (
            gui.path_entry, gui.browse_button, gui.analyze_button,
            gui.confirm_button, gui.reaper_marker_entry,
        ):
            assert control.winfo_ismapped()
            assert control.winfo_width() >= control.winfo_reqwidth()
            assert control.winfo_rootx() + control.winfo_width() <= (
                gui.plan_tab.winfo_rootx() + gui.plan_tab.winfo_width()
            )
        gui.notebook.tab(gui.edit_tab, state="normal")
        gui.notebook.select(gui.edit_tab)
        root.update()
        controls = gui.segment_editor.winfo_children()[0]
        for control in controls.winfo_children():
            assert control.winfo_ismapped()
            assert control.winfo_width() >= control.winfo_reqwidth()
            assert control.winfo_rootx() + control.winfo_width() <= (
                gui.edit_tab.winfo_rootx() + gui.edit_tab.winfo_width()
            )
    finally:
        root.destroy()


def test_segment_confirmation_is_at_top_and_review_icons_share_a_style():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        root.geometry("820x620")
        root.update()
        plan_inputs = gui.plan_tab.winfo_children()[0]
        assert root.title() == "B.I.M.B.O."
        assert any(
            widget.cget("text") == (
                "Hi! Welcome to B.I.M.B.O.! The media palette tool for sonic "
                "and visual artists. B.I.M.B.O. stands for Balanced Incomplete "
                "Media Block Oberver and is not a slur against women. "
                "Fight the power! Enjoy!"
            )
            for widget in plan_inputs.winfo_children()
            if widget.winfo_class() == "TLabel"
        )
        assert any(
            "BPM detection is under construction" in str(widget.cget("text"))
            and widget.winfo_ismapped()
            for widget in plan_inputs.winfo_children()
            if widget.winfo_class() == "TLabel"
        )
        gui.notebook.tab(gui.edit_tab, state="normal")
        gui.notebook.select(gui.edit_tab)
        root.update()
        assert gui.confirm_segments_button.winfo_ismapped()
        assert gui.confirm_segments_button.winfo_rooty() < (
            gui.segment_editor.winfo_rooty()
        )
        buttons = [
            gui.play_current_button, gui.pause_button,
            gui.stop_button,
        ]
        assert [button["text"] for button in buttons] == ["▶", "❚❚", "■"]
        assert {button["style"] for button in buttons} == {"Icon.TButton"}
        assert not hasattr(gui, "good_button")
        assert gui.refine_button["text"] == "Iterate"
        assert not hasattr(gui, "play_final_button")
    finally:
        root.destroy()


@pytest.mark.parametrize("item_count", [1, 2])
def test_audio_omits_video_surfaces_in_review_and_sequence_previews(item_count):
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        gui.notebook.tab(gui.review_tab, state="normal")
        gui.notebook.select(gui.review_tab)
        items = [
            {"candidate_id": "one", "label": "First"},
            {"candidate_id": "two", "label": "Second"},
        ][:item_count]
        gui._play_selected_sequence = lambda _table: None
        for media_type in ("audio", "video", "audio"):
            gui.media_type_var.set(media_type)
            root.update()
            panes = tuple(map(str, gui.review_split.panes()))
            assert (str(gui.review_player_pane) in panes) == (media_type == "video")
            assert bool(gui.audio_review_status.winfo_ismapped()) == (
                media_type == "audio"
            )
            for button in (gui.play_current_button, gui.pause_button, gui.stop_button):
                assert button.winfo_ismapped()

            gui._open_sequence_preview("Preview", "Choose a sequence.", items)
            root.update()
            context = gui.sequence_preview_context
            assert context["video_output"] == (media_type == "video")
            if media_type == "audio":
                assert context["surface"] is context["play_button"].master.master
            else:
                assert context["surface"].winfo_ismapped()
            assert context["play_button"].winfo_ismapped(), (
                media_type, context["window"].geometry(),
                context["surface"].winfo_geometry(),
                context["play_button"].master.winfo_geometry(),
            )
            gui._close_sequence_preview(context["window"])
    finally:
        root.destroy()


def test_collection_maximizes_and_reserves_space_for_video():
    import sys
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        gui.media_type_var.set("video")
        if sys.platform == "win32":
            root.state("zoomed")
        root.update()
        items = [
            {"candidate_id": str(index), "label": "Sequence {}".format(index)}
            for index in range(12)
        ]
        gui._open_sequence_preview("Collection", "Choose a sequence.", items)
        root.update()
        context = gui.sequence_preview_context
        window, table, surface = context["window"], context["table"], context["surface"]
        if sys.platform == "win32":
            assert window.state() == "zoomed"
        else:
            assert window.winfo_width() >= window.winfo_screenwidth()
        assert int(table["height"]) == 5
        fifth = table.bbox("4")
        sixth = table.bbox("5")
        assert fifth and fifth[1] + fifth[3] <= table.winfo_height()
        assert not sixth or sixth[1] >= table.winfo_height() - 2
        assert surface.winfo_ismapped()
        assert surface.winfo_height() > table.winfo_height()
        table.see("11")
        root.update()
        assert table.bbox("11")
        assert table.yview()[0] > 0
    finally:
        root.destroy()


def test_collection_save_cells_and_quality_dialog(tmp_path, monkeypatch):
    import tkinter as tk
    import bibd_media.gui as gui_module

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        root.update()
        gui.plan_id = "plan"
        gui.media_type_var.set("video")
        gui.database = tmp_path / "catalog.sqlite"
        gui.candidates = {
            "a": {"candidate_id": "a", "ordered_clip_ids": ["one"]},
            "b": {"candidate_id": "b", "ordered_clip_ids": ["two"]},
        }
        monkeypatch.setattr(gui_module, "high_quality_work_seconds", lambda *_args: 125)
        previews = []
        gui._play_selected_sequence = lambda table: previews.append(table.selection())
        gui._open_sequence_preview("Collection", "Choose sequences.", [
            {"candidate_id": "a", "label": "1 - 2"},
            {"candidate_id": "b", "label": "2 - 1"},
        ])
        root.update()
        context = gui.sequence_preview_context
        table = context["table"]
        assert table["columns"] == ("sequence", "save")
        x, y, width, height = table.bbox("b", "save")
        table.event_generate("<Button-1>", x=x + width // 2, y=y + height // 2)
        root.update()
        assert context["selected_for_save"] == {"b"}
        assert table.set("b", "save") == "✓"
        assert not previews
        context["destination_var"].set(str(tmp_path))
        chosen = []
        gui._start_collection_export = (
            lambda dialog, exports, high: (chosen.append((exports, high)), dialog.destroy())
        )
        gui._choose_collection_quality()
        root.update()
        dialog = next(
            child for child in context["window"].winfo_children()
            if isinstance(child, tk.Toplevel)
        )
        body = dialog.winfo_children()[0]
        assert "2m 05s" in body.winfo_children()[0]["text"]
        assert "uncalibrated" in body.winfo_children()[0]["text"]
        buttons = body.winfo_children()[1].winfo_children()
        next(button for button in buttons if button["text"] == "Render higher quality").invoke()
        assert chosen[0][1] is True
        assert chosen[0][0][0][0]["candidate_id"] == "b"
        assert chosen[0][0][0][1].name == "sequence-002.mp4"
        gui.collection_finalized = True
        gui._close_sequence_preview(context["window"])
        assert not gui.collection_finalized
        assert str(gui.finish_button["state"]) == "normal"
    finally:
        root.destroy()


def test_collection_export_reports_partial_success_and_cleans_scratch(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    events = []
    saved = []

    class Renderer:
        def __init__(self, _catalog, scratch, media_type, **kwargs):
            assert media_type == "audio"
            assert kwargs["high_quality"]
            assert (kwargs["width"], kwargs["height"]) == (1920, 1080)
            self.scratch = scratch

    def save(_renderer, candidate, destination, _minimum):
        if candidate["candidate_id"] == "b":
            raise OSError("disk full")
        destination.write_bytes(b"saved")
        saved.append(destination)

    monkeypatch.setattr(gui_module, "VirtualSegmentRenderer", Renderer)
    monkeypatch.setattr(gui_module, "save_sequence", save)
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.database = tmp_path / "catalog.sqlite"
    gui.config = {"render": {"minimum_free_disk_gb": 0}}
    gui._emit = events.append
    exports = [
        ({"candidate_id": item}, tmp_path / (item + ".m4a"))
        for item in ("a", "b")
    ]
    gui._export_collection(exports, True, "plan", "audio")
    assert events[-1]["kind"] == "collection_export_error"
    assert "disk full" in events[-1]["text"]
    assert events[-1]["paths"] == [str(saved[0])]
    assert not list(tmp_path.glob(".bimbo-export-*"))


def test_collection_export_requires_destination_and_refuses_existing_file(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    messages = []
    monkeypatch.setattr(
        gui_module.messagebox, "showerror",
        lambda title, text, **_kwargs: messages.append((title, text)),
    )
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    destination = FakeVariable()
    gui.sequence_preview_context = {
        "window": object(), "selected_for_save": {"a"},
        "candidate_ids": ("a",), "destination_var": destination,
    }
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set("audio")
    gui.candidates = {"a": {"candidate_id": "a", "ordered_clip_ids": ["one"]}}
    gui._choose_collection_quality()
    assert messages[-1][0] == "Choose a destination"
    destination.set(str(tmp_path))
    existing = tmp_path / "sequence-001.m4a"
    existing.write_bytes(b"existing")
    gui._choose_collection_quality()
    assert messages[-1][0] == "Files already exist"
    assert existing.read_bytes() == b"existing"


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
    gui._schedule_wait_estimates = lambda *_args: None

    gui._populate_candidate_page()

    assert len(gui.table.items) == 21
    assert gui.page_label.text.endswith("sequences 1–21 of 21")
    assert next(iter(gui.table.items.values())) == (
        "Sequence 1", "-", "Estimating..."
    )


def test_wait_estimates_refresh_for_cache_and_observed_render_speed(tmp_path):
    from bibd_media.virtual_render import VirtualSegmentRenderer

    class Scheduler:
        def __init__(self):
            self.queue = []

        def after_idle(self, callback, *args):
            self.queue.append((callback, args))

        def drain(self):
            while self.queue:
                callback, args = self.queue.pop(0)
                callback(*args)

    class Table:
        def __init__(self):
            self.values = {}

        def set(self, candidate_id, column, value):
            assert column == "wait"
            self.values[candidate_id] = value

    first = {"segment_id": "one", "duration_seconds": 2}
    second = {"segment_id": "two", "duration_seconds": 3}
    rows = [
        {"candidate_id": "a", "segments": [first, second]},
        {"candidate_id": "b", "segments": [first, first]},
    ]
    renderer = VirtualSegmentRenderer(None, tmp_path, "video")
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.root = Scheduler()
    gui.table = Table()
    gui.plan_id = "plan"
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set("video")
    gui.estimate_note_var = FakeVariable()
    gui.estimate_generation = 0
    gui.render_seconds_per_work_second = {}
    gui._renderer = lambda *_args, **_kwargs: renderer

    gui._schedule_wait_estimates(rows)
    assert not gui.table.values
    gui.root.drain()
    assert gui.table.values == {"a": "~10s*", "b": "~6s*"}

    gui._schedule_wait_estimates(rows)
    renderer.segment_dir.mkdir()
    renderer._segment_path("one").write_bytes(b"cached")
    renderer._segment_path("two").write_bytes(b"cached")
    renderer.candidate_dir.mkdir()
    renderer._candidate_path("a").write_bytes(b"cached")
    gui.render_seconds_per_work_second["video"] = 2
    gui._schedule_wait_estimates(rows)
    gui.root.drain()
    assert gui.table.values == {"a": "Cached", "b": "~8s"}


def test_wait_estimate_formats_duration_and_uncertainty():
    assert _wait_label(0, None) == "Cached"
    assert _wait_label(60.2, None) == "~1m01s*"
    assert _wait_label(3600, 1) == "~1h00m"


def test_details_tab_contains_design_text_and_review_has_wait_column():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        assert [gui.notebook.tab(tab, "text") for tab in gui.notebook.tabs()] == [
            "1. Plan", "2. Edit", "3. Review", "4. Details",
        ]
        assert gui.design_preview.master.master == gui.details_tab
        assert gui.table["columns"] == ("sequence", "result", "wait")
        gui._set_design_preview([("Plan overview", "Current design")])
        assert "Current design" in gui.design_preview.get("1.0", "end")
    finally:
        root.destroy()


def test_review_table_updates_wait_column_without_rebuilding_rows():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    try:
        gui = MediaPlanGUI(root)
        gui.plan_id = "plan"
        gui.media_type_var.set("video")
        gui.candidate_rows = [{
            "candidate_id": "candidate", "number": 1, "label": "First",
            "outcome": None, "segments": [{"segment_id": "one"}],
        }]
        gui._renderer = lambda *_args, **_kwargs: type(
            "Renderer", (),
            {"candidate_work_seconds_from_segments": lambda *_args: 15},
        )()
        gui._populate_candidate_page()
        root.update()
        assert gui.table.item("candidate", "values") == (
            "First", "-", "~15s*"
        )
    finally:
        root.destroy()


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


def test_low_memory_warning_estimates_and_can_be_declined(monkeypatch):
    import bibd_media.gui as gui_module

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.config = {}
    gui.render_seconds_per_work_second = {}
    gui._renderer = lambda *_args: type(
        "Renderer", (), {"candidate_work_seconds": lambda *_args: 12}
    )()
    monkeypatch.setattr(gui_module, "free_ram_mb", lambda: 994)
    dialogs = []
    monkeypatch.setattr(
        gui_module.messagebox, "askyesno",
        lambda title, text, **kwargs: dialogs.append((title, text, kwargs)) or False,
    )

    assert not gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)
    assert "994 MB" in dialogs[-1][1]
    assert "about 12 seconds" in dialogs[-1][1]
    assert "Uncalibrated" in dialogs[-1][1]
    assert "freeze" in dialogs[-1][1]

    gui._remember_render_timing({
        "media_type": "video", "work_seconds": 10, "render_seconds": 25,
    })
    assert not gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)
    assert "last video render" in dialogs[-1][1]
    assert "about 30 seconds" in dialogs[-1][1]

    monkeypatch.setattr(gui_module.messagebox, "askyesno", lambda *_args, **_kw: True)
    assert gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)

    monkeypatch.setattr(gui_module, "free_ram_mb", lambda: 2000)
    assert gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)
    assert len(dialogs) == 2


def test_low_memory_warning_skips_cached_work_and_reports_check_errors(monkeypatch):
    import bibd_media.gui as gui_module

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.config = {}
    gui.render_seconds_per_work_second = {}
    monkeypatch.setattr(gui_module, "free_ram_mb", lambda: 100)
    gui._renderer = lambda *_args: type(
        "Renderer", (), {"candidate_work_seconds": lambda *_args: 0}
    )()
    assert gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)

    def fail_check():
        raise OSError("memory check failed")

    errors = []
    monkeypatch.setattr(gui_module, "free_ram_mb", fail_check)
    monkeypatch.setattr(
        gui_module.messagebox, "showerror",
        lambda title, text, **_kwargs: errors.append((title, text)),
    )
    assert not gui._confirm_low_memory_render("candidate", ["one"], "plan", "video", None)
    assert errors == [("Cannot check render resources", "memory check failed")]


def test_gui_renderer_disables_ram_refusal_but_keeps_disk_guard(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.config = {"render": {"minimum_free_disk_gb": 10}}
    gui.database = tmp_path / "catalog.sqlite"
    gui.proxy_folder = tmp_path
    captured = {}
    monkeypatch.setattr(
        gui_module, "VirtualSegmentRenderer",
        lambda *_args, **kwargs: captured.update(kwargs),
    )

    gui._renderer("plan", "video")

    assert captured["minimum_free_ram_mb"] == 0
    assert captured["minimum_free_disk_gb"] == 10
    assert captured["threads"] == 2


def test_wait_estimator_does_not_open_the_catalog(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    def unexpected_catalog(_path):
        raise AssertionError("wait estimates must not open the catalog")

    monkeypatch.setattr(gui_module, "Catalog", unexpected_catalog)
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.config = {}
    gui.database = tmp_path / "catalog.sqlite"
    gui.proxy_folder = tmp_path

    renderer = gui._renderer("plan", "video", estimate_only=True)

    assert renderer.catalog is None


@pytest.mark.parametrize("media_type,continue_render,expected", [
    ("audio", False, False), ("audio", True, True), ("video", False, True),
])
def test_review_video_renders_without_low_memory_confirmation(
    media_type, continue_render, expected,
):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.root = object()
    gui.plan_id = "plan"
    gui.table = FakeTable(("candidate",))
    removed = []
    gui.table.selection_remove = removed.append
    gui.candidates = {"candidate": {"ordered_clip_ids": ["one"]}}
    gui.active_candidate_id = None
    gui.active_rendered = None
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set(media_type)
    gui.player_status_var = FakeVariable()
    gui.busy = False
    gui._confirm_low_memory_render = lambda *_args: continue_render
    calls = []
    gui._start_worker = lambda *args: calls.append(args)

    gui._render_selected_candidate()

    assert bool(calls) is expected
    assert removed == ([] if expected else ["candidate"])


def test_collection_preview_does_not_interrupt_for_low_memory():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = False
    table = FakeTable(("candidate",))
    status = FakeVariable()
    gui.sequence_preview_context = {
        "window": object(), "status_var": status,
    }
    gui.candidates = {"candidate": {"ordered_clip_ids": ["one"]}}
    gui.plan_id = "plan"
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set("video")
    gui._confirm_low_memory_render = lambda *_args: False
    calls = []
    gui._start_worker = lambda *args: calls.append(args)

    gui._play_selected_sequence(table)

    assert len(calls) == 1
    assert "Rendering" in status.get()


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


def test_decision_toggle_persists_and_updates_refinement(monkeypatch):
    import bibd_media.gui as gui_module

    saved = []

    class FakeCatalog:
        def __init__(self, _database):
            pass

        def record_candidate_good(self, candidate_id):
            saved.append(("good", candidate_id))

        def clear_candidate_good(self, candidate_id):
            saved.append(("clear", candidate_id))

    monkeypatch.setattr(gui_module, "Catalog", FakeCatalog)
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_candidate_id = "candidate-1"
    gui.database = "catalog.sqlite"
    gui.rows = {"candidate-1": {"outcome": None}}
    gui.table = FakeRowTable()
    gui.table.items["candidate-1"] = (
        "1; 2", "-", "~10s*"
    )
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

    gui._toggle_candidate_good("candidate-1")

    assert saved == [("good", "candidate-1")]
    assert gui.rows["candidate-1"]["outcome"] == "good"
    assert gui.table.items["candidate-1"] == ["1; 2", "✓", "~10s*"]
    assert gui.refine_button.state == "normal"
    gui._toggle_candidate_good("candidate-1")
    assert saved[-1] == ("clear", "candidate-1")
    assert gui.rows["candidate-1"]["outcome"] is None
    assert gui.table.items["candidate-1"] == ["1; 2", "-", "~10s*"]
    assert gui.refine_button.state == "disabled"


def test_decision_cell_click_toggles_without_selecting_or_rendering(monkeypatch):
    import tkinter as tk
    import bibd_media.gui as gui_module

    saved = []

    class FakeCatalog:
        def __init__(self, _database):
            pass

        def record_candidate_good(self, candidate_id):
            saved.append(("good", candidate_id))

        def clear_candidate_good(self, candidate_id):
            saved.append(("clear", candidate_id))

    monkeypatch.setattr(gui_module, "Catalog", FakeCatalog)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    try:
        gui = MediaPlanGUI(root)
        gui.plan_id = "plan"
        gui.candidate_rows = [
            {"candidate_id": "a", "label": "1; 2", "outcome": None},
            {"candidate_id": "b", "label": "2; 1", "outcome": None},
        ]
        gui.rows = {row["candidate_id"]: row for row in gui.candidate_rows}
        gui.candidates = {
            "a": {"ordered_clip_ids": ["one", "two"]},
            "b": {"ordered_clip_ids": ["two", "one"]},
        }
        gui._schedule_wait_estimates = lambda *_args: None
        renders = []
        gui._render_selected_candidate = lambda: renders.append(True)
        gui._populate_candidate_page()
        gui.notebook.tab(gui.review_tab, state="normal")
        gui.notebook.select(gui.review_tab)
        root.update()
        x, y, width, height = gui.table.bbox("b", "result")
        gui.table.event_generate("<Button-1>", x=x + width // 2, y=y + height // 2)
        root.update()
        assert saved == [("good", "b")]
        assert gui.table.set("b", "result") == "✓"
        assert not gui.table.selection()
        assert renders == []
        gui.table.event_generate("<Button-1>", x=x + width // 2, y=y + height // 2)
        root.update()
        assert saved[-1] == ("clear", "b")
        assert gui.table.set("b", "result") == "-"
        gui.table.focus("a")
        gui._review_table_space(None)
        assert saved[-1] == ("good", "a")
        gui.busy = True
        gui._review_table_space(None)
        assert saved[-1] == ("good", "a")
    finally:
        root.destroy()


def test_initial_segment_key_and_rows_use_stable_segment_numbers(monkeypatch):
    import bibd_media.gui as gui_module

    segments = [
        {"segment_id": "a", "path": "same.wav", "start_seconds": 1.25,
         "duration_seconds": 0.5},
        {"segment_id": "b", "path": "same.wav", "start_seconds": 3.0,
         "duration_seconds": 2.0},
        {"segment_id": "c", "path": "other.wav", "start_seconds": 0.0,
         "duration_seconds": 1.0},
    ]
    details = {"segments": segments}
    candidate = {"candidate_id": "c1", "outcome": None}
    catalog = SimpleNamespace(list_candidate_review_rows=lambda _design: [candidate])
    monkeypatch.setattr(
        gui_module, "summarize_candidate_segments",
        lambda _catalog, _candidates: {"c1": [segments[1], segments[0], segments[1]]},
    )
    _, rows = gui_module._candidate_rows(catalog, "later-design", details)
    assert rows[0]["label"] == "2; 1; 2"
    key = _initial_segment_key(details)
    assert "1: same.wav | start 1.250000s | end 1.750000s | duration 0.500000s" in key
    assert "2: same.wav | start 3.000000s | end 5.000000s | duration 2.000000s" in key
    assert "3: other.wav" in key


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
    gui.block_size_var = FakeVariable()
    gui.block_size_var.set("2")
    gui.editor_sources = [None] * 10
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
        "plan", "design", ["candidate-a"], "fixed", 3, 2,
    )
    assert kwargs == {"require_ffmpeg": False}


@pytest.mark.parametrize(
    "source_count,k,expected",
    [(9, 2, "all_permutations"), (9, 3, "all_permutations"),
     (9, 4, "all_permutations"), (9, 5, "cyclic"), (10, 5, "fixed")],
)
def test_ordering_obeys_existing_permutation_limits(source_count, k, expected):
    assert _ordering_for(source_count, k) == expected


def test_review_k_entry_validates_enter_for_each_level():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    try:
        gui = MediaPlanGUI(root)
        gui.editor_sources = [{"media_id": "one"}]
        gui.confirmed_selections = [{} for _ in range(7)]
        calls = []
        gui._build_review = lambda: calls.append("initial")
        gui._refine_from_good = lambda: calls.append("refine")
        assert gui.block_size_entry.bind("<Return>")
        for invalid in ("", "1", "6", "3.2", "x", "!"):
            gui.block_size_var.set(invalid)
            assert str(gui.build_review_button["state"]) == "disabled"
            assert gui._confirm_review_parameters() == "break"
        assert not calls
        assert "supported k: 2, 3, 4, 5" in gui.review_parameters_var.get()
        gui.block_size_var.set("5")
        assert "105 candidates (cyclic)" in gui.review_parameters_var.get()

        gui.block_size_var.set("3")
        assert str(gui.build_review_button["state"]) == "normal"
        gui._confirm_review_parameters()
        assert calls == ["initial"]

        gui.plan_id = "plan"
        gui.candidate_rows = [
            {"candidate_id": str(index), "outcome": "good"}
            for index in range(7)
        ]
        gui.candidates = {
            str(index): {"ordered_clip_ids": [str(index)]}
            for index in range(7)
        }
        gui.block_size_var.set("4")
        assert "lambda=2" in gui.review_parameters_var.get()
        gui._confirm_review_parameters()
        assert calls == ["initial", "refine"]
        gui.candidate_rows.append({"candidate_id": "extra", "outcome": "good"})
        gui.candidates["extra"] = {"ordered_clip_ids": ["extra"]}
        gui.block_size_var.set("3")
        gui._confirm_review_parameters()
        assert calls == ["initial", "refine"]
    finally:
        root.destroy()


def test_confirm_and_iterate_use_same_selected_parameters():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    try:
        gui = MediaPlanGUI(root)
        gui.editor_sources = [{"media_id": "one"}]
        gui.confirmed_selections = [{} for _ in range(7)]
        calls = []
        gui._build_review = lambda: calls.append(("initial", gui.block_size_var.get()))
        gui._refine_from_good = lambda: calls.append(("next", gui.block_size_var.get()))
        gui.block_size_var.set("3")
        gui.build_review_button.invoke()
        gui.refine_button.invoke()
        assert calls == [("initial", "3"), ("initial", "3")]

        gui.plan_id = "plan"
        gui.candidate_rows = [
            {"candidate_id": str(index), "outcome": "good"}
            for index in range(7)
        ]
        gui.candidates = {
            str(index): {"ordered_clip_ids": [str(index)]}
            for index in range(7)
        }
        gui.block_size_var.set("4")
        gui.build_review_button.invoke()
        gui.refine_button.invoke()
        assert calls[-2:] == [("next", "4"), ("next", "4")]

        gui.block_size_var.set("x")
        gui.build_review_button.invoke()
        gui.refine_button.invoke()
        gui._confirm_review_parameters()
        assert len(calls) == 4
        assert str(gui.build_review_button["state"]) == "disabled"
        assert str(gui.refine_button["state"]) == "disabled"
    finally:
        root.destroy()


def test_render_progress_is_numeric_and_visible():
    import time

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.progress = FakeProgress()
    gui.current_stage = ""
    gui.current_progress_detail = ""
    gui.closing = False
    gui.operation_started_at = time.monotonic()
    gui.status_var = FakeVariable()
    gui.sequence_preview_context = None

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


@pytest.mark.parametrize("media_type", ["audio", "video"])
def test_current_sequence_plays_in_embedded_player(media_type):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_rendered = "review/candidate.m4a"
    gui.vlc_module = None
    gui.vlc_player = FakePlayer()
    gui.vlc_instance = FakeVLCInstance()
    gui.player_status_var = FakeVariable()
    gui.player_surface = object()
    gui.vlc_surface = gui.player_surface
    gui.vlc_video_output = media_type == "video"
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set(media_type)

    gui._play_current()

    assert gui.vlc_player.calls == [
        ("media", "vlc-media:review/candidate.m4a"),
        ("mute", False),
        ("play",),
    ]
    assert gui.player_status_var.value == "Playing the embedded sequence preview."


def test_review_pause_is_idempotent_and_play_resumes_without_restarting():
    from types import SimpleNamespace

    class Player:
        def __init__(self):
            self.state = "playing"
            self.calls = []

        def get_state(self):
            return self.state

        def set_pause(self, paused):
            self.calls.append(("pause", paused))
            self.state = "paused" if paused else "playing"

        def play(self):
            self.calls.append(("play",))
            self.state = "playing"
            return 0

        def stop(self):
            self.calls.append(("stop",))
            self.state = "stopped"

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.active_rendered = "candidate.mp4"
    gui.player_surface = object()
    gui.vlc_surface = gui.player_surface
    gui.vlc_player = Player()
    gui.vlc_module = SimpleNamespace(
        State=SimpleNamespace(
            Paused="paused", Playing="playing", Opening="opening",
            Buffering="buffering",
        ),
        VLCException=RuntimeError,
    )
    gui.player_status_var = FakeVariable()
    gui._play_path = lambda *_args, **_kwargs: pytest.fail("playback restarted")

    gui._pause_playback()
    gui._pause_playback()
    gui._play_current()

    assert gui.vlc_player.calls == [("pause", 1), ("pause", 1), ("pause", 0)]
    assert gui.player_status_var.get() == "Playback resumed."
    gui._stop_playback()
    gui._pause_playback()
    restarted = []
    gui.media_type_var = FakeVariable()
    gui.media_type_var.set("video")
    gui._play_path = lambda *_args, **_kwargs: restarted.append(True)
    gui._play_current()
    assert restarted == [True]


def test_selected_editor_segment_uses_bounded_audio_playback():
    class Media:
        def __init__(self):
            self.options = []

        def add_option(self, option):
            self.options.append(option)

    class Player(FakePlayer):
        def stop(self):
            self.calls.append(("stop",))

    class Instance:
        def media_new(self, path):
            self.path = path
            return media

    media = Media()
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.segment_editor = type("Editor", (), {"playback_status": FakeVariable()})()
    gui.vlc_surface = gui.segment_editor
    gui.vlc_video_output = True
    gui.vlc_player = Player()
    gui.vlc_module = None
    gui.vlc_instance = Instance()

    gui._preview_editor_segment(
        {"path": "source.wav"},
        {"start_seconds": 1.25, "end_seconds": 2.75},
    )

    assert media.options == [
        ":no-video", ":start-time=1.250000000", ":stop-time=2.750000000",
    ]
    assert gui.vlc_instance.path == "source.wav"
    assert gui.vlc_player.calls == [
        ("stop",), ("media", media), ("mute", False), ("play",),
    ]
    assert "stops at the segment end" in gui.segment_editor.playback_status.value


def test_leaving_edit_stops_only_editor_playback():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.edit_tab = "edit"
    gui.notebook = type("Notebook", (), {"select": lambda self: "review"})()
    stopped = []
    gui.segment_editor = type(
        "Editor", (), {"_stop_preview": lambda self: stopped.append(True)}
    )()
    gui.vlc_surface = gui.segment_editor
    gui._tab_changed()
    gui.vlc_surface = object()
    gui._tab_changed()
    assert stopped == [True]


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
    gui.sequence_preview_context["window"] = object()
    gui._confirm_low_memory_render = lambda *_args: True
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
    gui.soundtrack_controls = SimpleNamespace(clear=lambda: None)
    gui.soundtrack_revision = 0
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


@pytest.mark.parametrize("media_type", ["audio", "video"])
def test_gui_builds_three_treatment_refinement(tmp_path, monkeypatch, media_type):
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
        source = tmp_path / ("source.wav" if media_type == "audio" else "source.mp4")
        source.write_bytes(b"synthetic")
        stat = source.stat()
        media_id = catalog.add_media_file(
            source, media_type, 40, stat.st_size, stat.st_mtime_ns
        )
        gui.editor_sources = [{"media_id": media_id}]
        gui.editor_bpm = 120
        gui.media_type_var.set(media_type)
        gui.confirmed_selections = [
            {"media_id": media_id, "start_seconds": index, "end_seconds": index + 0.5}
            for index in range(7)
        ]
        gui.notebook.tab(gui.review_tab, state="normal")
        monkeypatch.setattr(gui_module, "missing_ffmpeg_tools", lambda: [])

        def wait_until_ready():
            deadline = time.monotonic() + 10
            while gui.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            assert not gui.busy

        gui.block_size_var.set("3")
        gui._build_review()
        wait_until_ready()
        assert len(gui.candidate_rows) == 42
        if media_type == "video":
            gui.soundtrack_controls.set_audio({"path": "track.wav", "duration": 10}, [], 120)
            gui.soundtrack_controls.snap.set(False)
            gui.soundtrack_controls.set_position(1.37)
        else:
            assert not gui.soundtrack_controls.winfo_manager()
        initial_segments = catalog.get_beat_grid_plan(gui.plan_id)["segments"]
        key = _initial_segment_key({"segments": initial_segments})
        assert key in gui.design_preview.get("1.0", "end")
        gui.block_size_var.set("4")
        gui._confirm_review_parameters()
        wait_until_ready()
        assert catalog.get_design(gui.design_id)["k"] == 3
        for row in gui.candidate_rows[:7]:
            row["outcome"] = "good"
        gui._update_refinement_controls()
        gui._confirm_review_parameters()
        wait_until_ready()

        assert gui.level == 2
        if media_type == "video":
            assert gui.soundtrack_controls.position == pytest.approx(1.37)
        assert len(gui.candidate_rows) == 168
        assert catalog.get_design(gui.design_id)["k"] == 4
        assert "joins 4 whole" in gui.design_preview.get("1.0", "end")
        assert key in gui.design_preview.get("1.0", "end")
        numbers = {
            segment["segment_id"]: str(index)
            for index, segment in enumerate(initial_segments, start=1)
        }
        row = gui.candidate_rows[0]
        candidate = gui.candidates[row["candidate_id"]]
        expanded = catalog.expand_virtual_treatments(candidate["ordered_clip_ids"])
        assert row["label"] == "; ".join(numbers[segment] for segment in expanded)
        for row in gui.candidate_rows[:7]:
            row["outcome"] = "good"
        gui._update_refinement_controls()
        gui.block_size_var.set("3")
        gui.refine_button.invoke()
        wait_until_ready()
        assert gui.level == 3
        if media_type == "video":
            assert gui.soundtrack_controls.position == pytest.approx(1.37)
        assert catalog.get_design(gui.design_id)["k"] == 3
        assert len(gui.candidate_rows) == 42
        assert key in gui.design_preview.get("1.0", "end")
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


def test_reaper_tempos_are_offered_without_audio_detection(tmp_path, monkeypatch):
    import bibd_media.gui as gui_module

    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    source = {
        "media_id": "one", "path": str(tmp_path / "source.wav"),
        "media_type": "audio",
    }
    (tmp_path / "session.rpp").write_text(
        '<REAPER_PROJECT\n TEMPO 120 4 4\n <TEMPOENVEX\n'
        ' PT 0 120 1\n PT 10 90 1\n >\n <TRACK\n <ITEM\n'
        ' POSITION 3\n SOFFS 0.2\n PLAYRATE 1\n <SOURCE WAVE\n'
        ' FILE "source.wav"\n >\n >\n >\n>\n', encoding="utf-8"
    )
    events = []
    gui._emit = events.append
    gui._ingest_sources = lambda *_args: ([source], [])
    monkeypatch.setattr(
        gui_module, "detect_bpm_from_first_sources",
        lambda *_args, **_kwargs: pytest.fail("REAPER tempos should be used"),
    )

    gui._analyze_sources(tmp_path, "auto", None, 12)

    result = events[-1]
    assert result["kind"] == "bpm_confirmation"
    assert result["detection"] == {"source": "reaper", "bpm": None}
    assert result["reaper"]["markers"] == [
        {"position": 0.0, "bpm": 120.0},
        {"position": 10.0, "bpm": 90.0},
    ]
    gui._analyze_sources(tmp_path, "auto", 105.0, 12)
    assert events[-1]["manual_bpm"] == 105.0
    assert events[-1]["detection"] is None
    assert "one" in events[-1]["reaper"]["alignments"]


def test_reaper_tempo_outside_supported_range_requires_user_input(tmp_path):
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    source = {
        "media_id": "one", "path": str(tmp_path / "source.wav"),
        "media_type": "audio",
    }
    (tmp_path / "session.rpp").write_text(
        "<REAPER_PROJECT\n TEMPO 300 4 4\n>\n", encoding="utf-8"
    )
    events = []
    gui._emit = events.append
    gui._ingest_sources = lambda *_args: ([source], [])
    gui._analyze_sources(tmp_path, "auto", None, 12)
    assert events[-1]["detection"]["bpm"] is None
    assert events[-1]["reaper"]["markers"][0]["bpm"] == 300


def test_selected_reaper_marker_aligns_each_source_with_item_offset():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.pending_reaper = {
        "markers": [{"bpm": 120.0, "position": 4.0}],
        "alignments": {
            "one": {"position": 3.1, "offset": 0.2, "rate": 2.0},
        },
    }
    gui.reaper_marker_entry = type("Marker", (), {"current": lambda self: 0})()
    gui.segment_editor = type(
        "Editor", (), {"set_sources": lambda self, sources, bpm: None}
    )()
    gui.notebook = type(
        "Notebook", (), {"tab": lambda *args, **kwargs: None,
                         "select": lambda *args: None}
    )()
    gui.edit_tab = object()
    gui.media_type_var = FakeVariable()
    gui._start_worker = lambda *args: None
    gui._prepare_editor(
        [{"media_id": "one"}, {"media_id": "unmatched"}], "audio", 120.0, None
    )

    source, unmatched = gui.editor_sources
    assert source["snap_origin_seconds"] == pytest.approx(2.0)
    assert source["snap_beat_seconds"] == pytest.approx(1.0)
    assert "Not in REAPER" in unmatched["grid_note"]
    gui._prepare_editor([{"media_id": "one"}], "audio", 100.0, None)
    assert gui.editor_sources[0]["snap_origin_seconds"] == pytest.approx(-6.0)


def test_gui_allows_choosing_reaper_marker_before_opening_editor(tmp_path):
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable")
    root.withdraw()
    try:
        gui = MediaPlanGUI(root)
        gui._start_worker = lambda *args: None
        gui.path_var.set(str(tmp_path))
        source = {
            "media_id": "one", "path": str(tmp_path / "source.wav"),
            "media_type": "audio", "duration_seconds": 20,
        }
        gui._handle_event({
            "kind": "bpm_confirmation", "sources": [source],
            "manual_bpm": None, "detection": {"source": "reaper", "bpm": None},
            "source_directory": str(tmp_path.resolve()), "media_type": "audio",
            "reaper": {
                "path": str(tmp_path / "project.rpp"),
                "markers": [
                    {"bpm": 120.0, "position": 0.0},
                    {"bpm": 90.0, "position": 10.0},
                ],
                "alignments": {
                    "one": {"position": 3.0, "offset": 0.2, "rate": 1.0},
                },
            },
        })
        assert gui.bpm_var.get() == ""
        assert str(gui.notebook.tab(gui.edit_tab, "state")) == "disabled"
        assert len(gui.reaper_marker_entry["values"]) == 2
        gui.reaper_marker_entry.current(1)
        gui._select_reaper_marker()
        assert gui.bpm_var.get() == "90"
        gui.bpm_var.set("100")
        assert gui.reaper_marker_entry.current() == -1
        assert "project time zero" in gui.bpm_note_var.get()
        gui.reaper_marker_entry.current(1)
        gui._select_reaper_marker()
        gui._confirm_bpm()
        assert str(gui.notebook.tab(gui.edit_tab, "state")) == "normal"
        assert gui.segment_editor.sources["one"]["snap_origin_seconds"] == pytest.approx(7.2)
        assert gui.segment_editor.sources["one"]["snap_beat_seconds"] == pytest.approx(2 / 3)
        gui.path_var.set(str(tmp_path / "another-folder"))
        assert gui.pending_reaper is None
        assert str(gui.reaper_marker_entry["state"]) == "disabled"
    finally:
        root.destroy()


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
    for row in events[-1]["rows"]:
        row_numbers = row["label"].split("; ")
        assert len(row_numbers) == 2
        assert all(number in {str(n) for n in range(1, 8)} for number in row_numbers)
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
        last_work_seconds = 3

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
    assert events[1]["kind"] == "sequence_preview_ready"
    assert events[1]["path"] == "proxy.m4a"
    assert events[1]["candidate_id"] == "candidate-1"
    assert events[1]["media_type"] == "audio"
    assert events[1]["work_seconds"] == 3
    assert events[1]["render_seconds"] >= 0


def test_finished_winner_remains_available_through_finish():
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.busy = True
    gui.progress = FakeProgress()
    gui.table = FakeTable(())
    gui.status_var = FakeVariable()
    gui.analyze_button = FakeButton()
    gui.confirm_button = FakeButton()
    gui.finish_button = FakeButton()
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
    assert gui.finish_button.state == "normal"
    assert gui._winning_candidate_ids() == ["candidate-final"]


def test_finish_as_collection_opens_the_terminal_winner(monkeypatch):
    import bibd_media.gui as gui_module

    class FakeCatalog:
        def __init__(self, _database):
            pass

        def get_beat_grid_plan(self, _plan_id):
            return {"segments": [{"segment_id": "one"}, {"segment_id": "two"}]}

    monkeypatch.setattr(gui_module, "Catalog", FakeCatalog)
    monkeypatch.setattr(
        gui_module, "summarize_candidate_segments",
        lambda *_args: {"winner": [{"segment_id": "two"}, {"segment_id": "one"}]},
    )
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.database = "catalog.sqlite"
    gui.plan_id = "plan"
    gui.final_candidate_id = "winner"
    gui.candidates = {
        "winner": {"candidate_id": "winner", "ordered_clip_ids": ["one", "two"]}
    }
    gui.status_var = FakeVariable()
    gui._update_refinement_controls = lambda: None
    opened = []
    gui._open_sequence_preview = lambda *args: opened.append(args)
    destroyed = []
    dialog = type("Dialog", (), {"destroy": lambda self: destroyed.append(True)})()

    gui._finish_as_collection(dialog)

    assert destroyed == [True]
    assert opened[0][2] == [{"candidate_id": "winner", "label": "2 - 1"}]
    assert "1 distinct good sequence(s)" in opened[0][1]
    assert "Low RAM" in opened[0][1]
    assert gui.workflow_finished and gui.collection_finalized


@pytest.mark.parametrize("video_output", [False, True])
def test_sequence_preview_ready_starts_embedded_playback(video_output):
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
        "video_output": video_output,
        "status_var": status_var,
        "play_button": play_button,
    }
    played = []
    gui._play_path = lambda *args, **kwargs: played.append((args, kwargs))
    gui._update_refinement_controls = lambda: None
    gui._update_bpm_controls = lambda: None
    gui._schedule_wait_estimates = lambda: None

    gui._handle_event({
        "kind": "sequence_preview_ready",
        "path": "final-preview.mp4",
        "candidate_id": "candidate-final",
    })

    assert played == [((
        "final-preview.mp4",
        surface,
        status_var,
        "Cannot play sequence preview",
    ), {"video_output": video_output})]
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
    gui._schedule_wait_estimates = lambda: None

    gui._handle_event({
        "kind": "candidate_ready",
        "candidate_id": "candidate-1",
        "path": "candidate.m4a",
    })

    assert played == [True]
    assert gui.active_rendered == "candidate.m4a"
    assert gui.play_current_button.state == "normal"
    assert gui.analyze_button.state == "normal"


def test_audio_player_is_created_without_a_video_window(monkeypatch):
    import sys
    from types import SimpleNamespace

    player = FakePlayer()
    instance = SimpleNamespace(media_player_new=lambda: player)
    vlc = SimpleNamespace(Instance=lambda *_args: instance, VLCException=RuntimeError)
    monkeypatch.setitem(sys.modules, "vlc", vlc)
    gui = MediaPlanGUI.__new__(MediaPlanGUI)
    gui.vlc_player = None
    gui.vlc_instance = None
    gui.vlc_surface = None
    gui.vlc_video_output = None
    owner = object()

    assert gui._ensure_vlc_player(owner, video_output=False) is player
    assert gui.vlc_surface is owner
    assert gui.vlc_video_output is False
    assert gui._ensure_vlc_player(owner, video_output=False) is player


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
