"""Beat-grid planning and individual sequence-review GUI."""

import json
import math
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from bibd_media.catalog import Catalog
from bibd_media.collection_export import high_quality_work_seconds, save_sequence
from bibd_media.config import load_config, nested
from bibd_media.ffmpeg import missing_ffmpeg_tools, probe_media, subprocess_creation_flags
from bibd_media.memory import free_ram_mb, minimum_free_ram_mb_for_media_type
from bibd_media.media_preview import audio_waveform, video_thumbnails
from bibd_media.planning import (
    create_selected_segment_design,
    create_sequence_refinement_design,
    selected_design_parameters,
    supported_block_sizes,
    summarize_candidate_segments,
)
from bibd_media.reaper import read_reaper_project
from bibd_media.segments import MAX_BPM, MIN_BPM, segment_duration_seconds
from bibd_media.soundtrack import mux_soundtrack
from bibd_media.tempo import detect_bpm_from_first_sources
from bibd_media.virtual_render import VirtualSegmentRenderer

try:
    import tkinter as tk
    from tkinter import filedialog, ttk
    from bibd_media import dialogs as messagebox
    from bibd_media.dialogs import APP_TITLE
    from bibd_media.segment_editor import SegmentEditor
    from bibd_media.soundtrack_controls import SoundtrackControls
    from bibd_media.visual_theme import (
        BACKGROUND, FIELD, GOLD, TEXT, apply_theme, header_art, wrap_to_width,
    )
except ImportError:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None
    SegmentEditor = None

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs" / "example.yaml"
CANDIDATE_PAGE_SIZE = 100


class GuiRunError(RuntimeError):
    """Raised when a planning or rendering stage cannot be completed."""


def _resolve_project_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _time_label(seconds):
    total_seconds = max(0, int(round(float(seconds))))
    minutes, remainder = divmod(total_seconds, 60)
    return "{:02d}:{:02d}".format(minutes, remainder)


def _segment_time_label(seconds):
    centiseconds = max(0, round(float(seconds) * 100))
    minutes, remainder = divmod(centiseconds, 6000)
    whole, fraction = divmod(remainder, 100)
    suffix = ".{:02d}".format(fraction) if fraction else ""
    return "{:02d}:{:02d}{}".format(minutes, whole, suffix)


def _elapsed_label(seconds):
    elapsed = max(0, int(seconds))
    return "{}m {:02d}s".format(elapsed // 60, elapsed % 60)


def _maximize_window(window):
    if sys.platform == "win32":
        window.state("zoomed")
    else:
        window.geometry(
            "{}x{}+0+0".format(window.winfo_screenwidth(), window.winfo_screenheight())
        )


def _wait_label(work_seconds, seconds_per_work_second):
    if work_seconds <= 0:
        return "Cached"
    uncalibrated = seconds_per_work_second is None
    rate = 1.0 if uncalibrated else seconds_per_work_second
    seconds = max(1, math.ceil(work_seconds * rate))
    if seconds >= 3600:
        value = "{}h{:02d}m".format(seconds // 3600, (seconds % 3600) // 60)
    elif seconds >= 60:
        value = "{}m{:02d}s".format(seconds // 60, seconds % 60)
    else:
        value = "{}s".format(seconds)
    return "~{}{}".format(value, "*" if uncalibrated else "")


def _candidate_page(rows, page_index, page_size=CANDIDATE_PAGE_SIZE):
    if page_size < 1:
        raise ValueError("page_size must be positive")
    page_count = max(1, (len(rows) + page_size - 1) // page_size)
    if not 0 <= page_index < page_count:
        raise ValueError("page_index is outside the available pages")
    start = page_index * page_size
    end = min(start + page_size, len(rows))
    return rows[start:end], page_count, start, end


def _ordering_for(source_count, block_size):
    if source_count >= 10:
        return "fixed"
    return "all_permutations" if block_size <= 4 else "cyclic"


def _sequence_label(segments, source_aliases):
    return "; ".join(
        "{} — {}–{}".format(
            source_aliases[segment["media_id"]],
            _segment_time_label(segment["start_seconds"]),
            _segment_time_label(
                segment["start_seconds"] + segment["duration_seconds"]
            ),
        )
        for segment in segments
    )


def _source_numbers(plan_details):
    return {
        source["media_id"]: "{:02d}".format(index)
        for index, source in enumerate(plan_details["sources"], start=1)
    }


def _source_inventory_lines(plan_details):
    numbers = _source_numbers(plan_details)
    return [
        "Source {} - {}: {} segment(s) selected".format(
            numbers[source["media_id"]],
            Path(source["path"]).name,
            len(source["selected_ordinals"]),
        )
        for source in plan_details["sources"]
        if source["selected_ordinals"]
    ]


def _initial_segment_numbers(plan_details):
    return {
        segment["segment_id"]: str(index)
        for index, segment in enumerate(plan_details["segments"], start=1)
    }


def _initial_segment_key(plan_details):
    return "\n".join(
        "{}: {} | start {:.6f}s | end {:.6f}s | duration {:.6f}s".format(
            index, segment["path"], segment["start_seconds"],
            segment["start_seconds"] + segment["duration_seconds"],
            segment["duration_seconds"],
        )
        for index, segment in enumerate(plan_details["segments"], start=1)
    )


def _candidate_rows(catalog, design_id, plan_details):
    candidates = catalog.list_candidate_review_rows(design_id)
    descriptions = summarize_candidate_segments(catalog, candidates)
    segment_numbers = _initial_segment_numbers(plan_details)
    rows = []
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        rows.append({
            "candidate_id": candidate_id,
            "label": "; ".join(
                segment_numbers[segment["segment_id"]]
                for segment in descriptions[candidate_id]
            ),
            "segments": [
                {
                    "segment_id": segment["segment_id"],
                    "duration_seconds": segment["duration_seconds"],
                }
                for segment in descriptions[candidate_id]
            ],
            "outcome": candidate["outcome"],
        })
    return candidates, rows


def _candidate_label(catalog, candidate, plan_details):
    description = summarize_candidate_segments(catalog, [candidate])[
        candidate["candidate_id"]
    ]
    source_aliases = _source_numbers(plan_details)
    return _sequence_label(description, source_aliases)


class MediaPlanGUI:
    def __init__(self, root):
        if tk is None:
            raise RuntimeError(
                "Tkinter is unavailable; install a Python build with Tk support"
            )
        self.root = root
        self.config = load_config(str(CONFIG_PATH))
        self.database = _resolve_project_path(
            nested(self.config, "project", "catalog", default="data/catalog.sqlite")
        )
        self.proxy_folder = _resolve_project_path(
            nested(self.config, "project", "proxies", default="data/proxies")
        )
        self.events = queue.Queue()
        self.worker = None
        self.busy = False
        self.closing = False
        self.operation_started_at = None
        self.current_stage = ""
        self.current_progress_detail = ""
        self.render_seconds_per_work_second = {}
        self.estimate_generation = 0
        self.pending_sources = None
        self.pending_detection = None
        self.pending_reaper = None
        self.pending_source_directory = None
        self.pending_media_type = None
        self.editor_sources = []
        self.editor_detection = None
        self.editor_bpm = None
        self.confirmed_selections = []
        self.plan_id = None
        self.design_id = None
        self.candidates = {}
        self.rows = {}
        self.candidate_rows = []
        self.candidate_page_index = 0
        self.level = 1
        self.terminal_level = False
        self.workflow_finished = False
        self.collection_finalized = False
        self.final_candidate_id = None
        self.initial_segment_key = ""
        self.active_candidate_id = None
        self.active_rendered = None
        self.active_soundtrack_path = None
        self.soundtrack_preview_dir = None
        self.soundtrack_revision = 0
        self.soundtrack_restart = None
        self.sequence_preview_context = None
        self.vlc_module = None
        self.vlc_instance = None
        self.vlc_player = None
        self.vlc_surface = None
        self.vlc_video_output = None
        self.review_playback_paused = False

        self.path_var = tk.StringVar()
        self.media_type_var = tk.StringVar(value="auto")
        self.bpm_var = tk.StringVar()
        self.reaper_marker_var = tk.StringVar()
        self.ordering_var = tk.StringVar(value="fixed")
        self.block_size_var = tk.StringVar(value="2")
        self.status_var = tk.StringVar(value="Choose a project folder.")
        self.bpm_note_var = tk.StringVar(
            value=(
                "Enter and confirm a BPM, or scan the folder to detect one "
                "and prepare the segment editor."
            )
        )
        self.player_status_var = tk.StringVar(
            value="Select a sequence row to render and preview it."
        )
        self._build_window()
        self.path_var.trace_add("write", self._update_bpm_controls)
        self.bpm_var.trace_add("write", self._update_bpm_controls)
        self.block_size_var.trace_add("write", self._update_design_controls)
        self.media_type_var.trace_add("write", self._update_review_media_layout)
        self._update_bpm_controls()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_events)

    def _build_window(self):
        self.root.title(APP_TITLE)
        self.root.geometry("1060x760")
        self.root.minsize(820, 620)
        apply_theme(self.root)
        main = ttk.Frame(self.root, padding=14)
        main.pack(fill="both", expand=True)

        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 7))
        header_art(header).pack(side="right")
        heading = ttk.Frame(header)
        heading.pack(side="left", fill="both", expand=True)
        ttk.Label(
            heading, text=APP_TITLE, style="Heading.TLabel",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            heading,
            text=(
                "Plan the design, preview each sequence, mark good ones, "
                "then refine by joining the retained sequences."
            ),
            style="Subheading.TLabel", wraplength=490,
        ).pack(anchor="w", pady=(3, 0))

        self.notebook = ttk.Notebook(main)
        self.plan_tab = ttk.Frame(self.notebook, padding=6)
        self.edit_tab = ttk.Frame(self.notebook, padding=6)
        self.review_tab = ttk.Frame(self.notebook, padding=6)
        self.details_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.plan_tab, text="1. Plan")
        self.notebook.add(self.edit_tab, text="2. Edit")
        self.notebook.add(self.review_tab, text="3. Review")
        self.notebook.add(self.details_tab, text="4. Details")
        self.notebook.tab(self.edit_tab, state="disabled")
        self.notebook.tab(self.review_tab, state="disabled")
        self.notebook.pack(fill="both", expand=True)

        inputs = ttk.Frame(self.plan_tab)
        inputs.pack(fill="x")

        introduction = ttk.Label(
            inputs,
            text=(
                "Hi! Welcome to B.I.M.B.O.! The media palette tool for sonic "
                "and visual artists. B.I.M.B.O. stands for Balanced Incomplete "
                "Media Block Oberver and is not a slur against women. "
                "Fight the power! Enjoy!"
            ),
            justify="left",
        )
        introduction.pack(fill="x", pady=(0, 8))
        wrap_to_width(introduction)

        source = ttk.LabelFrame(inputs, text="Project sources", padding=8)
        source.pack(fill="x")
        ttk.Label(source, text="Folder").grid(row=0, column=0, sticky="w")
        self.path_entry = ttk.Entry(source, textvariable=self.path_var)
        self.path_entry.grid(row=1, column=0, sticky="ew", padx=(0, 7))
        self.browse_button = ttk.Button(
            source, text="Browse…", command=self._browse
        )
        self.browse_button.grid(row=1, column=1, sticky="ew")
        source.columnconfigure(0, weight=1)

        settings = ttk.LabelFrame(
            inputs, text="Project BPM", padding=8
        )
        settings.pack(fill="x", pady=(8, 0))
        ttk.Label(settings, text="Project BPM (blank = detect)").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Entry(settings, textvariable=self.bpm_var, width=12).grid(
            row=1, column=0, sticky="w", padx=(0, 12)
        )
        self.analyze_button = ttk.Button(
            settings, text="Scan folder / detect BPM",
            command=self._start_analysis,
        )
        self.analyze_button.grid(row=1, column=1, sticky="ew")
        self.confirm_button = ttk.Button(
            settings,
            text="Confirm BPM and edit segments",
            command=self._confirm_bpm,
            state="disabled",
        )
        self.confirm_button.grid(row=1, column=2, padx=(8, 0), sticky="ew")
        ttk.Label(settings, text="REAPER tempo marker").grid(
            row=2, column=0, sticky="w", pady=(6, 0)
        )
        self.reaper_marker_entry = ttk.Combobox(
            settings, textvariable=self.reaper_marker_var, state="disabled",
            width=35,
        )
        self.reaper_marker_entry.grid(
            row=2, column=1, columnspan=2, sticky="ew", pady=(6, 0)
        )
        self.reaper_marker_entry.bind("<<ComboboxSelected>>", self._select_reaper_marker)

        bpm_disclaimer = ttk.Label(
            inputs,
            text=(
                "BPM detection is under construction and is not typically "
                "accurate. Verify the result or enter a BPM manually."
            ),
        )
        bpm_disclaimer.pack(anchor="w", fill="x", pady=(6, 0))
        wrap_to_width(bpm_disclaimer)
        bpm_note = ttk.Label(
            inputs, textvariable=self.bpm_note_var, wraplength=1000
        )
        bpm_note.pack(anchor="w", fill="x", pady=(6, 0))
        wrap_to_width(bpm_note)
        self.status_label = ttk.Label(
            main, textvariable=self.status_var, wraplength=1000
        )
        self.status_label.pack(anchor="w", fill="x", pady=(5, 2))
        wrap_to_width(self.status_label)
        self.progress = ttk.Progressbar(
            main, mode="indeterminate", maximum=100
        )
        self.progress.pack(fill="x", pady=(0, 7))

        self.confirm_segments_button = ttk.Button(
            self.edit_tab, text="Confirm selected segments",
            command=self._confirm_segments,
        )
        self.confirm_segments_button.pack(anchor="e", pady=(0, 5))
        self.segment_editor = SegmentEditor(
            self.edit_tab, on_changed=self._segments_changed,
            on_preview=self._preview_editor_segment,
        )
        self.segment_editor.pack(fill="both", expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")

        review_settings = ttk.LabelFrame(
            self.review_tab, text="Parameters, playback and review", padding=6
        )
        review_settings.pack(fill="x", pady=(0, 5))
        self.review_parameters_var = tk.StringVar(value="No segments selected.")
        parameter_controls = ttk.Frame(review_settings)
        parameter_controls.pack(fill="x")
        ttk.Label(parameter_controls, text="k (2–5)").pack(side="left")
        self.block_size_entry = ttk.Entry(
            parameter_controls, textvariable=self.block_size_var, width=4
        )
        self.block_size_entry.pack(side="left", padx=6)
        self.block_size_entry.bind("<Return>", self._confirm_review_parameters)
        self.build_review_button = ttk.Button(
            parameter_controls, text="Confirm parameters",
            command=self._confirm_review_parameters, state="disabled",
        )
        self.build_review_button.pack(side="left", padx=(0, 5))
        ttk.Label(
            review_settings, textvariable=self.review_parameters_var,
            wraplength=650,
        ).pack(anchor="w", fill="x", pady=(4, 0))

        ttk.Label(
            self.details_tab,
            text="Plan and design details",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w", pady=(0, 6))
        preview_body = ttk.Frame(self.details_tab)
        preview_body.pack(fill="both", expand=True)
        preview_body.rowconfigure(0, weight=1)
        preview_body.columnconfigure(0, weight=1)
        self.design_preview = tk.Text(
            preview_body,
            wrap="word",
            height=12,
            state="disabled",
            padx=8,
            pady=8,
            background=FIELD,
            foreground=TEXT,
            insertbackground=TEXT,
            highlightbackground=BACKGROUND,
        )
        self.design_preview.grid(row=0, column=0, sticky="nsew")
        preview_scrollbar = ttk.Scrollbar(
            preview_body,
            orient="vertical",
            command=self.design_preview.yview,
        )
        preview_scrollbar.grid(row=0, column=1, sticky="ns")
        self.design_preview.configure(yscrollcommand=preview_scrollbar.set)
        self.design_preview.tag_configure(
            "section",
            font=("Segoe UI", 10, "bold"),
            foreground=GOLD,
            spacing1=8,
            spacing3=3,
        )
        self.design_preview.tag_configure(
            "body", font=("Segoe UI", 9), spacing3=8
        )
        self._set_design_preview([("Design not created", "Confirm the selected segments.")])

        review_help = ttk.Label(
            review_settings,
            text=(
                "▶ Play / resume     ❚❚ Pause     ■ Stop. Click a Decision "
                "cell to keep or unmark a sequence (or select a row and press "
                "Space); see 4. Details for the initial segment number key."
            ),
            justify="left",
        )
        review_help.pack(anchor="w", fill="x", pady=(0, 4))
        wrap_to_width(review_help)
        controls = parameter_controls
        self.audio_review_status = ttk.Label(
            review_settings, textvariable=self.player_status_var
        )
        wrap_to_width(self.audio_review_status)
        self.review_controls = controls
        ttk.Style(self.root).configure(
            "Icon.TButton", font=("Segoe UI Symbol", 12), padding=(5, 3)
        )
        self.play_current_button = ttk.Button(
            controls, text="▶", command=self._play_current,
            style="Icon.TButton", width=3, state="disabled",
        )
        self.play_current_button.pack(side="left")
        self.pause_button = ttk.Button(
            controls, text="❚❚", command=self._pause_playback,
            style="Icon.TButton", width=3, state="disabled",
        )
        self.pause_button.pack(side="left", padx=(5, 0))
        self.stop_button = ttk.Button(
            controls, text="■", command=self._stop_playback,
            style="Icon.TButton", width=3, state="disabled",
        )
        self.stop_button.pack(side="left", padx=(5, 0))
        self.refine_button = ttk.Button(
            controls, text="Iterate",
            command=self._confirm_review_parameters,
            state="disabled",
        )
        self.refine_button.pack(side="left", padx=(5, 0))
        self.finish_button = ttk.Button(
            controls,
            text="Finish / exit options",
            command=self._show_finish_options,
            state="disabled",
        )
        self.finish_button.pack(side="left", padx=(5, 0))
        self.previous_page_button = ttk.Button(
            controls, text="Previous",
            command=lambda: self._change_candidate_page(-1),
            state="disabled",
        )
        self.previous_page_button.pack(side="left", padx=(5, 0))
        self.next_page_button = ttk.Button(
            controls, text="Next",
            command=lambda: self._change_candidate_page(1),
            state="disabled",
        )
        self.next_page_button.pack(side="left", padx=(5, 0))

        self.soundtrack_controls = SoundtrackControls(
            self.review_tab, self._choose_soundtrack, self._clear_soundtrack,
            self._soundtrack_changed,
        )
        self.review_split = tk.PanedWindow(
            self.review_tab, orient="horizontal", sashwidth=7,
            sashrelief="raised", background=BACKGROUND,
        )
        self.review_split.pack(fill="both", expand=True)
        reviews = ttk.LabelFrame(
            self.review_split, text="Sequence candidates", padding=7
        )
        player = ttk.LabelFrame(
            self.review_split, text="In-window media preview", padding=8
        )
        self.review_player_pane = player
        self.review_split.add(reviews, minsize=250)
        self.review_split.add(player, minsize=250)
        pager = ttk.Frame(reviews)
        pager.pack(fill="x", pady=(0, 5))
        self.page_label = ttk.Label(pager, text="No sequences", wraplength=200)
        self.page_label.pack(anchor="w", fill="x", pady=(3, 0))
        self.estimate_note_var = tk.StringVar(
            value=(
                "Wait estimates are approximate; * assumes 1x speed. "
                "Low RAM may slow or freeze the computer."
            )
        )
        estimate_note = ttk.Label(
            pager, textvariable=self.estimate_note_var, justify="left"
        )
        estimate_note.pack(anchor="w", fill="x", pady=(3, 0))
        wrap_to_width(estimate_note)

        self.player_status_label = ttk.Label(
            player,
            textvariable=self.player_status_var,
            wraplength=340,
            justify="left",
        )
        self.player_status_label.pack(fill="x", anchor="w", pady=(0, 6))
        wrap_to_width(self.player_status_label)
        self.player_surface = tk.Frame(
            player, background="black", height=260
        )
        self.player_surface.pack(fill="both", expand=True, pady=(0, 7))
        self.player_surface.pack_propagate(False)

        table_frame = ttk.Frame(reviews)
        table_frame.pack(fill="both", expand=True)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(
            table_frame,
            columns=("sequence", "result", "wait"),
            show="headings",
            selectmode="browse",
            height=15,
        )
        self.table.heading("wait", text="Est. wait")
        self.table.heading("sequence", text="Sequence (initial segment numbers)")
        self.table.heading("result", text="Decision")
        self.table.column("wait", width=110, stretch=False, anchor="center")
        self.table.column("sequence", width=260, minwidth=100)
        self.table.column("result", width=80, stretch=False, anchor="center")
        self.table.grid(row=0, column=0, sticky="nsew")
        table_y_scroll = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.table.yview
        )
        table_y_scroll.grid(row=0, column=1, sticky="ns")
        table_x_scroll = ttk.Scrollbar(
            table_frame, orient="horizontal", command=self.table.xview
        )
        table_x_scroll.grid(row=1, column=0, sticky="ew")
        self.table.configure(
            yscrollcommand=table_y_scroll.set,
            xscrollcommand=table_x_scroll.set,
        )
        self.table.bind("<<TreeviewSelect>>", self._candidate_selected)
        self.table.bind("<Button-1>", self._review_table_click)
        self.table.bind("<space>", self._review_table_space)

    def _update_review_media_layout(self, *_args):
        panes = tuple(map(str, self.review_split.panes()))
        player_visible = str(self.review_player_pane) in panes
        if self.media_type_var.get() == "audio":
            self.soundtrack_controls.pack_forget()
            if player_visible:
                self.review_split.forget(self.review_player_pane)
            self.audio_review_status.pack(
                before=self.review_controls, fill="x", pady=(0, 5)
            )
        else:
            self.audio_review_status.pack_forget()
            if self.media_type_var.get() == "video":
                self.soundtrack_controls.pack(
                    before=self.review_split, fill="x", pady=(0, 5)
                )
            else:
                self.soundtrack_controls.pack_forget()
            if not player_visible:
                self.review_split.add(self.review_player_pane, minsize=250)

    def _set_design_preview(self, sections):
        self.design_preview.configure(state="normal")
        self.design_preview.delete("1.0", "end")
        for heading, paragraph in sections:
            self.design_preview.insert("end", heading + "\n", "section")
            self.design_preview.insert("end", paragraph + "\n\n", "body")
        if getattr(self, "initial_segment_key", ""):
            self.design_preview.insert("end", "Initial segment key\n", "section")
            self.design_preview.insert(
                "end", self.initial_segment_key + "\n\n", "body"
            )
        self.design_preview.configure(state="disabled")

    def _update_bpm_controls(self, *_args):
        if not hasattr(self, "confirm_button"):
            return
        raw_directory = self.path_var.get().strip()
        directory = Path(raw_directory).expanduser()
        if (
            getattr(self, "pending_reaper", None) is not None
            and getattr(self, "pending_source_directory", None)
            != (str(directory.resolve()) if raw_directory else None)
        ):
            self.pending_reaper = None
            self.pending_sources = None
            self.pending_detection = None
            self.pending_source_directory = None
            self.pending_media_type = None
            self.reaper_marker_var.set("")
            self.reaper_marker_entry.configure(values=(), state="disabled")
            self.bpm_note_var.set(
                "Folder changed. Scan it to load its REAPER metadata."
            )
        reaper = getattr(self, "pending_reaper", None)
        if reaper is not None:
            index = self.reaper_marker_entry.current()
            if index >= 0:
                try:
                    bpm = float(self.bpm_var.get().strip())
                except ValueError:
                    bpm = None
                if bpm is None or not math.isclose(
                    bpm, reaper["markers"][index]["bpm"], rel_tol=1e-12
                ):
                    self.reaper_marker_var.set("")
                    self.bpm_note_var.set(
                        "Manual BPM uses project time zero as the grid anchor."
                    )
        can_confirm = bool(
            raw_directory and self.bpm_var.get().strip()
            and directory.is_dir()
            and not self.busy
            and not self.closing
        )
        self.confirm_button.configure(
            state="normal" if can_confirm else "disabled"
        )

    def _browse(self):
        selected = filedialog.askdirectory(
            title=APP_TITLE,
            initialdir=self.path_var.get() or str(PROJECT_ROOT),
        )
        if selected:
            self.path_var.set(selected)

    def _choose_soundtrack(self):
        if self.busy:
            return
        selected = filedialog.askopenfilename(
            parent=self.root, title=APP_TITLE,
            filetypes=[("Audio files", "*.wav *.mp3 *.m4a *.aac *.flac *.ogg *.opus *.aiff *.aif"),
                       ("All files", "*.*")],
        )
        if selected:
            self._start_worker(self._load_soundtrack, selected)

    def _load_soundtrack(self, path):
        try:
            self._emit({"kind": "stage", "text": "Preparing reference audio waveform"})
            metadata = probe_media(path)
            if metadata["media_type"] != "audio":
                raise ValueError("Choose an audio file without a video stream.")
            waveform = audio_waveform(metadata["path"], metadata["duration_seconds"])
            self._emit({
                "kind": "soundtrack_ready",
                "reference": {
                    "path": metadata["path"],
                    "duration": metadata["duration_seconds"],
                    "size_bytes": metadata["size_bytes"],
                    "modified_ns": metadata["modified_ns"],
                },
                "waveform": waveform,
            })
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _clear_soundtrack(self):
        if self.busy:
            return
        self.soundtrack_controls.clear()
        if self.plan_id:
            self._schedule_wait_estimates()
        self._soundtrack_changed()

    def _soundtrack_changed(self):
        self.soundtrack_revision += 1
        if self.soundtrack_restart is not None:
            self.root.after_cancel(self.soundtrack_restart)
        self.soundtrack_restart = self.root.after(300, self._restart_soundtrack_preview)

    def _restart_soundtrack_preview(self):
        if self.soundtrack_restart is not None:
            self.root.after_cancel(self.soundtrack_restart)
        self.soundtrack_restart = None
        if self.closing or not self.plan_id:
            return
        if self.busy:
            self.soundtrack_restart = self.root.after(300, self._restart_soundtrack_preview)
            return
        context = self.sequence_preview_context
        if context is not None:
            if context["table"].selection():
                self._play_selected_sequence(context["table"])
            return
        if not self.table.selection():
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        self._render_selected_candidate()

    def _soundtrack_preview(self, path, soundtrack):
        if self.soundtrack_preview_dir is None:
            self.proxy_folder.mkdir(parents=True, exist_ok=True)
            self.soundtrack_preview_dir = tempfile.TemporaryDirectory(
                prefix=".soundtrack-", dir=self.proxy_folder
            )
        destination = Path(self.soundtrack_preview_dir.name) / (uuid.uuid4().hex + ".mp4")
        return mux_soundtrack(
            path, soundtrack, destination,
            threads=nested(self.config, "render", "ffmpeg_threads", default=2),
            minimum_free_disk_gb=nested(
                self.config, "render", "minimum_free_disk_gb", default=10
            ),
        )

    def _reset_review(self):
        context = self.sequence_preview_context
        if context is not None:
            self._close_sequence_preview(context["window"])
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        self.plan_id = None
        self.design_id = None
        self.candidates = {}
        self.rows = {}
        self.candidate_rows = []
        self.candidate_page_index = 0
        self.level = 1
        self.terminal_level = False
        self.workflow_finished = False
        self.collection_finalized = False
        self.final_candidate_id = None
        self.initial_segment_key = ""
        self._populate_candidate_page()
        self.notebook.tab(self.review_tab, state="disabled")
        self._set_design_preview([
            (
                "Design not created",
                "Confirm selected segments to start a new design.",
            ),
        ])

    def _start_analysis(self):
        if self.busy:
            return
        raw_directory = self.path_var.get().strip()
        directory = Path(raw_directory).expanduser()
        if not raw_directory or not directory.is_dir():
            messagebox.showerror(
                "Choose a folder", "Enter or browse to an existing media folder."
            )
            return
        self.soundtrack_controls.clear()
        self.soundtrack_revision += 1
        self._reset_review()
        self.notebook.tab(self.edit_tab, state="disabled")
        self.editor_sources = []
        self.pending_sources = None
        self.pending_detection = None
        self.pending_reaper = None
        self.pending_source_directory = None
        self.pending_media_type = None
        self._start_worker(
            self._analyze_sources,
            directory.resolve(),
            "auto",
            None,
            12,
        )

    def _confirm_bpm(self):
        if self.busy:
            return
        directory = Path(self.path_var.get()).expanduser()
        if not directory.is_dir():
            messagebox.showerror(
                "Choose a folder",
                "Enter or browse to an existing media folder.",
            )
            return
        try:
            bpm = float(self.bpm_var.get().strip())
            segment_duration_seconds(bpm, 1, 4)
        except (TypeError, ValueError) as error:
            messagebox.showerror("Invalid beat-grid settings", str(error))
            return
        sources_match = bool(
            self.pending_sources
            and self.pending_source_directory
            == str(directory.resolve())
        )
        self._reset_review()
        if sources_match:
            self._prepare_editor(
                self.pending_sources, self.pending_media_type, bpm,
                self.pending_detection,
            )
            return
        self.pending_sources = None
        self.pending_detection = None
        self.pending_reaper = None
        self.pending_source_directory = None
        self.pending_media_type = None
        self.notebook.tab(self.edit_tab, state="disabled")
        self.editor_sources = []
        self._start_worker(self._analyze_sources, directory.resolve(), "auto", bpm, 12)

    def _prepare_editor(self, sources, media_type, bpm, detection):
        reaper = getattr(self, "pending_reaper", None)
        marker_index = self.reaper_marker_entry.current() if reaper else -1
        anchor = 0.0
        if marker_index >= 0:
            marker = reaper["markers"][marker_index]
            if math.isclose(bpm, marker["bpm"], rel_tol=1e-12):
                anchor = marker["position"]
        aligned_sources = []
        for source in sources:
            source = dict(source)
            alignment = (reaper or {}).get("alignments", {}).get(source["media_id"])
            if alignment is not None:
                rate = alignment["rate"]
                source["snap_origin_seconds"] = (
                    alignment["offset"] + (anchor - alignment["position"]) * rate
                )
                source["snap_beat_seconds"] = 60.0 * rate / bpm
                source["grid_note"] = "REAPER item-aligned beat grid"
            elif reaper:
                source["grid_note"] = "Not in REAPER project: grid starts at source zero"
            aligned_sources.append(source)
        self.editor_sources = aligned_sources
        self.editor_detection = detection
        self.editor_bpm = bpm
        self.confirmed_selections = []
        self.media_type_var.set(media_type)
        self.segment_editor.set_sources(aligned_sources, bpm)
        self.notebook.tab(self.edit_tab, state="normal")
        self.notebook.select(self.edit_tab)
        self._start_worker(self._load_editor_previews, sources, media_type)

    def _select_reaper_marker(self, _event=None):
        index = self.reaper_marker_entry.current()
        if self.pending_reaper is None or index < 0:
            return
        marker = self.pending_reaper["markers"][index]
        self.bpm_var.set("{:.15g}".format(marker["bpm"]))
        self.bpm_note_var.set(
            "REAPER marker at {:.3f}s selected. Confirm the BPM to use its "
            "constant beat grid.".format(marker["position"])
        )

    def _load_editor_previews(self, sources, media_type):
        for index, source in enumerate(sources, 1):
            self._emit({
                "kind": "stage",
                "text": "Preparing timeline {}/{}".format(index, len(sources)),
            })
            try:
                preview = (
                    audio_waveform(source["path"], source["duration_seconds"])
                    if media_type == "audio"
                    else video_thumbnails(
                        source["path"], source["duration_seconds"]
                    )
                )
                self._emit({
                    "kind": "editor_preview", "media_id": source["media_id"],
                    "media_type": media_type, "preview": preview,
                })
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                self._emit({
                    "kind": "editor_preview_error", "media_id": source["media_id"],
                    "error": str(error),
                })
        self._emit({"kind": "editor_ready"})

    def _segments_changed(self):
        self.confirmed_selections = []
        self._reset_review()
        self.build_review_button.configure(state="disabled")
        self.review_parameters_var.set("Confirm selected segments to calculate parameters.")

    def _tab_changed(self, _event=None):
        if (
            self.notebook.select() != str(self.edit_tab)
            and self.vlc_surface is self.segment_editor
        ):
            self.segment_editor._stop_preview()

    def _preview_editor_segment(self, source, segment):
        if source is None:
            if self.vlc_surface is self.segment_editor:
                self._release_vlc_player()
                self.segment_editor.playback_status.set("Preview stopped.")
            return
        self._play_path(
            source["path"], self.segment_editor,
            self.segment_editor.playback_status, "Cannot play selected segment",
            media_options=(
                ":no-video",
                ":start-time={:.9f}".format(segment["start_seconds"]),
                ":stop-time={:.9f}".format(segment["end_seconds"]),
            ),
            playing_message="Preview started; playback stops at the segment end.",
            stop_previous=True,
        )

    def _confirm_segments(self):
        if self.busy:
            return
        selections = self.segment_editor.get_selections()
        count = len(selections)
        if count < 3:
            messagebox.showerror(
                "Select more segments", "Select at least three segments for a BIBD."
            )
            return
        self.confirmed_selections = selections
        self._update_design_controls()
        self.notebook.tab(self.review_tab, state="normal")
        self.notebook.select(self.review_tab)

    def _design_context(self):
        if self.plan_id is None:
            return "initial", len(self.confirmed_selections)
        return "next", len(self._winning_candidate_ids())

    def _selected_block_size(self):
        raw = self.block_size_var.get().strip()
        if raw not in ("2", "3", "4", "5"):
            return None
        block_size = int(raw)
        context, count = self._design_context()
        if context == "next" and count == 1:
            return block_size
        if context != "initial" and count == 2:
            return block_size if block_size == 2 else None
        return block_size if block_size in supported_block_sizes(count) else None

    def _update_design_controls(self, *_args):
        if not hasattr(self, "review_parameters_var"):
            return
        context, count = self._design_context()
        block_size = self._selected_block_size()
        available = supported_block_sizes(count)
        if context == "next" and count == 0:
            description = "Mark at least one sequence to build the next level."
        elif context == "next" and count == 1:
            description = "One good sequence: confirm to finish (k is unused)."
        elif context != "initial" and count == 2:
            description = "Two good sequences: k=2 (terminal stage, not a BIBD)."
        elif not available:
            description = "Confirm at least three segments."
        else:
            description = "{} v={}; supported k: {}.".format(
                "Next level:" if context == "next" else "Current level:",
                count, ", ".join(map(str, available)),
            )
            if block_size is not None:
                parameters = selected_design_parameters(count, block_size)
                mode = _ordering_for(len(self.editor_sources), block_size)
                ordering_count = (
                    1 if mode == "fixed"
                    else math.factorial(block_size) if mode == "all_permutations"
                    else block_size
                )
                description += " b={}, r={}, lambda={}; {} candidates ({}).".format(
                    parameters["b"], parameters["r"], parameters["lambda"],
                    parameters["b"] * ordering_count, mode,
                )
        if count and block_size is None:
            description += " Enter a supported integer k."
        self.review_parameters_var.set(description)
        can_build = bool(
            block_size is not None and count and not self.busy
            and not self.closing and not self.workflow_finished
            and not self.collection_finalized
        )
        self.build_review_button.configure(state="normal" if can_build else "disabled")
        if hasattr(self, "refine_button"):
            self.refine_button.configure(
                state="normal" if can_build else "disabled"
            )

    def _confirm_review_parameters(self, _event=None):
        if self._selected_block_size() is not None:
            context, _count = self._design_context()
            if context == "initial":
                self._build_review()
            else:
                self._refine_from_good()
        return "break"

    def _build_review(self):
        block_size = self._selected_block_size()
        if self.busy or not self.confirmed_selections or block_size is None:
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        self._start_worker(
            self._build_selected_plan, list(self.editor_sources),
            self.media_type_var.get(), self.editor_bpm,
            list(self.confirmed_selections), self.editor_detection, block_size,
        )

    def _build_selected_plan(
        self, sources, media_type, bpm, selections, detection, block_size=2
    ):
        try:
            self._emit({"kind": "stage", "text": "Building the selected-segment BIBD"})
            catalog = Catalog(self.database)
            registered = [
                catalog.get_media_file(source["media_id"]) for source in sources
            ]
            mode = _ordering_for(len(sources), block_size)
            plan = create_selected_segment_design(
                catalog, registered, media_type, bpm, selections,
                ordering_mode=mode,
                detected_bpm=(detection or {}).get("bpm"),
                detection_score=(detection or {}).get("score"),
                proxy_path=str(self.proxy_folder), block_size=block_size,
            )
            plan_details = catalog.get_beat_grid_plan(plan["plan_id"])
            candidates, rows = _candidate_rows(catalog, plan["design_id"], plan_details)
            self._emit({
                "kind": "plan_ready", "plan": plan, "plan_details": plan_details,
                "rows": rows, "candidate_count": len(candidates),
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _start_worker(self, target, *args, require_ffmpeg=True):
        if self.busy:
            return
        missing = missing_ffmpeg_tools() if require_ffmpeg else []
        if missing:
            message = (
                "Required command(s) missing from PATH: {}.\n\n"
                "Install a full FFmpeg build, then restart VS Code. On "
                "Windows, use:\n\n"
                "winget install --id Gyan.FFmpeg.Shared --exact\n\n"
                "Verify `ffmpeg -version` and `ffprobe -version` in a new "
                "PowerShell window."
            ).format(", ".join(missing))
            self.status_var.set("FFmpeg and ffprobe are required.")
            messagebox.showerror("FFmpeg is not available", message)
            return
        self.busy = True
        if hasattr(self, "soundtrack_controls"):
            self.soundtrack_controls.browse_button.configure(state="disabled")
            self.soundtrack_controls.clear_button.configure(state="disabled")
        self.operation_started_at = time.monotonic()
        self.current_stage = "Starting operation"
        self.current_progress_detail = ""
        self.analyze_button.configure(state="disabled")
        self.confirm_button.configure(state="disabled")
        if hasattr(self, "confirm_segments_button"):
            self.confirm_segments_button.configure(state="disabled")
        if hasattr(self, "build_review_button"):
            self.build_review_button.configure(state="disabled")
        self.refine_button.configure(state="disabled")
        self.finish_button.configure(state="disabled")
        if self.plan_id is not None:
            self.table.state(["disabled"])
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self.worker = threading.Thread(
            target=target, args=args, daemon=True
        )
        self.worker.start()

    def _run_cli(self, arguments):
        command = [
            sys.executable,
            "-m",
            "bibd_media.cli",
            "--config",
            str(CONFIG_PATH),
        ] + list(arguments)
        completed = subprocess.run(
            command,
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            shell=False,
            creationflags=subprocess_creation_flags(),
        )
        if completed.returncode:
            raise GuiRunError(
                completed.stderr.strip()
                or completed.stdout.strip()
                or "CLI command failed"
            )
        try:
            return json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            raise GuiRunError(
                "CLI returned invalid JSON: {}".format(error)
            ) from error

    def _ingest_sources(self, directory, media_type):
        result = self._run_cli([
            "ingest",
            "--database",
            str(self.database),
            "--media-type",
            media_type,
            str(directory),
        ])
        sources = result["ingested"]
        if not sources:
            raise GuiRunError("No supported source files were found.")
        types = {source["media_type"] for source in sources}
        if len(types) != 1:
            raise GuiRunError(
                "The folder contains both audio and video files. "
                "Use one media type per project."
            )
        return sources, result.get("skipped", [])

    def _analyze_sources(
        self, directory, media_type, manual_bpm, analysis_seconds
    ):
        try:
            self._emit({"kind": "stage", "text": "Probing source files"})
            sources, skipped = self._ingest_sources(
                directory, media_type
            )
            media_type = sources[0]["media_type"]
            reaper = read_reaper_project(directory, sources)
            detection = None
            if manual_bpm is None:
                if reaper:
                    tempos = {marker["bpm"] for marker in reaper["markers"]}
                    bpm = next(iter(tempos)) if len(tempos) == 1 else None
                    detection = {
                        "source": "reaper",
                        "bpm": bpm if bpm is not None and MIN_BPM <= bpm <= MAX_BPM
                        else None,
                    }
                else:
                    self._emit({
                        "kind": "stage",
                        "text": (
                            "Estimating BPM from up to 20 files "
                            "({} seconds each)".format(analysis_seconds)
                        ),
                    })
                    detection = detect_bpm_from_first_sources(
                        sources, maximum_sources=20,
                        analysis_seconds=analysis_seconds,
                    )
            self._emit({
                "kind": "bpm_confirmation",
                "sources": sources,
                "manual_bpm": manual_bpm,
                "detection": detection,
                "reaper": reaper,
                "skipped": skipped,
                "source_directory": str(Path(directory).resolve()),
                "media_type": media_type,
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _build_next_level(
        self, plan_id, parent_design_id, winner_ids, ordering_mode, level,
        block_size=2,
    ):
        try:
            self._emit({
                "kind": "stage",
                "text": "Building level {} from good sequences".format(level),
            })
            catalog = Catalog(self.database)
            result = create_sequence_refinement_design(
                catalog,
                plan_id,
                parent_design_id,
                winner_ids,
                ordering_mode=ordering_mode,
                block_size=block_size,
                proxy_path=str(self.proxy_folder),
            )
            if result["complete"]:
                plan_details = catalog.get_beat_grid_plan(plan_id)
                final_candidate = result["final_candidate"]
                self._emit({
                    "kind": "refinement_complete",
                    "result": result,
                    "final_candidate": final_candidate,
                    "level": level - 1,
                    "final_label": _candidate_label(
                        catalog, final_candidate, plan_details
                    ),
                })
                return
            plan_details = catalog.get_beat_grid_plan(plan_id)
            candidates, rows = _candidate_rows(
                catalog,
                result["design_id"],
                plan_details,
            )
            self._emit({
                "kind": "refinement_ready",
                "result": result,
                "plan_details": plan_details,
                "rows": rows,
                "candidates": candidates,
                "level": level,
                "winner_count": result["treatment_count"],
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _renderer(self, plan_id, media_type, *, estimate_only=False):
        return VirtualSegmentRenderer(
            None if estimate_only else Catalog(self.database),
            self.proxy_folder / ("beat-grid-" + plan_id),
            media_type,
            width=nested(
                self.config, "render", media_type, "width", default=640
            ),
            height=nested(
                self.config, "render", media_type, "height", default=360
            ),
            frame_rate=nested(self.config, "clips", "frame_rate", default=30),
            threads=nested(self.config, "render", "ffmpeg_threads", default=2),
            minimum_free_ram_mb=0,
            minimum_free_disk_gb=nested(
                self.config, "render", "minimum_free_disk_gb", default=10
            ),
            progress_callback=self._renderer_progress,
        )

    def _confirm_low_memory_render(
        self, candidate_id, ordered_clip_ids, plan_id, media_type, parent
    ):
        try:
            available = free_ram_mb()
            threshold = nested(
                self.config, "render", "minimum_free_ram_mb", default=None
            )
            if isinstance(threshold, dict):
                threshold = threshold[media_type]
            if threshold is None:
                threshold = minimum_free_ram_mb_for_media_type(media_type)
            if available >= threshold:
                return True
            renderer = self._renderer(plan_id, media_type)
            work = renderer.candidate_work_seconds(candidate_id, ordered_clip_ids)
            if work <= 0:
                return True
        except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as error:
            messagebox.showerror(
                "Cannot check render resources", str(error), parent=parent
            )
            return False

        rate = self.render_seconds_per_work_second.get(media_type)
        if rate is None:
            estimate = (
                "Uncalibrated estimate: about {} seconds, assuming one second "
                "of processing per second of remaining media work. No render "
                "speed has been measured yet."
            ).format(max(1, math.ceil(work)))
        else:
            estimate = (
                "Rough estimate from the last {} render: about {} seconds."
            ).format(media_type, max(1, math.ceil(work * rate)))
        return messagebox.askyesno(
            "Low available memory",
            (
                "Only {:.0f} MB of RAM is available (the previous advisory "
                "level was {} MB). Rendering may take much longer, slow or "
                "freeze your computer, or fail.\n\n{}\n\n"
                "This estimate can be very inaccurate, especially when memory "
                "is low. Close other applications if possible. Continue?"
            ).format(available, threshold, estimate),
            parent=parent,
        )

    def _remember_render_timing(self, event):
        work = event.get("work_seconds", 0)
        elapsed = event.get("render_seconds", 0)
        if work > 0 and elapsed > 0:
            self.render_seconds_per_work_second[event["media_type"]] = elapsed / work

    def _renderer_progress(self, progress):
        if isinstance(progress, dict):
            self._emit({
                "kind": "render_progress",
                "stage": progress["stage"],
                "completed": progress["completed"],
                "total": progress["total"],
            })
        else:
            self._emit({"kind": "stage", "text": progress})

    def _render_selected_candidate(self):
        selection = self.table.selection()
        if not selection:
            messagebox.showinfo(
                "Select a sequence", "Choose a sequence row first."
            )
            return
        candidate_id = selection[0]
        candidate = self.candidates[candidate_id]
        if (
            self.active_candidate_id == candidate_id
            and self.active_rendered is not None
        ):
            return
        media_type = self.media_type_var.get()
        if media_type != "video" and not self._confirm_low_memory_render(
            candidate_id, candidate["ordered_clip_ids"], self.plan_id,
            media_type, self.root,
        ):
            self.player_status_var.set("Rendering cancelled or resource check failed.")
            self.table.selection_remove(candidate_id)
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        arguments = [candidate_id, candidate["ordered_clip_ids"], self.plan_id, media_type]
        controls = getattr(self, "soundtrack_controls", None)
        soundtrack = controls.snapshot() if controls is not None and media_type == "video" else None
        if soundtrack is not None:
            arguments.extend((soundtrack, self.soundtrack_revision))
        self._start_worker(self._render_candidate, *arguments)
        if self.busy:
            self.player_status_var.set("Rendering the selected sequence...")
            self._update_refinement_controls()

    def _render_candidate(
        self, candidate_id, ordered_clip_ids, plan_id, media_type,
        soundtrack=None, soundtrack_revision=None,
    ):
        try:
            self._emit({
                "kind": "stage",
                "text": "Rendering the selected sequence preview",
            })
            renderer = self._renderer(plan_id, media_type)
            started = time.monotonic()
            path = renderer.render_candidate(
                candidate_id, ordered_clip_ids
            )
            playback_path = path
            render_seconds = time.monotonic() - started
            if soundtrack is not None:
                self._emit({"kind": "stage", "text": "Synchronizing reference audio"})
                playback_path = self._soundtrack_preview(path, soundtrack)
            self._emit({
                "kind": "candidate_ready",
                "candidate_id": candidate_id,
                "path": path,
                "playback_path": playback_path,
                "soundtrack_revision": soundtrack_revision,
                "media_type": media_type,
                "work_seconds": renderer.last_work_seconds,
                "render_seconds": render_seconds,
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _handle_event(self, event):
        kind = event["kind"]
        if kind in (
            "editor_ready", "bpm_confirmation", "plan_ready",
            "refinement_ready", "refinement_complete", "candidate_ready",
            "sequence_preview_ready", "soundtrack_ready", "collection_saved",
            "collection_export_error", "error",
        ):
            if hasattr(self, "confirm_segments_button"):
                self.confirm_segments_button.configure(state="normal")
            if hasattr(self, "build_review_button"):
                self.build_review_button.configure(
                    state="normal" if self.confirmed_selections else "disabled"
                )
            if hasattr(self, "soundtrack_controls"):
                self.soundtrack_controls.browse_button.configure(state="normal")
                self.soundtrack_controls.clear_button.configure(
                    state="normal" if self.soundtrack_controls.reference else "disabled"
                )
        if kind == "stage":
            self.current_stage = event["text"]
            self.status_var.set(self.current_stage)
            context = self.sequence_preview_context
            if context is not None and context.get("exporting"):
                context["status_var"].set(self.current_stage)
        elif kind == "render_progress":
            completed = event["completed"]
            total = event["total"]
            percentage = 100.0 if total <= 0 else min(
                100.0, completed * 100.0 / total
            )
            self.progress.stop()
            self.progress.configure(mode="determinate", value=percentage)
            self.current_stage = event["stage"]
            if total <= 0:
                self.current_progress_detail = (
                    "100% - all media outputs are cached"
                )
            else:
                self.current_progress_detail = (
                    "{:.1f}% - {:.1f}/{:.1f} output-seconds processed "
                    "(work estimate; not wall-clock time)"
                ).format(percentage, completed, total)
            elapsed_seconds = time.monotonic() - self.operation_started_at
            if completed >= 1 and elapsed_seconds >= 1 and total > completed:
                remaining = elapsed_seconds * (total - completed) / completed
                self.current_progress_detail += (
                    " - approximately {} remaining (observed rate; may vary)"
                ).format(_elapsed_label(remaining))
            elapsed = _elapsed_label(elapsed_seconds)
            self.status_var.set(
                "{} - {} - elapsed {}".format(
                    self.current_stage,
                    self.current_progress_detail,
                    elapsed,
                )
            )
            context = self.sequence_preview_context
            if context is not None and context.get("exporting"):
                context["status_var"].set(self.status_var.get())
        elif kind == "editor_preview":
            try:
                self.segment_editor.set_preview(
                    event["media_id"], event["media_type"], event["preview"]
                )
            except tk.TclError as error:
                self.segment_editor.set_preview_error(event["media_id"], str(error))
        elif kind == "editor_preview_error":
            self.segment_editor.set_preview_error(event["media_id"], event["error"])
        elif kind == "editor_ready":
            self.busy = False
            self.progress.stop()
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            self.status_var.set("Select segments on the timelines, then confirm.")
        elif kind == "bpm_confirmation":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            if hasattr(self, "path_var") and (
                not self.path_var.get().strip()
                or str(Path(self.path_var.get().strip()).expanduser().resolve())
                != event["source_directory"]
            ):
                self.status_var.set("Folder changed during scanning; scan it again.")
                self._update_bpm_controls()
                return
            self.pending_sources = event["sources"]
            self.pending_detection = event["detection"]
            self.pending_reaper = event.get("reaper")
            self.pending_source_directory = event["source_directory"]
            self.pending_media_type = event["media_type"]
            detection = event["detection"]
            reaper = self.pending_reaper
            if hasattr(self, "reaper_marker_entry"):
                self.reaper_marker_entry.configure(
                    values=[
                        "{:.15g} BPM at {:.3f}s".format(
                            marker["bpm"], marker["position"]
                        )
                        for marker in (reaper or {}).get("markers", [])
                    ],
                    state="readonly" if reaper else "disabled",
                )
                self.reaper_marker_var.set("")
                if reaper and detection and detection.get("source") == "reaper" \
                        and detection["bpm"] is not None:
                    index = min(
                        range(len(reaper["markers"])),
                        key=lambda index: abs(reaper["markers"][index]["position"]),
                    )
                    self.reaper_marker_entry.current(index)
            errors = [
                "{}: {}".format(Path(attempt["path"]).name, attempt["error"])
                for attempt in (detection or {}).get("attempts", [])
                if attempt.get("error")
            ]
            if event["manual_bpm"] is not None:
                self.bpm_var.set(str(event["manual_bpm"]))
                self.bpm_note_var.set(
                    "BPM was supplied manually. Select segments in the Edit tab."
                    + (
                        " REAPER item positions are used; the grid starts at "
                        "project time zero."
                        if reaper else ""
                    )
                )
            elif detection and detection.get("source") == "reaper":
                bpm = detection["bpm"]
                self.bpm_var.set("" if bpm is None else "{:.15g}".format(bpm))
                note = (
                    "REAPER project: {} of {} sources matched. Select a tempo "
                    "marker or enter a BPM ({}–{}) and confirm. One constant grid is "
                    "anchored at the selected marker; tempo changes are not followed."
                ).format(
                    len(reaper["alignments"]), len(event["sources"]),
                    MIN_BPM, MAX_BPM,
                )
                if bpm is not None:
                    note += " The single project tempo has been selected."
                self.bpm_note_var.set(note)
            elif detection and detection["bpm"] is not None:
                self.bpm_var.set(str(detection["bpm"]))
                note = (
                    "Detected {:.1f} BPM. Agreement confidence: {:.0%} "
                    "({}/{} files within 4%); not a probability of accuracy. "
                    "Preparing the editor; estimates can be half/double. "
                    "Check or edit the BPM and confirm to restart if needed."
                ).format(
                    detection["bpm"], detection["score"],
                    detection["agreeing_sources"], len(detection["attempts"]),
                )
                if detection["usable_sources"] == 1:
                    note += " Only one file produced a usable estimate."
                if errors:
                    note += " Scan issues: " + "; ".join(errors)
                self.bpm_note_var.set(note)
            else:
                self.bpm_var.set("")
                note = (
                    "No usable BPM was detected in the scanned files. "
                    "Enter the project BPM manually and confirm."
                )
                if errors:
                    note += " " + "; ".join(errors)
                self.bpm_note_var.set(note)
            self._update_bpm_controls()
            self.status_var.set(
                "{} media file(s) registered."
                .format(len(self.pending_sources))
            )
            if event["manual_bpm"] is not None or (
                detection and detection["bpm"] is not None
            ):
                self._prepare_editor(
                    event["sources"], event["media_type"],
                    float(self.bpm_var.get()), detection,
                )
        elif kind == "soundtrack_ready":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            self.soundtrack_controls.set_audio(
                event["reference"], event["waveform"], self.editor_bpm
            )
            self.soundtrack_controls.clear_button.configure(state="normal")
            if self.plan_id:
                self._schedule_wait_estimates()
            self.status_var.set("Reference audio ready. Move the marker to align it.")
            self._update_refinement_controls()
            self._soundtrack_changed()
        elif kind == "plan_ready":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self.plan_id = event["plan"]["plan_id"]
            self.design_id = event["plan"]["design_id"]
            self.ordering_var.set(event["plan"]["order_mode"])
            self.level = 1
            self.terminal_level = False
            self.workflow_finished = False
            self.collection_finalized = False
            self.final_candidate_id = None
            self.pending_sources = None
            self.pending_detection = None
            self.pending_source_directory = None
            self.pending_media_type = None
            self._update_bpm_controls()
            self.candidates = {
                candidate["candidate_id"]: candidate
                for candidate in Catalog(
                    self.database
                ).list_candidate_review_rows(self.design_id)
            }
            self.rows = {
                row["candidate_id"]: row for row in event["rows"]
            }
            self.candidate_rows = event["rows"]
            self.candidate_page_index = 0
            details = event["plan_details"]
            self.initial_segment_key = _initial_segment_key(details)
            design = event["plan"]
            parameters = design["parameters"]
            source_counts = _source_inventory_lines(details)
            self._set_design_preview([
                (
                    "Plan overview",
                    (
                        "Plan {} uses BPM {:.1f} and {} selected segments. "
                        "Segment lengths may differ."
                    ).format(
                        design["plan_id"][:8],
                        details["plan"]["bpm"],
                        design["selected_segment_count"],
                    ),
                ),
                (
                    "Balanced incomplete block design",
                    (
                        "{} uses v={} treatments, b={} blocks, r={} "
                        "replications, block size k={}, and lambda={}."
                    ).format(
                        design["support_design"],
                        parameters["v"], parameters["b"], parameters["r"],
                        parameters["k"], parameters["lambda"],
                    ),
                ),
                (
                    "Ordering and individual review",
                    (
                        (
                            "{} ordering creates {} candidates and {} "
                            "individual review rows. Only rows marked good "
                            "continue. Measured ordered-pair "
                            "coverage is {:.0%}; reverse directions "
                            "balanced: {}."
                        ).format(
                            design["order_mode"],
                            design["candidate_count"],
                            design["candidate_review_count"],
                            design["ordered_pair_coverage"]["coverage"],
                            design["ordered_pair_coverage"][
                                "reverse_balanced"
                            ],
                        )
                        if design["ordered_pair_coverage"] is not None
                        else (
                            "Ordered-pair coverage is not available for "
                            "this support design."
                        )
                    ),
                ),
                (
                    "Source inventory",
                    "\n".join(source_counts),
                ),
            ])
            self._populate_candidate_page()
            self.notebook.tab(self.review_tab, state="normal")
            self.notebook.select(self.review_tab)
            self.status_var.set(
                "Plan saved. Select a sequence to play it; click its Decision "
                "cell to keep or unmark it."
            )
            self.finish_button.configure(state="normal")
            self._update_refinement_controls()
        elif kind == "refinement_ready":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            self.design_id = event["result"]["design_id"]
            self.ordering_var.set(event["result"]["order_mode"])
            self.level = event["level"]
            self.terminal_level = event["result"]["terminal"]
            self.workflow_finished = False
            self.final_candidate_id = None
            self.candidates = {
                candidate["candidate_id"]: candidate
                for candidate in event["candidates"]
            }
            self.rows = {
                row["candidate_id"]: row for row in event["rows"]
            }
            self.candidate_rows = event["rows"]
            self.candidate_page_index = 0
            result = event["result"]
            parameters = result["parameters"]
            terminal_note = (
                " This is the final fusion stage; choosing one result "
                "completes a single sequence."
                if result["terminal"] else ""
            )
            self._set_design_preview([
                (
                    "Sequence-growth level {}".format(self.level),
                    (
                        "{} distinct good sequences from the previous level "
                        "are now treatments. Each candidate joins {} whole "
                        "parent sequences; BPM {:.1f} and the beat-grid "
                        "subdivision remain unchanged.{}"
                    ).format(
                        event["winner_count"],
                        parameters["k"],
                        event["plan_details"]["plan"]["bpm"],
                        terminal_note,
                    ),
                ),
                (
                    (
                        "Final pair ordering (not a BIBD)"
                        if result["terminal"]
                        else "Balanced incomplete block design"
                    ),
                    (
                        (
                            "The two retained parents are joined in both "
                            "orders, creating {} candidates and {} individual "
                            "review rows. This final pair is not a BIBD."
                        ).format(
                            result["candidate_count"],
                            result["candidate_review_count"],
                        )
                        if result["terminal"]
                        else (
                            "The BIBD has v={} sequence treatments, "
                            "b={} blocks, r={} replications, k={}, and "
                            "lambda={}. It creates {} ordered candidates "
                            "and {} individual review rows. Only marked-good "
                            "candidates continue."
                        ).format(
                            parameters["v"],
                            parameters["b"],
                            parameters["r"],
                            parameters["k"],
                            parameters["lambda"],
                            result["candidate_count"],
                            result["candidate_review_count"],
                        )
                    ),
                ),
                (
                    "Ordered-pair coverage",
                    (
                        "Measured directed-pair coverage is {:.0%}; "
                        "reverse directions balanced: {}."
                    ).format(
                        result["ordered_pair_coverage"]["coverage"],
                        result["ordered_pair_coverage"]["reverse_balanced"],
                    )
                    if result["ordered_pair_coverage"] is not None
                    else (
                        "The final two good parents are joined in retained "
                        "order; no ordering comparison is added."
                    ),
                ),
                (
                    "How the next level is made",
                    (
                        "A treatment is one ordered sequence marked good "
                        "at the prior level. Selecting a new row lazily "
                        "renders the joined parent sequences for review. "
                        "No combined output file is created."
                    ),
                ),
            ])
            self._populate_candidate_page()
            self.notebook.select(self.review_tab)
            self.status_var.set(
                "Level {} is ready: {} good parent sequences; select a "
                "row to preview a longer sequence.".format(
                    self.level, event["winner_count"]
                )
            )
            self._update_refinement_controls()
        elif kind == "refinement_complete":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            self.workflow_finished = True
            self.final_candidate_id = event["result"]["final_candidate_id"]
            self.candidates[self.final_candidate_id] = event[
                "final_candidate"
            ]
            self._set_design_preview([
                (
                    "Single sequence reached",
                    (
                        "One winning sequence remains after level {}. "
                        "It joins all retained good parent sequences. "
                        "This result is represented in the review catalog; "
                        "no media file was rendered or exported."
                    ).format(event["level"]),
                ),
                (
                    "BPM and beat grid",
                    (
                        "The final sequence retains the original project "
                        "BPM and subdivision. A low-resolution preview can "
                        "be rendered on demand; no final media export is made."
                    ),
                ),
            ])
            self.status_var.set(
                "A single sequence remains. Choose Finish / exit options; "
                "no output file has been created."
            )
            self._update_refinement_controls()
        elif kind == "candidate_ready":
            self._remember_render_timing(event)
            self._schedule_wait_estimates()
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            revision = event.get("soundtrack_revision")
            if revision is not None and revision != self.soundtrack_revision:
                self._discard_soundtrack_preview(event["playback_path"])
                self._restart_soundtrack_preview()
                return
            self.active_candidate_id = event["candidate_id"]
            self.active_rendered = event["path"]
            playback_path = event.get("playback_path", event["path"])
            self.active_soundtrack_path = (
                playback_path if playback_path != event["path"] else None
            )
            self.player_status_var.set(
                "Sequence ready. Starting playback automatically."
            )
            self.play_current_button.configure(state="normal")
            self.pause_button.configure(state="normal")
            self.stop_button.configure(state="normal")
            self._update_refinement_controls()
            self._play_current()
        elif kind == "sequence_preview_ready":
            self._remember_render_timing(event)
            self._schedule_wait_estimates()
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            context = self.sequence_preview_context
            if context is not None:
                try:
                    if context["window"].winfo_exists():
                        context["table"].state(["!disabled"])
                        context["play_button"].configure(state="normal")
                        revision = event.get("soundtrack_revision")
                        if revision is not None and revision != self.soundtrack_revision:
                            self._discard_soundtrack_preview(event["path"])
                            self._restart_soundtrack_preview()
                            return
                        context["soundtrack_path"] = (
                            event["path"] if revision is not None else None
                        )
                        context["status_var"].set(
                            "Preview ready. Starting playback."
                        )
                        self._play_path(
                            event["path"],
                            context["surface"],
                            context["status_var"],
                            "Cannot play sequence preview",
                            video_output=context["video_output"],
                        )
                except tk.TclError:
                    if event.get("soundtrack_revision") is not None:
                        self._discard_soundtrack_preview(event["path"])
                    self.sequence_preview_context = None
            elif event.get("soundtrack_revision") is not None:
                self._discard_soundtrack_preview(event["path"])
            self._update_refinement_controls()
        elif kind in ("collection_saved", "collection_export_error"):
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self._update_bpm_controls()
            self._update_refinement_controls()
            paths = event["paths"]
            context = self.sequence_preview_context
            if context is not None:
                context["exporting"] = False
                context["table"].state(["!disabled"])
                for widget in (
                    context["destination_entry"], context["browse_button"],
                    context["save_button"],
                ):
                    widget.configure(state="normal")
                if context.get("include_soundtrack_control") is not None:
                    context["include_soundtrack_control"].configure(state="normal")
                context["play_button"].configure(
                    state="normal" if context["table"].selection() else "disabled"
                )
                parent = context["window"]
            else:
                parent = self.root
            if kind == "collection_saved":
                text = "Saved {} sequence(s):\n\n{}".format(len(paths), "\n".join(paths))
                self.status_var.set("Saved {} sequence(s).".format(len(paths)))
                if context is not None:
                    context["status_var"].set(self.status_var.get())
                messagebox.showinfo("Collection saved", text, parent=parent)
            else:
                text = "{}\n\nAlready saved ({}):\n{}".format(
                    event["text"], len(paths), "\n".join(paths) if paths else "None"
                )
                self.status_var.set("Collection export failed.")
                if context is not None:
                    context["status_var"].set("Export failed; see error for details.")
                messagebox.showerror("Could not save collection", text, parent=parent)
        elif kind == "error":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self.confirm_button.configure(
                state="normal" if self.pending_sources else "disabled"
            )
            self._update_bpm_controls()
            if self.sequence_preview_context is not None:
                context = self.sequence_preview_context
                context["table"].state(["!disabled"])
                context["play_button"].configure(state="normal")
                context["status_var"].set(
                    "Sequence preview failed: {}".format(event["text"])
                )
            self._update_refinement_controls()
            self.status_var.set("The operation stopped with an error.")
            messagebox.showerror("Operation failed", event["text"])

    def _winning_candidate_ids(self):
        winners = []
        seen_sequences = set()
        if self.final_candidate_id is not None:
            candidate = self.candidates.get(self.final_candidate_id)
            if candidate is not None:
                return [self.final_candidate_id]
        for row in self.candidate_rows:
            if row["outcome"] != "good":
                continue
            candidate_id = row["candidate_id"]
            candidate = self.candidates.get(candidate_id)
            if candidate is None:
                continue
            sequence = tuple(candidate["ordered_clip_ids"])
            if sequence not in seen_sequences:
                seen_sequences.add(sequence)
                winners.append(candidate_id)
        return winners

    def _update_refinement_controls(self):
        can_finish = bool(
            getattr(self, "plan_id", None)
            and not getattr(self, "busy", False)
            and not getattr(self, "closing", False)
            and not getattr(self, "collection_finalized", False)
        )
        can_refine = bool(
            can_finish
            and not getattr(self, "workflow_finished", False)
            and self._winning_candidate_ids()
        )
        if hasattr(self, "finish_button"):
            self.finish_button.configure(
                state="normal" if can_finish else "disabled"
            )
        if hasattr(self, "refine_button"):
            self.refine_button.configure(
                state="normal" if can_refine else "disabled"
            )
        if hasattr(self, "block_size_var"):
            self._update_design_controls()

    def _refine_from_good(self):
        if self.busy or self.workflow_finished:
            return
        block_size = self._selected_block_size()
        if block_size is None:
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        winner_ids = self._winning_candidate_ids()
        if not winner_ids:
            messagebox.showinfo(
                "No good results yet",
                "Mark at least one sequence as good before continuing.",
            )
            return
        self._start_worker(
            self._build_next_level,
            self.plan_id,
            self.design_id,
            winner_ids,
            _ordering_for(len(self.editor_sources), block_size),
            self.level + 1,
            block_size,
            require_ffmpeg=False,
        )

    def _show_finish_options(self):
        if self.busy:
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        dialog = tk.Toplevel(self.root)
        dialog.configure(background=BACKGROUND)
        dialog.title(APP_TITLE)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Finish with the distinct sequences marked good at this "
                "level, or exit without creating a collection."
            ),
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))
        ttk.Label(
            body,
            text=(
                "The collection is a preview until you choose sequences and "
                "save them. Good-sequence selections remain in the local catalog."
            ),
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        ttk.Button(
            actions,
            text="Finish as collection",
            command=lambda: self._finish_as_collection(dialog),
        ).pack(side="left")
        ttk.Button(
            actions,
            text="Exit without collection",
            command=lambda: self._exit_without_collection(dialog),
        ).pack(side="left", padx=6)
        ttk.Button(
            actions, text="Cancel", command=dialog.destroy
        ).pack(side="right")
        dialog.grab_set()

    def _finish_as_collection(self, dialog):
        winner_ids = self._winning_candidate_ids()
        if not winner_ids:
            messagebox.showinfo(
                "No good results",
                "This level has no sequences marked good to collect.",
                parent=dialog,
            )
            return
        try:
            catalog = Catalog(self.database)
            plan_details = catalog.get_beat_grid_plan(self.plan_id)
            candidates = [self.candidates[candidate_id] for candidate_id in winner_ids]
            descriptions = summarize_candidate_segments(catalog, candidates)
            numbers = _initial_segment_numbers(plan_details)
            self.completed_collection = [
                {
                    "candidate_id": candidate["candidate_id"],
                    "label": " - ".join(
                        numbers[segment["segment_id"]]
                        for segment in descriptions[candidate["candidate_id"]]
                    ),
                }
                for candidate in candidates
            ]
        except (KeyError, ValueError, sqlite3.Error) as error:
            messagebox.showerror(
                "Could not build collection preview",
                str(error),
                parent=dialog,
            )
            return
        dialog.destroy()
        self._open_sequence_preview(
            "Good sequence collection",
            (
                "{} distinct good sequence(s). Select a row to play its "
                "preview; click Save to toggle a sequence for export. "
                "Low RAM may make rendering slow, fail, or freeze the computer. "
                "Segment numbers are explained in 4. Details."
            ).format(len(self.completed_collection)),
            self.completed_collection,
        )
        self.workflow_finished = True
        self.collection_finalized = True
        self._update_refinement_controls()
        self.status_var.set(
            "Collection ready. Choose sequences and a folder to save."
        )

    def _open_sequence_preview(self, title, description, items):
        candidate_ids = tuple(
            item["candidate_id"] for item in items
        )
        existing = self.sequence_preview_context
        if existing is not None:
            try:
                if existing["window"].winfo_exists():
                    if (
                        existing["title"] == title
                        and existing["candidate_ids"] == candidate_ids
                    ):
                        existing["window"].lift()
                        return
                    self._close_sequence_preview(existing["window"])
            except tk.TclError:
                pass

        collection_window = tk.Toplevel(self.root)
        collection_window.configure(background=BACKGROUND)
        collection_window.title(APP_TITLE)
        collection_window.geometry("900x680")
        collection_window.minsize(700, 500)
        collection_window.transient(self.root)
        _maximize_window(collection_window)
        ttk.Label(
            collection_window, text=title, font=("Segoe UI", 11, "bold"),
            padding=(10, 8, 10, 0),
        ).pack(fill="x")
        description_label = ttk.Label(
            collection_window,
            text=description,
            padding=10,
            justify="left",
        )
        description_label.pack(fill="x")
        wrap_to_width(description_label)
        collection_frame = ttk.Frame(collection_window)
        collection_frame.pack(fill="x", padx=10, pady=(0, 8))
        collection_frame.rowconfigure(0, weight=1)
        collection_frame.columnconfigure(0, weight=1)
        collection_table = ttk.Treeview(
            collection_frame,
            columns=("sequence", "save"),
            show="headings",
            height=5,
        )
        collection_table.heading("sequence", text="Good sequence")
        collection_table.heading("save", text="Save")
        collection_table.column("sequence", width=630)
        collection_table.column("save", width=80, stretch=False, anchor="center")
        collection_table.grid(row=0, column=0, sticky="nsew")
        collection_scroll = ttk.Scrollbar(
            collection_frame, orient="vertical",
            command=collection_table.yview,
        )
        collection_scroll.grid(row=0, column=1, sticky="ns")
        collection_table.configure(yscrollcommand=collection_scroll.set)
        collection_horizontal_scroll = ttk.Scrollbar(
            collection_frame, orient="horizontal",
            command=collection_table.xview,
        )
        collection_horizontal_scroll.grid(row=1, column=0, sticky="ew")
        collection_table.configure(
            xscrollcommand=collection_horizontal_scroll.set
        )
        for item in items:
            collection_table.insert(
                "",
                "end",
                iid=item["candidate_id"],
                values=(item["label"], "-"),
            )
        destination_controls = ttk.Frame(collection_window, padding=(10, 0, 10, 8))
        destination_controls.pack(fill="x")
        destination_var = tk.StringVar()
        ttk.Label(destination_controls, text="Destination folder").pack(side="left")
        destination_entry = ttk.Entry(destination_controls, textvariable=destination_var)
        destination_entry.pack(side="left", fill="x", expand=True, padx=6)
        browse_button = ttk.Button(
            destination_controls, text="Browse…", command=self._browse_collection_destination,
        )
        browse_button.pack(side="left")
        save_button = ttk.Button(
            destination_controls, text="Save selected…", command=self._choose_collection_quality,
        )
        save_button.pack(side="left", padx=(6, 0))
        include_soundtrack_var = tk.BooleanVar(
            value=bool(self.media_type_var.get() == "video"
                       and self.soundtrack_controls.snapshot())
        )
        include_soundtrack_control = None
        if self.media_type_var.get() == "video" and self.soundtrack_controls.snapshot():
            include_soundtrack_control = ttk.Checkbutton(
                collection_window, text="Include reference audio in saved videos",
                variable=include_soundtrack_var,
            )
            include_soundtrack_control.pack(anchor="w", padx=10, pady=(0, 5))
        player = ttk.LabelFrame(
            collection_window, text="Sequence playback", padding=8
        )
        video_output = self.media_type_var.get() == "video"
        player.pack(
            fill="both" if video_output else "x", expand=video_output,
            padx=10, pady=(0, 10),
        )
        status_var = tk.StringVar(
            value="Select a sequence, then choose Play."
        )
        ttk.Label(
            player, textvariable=status_var, wraplength=850
        ).pack(fill="x", pady=(0, 6))
        controls = ttk.Frame(player)
        controls.pack(side="bottom", fill="x")
        if video_output:
            surface = tk.Frame(player, background="black", height=260)
            surface.pack(fill="both", expand=True, pady=(0, 7))
            surface.pack_propagate(False)
        else:
            surface = player
        play_button = ttk.Button(
            controls,
            text="Play selected sequence",
            command=lambda: self._play_selected_sequence(collection_table),
            state="normal" if len(items) == 1 else "disabled",
        )
        play_button.pack(side="left")
        ttk.Button(
            controls,
            text="Pause / resume",
            command=lambda: self._toggle_playback(),
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            controls,
            text="Stop",
            command=lambda: self._stop_playback(status_var),
        ).pack(side="left", padx=(6, 0))

        self.sequence_preview_context = {
            "window": collection_window,
            "title": title,
            "table": collection_table,
            "surface": surface,
            "video_output": video_output,
            "status_var": status_var,
            "play_button": play_button,
            "candidate_ids": candidate_ids,
            "items": {
                item["candidate_id"]: item for item in items
            },
            "selected_for_save": set(),
            "destination_var": destination_var,
            "destination_entry": destination_entry,
            "browse_button": browse_button,
            "save_button": save_button,
            "exporting": False,
            "include_soundtrack_var": include_soundtrack_var,
            "include_soundtrack_control": include_soundtrack_control,
            "soundtrack_path": None,
        }
        collection_table.bind("<Button-1>", self._collection_table_click)
        collection_table.bind("<space>", self._collection_table_space)
        collection_table.bind(
            "<<TreeviewSelect>>",
            lambda _event: self._sequence_preview_selection_changed(),
        )
        if len(items) == 1:
            collection_table.selection_set(items[0]["candidate_id"])
            self._sequence_preview_selection_changed()
        collection_window.protocol(
            "WM_DELETE_WINDOW",
            lambda: self._close_sequence_preview(collection_window),
        )

    def _collection_table_click(self, event):
        context = self.sequence_preview_context
        if context is None:
            return
        table = context["table"]
        if (
            table.identify_region(event.x, event.y) == "cell"
            and table.identify_column(event.x) == "#2"
        ):
            candidate_id = table.identify_row(event.y)
            if candidate_id:
                self._toggle_collection_save(candidate_id)
            return "break"

    def _collection_table_space(self, _event):
        context = self.sequence_preview_context
        if context is not None:
            candidate_id = context["table"].focus()
            if candidate_id:
                self._toggle_collection_save(candidate_id)
        return "break"

    def _toggle_collection_save(self, candidate_id):
        context = self.sequence_preview_context
        if context is None or self.busy or candidate_id not in context["items"]:
            return
        selected = context["selected_for_save"]
        if candidate_id in selected:
            selected.remove(candidate_id)
        else:
            selected.add(candidate_id)
        context["table"].set(candidate_id, "save", "✓" if candidate_id in selected else "-")

    def _browse_collection_destination(self):
        context = self.sequence_preview_context
        if context is None or self.busy:
            return
        selected = filedialog.askdirectory(
            parent=context["window"], title=APP_TITLE,
            initialdir=context["destination_var"].get() or str(PROJECT_ROOT),
        )
        if selected:
            context["destination_var"].set(selected)

    def _choose_collection_quality(self):
        context = self.sequence_preview_context
        if context is None or self.busy:
            return
        selected = context["selected_for_save"]
        if not selected:
            messagebox.showinfo(
                "No sequences selected",
                "Click the Save cell for each sequence you want to save.",
                parent=context["window"],
            )
            return
        raw_destination = context["destination_var"].get().strip()
        destination = Path(raw_destination).expanduser() if raw_destination else None
        if destination is None or not destination.is_dir():
            messagebox.showerror(
                "Choose a destination",
                "Select an existing destination folder.",
                parent=context["window"],
            )
            return
        destination = destination.resolve()
        suffix = ".mp4" if self.media_type_var.get() == "video" else ".m4a"
        exports = [
            (self.candidates[candidate_id], destination / ("sequence-{:03d}{}".format(index, suffix)))
            for index, candidate_id in enumerate(context["candidate_ids"], start=1)
            if candidate_id in selected
        ]
        existing = [str(path) for _candidate, path in exports if path.exists()]
        if existing:
            messagebox.showerror(
                "Files already exist",
                "Choose another folder or move these files; they will not be overwritten:\n\n"
                + "\n".join(existing),
                parent=context["window"],
            )
            return
        try:
            work = high_quality_work_seconds(
                Catalog(self.database), [candidate for candidate, _path in exports]
            )
        except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as error:
            messagebox.showerror("Could not estimate export", str(error), parent=context["window"])
            return
        dialog = tk.Toplevel(context["window"])
        dialog.title(APP_TITLE)
        dialog.configure(background=BACKGROUND)
        dialog.transient(context["window"])
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Choose how to save {} sequence(s).\n\n"
                "Preview quality reuses or renders low-resolution proxies.\n\n"
                "Higher quality renders from the original sources: 1080p H.264 "
                "at 30 fps for video; stereo 48 kHz AAC at 256 kbps for audio. "
                "Lower-resolution sources cannot gain detail.\n\n"
                "Higher-quality estimate: about {} of rendering, plus unknown "
                "audio synchronization and copy time. This is uncalibrated and assumes 1x speed for each "
                "encoding pass; actual time may be much longer."
            ).format(len(exports), _elapsed_label(work)),
            wraplength=560, justify="left",
        ).pack(anchor="w", pady=(0, 12))
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        for label, high_quality in (
            ("Save previews", False), ("Render higher quality", True)
        ):
            ttk.Button(
                actions, text=label,
                command=lambda quality=high_quality: self._start_collection_export(
                    dialog, exports, quality
                ),
            ).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Cancel", command=dialog.destroy).pack(side="right")
        dialog.grab_set()

    def _start_collection_export(self, dialog, exports, high_quality):
        context = self.sequence_preview_context
        if context is None or self.busy:
            return
        soundtrack = (
            self.soundtrack_controls.snapshot()
            if context["include_soundtrack_var"].get() else None
        )
        if context["include_soundtrack_var"].get() and soundtrack is None:
            messagebox.showerror(
                "Reference audio unavailable",
                "Choose a reference track on Review or deselect the export option.",
                parent=dialog,
            )
            return
        arguments = [exports, high_quality, self.plan_id, self.media_type_var.get()]
        if soundtrack is not None:
            arguments.append(soundtrack)
        self._start_worker(self._export_collection, *arguments)
        if self.busy:
            context["exporting"] = True
            context["table"].state(["disabled"])
            for widget in (
                context["destination_entry"], context["browse_button"],
                context["save_button"], context["play_button"],
            ):
                widget.configure(state="disabled")
            if context.get("include_soundtrack_control") is not None:
                context["include_soundtrack_control"].configure(state="disabled")
            context["status_var"].set("Saving selected sequences...")
            dialog.destroy()

    def _export_collection(self, exports, high_quality, plan_id, media_type, soundtrack=None):
        saved = []
        minimum_disk = nested(self.config, "render", "minimum_free_disk_gb", default=10)

        def save_all(renderer, scratch=None):
            for index, (candidate, destination) in enumerate(exports, start=1):
                self._emit({
                    "kind": "stage",
                    "text": "Saving sequence {} of {}".format(index, len(exports)),
                })
                mixed_path = None
                try:
                    if soundtrack is not None:
                        mixed_path = Path(scratch) / ("mixed-" + uuid.uuid4().hex + ".mp4")
                        def transform(source):
                            self._emit({"kind": "stage", "text": "Synchronizing reference audio"})
                            return mux_soundtrack(
                                source, soundtrack, mixed_path,
                                threads=nested(self.config, "render", "ffmpeg_threads", default=2),
                                minimum_free_disk_gb=minimum_disk,
                                high_quality=high_quality,
                            )
                        save_sequence(
                            renderer, candidate, destination, minimum_disk,
                            transform=transform,
                        )
                    else:
                        save_sequence(renderer, candidate, destination, minimum_disk)
                finally:
                    if mixed_path is not None:
                        mixed_path.unlink(missing_ok=True)
                saved.append(str(destination))

        try:
            if high_quality or soundtrack is not None:
                with tempfile.TemporaryDirectory(
                    prefix=".bimbo-export-", dir=exports[0][1].parent
                ) as scratch:
                    if high_quality:
                        renderer = VirtualSegmentRenderer(
                            Catalog(self.database), scratch, media_type,
                            width=1920, height=1080, frame_rate=30,
                            threads=nested(self.config, "render", "ffmpeg_threads", default=2),
                            minimum_free_ram_mb=0, minimum_free_disk_gb=minimum_disk,
                            progress_callback=self._renderer_progress, high_quality=True,
                        )
                    else:
                        renderer = self._renderer(plan_id, media_type)
                    save_all(renderer, scratch)
            else:
                save_all(self._renderer(plan_id, media_type))
            self._emit({"kind": "collection_saved", "paths": saved})
        except (
            OSError, RuntimeError, ValueError, KeyError, sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "collection_export_error", "text": str(error), "paths": saved})

    def _sequence_preview_selection_changed(self):
        context = self.sequence_preview_context
        if context is None:
            return
        selection = context["table"].selection()
        can_play = bool(selection and not self.busy)
        context["play_button"].configure(
            state="normal" if can_play else "disabled"
        )
        if selection:
            context["status_var"].set("Ready to render the selected sequence.")
            if can_play:
                self._play_selected_sequence(context["table"])

    def _play_selected_sequence(self, table):
        context = self.sequence_preview_context
        if context is None or self.busy:
            return
        selection = table.selection()
        if not selection:
            messagebox.showinfo(
                "Select a sequence",
                "Choose a sequence from the collection first.",
                parent=context["window"],
            )
            return
        candidate_id = selection[0]
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            messagebox.showerror(
                "Sequence unavailable",
                "The selected sequence is missing from the review catalog.",
                parent=context["window"],
            )
            return
        if context.get("soundtrack_path") is not None:
            self._release_vlc_player()
            self._discard_soundtrack_preview(context["soundtrack_path"])
            context["soundtrack_path"] = None
        context["status_var"].set(
            "Rendering the selected sequence preview..."
        )
        arguments = [
            candidate_id, candidate["ordered_clip_ids"], self.plan_id,
            self.media_type_var.get(),
        ]
        controls = getattr(self, "soundtrack_controls", None)
        soundtrack = controls.snapshot() if controls is not None and context["video_output"] else None
        if soundtrack is not None:
            arguments.extend((soundtrack, self.soundtrack_revision))
        self._start_worker(self._render_sequence_preview, *arguments)
        if self.busy:
            context["table"].state(["disabled"])
            context["play_button"].configure(state="disabled")

    def _render_sequence_preview(
        self, candidate_id, ordered_clip_ids, plan_id, media_type,
        soundtrack=None, soundtrack_revision=None,
    ):
        try:
            self._emit({
                "kind": "stage",
                "text": "Rendering sequence playback preview",
            })
            renderer = self._renderer(plan_id, media_type)
            started = time.monotonic()
            path = renderer.render_candidate(
                candidate_id, ordered_clip_ids
            )
            render_seconds = time.monotonic() - started
            if soundtrack is not None:
                self._emit({"kind": "stage", "text": "Synchronizing reference audio"})
                path = self._soundtrack_preview(path, soundtrack)
            self._emit({
                "kind": "sequence_preview_ready",
                "path": path,
                "candidate_id": candidate_id,
                "soundtrack_revision": soundtrack_revision,
                "media_type": media_type,
                "work_seconds": renderer.last_work_seconds,
                "render_seconds": render_seconds,
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _exit_without_collection(self, dialog):
        dialog.destroy()
        self._destroy_window()

    def _candidate_selected(self, _event=None):
        if not self.plan_id or self.busy:
            return
        selection = self.table.selection()
        if not selection:
            return
        candidate_id = selection[0]
        if candidate_id not in self.rows:
            return
        if (
            self.active_candidate_id is not None
            and self.active_candidate_id != candidate_id
            and self.active_rendered is not None
        ):
            self._clear_candidate_preview()
        if (
            self.active_candidate_id == candidate_id
            and self.active_rendered is not None
        ):
            return
        self._render_selected_candidate()

    def _populate_candidate_page(self):
        page_rows, page_count, start, end = _candidate_page(
            self.candidate_rows, self.candidate_page_index
        )
        for item in self.table.get_children():
            self.table.delete(item)
        for row in page_rows:
            result_label = "✓" if row["outcome"] == "good" else "-"
            self.table.insert(
                "",
                "end",
                iid=row["candidate_id"],
                values=(
                    row["label"],
                    result_label,
                    "Estimating...",
                ),
            )
        total = len(self.candidate_rows)
        if total:
            self.page_label.configure(
                text="Page {} of {} — sequences {}–{} of {}".format(
                    self.candidate_page_index + 1,
                    page_count,
                    start + 1,
                    end,
                    total,
                )
            )
        else:
            self.page_label.configure(text="No sequences")
        self.previous_page_button.configure(
            state="normal" if self.candidate_page_index > 0 else "disabled"
        )
        self.next_page_button.configure(
            state=(
                "normal"
                if self.candidate_page_index + 1 < page_count
                else "disabled"
            )
        )
        self._schedule_wait_estimates(page_rows)
        self._update_refinement_controls()

    def _schedule_wait_estimates(self, page_rows=None):
        self.estimate_generation += 1
        generation = self.estimate_generation
        if page_rows is None:
            page_rows = _candidate_page(
                self.candidate_rows, self.candidate_page_index
            )[0]
        if not page_rows:
            return
        controls = getattr(self, "soundtrack_controls", None)
        has_soundtrack = bool(controls is not None and controls.snapshot())
        self.estimate_note_var.set(
            "Wait estimates are approximate; * assumes 1x speed. "
            "Low RAM may slow or freeze the computer."
            + (" Audio mux time is additional." if has_soundtrack else "")
        )
        try:
            renderer = self._renderer(
                self.plan_id, self.media_type_var.get(), estimate_only=True
            )
        except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as error:
            self.estimate_note_var.set(
                "Wait estimates unavailable: {}. Low RAM may freeze "
                "the computer.".format(error)
            )
            for row in page_rows:
                self.table.set(row["candidate_id"], "wait", "Unavailable")
            return
        rate = self.render_seconds_per_work_second.get(self.media_type_var.get())

        def update(index):
            if generation != self.estimate_generation:
                return
            row = page_rows[index]
            try:
                work = renderer.candidate_work_seconds_from_segments(
                    row["candidate_id"], row["segments"]
                )
                estimate = _wait_label(work, rate)
                if has_soundtrack:
                    estimate = "Audio mux" if estimate == "Cached" else estimate + " + mux"
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                estimate = "Unavailable"
                self.estimate_note_var.set(
                    "Wait estimates unavailable: {}. Low RAM may freeze "
                    "the computer.".format(error)
                )
            self.table.set(row["candidate_id"], "wait", estimate)
            if index + 1 < len(page_rows):
                self.root.after_idle(update, index + 1)

        self.root.after_idle(update, 0)

    def _change_candidate_page(self, offset):
        if self.busy:
            return
        if self.active_rendered is not None:
            self._clear_candidate_preview()
        next_page = self.candidate_page_index + offset
        try:
            _candidate_page(self.candidate_rows, next_page)
        except ValueError:
            return
        self.candidate_page_index = next_page
        self._populate_candidate_page()

    def _play_current(self):
        if self.active_rendered is None:
            return
        try:
            if (
                self.vlc_player is not None
                and self.vlc_module is not None
                and self.vlc_surface is self.player_surface
                and (
                    self.review_playback_paused
                    or self.vlc_player.get_state() == self.vlc_module.State.Paused
                )
            ):
                self.vlc_player.set_pause(0)
                self.review_playback_paused = False
                self.player_status_var.set("Playback resumed.")
                return
        except (OSError, RuntimeError) as error:
            self._show_playback_error(error, error_title="Cannot play sequence")
            return
        except self._vlc_exception_types() as error:
            self._show_playback_error(error, error_title="Cannot play sequence")
            return
        self._play_path(
            getattr(self, "active_soundtrack_path", None) or self.active_rendered,
            self.player_surface,
            self.player_status_var,
            "Cannot play sequence",
            video_output=self.media_type_var.get() == "video",
        )

    def _play_path(
        self, path, surface, status_var, error_title, media_options=(),
        playing_message="Playing the embedded sequence preview.",
        stop_previous=False, video_output=True,
    ):
        vlc_exception = RuntimeError
        try:
            player = self._ensure_vlc_player(surface, video_output=video_output)
            if stop_previous:
                player.stop()
            if self.vlc_module is not None:
                vlc_exception = self.vlc_module.VLCException
            media = self.vlc_instance.media_new(str(path))
            for option in media_options:
                media.add_option(option)
            player.set_media(media)
            player.audio_set_mute(False)
            if player.play() == -1:
                raise GuiRunError("VLC could not start this sequence preview.")
            if surface is getattr(self, "player_surface", None):
                self.review_playback_paused = False
            status_var.set(playing_message)
        except (GuiRunError, OSError, RuntimeError) as error:
            status_var.set("Playback failed: {}".format(error))
            messagebox.showerror(error_title, str(error))
        except self._vlc_exception_types() as error:
            self._show_playback_error(error, status_var, error_title)

    def _show_playback_error(
        self, error, status_var=None, error_title="Cannot play sequence"
    ):
        status_var = status_var or self.player_status_var
        status_var.set("Playback failed: {}".format(error))
        messagebox.showerror(error_title, str(error))

    def _vlc_exception_types(self):
        if self.vlc_module is None:
            return ()
        return (self.vlc_module.VLCException,)

    def _ensure_vlc_player(self, surface=None, video_output=True):
        surface = surface or getattr(self, "player_surface", None)
        if (
            self.vlc_player is not None
            and (
                self.vlc_surface is not surface
                or self.vlc_video_output != video_output
            )
        ):
            self._release_vlc_player()
        if self.vlc_player is not None:
            return self.vlc_player
        try:
            import vlc as vlc_module
        except ImportError as error:
            raise GuiRunError(
                "The python-vlc binding is missing. From the project folder "
                "run:\n  .\\.venv\\Scripts\\python.exe -m pip install -e "
                "\".[dev]\"\nThen restart the GUI."
            ) from error
        except OSError as error:
            raise GuiRunError(
                "python-vlc is installed, but VLC's libvlc runtime is missing "
                "or could not load. Run `winget install --id VideoLAN.VLC "
                "--exact`, then restart the GUI."
            ) from error
        self.vlc_module = vlc_module
        try:
            if self.vlc_instance is None:
                self.vlc_instance = vlc_module.Instance(
                    "--no-video-title-show", "--quiet"
                )
            if self.vlc_instance is None:
                raise GuiRunError(
                    "VLC could not be initialized. Install VLC Media Player."
                )
            self.vlc_player = self.vlc_instance.media_player_new()
            if video_output:
                window_id = surface.winfo_id()
                if sys.platform == "win32":
                    self.vlc_player.set_hwnd(window_id)
                elif sys.platform == "darwin":
                    self.vlc_player.set_nsobject(window_id)
                else:
                    self.vlc_player.set_xwindow(window_id)
            self.vlc_surface = surface
            self.vlc_video_output = video_output
        except (
            OSError, RuntimeError, vlc_module.VLCException,
        ) as error:
            raise GuiRunError(
                "Could not initialize embedded VLC playback. Verify "
                "that VLC Media Player is installed."
            ) from error
        return self.vlc_player

    def _pause_playback(self):
        if (
            self.vlc_player is not None and self.vlc_module is not None
            and self.vlc_surface is self.player_surface
        ):
            try:
                state = self.vlc_player.get_state()
                if state not in (
                    self.vlc_module.State.Playing, self.vlc_module.State.Paused,
                    self.vlc_module.State.Opening, self.vlc_module.State.Buffering,
                ):
                    return
                self.vlc_player.set_pause(1)
                self.review_playback_paused = True
                self.player_status_var.set("Playback paused.")
            except (OSError, RuntimeError) as error:
                self._show_playback_error(error, error_title="Cannot pause sequence")
            except self._vlc_exception_types() as error:
                self._show_playback_error(error, error_title="Cannot pause sequence")

    def _toggle_playback(self):
        if self.vlc_player is not None:
            self.vlc_player.pause()

    def _stop_playback(self, status_var=None):
        if self.vlc_player is not None:
            self.vlc_player.stop()
            self.review_playback_paused = False
            status_var = status_var or self.player_status_var
            status_var.set("Playback stopped.")

    def _release_vlc_player(self):
        if self.vlc_player is not None:
            self.vlc_player.stop()
            self.vlc_player.release()
            self.vlc_player = None
        self.vlc_surface = None
        self.vlc_video_output = None
        self.review_playback_paused = False

    def _close_sequence_preview(self, window):
        context = self.sequence_preview_context
        if context is not None and context["window"] is window:
            if context.get("exporting"):
                messagebox.showinfo(
                    "Saving in progress", "Wait for the export to finish.",
                    parent=window,
                )
                return
            if self.vlc_surface is context["surface"]:
                self._release_vlc_player()
            if context.get("soundtrack_path") is not None:
                self._discard_soundtrack_preview(context["soundtrack_path"])
            self.sequence_preview_context = None
        window.destroy()
        if context is not None and context["window"] is window and self.collection_finalized:
            self.collection_finalized = False
            self._update_refinement_controls()

    def _review_table_click(self, event):
        if (
            self.table.identify_region(event.x, event.y) == "cell"
            and self.table.identify_column(event.x) == "#2"
        ):
            candidate_id = self.table.identify_row(event.y)
            if candidate_id:
                self._toggle_candidate_good(candidate_id)
            return "break"

    def _review_table_space(self, _event):
        candidate_id = self.table.focus()
        if candidate_id:
            self._toggle_candidate_good(candidate_id)
        return "break"

    def _toggle_candidate_good(self, candidate_id):
        if (
            self.busy or self.closing or self.workflow_finished
            or self.collection_finalized or candidate_id not in self.rows
        ):
            return
        try:
            row = self.rows[candidate_id]
            catalog = Catalog(self.database)
            if row["outcome"] == "good":
                catalog.clear_candidate_good(candidate_id)
                row["outcome"] = None
            else:
                catalog.record_candidate_good(candidate_id)
                row["outcome"] = "good"
            self.table.set(candidate_id, "result", "✓" if row["outcome"] else "-")
            self.status_var.set(
                "Decision updated. Unmarked sequences are excluded from refinement."
            )
            self._update_refinement_controls()
        except (KeyError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("Could not update decision", str(error))

    def _clear_candidate_preview(self):
        self._release_vlc_player()
        path = getattr(self, "active_soundtrack_path", None)
        if path is not None:
            self._discard_soundtrack_preview(path)
            self.active_soundtrack_path = None
        self.active_candidate_id = None
        self.active_rendered = None
        for button in (
            self.play_current_button,
            self.pause_button, self.stop_button,
        ):
            button.configure(state="disabled")
        self.player_status_var.set(
            "Select a sequence row to render and preview it."
        )
        self._update_refinement_controls()

    def _discard_soundtrack_preview(self, path):
        try:
            Path(path).unlink(missing_ok=True)
        except OSError as error:
            messagebox.showerror("Could not remove temporary audio preview", str(error))

    def _destroy_window(self):
        self._release_vlc_player()
        if self.soundtrack_preview_dir is not None:
            self.soundtrack_preview_dir.cleanup()
            self.soundtrack_preview_dir = None
        if self.vlc_instance is not None:
            self.vlc_instance.release()
            self.vlc_instance = None
        self.root.destroy()

    def _emit(self, event):
        self.events.put(event)

    def _poll_events(self):
        try:
            while True:
                self._handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        if self.busy and self.operation_started_at is not None:
            elapsed = _elapsed_label(
                time.monotonic() - self.operation_started_at
            )
            if self.current_progress_detail:
                self.status_var.set(
                    "{} — {} — elapsed {}".format(
                        self.current_stage,
                        self.current_progress_detail,
                        elapsed,
                    )
                )
            else:
                self.status_var.set(
                    "{} — elapsed {}".format(self.current_stage, elapsed)
                )
        if self.closing and not self.busy:
            self._destroy_window()
            return
        self.root.after(150, self._poll_events)

    def _on_close(self):
        if not self.busy:
            self._destroy_window()
            return
        if messagebox.askyesno(
            "Operation running",
            "Close after the current analysis or render finishes?",
        ):
            self.closing = True


def main():
    if tk is None:
        raise SystemExit(
            "Tkinter is unavailable; install a Python build with Tk support."
        )
    root = tk.Tk()
    MediaPlanGUI(root)
    _maximize_window(root)
    root.mainloop()


if __name__ == "__main__":
    main()
