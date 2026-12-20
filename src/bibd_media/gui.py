"""Beat-grid planning and on-demand comparison GUI."""

import json
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import threading
import time

from bibd_media.catalog import Catalog
from bibd_media.config import load_config, nested
from bibd_media.ffmpeg import missing_ffmpeg_tools
from bibd_media.memory import minimum_free_ram_mb_for_media_type
from bibd_media.planning import (
    create_beat_grid_design,
    summarize_candidate_segments,
)
from bibd_media.segments import segment_duration_seconds
from bibd_media.tempo import detect_bpm_from_first_sources
from bibd_media.virtual_render import VirtualSegmentRenderer

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs" / "example.yaml"
COMPARISON_PAGE_SIZE = 100


class GuiRunError(RuntimeError):
    """Raised when a planning or rendering stage cannot be completed."""


def _resolve_project_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _time_label(seconds):
    minutes = int(seconds // 60)
    remainder = seconds - minutes * 60
    return "{:02d}:{:04.1f}".format(minutes, remainder)


def _elapsed_label(seconds):
    elapsed = max(0, int(seconds))
    return "{}m {:02d}s".format(elapsed // 60, elapsed % 60)


def _comparison_page(rows, page_index, page_size=COMPARISON_PAGE_SIZE):
    if page_size < 1:
        raise ValueError("page_size must be positive")
    page_count = max(1, (len(rows) + page_size - 1) // page_size)
    if not 0 <= page_index < page_count:
        raise ValueError("page_index is outside the available pages")
    start = page_index * page_size
    end = min(start + page_size, len(rows))
    return rows[start:end], page_count, start, end


def _sequence_label(segments, source_aliases):
    return " → ".join(
        "{} {}+{}s".format(
            source_aliases[segment["media_id"]],
            _time_label(segment["start_seconds"]),
            round(segment["duration_seconds"], 2),
        )
        for segment in segments
    )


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
        self.pending_sources = None
        self.pending_detection = None
        self.plan_id = None
        self.design_id = None
        self.session_id = None
        self.candidates = {}
        self.comparisons = {}
        self.rows = {}
        self.comparison_rows = []
        self.comparison_page_index = 0
        self.active_comparison_id = None
        self.active_rendered = None
        self.active_renderer = None
        self.vlc_module = None
        self.vlc_instance = None
        self.vlc_player = None

        self.path_var = tk.StringVar()
        self.media_type_var = tk.StringVar(value="audio")
        self.bpm_var = tk.StringVar()
        self.detection_seconds_var = tk.StringVar(value="12")
        self.subdivision_var = tk.StringVar(value="4")
        self.units_var = tk.StringVar(value="16")
        self.plane_order_var = tk.StringVar(value="2")
        self.ordering_var = tk.StringVar(value="cyclic")
        self.status_var = tk.StringVar(value="Choose a project folder.")
        self.bpm_note_var = tk.StringVar(value="")
        self.player_status_var = tk.StringVar(
            value="Select a comparison row to render and preview it."
        )
        self._build_window()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_events)

    def _build_window(self):
        self.root.title("bibd-media — beat-grid planner")
        self.root.geometry("1060x760")
        self.root.minsize(820, 620)
        main = ttk.Frame(self.root, padding=14)
        main.pack(fill="both", expand=True)

        ttk.Label(
            main, text="Beat-grid BIBD planner",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            main,
            text="Plan the design first, then select comparisons to review.",
            wraplength=1000,
        ).pack(anchor="w", pady=(3, 7))

        self.notebook = ttk.Notebook(main)
        self.plan_tab = ttk.Frame(self.notebook, padding=6)
        self.review_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.plan_tab, text="1. Plan")
        self.notebook.add(self.review_tab, text="2. Review")
        self.notebook.tab(self.review_tab, state="disabled")
        self.notebook.pack(fill="both", expand=True)

        self.plan_split = ttk.Panedwindow(
            self.plan_tab, orient="vertical"
        )
        self.plan_split.pack(fill="both", expand=True)
        inputs = ttk.Frame(self.plan_split)
        self.plan_preview_panel = ttk.LabelFrame(
            self.plan_split, text="Design preview", padding=8
        )
        self.plan_split.add(inputs, weight=2)
        self.plan_split.add(self.plan_preview_panel, weight=3)

        source = ttk.LabelFrame(inputs, text="Project sources", padding=8)
        source.pack(fill="x")
        ttk.Label(source, text="Folder").grid(row=0, column=0, sticky="w")
        self.path_entry = ttk.Entry(source, textvariable=self.path_var)
        self.path_entry.grid(row=1, column=0, sticky="ew", padx=(0, 7))
        self.browse_button = ttk.Button(
            source, text="Browse…", command=self._browse
        )
        self.browse_button.grid(row=1, column=1, sticky="ew")
        ttk.Label(source, text="Media").grid(row=0, column=2, padx=(10, 4))
        self.media_type_box = ttk.Combobox(
            source,
            textvariable=self.media_type_var,
            values=("audio", "video"),
            state="readonly",
            width=9,
        )
        self.media_type_box.grid(row=1, column=2, padx=(10, 4))
        self.media_type_box.bind(
            "<<ComboboxSelected>>", self._media_type_changed
        )
        source.columnconfigure(0, weight=1)

        settings = ttk.LabelFrame(
            inputs, text="Beat grid and BIBD settings", padding=8
        )
        settings.pack(fill="x", pady=(8, 0))
        ttk.Label(settings, text="Project BPM (blank = detect)").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Entry(settings, textvariable=self.bpm_var, width=12).grid(
            row=1, column=0, sticky="w", padx=(0, 12)
        )
        ttk.Label(settings, text="Subdivisions / beat").grid(
            row=0, column=1, sticky="w"
        )
        ttk.Combobox(
            settings,
            textvariable=self.subdivision_var,
            values=("1", "2", "4", "8"),
            state="readonly",
            width=9,
        ).grid(row=1, column=1, sticky="w", padx=(0, 12))
        ttk.Label(settings, text="Grid units / segment").grid(
            row=0, column=2, sticky="w"
        )
        ttk.Spinbox(
            settings, from_=1, to=64, textvariable=self.units_var, width=8
        ).grid(row=1, column=2, sticky="w", padx=(0, 12))
        ttk.Label(settings, text="Projective plane q").grid(
            row=0, column=3, sticky="w"
        )
        self.plane_order_box = ttk.Combobox(
            settings,
            textvariable=self.plane_order_var,
            values=("2", "3", "4", "5"),
            state="readonly",
            width=6,
        )
        self.plane_order_box.grid(row=1, column=3, sticky="w", padx=(0, 12))
        ttk.Label(settings, text="Position group").grid(
            row=0, column=4, sticky="w"
        )
        ttk.Combobox(
            settings,
            textvariable=self.ordering_var,
            values=("cyclic", "dihedral"),
            state="readonly",
            width=11,
        ).grid(row=1, column=4, sticky="w", padx=(0, 12))
        ttk.Label(settings, text="BPM scan (sec)").grid(
            row=0, column=5, sticky="w"
        )
        ttk.Combobox(
            settings,
            textvariable=self.detection_seconds_var,
            values=("8", "12", "15"),
            state="readonly",
            width=7,
        ).grid(row=1, column=5, sticky="w", padx=(0, 12))
        self.analyze_button = ttk.Button(
            settings, text="Analyze and detect BPM",
            command=self._start_analysis,
        )
        self.analyze_button.grid(row=1, column=6, sticky="ew")
        self.confirm_button = ttk.Button(
            settings,
            text="Confirm BPM and build preview",
            command=self._confirm_bpm,
            state="disabled",
        )
        self.confirm_button.grid(row=1, column=7, padx=(8, 0), sticky="ew")

        ttk.Label(
            inputs, textvariable=self.bpm_note_var, wraplength=1000
        ).pack(anchor="w", pady=(6, 0))
        self.status_label = ttk.Label(
            main, textvariable=self.status_var, wraplength=1000
        )
        self.status_label.pack(anchor="w", pady=(5, 2))
        self.progress = ttk.Progressbar(
            main, mode="indeterminate", maximum=100
        )
        self.progress.pack(fill="x", pady=(0, 7))

        preview_body = ttk.Frame(self.plan_preview_panel)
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
            foreground="#1f4e79",
            spacing1=8,
            spacing3=3,
        )
        self.design_preview.tag_configure(
            "body", font=("Segoe UI", 9), spacing3=8
        )
        self._set_design_preview([
            (
                "Design not created",
                "Analyze the source folder, confirm the project BPM, then "
                "build the BIBD preview.",
            ),
        ])

        self.review_split = ttk.Panedwindow(
            self.review_tab, orient="horizontal"
        )
        self.review_split.pack(fill="both", expand=True)
        reviews = ttk.LabelFrame(
            self.review_split, text="Proposed comparisons", padding=7
        )
        player = ttk.LabelFrame(
            self.review_split, text="In-window media preview", padding=8
        )
        self.review_split.add(reviews, weight=3)
        self.review_split.add(player, weight=2)
        pager = ttk.Frame(reviews)
        pager.pack(fill="x", pady=(0, 5))
        self.previous_page_button = ttk.Button(
            pager,
            text="Previous",
            command=lambda: self._change_comparison_page(-1),
            state="disabled",
        )
        self.previous_page_button.pack(side="left")
        self.page_label = ttk.Label(pager, text="No comparisons")
        self.page_label.pack(side="left", padx=8)
        self.next_page_button = ttk.Button(
            pager,
            text="Next",
            command=lambda: self._change_comparison_page(1),
            state="disabled",
        )
        self.next_page_button.pack(side="left")
        self.render_button = ttk.Button(
            pager, text="Render selected",
            command=self._render_selected, state="disabled",
        )
        self.render_button.pack(side="right")

        self.player_status_label = ttk.Label(
            player,
            textvariable=self.player_status_var,
            wraplength=340,
            justify="left",
        )
        self.player_status_label.pack(fill="x", anchor="w", pady=(0, 6))
        self.player_surface = tk.Frame(
            player, background="black", height=260
        )
        self.player_surface.pack(fill="both", expand=True, pady=(0, 7))
        self.player_surface.pack_propagate(False)

        controls = ttk.Frame(player)
        controls.pack(fill="x", pady=(0, 5))
        self.play_a_button = ttk.Button(
            controls, text="Play A", command=lambda: self._play("a"),
            state="disabled",
        )
        self.play_a_button.pack(side="left", padx=(8, 0))
        self.play_b_button = ttk.Button(
            controls, text="Play B", command=lambda: self._play("b"),
            state="disabled",
        )
        self.play_b_button.pack(side="left", padx=(5, 12))
        self.pause_button = ttk.Button(
            controls, text="Pause / resume",
            command=self._pause_playback, state="disabled",
        )
        self.pause_button.pack(side="left", padx=(0, 5))
        self.stop_button = ttk.Button(
            controls, text="Stop",
            command=self._stop_playback, state="disabled",
        )
        self.stop_button.pack(side="left")

        results = ttk.Frame(player)
        results.pack(fill="x")
        self.good_a_button = ttk.Button(
            results, text="A good / B bad",
            command=lambda: self._record_outcome("a"), state="disabled",
        )
        self.good_a_button.pack(side="left", fill="x", expand=True)
        self.good_b_button = ttk.Button(
            results, text="B good / A bad",
            command=lambda: self._record_outcome("b"), state="disabled",
        )
        self.good_b_button.pack(
            side="left", padx=(5, 0), fill="x", expand=True
        )
        self.tie_button = ttk.Button(
            results, text="Tie",
            command=lambda: self._record_outcome("tie"), state="disabled",
        )
        self.tie_button.pack(
            side="left", padx=(5, 0), fill="x", expand=True
        )
        self.dismiss_button = ttk.Button(
            player, text="Discard preview",
            command=self._dismiss_preview, state="disabled",
        )
        self.dismiss_button.pack(fill="x", pady=(6, 0))
        table_frame = ttk.Frame(reviews)
        table_frame.pack(fill="both", expand=True)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(
            table_frame,
            columns=("number", "candidate_a", "candidate_b", "result"),
            show="headings",
            selectmode="browse",
            height=15,
        )
        self.table.heading("number", text="#")
        self.table.heading("candidate_a", text="Sequence A (virtual segments)")
        self.table.heading("candidate_b", text="Sequence B (virtual segments)")
        self.table.heading("result", text="Saved result")
        self.table.column("number", width=48, stretch=False, anchor="center")
        self.table.column("candidate_a", width=340, minwidth=150)
        self.table.column("candidate_b", width=340, minwidth=150)
        self.table.column("result", width=130, stretch=False)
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
        self.table.bind("<<TreeviewSelect>>", self._comparison_selected)

    def _set_design_preview(self, sections):
        self.design_preview.configure(state="normal")
        self.design_preview.delete("1.0", "end")
        for heading, paragraph in sections:
            self.design_preview.insert("end", heading + "\n", "section")
            self.design_preview.insert("end", paragraph + "\n\n", "body")
        self.design_preview.configure(state="disabled")

    def _media_type_changed(self, _event=None):
        orders = ("2", "3", "4") if self.media_type_var.get() == "video" \
            else ("2", "3", "4", "5")
        self.plane_order_box.configure(values=orders)
        if self.plane_order_var.get() not in orders:
            self.plane_order_var.set("2")

    def _browse(self):
        selected = filedialog.askdirectory(
            title="Choose a folder containing project media",
            initialdir=self.path_var.get() or str(PROJECT_ROOT),
        )
        if selected:
            self.path_var.set(selected)

    def _start_analysis(self):
        directory = Path(self.path_var.get()).expanduser()
        if not directory.is_dir():
            messagebox.showerror(
                "Choose a folder", "Enter or browse to an existing media folder."
            )
            return
        if self.active_rendered is not None:
            self._dismiss_preview()
        raw_bpm = self.bpm_var.get().strip()
        try:
            manual_bpm = float(raw_bpm) if raw_bpm else None
            analysis_seconds = int(self.detection_seconds_var.get())
        except ValueError:
            messagebox.showerror(
                "Invalid BPM scan",
                "BPM must be numeric and scan duration must be selected.",
            )
            return
        self._start_worker(
            self._analyze_sources,
            directory.resolve(),
            self.media_type_var.get(),
            manual_bpm,
            analysis_seconds,
        )

    def _confirm_bpm(self):
        if not self.pending_sources:
            messagebox.showerror(
                "Analyze sources first",
                "Run source analysis before confirming the BPM.",
            )
            return
        try:
            bpm = float(self.bpm_var.get().strip())
            subdivisions = int(self.subdivision_var.get())
            units = int(self.units_var.get())
            plane_order = int(self.plane_order_var.get())
            segment_duration_seconds(bpm, subdivisions, units)
        except (TypeError, ValueError) as error:
            messagebox.showerror("Invalid beat-grid settings", str(error))
            return
        detection = self.pending_detection or {}
        self._start_worker(
            self._build_plan,
            self.pending_sources,
            self.media_type_var.get(),
            bpm,
            subdivisions,
            units,
            plane_order,
            self.ordering_var.get(),
            detection.get("media_id"),
            detection.get("bpm"),
            detection.get("score"),
        )

    def _start_worker(self, target, *args):
        if self.busy:
            return
        missing = missing_ffmpeg_tools()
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
        self.operation_started_at = time.monotonic()
        self.current_stage = "Starting operation"
        self.current_progress_detail = ""
        self.analyze_button.configure(state="disabled")
        self.confirm_button.configure(state="disabled")
        self.render_button.configure(state="disabled")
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

    def _analyze_sources(
        self, directory, media_type, manual_bpm, analysis_seconds
    ):
        try:
            self._emit({"kind": "stage", "text": "Probing source files"})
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
            detection = None
            if manual_bpm is None:
                self._emit({
                    "kind": "stage",
                    "text": (
                        "Estimating BPM from up to three files "
                        "({} seconds each)".format(analysis_seconds)
                    ),
                })
                detection = detect_bpm_from_first_sources(
                    sources[:3], analysis_seconds=analysis_seconds
                )
            self._emit({
                "kind": "bpm_confirmation",
                "sources": sources,
                "manual_bpm": manual_bpm,
                "detection": detection,
                "skipped": result.get("skipped", []),
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _build_plan(
        self,
        sources,
        media_type,
        bpm,
        subdivisions,
        units,
        plane_order,
        ordering_mode,
        detected_media_id,
        detected_bpm,
        detection_score,
    ):
        try:
            self._emit({
                "kind": "stage",
                "text": "Calculating virtual segments and BIBD",
            })
            catalog = Catalog(self.database)
            registered = [
                catalog.get_media_file(source["media_id"])
                for source in sources
            ]
            plan = create_beat_grid_design(
                catalog,
                registered,
                media_type,
                bpm,
                subdivisions,
                units,
                plane_order=plane_order,
                ordering_mode=ordering_mode,
                detected_media_id=detected_media_id,
                detected_bpm=detected_bpm,
                detection_score=detection_score,
                proxy_path=str(self.proxy_folder),
            )
            plan_details = catalog.get_beat_grid_plan(plan["plan_id"])
            candidates = catalog.list_candidates(plan["design_id"])
            comparisons = catalog.list_comparisons(plan["session_id"])
            descriptions = summarize_candidate_segments(catalog, candidates)
            source_aliases = {
                source["media_id"]: "Source {:02d}".format(index)
                for index, source in enumerate(
                    plan_details["sources"], start=1
                )
            }
            candidate_map = {
                candidate["candidate_id"]: candidate
                for candidate in candidates
            }
            rows = []
            for index, comparison in enumerate(comparisons, start=1):
                candidate_a = comparison["candidate_a"]
                candidate_b = comparison["candidate_b"]
                rows.append({
                    "comparison_id": comparison["comparison_id"],
                    "number": index,
                    "candidate_a": candidate_a,
                    "candidate_b": candidate_b,
                    "label_a": _sequence_label(
                        descriptions[candidate_a], source_aliases
                    ),
                    "label_b": _sequence_label(
                        descriptions[candidate_b], source_aliases
                    ),
                    "outcome": comparison["outcome"],
                })
            self._emit({
                "kind": "plan_ready",
                "plan": plan,
                "plan_details": plan_details,
                "rows": rows,
                "candidate_count": len(candidate_map),
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _renderer(self, plan_id, media_type):
        ram = nested(
            self.config, "render", "minimum_free_ram_mb", default=None
        )
        if isinstance(ram, dict):
            ram = ram[media_type]
        if ram is None:
            ram = minimum_free_ram_mb_for_media_type(media_type)
        return VirtualSegmentRenderer(
            Catalog(self.database),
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
            minimum_free_ram_mb=ram,
            minimum_free_disk_gb=nested(
                self.config, "render", "minimum_free_disk_gb", default=10
            ),
            progress_callback=self._renderer_progress,
        )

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

    def _render_selected(self):
        selection = self.table.selection()
        if not selection:
            messagebox.showinfo(
                "Select a comparison", "Choose a comparison row first."
            )
            return
        comparison_id = selection[0]
        comparison = self.comparisons[comparison_id]
        if comparison["outcome"] is not None:
            messagebox.showinfo(
                "Comparison already recorded",
                "This proposed comparison already has a saved result.",
            )
            return
        if (
            self.active_comparison_id == comparison_id
            and self.active_rendered is not None
        ):
            return
        if self.active_rendered is not None:
            messagebox.showinfo(
                "Finish or dismiss the active comparison",
                "Record its result or dismiss the preview before rendering "
                "another comparison.",
            )
            return
        candidate_a = self.candidates[comparison["candidate_a"]]
        candidate_b = self.candidates[comparison["candidate_b"]]
        self._start_worker(
            self._render_comparison,
            comparison_id,
            comparison["candidate_a"],
            candidate_a["ordered_clip_ids"],
            comparison["candidate_b"],
            candidate_b["ordered_clip_ids"],
            self.plan_id,
            self.media_type_var.get(),
        )

    def _render_comparison(
        self,
        comparison_id,
        candidate_a_id,
        segments_a,
        candidate_b_id,
        segments_b,
        plan_id,
        media_type,
    ):
        try:
            self._emit({
                "kind": "stage",
                "text": "Rendering only the selected A/B sequences",
            })
            renderer = self._renderer(plan_id, media_type)
            rendered = renderer.render_comparison(
                comparison_id,
                candidate_a_id,
                segments_a,
                candidate_b_id,
                segments_b,
            )
            self._emit({
                "kind": "comparison_ready",
                "comparison_id": comparison_id,
                "renderer": renderer,
                "rendered": rendered,
            })
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _handle_event(self, event):
        kind = event["kind"]
        if kind == "stage":
            self.current_stage = event["text"]
            self.status_var.set(self.current_stage)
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
            elapsed = _elapsed_label(
                time.monotonic() - self.operation_started_at
            )
            self.status_var.set(
                "{} - {} - elapsed {}".format(
                    self.current_stage,
                    self.current_progress_detail,
                    elapsed,
                )
            )
        elif kind == "bpm_confirmation":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self.pending_sources = event["sources"]
            self.pending_detection = event["detection"]
            detection = event["detection"]
            if event["manual_bpm"] is not None:
                self.bpm_var.set(str(event["manual_bpm"]))
                self.bpm_note_var.set(
                    "BPM was supplied manually. Confirm it to create the plan."
                )
            elif detection and detection["bpm"] is not None:
                self.bpm_var.set(str(detection["bpm"]))
                source_name = Path(detection["path"]).name
                alternatives = ", ".join(
                    str(item["bpm"]) for item in detection["alternatives"]
                )
                note = (
                    "Detected {:.1f} BPM from {} (periodicity score {}). "
                    "Confirm or edit it; tempo estimates can be half/double."
                ).format(
                    detection["bpm"], source_name, detection["score"]
                )
                if alternatives:
                    note += " Other tempo peaks: " + alternatives + " BPM."
                self.bpm_note_var.set(note)
            else:
                self.bpm_var.set("")
                errors = []
                if detection:
                    errors = [
                        "{}: {}".format(
                            Path(attempt["path"]).name, attempt["error"]
                        )
                        for attempt in detection["attempts"]
                        if attempt.get("error")
                    ]
                note = (
                    "No usable BPM was detected in the first three files. "
                    "Enter the project BPM manually and confirm."
                )
                if errors:
                    note += " " + "; ".join(errors)
                self.bpm_note_var.set(note)
            self.confirm_button.configure(state="normal")
            self.status_var.set(
                "{} media file(s) registered; confirm the project BPM."
                .format(len(self.pending_sources))
            )
        elif kind == "plan_ready":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self.confirm_button.configure(state="normal")
            self.plan_id = event["plan"]["plan_id"]
            self.design_id = event["plan"]["design_id"]
            self.session_id = event["plan"]["session_id"]
            self.pending_sources = None
            self.pending_detection = None
            self.candidates = {
                candidate["candidate_id"]: candidate
                for candidate in Catalog(self.database).list_candidates(
                    self.design_id
                )
            }
            self.comparisons = {
                row["comparison_id"]: row for row in event["rows"]
            }
            self.rows = {
                row["comparison_id"]: row for row in event["rows"]
            }
            self.comparison_rows = event["rows"]
            self.comparison_page_index = 0
            details = event["plan_details"]
            design = event["plan"]
            parameters = design["parameters"]
            source_counts = []
            for index, source in enumerate(details["sources"], start=1):
                selected_count = len(source["selected_ordinals"])
                source_counts.append(
                    "Source {:02d} - {}: {} available segments, {} selected"
                    .format(
                        index,
                        Path(source["path"]).name,
                        source["available_segments"],
                        selected_count,
                    )
                )
            self._set_design_preview([
                (
                    "Plan overview",
                    (
                        "Plan {} uses BPM {:.1f}, {} subdivisions per beat, "
                        "and {:.3f}-second virtual segments."
                    ).format(
                        design["plan_id"][:8],
                        details["plan"]["bpm"],
                        details["plan"]["subdivisions_per_beat"],
                        design["segment_duration_seconds"],
                    ),
                ),
                (
                    "Balanced incomplete block design",
                    (
                        "PG(2,{}) has v={} treatments, b={} blocks, r={} "
                        "replications, block size k={}, and lambda={}. "
                        "{} virtual segments are available; {} are selected."
                    ).format(
                        self.plane_order_var.get(),
                        parameters["v"], parameters["b"], parameters["r"],
                        parameters["k"], parameters["lambda"],
                        design["total_available_segments"],
                        design["selected_segment_count"],
                    ),
                ),
                (
                    "Ordering and review schedule",
                    (
                        "{} ordering creates {} candidates and {} proposed "
                        "comparisons. Measured ordered-pair coverage is "
                        "{:.0%}; reverse directions balanced: {}."
                    ).format(
                        design["order_mode"],
                        design["candidate_count"],
                        design["comparison_count"],
                        design["ordered_pair_coverage"]["coverage"],
                        design["ordered_pair_coverage"]["reverse_balanced"],
                    ),
                ),
                (
                    "Source inventory",
                    "\n".join(source_counts),
                ),
            ])
            self._populate_comparison_page()
            self.notebook.tab(self.review_tab, state="normal")
            self.notebook.select(self.review_tab)
            self.status_var.set(
                "Plan saved. Select a row to render its comparison; A will "
                "play automatically when rendering completes."
            )
            self.render_button.configure(state="normal")
            self.confirm_button.configure(state="disabled")
        elif kind == "comparison_ready":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.active_comparison_id = event["comparison_id"]
            self.active_renderer = event["renderer"]
            self.active_rendered = event["rendered"]
            self.status_var.set(
                "Comparison ready. A plays automatically; switch to B and "
                "record the preference."
            )
            for button in (
                self.play_a_button, self.play_b_button,
                self.good_a_button, self.good_b_button, self.tie_button,
                self.dismiss_button, self.pause_button, self.stop_button,
            ):
                button.configure(state="normal")
            self.render_button.configure(state="normal")
            self._play("a")
        elif kind == "error":
            self.busy = False
            self.progress.stop()
            self.table.state(["!disabled"])
            self.analyze_button.configure(state="normal")
            self.confirm_button.configure(
                state="normal" if self.pending_sources else "disabled"
            )
            self.render_button.configure(
                state="normal" if self.plan_id else "disabled"
            )
            self.status_var.set("The operation stopped with an error.")
            messagebox.showerror("bibd-media", event["text"])

    def _comparison_selected(self, _event=None):
        if not self.plan_id or self.busy:
            return
        selection = self.table.selection()
        if not selection:
            self.render_button.configure(state="disabled")
            return
        comparison = self.rows.get(selection[0])
        if comparison is None:
            return
        comparison_id = comparison["comparison_id"]
        if (
            self.active_comparison_id is not None
            and self.active_comparison_id != comparison_id
            and self.active_rendered is not None
        ):
            self._dismiss_preview()
        if comparison["outcome"] is not None:
            self.status_var.set(
                "That comparison already has a saved result; select a pending row."
            )
            return
        if (
            self.active_comparison_id == comparison_id
            and self.active_rendered is not None
        ):
            return
        if self.active_rendered is not None:
            self._dismiss_preview()
        self._render_selected()

    def _populate_comparison_page(self):
        page_rows, page_count, start, end = _comparison_page(
            self.comparison_rows, self.comparison_page_index
        )
        for item in self.table.get_children():
            self.table.delete(item)
        for row in page_rows:
            result_label = {
                "a": "A good / B bad",
                "b": "B good / A bad",
                "tie": "Tie",
                None: "Pending",
            }[row["outcome"]]
            self.table.insert(
                "",
                "end",
                iid=row["comparison_id"],
                values=(
                    row["number"],
                    row["label_a"],
                    row["label_b"],
                    result_label,
                ),
            )
        total = len(self.comparison_rows)
        if total:
            self.page_label.configure(
                text="Page {} of {} — comparisons {}–{} of {}".format(
                    self.comparison_page_index + 1,
                    page_count,
                    start + 1,
                    end,
                    total,
                )
            )
        else:
            self.page_label.configure(text="No comparisons")
        self.previous_page_button.configure(
            state="normal" if self.comparison_page_index > 0 else "disabled"
        )
        self.next_page_button.configure(
            state=(
                "normal"
                if self.comparison_page_index + 1 < page_count
                else "disabled"
            )
        )

    def _change_comparison_page(self, offset):
        if self.busy:
            return
        if self.active_rendered is not None:
            messagebox.showinfo(
                "Finish the active comparison",
                "Record its result or dismiss the preview before changing pages.",
            )
            return
        next_page = self.comparison_page_index + offset
        try:
            _comparison_page(self.comparison_rows, next_page)
        except ValueError:
            return
        self.comparison_page_index = next_page
        self._populate_comparison_page()

    def _play(self, side):
        if self.active_rendered is None:
            return
        path = self.active_rendered["path_" + side]
        vlc_exception = RuntimeError
        try:
            player = self._ensure_vlc_player()
            if self.vlc_module is not None:
                vlc_exception = self.vlc_module.VLCException
            media = self.vlc_instance.media_new(str(path))
            player.set_media(media)
            player.audio_set_mute(False)
            if player.play() == -1:
                raise GuiRunError("VLC could not start this preview.")
            self.player_status_var.set(
                "Playing {} in the embedded player.".format(side.upper())
            )
        except (GuiRunError, OSError, RuntimeError) as error:
            self.player_status_var.set("Playback failed: {}".format(error))
            messagebox.showerror("Cannot play comparison", str(error))
        except self._vlc_exception_types() as error:
            self._show_playback_error(error)

    def _show_playback_error(self, error):
        self.player_status_var.set("Playback failed: {}".format(error))
        messagebox.showerror("Cannot play comparison", str(error))

    def _vlc_exception_types(self):
        if self.vlc_module is None:
            return ()
        return (self.vlc_module.VLCException,)

    def _ensure_vlc_player(self):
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
            self.vlc_instance = vlc_module.Instance(
                "--no-video-title-show", "--quiet"
            )
            if self.vlc_instance is None:
                raise GuiRunError(
                    "VLC could not be initialized. Install VLC Media Player."
                )
            self.vlc_player = self.vlc_instance.media_player_new()
            window_id = self.player_surface.winfo_id()
            if sys.platform == "win32":
                self.vlc_player.set_hwnd(window_id)
            elif sys.platform == "darwin":
                self.vlc_player.set_nsobject(window_id)
            else:
                self.vlc_player.set_xwindow(window_id)
        except (
            OSError, RuntimeError, vlc_module.VLCException,
        ) as error:
            raise GuiRunError(
                "Could not initialize embedded VLC playback. Verify "
                "that VLC Media Player is installed."
            ) from error
        return self.vlc_player

    def _pause_playback(self):
        if self.vlc_player is not None:
            self.vlc_player.pause()

    def _stop_playback(self):
        if self.vlc_player is not None:
            self.vlc_player.stop()
            self.player_status_var.set("Playback stopped.")

    def _record_outcome(self, outcome):
        if self.active_comparison_id is None:
            return
        try:
            Catalog(self.database).record_comparison(
                self.active_comparison_id, outcome
            )
            row = self.rows[self.active_comparison_id]
            row["outcome"] = outcome
            label = {
                "a": "A good / B bad",
                "b": "B good / A bad",
                "tie": "Tie",
            }[outcome]
            values = list(self.table.item(
                self.active_comparison_id, "values"
            ))
            values[3] = label
            self.table.item(self.active_comparison_id, values=values)
            self.status_var.set(
                "Preference saved to the local catalog; no ranking was run."
            )
            self._dismiss_preview()
        except (KeyError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("Could not save result", str(error))

    def _dismiss_preview(self):
        self._stop_playback()
        if self.vlc_player is not None:
            self.vlc_player.release()
            self.vlc_player = None
        if self.active_rendered is not None:
            try:
                self.active_renderer.discard_comparison(self.active_rendered)
            except OSError as error:
                messagebox.showerror(
                    "Could not remove comparison preview", str(error)
                )
                return
        self.active_comparison_id = None
        self.active_rendered = None
        self.active_renderer = None
        for button in (
            self.play_a_button, self.play_b_button, self.good_a_button,
            self.good_b_button, self.tie_button, self.dismiss_button,
            self.pause_button, self.stop_button,
        ):
            button.configure(state="disabled")
        self.player_status_var.set(
            "Select a comparison row to render and preview it."
        )

    def _destroy_window(self):
        self._stop_playback()
        if self.vlc_player is not None:
            self.vlc_player.release()
            self.vlc_player = None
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
    root.mainloop()


if __name__ == "__main__":
    main()
